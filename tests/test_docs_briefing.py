"""Offline tests for `fxradar.docs.briefing` and `fxradar.docs.pipeline_stage`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

_WT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_WT_SRC) not in sys.path:
    sys.path.insert(0, str(_WT_SRC))
import fxradar  # noqa: E402

if str(_WT_SRC / "fxradar") not in fxradar.__path__:
    fxradar.__path__.insert(0, str(_WT_SRC / "fxradar"))

from fxradar import answer_packs, narrate  # noqa: E402
from fxradar.docs import (  # noqa: E402
    PANEL_COLUMNS,
    DocumentRecord,
    build_document_record,
    compare_institution_stances,
    load_cb_records,
    pipeline_stage,  # noqa: E402
    sha256_text,
    summarize_mood_briefing,
)

CB_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "cb"


@pytest.fixture(scope="module")
def cb_records() -> list[DocumentRecord]:
    return load_cb_records(CB_DATA_DIR)


def test_briefing_cross_bank_stances_quotes_provenance_and_narration_gate(
    cb_records: list[DocumentRecord],
) -> None:
    by_id = {r.doc_id: r for r in cb_records}
    bis_doc = build_document_record(
        institution="BIS",
        doc_type="speech",
        title="BIS Annual Economic Speech",
        url="https://www.bis.org/speeches/sp220810.htm",
        published_at="2022-08-10T12:00:00+02:00",
        text=(
            "Central banks face persistent inflationary pressures and financial stability risks "
            "requiring decisive monetary policy normalization over the medium term."
        ),
    )
    corpus = [*cb_records, bis_doc]
    by_id[bis_doc.doc_id] = bis_doc

    briefing = summarize_mood_briefing(corpus, as_of="2022-08-15")
    assert briefing.as_of == "2022-08-15"
    assert briefing.composite is not None
    assert briefing.composite.active_banks == 4
    assert 0.0 <= briefing.composite.mood_index <= 100.0

    # Every generated narrative sentence must pass `narrate.check_narration` (zero direction words)
    assert narrate.check_narration(briefing.summary_text) == briefing.summary_text
    assert (
        narrate.check_narration(briefing.dispersion_alert.message)
        == briefing.dispersion_alert.message
    )

    codes = [b.institution for b in briefing.institutions]
    assert {"FOMC", "ECB", "SNB", "BOE", "BIS"} <= set(codes)

    for b in briefing.institutions:
        assert b.effective_date <= "2022-08-15"
        assert narrate.check_narration(b.summary_line) == b.summary_line
        orig = by_id[b.doc_id]
        assert b.verbatim_quote in orig.text
        assert b.quote_sha256 == sha256_text(b.verbatim_quote)
        assert b.sha256 == orig.sha256

    for prov in briefing.provenance:
        assert answer_packs.validate_provenance(prov) == []

    # Check extracted facts on BOE_2022-08-04 and FOMC_2022-07-27 / ECB_2022-07-21
    boe = briefing.by_institution("BoE")
    assert boe is not None and boe.vote_split == "8-1" and boe.rate_move_bps == 50
    ecb = briefing.by_institution("ECB")
    assert ecb is not None and ecb.rate_move_bps == 50

    # Comparative stance helper passes `check_narration` and handles missing institutions cleanly
    cmp_res = compare_institution_stances("Fed", "ECB", docs=corpus, as_of="2022-08-15")
    assert narrate.check_narration(cmp_res["text"]) == cmp_res["text"]
    assert cmp_res["institution_a"]["institution"] == "FOMC"
    assert cmp_res["institution_b"]["institution"] == "ECB"

    missing_txt = briefing.compare_institutions("ECB", "IMF")
    assert narrate.check_narration(missing_txt) == missing_txt
    assert "IMF" in missing_txt


def test_briefing_respects_intraday_timestamp_as_of_without_leaking() -> None:
    morning = build_document_record(
        institution="SNB",
        doc_type="monetary_policy_statement",
        title="SNB Morning Assessment",
        url="https://www.snb.ch/en/publications/communication/press-releases/2025/pre_20250605",
        published_at="2025-06-05T09:30:00+02:00",  # 07:30Z
        text="The SNB leaves the SNB policy rate at 0.25% to maintain price stability.",
    )
    evening = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="FOMC Afternoon Statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605a.htm",
        published_at="2025-06-05T19:00:00+00:00",  # 19:00Z (after 13:00Z query)
        text="The Committee decided to raise the target range for the federal funds rate.",
    )

    b_midday = summarize_mood_briefing([morning, evening], as_of="2025-06-05T13:00:00+00:00")
    assert [i.institution for i in b_midday.institutions] == ["SNB"]
    assert b_midday.by_institution("FOMC") is None

    b_late = summarize_mood_briefing([morning, evening], as_of="2025-06-05T20:00:00+00:00")
    assert {i.institution for i in b_late.institutions} == {"SNB", "FOMC"}


def test_pipeline_stage_defers_and_writes_atomic_artifacts_offline(
    cb_records: list[DocumentRecord], tmp_path: Path
) -> None:
    # Seed a tiny 4-doc local cb_dir in tmp_path so the test is hermetic and <20ms
    cb_tmp = tmp_path / "cb"
    cb_tmp.mkdir(parents=True)
    for rec in cb_records[:6]:
        out = cb_tmp / f"{rec.doc_id}.json"
        out.write_text(json.dumps(rec.to_cb_doc()), encoding="utf-8")

    pq_out = tmp_path / "doc_mood.parquet"
    js_out = tmp_path / "doc_mood_summary.json"
    ctx: dict[str, object] = {
        "features": pd.DataFrame({"date": pd.bdate_range("2020-01-20", "2020-04-15")}),
    }

    pipeline_stage.stage(
        ctx,
        cb_dir=cb_tmp,
        docs_dir=tmp_path / "empty_docs",
        parquet_path=pq_out,
        summary_path=js_out,
    )

    # Rule 8: stage computes in memory; nothing touches disk until `extra_writers` execute
    assert not pq_out.exists() and not js_out.exists()
    writers = ctx["extra_writers"]  # type: ignore[index]
    assert "doc_mood.parquet" in writers and "doc_mood_summary.json" in writers

    for writer in writers.values():  # type: ignore[attr-defined]
        writer(ctx)

    assert pq_out.exists() and js_out.exists()
    df = pd.read_parquet(pq_out)
    assert list(df.columns) == PANEL_COLUMNS and len(df) > 0
    summary = json.loads(js_out.read_text(encoding="utf-8"))
    assert summary["as_of"] == "2020-04-15"
    assert narrate.check_narration(summary["summary_text"]) == summary["summary_text"]


def test_empirical_doc_mood_study_report_is_present_and_direction_free() -> None:
    import re

    from fxradar import config

    report_path = Path(__file__).resolve().parents[1] / "reports" / "doc_mood_study.md"
    assert report_path.exists()
    text = report_path.read_text(encoding="utf-8")
    assert config.DISCLAIMER in text
    assert "Moving-block permutation" in text
    banned = re.compile(
        r"\b(bullish|bearish|buy|sell|go long|go short|price target|will rise|will fall|"
        r"go up|go down|upside target|downside target)\b",
        re.IGNORECASE,
    )
    assert banned.search(text) is None
