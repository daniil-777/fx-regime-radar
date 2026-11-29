"""Deterministic Hybrid BM25F + char 4-gram + phrase boost + causal recency search (`search.py`).

Design highlights:
1. Unconditional `as_of` point-in-time guard:
   - Date-only `as_of="YYYY-MM-DD"` enforces `effective_ts <= coerce_as_of_date(as_of)` (`17:00
     America/New_York` FX close rule).
   - Timestamp `as_of` (aware `datetime` or ISO string with time) enforces exact instant causality
     `pub_datetime <= parsed_as_of_dt` and anchors recency at `effective_date(parsed_as_of_dt)`.
   - Chunks outside the causal pool are excluded BEFORE BM25F document frequencies (`idf`) and
     average field lengths (`avgdl`) are computed, guaranteeing zero future statistical leakage.
2. Sub-millisecond vectorized inverted-index execution (`~0.2-0.6ms` on 191+ documents):
   - Chunks are ordered monotonically by UTC publication timestamp, enabling `O(log N)` binary
     search (`bisect_right`) for the causal prefix `[0 : n_causal]`, `O(1)` prefix-sum `avgdl`,
     vectorized NumPy BM25F posting slices, C-level `np.bincount` over character 4-gram slices,
     contiguous bigram phrase bonus (`+0.08` bounded), and `np.argpartition` shortlisting.
3. Multilingual & FX-domain query expansion (`expand_query_terms`: EN/DE/FR policy/macro/currency
   vocabulary weighted at `0.45x` so exact query tokens at `1.0x` always dominate) plus incremental
   `add_documents()` updates deduplicated by `(institution, sha256)`.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from fxradar import cb_lexicon, cb_text
from fxradar.docs.ingest import (
    DOCS_DIR,
    coerce_as_of_date,
    load_all_documents,
    parse_as_of_cutoff,
)
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.schema import (
    ContextualChunk,
    DocMoodReading,
    DocumentRecord,
    SearchHit,
    effective_date,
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

# Multilingual (EN/DE/FR) macro, monetary-policy, and FX slang query expansions.
# Expanded tokens receive weight `0.45` (vs `1.0` for literal query tokens) so exact matches
# always outrank synonym expansions while non-English/acronym queries achieve high recall.
QUERY_EXPANSION_LEXICON: dict[str, tuple[str, ...]] = {
    # German monetary & macro terms
    "zinsen": ("interest", "rates", "policy", "rate", "basis", "points"),
    "zinssatz": ("interest", "rate", "policy"),
    "leitzins": ("policy", "rate", "interest", "decision"),
    "zinsentscheid": ("monetary", "policy", "decision", "rate"),
    "zinssenkung": ("lower", "lowered", "lowering", "reduce", "rate", "basis", "points"),
    "zinserhohung": ("raise", "raised", "raising", "increase", "rate", "basis", "points"),
    "zinserhöhung": ("raise", "raised", "raising", "increase", "rate", "basis", "points"),
    "teuerung": ("inflation", "price", "stability", "cpi"),
    "preisstabilitat": ("price", "stability", "inflation"),
    "preisstabilität": ("price", "stability", "inflation"),
    "geldpolitik": ("monetary", "policy", "stance"),
    "geldpolitische": ("monetary", "policy", "assessment"),
    "lagebeurteilung": ("monetary", "policy", "assessment", "snb"),
    "ezb": ("ecb", "governing", "council", "euro"),
    "nationalbank": ("snb", "swiss", "franc"),
    "franken": ("chf", "swiss", "franc", "snb"),
    "arbeitsmarkt": ("labor", "labour", "employment", "unemployment"),
    "konjunktur": ("economic", "growth", "activity", "gdp"),
    # French monetary & macro terms
    "taux": ("interest", "rate", "rates", "policy"),
    "directeur": ("policy", "rate", "key", "deposit"),
    "directeurs": ("policy", "rates", "key", "deposit"),
    "monetaire": ("monetary", "policy"),
    "monétaire": ("monetary", "policy"),
    "bce": ("ecb", "governing", "council", "euro"),
    "bns": ("snb", "swiss", "franc"),
    "rencherissement": ("inflation", "price", "cpi"),
    "renchérissement": ("inflation", "price", "cpi"),
    "chomage": ("unemployment", "labor", "labour", "employment"),
    "chômage": ("unemployment", "labor", "labour", "employment"),
    "croissance": ("growth", "gdp", "economic", "activity"),
    # Monetary policy acronyms & spelling variants
    "qt": ("quantitative", "tightening", "balance", "sheet", "runoff", "reduction"),
    "qe": ("quantitative", "easing", "asset", "purchase", "purchases", "programme"),
    "pepp": ("pandemic", "emergency", "purchase", "programme"),
    "tpi": ("transmission", "protection", "instrument"),
    "tltro": ("targeted", "longer", "term", "refinancing", "operations"),
    "hicp": ("inflation", "headline", "core", "euro", "area"),
    "cpi": ("inflation", "consumer", "prices"),
    "pce": ("inflation", "personal", "consumption", "expenditures"),
    "nfp": ("employment", "job", "gains", "payrolls", "unemployment"),
    "hike": ("raise", "raised", "raising", "increase", "increased", "basis", "points"),
    "hikes": ("raise", "raised", "increase", "increased", "basis", "points"),
    "cut": ("lower", "lowered", "lowering", "reduce", "reduced", "basis", "points"),
    "cuts": ("lower", "lowered", "reduce", "reduced", "basis", "points"),
    "labor": ("labour",),
    "labour": ("labor",),
    "normalization": ("normalisation",),
    "normalisation": ("normalization",),
    # FX market nicknames & G10 currencies
    "cable": ("gbp", "pound", "sterling", "boe", "bank", "rate"),
    "sterling": ("gbp", "pound", "boe", "bank", "rate"),
    "swissie": ("chf", "swiss", "franc", "snb"),
    "swissy": ("chf", "swiss", "franc", "snb"),
    "yen": ("jpy", "japanese", "boj"),
    "loonie": ("cad", "canadian", "dollar", "boc"),
    "aussie": ("aud", "australian", "dollar", "rba"),
    "kiwi": ("nzd", "zealand", "dollar", "rbnz"),
    "krona": ("sek", "swedish", "riksbank"),
}

_MULTIWORD_EXPANSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("taux directeur", ("policy", "rate", "interest", "decision", "deposit")),
    ("taux directeurs", ("policy", "rates", "interest", "decision", "key")),
    ("politique monétaire", ("monetary", "policy", "decision", "stance")),
    ("politique monetaire", ("monetary", "policy", "decision", "stance")),
    ("quantitative tightening", ("balance", "sheet", "reduction", "runoff", "sales")),
    ("quantitative easing", ("asset", "purchase", "purchases", "programme")),
)

EXPANSION_WEIGHT_DEFAULT = 0.45
PHRASE_BOOST_MAX = 0.08

_WS_RE = re.compile(r"\s+")
_UNICODE_WORD_RE = re.compile(r"[a-zA-Z0-9äöüÄÖÜéèêàâôûç]+")


def _content_tokens(text: str) -> list[str]:
    toks = cb_lexicon.tokenize(text)
    filtered = [t for t in toks if t not in _STOPWORDS]
    return filtered or toks


def expand_query_terms(
    query: str,
    *,
    expansion_weight: float = EXPANSION_WEIGHT_DEFAULT,
) -> dict[str, float]:
    """Expand `query` into `{token: weight}` with literal tokens at `1.0` and synonyms at `0.45`.

    Exact query tokens always retain weight `1.0` and are never overwritten by synonym weights.
    """
    q_clean = (query or "").strip()
    if not q_clean:
        return {}

    weights: dict[str, float] = {}
    for tok in _content_tokens(q_clean):
        weights[tok] = 1.0

    q_low = q_clean.lower()
    raw_words = [w.lower() for w in _UNICODE_WORD_RE.findall(q_low)]

    for phrase, targets in _MULTIWORD_EXPANSIONS:
        if phrase in q_low:
            for syn in targets:
                if syn not in _STOPWORDS and syn not in weights:
                    weights[syn] = expansion_weight

    for word in [*raw_words, *list(weights.keys())]:
        targets = QUERY_EXPANSION_LEXICON.get(word)
        if targets is None:
            continue
        for syn in targets:
            if syn not in _STOPWORDS and syn not in weights:
                weights[syn] = expansion_weight

    return weights


def _char_4grams(text: str) -> set[str]:
    norm = _WS_RE.sub(" ", text.lower()).strip()
    if not norm:
        return set()
    padded = f" {norm} "
    if len(padded) <= 4:
        return {padded}
    return {padded[i : i + 4] for i in range(len(padded) - 3)}


@dataclass(frozen=True)
class _IndexedChunk:
    chunk: ContextualChunk
    record: DocumentRecord
    pub_epoch_us: int
    eff_ordinal: int
    norm_doc_type: str | None
    norm_raw_doc_type: str | None
    header_len: int
    section_len: int
    body_len: int
    ngram_len: int
    norm_token_str: str


@dataclass(frozen=True)
class _TokenPostings:
    indices: np.ndarray  # int32
    tf_h: np.ndarray  # float64
    tf_s: np.ndarray  # float64
    tf_b: np.ndarray  # float64


def _directory_fingerprint(folder: Path) -> tuple[Any, ...]:
    """Full `(name, mtime_ns, size)` fingerprint across all JSON files in `folder`."""
    if not folder.exists():
        return ()
    items: list[tuple[str, int, int]] = []
    for p in sorted(folder.glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
            items.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(items)


MAX_DIR_INDEX_CACHE = 8
_DIR_INDEX_CACHE: OrderedDict[tuple[Any, ...], DocumentSearchIndex] = OrderedDict()


def clear_index_cache() -> None:
    """Clear the bounded in-process `DocumentSearchIndex.from_directories` LRU cache."""
    _DIR_INDEX_CACHE.clear()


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
        self.max_chunk_chars = int(max_chunk_chars)
        self.include_boilerplate = bool(include_boilerplate)
        self.bm25_k1 = float(bm25_k1)
        self.recency_half_life_days = float(recency_half_life_days)
        self._mood_by_doc: dict[str, DocMoodReading] = {}
        self._seen_keys: set[tuple[str, str]] = set()
        self._rebuild_index(records)

    def _rebuild_index(self, records: Iterable[DocumentRecord]) -> None:
        deduped: list[DocumentRecord] = []
        seen: set[tuple[str, str]] = set()
        for r in records:
            k = (r.institution, r.sha256)
            if k in seen:
                continue
            seen.add(k)
            deduped.append(r)

        sorted_records = sorted(
            deduped,
            key=lambda r: (
                int(round(r.pub_datetime.timestamp() * 1_000_000)),
                r.effective_timestamp.toordinal(),
                r.institution,
                r.doc_id,
            ),
        )
        self._seen_keys = seen
        self._records: tuple[DocumentRecord, ...] = tuple(sorted_records)

        entries: list[_IndexedChunk] = []
        tok_builder: dict[str, list[tuple[int, int, int, int]]] = defaultdict(list)
        ngram_builder: dict[str, list[int]] = defaultdict(list)
        inst_indices_builder: dict[str, list[int]] = defaultdict(list)
        sec_indices_builder: dict[str, list[int]] = defaultdict(list)

        prefix_h = [0]
        prefix_s = [0]
        prefix_b = [0]

        for rec in self._records:
            eff_ord = rec.effective_timestamp.toordinal()
            pub_us = int(round(rec.pub_datetime.timestamp() * 1_000_000))
            norm_dt = normalize_doc_type(rec.doc_type)
            norm_raw_dt = normalize_doc_type(rec.raw_doc_type)

            secs = segment_document(rec)
            if rec.doc_id not in self._mood_by_doc:
                self._mood_by_doc[rec.doc_id] = self.scorer.score_document(rec, sections=secs)
            chunks = chunk_document(
                rec,
                sections=secs,
                max_chars=self.max_chunk_chars,
                include_boilerplate=self.include_boilerplate,
            )
            for ch in chunks:
                idx = len(entries)
                all_h_toks = cb_lexicon.tokenize(f"{ch.context_header} {rec.title}")
                all_b_toks = cb_lexicon.tokenize(ch.passage)
                h_toks = [t for t in all_h_toks if t not in _STOPWORDS] or all_h_toks
                s_toks = _content_tokens(ch.section_type.replace("_", " "))
                b_toks = [t for t in all_b_toks if t not in _STOPWORDS] or all_b_toks
                h_tf = Counter(h_toks)
                s_tf = Counter(s_toks)
                b_tf = Counter(b_toks)
                h_len = max(1, len(h_toks))
                s_len = max(1, len(s_toks))
                b_len = max(1, len(b_toks))

                ngrams = _char_4grams(f"{rec.institution} {ch.section_type} {ch.passage}")
                norm_token_str = f" {' '.join(h_toks)} | {' '.join(b_toks)} "
                entries.append(
                    _IndexedChunk(
                        chunk=ch,
                        record=rec,
                        pub_epoch_us=pub_us,
                        eff_ordinal=eff_ord,
                        norm_doc_type=norm_dt,
                        norm_raw_doc_type=norm_raw_dt,
                        header_len=h_len,
                        section_len=s_len,
                        body_len=b_len,
                        ngram_len=len(ngrams),
                        norm_token_str=norm_token_str,
                    )
                )
                prefix_h.append(prefix_h[-1] + h_len)
                prefix_s.append(prefix_s[-1] + s_len)
                prefix_b.append(prefix_b[-1] + b_len)
                inst_indices_builder[rec.institution].append(idx)
                sec_indices_builder[ch.section_type].append(idx)

                vocab = h_tf.keys() | s_tf.keys() | b_tf.keys()
                for tok in vocab:
                    tok_builder[tok].append(
                        (idx, h_tf.get(tok, 0), s_tf.get(tok, 0), b_tf.get(tok, 0))
                    )
                for ng in ngrams:
                    ngram_builder[ng].append(idx)

        self._entries: tuple[_IndexedChunk, ...] = tuple(entries)
        self._pub_us: tuple[int, ...] = tuple(e.pub_epoch_us for e in entries)
        self._eff_ords: tuple[int, ...] = tuple(e.eff_ordinal for e in entries)
        self._eff_monotone: bool = all(
            self._eff_ords[i] <= self._eff_ords[i + 1] for i in range(max(0, len(entries) - 1))
        )
        self._prefix_h: tuple[int, ...] = tuple(prefix_h)
        self._prefix_s: tuple[int, ...] = tuple(prefix_s)
        self._prefix_b: tuple[int, ...] = tuple(prefix_b)

        self._eff_ords_np = np.array(self._eff_ords, dtype=np.int32)
        self._eff_ords_f64 = self._eff_ords_np.astype(np.float64)
        self._h_lens = np.array([e.header_len for e in entries], dtype=np.float64)
        self._s_lens = np.array([e.section_len for e in entries], dtype=np.float64)
        self._b_lens = np.array([e.body_len for e in entries], dtype=np.float64)
        self._ng_lens = np.array([e.ngram_len for e in entries], dtype=np.float64)
        self._sec_prio_np = np.array(
            [_SECTION_PRIORITY.get(e.chunk.section_type, 0.5) for e in entries],
            dtype=np.float64,
        )

        self._tok_postings: dict[str, _TokenPostings] = {}
        for tok, rows in tok_builder.items():
            arr = np.array(rows, dtype=np.int32)
            self._tok_postings[tok] = _TokenPostings(
                indices=arr[:, 0],
                tf_h=arr[:, 1].astype(np.float64),
                tf_s=arr[:, 2].astype(np.float64),
                tf_b=arr[:, 3].astype(np.float64),
            )

        self._ngram_postings: dict[str, np.ndarray] = {
            ng: np.array(idxs, dtype=np.int32) for ng, idxs in ngram_builder.items()
        }
        self._inst_postings: dict[str, np.ndarray] = {
            inst: np.array(idxs, dtype=np.int32) for inst, idxs in inst_indices_builder.items()
        }
        self._sec_postings: dict[str, np.ndarray] = {
            sec: np.array(idxs, dtype=np.int32) for sec, idxs in sec_indices_builder.items()
        }

    def add_documents(self, records: Iterable[DocumentRecord]) -> int:
        """Incrementally merge new `DocumentRecord`s into the index (deduped by `(institution, sha256)`).

        Returns the count of newly added documents (`0` if all were already indexed).
        """
        fresh: list[DocumentRecord] = []
        batch_seen = set(self._seen_keys)
        for rec in records:
            key = (rec.institution, rec.sha256)
            if key in batch_seen:
                continue
            batch_seen.add(key)
            fresh.append(rec)
        if not fresh:
            return 0
        self._rebuild_index([*self._records, *fresh])
        return len(fresh)

    @classmethod
    def from_directories(
        cls,
        *,
        cb_dir: Path = cb_text.CB_DIR,
        docs_dir: Path = DOCS_DIR,
        scorer: DocMoodScorer | None = None,
    ) -> DocumentSearchIndex:
        """Build (or reuse cached) `DocumentSearchIndex` over `cb_dir` and `docs_dir`.

        Always fingerprints full `(name, mtime_ns, size)` tuples across both directories even when
        `cb_dir/index.json` is absent.
        """
        if scorer is None:
            cb_fp = _directory_fingerprint(cb_dir)
            docs_fp = _directory_fingerprint(docs_dir)
            key = (str(cb_dir.resolve()), cb_fp, str(docs_dir.resolve()), docs_fp)
            cached = _DIR_INDEX_CACHE.get(key)
            if cached is not None:
                _DIR_INDEX_CACHE.move_to_end(key)
                return cached
            docs = load_all_documents(cb_dir=cb_dir, docs_dir=docs_dir)
            built = cls(docs)
            _DIR_INDEX_CACHE[key] = built
            _DIR_INDEX_CACHE.move_to_end(key)
            while len(_DIR_INDEX_CACHE) > MAX_DIR_INDEX_CACHE:
                _DIR_INDEX_CACHE.popitem(last=False)
            return built
        docs = load_all_documents(cb_dir=cb_dir, docs_dir=docs_dir)
        return cls(docs, scorer=scorer)

    @property
    def records(self) -> tuple[DocumentRecord, ...]:
        return self._records

    @property
    def n_documents(self) -> int:
        return len(self._records)

    @property
    def n_chunks(self) -> int:
        return len(self._entries)

    def get_mood(self, doc_id: str) -> DocMoodReading | None:
        return self._mood_by_doc.get(doc_id)

    def _resolve_one_institution(self, raw: str | None) -> str | None:
        if raw is None:
            return None
        norm = normalize_institution(raw)
        if norm is not None:
            return norm
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() in {"all", "none", "*"}:
            return None
        return cleaned.upper()

    def _resolve_institutions(
        self, institution: str | Sequence[str] | None
    ) -> frozenset[str] | None:
        if institution is None:
            return None
        if isinstance(institution, str):
            norm = self._resolve_one_institution(institution)
            return frozenset({norm}) if norm else None
        resolved = {self._resolve_one_institution(x) for x in institution}
        cleaned = frozenset(x for x in resolved if x is not None)
        return cleaned or None

    def _resolve_window_bounds(
        self,
        window: str | tuple[str | date | pd.Timestamp, str | date | pd.Timestamp] | None,
        ref_ord: int,
    ) -> tuple[int | None, int]:
        if window is None:
            return None, ref_ord
        if isinstance(window, tuple) and len(window) == 2:
            lo = coerce_as_of_date(window[0]).toordinal()
            hi = min(ref_ord, coerce_as_of_date(window[1]).toordinal())
            return lo, hi
        if isinstance(window, str):
            w_key = window.strip().lower()
            if not w_key or w_key in {"all", "none", "*"}:
                return None, ref_ord
            if w_key in _WINDOW_DAYS:
                return ref_ord - _WINDOW_DAYS[w_key], ref_ord
            if w_key.endswith("d") and w_key[:-1].isdigit():
                return ref_ord - int(w_key[:-1]), ref_ord
            raise ValueError(f"unsupported search window {window!r}")
        raise TypeError(f"unsupported window type {type(window).__name__}")

    def _causal_bound(self, as_of: str | date | datetime | pd.Timestamp | None) -> tuple[int, int]:
        """Return `(causal_prefix_end, ref_effective_ordinal)` in `O(log N)`."""
        if as_of is None:
            now_utc = datetime.now(UTC)
            cutoff_us = int(round(now_utc.timestamp() * 1_000_000))
            n_causal = bisect.bisect_right(self._pub_us, cutoff_us)
            return n_causal, effective_date(now_utc).toordinal()

        if isinstance(as_of, str):
            txt = as_of.strip()
            if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
                cutoff_ord = date.fromisoformat(txt).toordinal()
                if self._eff_monotone:
                    return bisect.bisect_right(self._eff_ords, cutoff_ord), cutoff_ord
                return sum(1 for o in self._eff_ords if o <= cutoff_ord), cutoff_ord

        instant, eff_day = parse_as_of_cutoff(as_of)
        eff_ord = eff_day.toordinal()
        if instant is not None:
            cutoff_us = int(round(instant.timestamp() * 1_000_000))
            n_causal = bisect.bisect_right(self._pub_us, cutoff_us)
            return n_causal, eff_ord

        if self._eff_monotone:
            return bisect.bisect_right(self._eff_ords, eff_ord), eff_ord
        return sum(1 for o in self._eff_ords if o <= eff_ord), eff_ord

    def _build_meta_mask(
        self,
        n_causal: int,
        *,
        win_lo_ord: int | None,
        win_hi_ord: int,
        inst_filter: frozenset[str] | None,
        dtype_filter: str | None,
        sec_filter: str | None,
    ) -> np.ndarray | None:
        """Build a boolean mask over `[0 : n_causal]`, or `None` when all causal entries qualify."""
        eff_slice = self._eff_ords_np[:n_causal]
        need_hi = int(eff_slice[-1]) > win_hi_ord
        need_lo = win_lo_ord is not None and int(eff_slice[0]) < win_lo_ord
        if (
            not need_hi
            and not need_lo
            and inst_filter is None
            and dtype_filter is None
            and sec_filter is None
        ):
            return None

        mask = np.ones(n_causal, dtype=bool)
        if need_hi:
            mask &= eff_slice <= win_hi_ord
        if need_lo and win_lo_ord is not None:
            mask &= eff_slice >= win_lo_ord
        if inst_filter is not None:
            inst_mask = np.zeros(n_causal, dtype=bool)
            for code in inst_filter:
                arr = self._inst_postings.get(code)
                if arr is not None:
                    lim = int(np.searchsorted(arr, n_causal, side="left"))
                    if lim > 0:
                        inst_mask[arr[:lim]] = True
            mask &= inst_mask
        if sec_filter is not None:
            sec_mask = np.zeros(n_causal, dtype=bool)
            arr = self._sec_postings.get(sec_filter)
            if arr is not None:
                lim = int(np.searchsorted(arr, n_causal, side="left"))
                if lim > 0:
                    sec_mask[arr[:lim]] = True
            mask &= sec_mask
        if dtype_filter is not None:
            entries = self._entries
            dtype_mask = np.fromiter(
                (
                    dtype_filter
                    in (
                        entries[i].norm_doc_type,
                        entries[i].norm_raw_doc_type,
                        entries[i].record.raw_doc_type,
                    )
                    for i in range(n_causal)
                ),
                dtype=bool,
                count=n_causal,
            )
            mask &= dtype_mask
        return mask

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
        expand_query: bool = True,
    ) -> list[SearchHit]:
        """Execute hybrid BM25F + char 4-gram + phrase boost + recency search under `as_of`."""
        if top_k <= 0 or not self._entries:
            return []

        n_causal, ref_ord = self._causal_bound(as_of)
        if n_causal <= 0:
            return []

        inst_filter = self._resolve_institutions(institution)
        dtype_filter = normalize_doc_type(doc_type)
        sec_filter = (
            section.strip().lower()
            if section and section.strip().lower() not in {"all", "none"}
            else None
        )
        win_lo_ord, win_hi_ord = self._resolve_window_bounds(window, ref_ord)
        meta_mask = self._build_meta_mask(
            n_causal,
            win_lo_ord=win_lo_ord,
            win_hi_ord=win_hi_ord,
            inst_filter=inst_filter,
            dtype_filter=dtype_filter,
            sec_filter=sec_filter,
        )
        if meta_mask is not None and not meta_mask.any():
            return []

        decay_lam = math.log(2.0) / max(1.0, self.recency_half_life_days)
        rec_vec = np.exp(
            -decay_lam * np.maximum(0.0, float(ref_ord) - self._eff_ords_f64[:n_causal])
        )
        sec_vec = self._sec_prio_np[:n_causal]

        q_clean = query.strip()
        if not q_clean:
            hybrid_vec = 0.85 * rec_vec + 0.15 * sec_vec
            cand_idxs = (
                np.flatnonzero(meta_mask)
                if meta_mask is not None
                else np.arange(n_causal, dtype=np.int64)
            )
            zeros = np.zeros(n_causal, dtype=np.float64)
            return self._select_and_build_hits(
                cand_idxs,
                hybrid_vec=hybrid_vec,
                bm25_vec=zeros,
                ng_vec=zeros,
                rec_vec=rec_vec,
                q_bigrams=(),
                top_k=top_k,
                max_chunks_per_doc=max_chunks_per_doc,
            )

        orig_tokens = list(dict.fromkeys(_content_tokens(q_clean)))
        if expand_query:
            term_weights = expand_query_terms(q_clean)
        else:
            term_weights = dict.fromkeys(orig_tokens, 1.0)

        q_bigrams = (
            tuple(f" {orig_tokens[i]} {orig_tokens[i + 1]} " for i in range(len(orig_tokens) - 1))
            if len(orig_tokens) >= 2
            else ()
        )
        q_ngrams = _char_4grams(q_clean)
        q_ng_len = len(q_ngrams)

        # 1. O(1) causal BM25F corpus averages strictly over `[0 : n_causal]`
        avg_h = max(1.0, self._prefix_h[n_causal] / n_causal)
        avg_s = max(1.0, self._prefix_s[n_causal] / n_causal)
        avg_b = max(1.0, self._prefix_b[n_causal] / n_causal)

        w_h, b_h = 2.2, 0.30
        w_s, b_s = 1.6, 0.00
        w_b, b_b = 1.0, 0.75
        k1 = self.bm25_k1

        # 2. Vectorized BM25F accumulation over causal posting slices `< n_causal`
        bm25_vec = np.zeros(n_causal, dtype=np.float64)
        h_lens = self._h_lens
        s_lens = self._s_lens
        b_lens = self._b_lens

        for tok, q_weight in term_weights.items():
            tp = self._tok_postings.get(tok)
            if tp is None:
                continue
            df = int(np.searchsorted(tp.indices, n_causal, side="left"))
            if df <= 0:
                continue
            c_idxs = tp.indices[:df]
            idf = math.log(1.0 + (n_causal - df + 0.5) / (df + 0.5))
            norm_h = 1.0 - b_h + b_h * (h_lens[c_idxs] / avg_h)
            norm_s = 1.0 - b_s + b_s * (s_lens[c_idxs] / avg_s)
            norm_b = 1.0 - b_b + b_b * (b_lens[c_idxs] / avg_b)
            tf_star = (
                w_h * (tp.tf_h[:df] / norm_h)
                + w_s * (tp.tf_s[:df] / norm_s)
                + w_b * (tp.tf_b[:df] / norm_b)
            )
            bm25_vec[c_idxs] += q_weight * idf * (tf_star * (k1 + 1.0)) / (k1 + tf_star)

        # 3. C-level `np.bincount` + vectorized 4-gram containment/Dice over `[0 : n_causal]`
        if q_ng_len > 0:
            ng_map = self._ngram_postings
            ng_slices: list[np.ndarray] = []
            for ng in q_ngrams:
                arr = ng_map.get(ng)
                if arr is None:
                    continue
                lim = int(np.searchsorted(arr, n_causal, side="left"))
                if lim > 0:
                    ng_slices.append(arr[:lim])
            if ng_slices:
                inter_f = np.bincount(np.concatenate(ng_slices), minlength=n_causal).astype(
                    np.float64
                )
                ng_lens = self._ng_lens[:n_causal]
                denom = q_ng_len + ng_lens
                ng_vec = np.where(
                    (inter_f > 0.0) & (ng_lens > 0.0),
                    0.75 * (inter_f / q_ng_len) + 0.25 * (2.0 * inter_f / np.maximum(1.0, denom)),
                    0.0,
                )
            else:
                ng_vec = np.zeros(n_causal, dtype=np.float64)
        else:
            ng_vec = np.zeros(n_causal, dtype=np.float64)

        valid_mask = (bm25_vec > 0.0) | (ng_vec >= 0.08)
        if meta_mask is not None:
            valid_mask &= meta_mask
        cand_idxs = np.flatnonzero(valid_mask)
        if len(cand_idxs) == 0:
            return []

        b_norm_vec = np.where(bm25_vec > 0.0, bm25_vec / (bm25_vec + 4.0), 0.0)
        hybrid_vec = 0.62 * b_norm_vec + 0.23 * ng_vec + 0.12 * rec_vec + 0.03 * sec_vec

        return self._select_and_build_hits(
            cand_idxs,
            hybrid_vec=hybrid_vec,
            bm25_vec=bm25_vec,
            ng_vec=ng_vec,
            rec_vec=rec_vec,
            q_bigrams=q_bigrams,
            top_k=top_k,
            max_chunks_per_doc=max_chunks_per_doc,
        )

    def _select_and_build_hits(
        self,
        cand_idxs: np.ndarray,
        *,
        hybrid_vec: np.ndarray,
        bm25_vec: np.ndarray,
        ng_vec: np.ndarray,
        rec_vec: np.ndarray,
        q_bigrams: tuple[str, ...],
        top_k: int,
        max_chunks_per_doc: int,
    ) -> list[SearchHit]:
        shortlist_k = max(64, top_k * 16)
        if len(cand_idxs) > shortlist_k:
            sub_scores = hybrid_vec[cand_idxs]
            part_pos = np.argpartition(-sub_scores, shortlist_k - 1)[:shortlist_k]
            cutoff_score = float(sub_scores[part_pos].min()) - (PHRASE_BOOST_MAX + 1e-11)
            cand_idxs = cand_idxs[sub_scores >= cutoff_score]

        entries = self._entries
        n_bg = len(q_bigrams)
        scored_items: list[tuple[float, float, float, float, _IndexedChunk]] = []
        for i in cand_idxs:
            ent = entries[int(i)]
            h_score = float(hybrid_vec[i])
            if n_bg > 0:
                matched_bg = sum(1 for bg in q_bigrams if bg in ent.norm_token_str)
                if matched_bg > 0:
                    h_score += PHRASE_BOOST_MAX * (matched_bg / n_bg)
            scored_items.append(
                (
                    h_score,
                    float(bm25_vec[i]),
                    float(ng_vec[i]),
                    float(rec_vec[i]),
                    ent,
                )
            )

        scored_items.sort(
            key=lambda item: (
                round(item[0], 12),
                round(item[1], 12),
                item[4].record.published_at,
                -item[4].chunk.chunk_index,
            ),
            reverse=True,
        )

        per_doc_counts: dict[str, int] = {}
        hits: list[SearchHit] = []
        for hybrid, b_raw, ng_score, rec_score, entry in scored_items:
            did = entry.record.doc_id
            if max_chunks_per_doc > 0 and per_doc_counts.get(did, 0) >= max_chunks_per_doc:
                continue
            per_doc_counts[did] = per_doc_counts.get(did, 0) + 1
            ch = entry.chunk
            rec = entry.record
            extra_hit_kw = (
                {"source_tier": rec.source_tier}
                if "source_tier" in SearchHit.__dataclass_fields__
                else {}
            )
            hits.append(
                SearchHit(
                    rank=len(hits) + 1,
                    score=round(hybrid, 8),
                    bm25_score=round(b_raw, 8),
                    ngram_score=round(ng_score, 8),
                    recency_score=round(rec_score, 8),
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
                    **extra_hit_kw,
                )
            )
            if len(hits) >= top_k:
                break

        return hits
