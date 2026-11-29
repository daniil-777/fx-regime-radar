"""Hybrid local + live Tavily retriever with Reciprocal Rank Fusion (`fxradar.docs.retriever`).

Constitutional & point-in-time guarantees:
1. Historical `as_of` causality firewall:
   - If `live=False` -> `live_blocked_reason="disabled"`, `0` Tavily calls.
   - If `as_of` is historical (date earlier than `reference_now.date()` UTC, or timestamp earlier
     than `reference_now` UTC) -> `live_blocked_reason="historical_as_of"`, **ZERO** Tavily calls!
     Live search indices reflect the present web and must never contaminate historical `as_of` queries.
   - Even on current/live `as_of`, any Tavily item whose `published_at` / `effective_date` exceeds
     `as_of` is strictly discarded before scoring or fusion.
2. Reciprocal Rank Fusion (RRF): fuses local `DocumentSearchIndex` hits (`local_weight=1.0`),
   allow-listed official live hits (`official_live_weight=0.95`), and optional allow-listed financial
   news hits (`news_live_weight=0.75`) with `rrf_k=60`, deduplicated by canonical URL + `sha256`.
3. Every live item is converted to a content-hashed `DocumentRecord`, discourse-chunked for verbatim
   passages (`passage_sha256 == sha256_text(passage)`), and scored with `DocMoodScorer`.
4. Persistence is strictly opt-in (`persist_dir: Path | None = None`); default runs never mutate `data/`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fxradar import cb_lexicon, cb_text
from fxradar.docs.ingest import (
    DOCS_DIR,
    is_record_known_as_of,
    parse_as_of_cutoff,
    save_document,
)
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.schema import DocumentRecord, SearchHit
from fxradar.docs.search import DocumentSearchIndex
from fxradar.docs.sources import canonical_url_key as canonical_url_key
from fxradar.docs.tavily import (
    TavilyAuthError,
    TavilyClient,
    TavilyError,
    TavilyResultItem,
)
from fxradar.docs.understand import chunk_document, segment_document

log = logging.getLogger(__name__)

_TIME_RANGE_MAP: dict[str, str] = {
    "today": "day",
    "day": "day",
    "1d": "day",
    "week": "week",
    "7d": "week",
    "month": "month",
    "30d": "month",
    "quarter": "year",
    "90d": "year",
    "year": "year",
    "365d": "year",
}


@dataclass(frozen=True)
class RetrievalDiagnostics:
    """Telemetry and causality receipt for a `HybridRetriever` call."""

    query: str
    as_of: str | None
    mode: str
    local_hits: int
    tavily_official_hits: int
    tavily_news_hits: int
    fused_hits: int
    live_blocked_reason: str | None = None
    credits_spent: float = 0.0
    cache_hit: bool = False
    latency_ms: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "as_of": self.as_of,
            "mode": self.mode,
            "local_hits": self.local_hits,
            "tavily_official_hits": self.tavily_official_hits,
            "tavily_news_hits": self.tavily_news_hits,
            "fused_hits": self.fused_hits,
            "live_blocked_reason": self.live_blocked_reason,
            "credits_spent": self.credits_spent,
            "cache_hit": self.cache_hit,
            "latency_ms": dict(self.latency_ms),
        }


@dataclass(frozen=True)
class RetrievalResult:
    """Fused search hits, diagnostics, and newly constructed live `DocumentRecord`s."""

    hits: tuple[SearchHit, ...]
    diagnostics: RetrievalDiagnostics
    records: tuple[DocumentRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits": [h.to_dict() for h in self.hits],
            "diagnostics": self.diagnostics.to_dict(),
            "records": [r.to_dict() for r in self.records],
        }


def is_historical_as_of(
    as_of: str | date | datetime | pd.Timestamp | None,
    *,
    reference_now: datetime | None = None,
) -> bool:
    """Return True iff `as_of` refers to a historical point in time prior to `reference_now` UTC."""
    if as_of is None:
        return False
    now_utc = (reference_now or datetime.now(UTC)).astimezone(UTC)
    instant, eff_day = parse_as_of_cutoff(as_of)
    if instant is not None:
        return instant.astimezone(UTC) < now_utc
    return eff_day.date() < now_utc.date()


def _hit_dedup_keys(hit: SearchHit) -> tuple[str, str]:
    url_k = canonical_url_key(hit.url) if hit.url else hit.doc_id
    sha_k = hit.sha256 or hit.passage_sha256
    return url_k, sha_k


def rrf_fuse(
    ranked_lists: Sequence[tuple[Sequence[SearchHit], float]],
    *,
    rrf_k: int = 60,
    top_k: int = 5,
) -> list[SearchHit]:
    """Fuse multiple ranked `SearchHit` lists via weighted Reciprocal Rank Fusion (`rrf_k=60`).

    Deduplicates canonical URLs and identical document `sha256` hashes while summing RRF
    contributions across lists so corroborated items rise deterministically.
    """
    if top_k <= 0:
        return []

    non_empty = [(lst, w) for lst, w in ranked_lists if lst and w > 0.0]
    if not non_empty:
        return []

    url_to_slot: dict[str, int] = {}
    sha_to_slot: dict[str, int] = {}
    slots_hit: list[SearchHit] = []
    slots_rrf: list[float] = []

    for hits_seq, weight in non_empty:
        seen_slots_in_list: set[int] = set()
        doc_rank = 0
        for hit in hits_seq:
            url_k, sha_k = _hit_dedup_keys(hit)
            slot = url_to_slot.get(url_k)
            if slot is None and sha_k:
                slot = sha_to_slot.get(sha_k)

            if slot is not None and slot in seen_slots_in_list:
                continue

            doc_rank += 1
            contrib = float(weight) / float(rrf_k + doc_rank)

            if slot is None:
                slot = len(slots_hit)
                slots_hit.append(hit)
                slots_rrf.append(contrib)
                url_to_slot[url_k] = slot
                if sha_k:
                    sha_to_slot[sha_k] = slot
            else:
                slots_rrf[slot] += contrib
                # Prefer local artifact hits (`data/cb` or `data/docs` with longer/richer passage)
                existing = slots_hit[slot]
                if existing.artifact_path.startswith(
                    "tavily:"
                ) and not hit.artifact_path.startswith("tavily:"):
                    slots_hit[slot] = hit
            seen_slots_in_list.add(slot)

    order = sorted(
        range(len(slots_hit)),
        key=lambda idx: (
            round(slots_rrf[idx], 12),
            round(slots_hit[idx].score, 8),
            slots_hit[idx].published_at,
        ),
        reverse=True,
    )

    fused: list[SearchHit] = []
    for out_rank, idx in enumerate(order[:top_k], start=1):
        base = slots_hit[idx]
        fused.append(
            replace(
                base,
                rank=out_rank,
                score=round(slots_rrf[idx], 8),
            )
        )
    return fused


def _pick_best_chunk_for_query(
    rec: DocumentRecord,
    query: str,
    *,
    max_chars: int = 600,
    sections: list[Any] | None = None,
) -> Any:
    chunks = chunk_document(
        rec,
        sections=sections,
        max_chars=max_chars,
        include_boilerplate=False,
    )
    if not chunks:
        chunks = chunk_document(
            rec,
            sections=sections,
            max_chars=max_chars,
            include_boilerplate=True,
        )
    if not chunks:
        return None
    q_toks = set(cb_lexicon.tokenize(query))
    if not q_toks:
        return chunks[0]
    return max(
        chunks,
        key=lambda ch: (
            len(q_toks & set(cb_lexicon.tokenize(ch.passage))),
            1 if ch.section_type == "decision" else 0,
            -ch.chunk_index,
        ),
    )


def _deduplicate_news_records(records: list[DocumentRecord]) -> list[DocumentRecord]:
    """Near-duplicate wire story deduplication using `fxradar.docs.news` if present or shingle Jaccard."""
    if len(records) <= 1:
        return records
    try:
        from fxradar.docs import news as docs_news

        if hasattr(docs_news, "score_news_item") and hasattr(docs_news, "cluster_news"):
            news_items = [
                docs_news.score_news_item(
                    r.title,
                    r.text,
                    url=r.url,
                    published_at=r.published_at,
                    fetched_at=r.fetched_at,
                )
                for r in records
            ]
            clusters = docs_news.cluster_news(news_items)
            lead_urls = {canonical_url_key(c.lead_item.url) for c in clusters}
            return [r for r in records if canonical_url_key(r.url) in lead_urls]
    except Exception as exc:
        log.debug("news cluster deduplication fallback to shingle Jaccard: %s", exc)

    kept: list[DocumentRecord] = []
    kept_shingles: list[set[tuple[str, ...]]] = []
    for rec in records:
        toks = cb_lexicon.tokenize(f"{rec.title} {rec.text[:400]}")
        shingles = (
            {tuple(toks[i : i + 3]) for i in range(len(toks) - 2)}
            if len(toks) >= 3
            else {tuple(toks)}
        )
        is_dup = False
        for prev_s in kept_shingles:
            union = len(shingles | prev_s)
            if union > 0 and (len(shingles & prev_s) / union) >= 0.55:
                is_dup = True
                break
        if not is_dup:
            kept.append(rec)
            kept_shingles.append(shingles)
    return kept


class HybridRetriever:
    """Point-in-time hybrid retriever combining `DocumentSearchIndex` with allow-listed `TavilyClient`."""

    def __init__(
        self,
        index: DocumentSearchIndex | None = None,
        *,
        tavily_client: TavilyClient | None = None,
        cb_dir: Path = cb_text.CB_DIR,
        docs_dir: Path = DOCS_DIR,
        scorer: DocMoodScorer | None = None,
        rrf_k: int = 60,
        local_weight: float = 1.0,
        official_live_weight: float = 0.95,
        news_live_weight: float = 0.75,
        max_chunk_chars: int = 600,
        persist_dir: Path | None = None,
        ingest_live_to_index: bool = False,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if rrf_k < 1:
            raise ValueError("rrf_k must be >= 1")
        self.index = index or DocumentSearchIndex.from_directories(
            cb_dir=cb_dir,
            docs_dir=docs_dir,
            scorer=scorer,
        )
        self.tavily = tavily_client or TavilyClient()
        self.rrf_k = int(rrf_k)
        self.local_weight = float(local_weight)
        self.official_live_weight = float(official_live_weight)
        self.news_live_weight = float(news_live_weight)
        self.max_chunk_chars = int(max_chunk_chars)
        self.persist_dir = Path(persist_dir) if persist_dir is not None else None
        self.ingest_live_to_index = bool(ingest_live_to_index)
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    @classmethod
    def from_directories(
        cls,
        *,
        cb_dir: Path = cb_text.CB_DIR,
        docs_dir: Path = DOCS_DIR,
        tavily_client: TavilyClient | None = None,
        persist_dir: Path | None = None,
    ) -> HybridRetriever:
        idx = DocumentSearchIndex.from_directories(cb_dir=cb_dir, docs_dir=docs_dir)
        return cls(
            idx,
            tavily_client=tavily_client,
            cb_dir=cb_dir,
            docs_dir=docs_dir,
            persist_dir=persist_dir,
        )

    def _convert_live_items(
        self,
        items: Sequence[TavilyResultItem],
        *,
        query: str,
        as_of: str | date | datetime | pd.Timestamp | None,
        default_doc_type: str,
        dedup_news: bool = False,
    ) -> tuple[list[SearchHit], list[DocumentRecord]]:
        recs: list[DocumentRecord] = []
        for idx_pos, item in enumerate(items):
            try:
                rec = item.to_document_record(
                    doc_type=default_doc_type,
                    artifact_path=f"tavily:{item.domain}:{idx_pos}",
                )
            except ValueError:
                continue
            if as_of is not None and not is_record_known_as_of(rec, as_of):
                continue
            recs.append(rec)

        if dedup_news and len(recs) > 1:
            recs = _deduplicate_news_records(recs)

        hits: list[SearchHit] = []
        for rank_idx, rec in enumerate(recs, start=1):
            secs = segment_document(rec)
            mood = self.index.scorer.score_document(rec, sections=secs)
            ch = _pick_best_chunk_for_query(
                rec,
                query,
                max_chars=self.max_chunk_chars,
                sections=secs,
            )
            if ch is None:
                continue
            art_path = (
                f"data/docs/{rec.doc_id}.json"
                if self.persist_dir is not None
                else f"tavily:{rec.domain}"
            )
            if self.persist_dir is not None:
                save_document(rec, docs_dir=self.persist_dir)

            extra_hit_kw = (
                {"source_tier": rec.source_tier}
                if "source_tier" in SearchHit.__dataclass_fields__
                else {}
            )
            hits.append(
                SearchHit(
                    rank=rank_idx,
                    score=round(1.0 / (self.rrf_k + rank_idx), 8),
                    bm25_score=0.0,
                    ngram_score=0.0,
                    recency_score=1.0,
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
                    mood=mood,
                    artifact_path=art_path,
                    retrieved_at=rec.fetched_at,
                    **extra_hit_kw,
                )
            )

        if self.ingest_live_to_index and recs:
            self.index.add_documents(recs)

        return hits, recs

    def _check_live_gate(
        self,
        *,
        live: bool,
        as_of: str | date | datetime | pd.Timestamp | None,
        reference_now: datetime | None,
    ) -> str | None:
        if not live:
            return "disabled"
        ref_now = reference_now or self._now_fn()
        if is_historical_as_of(as_of, reference_now=ref_now):
            return "historical_as_of"
        if not self.tavily.is_configured:
            return "missing_api_key"
        return None

    def retrieve(
        self,
        query: str = "",
        *,
        as_of: str | date | datetime | pd.Timestamp | None = None,
        institution: str | Sequence[str] | None = None,
        doc_type: str | None = None,
        section: str | None = None,
        window: str | tuple[str | date | pd.Timestamp, str | date | pd.Timestamp] | None = None,
        top_k: int = 5,
        live: bool = False,
        include_news: bool = False,
        news_days: int = 7,
        expand_query: bool = True,
        reference_now: datetime | None = None,
    ) -> RetrievalResult:
        """Retrieve official documents (and optional allow-listed news) with RRF fusion."""
        t0 = time.perf_counter()
        as_of_str = str(as_of) if as_of is not None else None
        mode = (
            "local_only"
            if not live
            else ("hybrid_official_and_news" if include_news else "hybrid_official")
        )

        # 1. Local point-in-time search
        t_loc0 = time.perf_counter()
        local_pool_k = max(top_k * 2, 10)
        local_hits = self.index.search(
            query,
            as_of=as_of,
            institution=institution,
            doc_type=doc_type,
            section=section,
            window=window,
            top_k=local_pool_k,
            expand_query=expand_query,
        )
        t_local_ms = round((time.perf_counter() - t_loc0) * 1000.0, 3)

        # 2. Live causality & configuration gate
        blocked_reason = self._check_live_gate(
            live=live,
            as_of=as_of,
            reference_now=reference_now,
        )
        official_live_hits: list[SearchHit] = []
        news_live_hits: list[SearchHit] = []
        live_records: list[DocumentRecord] = []
        credits = 0.0
        any_cache_hit = False
        t_live_ms = 0.0

        if blocked_reason is None:
            q_live = query.strip() or (
                f"{institution} monetary policy"
                if isinstance(institution, str) and institution
                else "central bank monetary policy statement"
            )
            tr = _TIME_RANGE_MAP.get(window.strip().lower()) if isinstance(window, str) else None
            t_lv0 = time.perf_counter()
            try:
                off_resp = self.tavily.search_official(
                    q_live,
                    institutions=institution,
                    max_results=max(top_k, 5),
                    time_range=tr,
                )
                credits += off_resp.credits
                any_cache_hit = any_cache_hit or off_resp.cache_hit
                off_hits, off_recs = self._convert_live_items(
                    off_resp.results,
                    query=q_live,
                    as_of=as_of,
                    default_doc_type=doc_type or "press_release",
                    dedup_news=False,
                )
                official_live_hits.extend(off_hits)
                live_records.extend(off_recs)

                if include_news:
                    news_resp = self.tavily.search_news(
                        q_live,
                        days=news_days,
                        max_results=max(top_k, 5),
                    )
                    credits += news_resp.credits
                    any_cache_hit = any_cache_hit or news_resp.cache_hit
                    n_hits, n_recs = self._convert_live_items(
                        news_resp.results,
                        query=q_live,
                        as_of=as_of,
                        default_doc_type="financial_news",
                        dedup_news=True,
                    )
                    news_live_hits.extend(n_hits)
                    live_records.extend(n_recs)
            except (TavilyAuthError, TavilyError, Exception) as exc:
                log.warning("live Tavily retrieval degraded to local index: %s", exc)
                blocked_reason = f"live_error:{type(exc).__name__}"
            t_live_ms = round((time.perf_counter() - t_lv0) * 1000.0, 3)

        # 3. Reciprocal Rank Fusion (or direct local return when no live lists participated)
        if not official_live_hits and not news_live_hits:
            final_hits = local_hits[:top_k]
        else:
            ranked_inputs: list[tuple[Sequence[SearchHit], float]] = [
                (local_hits, self.local_weight),
                (official_live_hits, self.official_live_weight),
            ]
            if news_live_hits:
                ranked_inputs.append((news_live_hits, self.news_live_weight))
            final_hits = rrf_fuse(ranked_inputs, rrf_k=self.rrf_k, top_k=top_k)

        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        diag = RetrievalDiagnostics(
            query=query,
            as_of=as_of_str,
            mode=mode,
            local_hits=len(local_hits),
            tavily_official_hits=len(official_live_hits),
            tavily_news_hits=len(news_live_hits),
            fused_hits=len(final_hits),
            live_blocked_reason=blocked_reason,
            credits_spent=round(credits, 4),
            cache_hit=any_cache_hit,
            latency_ms={"local": t_local_ms, "live": t_live_ms, "total": total_ms},
        )
        return RetrievalResult(
            hits=tuple(final_hits),
            diagnostics=diag,
            records=tuple(live_records),
        )

    def retrieve_news(
        self,
        query: str = "",
        *,
        as_of: str | date | datetime | pd.Timestamp | None = None,
        days: int = 7,
        top_k: int = 5,
        live: bool = False,
        expand_query: bool = True,
        reference_now: datetime | None = None,
    ) -> RetrievalResult:
        """Retrieve allow-listed financial & macro news (local `financial_news` docs + optional live)."""
        t0 = time.perf_counter()
        as_of_str = str(as_of) if as_of is not None else None
        t_loc0 = time.perf_counter()
        local_news_hits = self.index.search(
            query,
            as_of=as_of,
            doc_type="financial_news",
            window=f"{days}d" if days > 0 else None,
            top_k=max(top_k * 2, 10),
            expand_query=expand_query,
        )
        t_local_ms = round((time.perf_counter() - t_loc0) * 1000.0, 3)

        blocked_reason = self._check_live_gate(
            live=live,
            as_of=as_of,
            reference_now=reference_now,
        )
        news_live_hits: list[SearchHit] = []
        live_records: list[DocumentRecord] = []
        credits = 0.0
        any_cache_hit = False
        t_live_ms = 0.0

        if blocked_reason is None:
            q_news = query.strip() or "foreign exchange central bank monetary policy inflation"
            t_lv0 = time.perf_counter()
            try:
                news_resp = self.tavily.search_news(
                    q_news,
                    days=days,
                    max_results=max(top_k, 5),
                )
                credits += news_resp.credits
                any_cache_hit = news_resp.cache_hit
                n_hits, n_recs = self._convert_live_items(
                    news_resp.results,
                    query=q_news,
                    as_of=as_of,
                    default_doc_type="financial_news",
                    dedup_news=True,
                )
                news_live_hits.extend(n_hits)
                live_records.extend(n_recs)
            except (TavilyAuthError, TavilyError, Exception) as exc:
                log.warning("live news retrieval degraded to local news store: %s", exc)
                blocked_reason = f"live_error:{type(exc).__name__}"
            t_live_ms = round((time.perf_counter() - t_lv0) * 1000.0, 3)

        if not news_live_hits:
            final_hits = local_news_hits[:top_k]
        elif not local_news_hits:
            final_hits = news_live_hits[:top_k]
        else:
            final_hits = rrf_fuse(
                [(local_news_hits, self.local_weight), (news_live_hits, self.news_live_weight)],
                rrf_k=self.rrf_k,
                top_k=top_k,
            )

        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        diag = RetrievalDiagnostics(
            query=query,
            as_of=as_of_str,
            mode="news_only",
            local_hits=len(local_news_hits),
            tavily_official_hits=0,
            tavily_news_hits=len(news_live_hits),
            fused_hits=len(final_hits),
            live_blocked_reason=blocked_reason,
            credits_spent=round(credits, 4),
            cache_hit=any_cache_hit,
            latency_ms={"local": t_local_ms, "live": t_live_ms, "total": total_ms},
        )
        return RetrievalResult(
            hits=tuple(final_hits),
            diagnostics=diag,
            records=tuple(live_records),
        )
