"""Document Understanding, Market Mood & Point-in-Time Official Search (`fxradar.docs`).

Public library surface:
* `schema`: immutable content-hashed records (`DocumentRecord`, `ContextualChunk`, `ExtractedFact`,
  `DocMoodReading`, `MarketMoodComposite`, `SearchHit`), `effective_date` (`17:00 America/New_York`),
  and provenance receipts passing `answer_packs.validate_provenance`.
* `sources` & `ingest`: official institutional allowlist (`FOMC`, `ECB`, `SNB`, `BOE`, `BIS`,
  `IMF`, `EUROSTAT`, `BLS`, `BEA`), polite conditional ETag/`If-Modified-Since` caching, atomic
  writes, RSS/Atom/HTML/PDF extraction, and `data/cb/*.json` loading with exact date/timestamp `as_of`.
* `understand`: 7-way discourse classifier, contextual chunker (`[INSTITUTION | DOC_TYPE | DATE | SECTION]`
  + verbatim passage), and deterministic policy fact extractor across all covered pairs.
* `mood` & `live_scorers`: negation-aware & section-weighted causal lexicon mood scorer, bit-for-bit
  truncation-invariant `build_market_mood_panel`, non-directional `evaluate_mood_vs_regimes`, and
  `assert_live_only` (`published_at >= 2026-08-17`) wrappers for FinBERT and Stage-2 LLM scoring.
* `briefing` & `pipeline_stage`: deterministic cross-institution mood briefing (`summarize_mood_briefing`,
  verified via `narrate.check_narration`) and atomic daily pipeline stage (`doc_mood.parquet` +
  `doc_mood_summary.json`).
* `search`: sub-millisecond inverted-index hybrid BM25F + character 4-gram + recency
  `DocumentSearchIndex` with unconditional date/timestamp `as_of` zero-leakage filtering.
"""

from __future__ import annotations

from fxradar.docs.briefing import (
    DispersionAlert,
    InstitutionBrief,
    MoodBriefing,
    compare_institution_stances,
    summarize_mood_briefing,
)
from fxradar.docs.ingest import (
    DOCS_DIR,
    FeedItem,
    FetchResult,
    PoliteDocumentFetcher,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    build_document_record,
    coerce_as_of_date,
    extract_pdf_bytes,
    ingest_url,
    is_record_known_as_of,
    load_all_documents,
    load_cb_records,
    load_ingested_records,
    parse_as_of_cutoff,
    parse_feed_xml,
    save_document,
    strip_html_boilerplate,
)
from fxradar.docs.live_scorers import (
    GateClosedError,
    LiveFinBertReading,
    LiveLlmReading,
    LiveOnlyError,
    assert_live_only,
    live_gate_status,
    score_live_finbert,
    score_live_llm,
)
from fxradar.docs.mood import (
    PANEL_COLUMNS,
    SECTION_WEIGHTS,
    DocMoodScorer,
    build_market_mood_panel,
    evaluate_mood_vs_regimes,
    latest_market_mood,
    row_to_composite,
)
from fxradar.docs.schema import (
    DEPLOY_DATE,
    FACT_TYPES,
    FX_CLOSE_HOUR,
    FX_CLOSE_ZONE,
    SECTION_TYPES,
    ContextualChunk,
    DocMoodReading,
    DocumentRecord,
    ExtractedFact,
    InstitutionSpec,
    MarketMoodComposite,
    SearchHit,
    SemanticSection,
    effective_date,
    effective_date_iso,
    sha256_bytes,
    sha256_text,
)
from fxradar.docs.search import DocumentSearchIndex
from fxradar.docs.sources import (
    ALLOWLIST_DOMAINS,
    CENTRAL_BANKS,
    INSTITUTIONS,
    DisallowedSourceError,
    infer_institution_from_url,
    is_allowed_url,
    normalize_doc_type,
    normalize_institution,
    resolve_institution,
    stamp_published_at,
    validate_official_url,
)
from fxradar.docs.understand import (
    ALL_COVERED_PAIRS,
    chunk_document,
    classify_passage,
    extract_facts,
    make_context_header,
    segment_document,
)

__all__ = [
    "ALLOWLIST_DOMAINS",
    "ALL_COVERED_PAIRS",
    "CENTRAL_BANKS",
    "ContextualChunk",
    "DEPLOY_DATE",
    "DOCS_DIR",
    "DisallowedSourceError",
    "DispersionAlert",
    "DocMoodReading",
    "DocMoodScorer",
    "DocumentRecord",
    "DocumentSearchIndex",
    "ExtractedFact",
    "FACT_TYPES",
    "FX_CLOSE_HOUR",
    "FX_CLOSE_ZONE",
    "FeedItem",
    "FetchResult",
    "GateClosedError",
    "INSTITUTIONS",
    "InstitutionBrief",
    "InstitutionSpec",
    "LiveFinBertReading",
    "LiveLlmReading",
    "LiveOnlyError",
    "MarketMoodComposite",
    "MoodBriefing",
    "PANEL_COLUMNS",
    "PoliteDocumentFetcher",
    "SECTION_TYPES",
    "SECTION_WEIGHTS",
    "SearchHit",
    "SemanticSection",
    "assert_live_only",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "build_document_record",
    "build_market_mood_panel",
    "chunk_document",
    "classify_passage",
    "coerce_as_of_date",
    "compare_institution_stances",
    "effective_date",
    "effective_date_iso",
    "evaluate_mood_vs_regimes",
    "extract_facts",
    "extract_pdf_bytes",
    "infer_institution_from_url",
    "ingest_url",
    "is_allowed_url",
    "is_record_known_as_of",
    "latest_market_mood",
    "live_gate_status",
    "load_all_documents",
    "load_cb_records",
    "load_ingested_records",
    "make_context_header",
    "normalize_doc_type",
    "normalize_institution",
    "parse_as_of_cutoff",
    "parse_feed_xml",
    "resolve_institution",
    "row_to_composite",
    "save_document",
    "score_live_finbert",
    "score_live_llm",
    "segment_document",
    "sha256_bytes",
    "sha256_text",
    "stamp_published_at",
    "strip_html_boilerplate",
    "summarize_mood_briefing",
    "validate_official_url",
]
