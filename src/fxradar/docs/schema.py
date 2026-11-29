"""Typed, immutable data contracts for `fxradar.docs` (document understanding & market mood).

Constitutional invariants enforced here:
1. Every `DocumentRecord` and `ContextualChunk` carries SHA-256 content hashes over verbatim text
   so passage and document receipts remain verifiable years later.
2. Point-in-time causality follows the 17:00 America/New_York FX close rule (`effective_date`):
   any document published at or after 17:00 New York belongs to the next calendar day.
3. Provenance receipts (`to_provenance`) conform strictly to `fxradar.answer_packs.validate_provenance`
   with human-readable labels free of internal identifiers or machinery vocabulary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd

from fxradar import answer_packs
from fxradar.cb_text import DEPLOY_DATE

FX_CLOSE_ZONE = "America/New_York"
FX_CLOSE_HOUR = 17

SECTION_TYPES: tuple[str, ...] = (
    "decision",
    "inflation",
    "growth_labor",
    "financial_stability",
    "forward_guidance",
    "dissent_vote",
    "boilerplate",
)

FACT_TYPES: tuple[str, ...] = (
    "rate_level",
    "rate_move_bps",
    "vote_split",
    "currency_mention",
    "pair_mention",
    "policy_horizon",
    "macro_indicator",
    "fx_intervention",
    "speaker_attribution",
)

STANCE_LABELS: tuple[str, ...] = ("hawkish", "dovish", "neutral")

_CB_DOC_TYPE_LABELS: dict[str, str] = {
    "fomc_statement": "monetary_policy_statement",
    "monetary_policy_decisions": "monetary_policy_statement",
    "monetary_policy_assessment": "monetary_policy_statement",
    "monetary_policy_summary": "monetary_policy_statement",
}


def sha256_bytes(data: bytes) -> str:
    """Hex-encoded SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Hex-encoded SHA-256 digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_aware_datetime(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp or datetime, requiring explicit timezone awareness."""
    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, str):
        norm = value.strip()
        if norm.endswith("Z"):
            norm = norm[:-1] + "+00:00"
        ts = datetime.fromisoformat(norm)
    else:
        raise TypeError(f"expected ISO string or datetime, got {type(value).__name__}")
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError(f"published_at must be timezone-aware, got {value!r}")
    return ts


def effective_date(published_at: str | datetime) -> pd.Timestamp:
    """First calendar date whose 17:00 America/New_York FX close occurs AFTER publication.

    A document published before 17:00 New York is known by that day's FX close (`day`).
    A document published at or after 17:00 New York is attributed to `day + 1`, and weekend or
    holiday dates roll forward naturally when aligned via backward as-of joins on trading days.
    """
    ts = parse_aware_datetime(published_at)
    ny = ts.astimezone(ZoneInfo(FX_CLOSE_ZONE))
    day = pd.Timestamp(ny.date())
    if (ny.hour, ny.minute, ny.second, ny.microsecond) >= (FX_CLOSE_HOUR, 0, 0, 0):
        day += pd.Timedelta(days=1)
    return day


def effective_date_iso(published_at: str | datetime) -> str:
    """ISO `YYYY-MM-DD` string of `effective_date(published_at)`."""
    return str(effective_date(published_at).date())


def extract_domain(url: str) -> str:
    """Lower-case hostname stripped of leading `www.`."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    return host.removeprefix("www.")


def _sanitize_display_label(label: str) -> str:
    """Ensure a display label satisfies `answer_packs.validate_provenance` rules."""
    cleaned = label.strip().replace("_", " ")
    for suffix in (".json", ".parquet"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned or "official policy communication"


def build_provenance_record(
    *,
    kind: str,
    locator: dict[str, Any],
    as_of: str,
    retrieved_at: str | None = None,
    source_tier: str = "official_institution",
    display_label: str = "official policy communication",
    context_version: str | None = None,
    registry_version: str = "1",
    model_tag: str | None = None,
) -> dict[str, Any]:
    """Construct a provenance receipt passing `fxradar.answer_packs.validate_provenance`."""
    ts_retrieved = retrieved_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctx_ver = context_version or as_of
    mdl = model_tag or f"{answer_packs.MODEL_ID}@{answer_packs.MODEL_VERSION}"
    return {
        "provenance_version": answer_packs.PROVENANCE_VERSION,
        "kind": kind,
        "locator": dict(locator),
        "as_of": str(as_of),
        "retrieved_at": str(ts_retrieved),
        "source_tier": str(source_tier),
        "display_label": _sanitize_display_label(display_label),
        "versions": {
            "context": str(ctx_ver),
            "registry": str(registry_version),
            "prompt": answer_packs.PROMPT_VERSION,
            "gate_rules": answer_packs.GATE_RULES_VERSION,
            "model": str(mdl),
            "voice": answer_packs.VOICE_ID,
            "provenance": answer_packs.PROVENANCE_VERSION,
        },
    }


@dataclass(frozen=True)
class InstitutionSpec:
    """Allow-listed official monetary or statistical publisher specification."""

    code: str
    name: str
    primary_domain: str
    allowed_domains: tuple[str, ...]
    default_pub_time: str
    timezone: str
    currencies: tuple[str, ...]
    supported_doc_types: tuple[str, ...]
    feed_urls: tuple[str, ...] = ()
    is_central_bank: bool = True
    source_tier: str = "official_institution"


@dataclass(frozen=True)
class NewsSourceSpec:
    """Allow-listed financial & macro news publisher specification (strictly separate tier)."""

    code: str
    name: str
    primary_domain: str
    allowed_domains: tuple[str, ...]
    source_tier: str = "financial_news"
    region: str = "global"


@dataclass(frozen=True)
class DocumentRecord:
    """Immutable, content-addressed official document record."""

    doc_id: str
    institution: str
    doc_type: str
    title: str
    url: str
    domain: str
    published_at: str
    fetched_at: str
    text: str
    sha256: str
    raw_doc_type: str = ""
    source_tier: str = "official_institution"
    etag: str | None = None
    last_modified: str | None = None
    artifact_path: str = "data/cb"

    def __post_init__(self) -> None:
        parse_aware_datetime(self.published_at)
        expected = sha256_text(self.text)
        if self.sha256 != expected:
            raise ValueError(
                f"DocumentRecord sha256 mismatch for {self.doc_id!r}: "
                f"got {self.sha256!r}, expected {expected!r}"
            )

    @property
    def pub_datetime(self) -> datetime:
        return parse_aware_datetime(self.published_at)

    @property
    def pub_date(self) -> date:
        return self.pub_datetime.date()

    @property
    def effective_timestamp(self) -> pd.Timestamp:
        return effective_date(self.published_at)

    @property
    def effective_date_str(self) -> str:
        return str(self.effective_timestamp.date())

    def is_post_deploy(self, deploy_date: date = DEPLOY_DATE) -> bool:
        """True only if published on or after the live ledger deploy date (2026-08-17)."""
        return self.pub_date >= deploy_date and self.effective_timestamp.date() >= deploy_date

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "institution": self.institution,
            "doc_type": self.doc_type,
            "raw_doc_type": self.raw_doc_type or self.doc_type,
            "title": self.title,
            "url": self.url,
            "domain": self.domain,
            "published_at": self.published_at,
            "fetched_at": self.fetched_at,
            "text": self.text,
            "sha256": self.sha256,
            "source_tier": self.source_tier,
            "etag": self.etag,
            "last_modified": self.last_modified,
            "artifact_path": self.artifact_path,
        }

    def to_cb_doc(self) -> dict[str, Any]:
        """Convert to the legacy `data/cb/<BANK>_<DATE>.json` dictionary shape."""
        return {
            "bank": self.institution,
            "type": self.raw_doc_type or self.doc_type,
            "url": self.url,
            "published_at": self.published_at,
            "fetched_at": self.fetched_at,
            "text": self.text,
            "sha256": self.sha256,
        }

    @classmethod
    def from_cb_doc(
        cls, doc: Mapping[str, Any], *, artifact_path: str | None = None
    ) -> DocumentRecord:
        """Load one `data/cb/<BANK>_<YYYY-MM-DD>.json` record without altering text or sha256."""
        bank = str(doc["bank"]).upper()
        raw_type = str(doc.get("type") or "monetary_policy_statement")
        canonical_type = _CB_DOC_TYPE_LABELS.get(raw_type, raw_type)
        pub_at = str(doc["published_at"])
        pub_day = parse_aware_datetime(pub_at).date().isoformat()
        doc_id = f"{bank}_{pub_day}"
        url = str(doc.get("url") or "")
        domain = extract_domain(url)
        text = str(doc["text"])
        sha = str(doc.get("sha256") or sha256_text(text))
        fetched = str(doc.get("fetched_at") or pub_at)
        title = f"{bank} {raw_type.replace('_', ' ')} ({pub_day})"
        art = artifact_path or f"data/cb/{doc_id}.json"
        return cls(
            doc_id=doc_id,
            institution=bank,
            doc_type=canonical_type,
            raw_doc_type=raw_type,
            title=title,
            url=url,
            domain=domain,
            published_at=pub_at,
            fetched_at=fetched,
            text=text,
            sha256=sha,
            source_tier="official_institution",
            artifact_path=art,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DocumentRecord:
        """Reconstruct a `DocumentRecord` from either `to_dict()` or `data/cb/*.json` format."""
        if "bank" in data and "institution" not in data:
            return cls.from_cb_doc(data)
        text = str(data["text"])
        url = str(data.get("url") or "")
        return cls(
            doc_id=str(data["doc_id"]),
            institution=str(data["institution"]).upper(),
            doc_type=str(data["doc_type"]),
            raw_doc_type=str(data.get("raw_doc_type") or data["doc_type"]),
            title=str(data.get("title") or data["doc_id"]),
            url=url,
            domain=str(data.get("domain") or extract_domain(url)),
            published_at=str(data["published_at"]),
            fetched_at=str(data.get("fetched_at") or data["published_at"]),
            text=text,
            sha256=str(data.get("sha256") or sha256_text(text)),
            source_tier=str(data.get("source_tier") or "official_institution"),
            etag=data.get("etag"),
            last_modified=data.get("last_modified"),
            artifact_path=str(data.get("artifact_path") or "data/docs"),
        )

    def to_provenance(
        self,
        *,
        as_of: str | None = None,
        display_label: str = "official central bank statement",
    ) -> dict[str, Any]:
        eff = as_of or self.effective_date_str
        return build_provenance_record(
            kind="document_chunk",
            locator={
                "artifact": self.artifact_path,
                "doc_id": self.doc_id,
                "institution": self.institution,
                "url": self.url,
                "sha256": self.sha256,
            },
            as_of=eff,
            retrieved_at=self.fetched_at,
            source_tier=self.source_tier,
            display_label=display_label,
        )


@dataclass(frozen=True)
class SemanticSection:
    """Discourse-classified contiguous span of a `DocumentRecord`."""

    section_id: str
    doc_id: str
    section_type: str
    index: int
    text: str
    char_start: int
    char_end: int
    token_count: int
    confidence: float

    def __post_init__(self) -> None:
        if self.section_type not in SECTION_TYPES:
            raise ValueError(
                f"invalid section_type {self.section_type!r}; expected one of {SECTION_TYPES}"
            )
        if self.char_start < 0 or self.char_end < self.char_start:
            raise ValueError(f"invalid span [{self.char_start}, {self.char_end}]")


@dataclass(frozen=True)
class ContextualChunk:
    """Contextualized retrieval unit pairing a structured header with a verbatim passage."""

    chunk_id: str
    doc_id: str
    institution: str
    doc_type: str
    published_at: str
    effective_date: str
    section_type: str
    chunk_index: int
    context_header: str
    passage: str
    contextualized_text: str
    passage_sha256: str
    doc_sha256: str
    char_start: int
    char_end: int
    url: str = ""
    domain: str = ""
    artifact_path: str = "data/cb"
    retrieved_at: str = ""
    source_tier: str = "official_institution"

    def __post_init__(self) -> None:
        expected = sha256_text(self.passage)
        if self.passage_sha256 != expected:
            raise ValueError(
                f"ContextualChunk passage_sha256 mismatch for {self.chunk_id!r}: "
                f"got {self.passage_sha256!r}, expected {expected!r}"
            )

    def to_provenance(
        self,
        *,
        as_of: str | None = None,
        display_label: str | None = None,
    ) -> dict[str, Any]:
        eff = as_of or self.effective_date
        resolved_label = display_label or (
            "financial news report"
            if self.source_tier == "financial_news"
            else "official central bank statement"
        )
        return build_provenance_record(
            kind="document_chunk",
            locator={
                "artifact": self.artifact_path,
                "doc_id": self.doc_id,
                "chunk_id": self.chunk_id,
                "section": self.section_type,
                "url": self.url,
                "sha256": self.doc_sha256,
                "passage_sha256": self.passage_sha256,
                "char_span": [self.char_start, self.char_end],
            },
            as_of=eff,
            retrieved_at=self.retrieved_at or self.published_at,
            source_tier=self.source_tier,
            display_label=resolved_label,
        )


@dataclass(frozen=True)
class ExtractedFact:
    """Deterministically extracted policy fact with exact character offsets."""

    fact_type: str
    value: str | float | int
    unit: str
    raw_span: str
    section_type: str
    char_start: int
    char_end: int
    attributes: tuple[tuple[str, str | float | int], ...] = ()

    def __post_init__(self) -> None:
        if self.fact_type not in FACT_TYPES:
            raise ValueError(f"invalid fact_type {self.fact_type!r}; expected one of {FACT_TYPES}")

    def attrs_dict(self) -> dict[str, str | float | int]:
        return dict(self.attributes)


@dataclass(frozen=True)
class DocMoodReading:
    """Memoryless, negation-aware, section-weighted communication mood reading for one document."""

    doc_id: str
    institution: str
    published_at: str
    effective_date: str
    doc_sha256: str
    tone: float
    raw_lexicon_tone: float
    uncertainty: float
    stress_score: float
    guidance_tilt: float
    hawk_density: float
    dove_density: float
    n_tokens: int
    n_hawk_effective: float
    n_dove_effective: float
    negated_hawk_count: int
    negated_dove_count: int
    section_tones: tuple[tuple[str, float], ...] = ()
    stance_label: str = "neutral"
    scorer_version: str = "doc_mood_v1"

    def section_tone_map(self) -> dict[str, float]:
        return dict(self.section_tones)

    @property
    def chip_text(self) -> str:
        """Compact non-directional policy communication chip suitable for UI badges."""
        return f"{self.stance_label} ({self.tone:+.2f})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "institution": self.institution,
            "published_at": self.published_at,
            "effective_date": self.effective_date,
            "doc_sha256": self.doc_sha256,
            "tone": self.tone,
            "raw_lexicon_tone": self.raw_lexicon_tone,
            "uncertainty": self.uncertainty,
            "stress_score": self.stress_score,
            "guidance_tilt": self.guidance_tilt,
            "hawk_density": self.hawk_density,
            "dove_density": self.dove_density,
            "n_tokens": self.n_tokens,
            "n_hawk_effective": self.n_hawk_effective,
            "n_dove_effective": self.n_dove_effective,
            "negated_hawk_count": self.negated_hawk_count,
            "negated_dove_count": self.negated_dove_count,
            "section_tones": dict(self.section_tones),
            "stance_label": self.stance_label,
            "scorer_version": self.scorer_version,
        }


@dataclass(frozen=True)
class MarketMoodComposite:
    """Point-in-time daily cross-institution communication mood and non-directional shift pressure."""

    date: str
    mood_index: float
    policy_dispersion: float
    uncertainty_pulse: float
    regime_shift_pressure: float
    aggregate_tone: float
    mean_abs_surprise: float
    active_banks: int
    bank_tones: tuple[tuple[str, float], ...] = ()
    bank_surprises: tuple[tuple[str, float], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "mood_index": self.mood_index,
            "policy_dispersion": self.policy_dispersion,
            "uncertainty_pulse": self.uncertainty_pulse,
            "regime_shift_pressure": self.regime_shift_pressure,
            "aggregate_tone": self.aggregate_tone,
            "mean_abs_surprise": self.mean_abs_surprise,
            "active_banks": self.active_banks,
            "bank_tones": dict(self.bank_tones),
            "bank_surprises": dict(self.bank_surprises),
        }

    def to_provenance(
        self,
        *,
        retrieved_at: str | None = None,
        artifact_path: str = "data/cb_features.parquet",
        display_label: str = "published communication mood reading",
    ) -> dict[str, Any]:
        return build_provenance_record(
            kind="artifact_cell",
            locator={
                "artifact": artifact_path,
                "date": self.date,
                "active_banks": self.active_banks,
            },
            as_of=self.date,
            retrieved_at=retrieved_at,
            source_tier="published_artifact",
            display_label=display_label,
        )


@dataclass(frozen=True)
class SearchHit:
    """Deterministic hybrid search hit carrying a verbatim passage, SHA-256 receipt, and mood."""

    rank: int
    score: float
    bm25_score: float
    ngram_score: float
    recency_score: float
    doc_id: str
    institution: str
    doc_type: str
    title: str
    url: str
    domain: str
    published_at: str
    effective_date: str
    section: str
    context_header: str
    passage: str
    sha256: str
    passage_sha256: str
    mood: DocMoodReading | None = None
    artifact_path: str = "data/cb"
    retrieved_at: str = ""
    source_tier: str = "official_institution"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "score": self.score,
            "bm25_score": self.bm25_score,
            "ngram_score": self.ngram_score,
            "recency_score": self.recency_score,
            "doc_id": self.doc_id,
            "institution": self.institution,
            "doc_type": self.doc_type,
            "title": self.title,
            "url": self.url,
            "domain": self.domain,
            "published_at": self.published_at,
            "effective_date": self.effective_date,
            "section": self.section,
            "context_header": self.context_header,
            "passage": self.passage,
            "sha256": self.sha256,
            "passage_sha256": self.passage_sha256,
            "mood": self.mood.to_dict() if self.mood is not None else None,
            "artifact_path": self.artifact_path,
            "source_tier": self.source_tier,
        }

    def to_provenance(
        self,
        *,
        as_of: str | None = None,
        display_label: str | None = None,
    ) -> dict[str, Any]:
        eff = as_of or self.effective_date
        resolved_label = display_label or (
            "financial news report"
            if self.source_tier == "financial_news"
            else "official central bank statement"
        )
        return build_provenance_record(
            kind="document_chunk",
            locator={
                "artifact": self.artifact_path,
                "doc_id": self.doc_id,
                "institution": self.institution,
                "section": self.section,
                "url": self.url,
                "sha256": self.sha256,
                "passage_sha256": self.passage_sha256,
            },
            as_of=eff,
            retrieved_at=self.retrieved_at or self.published_at,
            source_tier=self.source_tier,
            display_label=resolved_label,
        )
