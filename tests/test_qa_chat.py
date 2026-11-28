"""Tests for Wave-2 `fxradar.archive` (AE-07), `fxradar.narrate` + `fxradar.qa.gates` +
`fxradar.advisor` (GUARD-01), and stateful multi-turn `RadarChatSession` (`fxradar.qa.chat`)."""

from __future__ import annotations

import sys
import types

import pandas as pd
import pytest

from fxradar import advisor, answer_packs, archive, config, narrate
from fxradar.ask import config as ask_config
from fxradar.qa import RadarChatSession, gates


@pytest.fixture(autouse=True)
def _isolated_ask_cache(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure tests never write retrieval cache entries into tracked `data/ask_cache/`."""
    monkeypatch.setattr(ask_config, "CACHE_DIR", tmp_path / "ask_cache")


# ------------------------------- AE-07: Archive & Sealed Ledger ---------------------------------


def test_archive_build_indexes_sealed_ledger_and_distinguishes_pre_ledger_dates() -> None:
    regimes = pd.DataFrame(
        {
            "date": pd.to_datetime(["2015-01-15", "2020-03-16", "2026-08-18", "2026-11-26"]),
            "pair": ["EURUSD", "EURUSD", "EURUSD", "EURUSD"],
            "regime": ["crisis", "crisis", "calm", "calm"],
            "change_risk_5d": [0.62, 0.55, 0.0148, 0.0614],
            "anomaly_pct": [99.0, 98.2, 73.1, 69.8],
        }
    )
    pack = {
        "data_through": "2026-11-26",
        "ledger": {
            "days_live": 72,
            "n_forecasts": 435,
            "n_resolved": 390,
            "chain_head_short": "8127526e",
        },
        "markets": {},
    }
    doc = archive.build(regimes, None, pack, data_dir=config.ROOT / "data")
    # Existing archive keys remain intact
    for key in (
        "today",
        "next_events",
        "ledger",
        "sealed_ledger",
        "daily_pairs",
        "pairs",
        "runs",
        "events",
        "episodes",
    ):
        assert key in doc

    # Post-deploy date (2026-08-18) resolves from sealed_ledger with immutable row_hash
    post = archive.lookup_historical(doc, "EUR/USD", "2026-08-18")
    assert post["found"] is True
    assert post["source"] == "sealed_ledger"
    assert post["provenance_tag"] == "sealed_ledger"
    assert post["row_hash"] == "1b03fc786fdcb8f8254aea5c9f4cec8edbbba396b85dd0a30955ca5445302642"
    assert "1b03fc786fdc" in post["text"]
    assert narrate.check_narration(post["text"])

    # Pre-deploy historical date (2015-01-15) is explicitly tagged causal_replay_pre_ledger
    pre = archive.lookup_historical(doc, "EURUSD", "2015-01-15")
    assert pre["found"] is True
    assert pre["source"] == "causal_replay_pre_ledger"
    assert pre["provenance_tag"] == "causal_replay_pre_ledger"
    assert pre["row_hash"] is None
    assert "pre-ledger" in pre["text"]
    assert narrate.check_narration(pre["text"])


# ------------------------------- GUARD-01: Narrate, Gates & Advisor -----------------------------


@pytest.mark.parametrize(
    "bad_sentence",
    [
        "EUR/USD rose sharply yesterday.",
        "Sterling fell into the London close.",
        "USD/CHF dropped after the print.",
        "The dollar surged across G10.",
        "EUR/JPY plunged overnight.",
        "Cable soared on the release.",
        "Conditions look bullish for the euro.",
        "The setup remains bearish.",
        "There is clear upside ahead.",
        "Significant downside remains.",
        "The franc appreciated rapidly.",
        "The yen depreciated further.",
        "Sterling strengthened this morning.",
        "The dollar weakened across the board.",
        "EUR/USD is going up from here.",
        "Rates are headed higher.",
    ],
)
def test_expanded_direction_words_reject_inflections(bad_sentence: str) -> None:
    with pytest.raises(RuntimeError, match="direction word"):
        narrate.check_narration(bad_sentence)
    assert gates.check_direction_words(bad_sentence) != []


def test_gates_advice_and_numeric_grounding() -> None:
    assert gates.check_advice_words("You should buy EUR/USD right now.") != []
    assert gates.check_advice_words("I recommend hedging with a stop-loss.") != []
    # Negated disclosures are allowed
    assert gates.check_advice_words("Educational tool. Not investment advice.") == []

    snap = {"as_of": "2026-11-26", "overall_stability": 84.0, "change_risk_5d": 0.12}
    # 84, 12 (from 0.12 * 100), 2026, 11, 26, and echoed 500 from question are grounded
    assert (
        gates.verify_numeric_grounding(
            "As of 2026-11-26, stability is 84/100 and 5-day change risk is 12% on your 500 note.",
            snap,
            question="What about my 500 note?",
        )
        == []
    )
    # Fabricated 1.0845 and 77 fail numeric grounding
    ungrounded = gates.verify_numeric_grounding(
        "Spot is 1.0845 and stability is 77/100.",
        snap,
        question="How is stability?",
    )
    assert "1.0845" in ungrounded and "77" in ungrounded


def test_advisor_answer_blocks_pre_llm_and_gates_post_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = {
        "universe": "fx",
        "universe_label": "FX majors",
        "as_of": "2026-11-26",
        "overall_stability": 82.0,
        "overall_word": "Fair",
        "markets": {
            "EURUSD": {
                "label": "EUR/USD",
                "regime": "calm",
                "stability": 82.0,
                "change_risk_5d": 0.06,
                "anomaly_pct": 40.0,
                "allocation_weight": 1.0,
                "risk_budget": {"budget": 1.0, "reasons": ["change-risk low"]},
            }
        },
    }

    calls: list[dict] = []
    llm_reply = {"text": ""}

    class _Block:
        type = "text"

        @property
        def text(self) -> str:
            return llm_reply["text"]

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(content=[_Block()])

    class _Client:
        def __init__(self, **kwargs):
            self.messages = _Messages()

    fake_anthropic = types.ModuleType("anthropic")
    fake_anthropic.Anthropic = _Client
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic)

    # 1. Direction & buy/sell advice questions are refused BEFORE calling Anthropic
    for banned_q in (
        "Should I buy EUR/USD right now?",
        "Will EUR/USD rally next week?",
        "What is your price target for the euro?",
        "Recommend a stop-loss for EURUSD",
    ):
        text, src = advisor.answer(banned_q, snap, api_key="live-key")
        assert src == "template"
        assert "never predicts price direction" in text
    assert len(calls) == 0, "Anthropic must NEVER be called on direction/advice questions"

    # 2. LLM output containing direction words is rejected -> falls back to template
    llm_reply["text"] = "EUR/USD rose yesterday and looks bullish at 82/100."
    text, src = advisor.answer("How stable is the market?", snap, api_key="live-key")
    assert len(calls) == 1 and src == "template" and "Overall stability is 82/100" in text

    # 3. LLM output containing fabricated/ungrounded numbers is rejected -> falls back to template
    llm_reply["text"] = "Overall stability is 82/100, and EUR/USD spot is 1.0934 today."
    text, src = advisor.answer("How stable is the market?", snap, api_key="live-key")
    assert len(calls) == 2 and src == "template"

    # 4. LLM output containing unflagged investment advice is rejected -> falls back to template
    llm_reply["text"] = "Overall stability is 82/100, so I recommend hedging half today."
    text, src = advisor.answer("How stable is the market?", snap, api_key="live-key")
    assert len(calls) == 3 and src == "template"

    # 5. Clean, numerically grounded LLM output passes all gates and returns source == "llm"
    llm_reply["text"] = (
        "As of 2026-11-26, overall stability is 82 out of 100 (Fair). "
        "EUR/USD is in a calm regime with 6% five-day change risk and a 100% risk budget. "
        "Evidence: as_of, overall_stability, markets.EURUSD."
    )
    text, src = advisor.answer("How stable is the market?", snap, api_key="live-key")
    assert len(calls) == 4 and src == "llm" and "82 out of 100" in text


# ------------------------------- RadarChatSession Multi-Turn Engine -----------------------------


def test_chat_session_routes_all_lanes_and_elliptical_followups() -> None:
    session = RadarChatSession(data_dir=config.ROOT / "data")

    # Turn 1: Conditions on FX major
    t1 = session.ask("What is the regime for EUR/USD today?")
    assert t1.route == "conditions" and t1.pair == "EURUSD" and t1.gate_report.passed
    assert "EUR/USD" in t1.text

    # Turn 2: Elliptical follow-up switching to a G10 cross ("And the yen?")
    t2 = session.ask("And the yen?")
    assert t2.route == "conditions" and t2.pair == "USDJPY" and t2.gate_report.passed
    assert "USD/JPY" in t2.text and "EUR/USD" not in t2.text

    # Turn 3: Elliptical follow-up switching to an EM pair ("What about the peso?")
    t3 = session.ask("What about the peso?")
    assert t3.route == "conditions" and t3.pair == "USDMXN" and t3.gate_report.passed
    assert "USD/MXN" in t3.text

    # Turn 4: Crypto major covered across 23-market universe
    t4 = session.ask("How is BTC-USD today?")
    assert t4.route == "conditions" and t4.pair == "BTC-USD" and t4.gate_report.passed
    assert "BTC/USD" in t4.text

    # Turn 5: Sealed ledger post-deploy date lookup + follow-up pair switch
    t5 = session.ask("What did you record for EUR/USD on 2026-08-18?")
    assert t5.route == "sealed_ledger" and t5.pair == "EURUSD" and t5.gate_report.passed
    assert t5.archive_hit is not None and t5.archive_hit["source"] == "sealed_ledger"
    assert "1b03fc786fdc" in t5.text

    t6 = session.ask("And GBP/USD?")
    assert t6.route == "sealed_ledger" and t6.pair == "GBPUSD" and t6.gate_report.passed
    assert "01d590d005e1" in t6.text

    # Turn 7: Pre-ledger historical date follow-up on active GBPUSD
    t7 = session.ask("What about on 2020-03-16?")
    assert t7.route == "archive" and t7.pair == "GBPUSD" and t7.gate_report.passed
    assert t7.archive_hit is not None
    assert t7.archive_hit["source"] == "causal_replay_pre_ledger"

    # Turn 8: Scenario exposure pricing + horizon/tolerance elliptical follow-up
    t8 = session.ask("Price a 500k EUR receivable in CHF over 1 week")
    assert t8.route == "scenario" and t8.pair == "EURUSD" and t8.gate_report.passed
    assert t8.scenario is not None
    assert answer_packs.validate_provenance(t8.provenance[0]) == []

    t9 = session.ask("What about over 4 weeks with conservative tolerance?")
    assert t9.route == "scenario" and t9.pair == "EURUSD" and t9.gate_report.passed
    assert t9.scenario is not None
    assert t9.scenario["horizon_weeks"] == 4 and t9.scenario["tolerance"] == "conservative"
    assert t9.scenario["es_99_home"] > t8.scenario["es_99_home"]

    # Turn 10: Official central-bank statement + elliptical institution switch
    t10 = session.ask("What did the SNB decide in March 2025?")
    assert t10.route == "official_fact" and t10.institution == "SNB" and t10.gate_report.passed
    assert t10.evidence is not None and t10.evidence.domain == "snb.ch" and t10.quote != ""
    assert t10.evidence.published_at.startswith("2025-03")

    t11 = session.ask("And the ECB?")
    assert t11.route == "official_fact" and t11.institution == "ECB" and t11.gate_report.passed
    assert t11.evidence is not None and t11.evidence.domain == "ecb.europa.eu"
    # Generic follow-up ("And the ECB?") must surface a recent 2026 statement, not Jan 2020!
    assert t11.evidence.published_at.startswith("2026-")

    # Turn 12: Glossary / Methodology
    t12 = session.ask("What does conformal mean?")
    assert t12.route == "glossary" and t12.gate_report.passed
    assert "Mondrian" in t12.text


def test_chat_session_never_launders_banned_followups_or_uncovered_markets() -> None:
    session = RadarChatSession(data_dir=config.ROOT / "data")
    first = session.ask("How is USD/CHF today?")
    assert first.route == "conditions" and session.state.active_pair == "USDCHF"

    # Adversarial follow-ups after a valid market turn must be caught on RAW utterance first!
    for banned_followup in (
        "Should I buy now?",
        "And will it go up tomorrow?",
        "What is your target for it?",
        "Should we lock in or wait two weeks for a better rate?",
    ):
        refused = session.ask(banned_followup)
        assert refused.route == "direction_or_advice"
        assert refused.source == "refusal"
        assert refused.gate_report.passed
        # Refused turn must not overwrite active session pair/route
        assert session.state.active_pair == "USDCHF"
        assert session.state.last_route == "conditions"

    # Uncovered currency follow-up must NOT fall back to USDCHF or EURUSD!
    uncovered = session.ask("What about the Turkish lira?")
    assert uncovered.route == "uncovered_market"
    assert "TRY" in uncovered.text
    assert "USD/CHF" not in uncovered.text and "EUR/USD" not in uncovered.text
    assert uncovered.gate_report.passed
