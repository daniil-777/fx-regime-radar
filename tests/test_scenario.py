"""Tests for `fxradar.scenario` (AE-05): deterministic exposure pricing, sqrt(w) scaling,
tranche schedules, provenance validation, and direction-word safety."""

from __future__ import annotations

import math

import pytest

from fxradar import answer_packs, config, narrate, scenario
from fxradar.qa import gates

SYNTH_TREASURY = {
    "as_of": "2026-11-26",
    "fx": {
        "EURUSD": 1.10,
        "USDCHF": 0.80,
        "GBPUSD": 1.25,
        "EURCHF": 0.88,
        "GBPCHF": 1.00,
        "EURGBP": 0.88,
    },
    "pairs": {
        "EURUSD": {
            "current_regime": "calm",
            "light": "wait",
            "light_reason": "Calm regime, low change risk.",
            "inputs": {"agreement": 0},
            "table": {
                "calm": {
                    "n": 500,
                    "var_95": 0.015,
                    "es_95": 0.020,
                    "var_99": 0.025,
                    "es_99": 0.030,
                    "fallback": False,
                },
                "crisis": {
                    "n": 200,
                    "var_95": 0.040,
                    "es_95": 0.050,
                    "var_99": 0.060,
                    "es_99": 0.075,
                    "fallback": False,
                },
            },
        }
    },
}

SYNTH_DECISION = {
    "data_through": "2026-11-26",
    "disclosure": "Software-generated decision support from published numbers; never direction.",
    "fx": SYNTH_TREASURY["fx"],
    "pairs": {
        "EURUSD": {
            "conservative": {"light": "wait", "regime": "calm", "hedge_ratio": 0.40},
            "balanced": {"light": "wait", "regime": "calm", "hedge_ratio": 0.25},
            "aggressive": {"light": "wait", "regime": "calm", "hedge_ratio": 0.10},
        }
    },
}


def test_deterministic_exposure_arithmetic_and_sqrt_scaling() -> None:
    # 1,000,000 EUR -> 880,000 CHF at EURCHF=0.88
    # 1w calm: var_95=1.5% (13,200 CHF), es_95=2.0% (17,600 CHF), var_99=2.5% (22,000 CHF), es_99=3.0% (26,400 CHF)
    res1 = scenario.price_exposure(
        "EUR/USD",
        1_000_000,
        home_ccy="CHF",
        horizon_weeks=1,
        tolerance="balanced",
        treasury_doc=SYNTH_TREASURY,
        decision_doc=SYNTH_DECISION,
    )
    assert res1["pair"] == "EURUSD" and res1.amount_home == pytest.approx(880_000.0)
    assert res1["var_95_home"] == pytest.approx(13_200.0)
    assert res1["es_95_home"] == pytest.approx(17_600.0)
    assert res1["var_99_home"] == pytest.approx(22_000.0)
    assert res1["es_99_home"] == pytest.approx(26_400.0)
    # balanced hedge_ratio = 0.25 -> uncovered 0.75 * 26,400 = 19,800 CHF
    assert res1["hedge_ratio"] == pytest.approx(0.25)
    assert res1["uncovered_es_99_home"] == pytest.approx(19_800.0)
    # crisis es_99 = 7.5% * 880,000 = 66,000 CHF (2.5x calm)
    assert res1["crisis_stress"]["es_99_home"] == pytest.approx(66_000.0)
    assert res1["crisis_stress"]["es_99_multiple"] == pytest.approx(2.5)
    assert res1["crisis_stress"]["es_99_uplift_home"] == pytest.approx(39_600.0)

    # 4-week horizon scales quantiles by sqrt(4) == 2.0 exactly
    res4 = scenario.price_exposure(
        "EURUSD",
        1_000_000,
        home_ccy="CHF",
        horizon_weeks=4,
        tolerance="balanced",
        treasury_doc=SYNTH_TREASURY,
        decision_doc=SYNTH_DECISION,
    )
    assert res4["scale_factor"] == pytest.approx(2.0)
    assert res4["es_99_home"] == pytest.approx(2.0 * res1["es_99_home"])
    assert res4["var_99_home"] == pytest.approx(2.0 * res1["var_99_home"])

    # Cost-of-waiting curve follows sqrt(w)
    by_week = {row["weeks"]: row for row in res1["cost_of_waiting"]}
    assert {1, 2, 4, 8, 12} <= set(by_week)
    assert by_week[9 if 9 in by_week else 4]["es_99_home"] == pytest.approx(
        res1["es_99_home"] * math.sqrt(4)
    )

    # Tranche options across all three tolerances
    opts = res1["tranche_options"]
    assert (
        opts["conservative"]["hedge_ratio"]
        > opts["balanced"]["hedge_ratio"]
        > opts["aggressive"]["hedge_ratio"]
    )
    assert opts["conservative"]["uncovered_es_99_home"] < opts["aggressive"]["uncovered_es_99_home"]


def test_hypothetical_move_premise_and_provenance_schema() -> None:
    res = scenario.price_exposure(
        "EURUSD",
        500_000,
        home_ccy="CHF",
        horizon_weeks=2,
        tolerance="conservative",
        hypothetical_move_pct=3.0,
        treasury_doc=SYNTH_TREASURY,
        decision_doc=SYNTH_DECISION,
    )
    # 500,000 EUR * 0.88 = 440,000 CHF; 3% move = 13,200 CHF unhedged; 40% hedged -> 7,920 CHF uncovered
    assert res["hypothetical"] is not None
    assert res["hypothetical"]["unhedged_impact_home"] == pytest.approx(13_200.0)
    assert res["hypothetical"]["uncovered_impact_home"] == pytest.approx(7_920.0)
    assert answer_packs.validate_provenance(res["provenance"]) == []
    assert res["provenance"]["kind"] == "scenario_output"
    assert narrate.check_narration(res["text"])
    gate = gates.run_all_gates(res["text"], allowed_sources=[res], advice_enabled=True)
    assert gate.passed, gate.reasons


def test_real_artifacts_all_pairs_and_currencies_pass_gates() -> None:
    for pair in ("EURUSD", "USDCHF", "GBPUSD"):
        for home in ("CHF", "EUR", "USD", "GBP"):
            res = scenario.price_exposure(
                pair,
                250_000,
                home_ccy=home,
                horizon_weeks=4,
                tolerance="balanced",
                data_dir=config.ROOT / "data",
            )
            assert narrate.check_narration(res["text"])
            assert answer_packs.validate_provenance(res["provenance"]) == []
            gate = gates.run_all_gates(res["text"], allowed_sources=[res], advice_enabled=True)
            assert gate.passed, f"{pair}->{home} failed gate: {gate}"


def test_invalid_scenario_inputs_raise_cleanly() -> None:
    with pytest.raises(ValueError, match="amount"):
        scenario.price_exposure(
            "EURUSD", -100, treasury_doc=SYNTH_TREASURY, decision_doc=SYNTH_DECISION
        )
    with pytest.raises(ValueError, match="home_ccy"):
        scenario.price_exposure(
            "EURUSD", 1000, home_ccy="TRY", treasury_doc=SYNTH_TREASURY, decision_doc=SYNTH_DECISION
        )
    with pytest.raises(ValueError, match="tolerance"):
        scenario.price_exposure(
            "EURUSD",
            1000,
            tolerance="yolo",
            treasury_doc=SYNTH_TREASURY,
            decision_doc=SYNTH_DECISION,
        )
    with pytest.raises(ValueError, match="unsupported scenario pair"):
        scenario.price_exposure(
            "USDJPY", 1000, treasury_doc=SYNTH_TREASURY, decision_doc=SYNTH_DECISION
        )
