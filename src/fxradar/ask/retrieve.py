"""Official-document retrieval: daily cache -> local `data/cb/*.json` -> allow-listed Tavily.

Audit QA-02 fix:
* When custom `search`/`extract` callables are passed (unit tests), runs them unchanged.
* When `search is None`, checks the daily cache first, then searches the local repository of
  official central-bank statements (`data/cb/*.json`) deterministically (BM25 + recency +
  institution + doc_type, extracting exact `published_at`, verbatim best passage, `sha256`, and
  allow-listed domain) BEFORE optionally calling Tavily when `TAVILY_API_KEY` is configured.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

from fxradar import config as fxconfig
from fxradar.ask import config as askcfg
from fxradar.ask.rules import Route
from fxradar.cb_features import effective_date as cb_effective_date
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


def _score_lexicon_mood(text: str) -> str:
    """Read-only deterministic tone tag from frozen `data/lexicon/{hawkish,dovish}.txt` if present."""
    lex_dir = fxconfig.ROOT / "data" / "lexicon"
    hawk_path = lex_dir / "hawkish.txt"
    dove_path = lex_dir / "dovish.txt"
    if not hawk_path.exists() or not dove_path.exists():
        return ""
    try:
        hawks = [
            ln.strip().lower()
            for ln in hawk_path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")
        ]
        doves = [
            ln.strip().lower()
            for ln in dove_path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")
        ]
        low = text.lower()
        h_hits = sum(1 for phrase in hawks if phrase in low)
        d_hits = sum(1 for phrase in doves if phrase in low)
        if h_hits > d_hits + 1:
            return "hawkish"
        if d_hits > h_hits + 1:
            return "dovish"
        return "neutral"
    except Exception:
        return ""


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


def _search_local_cb(
    route: Route,
    *,
    query: str | None = None,
    cb_dir: Path | None = None,
    as_of: str | None = None,
) -> Evidence | None:
    """Deterministic BM25 + recency + institution + doc_type search over local `data/cb/*.json`."""
    t0 = time.perf_counter()
    folder = _resolve_cb_dir(cb_dir)
    if not folder.exists():
        return None

    # Note: local statements are Monetary Policy Statements / Decisions / Press Releases / Summaries;
    # explicit `minutes` or `speech` requests only match local docs that carry that type unless no
    # stricter type exists.
    if route.doc_type in {"minutes", "speech"}:
        wanted_types: set[str] | None = {route.doc_type}
    else:
        wanted_types = None

    wanted_bank = _INST_TO_CB_BANK.get(route.institution) if route.institution != "none" else None
    cutoff_dt: datetime | None = None
    cutoff_eff_day: pd.Timestamp | None = None
    if as_of:
        if "T" in as_of:
            parsed_as_of = datetime.fromisoformat(as_of)
            if parsed_as_of.tzinfo is None:
                parsed_as_of = parsed_as_of.replace(tzinfo=UTC)
            cutoff_dt = parsed_as_of
        else:
            cutoff_eff_day = pd.Timestamp(as_of).normalize()

    candidates: list[tuple[datetime, dict]] = []
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json" or path.name.startswith("._"):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        bank = str(doc.get("bank") or "")
        text = str(doc.get("text") or "").strip()
        url = str(doc.get("url") or "")
        pub_raw = str(doc.get("published_at") or "")
        if not text or not url or not pub_raw:
            continue
        if wanted_bank and bank.upper() != wanted_bank.upper():
            continue
        doc_type_val = str(doc.get("type") or "").lower()
        if wanted_types is not None and not any(wt in doc_type_val for wt in wanted_types):
            continue
        try:
            domain = url.split("/")[2].removeprefix("www.")
        except IndexError:
            continue
        if domain not in ALLOWLIST:
            continue
        try:
            pub_dt = datetime.fromisoformat(pub_raw)
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=UTC)
        except ValueError:
            continue
        if cutoff_dt is not None and pub_dt > cutoff_dt:
            continue
        if cutoff_eff_day is not None and cb_effective_date(pub_dt) > cutoff_eff_day:
            continue
        candidates.append((pub_dt, doc))

    if not candidates:
        return None

    newest_dt = max(dt for dt, _ in candidates)
    if route.window in _WINDOW_DAYS and query is None:
        win_days = _WINDOW_DAYS[route.window]
        ref_dt = (
            cutoff_dt
            if cutoff_dt is not None
            else (
                datetime(
                    cutoff_eff_day.year,
                    cutoff_eff_day.month,
                    cutoff_eff_day.day,
                    23,
                    59,
                    59,
                    tzinfo=UTC,
                )
                if cutoff_eff_day is not None
                else newest_dt
            )
        )
        windowed = [
            (dt, d)
            for dt, d in candidates
            if (ref_dt - dt.astimezone(UTC)) <= timedelta(days=win_days)
        ]
        if windowed:
            candidates = windowed
        elif route.window == "today":
            return None

    # Detect explicit year / month mentions in query (e.g. "June", "March 2025", "2024")
    year_mentions = set(re.findall(r"\b(20\d{2})\b", query or ""))
    month_names = {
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
    q_low = (query or "").lower()
    mentioned_months = {m_num for m_name, m_num in month_names.items() if m_name in q_low}

    # Extract topical query terms strictly from user query (excluding generic CB/routing words
    # and date tokens) so generic "What did the ECB decide?" queries rank by recency rather than
    # matching boilerplate density on older 2020 statements.
    q_terms = [
        t
        for t in (_tokenize(query) if query else [])
        if t not in _GENERIC_CB_BOILERPLATE and t not in month_names and t not in year_mentions
    ]

    doc_tokens = [_tokenize(d["text"]) for _, d in candidates]
    n_docs = len(candidates)
    avgdl = max(1.0, sum(len(toks) for toks in doc_tokens) / n_docs)
    df_counts: dict[str, int] = {}
    for toks in doc_tokens:
        for term in set(toks):
            df_counts[term] = df_counts.get(term, 0) + 1

    k1 = 1.5
    b = 0.75
    best_idx = 0
    best_score = -1e9
    for idx, ((pub_dt, doc), toks) in enumerate(zip(candidates, doc_tokens, strict=True)):
        bm25 = 0.0
        if q_terms:
            tf_map: dict[str, int] = {}
            for t in toks:
                tf_map[t] = tf_map.get(t, 0) + 1
            dl = max(1, len(toks))
            for qt in q_terms:
                tf = tf_map.get(qt, 0)
                if tf == 0:
                    continue
                df_t = df_counts.get(qt, 0)
                idf = math.log(1.0 + (n_docs - df_t + 0.5) / (df_t + 0.5))
                denom = tf + k1 * (1.0 - b + b * (dl / avgdl))
                bm25 += idf * (tf * (k1 + 1.0)) / denom

        # Saturated BM25 keeps multi-term rare topic queries decisive while preventing boilerplate
        # frequency from swamping recency on generic "latest decision" queries.
        bm25_norm = 6.0 * (bm25 / (bm25 + 4.0)) if bm25 > 0.0 else 0.0
        age_days = max(0.0, (newest_dt - pub_dt).total_seconds() / 86400.0)
        recency = 4.0 * math.exp(-age_days / 180.0)

        date_bonus = 0.0
        if str(pub_dt.year) in year_mentions:
            date_bonus += 8.0
        if pub_dt.month in mentioned_months:
            date_bonus += 6.0

        doc_type_bonus = (
            1.5
            if route.doc_type != "none" and route.doc_type in str(doc.get("type", "")).lower()
            else 0.0
        )
        total = bm25_norm + recency + date_bonus + doc_type_bonus
        if (total, pub_dt) > (best_score, candidates[best_idx][0]):
            best_score = total
            best_idx = idx

    chosen_dt, chosen_doc = candidates[best_idx]
    raw_text = str(chosen_doc["text"])
    url = str(chosen_doc["url"])
    domain = url.split("/")[2].removeprefix("www.")
    sha = str(chosen_doc.get("sha256") or hashlib.sha256(raw_text.encode("utf-8")).hexdigest())
    pub_iso = str(chosen_doc.get("published_at") or chosen_dt.isoformat())
    bank_label = _INSTITUTION_NAMES.get(route.institution) or str(chosen_doc.get("bank") or "")
    doc_label = str(chosen_doc.get("type") or "statement").replace("_", " ")
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return Evidence(
        url=url,
        domain=domain,
        title=f"{bank_label} — {doc_label} ({chosen_dt.strftime('%Y-%m-%d')})",
        seen_date=chosen_dt.strftime("%d %b %Y"),
        passage=pick_passage(raw_text, route, query=query),
        content_sha256=sha,
        receipt_id=f"local-{chosen_doc.get('bank', 'cb').lower()}-{chosen_dt.strftime('%Y%m%d')}",
        credits=0.0,
        latency_ms={"search": elapsed_ms, "extract": 0.0, "source": "local_cb"},
        published_at=pub_iso,
        mood=_score_lexicon_mood(raw_text),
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
    """One allow-listed search (local `data/cb/*.json` first when live, then Tavily), per-day cache."""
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
        ev = Evidence(
            url=top["url"],
            domain=domain,
            title=top.get("title", ""),
            seen_date=datetime.now(UTC).strftime("%d %b %Y"),
            passage=pick_passage(raw, route, query=query),
            content_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            receipt_id=str(found.get("request_id", "")),
            credits=float(usage.get("credits", 0) or 0),
            latency_ms={"search": round(t_search, 1), "extract": round(t_extract, 1)},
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
