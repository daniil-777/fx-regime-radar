"""Official-document retrieval: daily cache -> local `fxradar.docs` index -> `TavilyClient`.

Audit QA-02 + Wave 5 integration:
* Preserves 100% backwards compatibility (`ALLOWLIST`, `Evidence`, `build_search_payload`,
  `pick_passage`, `find_official`, `latest_cached`).
* Deduplicates tokenization/stopwords via `fxradar.docs.search` and executes `_search_local_cb`
  directly over `DocumentSearchIndex.search(as_of=...)` (`O(log N)` causal prefix for both date and
  timestamp `as_of`, zero index rebuilds).
* When `search` and `extract` test doubles are omitted, delegates the live network fallback (only
  when local search returns `None` AND `as_of` is not historical) to `fxradar.docs.tavily.TavilyClient`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fxradar import cb_lexicon
from fxradar import config as fxconfig
from fxradar.ask import config as askcfg
from fxradar.ask.rules import Route
from fxradar.docs.ingest import load_all_documents
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.schema import DocumentRecord, SearchHit, sha256_text
from fxradar.docs.search import _STOPWORDS, DocumentSearchIndex
from fxradar.docs.understand import extract_facts
from fxradar.external.atomic import atomic_write_text

log = logging.getLogger(__name__)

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
_EXTRA_QUERY_STOPWORDS = frozenset({"what", "did", "does", "say", "said", "about", "last"})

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
    source_tier: str = "official_institution"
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
        qhash = hashlib.sha256(raw_key.encode()).hexdigest()[:12]
        return (
            askcfg.CACHE_DIR
            / f"{day}_{route.institution}_{route.doc_type}_{route.window}_{qhash}.json"
        )
    return askcfg.CACHE_DIR / f"{day}_{route.institution}_{route.doc_type}_{route.window}.json"


def _tokenize(text: str) -> list[str]:
    return [
        t
        for t in cb_lexicon.tokenize(text)
        if len(t) >= 2 and t not in _STOPWORDS and t not in _EXTRA_QUERY_STOPWORDS
    ]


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

_MAX_LOCAL_INDEX_CACHE = 8
_MAX_FACTS_CACHE = 256

_LOCAL_INDEX_CACHE: OrderedDict[
    tuple[Any, ...],
    tuple[DocumentSearchIndex, dict[str, DocumentRecord], dict[str, str]],
] = OrderedDict()
_FACTS_CACHE: OrderedDict[tuple[str, str], list[dict[str, Any]]] = OrderedDict()


def clear_caches() -> None:
    """Clear bounded in-process LRU caches for local search indices and extracted facts."""
    _LOCAL_INDEX_CACHE.clear()
    _FACTS_CACHE.clear()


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
        except Exception as exc:
            log.debug("skipping unreadable CB JSON %s: %s", path, exc)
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
        except Exception as exc:
            log.debug("skipping invalid DocumentRecord in %s: %s", path, exc)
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
        _LOCAL_INDEX_CACHE.move_to_end(cache_key)
        return cached

    if idx_path.exists():
        all_recs = load_all_documents(cb_dir=folder, docs_dir=docs_dir)
        records = [
            r for r in all_recs if r.domain in ALLOWLIST and r.source_tier == "official_institution"
        ]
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
    _LOCAL_INDEX_CACHE.move_to_end(cache_key)
    while len(_LOCAL_INDEX_CACHE) > _MAX_LOCAL_INDEX_CACHE:
        _LOCAL_INDEX_CACHE.popitem(last=False)
    return bundle


def _get_doc_facts(rec: DocumentRecord) -> list[dict[str, Any]]:
    key = (rec.doc_id, rec.sha256)
    cached = _FACTS_CACHE.get(key)
    if cached is not None:
        _FACTS_CACHE.move_to_end(key)
        return list(cached)
    extracted = [_fact_to_dict(f) for f in extract_facts(rec)]
    _FACTS_CACHE[key] = extracted
    _FACTS_CACHE.move_to_end(key)
    while len(_FACTS_CACHE) > _MAX_FACTS_CACHE:
        _FACTS_CACHE.popitem(last=False)
    return list(extracted)


def _filter_hits_by_calendar_mentions(
    hits: list[SearchHit],
    rec_by_id: dict[str, DocumentRecord],
    year_mentions: set[str],
    mentioned_months: set[int],
) -> list[SearchHit]:
    if not year_mentions and not mentioned_months:
        return hits
    matched = [
        h
        for h in hits
        if (not year_mentions or str(rec_by_id[h.doc_id].pub_date.year) in year_mentions)
        and (not mentioned_months or rec_by_id[h.doc_id].pub_date.month in mentioned_months)
    ]
    return matched if matched else hits


def _search_local_cb(
    route: Route,
    *,
    query: str | None = None,
    cb_dir: Path | None = None,
    as_of: str | None = None,
) -> Evidence | None:
    """Deterministic `fxradar.docs` search + mood + fact extraction without index rebuilds."""
    t0 = time.perf_counter()
    folder = _resolve_cb_dir(cb_dir)
    if not folder.exists():
        return None

    index, rec_by_id, stored_sha = _get_local_search_index(folder)
    if index.n_documents == 0:
        return None

    inst_filter = _INST_TO_CB_BANK.get(route.institution) if route.institution != "none" else None
    if route.doc_type in {"minutes", "speech"}:
        dtype_candidates: tuple[str | None, ...] = (route.doc_type,)
    elif route.doc_type == "decision":
        # Prefer formal monetary-policy decision statements before falling back to press releases
        # or short RSS title-only interview stubs (fixes QA-02 short-header ECB passage).
        dtype_candidates = ("monetary_policy_statement", None)
    else:
        dtype_candidates = (None,)

    as_of_clean = as_of.strip() if isinstance(as_of, str) and as_of.strip() else None
    if as_of_clean is not None:
        search_as_of: str | None = as_of_clean
    else:
        search_as_of = max((r.effective_date_str for r in rec_by_id.values()), default=None)

    year_mentions = set(re.findall(r"\b(20\d{2})\b", query or ""))
    q_low = (query or "").lower()
    mentioned_months = {m_num for m_name, m_num in _MONTH_NAMES.items() if m_name in q_low}
    has_calendar_mention = bool(year_mentions or mentioned_months)
    pool_k = max(50, index.n_documents * 2) if has_calendar_mention else 20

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

    def _run_search(q_str: str, win: str | None, dtype: str | None) -> list[SearchHit]:
        raw_hits = index.search(
            q_str,
            as_of=search_as_of,
            institution=inst_filter,
            doc_type=dtype,
            window=win,
            top_k=pool_k,
            max_chunks_per_doc=2,
        )
        if not raw_hits:
            return []
        if has_calendar_mention:
            cal_hits = [
                h
                for h in raw_hits
                if (not year_mentions or str(rec_by_id[h.doc_id].pub_date.year) in year_mentions)
                and (not mentioned_months or rec_by_id[h.doc_id].pub_date.month in mentioned_months)
            ]
            if cal_hits:
                return cal_hits
            # If `q_str` had topical terms that missed the requested month/year doc, check `""` on
            # the causal pool first before falling back outside the requested month/year.
            if q_str:
                browse_hits = index.search(
                    "",
                    as_of=search_as_of,
                    institution=inst_filter,
                    doc_type=dtype,
                    window=win,
                    top_k=pool_k,
                    max_chunks_per_doc=2,
                )
                cal_browse = [
                    h
                    for h in browse_hits
                    if (
                        not year_mentions or str(rec_by_id[h.doc_id].pub_date.year) in year_mentions
                    )
                    and (
                        not mentioned_months
                        or rec_by_id[h.doc_id].pub_date.month in mentioned_months
                    )
                ]
                if cal_browse:
                    return cal_browse
        return _filter_hits_by_calendar_mentions(
            raw_hits, rec_by_id, year_mentions, mentioned_months
        )

    def _is_substantive(hit: SearchHit) -> bool:
        passage_clean = hit.passage.strip()
        if len(passage_clean) <= 40:
            return False
        title_clean = rec_by_id[hit.doc_id].title.strip().lower()
        return passage_clean.lower() != title_clean

    hits: list[SearchHit] = []
    for dtype in dtype_candidates:
        cand = _run_search(clean_query, window_arg, dtype)
        if not cand and clean_query:
            cand = _run_search("", window_arg, dtype)
        if not cand and window_arg is not None and route.window != "today":
            cand = _run_search(clean_query, None, dtype)
            if not cand and clean_query:
                cand = _run_search("", None, dtype)
        if cand:
            hits = cand
            if any(_is_substantive(h) for h in hits):
                break

    if not hits:
        return None

    top_hit = next((h for h in hits if _is_substantive(h)), hits[0])
    rec = rec_by_id[top_hit.doc_id]
    reading = top_hit.mood or index.scorer.score_document(rec)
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
        source_tier=top_hit.source_tier,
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
    """One allow-listed search (local `fxradar.docs` corpus first when live, then `TavilyClient`)."""
    day = day or datetime.now(UTC).strftime("%Y%m%d")
    cache = _cache_path(route, day, query=query, as_of=as_of)
    if cache.exists():
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
            stored["latency_ms"] = {**stored.get("latency_ms", {}), "cache_hit": True}
            return Evidence(**stored)
        except Exception as exc:
            log.debug("ignoring unreadable daily evidence cache %s: %s", cache, exc)
    try:
        # 1. When no test double is injected, search committed local central-bank statements first!
        if search is None and extract is None:
            local_ev = _search_local_cb(route, query=query, cb_dir=cb_dir, as_of=as_of)
            if local_ev is not None:
                return local_ev
            from fxradar.docs.retriever import is_historical_as_of
            from fxradar.docs.tavily import TavilyClient, TavilySearchRequest

            # Never call live Tavily on historical `as_of` queries!
            if is_historical_as_of(as_of):
                return None

            client = TavilyClient(timeout_s=float(askcfg.SEARCH_TIMEOUT_S))
            if not client.is_configured:
                return None
            payload_spec = build_search_payload(route)
            req = TavilySearchRequest(
                query=payload_spec["query"],
                topic=payload_spec["topic"],
                search_depth=payload_spec["search_depth"],
                max_results=payload_spec["max_results"],
                include_domains=tuple(ALLOWLIST),
                time_range=payload_spec.get("time_range"),
                include_raw_content=False,
                include_answer=False,
            )
            s_resp = client.search(req, use_cache=False)
            if not s_resp.results:
                return None
            top_item = s_resp.results[0]
            e_resp = client.extract(
                [top_item.url],
                allowed_domains=ALLOWLIST,
                extract_depth="basic",
                use_cache=False,
            )
            raw_txt = e_resp.results.get(top_item.url, "") or top_item.best_text
            if not raw_txt:
                return None
            passage = pick_passage(raw_txt, route, query=query)
            ev = Evidence(
                url=top_item.url,
                domain=top_item.domain,
                title=top_item.title,
                seen_date=datetime.now(UTC).strftime("%d %b %Y"),
                passage=passage,
                content_sha256=hashlib.sha256(raw_txt.encode()).hexdigest(),
                receipt_id=s_resp.request_id,
                credits=round(s_resp.credits + e_resp.credits, 4),
                latency_ms={
                    "search": round(s_resp.latency_ms, 1),
                    "extract": round(e_resp.latency_ms, 1),
                },
                published_at=top_item.published_at,
                passage_sha256=sha256_text(passage) if passage else "",
                source_tier=top_item.source_tier,
            )
            atomic_write_text(cache, json.dumps(asdict(ev), sort_keys=True))
            return ev

        # 2. Injected unit-test double path (`FakeTavily`): preserved 100% unchanged!
        payload = build_search_payload(route)
        t0 = time.perf_counter()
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
    except Exception as exc:
        log.debug("official retrieval failed for %s: %s", route.institution, exc)
        return None


def latest_cached(institution: str) -> Evidence | None:
    """Newest cached evidence for an institution (refusal cards borrow its receipts)."""
    if not askcfg.CACHE_DIR.exists():
        return None
    hits = sorted(askcfg.CACHE_DIR.glob(f"*_{institution}_*.json"), reverse=True)
    for h in hits:
        try:
            return Evidence(**json.loads(h.read_text(encoding="utf-8")))
        except Exception as exc:
            log.debug("skipping unreadable cached evidence %s: %s", h, exc)
            continue
    return None
