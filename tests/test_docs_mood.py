"""Offline tests for `fxradar.docs.{mood,live_scorers}`: negation, causality, and memory wall."""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_WT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_WT_SRC) not in sys.path:
    sys.path.insert(0, str(_WT_SRC))
import fxradar  # noqa: E402

if str(_WT_SRC / "fxradar") not in fxradar.__path__:
    fxradar.__path__.insert(0, str(_WT_SRC / "fxradar"))

from fxradar import cb_finbert, cb_lexicon  # noqa: E402
from fxradar.docs import (  # noqa: E402
    DEPLOY_DATE,
    PANEL_COLUMNS,
    DocMoodScorer,
    DocumentRecord,
    GateClosedError,
    LiveOnlyError,
    assert_live_only,
    build_document_record,
    build_market_mood_panel,
    evaluate_mood_vs_regimes,
    latest_market_mood,
    live_gate_status,
    load_cb_records,
    score_live_finbert,
    score_live_llm,
)

ROOT = Path(__file__).resolve().parents[1]
CB_DATA_DIR = ROOT / "data" / "cb"
DOCS_PKG_DIR = ROOT / "src" / "fxradar" / "docs"


@pytest.fixture(scope="module")
def scorer() -> DocMoodScorer:
    return DocMoodScorer()


@pytest.fixture(scope="module")
def cb_records() -> list[DocumentRecord]:
    return load_cb_records(CB_DATA_DIR)


# --------------------------------------------------------------------------------------
# 1. Constitutional Guards: Sacred Lexicon Hashes, Zero Hex Literals, Zero Direction Words
# --------------------------------------------------------------------------------------
def test_sacred_lexicon_hashes_and_code_hygiene() -> None:
    cb_lexicon.verify_hashes()
    hex_re = re.compile(r"#[0-9A-Fa-f]{6}\b")
    banned_dir_re = re.compile(
        r"\b(bullish|bearish|buy|sell|go long|go short|price target|will rise|will fall|"
        r"go up|go down|upside target|downside target)\b",
        re.IGNORECASE,
    )
    for py_file in sorted(DOCS_PKG_DIR.glob("*.py")):
        if py_file.name.startswith("._"):
            continue
        src = py_file.read_text(encoding="utf-8")
        assert hex_re.search(src) is None, f"hex literal found in {py_file.name}"
        m = banned_dir_re.search(src)
        assert m is None, f"banned direction phrase {m.group(0)!r} in {py_file.name}"


# --------------------------------------------------------------------------------------
# 2. Negation-Aware & Section-Weighted Mood Scoring
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("affirmative", "negated"),
    [
        (
            "The Committee decided to hike rates and tighten policy.",
            "The Committee decided not to hike rates and will not tighten policy.",
        ),
        (
            "There will be a rate hike at this meeting.",
            "There will be no rate hike at this meeting.",
        ),
        (
            "Officials are prepared to tighten policy soon.",
            "Officials are unlikely to tighten policy soon.",
        ),
        (
            "Economic activity proceeds with further tightening.",
            "Economic activity proceeds without further tightening.",
        ),
        (
            "The Governing Council expects to hike interest rates.",
            "The Governing Council will refrain from hiking interest rates.",
        ),
        (
            "The Committee will continue rate increases this quarter.",
            "The Committee will pause rate increases this quarter.",
        ),
        (
            "Members voted to hike at today's meeting.",
            "Members voted to hold rather than hike at today's meeting.",
        ),
    ],
)
def test_negation_window_flips_hawkish_to_dovish(
    scorer: DocMoodScorer, affirmative: str, negated: str
) -> None:
    pos = scorer.score_text(affirmative)
    neg = scorer.score_text(negated)
    assert float(pos["tone"]) > 0.5
    assert float(neg["tone"]) < -0.5
    assert int(neg["negated_hawk_count"]) >= 1


def test_negation_flips_dovish_to_hawkish_and_respects_window_and_double_negation(
    scorer: DocMoodScorer,
) -> None:
    dovish = scorer.score_text("The bank decided to cut rates and ease monetary policy.")
    neg_dovish = scorer.score_text(
        "The bank is unlikely to cut rates and will refrain from easing monetary policy."
    )
    assert float(dovish["tone"]) < -0.5
    assert float(neg_dovish["tone"]) > 0.5
    assert int(neg_dovish["negated_dove_count"]) >= 2

    # Outside 3-token window -> NOT negated
    distant = scorer.score_text(
        "Officials did not comment today on trade statistics while persistent inflation warrants a rate hike."
    )
    assert float(distant["tone"]) > 0.5 and int(distant["negated_hawk_count"]) == 0

    # Double negation (`cannot rule out`) -> preserves hawkish polarity
    double_neg = scorer.score_text("It cannot be ruled out that further tightening is needed.")
    assert float(double_neg["tone"]) > 0.5 and int(double_neg["negated_hawk_count"]) == 0


def test_section_weights_ignore_boilerplate_and_downweight_dissent(scorer: DocMoodScorer) -> None:
    doc = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="FOMC Statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250618a.htm",
        published_at="2025-06-18T14:00:00-04:00",
        text=(
            "The Committee decided to raise the target range for the federal funds rate by "
            "50 basis points to counter persistent inflation and tight labor market pressures.\n\n"
            "At upcoming meetings, ongoing increases in the target range and a restrictive stance "
            "will be appropriate.\n\n"
            "Voting for the monetary policy action were nine members. Voting against this action "
            "was one member, who preferred a patient accommodative stance and rate cut.\n\n"
            "For media inquiries, please contact press office; weak sluggish contraction slowdown."
        ),
    )
    reading = scorer.score_document(doc)
    assert reading.tone > 0.35
    assert reading.stance_label == "hawkish"
    assert "boilerplate" not in reading.section_tone_map()
    assert reading.section_tone_map()["decision"] > 0.5


# --------------------------------------------------------------------------------------
# 3. Point-in-Time Market Mood Panel & Bit-for-Bit Truncation Invariance
# --------------------------------------------------------------------------------------
def test_market_mood_panel_truncation_invariance_bit_for_bit(
    cb_records: list[DocumentRecord], scorer: DocMoodScorer
) -> None:
    # Real committed CB statements across all 4 banks (2022 tightening cycle)
    subset = [r for r in cb_records if "2022-01-01" <= r.effective_date_str <= "2022-12-31"]
    dates = pd.bdate_range("2022-01-01", "2022-12-31")
    full = build_market_mood_panel(subset, dates, k_surprise=4, half_life_days=14.0, scorer=scorer)
    assert list(full.columns) == PANEL_COLUMNS

    for cutoff_str in ("2022-08-15",):
        cutoff = pd.Timestamp(cutoff_str)
        trunc_docs = [r for r in subset if r.effective_timestamp <= cutoff]
        trunc = build_market_mood_panel(
            trunc_docs,
            dates[dates <= cutoff],
            k_surprise=4,
            half_life_days=14.0,
            scorer=scorer,
        )
        head = full[full["date"] <= cutoff].reset_index(drop=True)
        pd.testing.assert_frame_equal(trunc, head, check_exact=True)
        for col in PANEL_COLUMNS[1:]:
            if full[col].dtype.kind == "f":
                a = trunc[col].to_numpy(dtype=np.float64)
                b = head[col].to_numpy(dtype=np.float64)
                assert np.array_equal(a.view(np.uint64), b.view(np.uint64)), f"bit drift in {col}"

    # Verify invariants on populated rows
    valid = full.dropna(subset=["mood_index", "regime_shift_pressure"])
    assert not valid.empty
    assert ((valid["mood_index"] >= 0.0) & (valid["mood_index"] <= 100.0)).all()
    assert ((valid["regime_shift_pressure"] >= 0.0) & (valid["regime_shift_pressure"] <= 1.0)).all()
    assert (valid["policy_dispersion"] >= 0.0).all()
    assert (valid["uncertainty_pulse"] >= 0.0).all()

    comp = latest_market_mood(full)
    assert comp is not None and 0.0 <= comp.mood_index <= 100.0


def test_late_ny_release_and_exponential_uncertainty_decay(scorer: DocMoodScorer) -> None:
    friday_after_close = build_document_record(
        institution="FOMC",
        doc_type="press_release",
        title="Late Friday Statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250606a.htm",
        published_at="2025-06-06T18:30:00-04:00",  # Friday 18:30 NY -> effective 2025-06-07 (Sat -> Mon)
        text=(
            "Uncertain ambiguous contingent instability turmoil disorderly market dynamics "
            "and rate hike tightening pressures."
        ),
    )
    dates = pd.bdate_range("2025-06-05", "2025-06-27")
    panel = build_market_mood_panel(
        [friday_after_close], dates, half_life_days=14.0, scorer=scorer
    ).set_index("date")

    # Unseen on Friday 2025-06-06; first visible on Monday 2025-06-09
    assert np.isnan(panel.loc["2025-06-06", "mood_fomc_tone"])
    assert panel.loc["2025-06-06", "active_banks"] == 0
    assert not np.isnan(panel.loc["2025-06-09", "mood_fomc_tone"])
    assert panel.loc["2025-06-09", "active_banks"] == 1

    # Exponential pulse decay: 14 calendar days after 2025-06-09 is 2025-06-23 -> exact 0.5x pulse!
    p_mon = panel.loc["2025-06-09", "uncertainty_pulse"]
    p_two_weeks = panel.loc["2025-06-23", "uncertainty_pulse"]
    assert p_mon > 0.0
    assert abs(p_two_weeks / p_mon - 0.5) < 1e-12


def test_timestamp_as_of_coercion_and_mood_panel_alignment(scorer: DocMoodScorer) -> None:
    """Pinning test for Wave 3B Finding #1 on mood / `coerce_as_of_date`."""
    from fxradar.docs import coerce_as_of_date, is_record_known_as_of

    doc_17ny = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="17:00 NY Statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20250605a.htm",
        published_at="2025-06-05T17:00:00-04:00",  # effective_date == 2025-06-06
        text="Persistent inflation pressures require further tightening and rate hike vigilance.",
    )
    doc_19z = build_document_record(
        institution="ECB",
        doc_type="monetary_policy_statement",
        title="19:00 UTC Statement",
        url="https://www.ecb.europa.eu/press/pr/date/2025/html/ecb.mp250605.en.html",
        published_at="2025-06-05T19:00:00+00:00",
        text="Subdued inflation and weak demand warrant an accommodative stance.",
    )

    # Repro A: at 13:00Z, 19:00Z is NOT known
    assert not is_record_known_as_of(doc_19z, "2025-06-05T13:00:00+00:00")
    assert coerce_as_of_date("2025-06-05T13:00:00+00:00") == pd.Timestamp("2025-06-05")

    # Repro B: at 18:30-04:00, 17:00-04:00 IS known and `coerce_as_of_date` maps to 2025-06-06
    assert is_record_known_as_of(doc_17ny, "2025-06-05T18:30:00-04:00")
    target_day = coerce_as_of_date("2025-06-05T18:30:00-04:00")
    assert target_day == pd.Timestamp("2025-06-06")
    panel = build_market_mood_panel([doc_17ny], [target_day], scorer=scorer)
    assert panel.iloc[0]["active_banks"] == 1
    assert panel.iloc[0]["mood_fomc_tone"] > 0.5


def test_evaluate_mood_vs_regimes_is_non_directional_and_detects_stress_lift() -> None:
    dates = pd.bdate_range("2024-01-02", periods=40)
    pressure = np.where(np.arange(40) >= 20, 0.75, 0.10)
    panel = pd.DataFrame(
        {
            "date": dates,
            "regime_shift_pressure": pressure,
            "policy_dispersion": np.where(np.arange(40) >= 20, 0.45, 0.05),
            "uncertainty_pulse": np.where(np.arange(40) >= 20, 0.06, 0.01),
            "mood_index": np.full(40, 52.0),
        }
    )
    regimes = pd.DataFrame(
        {
            "date": dates,
            "pair": "EURUSD",
            "regime": ["calm"] * 22 + ["chop", "crisis"] * 9,
            "p_chop": np.where(np.arange(40) >= 22, 0.55, 0.05),
            "p_crisis": np.where(np.arange(40) >= 22, 0.35, 0.02),
        }
    )
    feats_pos = pd.DataFrame(
        {
            "date": dates,
            "pair": "EURUSD",
            "ret_1d": np.where(np.arange(40) >= 22, 0.012, 0.002),
        }
    )
    feats_neg = feats_pos.assign(ret_1d=-feats_pos["ret_1d"])

    ev_pos = evaluate_mood_vs_regimes(panel, regimes, features=feats_pos, horizon_days=5)
    ev_neg = evaluate_mood_vs_regimes(panel, regimes, features=feats_neg, horizon_days=5)

    # Sign-flipping returns leaves every evaluation number identical (zero directional dependence!)
    assert ev_pos == ev_neg
    assert ev_pos["overall"]["stress_transition_lift"] > 1.5
    assert ev_pos["overall"]["forward_vol_lift"] > 2.0


# --------------------------------------------------------------------------------------
# 4. Parametric-Memory Wall (`live_scorers.py`: `published_at >= 2026-08-17`)
# --------------------------------------------------------------------------------------
def test_live_scorers_refuse_pre_deploy_before_any_model_or_client_touch(
    cb_records: list[DocumentRecord], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pre_doc = next(r for r in cb_records if r.pub_date < DEPLOY_DATE)
    post_doc = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="Post-deploy FOMC Statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm",
        published_at="2026-09-16T14:00:00-04:00",
        text="The Committee decided to maintain the target range for the federal funds rate.",
    )

    monkeypatch.setattr(
        cb_finbert, "load_scorer", lambda: pytest.fail("FinBERT loaded on pre-deploy")
    )

    with pytest.raises(LiveOnlyError, match="parametric-memory wall"):
        assert_live_only(pre_doc)
    with pytest.raises(LiveOnlyError):
        assert_live_only("2026-08-16T23:59:00-04:00")
    with pytest.raises(LiveOnlyError):
        score_live_finbert([post_doc, pre_doc], out_path=tmp_path / "fb.jsonl")

    class UntouchedClient:
        def __getattr__(self, name: str) -> None:
            pytest.fail(f"LLM client attribute {name!r} accessed for pre-deploy doc")

    with pytest.raises(LiveOnlyError):
        score_live_llm(pre_doc, client=UntouchedClient(), gate={"open": True})

    # Post-deploy with closed gate raises GateClosedError without touching client
    closed_gate = live_gate_status([post_doc])
    assert closed_gate["open"] is False
    with pytest.raises(GateClosedError):
        score_live_llm(post_doc, client=UntouchedClient(), gate=closed_gate)


def test_live_scorers_succeed_on_post_deploy_with_injected_fakes(tmp_path: Path) -> None:
    post_doc = build_document_record(
        institution="ECB",
        doc_type="monetary_policy_statement",
        title="Post-deploy ECB Decision",
        url="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp260910.en.html",
        published_at="2026-09-10T14:15:00+02:00",
        text="The Governing Council decided to keep the three key ECB interest rates unchanged.",
    )
    fb_out = score_live_finbert(
        [post_doc],
        scorer=lambda _txt: {"positive": 0.25, "negative": 0.15, "neutral": 0.60},
        out_path=tmp_path / "finbert.jsonl",
    )
    assert len(fb_out) == 1 and abs(fb_out[0].finbert_tone - 0.10) < 1e-12
    assert fb_out[0].doc_id == post_doc.doc_id

    class _Block:
        type = "text"
        text = '{"hawkishness": 0.15, "uncertainty": 0.30, "rationale": "unchanged rates"}'

    class _Resp:
        content = [_Block()]
        model = "claude-haiku-4-5"

    class _FakeAnthropic:
        class messages:  # noqa: N801
            @staticmethod
            def create(**_kwargs):
                return _Resp()

    llm_out = score_live_llm(
        post_doc,
        client=_FakeAnthropic(),
        gate={"open": True},
        receipts_path=tmp_path / "receipts.jsonl",
        ops_path=tmp_path / "ops.jsonl",
    )
    assert llm_out is not None
    assert llm_out.hawkishness == 0.15 and llm_out.uncertainty == 0.30
    assert date.fromisoformat(llm_out.published_at[:10]) >= DEPLOY_DATE
