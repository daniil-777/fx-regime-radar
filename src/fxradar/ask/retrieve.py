"""Official-document retrieval: daily cache -> local `fxradar.docs` index -> allow-listed Tavily.

Audit QA-02 + Wave 3B integration:
* When custom `search`/`extract` callables are passed (unit tests), runs them unchanged.
* When `search is None`, checks the daily cache first, then searches the local repository of
  official central-bank & macro documents (`data/cb/*.json` + `data/docs/*.json`) deterministically
  via `fxradar.docs.search.DocumentSearchIndex`, scoring mood via `fxradar.docs.mood.DocMoodScorer`
  and extracting structured policy facts via `fxradar.docs.understand.extract_facts` under strict
  `17:00 America/New_York` `as_of` causality BEFORE optionally calling Tavily when `TAVILY_API_KEY`
  is configured.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from fxradar import config as fxconfig
from fxradar.ask import config as askcfg
from fxradar.ask.rules import Route
from fxradar.docs.ingest import coerce_as_of_date, load_all_documents
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.schema import DocumentRecord, sha256_text
from fxradar.docs.search import DocumentSearchIndex
from fxradar.docs.understand import extract_facts
from fxradar.external.atomic import atomic_write_text

ALLOWLIST = ["snb.ch", "ecb.europa.eu", "federalreserve.gov", "bankofengland.co.uk", "bis.org"]

_INSTITUTION_NAMES = {
    "SNB": "Swiss National Bank",
    "ECB": "European Central Bank",
    "Fed": "Federal Reserve",
    "BoE": "Bank of England",
    "BIS": "Bank for International Settlements",
}
_INST_TO_CB_BANK = {
    "SNB": "SNB",
    "ECB": "ECB",
    "Fed": "FOMC",
    "BoE": "BOE",
    "BIS": "BIS",
}
_DOC_WORDS = {
    "decision": "monetary policy decision",
    "press_release": "press release",
    "speech": "speech",
    "minutes": "minutes",
    "none": "monetary policy",
}
_TIME_RANGE = {"today": "day", "week": "week", "month": "month"}
_WINDOW_DAYS = {"today": 2, "week": 10, "month": 45}
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "what",
        "did",
        "does",
        "say",
        "said",
        "about",
        "its",
        "last",
        "at",
        "in",
        "on",
        "to",
        "of",
        "is",
        "are",
        "was",
        "were",
    }
)

_MONTH_NAMES: dict[str, int] = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "januar": 1,
    "februar": 2,
    "märz": 3,
    "juni": 6,
    "juli": 7,
    "oktober": 10,
    "dezember": 12,
    "janvier": 1,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
}


@dataclass(frozen=True)
class Evidence:
    url: str
    domain: str
    title: str
    seen_date: str
    passage: str
    content_sha256: str
    receipt_id: str
    credits: float
    latency_ms: dict
    published_at: str = ""
    mood: str = ""
    section: str = ""
    passage_sha256: str = ""
    doc_mood: dict[str, Any] | None = None
    facts: list[dict[str, Any]] = field(default_factory=list)


def build_search_payload(route: Route) -> dict:
    """Slip-only search body. Asserted by a unit test, not requested in a prompt."""
    name = _INSTITUTION_NAMES.get(route.institution, _INSTITUTION_NAMES["SNB"])
    body = {
        "query": f"{name} {_DOC_WORDS.get(route.doc_type, _DOC_WORDS['none'])}",
        "search_depth": "basic",
        "topic": "general",
        "include_domains": ALLOWLIST,
        "max_results": 3,
        "include_answer": False,
        "include_raw_content": False,
        "include_usage": True,
    }
    if route.window in _TIME_RANGE:
        body["time_range"] = _TIME_RANGE[route.window]
    return body


def _cache_path(
    route: Route,
    day: str,
    query: str | None = None,
    as_of: str | None = None,
) -> Path:
    if query or as_of:
        raw_key = f"{(query or '').strip().lower()}|{(as_of or '').strip()}"
        qhash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
        return (
            askcfg.CACHE_DIR
            / f"{day}_{route.institution}_{route.doc_type}_{route.window}_{qhash}.json"
        )
    return askcfg.CACHE_DIR / f"{day}_{route.institution}_{route.doc_type}_{route.window}.json"


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


def pick_passage(text: str, route: Route, query: str | None = None) -> str:
    """Deterministic: keyword-scored paragraphs, ties to the earliest, cut before 600 chars."""
    extra_terms = _tokenize(query) if query else []
    keywords = [
        w.lower()
        for w in (
            route.institution,
            _INSTITUTION_NAMES.get(route.institution, ""),
            *_DOC_WORDS.get(route.doc_type, "").split(),
            "policy rate",
            "interest rate",
            *extra_terms,
        )
        if w
    ]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        return ""
    best = max(
        paragraphs, key=lambda p: (sum(k in p.lower() for k in keywords), -paragraphs.index(p))
    )
    if len(best) <= 600:
        return best
    cut = best[:600]
    end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
    return cut[: end + 1] if end > 0 else cut


def _resolve_cb_dir(cb_dir: Path | None) -> Path:
    if cb_dir is not None:
        return Path(cb_dir)
    primary = fxconfig.DATA_DIR / "cb"
    if primary.exists():
        return primary
    return fxconfig.ROOT / "data" / "cb"


_GENERIC_CB_BOILERPLATE = frozenset(
    {
        "monetary",
        "policy",
        "decision",
        "decisions",
        "decide",
        "decided",
        "rate",
        "rates",
        "interest",
        "central",
        "bank",
        "banks",
        "swiss",
        "national",
        "european",
        "federal",
        "reserve",
        "england",
        "settlements",
        "international",
        "snb",
        "ecb",
        "ezb",
        "bce",
        "fed",
        "fomc",
        "boe",
        "mpc",
        "bis",
        "statement",
        "statements",
        "press",
        "release",
        "summary",
        "assessment",
        "minutes",
        "speech",
        "announce",
        "announced",
        "publish",
        "published",
        "meeting",
        "committee",
        "governing",
        "council",
        "board",
    }
)

_LOCAL_INDEX_CACHE: dict[
    tuple[Any, ...],
    tuple[DocumentSearchIndex, dict[str, DocumentRecord], dict[str, str]],
] = {}
_FACTS_CACHE: dict[tuple[str, str], list[dict[str, Any]]] = {}


def _fact_to_dict(fact: Any) -> dict[str, Any]:
    return {
        "fact_type": fact.fact_type,
        "value": fact.value,
        "unit": fact.unit,
        "raw_span": fact.raw_span,
        "section_type": fact.section_type,
        "char_start": fact.char_start,
        "char_end": fact.char_end,
        "attributes": fact.attrs_dict(),
    }


def _load_records_from_custom_dir(
    folder: Path,
) -> tuple[list[DocumentRecord], dict[str, str]]:
    """Load `DocumentRecord`s from a custom/synthetic `cb_dir` even without `index.json`.

    Assigns content-addressed `doc_id`s (`<BANK>_<YYYY-MM-DD>_<sha8>`) when no explicit `doc_id`
    is present so multiple same-day releases from the same institution never overwrite one another.
    """
    records: list[DocumentRecord] = []
    stored_sha: dict[str, str] = {}
    seen_ids: set[str] = set()
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json" or path.name.startswith("."):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        text = str(doc.get("text") or "").strip()
        url = str(doc.get("url") or "").strip()
        pub_raw = str(doc.get("published_at") or "").strip()
        if not text or not url or not pub_raw:
            continue
        try:
            domain = url.split("/")[2].removeprefix("www.").lower()
        except IndexError:
            continue
        if domain not in ALLOWLIST:
            continue
        try:
            pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=UTC)
            pub_iso = pub_dt.isoformat()
        except ValueError:
            continue

        real_sha = sha256_text(text)
        raw_sha = str(doc.get("sha256") or real_sha)
        inst = str(doc.get("institution") or doc.get("bank") or "CB").upper()
        raw_dtype = str(doc.get("doc_type") or doc.get("type") or "monetary_policy_statement")
        pub_day = pub_dt.date().isoformat()
        base_id = str(doc.get("doc_id") or f"{inst}_{pub_day}_{real_sha[:8]}")
        unique_id = base_id if base_id not in seen_ids else f"{base_id}_{path.stem}"
        seen_ids.add(unique_id)
        normalized = {
            **doc,
            "doc_id": unique_id,
            "institution": inst,
            "doc_type": raw_dtype,
            "raw_doc_type": str(doc.get("raw_doc_type") or doc.get("type") or raw_dtype),
            "title": str(doc.get("title") or f"{inst} {raw_dtype.replace('_', ' ')} ({pub_day})"),
            "domain": domain,
            "text": text,
            "url": url,
            "published_at": pub_iso,
            "sha256": real_sha,
        }
        try:
            rec = DocumentRecord.from_dict(normalized)
        except Exception:
            continue
        records.append(rec)
        stored_sha[rec.doc_id] = raw_sha
    return records, stored_sha


def _get_local_search_index(
    folder: Path,
) -> tuple[DocumentSearchIndex, dict[str, DocumentRecord], dict[str, str]]:
    """Return a cached `(DocumentSearchIndex, rec_by_id, stored_sha_by_id)` for `folder`."""
    idx_path = folder / "index.json"
    docs_dir = folder.parent / "docs"
    docs_sig: tuple[Any, ...] = ()
    if docs_dir.exists():
        docs_sig = tuple(
            (p.name, p.stat().st_mtime_ns, p.stat().st_size)
            for p in sorted(docs_dir.glob("*.json"))
            if not p.name.startswith(".") and p.name != "index.json"
        )

    if idx_path.exists():
        st = idx_path.stat()
        cache_key: tuple[Any, ...] = (
            "idx",
            str(folder.resolve()),
            st.st_mtime_ns,
            st.st_size,
            docs_sig,
        )
    else:
        file_sig = tuple(
            (p.name, p.stat().st_mtime_ns, p.stat().st_size)
            for p in sorted(folder.glob("*.json"))
            if not p.name.startswith(".") and p.name != "index.json"
        )
        cache_key = ("glob", str(folder.resolve()), file_sig, docs_sig)

    cached = _LOCAL_INDEX_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if idx_path.exists():
        all_recs = load_all_documents(cb_dir=folder, docs_dir=docs_dir)
        records = [r for r in all_recs if r.domain in ALLOWLIST]
        stored_sha = {r.doc_id: r.sha256 for r in records}
    else:
        records, stored_sha = _load_records_from_custom_dir(folder)

    scorer = DocMoodScorer()
    index = DocumentSearchIndex(
        records,
        scorer=scorer,
        max_chunk_chars=580,
        include_boilerplate=False,
    )
    rec_by_id = {r.doc_id: r for r in records}
    bundle = (index, rec_by_id, stored_sha)
    _LOCAL_INDEX_CACHE[cache_key] = bundle
    return bundle


def _get_doc_facts(rec: DocumentRecord) -> list[dict[str, Any]]:
    key = (rec.doc_id, rec.sha256)
    cached = _FACTS_CACHE.get(key)
    if cached is not None:
        return list(cached)
    extracted = [_fact_to_dict(f) for f in extract_facts(rec)]
    _FACTS_CACHE[key] = extracted
    return list(extracted)


def _search_local_cb(
    route: Route,
    *,
    query: str | None = None,
    cb_dir: Path | None = None,
    as_of: str | None = None,
) -> Evidence | None:
    """Deterministic `fxradar.docs` search + mood + fact extraction over local official documents."""
    t0 = time.perf_counter()
    folder = _resolve_cb_dir(cb_dir)
    if not folder.exists():
        return None

    index, rec_by_id, stored_sha = _get_local_search_index(folder)
    if index.n_documents == 0:
        return None

    inst_filter = _INST_TO_CB_BANK.get(route.institution) if route.institution != "none" else None
    dtype_filter = route.doc_type if route.doc_type in {"minutes", "speech"} else None

    active_index = index
    as_of_clean = as_of.strip() if isinstance(as_of, str) else None
    if as_of_clean and ("T" in as_of_clean or " " in as_of_clean):
        parsed_as_of = datetime.fromisoformat(as_of_clean.replace("Z", "+00:00"))
        if parsed_as_of.tzinfo is None:
            parsed_as_of = parsed_as_of.replace(tzinfo=UTC)
        causal_recs = [r for r in rec_by_id.values() if r.pub_datetime <= parsed_as_of]
        if not causal_recs:
            return None
        active_index = DocumentSearchIndex(
            causal_recs,
            scorer=index.scorer,
            max_chunk_chars=580,
            include_boilerplate=False,
        )
        search_as_of: str | None = max(r.effective_date_str for r in causal_recs)
    elif as_of_clean:
        cutoff_ts = coerce_as_of_date(as_of_clean)
        causal_recs = [r for r in rec_by_id.values() if r.effective_timestamp <= cutoff_ts]
        if not causal_recs:
            return None
        search_as_of = as_of_clean
    else:
        causal_recs = list(rec_by_id.values())
        search_as_of = max((r.effective_date_str for r in causal_recs), default=None)

    # Detect explicit year / month mentions in query (e.g. "June", "March 2025", "2024").
    # CRITICAL: filter strictly over `causal_recs` (never `rec_by_id.values()`) so timestamp or
    # NY-close `as_of` cutoffs can NEVER be bypassed by naming a future month/year in `query`!
    year_mentions = set(re.findall(r"\b(20\d{2})\b", query or ""))
    q_low = (query or "").lower()
    mentioned_months = {m_num for m_name, m_num in _MONTH_NAMES.items() if m_name in q_low}

    if year_mentions or mentioned_months:
        date_matched = [
            r
            for r in causal_recs
            if (inst_filter is None or r.institution == inst_filter)
            and (
                dtype_filter is None
                or dtype_filter in {r.doc_type, r.raw_doc_type}
                or dtype_filter in r.raw_doc_type.lower()
            )
            and (not year_mentions or str(r.pub_date.year) in year_mentions)
            and (not mentioned_months or r.pub_date.month in mentioned_months)
        ]
        if date_matched:
            active_index = DocumentSearchIndex(
                date_matched,
                scorer=index.scorer,
                max_chunk_chars=580,
                include_boilerplate=False,
            )

    # Strip generic central-bank boilerplate and calendar words so generic "What did the ECB decide?"
    # queries rank newest policy `decision` sections first instead of older high-density statements.
    q_terms = [
        t
        for t in (_tokenize(query) if query else [])
        if t not in _GENERIC_CB_BOILERPLATE and t not in _MONTH_NAMES and t not in year_mentions
    ]
    clean_query = " ".join(q_terms)
    window_arg = (
        f"{_WINDOW_DAYS[route.window]}d"
        if (route.window in _WINDOW_DAYS and query is None)
        else None
    )

    hits = active_index.search(
        clean_query,
        as_of=search_as_of,
        institution=inst_filter,
        doc_type=dtype_filter,
        window=window_arg,
        top_k=5,
        max_chunks_per_doc=2,
    )
    if not hits and clean_query:
        hits = active_index.search(
            "",
            as_of=search_as_of,
            institution=inst_filter,
            doc_type=dtype_filter,
            window=window_arg,
            top_k=5,
            max_chunks_per_doc=2,
        )
    if not hits and window_arg is not None and route.window != "today":
        hits = active_index.search(
            clean_query,
            as_of=search_as_of,
            institution=inst_filter,
            doc_type=dtype_filter,
            window=None,
            top_k=5,
            max_chunks_per_doc=2,
        )
        if not hits and clean_query:
            hits = active_index.search(
                "",
                as_of=search_as_of,
                institution=inst_filter,
                doc_type=dtype_filter,
                window=None,
                top_k=5,
                max_chunks_per_doc=2,
            )

    if not hits:
        return None

    top_hit = hits[0]
    rec = rec_by_id[top_hit.doc_id]
    reading = top_hit.mood or active_index.scorer.score_document(rec)
    doc_sha = stored_sha.get(rec.doc_id, rec.sha256)
    mood_payload = {
        **reading.to_dict(),
        "stress": reading.stress_score,
        "sha256": doc_sha,
    }
    doc_facts = _get_doc_facts(rec)
    pub_dt = rec.pub_datetime
    bank_label = _INSTITUTION_NAMES.get(route.institution) or rec.institution
    doc_label = (rec.raw_doc_type or rec.doc_type).replace("_", " ")
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return Evidence(
        url=top_hit.url,
        domain=top_hit.domain,
        title=f"{bank_label} — {doc_label} ({pub_dt.strftime('%Y-%m-%d')})",
        seen_date=pub_dt.strftime("%d %b %Y"),
        passage=top_hit.passage,
        content_sha256=doc_sha,
        receipt_id=f"local-{rec.institution.lower()}-{pub_dt.strftime('%Y%m%d')}",
        credits=0.0,
        latency_ms={"search": elapsed_ms, "extract": 0.0, "source": "local_cb"},
        published_at=top_hit.published_at,
        mood=reading.chip_text,
        section=top_hit.section,
        passage_sha256=top_hit.passage_sha256,
        doc_mood=mood_payload,
        facts=doc_facts,
    )


def find_official(
    route: Route,
    search=None,
    extract=None,
    day: str | None = None,
    *,
    query: str | None = None,
    cb_dir: Path | None = None,
    as_of: str | None = None,
) -> Evidence | None:
    """One allow-listed search (local `fxradar.docs` corpus first when live, then Tavily), per-day cache."""
    day = day or datetime.now(UTC).strftime("%Y%m%d")
    cache = _cache_path(route, day, query=query, as_of=as_of)
    if cache.exists():
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
            stored["latency_ms"] = {**stored.get("latency_ms", {}), "cache_hit": True}
            return Evidence(**stored)
        except Exception:
            pass
    try:
        # When no test double is injected, search committed local central-bank statements first!
        # Do not write local CB hits into `data/ask_cache/` (local corpus is already on disk in <5ms
        # and writing cache files dirties tracked `data/` during live/CLI runs).
        if search is None and extract is None:
            local_ev = _search_local_cb(route, query=query, cb_dir=cb_dir, as_of=as_of)
            if local_ev is not None:
                return local_ev

        key = askcfg.tavily_key()
        payload = build_search_payload(route)
        t0 = time.perf_counter()
        if search is None:  # pragma: no cover - live path, never in pytest
            if not key:
                return None
            r = requests.post(
                askcfg.TAVILY_SEARCH_URL,
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
                timeout=askcfg.SEARCH_TIMEOUT_S,
            )
            r.raise_for_status()
            found = r.json()
        else:
            found = search(payload)
        t_search = (time.perf_counter() - t0) * 1000
        results = found.get("results") or []
        if not results:
            return None
        top = results[0]
        domain = top["url"].split("/")[2].removeprefix("www.")
        if domain not in ALLOWLIST:
            return None
        t1 = time.perf_counter()
        if extract is None:  # pragma: no cover - live path, never in pytest
            r2 = requests.post(
                askcfg.TAVILY_EXTRACT_URL,
                headers={"Authorization": f"Bearer {key}"},
                json={"urls": [top["url"]], "extract_depth": "basic"},
                timeout=askcfg.EXTRACT_TIMEOUT_S,
            )
            r2.raise_for_status()
            extracted = r2.json()
        else:
            extracted = extract(top["url"])
        t_extract = (time.perf_counter() - t1) * 1000
        raw = (extracted.get("results") or [{}])[0].get("raw_content") or ""
        if not raw:
            return None
        usage = found.get("usage") or {}
        passage = pick_passage(raw, route, query=query)
        ev = Evidence(
            url=top["url"],
            domain=domain,
            title=top.get("title", ""),
            seen_date=datetime.now(UTC).strftime("%d %b %Y"),
            passage=passage,
            content_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            receipt_id=str(found.get("request_id", "")),
            credits=float(usage.get("credits", 0) or 0),
            latency_ms={"search": round(t_search, 1), "extract": round(t_extract, 1)},
            passage_sha256=sha256_text(passage) if passage else "",
        )
        atomic_write_text(cache, json.dumps(asdict(ev), sort_keys=True))
        return ev
    except Exception:
        return None


def latest_cached(institution: str) -> Evidence | None:
    """Newest cached evidence for an institution (refusal cards borrow its receipts)."""
    if not askcfg.CACHE_DIR.exists():
        return None
    hits = sorted(askcfg.CACHE_DIR.glob(f"*_{institution}_*.json"), reverse=True)
    for h in hits:
        try:
            return Evidence(**json.loads(h.read_text(encoding="utf-8")))
        except Exception:
            continue
    return None
