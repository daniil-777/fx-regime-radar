"""Deterministic Hybrid BM25F + char 4-gram + causal recency search (`fxradar.docs.search`).

Design highlights:
1. Unconditional `as_of` point-in-time guard: chunks with `effective_date > as_of` are strictly
   excluded BEFORE BM25F document frequencies (`idf`) and average field lengths (`avgdl`) are
   computed. Thus searching an index loaded with 2020–2026 documents at `as_of="2022-12-31"` is
   100% bit-for-bit identical to searching an index built solely from `<= 2022-12-31` documents!
2. Hybrid scoring fuses multi-field BM25F (header + section + verbatim body), character 4-gram
   containment (spelling/morphology resilience: `normalisation` vs `normalization`, `labour` vs
   `labor`), and causal recency relative to `as_of`.
3. Every `SearchHit` returns the exact verbatim `passage` from `doc.text`, full document `sha256`,
   `passage_sha256`, `published_at`, `url`, `domain`, `section`, and `DocMoodReading`.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from fxradar import cb_lexicon, cb_text
from fxradar.docs.ingest import DOCS_DIR, coerce_as_of_date, load_all_documents
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.schema import (
    FX_CLOSE_ZONE,
    ContextualChunk,
    DocMoodReading,
    DocumentRecord,
    SearchHit,
)
from fxradar.docs.sources import normalize_doc_type, normalize_institution
from fxradar.docs.understand import chunk_document, segment_document

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
    }
)

_WINDOW_DAYS: dict[str, int] = {
    "today": 1,
    "day": 1,
    "1d": 1,
    "week": 7,
    "7d": 7,
    "month": 31,
    "30d": 31,
    "quarter": 92,
    "90d": 92,
    "year": 366,
    "365d": 366,
}

_SECTION_PRIORITY: dict[str, float] = {
    "decision": 1.00,
    "forward_guidance": 0.92,
    "inflation": 0.85,
    "financial_stability": 0.85,
    "growth_labor": 0.80,
    "dissent_vote": 0.72,
    "boilerplate": 0.10,
}

_WS_RE = re.compile(r"\s+")


def _content_tokens(text: str) -> list[str]:
    toks = cb_lexicon.tokenize(text)
    filtered = [t for t in toks if t not in _STOPWORDS]
    return filtered or toks


def _char_4grams(text: str) -> frozenset[str]:
    norm = _WS_RE.sub(" ", text.lower()).strip()
    if not norm:
        return frozenset()
    padded = f" {norm} "
    if len(padded) <= 4:
        return frozenset({padded})
    return frozenset(padded[i : i + 4] for i in range(len(padded) - 3))


@dataclass(frozen=True)
class _IndexedChunk:
    chunk: ContextualChunk
    record: DocumentRecord
    effective_ts: pd.Timestamp
    header_tf: Counter[str]
    header_len: int
    section_tf: Counter[str]
    section_len: int
    body_tf: Counter[str]
    body_len: int
    vocab: frozenset[str]
    ngrams: frozenset[str]


class DocumentSearchIndex:
    """Fast, deterministic, point-in-time safe hybrid BM25F + char 4-gram search engine."""

    def __init__(
        self,
        records: Iterable[DocumentRecord],
        *,
        scorer: DocMoodScorer | None = None,
        max_chunk_chars: int = 900,
        include_boilerplate: bool = False,
        bm25_k1: float = 1.5,
        recency_half_life_days: float = 180.0,
    ) -> None:
        self.scorer = scorer or DocMoodScorer()
        self.bm25_k1 = bm25_k1
        self.recency_half_life_days = recency_half_life_days

        sorted_records = sorted(
            records,
            key=lambda r: (r.published_at, r.institution, r.doc_id),
        )
        self._records: tuple[DocumentRecord, ...] = tuple(sorted_records)
        self._mood_by_doc: dict[str, DocMoodReading] = {}

        entries: list[_IndexedChunk] = []
        for rec in self._records:
            eff_ts = rec.effective_timestamp
            secs = segment_document(rec)
            self._mood_by_doc[rec.doc_id] = self.scorer.score_document(rec, sections=secs)
            chunks = chunk_document(
                rec,
                sections=secs,
                max_chars=max_chunk_chars,
                include_boilerplate=include_boilerplate,
            )
            for ch in chunks:
                h_toks = _content_tokens(f"{ch.context_header} {rec.title}")
                s_toks = _content_tokens(ch.section_type.replace("_", " "))
                b_toks = _content_tokens(ch.passage)
                h_tf = Counter(h_toks)
                s_tf = Counter(s_toks)
                b_tf = Counter(b_toks)
                vocab = frozenset(h_tf.keys() | s_tf.keys() | b_tf.keys())
                ngrams = _char_4grams(f"{rec.institution} {ch.section_type} {ch.passage}")
                entries.append(
                    _IndexedChunk(
                        chunk=ch,
                        record=rec,
                        effective_ts=eff_ts,
                        header_tf=h_tf,
                        header_len=max(1, len(h_toks)),
                        section_tf=s_tf,
                        section_len=max(1, len(s_toks)),
                        body_tf=b_tf,
                        body_len=max(1, len(b_toks)),
                        vocab=vocab,
                        ngrams=ngrams,
                    )
                )
        self._entries: tuple[_IndexedChunk, ...] = tuple(entries)

    @classmethod
    def from_directories(
        cls,
        *,
        cb_dir: Path = cb_text.CB_DIR,
        docs_dir: Path = DOCS_DIR,
        scorer: DocMoodScorer | None = None,
    ) -> DocumentSearchIndex:
        """Build a `DocumentSearchIndex` over `data/cb/*.json` and `data/docs/*.json`."""
        docs = load_all_documents(cb_dir=cb_dir, docs_dir=docs_dir)
        return cls(docs, scorer=scorer)

    @property
    def n_documents(self) -> int:
        return len(self._records)

    @property
    def n_chunks(self) -> int:
        return len(self._entries)

    def get_mood(self, doc_id: str) -> DocMoodReading | None:
        return self._mood_by_doc.get(doc_id)

    def _resolve_institutions(
        self, institution: str | Sequence[str] | None
    ) -> frozenset[str] | None:
        if institution is None:
            return None
        if isinstance(institution, str):
            norm = normalize_institution(institution)
            return frozenset({norm}) if norm else None
        resolved = {normalize_institution(x) for x in institution}
        cleaned = frozenset(x for x in resolved if x is not None)
        return cleaned or None

    def _resolve_window_bounds(
        self,
        window: str | tuple[str | date | pd.Timestamp, str | date | pd.Timestamp] | None,
        as_of_ts: pd.Timestamp,
    ) -> tuple[pd.Timestamp | None, pd.Timestamp]:
        if window is None:
            return None, as_of_ts
        if isinstance(window, tuple) and len(window) == 2:
            lo = coerce_as_of_date(window[0])
            hi = min(as_of_ts, coerce_as_of_date(window[1]))
            return lo, hi
        if isinstance(window, str):
            w_key = window.strip().lower()
            if not w_key or w_key in {"all", "none", "*"}:
                return None, as_of_ts
            if w_key in _WINDOW_DAYS:
                return as_of_ts - pd.Timedelta(days=_WINDOW_DAYS[w_key]), as_of_ts
            if w_key.endswith("d") and w_key[:-1].isdigit():
                return as_of_ts - pd.Timedelta(days=int(w_key[:-1])), as_of_ts
            raise ValueError(f"unsupported search window {window!r}")
        raise TypeError(f"unsupported window type {type(window).__name__}")

    def search(
        self,
        query: str = "",
        *,
        as_of: str | date | datetime | pd.Timestamp | None = None,
        institution: str | Sequence[str] | None = None,
        doc_type: str | None = None,
        section: str | None = None,
        window: str | tuple[str | date | pd.Timestamp, str | date | pd.Timestamp] | None = None,
        top_k: int = 5,
        max_chunks_per_doc: int = 2,
    ) -> list[SearchHit]:
        """Execute hybrid BM25F + char 4-gram + recency search under an unconditional `as_of` guard."""
        if top_k <= 0 or not self._entries:
            return []

        # 1. Unconditional `as_of` point-in-time cutoff (defaults to current New York FX date).
        if as_of is None:
            now_ny = datetime.now(ZoneInfo(FX_CLOSE_ZONE))
            as_of_ts = pd.Timestamp(now_ny.date())
        else:
            as_of_ts = coerce_as_of_date(as_of)

        # First isolate the causal universe (`effective_ts <= as_of_ts`) so BM25F statistics
        # (`idf`, `avgdl`) cannot leak future document vocabulary or lengths!
        causal_pool = [e for e in self._entries if e.effective_ts <= as_of_ts]
        if not causal_pool:
            return []

        inst_filter = self._resolve_institutions(institution)
        dtype_filter = normalize_doc_type(doc_type)
        sec_filter = (
            section.strip().lower()
            if section and section.strip().lower() not in {"all", "none"}
            else None
        )
        win_lo, win_hi = self._resolve_window_bounds(window, as_of_ts)

        candidates: list[_IndexedChunk] = []
        for entry in causal_pool:
            if entry.effective_ts > win_hi:
                continue
            if win_lo is not None and entry.effective_ts < win_lo:
                continue
            if inst_filter is not None and entry.record.institution not in inst_filter:
                continue
            if dtype_filter is not None:
                rec_dtype = normalize_doc_type(entry.record.doc_type)
                raw_dtype = normalize_doc_type(entry.record.raw_doc_type)
                if dtype_filter not in {rec_dtype, raw_dtype, entry.record.raw_doc_type}:
                    continue
            if sec_filter is not None and entry.chunk.section_type != sec_filter:
                continue
            candidates.append(entry)

        if not candidates:
            return []

        q_clean = query.strip()
        q_tokens = _content_tokens(q_clean) if q_clean else []
        q_ngrams = _char_4grams(q_clean) if q_clean else frozenset()
        decay_lam = math.log(2.0) / max(1.0, self.recency_half_life_days)

        # 2. Causal BM25F corpus statistics computed ONLY over `causal_pool` (`<= as_of_ts`).
        n_corpus = len(causal_pool)
        avg_h = sum(e.header_len for e in causal_pool) / n_corpus
        avg_s = sum(e.section_len for e in causal_pool) / n_corpus
        avg_b = sum(e.body_len for e in causal_pool) / n_corpus

        unique_q_tokens = list(dict.fromkeys(q_tokens))
        idf_map: dict[str, float] = {}
        for tok in unique_q_tokens:
            df = sum(1 for e in causal_pool if tok in e.vocab)
            idf_map[tok] = math.log(1.0 + (n_corpus - df + 0.5) / (df + 0.5))

        # BM25F field weights and length-normalization parameters
        w_h, b_h = 2.2, 0.30
        w_s, b_s = 1.6, 0.00
        w_b, b_b = 1.0, 0.75
        k1 = self.bm25_k1

        raw_bm25: list[float] = []
        raw_ngram: list[float] = []
        raw_recency: list[float] = []

        for entry in candidates:
            # BM25F score
            if unique_q_tokens:
                norm_h = 1.0 - b_h + b_h * (entry.header_len / max(1.0, avg_h))
                norm_s = 1.0 - b_s + b_s * (entry.section_len / max(1.0, avg_s))
                norm_b = 1.0 - b_b + b_b * (entry.body_len / max(1.0, avg_b))
                bm25_val = 0.0
                for tok in unique_q_tokens:
                    tf_star = (
                        w_h * (entry.header_tf.get(tok, 0) / norm_h)
                        + w_s * (entry.section_tf.get(tok, 0) / norm_s)
                        + w_b * (entry.body_tf.get(tok, 0) / norm_b)
                    )
                    if tf_star > 0.0:
                        bm25_val += idf_map[tok] * (tf_star * (k1 + 1.0)) / (k1 + tf_star)
                raw_bm25.append(bm25_val)
            else:
                raw_bm25.append(0.0)

            # Character 4-gram query containment + Dice blend
            if q_ngrams and entry.ngrams:
                inter = len(q_ngrams & entry.ngrams)
                containment = inter / len(q_ngrams)
                dice = (2.0 * inter) / (len(q_ngrams) + len(entry.ngrams))
                raw_ngram.append(0.75 * containment + 0.25 * dice)
            else:
                raw_ngram.append(0.0)

            # Causal recency relative to `as_of_ts`
            age_days = max(0.0, float((as_of_ts - entry.effective_ts).days))
            raw_recency.append(math.exp(-decay_lam * age_days))

        # 3. Deterministic hybrid score saturation (depends only on each chunk's own BM25F score,
        # never on max across candidates, preserving exact subset/truncation invariance!).
        scored_items: list[tuple[float, float, float, float, _IndexedChunk]] = []
        for idx, entry in enumerate(candidates):
            b_raw = raw_bm25[idx]
            b_norm = b_raw / (b_raw + 4.0) if b_raw > 0.0 else 0.0
            ng_score = raw_ngram[idx]
            rec_score = raw_recency[idx]
            sec_prio = _SECTION_PRIORITY.get(entry.chunk.section_type, 0.5)

            if unique_q_tokens or q_ngrams:
                # Require at least some lexical or 4-gram signal when a non-empty query is given.
                if b_raw == 0.0 and ng_score < 0.08:
                    continue
                hybrid = 0.62 * b_norm + 0.23 * ng_score + 0.12 * rec_score + 0.03 * sec_prio
            else:
                # Metadata-only browse (`query=""`): rank newest high-priority policy sections first.
                hybrid = 0.85 * rec_score + 0.15 * sec_prio

            scored_items.append((hybrid, b_raw, ng_score, rec_score, entry))

        scored_items.sort(
            key=lambda item: (
                -round(item[0], 12),
                -round(item[1], 12),
                item[4].record.published_at,
                item[4].chunk.chunk_id,
            )
        )
        # Note: for exact tie-breaking on identical hybrid & bm25 scores, prefer newer `published_at`
        scored_items.sort(
            key=lambda item: (
                round(item[0], 12),
                round(item[1], 12),
                item[4].record.published_at,
                -item[4].chunk.chunk_index,
            ),
            reverse=True,
        )

        # 4. Enforce per-document chunk cap and construct `SearchHit` objects
        per_doc_counts: dict[str, int] = {}
        hits: list[SearchHit] = []
        for hybrid, b_raw, ng_score, rec_score, entry in scored_items:
            did = entry.record.doc_id
            if max_chunks_per_doc > 0 and per_doc_counts.get(did, 0) >= max_chunks_per_doc:
                continue
            per_doc_counts[did] = per_doc_counts.get(did, 0) + 1
            ch = entry.chunk
            rec = entry.record
            hits.append(
                SearchHit(
                    rank=len(hits) + 1,
                    score=round(float(hybrid), 8),
                    bm25_score=round(float(b_raw), 8),
                    ngram_score=round(float(ng_score), 8),
                    recency_score=round(float(rec_score), 8),
                    doc_id=rec.doc_id,
                    institution=rec.institution,
                    doc_type=rec.doc_type,
                    title=rec.title,
                    url=rec.url,
                    domain=rec.domain,
                    published_at=rec.published_at,
                    effective_date=rec.effective_date_str,
                    section=ch.section_type,
                    context_header=ch.context_header,
                    passage=ch.passage,
                    sha256=rec.sha256,
                    passage_sha256=ch.passage_sha256,
                    mood=self._mood_by_doc.get(rec.doc_id),
                    artifact_path=rec.artifact_path,
                    retrieved_at=rec.fetched_at,
                )
            )
            if len(hits) >= top_k:
                break

        return hits
