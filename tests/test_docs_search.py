"""Offline tests for `fxradar.docs.search`: Hybrid BM25F + 4-gram + `as_of` zero-leakage."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_WT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_WT_SRC) not in sys.path:
    sys.path.insert(0, str(_WT_SRC))
import fxradar  # noqa: E402

if str(_WT_SRC / "fxradar") not in fxradar.__path__:
    fxradar.__path__.insert(0, str(_WT_SRC / "fxradar"))

from fxradar import answer_packs  # noqa: E402
from fxradar.docs import (  # noqa: E402
    DocumentRecord,
    DocumentSearchIndex,
    build_document_record,
    load_all_documents,
    load_cb_records,
    save_document,
    sha256_text,
)

CB_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "cb"


@pytest.fixture(scope="module")
def cb_records() -> list[DocumentRecord]:
    return load_cb_records(CB_DATA_DIR)


@pytest.fixture(scope="module")
def full_index(cb_records: list[DocumentRecord]) -> DocumentSearchIndex:
    return DocumentSearchIndex(cb_records)


def test_hybrid_search_ranks_exact_policy_instruments_and_preserves_verbatim_sha256(
    cb_records: list[DocumentRecord], full_index: DocumentSearchIndex
) -> None:
    by_id = {r.doc_id: r for r in cb_records}
    hits = full_index.search(
        "Transmission Protection Instrument TPI disorderly market dynamics",
        as_of="2022-08-01",
        top_k=5,
    )
    assert hits
    top = hits[0]
    assert top.institution == "ECB"
    assert top.doc_id == "ECB_2022-07-21"
    assert top.domain == "ecb.europa.eu"
    assert "Transmission Protection Instrument" in top.passage or "TPI" in top.passage

    for h in hits:
        orig = by_id[h.doc_id]
        assert h.passage in orig.text
        assert h.sha256 == orig.sha256
        assert h.passage_sha256 == sha256_text(h.passage)
        assert h.mood is not None and h.mood.doc_id == h.doc_id
        assert answer_packs.validate_provenance(h.to_provenance(as_of="2022-08-01")) == []


def test_as_of_guard_is_zero_leakage_and_bit_for_bit_index_truncation_invariant(
    cb_records: list[DocumentRecord], full_index: DocumentSearchIndex
) -> None:
    """Searching the 2020–2026 index with `as_of` must match an index built ONLY up to `as_of`."""
    cutoff = "2020-12-31"
    trunc_records = [r for r in cb_records if r.effective_date_str <= cutoff]
    trunc_index = DocumentSearchIndex(trunc_records)

    for query in (
        "inflationary pressures tight labor market",
        "negative interest rates sight deposits foreign exchange",
        "",
    ):
        full_hits = full_index.search(query, as_of=cutoff, top_k=8)
        trunc_hits = trunc_index.search(query, as_of=cutoff, top_k=8)
        assert len(full_hits) == len(trunc_hits) > 0
        for hf, ht in zip(full_hits, trunc_hits, strict=True):
            assert hf.effective_date <= cutoff
            assert hf.doc_id == ht.doc_id
            assert hf.passage == ht.passage
            assert hf.score == ht.score
            assert hf.bm25_score == ht.bm25_score
            assert hf.ngram_score == ht.ngram_score
            assert hf.recency_score == ht.recency_score


def test_as_of_respects_1700_new_york_close_cutoff() -> None:
    early_doc = build_document_record(
        institution="FOMC",
        doc_type="press_release",
        title="Afternoon Release",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605a.htm",
        published_at="2025-06-05T14:00:00-04:00",  # before 17:00 NY -> effective 2025-06-05
        text="Federal Reserve liquidity facility operational notice before close.",
    )
    late_doc = build_document_record(
        institution="FOMC",
        doc_type="press_release",
        title="Evening Release",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605b.htm",
        published_at="2025-06-05T18:15:00-04:00",  # after 17:00 NY -> effective 2025-06-06
        text="Federal Reserve liquidity facility emergency update after New York close.",
    )
    idx = DocumentSearchIndex([early_doc, late_doc])

    hits_same_day = idx.search("liquidity facility", as_of="2025-06-05")
    assert [h.doc_id for h in hits_same_day] == [early_doc.doc_id]

    hits_next_day = idx.search("liquidity facility", as_of="2025-06-06")
    assert {h.doc_id for h in hits_next_day} == {early_doc.doc_id, late_doc.doc_id}


def test_char_4gram_handles_uk_us_spelling_and_metadata_filters(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"
    boe_speech = build_document_record(
        institution="BOE",
        doc_type="speech",
        title="MPC Speech on Labour Market Normalisation",
        url="https://www.bankofengland.co.uk/speech/2025/may/mpc-speech",
        published_at="2025-05-12T12:00:00+01:00",
        text=(
            "Policy normalisation continues gradually as labour market tightness and "
            "programme reinvestments unwind across sterling markets."
        ),
    )
    bis_release = build_document_record(
        institution="BIS",
        doc_type="press_release",
        title="BIS Triennial FX Turnover Survey",
        url="https://www.bis.org/press/p250520.htm",
        published_at="2025-05-20T12:00:00+02:00",
        text="Global foreign exchange turnover across currency swaps reached record volume.",
    )
    save_document(boe_speech, docs_dir=docs_dir)
    save_document(bis_release, docs_dir=docs_dir)

    loaded = load_all_documents(cb_dir=tmp_path / "no_cb", docs_dir=docs_dir)
    idx = DocumentSearchIndex(loaded)
    assert idx.n_documents == 2

    # US query spelling ("normalization", "labor", "program") matches UK speech via 4-grams!
    hits = idx.search("normalization labor program", as_of="2025-06-01")
    assert hits and hits[0].institution == "BOE" and hits[0].ngram_score > 0.25

    # Institution, doc_type, and window filters
    only_bis = idx.search("", institution="BIS", doc_type="press_release", as_of="2025-06-01")
    assert len(only_bis) == 1 and only_bis[0].institution == "BIS"

    week_window = idx.search("", window="week", as_of="2025-05-22")
    assert [h.institution for h in week_window] == ["BIS"]


def test_timestamp_as_of_pins_repro_a_and_repro_b(tmp_path: Path) -> None:
    """Pinning tests for Wave 3B Finding #1 (Repro A same-day leak & Repro B post-17:00 NY hide)."""
    docs_dir = tmp_path / "docs"
    doc_12z = build_document_record(
        institution="BOE",
        doc_type="monetary_policy_statement",
        title="BoE Noon Summary",
        url="https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2025/june-2025",
        published_at="2025-06-05T12:00:00+00:00",
        text="Bank Rate policy decision released at noon UTC with inflation assessment.",
    )
    doc_19z = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="FOMC 19:00Z Release",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605a.htm",
        published_at="2025-06-05T19:00:00+00:00",
        text="Federal funds rate policy decision released at nineteen hundred UTC.",
    )
    doc_17ny = build_document_record(
        institution="FOMC",
        doc_type="press_release",
        title="FOMC 17:00 EDT Release",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605c.htm",
        published_at="2025-06-05T17:00:00-04:00",  # 21:00Z; effective_date == 2025-06-06
        text="Special liquidity operational policy decision released at 17:00 New York.",
    )
    for rec in (doc_12z, doc_19z, doc_17ny):
        save_document(rec, docs_dir=docs_dir)

    idx = DocumentSearchIndex([doc_12z, doc_19z, doc_17ny])

    # Repro A: at 13:00Z, 12:00Z is known; 19:00Z and 21:00Z MUST NOT leak!
    loaded_13z = load_all_documents(
        cb_dir=tmp_path / "no_cb", docs_dir=docs_dir, as_of="2025-06-05T13:00:00+00:00"
    )
    assert [r.doc_id for r in loaded_13z] == [doc_12z.doc_id]
    hits_13z = idx.search("policy decision", as_of="2025-06-05T13:00:00+00:00", top_k=5)
    assert [h.doc_id for h in hits_13z] == [doc_12z.doc_id]

    # Repro B: at 18:30-04:00 (22:30Z), the 17:00-04:00 doc (published 90m earlier) MUST be visible!
    loaded_1830ny = load_all_documents(
        cb_dir=tmp_path / "no_cb", docs_dir=docs_dir, as_of="2025-06-05T18:30:00-04:00"
    )
    assert doc_17ny.doc_id in {r.doc_id for r in loaded_1830ny}
    hits_1830ny = idx.search("policy decision", as_of="2025-06-05T18:30:00-04:00", top_k=5)
    assert doc_17ny.doc_id in {h.doc_id for h in hits_1830ny}

    # Meanwhile date-only `as_of="2025-06-05"` still enforces `< 17:00 NY` FX close rule!
    hits_date_only = idx.search("policy decision", as_of="2025-06-05", top_k=5)
    assert {h.doc_id for h in hits_date_only} == {doc_12z.doc_id, doc_19z.doc_id}


def test_inverted_search_index_runs_under_2ms_per_query(full_index: DocumentSearchIndex) -> None:
    import time

    queries = [
        "inflationary pressures tight labor market",
        "Transmission Protection Instrument disorderly market",
        "sight deposits foreign exchange market",
        "voted by a majority Bank Rate",
        "quantitative tightening balance sheet reduction",
        "normalization labor program",
        "",
    ]
    # Warm CPU instruction cache once, then measure 21 queries over the full 191-doc corpus
    full_index.search(queries[0], as_of="2026-11-01")
    durations_ms: list[float] = []
    for i in range(21):
        q = queries[i % len(queries)]
        t0 = time.perf_counter()
        res = full_index.search(q, as_of="2026-11-01", top_k=5)
        durations_ms.append((time.perf_counter() - t0) * 1000.0)
        assert res
    durations_ms.sort()
    median_ms = durations_ms[len(durations_ms) // 2]
    assert median_ms < 2.0, f"expected <2.0ms median search latency, got {median_ms:.3f}ms"
