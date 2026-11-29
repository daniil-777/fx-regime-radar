"""Deterministic, causal, non-directional financial & macro news engine (`fxradar.docs.news`).

Capabilities & constitutional guarantees:
1. Two-tier allowlist enforcement (`validate_source_url(url, allow_news=True)`): accepts Tier-1
   official institutions (`source_tier="official_institution"`) and Tier-2 curated financial news
   outlets (`source_tier="financial_news"`), rejecting unapproved domains and unencrypted HTTP.
2. Event taxonomy (`NEWS_EVENT_TYPES`): deterministic headline-weighted (`2.5x`) classification
   across rate decisions, inflation prints, labor reports, FX intervention, financial stability,
   geopolitical shocks, fiscal policy, and general macro releases.
3. Entity resolution (`tag_entities`): maps currencies, all covered FX/EM/crypto pairs (including
   market jargon `cable`, `swissie`, `loonie`, `aussie`, `kiwi`, `fiber`), and all 14 official
   institutions (`ALL_CENTRAL_BANKS` + `BIS`, `IMF`, `EUROSTAT`, `BLS`, `BEA`).
4. Near-duplicate wire clustering (`cluster_news`): collapses syndicated wire rewrites via
   canonical URL + token/bigram shingle Jaccard similarity within `max_time_gap_hours`, electing
   `official_institution` > `financial_news` (then earliest publication) as `lead_item` so wire
   duplication never distorts mood aggregates.
5. Strict `as_of` causality & constitutional speech check: `summarize_news_mood` filters strictly
   by `as_of` (exact instant for timestamps, `17:00 America/New_York` close rule for dates) and
   verifies `summary_text` with `fxradar.narrate.check_narration` (zero price-direction words).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import pandas as pd

from fxradar import cb_lexicon, config, narrate
from fxradar.docs.ingest import parse_as_of_cutoff
from fxradar.docs.mood import EPS, DocMoodScorer
from fxradar.docs.schema import (
    DocumentRecord,
    InstitutionSpec,
    NewsSourceSpec,
    build_provenance_record,
    effective_date,
    effective_date_iso,
    extract_domain,
    parse_aware_datetime,
    sha256_text,
)
from fxradar.docs.sources import (
    INSTITUTIONS,
    normalize_institution,
    normalize_news_source,
    stamp_published_at,
    validate_source_url,
)
from fxradar.docs.understand import ALL_COVERED_PAIRS

NEWS_EVENT_TYPES: tuple[str, ...] = (
    "rate_decision",
    "inflation_print",
    "labor_report",
    "fx_intervention",
    "financial_stability",
    "geopolitical_shock",
    "fiscal_policy",
    "general_macro",
)

_TRACKING_QUERY_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "msclkid",
        "ocid",
        "mod",
        "ref",
        "taid",
    }
)

_EVENT_CUES: dict[str, tuple[tuple[str, float], ...]] = {
    "fx_intervention": (
        ("currency intervention", 5.5),
        ("fx intervention", 5.5),
        ("foreign exchange intervention", 5.5),
        ("intervened in the foreign exchange", 5.5),
        ("intervene in the foreign exchange", 5.0),
        ("minimum exchange rate", 5.0),
        ("rate check", 4.0),
        ("excessive currency volatility", 4.2),
        ("disorderly currency", 4.0),
    ),
    "rate_decision": (
        ("interest rate decision", 5.0),
        ("monetary policy decision", 5.0),
        ("policy rate", 3.5),
        ("federal funds rate", 4.5),
        ("bank rate", 4.0),
        ("deposit facility", 3.8),
        ("rate hike", 4.5),
        ("rate cut", 4.5),
        ("basis points", 3.2),
        ("leaves rates unchanged", 4.5),
        ("holds rates", 4.2),
        ("keeps rates", 4.2),
    ),
    "inflation_print": (
        ("consumer price index", 5.0),
        ("cpi inflation", 4.8),
        ("core cpi", 4.8),
        ("hicp", 4.8),
        ("pce price", 4.8),
        ("core pce", 4.8),
        ("producer price", 4.0),
        ("annual inflation", 4.2),
        ("headline inflation", 4.2),
        ("cpi", 3.5),
        ("disinflation", 3.2),
    ),
    "labor_report": (
        ("nonfarm payrolls", 5.5),
        ("payrolls", 4.5),
        ("unemployment rate", 4.8),
        ("jobless claims", 4.8),
        ("jobless rate", 4.5),
        ("employment report", 4.8),
        ("employment situation", 4.8),
        ("job openings", 4.0),
        ("wage growth", 3.5),
        ("labor market", 3.0),
        ("labour market", 3.0),
    ),
    "financial_stability": (
        ("financial stability", 4.8),
        ("liquidity strain", 4.8),
        ("funding stress", 4.8),
        ("bank run", 5.5),
        ("emergency liquidity", 5.2),
        ("transmission protection", 4.8),
        ("credit crunch", 4.8),
        ("contagion", 4.5),
        ("banking sector turmoil", 5.0),
        ("sovereign spread", 3.8),
        ("market dysfunction", 4.5),
    ),
    "geopolitical_shock": (
        ("sanctions", 4.5),
        ("tariff", 4.2),
        ("tariffs", 4.2),
        ("trade war", 4.5),
        ("geopolitical", 4.2),
        ("military conflict", 4.8),
        ("invasion", 4.8),
        ("embargo", 4.5),
        ("supply chain disruption", 3.5),
        ("energy shock", 4.2),
    ),
    "fiscal_policy": (
        ("fiscal budget", 4.5),
        ("mini-budget", 5.0),
        ("budget deficit", 4.5),
        ("debt ceiling", 5.0),
        ("treasury issuance", 4.2),
        ("gilt issuance", 4.2),
        ("fiscal stimulus", 4.5),
        ("government spending", 3.8),
        ("sovereign downgrade", 4.8),
        ("tax package", 3.8),
    ),
    "general_macro": (
        ("gdp growth", 3.5),
        ("gross domestic product", 3.8),
        ("pmi", 3.5),
        ("retail sales", 3.5),
        ("industrial production", 3.5),
        ("economic outlook", 2.8),
        ("central bank", 2.2),
    ),
}

_PAIR_SLANG_MAP: dict[str, str] = {
    "cable": "GBPUSD",
    "fiber": "EURUSD",
    "swissie": "USDCHF",
    "loonie": "USDCAD",
    "aussie": "AUDUSD",
    "kiwi": "NZDUSD",
    "chunnel": "EURGBP",
    "gopher": "USDJPY",
}

_CURRENCY_LEXICON: dict[str, tuple[str, ...]] = {
    "USD": ("u.s. dollar", "us dollar", "greenback", "dollar"),
    "EUR": ("eurozone", "euro area", "single currency", "euro"),
    "CHF": ("swiss franc", "franc"),
    "GBP": ("pound sterling", "british pound", "sterling"),
    "JPY": ("japanese yen", "yen"),
    "CAD": ("canadian dollar",),
    "AUD": ("australian dollar",),
    "NZD": ("new zealand dollar",),
    "SEK": ("swedish krona", "krona"),
    "MXN": ("mexican peso", "peso"),
    "BRL": ("brazilian real",),
    "ZAR": ("south african rand", "rand"),
    "PLN": ("polish zloty", "zloty"),
    "RUB": ("russian ruble", "ruble"),
    "BTC": ("bitcoin",),
    "ETH": ("ethereum", "ether"),
    "XRP": ("ripple",),
    "BNB": ("binance coin",),
    "ADA": ("cardano",),
}

_PRIMARY_PAIR_FOR_CCY: dict[str, str] = {
    "EUR": "EURUSD",
    "CHF": "USDCHF",
    "GBP": "GBPUSD",
    "JPY": "USDJPY",
    "CAD": "USDCAD",
    "AUD": "AUDUSD",
    "NZD": "NZDUSD",
    "SEK": "USDSEK",
    "MXN": "USDMXN",
    "BRL": "USDBRL",
    "ZAR": "USDZAR",
    "PLN": "USDPLN",
    "RUB": "USDRUB",
    "BTC": "BTC-USD",
    "ETH": "ETH-USD",
    "XRP": "XRP-USD",
    "BNB": "BNB-USD",
    "ADA": "ADA-USD",
}

_INSTITUTION_TEXT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FOMC", re.compile(r"\b(?:fomc|federal reserve|fed|powell)\b", re.IGNORECASE)),
    (
        "ECB",
        re.compile(r"\b(?:ecb|european central bank|governing council|lagarde)\b", re.IGNORECASE),
    ),
    ("SNB", re.compile(r"\b(?:snb|swiss national bank|schlegel|thomas jordan)\b", re.IGNORECASE)),
    (
        "BOE",
        re.compile(
            r"\b(?:boe|bank of england|monetary policy committee|mpc|andrew bailey|governor bailey)\b",
            re.IGNORECASE,
        ),
    ),
    ("BOJ", re.compile(r"\b(?:boj|bank of japan|kazuo ueda|governor ueda)\b", re.IGNORECASE)),
    ("BOC", re.compile(r"\b(?:boc|bank of canada|tiff macklem|governor macklem)\b", re.IGNORECASE)),
    (
        "RBA",
        re.compile(
            r"\b(?:rba|reserve bank of australia|michele bullock|governor bullock)\b", re.IGNORECASE
        ),
    ),
    (
        "RBNZ",
        re.compile(
            r"\b(?:rbnz|reserve bank of new zealand|adrian orr|governor orr)\b", re.IGNORECASE
        ),
    ),
    ("RIKSBANK", re.compile(r"\b(?:riksbank|sveriges riksbank|erik thed[eé]en)\b", re.IGNORECASE)),
    ("BIS", re.compile(r"\b(?:bis|bank for international settlements)\b", re.IGNORECASE)),
    ("IMF", re.compile(r"\b(?:imf|international monetary fund)\b", re.IGNORECASE)),
    ("EUROSTAT", re.compile(r"\b(?:eurostat)\b", re.IGNORECASE)),
    ("BLS", re.compile(r"\b(?:bls|bureau of labor statistics)\b", re.IGNORECASE)),
    ("BEA", re.compile(r"\b(?:bea|bureau of economic analysis)\b", re.IGNORECASE)),
]

_PAIR_REGEXES: list[tuple[str, re.Pattern[str]]] = []
for _p in ALL_COVERED_PAIRS:
    if "-" in _p:
        _a, _b = _p.split("-", 1)
        _PAIR_REGEXES.append((_p, re.compile(rf"\b{_a}\s*[/\-]\s*{_b}\b", re.IGNORECASE)))
    else:
        _a, _b = _p[:3], _p[3:]
        _PAIR_REGEXES.append((_p, re.compile(rf"\b{_a}\s*[/\-]?\s*{_b}\b", re.IGNORECASE)))

_CLUSTER_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "after",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "new",
        "of",
        "on",
        "or",
        "over",
        "said",
        "says",
        "that",
        "the",
        "their",
        "this",
        "to",
        "update",
        "was",
        "were",
        "will",
        "with",
    }
)


def canonicalize_url(url: str) -> str:
    """Normalize URL host/path and strip tracking query parameters & fragments for deduplication."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower().removeprefix("www.")
    port_suffix = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    path = re.sub(r"/+", "/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    kept_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    kept_qs.sort()
    query_str = urlencode(kept_qs)
    return urlunparse((scheme, f"{host}{port_suffix}", path, "", query_str, ""))


@dataclass(frozen=True)
class NewsItem:
    """Immutable, scored, entity-tagged financial or official news item."""

    item_id: str
    source: str
    source_tier: str
    title: str
    summary: str
    body: str
    url: str
    canonical_url: str
    domain: str
    published_at: str
    effective_date: str
    fetched_at: str
    sha256: str
    event_type: str
    event_confidence: float
    currencies: tuple[str, ...]
    covered_pairs: tuple[str, ...]
    institutions: tuple[str, ...]
    tone: float
    uncertainty: float
    stress_score: float
    stance_label: str

    def __post_init__(self) -> None:
        parse_aware_datetime(self.published_at)
        if self.event_type not in NEWS_EVENT_TYPES:
            raise ValueError(f"invalid event_type {self.event_type!r}")

    @property
    def pub_datetime(self) -> datetime:
        return parse_aware_datetime(self.published_at)

    @property
    def effective_timestamp(self) -> pd.Timestamp:
        return effective_date(self.published_at)

    @property
    def full_text(self) -> str:
        detail = self.body.strip() or self.summary.strip()
        if detail and detail != self.title.strip():
            return f"{self.title.strip()}\n\n{detail}"
        return self.title.strip()

    def to_document_record(self, *, artifact_path: str | None = None) -> DocumentRecord:
        text = self.full_text
        sha = sha256_text(text)
        dtype = "press_release" if self.source_tier == "official_institution" else "financial_news"
        art = artifact_path or (
            f"data/docs/{self.item_id}.json"
            if self.source_tier == "official_institution"
            else f"data/docs/news/{self.item_id}.json"
        )
        return DocumentRecord(
            doc_id=self.item_id,
            institution=self.source,
            doc_type=dtype,
            raw_doc_type=self.event_type,
            title=self.title,
            url=self.url,
            domain=self.domain,
            published_at=self.published_at,
            fetched_at=self.fetched_at,
            text=text,
            sha256=sha,
            source_tier=self.source_tier,
            artifact_path=art,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "source": self.source,
            "source_tier": self.source_tier,
            "title": self.title,
            "summary": self.summary,
            "body": self.body,
            "url": self.url,
            "canonical_url": self.canonical_url,
            "domain": self.domain,
            "published_at": self.published_at,
            "effective_date": self.effective_date,
            "fetched_at": self.fetched_at,
            "sha256": self.sha256,
            "event_type": self.event_type,
            "event_confidence": self.event_confidence,
            "currencies": list(self.currencies),
            "covered_pairs": list(self.covered_pairs),
            "institutions": list(self.institutions),
            "tone": self.tone,
            "uncertainty": self.uncertainty,
            "stress_score": self.stress_score,
            "stance_label": self.stance_label,
        }

    def to_provenance(self, *, as_of: str | None = None) -> dict[str, Any]:
        label = (
            "official policy communication"
            if self.source_tier == "official_institution"
            else "financial news report"
        )
        return build_provenance_record(
            kind="document_chunk",
            locator={
                "artifact": f"data/docs/news/{self.item_id}.json",
                "item_id": self.item_id,
                "source": self.source,
                "url": self.url,
                "sha256": self.sha256,
            },
            as_of=as_of or self.effective_date,
            retrieved_at=self.fetched_at,
            source_tier=self.source_tier,
            display_label=label,
        )


@dataclass(frozen=True)
class NewsCluster:
    """Deduplicated story cluster across wire services and official releases."""

    cluster_id: str
    event_type: str
    lead_item: NewsItem
    items: tuple[NewsItem, ...]
    item_count: int
    sources: tuple[str, ...]
    first_published_at: str
    latest_published_at: str
    currencies: tuple[str, ...]
    covered_pairs: tuple[str, ...]
    institutions: tuple[str, ...]
    mean_tone: float
    max_stress: float
    mean_uncertainty: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "event_type": self.event_type,
            "lead_item": self.lead_item.to_dict(),
            "items": [it.to_dict() for it in self.items],
            "item_count": self.item_count,
            "sources": list(self.sources),
            "first_published_at": self.first_published_at,
            "latest_published_at": self.latest_published_at,
            "currencies": list(self.currencies),
            "covered_pairs": list(self.covered_pairs),
            "institutions": list(self.institutions),
            "mean_tone": self.mean_tone,
            "max_stress": self.max_stress,
            "mean_uncertainty": self.mean_uncertainty,
        }


@dataclass(frozen=True)
class NewsMoodSnapshot:
    """Point-in-time non-directional macro/FX news mood summary over deduplicated story clusters."""

    as_of: str
    window_hours: float | None
    n_items: int
    n_clusters: int
    news_mood_index: float
    mean_tone: float
    uncertainty_intensity: float
    stress_intensity: float
    regime_shift_pressure: float
    event_counts: tuple[tuple[str, int], ...]
    pair_mentions: tuple[tuple[str, int], ...]
    institution_mentions: tuple[tuple[str, int], ...]
    top_clusters: tuple[NewsCluster, ...]
    summary_text: str
    disclaimer: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "window_hours": self.window_hours,
            "n_items": self.n_items,
            "n_clusters": self.n_clusters,
            "news_mood_index": self.news_mood_index,
            "mean_tone": self.mean_tone,
            "uncertainty_intensity": self.uncertainty_intensity,
            "stress_intensity": self.stress_intensity,
            "regime_shift_pressure": self.regime_shift_pressure,
            "event_counts": dict(self.event_counts),
            "pair_mentions": dict(self.pair_mentions),
            "institution_mentions": dict(self.institution_mentions),
            "top_clusters": [c.to_dict() for c in self.top_clusters],
            "summary_text": self.summary_text,
            "disclaimer": self.disclaimer,
        }

    def to_provenance(self, *, retrieved_at: str | None = None) -> dict[str, Any]:
        tier = (
            "official_institution"
            if self.top_clusters
            and all(c.lead_item.source_tier == "official_institution" for c in self.top_clusters)
            else "financial_news"
        )
        return build_provenance_record(
            kind="artifact_cell",
            locator={
                "artifact": "data/docs/news_mood_snapshot",
                "as_of": self.as_of,
                "n_clusters": self.n_clusters,
            },
            as_of=self.as_of,
            retrieved_at=retrieved_at,
            source_tier=tier,
            display_label="macro news mood summary",
        )


def classify_news_event(title: str, text: str = "") -> tuple[str, float]:
    """Classify `(title, text)` into `NEWS_EVENT_TYPES` with `2.5x` headline weight."""
    low_title = title.lower()
    low_body = text.lower()
    scores: dict[str, float] = {ev: 0.0 for ev in NEWS_EVENT_TYPES}

    for ev_type, cues in _EVENT_CUES.items():
        acc = 0.0
        for phrase, weight in cues:
            if phrase in low_title:
                acc += 2.5 * weight
            if low_body and phrase in low_body:
                acc += 1.0 * weight
        scores[ev_type] = acc

    best_ev = max(NEWS_EVENT_TYPES, key=lambda e: scores[e])
    best_score = scores[best_ev]
    if best_score <= 0.0:
        return "general_macro", 0.35

    total = sum(v for v in scores.values() if v > 0.0)
    conf = round(min(1.0, max(0.42, best_score / total)), 4)
    return best_ev, conf


def tag_entities(text: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Extract deterministic `(currencies, covered_pairs, institutions)` from `text`."""
    if not text or not text.strip():
        return (), (), ()

    low = text.lower()
    pairs_found: list[str] = []
    ccys_found: list[str] = []
    insts_found: list[str] = []

    # 1. Explicit pair codes (`EUR/USD`, `USDJPY`, `BTC-USD`) and FX market nicknames (`cable`)
    for pair_code, pat in _PAIR_REGEXES:
        if pat.search(text) and pair_code not in pairs_found:
            pairs_found.append(pair_code)
    for slang, pair_code in _PAIR_SLANG_MAP.items():
        if re.search(rf"\b{re.escape(slang)}\b", low) and pair_code not in pairs_found:
            pairs_found.append(pair_code)

    # Seed currencies from any explicitly matched pairs
    for pair_code in pairs_found:
        if "-" in pair_code:
            base, quote = pair_code.split("-", 1)
        else:
            base, quote = pair_code[:3], pair_code[3:]
        for c in (base, quote):
            if c not in ccys_found:
                ccys_found.append(c)

    # 2. Institutions (`ALL_CENTRAL_BANKS` + `BIS`, `IMF`, `EUROSTAT`, `BLS`, `BEA`)
    for inst_code, pat in _INSTITUTION_TEXT_PATTERNS:
        if pat.search(text) and inst_code not in insts_found:
            insts_found.append(inst_code)
            for inst_ccy in INSTITUTIONS[inst_code].currencies:
                # Single-currency central banks imply their home currency directly
                if len(INSTITUTIONS[inst_code].currencies) == 1 and inst_ccy not in ccys_found:
                    ccys_found.append(inst_ccy)

    # 3. Currency ISO codes (case-sensitive `CHF`, `JPY`) & unambiguous currency phrases
    for ccy, phrases in _CURRENCY_LEXICON.items():
        if ccy in ccys_found:
            continue
        if re.search(rf"\b{ccy}\b", text) or any(
            re.search(rf"\b{re.escape(p)}\b", low) for p in phrases
        ):
            ccys_found.append(ccy)

    # 4. Map non-USD currencies to their primary covered USD pair (and cross if two non-USD G10 hit)
    if "EUR" in ccys_found and "GBP" in ccys_found and "EURGBP" not in pairs_found:
        pairs_found.append("EURGBP")
    if "EUR" in ccys_found and "JPY" in ccys_found and "EURJPY" not in pairs_found:
        pairs_found.append("EURJPY")
    for ccy in ccys_found:
        primary_pair = _PRIMARY_PAIR_FOR_CCY.get(ccy)
        if primary_pair and primary_pair not in pairs_found:
            pairs_found.append(primary_pair)

    return tuple(ccys_found), tuple(pairs_found), tuple(insts_found)


def _normalize_item_published_at(
    published_at: date | datetime | str, spec: InstitutionSpec | NewsSourceSpec
) -> str:
    if isinstance(spec, InstitutionSpec):
        return stamp_published_at(spec.code, published_at)
    if isinstance(published_at, datetime):
        return parse_aware_datetime(published_at).replace(microsecond=0).isoformat()
    if isinstance(published_at, date):
        return datetime(
            published_at.year, published_at.month, published_at.day, 12, 0, tzinfo=UTC
        ).isoformat()
    if isinstance(published_at, str):
        txt = published_at.strip()
        if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
            d = date.fromisoformat(txt)
            return datetime(d.year, d.month, d.day, 12, 0, tzinfo=UTC).isoformat()
        return parse_aware_datetime(txt).replace(microsecond=0).isoformat()
    raise TypeError(f"unsupported published_at value: {published_at!r}")


def score_news_item(
    title: str,
    body: str = "",
    *,
    url: str,
    published_at: date | datetime | str,
    fetched_at: str | None = None,
    source: str | None = None,
    summary: str = "",
    scorer: DocMoodScorer | None = None,
) -> NewsItem:
    """Validate URL against the two-tier allowlist and score a news item (headline 2.0x weight)."""
    clean_title = re.sub(r"\s+", " ", title).strip()
    if not clean_title:
        raise ValueError("news title must be non-empty")

    spec = validate_source_url(url, allow_news=True)
    if source is not None:
        norm_news = normalize_news_source(source)
        norm_inst = normalize_institution(source)
        expected_code = norm_news or norm_inst
        if expected_code != spec.code:
            from fxradar.docs.sources import DisallowedSourceError  # noqa: PLC0415

            raise DisallowedSourceError(
                f"source {source!r} ({expected_code!r}) does not match URL publisher {spec.code!r}"
            )

    pub_iso = _normalize_item_published_at(published_at, spec)
    eff_iso = effective_date_iso(pub_iso)
    now_iso = fetched_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    clean_body = body.strip()
    clean_summary = summary.strip()
    detail_text = clean_body or clean_summary

    engine = scorer or DocMoodScorer()
    head_s = engine.score_text(clean_title)
    body_s = engine.score_text(detail_text) if detail_text else None

    # Headline carries 2.0x weight relative to body/summary
    h_tok = max(1, int(head_s["n_tokens"]))
    weighted_hawk = 2.0 * float(head_s["eff_hawk"])
    weighted_dove = 2.0 * float(head_s["eff_dove"])
    weighted_toks = 2.0 * float(h_tok)
    weighted_unc = 2.0 * float(head_s["uncertainty"]) * h_tok
    stress_val = float(head_s["stress_score"])

    if body_s is not None and int(body_s["n_tokens"]) > 0:
        b_tok = int(body_s["n_tokens"])
        weighted_hawk += float(body_s["eff_hawk"])
        weighted_dove += float(body_s["eff_dove"])
        weighted_toks += float(b_tok)
        weighted_unc += float(body_s["uncertainty"]) * b_tok
        stress_val = max(stress_val, 0.65 * stress_val + 0.35 * float(body_s["stress_score"]))

    hawk_d = weighted_hawk / weighted_toks
    dove_d = weighted_dove / weighted_toks
    tone = (
        float(max(-1.0, min(1.0, (hawk_d - dove_d) / (hawk_d + dove_d + EPS))))
        if (weighted_hawk + weighted_dove) > 0.0
        else 0.0
    )
    uncertainty = weighted_unc / weighted_toks
    stress_clipped = float(min(1.0, max(0.0, stress_val)))

    if tone >= 0.10:
        stance = "hawkish"
    elif tone <= -0.10:
        stance = "dovish"
    else:
        stance = "neutral"

    ev_type, ev_conf = classify_news_event(clean_title, detail_text)
    combined_for_tags = f"{clean_title}\n{detail_text}" if detail_text else clean_title
    ccys, pairs, insts = tag_entities(combined_for_tags)
    if isinstance(spec, InstitutionSpec) and spec.code not in insts:
        insts = (spec.code, *insts)

    canon_url = canonicalize_url(url)
    full_payload = f"{clean_title}\n\n{detail_text}".strip() if detail_text else clean_title
    sha = sha256_text(full_payload)
    pub_day = parse_aware_datetime(pub_iso).date().isoformat()
    item_id = f"{spec.code}_{pub_day}_{sha[:8]}"

    return NewsItem(
        item_id=item_id,
        source=spec.code,
        source_tier=spec.source_tier,
        title=clean_title,
        summary=clean_summary,
        body=clean_body,
        url=url,
        canonical_url=canon_url,
        domain=extract_domain(url),
        published_at=pub_iso,
        effective_date=eff_iso,
        fetched_at=now_iso,
        sha256=sha,
        event_type=ev_type,
        event_confidence=ev_conf,
        currencies=ccys,
        covered_pairs=pairs,
        institutions=insts,
        tone=round(tone, 6),
        uncertainty=round(uncertainty, 6),
        stress_score=round(stress_clipped, 6),
        stance_label=stance,
    )


def _item_shingles(item: NewsItem) -> frozenset[str]:
    """Build stopword-stripped unigram + title-bigram set for near-duplicate wire clustering."""
    t_toks = [t for t in cb_lexicon.tokenize(item.title) if t not in _CLUSTER_STOPWORDS]
    b_src = (item.summary or item.body)[:320]
    b_toks = [t for t in cb_lexicon.tokenize(b_src) if t not in _CLUSTER_STOPWORDS][:30]
    features = set(t_toks) | set(b_toks)
    for i in range(len(t_toks) - 1):
        features.add(f"{t_toks[i]}_{t_toks[i + 1]}")
    return frozenset(features)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


def _lead_sort_key(item: NewsItem) -> tuple[int, datetime, str]:
    # Official primary releases always take lead priority over wire coverage; ties go to earliest.
    tier_rank = 0 if item.source_tier == "official_institution" else 1
    return (tier_rank, item.pub_datetime, item.item_id)


def cluster_news(
    items: Iterable[NewsItem],
    *,
    similarity_threshold: float = 0.42,
    max_time_gap_hours: float = 48.0,
) -> list[NewsCluster]:
    """Group duplicate/syndicated wire stories into `NewsCluster` units deterministically."""
    ordered = sorted(items, key=lambda x: (x.pub_datetime, x.item_id))
    if not ordered:
        return []

    shingles = [_item_shingles(it) for it in ordered]
    max_gap_s = max_time_gap_hours * 3600.0

    groups: list[list[int]] = []
    for idx, item in enumerate(ordered):
        best_g = -1
        best_sim = -1.0
        for g_idx, member_idxs in enumerate(groups):
            # Exact canonical URL or content SHA-256 always merges regardless of shingle length
            if any(
                ordered[m].canonical_url == item.canonical_url or ordered[m].sha256 == item.sha256
                for m in member_idxs
            ):
                best_g = g_idx
                best_sim = 1.0
                break

            # Otherwise enforce `max_time_gap_hours` against the cluster's anchor time
            anchor_dt = ordered[member_idxs[0]].pub_datetime
            latest_dt = ordered[member_idxs[-1]].pub_datetime
            gap_s = min(
                abs((item.pub_datetime - anchor_dt).total_seconds()),
                abs((item.pub_datetime - latest_dt).total_seconds()),
            )
            if gap_s > max_gap_s:
                continue

            sim = max(_jaccard(shingles[idx], shingles[m]) for m in member_idxs)
            if sim >= similarity_threshold and sim > best_sim:
                best_sim = sim
                best_g = g_idx

        if best_g >= 0:
            groups[best_g].append(idx)
        else:
            groups.append([idx])

    clusters: list[NewsCluster] = []
    for member_idxs in groups:
        members = tuple(ordered[m] for m in member_idxs)
        lead = min(members, key=_lead_sort_key)
        sources = tuple(dict.fromkeys(m.source for m in members))
        ccys = tuple(dict.fromkeys(c for m in members for c in m.currencies))
        pairs = tuple(dict.fromkeys(p for m in members for p in m.covered_pairs))
        insts = tuple(dict.fromkeys(ins for m in members for ins in m.institutions))
        first_pub = min(m.published_at for m in members)
        last_pub = max(m.published_at for m in members)
        mean_tone = round(sum(m.tone for m in members) / len(members), 6)
        max_stress = round(max(m.stress_score for m in members), 6)
        mean_unc = round(sum(m.uncertainty for m in members) / len(members), 6)
        cid = f"cluster_{sha256_text(lead.canonical_url + '|' + first_pub)[:12]}"

        clusters.append(
            NewsCluster(
                cluster_id=cid,
                event_type=lead.event_type,
                lead_item=lead,
                items=members,
                item_count=len(members),
                sources=sources,
                first_published_at=first_pub,
                latest_published_at=last_pub,
                currencies=ccys,
                covered_pairs=pairs,
                institutions=insts,
                mean_tone=mean_tone,
                max_stress=max_stress,
                mean_uncertainty=mean_unc,
            )
        )

    clusters.sort(key=lambda c: (c.latest_published_at, c.cluster_id), reverse=True)
    return clusters


_EVENT_LABELS: dict[str, str] = {
    "rate_decision": "rate decisions",
    "inflation_print": "inflation releases",
    "labor_report": "labor market reports",
    "fx_intervention": "currency intervention notices",
    "financial_stability": "financial stability reports",
    "geopolitical_shock": "geopolitical developments",
    "fiscal_policy": "fiscal policy updates",
    "general_macro": "macroeconomic updates",
}


def summarize_news_mood(
    items: Iterable[NewsItem],
    *,
    as_of: str | date | datetime | pd.Timestamp | None = None,
    window_hours: float | None = None,
) -> NewsMoodSnapshot:
    """Summarize deduplicated macro/FX news mood strictly up to `as_of` (`check_narration` gated)."""
    all_items = list(items)
    if as_of is None:
        if all_items:
            max_dt = max(it.pub_datetime for it in all_items)
            instant: datetime | None = max_dt
            eff_day = effective_date(max_dt)
        else:
            instant = datetime.now(UTC)
            eff_day = effective_date(instant)
    else:
        instant, eff_day = parse_as_of_cutoff(as_of)

    as_of_label = (
        instant.replace(microsecond=0).isoformat()
        if instant is not None
        and isinstance(as_of, (datetime, str))
        and ("T" in str(as_of) or isinstance(as_of, datetime))
        else str(eff_day.date())
    )

    eligible: list[NewsItem] = []
    for it in all_items:
        if instant is not None:
            if it.pub_datetime > instant:
                continue
            if window_hours is not None and it.pub_datetime < instant - timedelta(
                hours=float(window_hours)
            ):
                continue
        else:
            if it.effective_timestamp > eff_day:
                continue
            if window_hours is not None:
                # Anchor date-only lookback window at 17:00 NY on `eff_day`
                from zoneinfo import ZoneInfo  # noqa: PLC0415

                ny_close = datetime(
                    eff_day.year,
                    eff_day.month,
                    eff_day.day,
                    17,
                    0,
                    tzinfo=ZoneInfo("America/New_York"),
                )
                if it.pub_datetime < ny_close - timedelta(hours=float(window_hours)):
                    continue
        eligible.append(it)

    if not eligible:
        empty_text = narrate.check_narration(
            f"No allowlisted macro news stories are recorded through {str(eff_day.date())}."
        )
        return NewsMoodSnapshot(
            as_of=as_of_label,
            window_hours=window_hours,
            n_items=0,
            n_clusters=0,
            news_mood_index=50.0,
            mean_tone=0.0,
            uncertainty_intensity=0.0,
            stress_intensity=0.0,
            regime_shift_pressure=0.0,
            event_counts=(),
            pair_mentions=(),
            institution_mentions=(),
            top_clusters=(),
            summary_text=empty_text,
            disclaimer=config.DISCLAIMER,
        )

    clusters = cluster_news(eligible)
    n_c = len(clusters)
    mean_tone = sum(c.mean_tone for c in clusters) / n_c
    unc_intensity = sum(c.mean_uncertainty for c in clusters) / n_c
    stress_intensity = sum(c.max_stress for c in clusters) / n_c
    tone_disp = (
        math.sqrt(sum((c.mean_tone - mean_tone) ** 2 for c in clusters) / n_c) if n_c >= 2 else 0.0
    )

    mood_idx = min(
        100.0,
        max(
            0.0,
            50.0 + 35.0 * mean_tone - 15.0 * math.tanh((unc_intensity + stress_intensity) / 0.15),
        ),
    )
    pressure = min(
        1.0,
        max(
            0.0,
            0.40 * math.tanh(abs(mean_tone) / 0.45)
            + 0.30 * math.tanh(tone_disp / 0.40)
            + 0.30 * math.tanh((unc_intensity + 0.5 * stress_intensity) / 0.08),
        ),
    )

    ev_counter = Counter(c.event_type for c in clusters)
    pair_counter = Counter(p for c in clusters for p in c.covered_pairs)
    inst_counter = Counter(ins for c in clusters for ins in c.institutions)

    top_ev_name = _EVENT_LABELS.get(ev_counter.most_common(1)[0][0], "macroeconomic updates")
    stance_word = (
        "hawkish" if mean_tone >= 0.10 else ("dovish" if mean_tone <= -0.10 else "neutral")
    )
    pressure_word = "low" if pressure < 0.25 else ("moderate" if pressure <= 0.55 else "elevated")
    top_pairs = [p for p, _ in pair_counter.most_common(3)]
    pair_clause = f" Active markets mentioned: {', '.join(top_pairs)}." if top_pairs else ""

    summary_text = narrate.check_narration(
        f"Across {n_c} deduplicated macro news stories ({len(eligible)} reports) through "
        f"{str(eff_day.date())}, communication mood stands at {mood_idx:.1f} out of 100 "
        f"({stance_word} policy tone {mean_tone:+.2f}), led by {top_ev_name}. "
        f"Non-directional regime-shift pressure is {pressure:.2f} ({pressure_word}).{pair_clause}"
    )

    return NewsMoodSnapshot(
        as_of=as_of_label,
        window_hours=window_hours,
        n_items=len(eligible),
        n_clusters=n_c,
        news_mood_index=round(mood_idx, 4),
        mean_tone=round(mean_tone, 6),
        uncertainty_intensity=round(unc_intensity, 6),
        stress_intensity=round(stress_intensity, 6),
        regime_shift_pressure=round(pressure, 6),
        event_counts=tuple(ev_counter.most_common()),
        pair_mentions=tuple(pair_counter.most_common()),
        institution_mentions=tuple(inst_counter.most_common()),
        top_clusters=tuple(clusters[:5]),
        summary_text=summary_text,
        disclaimer=config.DISCLAIMER,
    )
