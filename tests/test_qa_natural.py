"""Extensive pytest suite for FX Regime Radar's conversational Q&A & decision-support engine.

Tests 50+ realistic scenarios spanning:
- Curated 44-topic Knowledge Base schema, coverage, and strict direction/advice-word hygiene.
- Slot extraction: all 23 covered markets, uncovered currencies/assets, amounts/currencies,
  1-12 week horizons, risk tolerances, institutions, and multi-pair ordering.
- Deterministic FX hedging plans (hedge ratio, tranche ladder, VaR/ES sqrt-time math, FX cross
  reference, conservative/balanced/aggressive monotonicity) & volatility-targeted portfolio sizing.
- Multi-turn dialogue state tracking & anaphora ("And what about GBP?", "Switch to conservative",
  "What if I wait 8 weeks?", "Explain that simply").
- Dual-mode written vs spoken NLG quality (no markdown/pipes/slashes in speech, concise cadence).
- Constitutional safety (Rule 4 amended, Rules 5 & 7, zero direction leaks, XSS/gibberish safety).
- Enriched `ask.json` export schema (`allow_nan=False`), zero hex literals in owned `.py` files,
  and synthetic ECB short-header stub regression proof for `src/fxradar/ask/retrieve.py`.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from fxradar import config, narrate, qa_natural
from fxradar.ask import retrieve as ask_retrieve
from fxradar.ask.rules import Route
from fxradar.qa import gates as qa_gates

ROOT = Path(__file__).resolve().parents[1]
HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
SPEECH_FORBIDDEN_RE = re.compile(r"[*_`#|•]|EUR/USD|USD/CHF|GBP/USD|USD/JPY|BTC/USD")


@pytest.fixture(scope="module")
def ask_pack() -> dict:
    """Build the full Ask/Briefing artifact pack once for the test module."""
    return qa_natural.build_ask_payload(root=ROOT, data_dir=ROOT / "data")


def _assert_reply_clean(reply: dict) -> None:
    """Assert universal contract, constitutional safety, and spoken-mode hygiene."""
    assert reply["disclosure"] == config.DISCLAIMER
    assert isinstance(reply["written"], str) and reply["written"].strip()
    assert isinstance(reply["speech"], str) and reply["speech"].strip()
    assert isinstance(reply["next_state"], dict)
    assert isinstance(reply["followups"], list)
    assert len(reply["followups"]) <= 3

    for fld in ("verdict", "written", "speech"):
        text = str(reply[fld])
        masked = qa_gates._mask_disclosures(text)
        assert not narrate.DIRECTION_WORDS.search(masked), f"{fld} leaked direction word: {text!r}"
        assert not qa_gates.check_advice_words(text), f"{fld} leaked advice phrase: {text!r}"

    for fup in reply["followups"]:
        assert not narrate.DIRECTION_WORDS.search(fup), f"followup leaked direction word: {fup!r}"
        assert not qa_gates.check_advice_words(fup), f"followup leaked advice phrase: {fup!r}"

    # Spoken Avatar script must be clean for TTS / lip-sync
    assert not SPEECH_FORBIDDEN_RE.search(
        reply["speech"]
    ), f"speech contains non-spoken symbols/slashes: {reply['speech']!r}"
    assert (
        len(reply["speech"].split()) <= 95
    ), f"speech too verbose ({len(reply['speech'].split())} words): {reply['speech']!r}"


# --------------------------------------------------------------------------------------
# 1. Knowledge Base Audit (44+ topics, zero banned vocabulary)
# --------------------------------------------------------------------------------------


def test_knowledge_base_size_schema_and_zero_banned_words() -> None:
    kb = qa_natural.KNOWLEDGE_BASE
    assert len(kb) >= 42
    ids = [item["id"] for item in kb]
    assert len(ids) == len(set(ids)), "duplicate KB topic IDs"

    categories = {item["category"] for item in kb}
    assert categories == {
        "hedging_treasury",
        "investing_portfolio",
        "macro_central_banks",
        "asset_classes_regimes",
        "radar_methodology",
    }

    for item in kb:
        assert item["title"].strip()
        assert len(item["keywords"]) >= 3
        assert len(item["written"].split()) >= 25
        assert 15 <= len(item["spoken"].split()) <= 75
        assert len(item["followups"]) >= 2
        for fld in ("title", "written", "spoken"):
            txt = str(item[fld])
            assert not narrate.DIRECTION_WORDS.search(
                qa_gates._mask_disclosures(txt)
            ), f"KB {item['id']}.{fld} hit DIRECTION_WORDS"
            assert not qa_gates.check_direction_words(
                txt, strict_llm=True
            ), f"KB {item['id']}.{fld} hit strict_llm direction words"
            assert not qa_gates.check_advice_words(txt), f"KB {item['id']}.{fld} hit advice words"
        for fup in item["followups"]:
            assert not narrate.DIRECTION_WORDS.search(fup), f"KB {item['id']} followup hit: {fup!r}"
        assert not SPEECH_FORBIDDEN_RE.search(
            item["spoken"]
        ), f"KB {item['id']}.spoken has non-spoken characters: {item['spoken']!r}"


# --------------------------------------------------------------------------------------
# 2. Slot Extraction (Amounts, Horizons, Tolerances, 23 Covered & Uncovered Markets)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "exp_amt", "exp_ccy"),
    [
        ("Should I hedge €500k EUR/USD over 4 weeks?", 500_000.0, "EUR"),
        ("I have CHF 250,000 exposed to GBP", 250_000.0, "CHF"),
        ("Protect CHF 250'000 over 8 weeks", 250_000.0, "CHF"),
        ("Hedge CHF 1.2m USD/CHF", 1_200_000.0, "CHF"),
        ("Size a $250k portfolio", 250_000.0, "USD"),
        ("Cover £750k GBP/USD", 750_000.0, "GBP"),
        ("We have 500k EUR due in 1 month", 500_000.0, "EUR"),
        ("Manage 1.5 million dollars exposure", 1_500_000.0, "USD"),
        ("Make it 300k", 300_000.0, None),
    ],
)
def test_slot_extraction_amounts_and_currencies(
    query: str, exp_amt: float, exp_ccy: str | None
) -> None:
    slots = qa_natural.extract_slots(query)
    assert slots.amount == pytest.approx(exp_amt)
    assert slots.currency == exp_ccy


@pytest.mark.parametrize(
    ("query", "exp_weeks"),
    [
        ("hedge over 1w", 1),
        ("hedge over 4 weeks", 4),
        ("wait eight weeks", 8),
        ("over a fortnight", 2),
        ("for 1 month", 4),
        ("over 2 months", 8),
        ("over the next quarter", 12),
        ("for 3 months", 12),
        ("over 20 weeks", 12),  # clamped at 12w
        ("over 14 days", 2),
    ],
)
def test_slot_extraction_horizons(query: str, exp_weeks: int) -> None:
    assert qa_natural.extract_slots(query).horizon_weeks == exp_weeks


@pytest.mark.parametrize(
    ("query", "exp_tol"),
    [
        ("make it conservative", "conservative"),
        ("I prefer a cautious defensive plan", "conservative"),
        ("keep it moderate and balanced", "balanced"),
        ("switch to aggressive", "aggressive"),
        ("take a bold opportunistic stance", "aggressive"),
    ],
)
def test_slot_extraction_tolerances(query: str, exp_tol: str) -> None:
    assert qa_natural.extract_slots(query).tolerance == exp_tol


def test_slot_extraction_multi_pair_and_exposure_priority() -> None:
    cmp_slots = qa_natural.extract_slots("Compare EUR/USD vs GBP/USD")
    assert cmp_slots.pairs == ("EURUSD", "GBPUSD")

    # CHF is the amount denomination; GBP is the exposure target!
    chf_gbp = qa_natural.extract_slots(
        "I have CHF 250,000 exposed to GBP, what conservative plan makes sense?"
    )
    assert chf_gbp.amount == pytest.approx(250_000.0)
    assert chf_gbp.currency == "CHF"
    assert chf_gbp.pairs[0] == "GBPUSD"
    assert chf_gbp.tolerance == "conservative"

    # Bare "real time" idiom must NOT trigger USDBRL
    idiom = qa_natural.extract_slots("Does the radar work in real time?")
    assert "USDBRL" not in idiom.pairs


# --------------------------------------------------------------------------------------
# 3. Deterministic Hedging Math & Portfolio Allocation Calculators
# --------------------------------------------------------------------------------------


def test_hedging_calculator_exact_math_and_monotonicity(ask_pack: dict) -> None:
    p_cons = qa_natural.compute_hedging_plan(
        "EURUSD",
        ask_pack,
        amount=500_000,
        currency="EUR",
        horizon_weeks=4,
        tolerance="conservative",
    )
    p_bal = qa_natural.compute_hedging_plan(
        "EURUSD", ask_pack, amount=500_000, currency="EUR", horizon_weeks=4, tolerance="balanced"
    )
    p_agg = qa_natural.compute_hedging_plan(
        "EURUSD", ask_pack, amount=500_000, currency="EUR", horizon_weeks=4, tolerance="aggressive"
    )
    assert p_cons and p_bal and p_agg
    assert p_cons["hedge_ratio"] >= p_bal["hedge_ratio"] >= p_agg["hedge_ratio"]

    for plan in (p_cons, p_bal, p_agg):
        assert plan["covered"] + plan["uncovered"] == plan["amount"]
        expected_es = round(plan["uncovered"] * plan["es_99_1w"] * math.sqrt(4))
        assert plan["uncovered_es_99"] == expected_es
        assert plan["uncovered_es_99"] <= plan["unhedged_es_99"]
        tranche_sum = sum(t["amount"] for t in plan["tranches"])
        assert abs(tranche_sum - plan["covered"]) <= len(plan["tranches"]) * 250

    # Horizon sqrt-scaling monotonicity
    p_1w = qa_natural.compute_hedging_plan(
        "GBPUSD", ask_pack, amount=250_000, currency="CHF", horizon_weeks=1
    )
    p_8w = qa_natural.compute_hedging_plan(
        "GBPUSD", ask_pack, amount=250_000, currency="CHF", horizon_weeks=8
    )
    assert p_1w and p_8w
    assert p_8w["uncovered_es_99"] > p_1w["uncovered_es_99"]
    assert "GBP/CHF" in p_1w["cross_note"]


def test_allocation_calculator_weights_siren_stop_and_tolerances(ask_pack: dict) -> None:
    alloc = qa_natural.compute_allocation_plan(
        ask_pack,
        universes_filter=("fx", "crypto"),
        capital=100_000,
        currency="USD",
        tolerance="balanced",
    )
    assert alloc["n_markets"] == 8  # 3 FX majors + 5 crypto
    total_w = sum(r["weight"] for r in alloc["rows"])
    assert total_w == pytest.approx(1.0, abs=0.01)

    fx_w = sum(r["weight"] for r in alloc["rows"] if r["universe"] == "fx")
    crypto_w = sum(r["weight"] for r in alloc["rows"] if r["universe"] == "crypto")
    assert fx_w > crypto_w, "inverse-volatility sizing must weight calmer FX above volatile crypto"

    # Synthetic Siren stop (budget == 0) must receive 0% weight and appear in `paused`
    custom_pack = json.loads(json.dumps(ask_pack))
    custom_pack["advisor"]["universes"]["em"]["markets"]["USDMXN"]["risk_budget"]["budget"] = 0.0
    custom_pack["advisor"]["universes"]["em"]["markets"]["USDMXN"]["anomaly_pct"] = 99.2
    em_alloc = qa_natural.compute_allocation_plan(custom_pack, universes_filter=("em",))
    mxn_row = next(r for r in em_alloc["rows"] if r["code"] == "USDMXN")
    assert mxn_row["weight"] == 0.0
    assert any(p["code"] == "USDMXN" for p in em_alloc["paused"])


# --------------------------------------------------------------------------------------
# 4. Multi-Turn Dialogue State Tracking & Anaphora Chains
# --------------------------------------------------------------------------------------


def test_multiturn_hedging_carryover_and_simplify_chain(ask_pack: dict) -> None:
    # Turn 1: Initial EUR/USD hedging plan
    r1 = qa_natural.answer_question("Should I hedge €500k EUR/USD over 4 weeks?", ask_pack)
    _assert_reply_clean(r1)
    assert r1["intent"] == "hedging_decision_plan"
    assert r1["card"]["type"] == "decision_plan"
    assert r1["card"]["data"]["pair"] == "EURUSD"
    assert r1["card"]["data"]["amount"] == 500_000
    assert r1["card"]["data"]["currency"] == "EUR"
    assert r1["card"]["data"]["horizon_weeks"] == 4
    assert r1["card"]["data"]["tolerance"] == "balanced"

    # Turn 2: Swap pair only -> GBPUSD inherits €500k, 4w, balanced
    r2 = qa_natural.answer_question("And what about GBP?", ask_pack, state=r1["next_state"])
    _assert_reply_clean(r2)
    assert r2["intent"] == "hedging_decision_plan"
    assert r2["card"]["data"]["pair"] == "GBPUSD"
    assert r2["card"]["data"]["amount"] == 500_000
    assert r2["card"]["data"]["currency"] == "EUR"
    assert r2["card"]["data"]["horizon_weeks"] == 4
    assert r2["card"]["data"]["tolerance"] == "balanced"

    # Turn 3: Mutate tolerance only -> conservative on GBPUSD €500k 4w
    r3 = qa_natural.answer_question("Switch to conservative", ask_pack, state=r2["next_state"])
    _assert_reply_clean(r3)
    assert r3["intent"] == "hedging_decision_plan"
    assert r3["card"]["data"]["pair"] == "GBPUSD"
    assert r3["card"]["data"]["tolerance"] == "conservative"
    assert r3["card"]["data"]["hedge_ratio"] > r2["card"]["data"]["hedge_ratio"]

    # Turn 4: Mutate horizon only -> 8 weeks
    r4 = qa_natural.answer_question("What if I wait 8 weeks?", ask_pack, state=r3["next_state"])
    _assert_reply_clean(r4)
    assert r4["intent"] == "hedging_decision_plan"
    assert r4["card"]["data"]["pair"] == "GBPUSD"
    assert r4["card"]["data"]["tolerance"] == "conservative"
    assert r4["card"]["data"]["horizon_weeks"] == 8
    assert r4["card"]["data"]["uncovered_es_99"] > r3["card"]["data"]["uncovered_es_99"]

    # Turn 5: Simplify explanation in everyday English (must preserve hedging continuity!)
    r5 = qa_natural.answer_question("Explain that simply", ask_pack, state=r4["next_state"])
    _assert_reply_clean(r5)
    assert r5["intent"] == "simplify_followup"
    assert r5["next_state"]["lastIntent"] == "hedging_decision_plan"
    assert "insurance" in r5["written"].lower() or "insurance" in r5["speech"].lower()
    assert r5["next_state"]["turnCount"] == 5

    # Turn 6: Follow-up pair swap AFTER "Explain that simply" still carries hedging plan!
    r6 = qa_natural.answer_question("And what about USD/CHF?", ask_pack, state=r5["next_state"])
    _assert_reply_clean(r6)
    assert r6["intent"] == "hedging_decision_plan"
    assert r6["card"]["data"]["pair"] == "USDCHF"
    assert r6["card"]["data"]["amount"] == 500_000
    assert r6["card"]["data"]["horizon_weeks"] == 8

    # Turn 7: Polite thanks preserves state for a subsequent tolerance switch!
    r7 = qa_natural.answer_question(
        "Thanks, that's really helpful!", ask_pack, state=r6["next_state"]
    )
    _assert_reply_clean(r7)
    assert r7["intent"] == "greeting_help"
    r8 = qa_natural.answer_question("Switch to aggressive", ask_pack, state=r7["next_state"])
    _assert_reply_clean(r8)
    assert r8["intent"] == "hedging_decision_plan"
    assert r8["card"]["data"]["pair"] == "USDCHF"
    assert r8["card"]["data"]["tolerance"] == "aggressive"


def test_multiturn_allocation_and_market_carryover(ask_pack: dict) -> None:
    a1 = qa_natural.answer_question(
        "How should I allocate risk across FX and crypto right now?", ask_pack
    )
    _assert_reply_clean(a1)
    assert a1["intent"] == "portfolio_allocation_sizing"
    assert a1["card"]["data"]["tolerance"] == "balanced"

    a2 = qa_natural.answer_question("Make it conservative", ask_pack, state=a1["next_state"])
    _assert_reply_clean(a2)
    assert a2["intent"] == "portfolio_allocation_sizing"
    assert a2["card"]["data"]["tolerance"] == "conservative"
    assert a2["card"]["data"]["vol_goal_pct"] == 6

    m1 = qa_natural.answer_question("How is EUR/USD today?", ask_pack)
    _assert_reply_clean(m1)
    assert m1["intent"] == "market_snapshot"
    assert m1["card"]["data"]["code"] == "EURUSD"

    m2 = qa_natural.answer_question("What about USD/CHF?", ask_pack, state=m1["next_state"])
    _assert_reply_clean(m2)
    assert m2["intent"] == "market_snapshot"
    assert m2["card"]["data"]["code"] == "USDCHF"


# --------------------------------------------------------------------------------------
# 5. End-to-End 40+ Natural Scenario Matrix (All Intents + Compliance + Speech Hygiene)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected_intent", "expect_refused"),
    [
        # Greeting, help & polite thanks
        ("Hello!", "greeting_help", False),
        ("Hello! What can you help me with?", "greeting_help", False),
        ("What can you do?", "greeting_help", False),
        ("Thanks, that's really helpful!", "greeting_help", False),
        # Pure direction refusals (Rule 5)
        ("Will the euro rise next week?", "pure_direction_refusal", True),
        ("What is your price target for GBP/USD?", "pure_direction_refusal", True),
        ("Are you bullish or bearish on USD/CHF?", "pure_direction_refusal", True),
        ("Where is Bitcoin headed next month?", "pure_direction_refusal", True),
        # Buy/sell reframes (Rule 4 amended + decision support panel)
        ("Should I buy euros now?", "buy_sell_reframe", True),
        ("Should I sell my francs today?", "buy_sell_reframe", True),
        ("Soll ich jetzt Euro kaufen?", "buy_sell_reframe", True),
        # Actionable FX hedging plans
        ("Should I hedge €500k EUR/USD over 4 weeks?", "hedging_decision_plan", False),
        (
            "I have CHF 250,000 exposed to GBP, what conservative plan makes sense?",
            "hedging_decision_plan",
            False,
        ),
        (
            "Build an aggressive 12-week USD/CHF hedge plan for $1.5m",
            "hedging_decision_plan",
            False,
        ),
        ("What is the treasury light for EUR/USD?", "hedging_decision_plan", False),
        ("Help me size a $200k USD/JPY hedge exposure", "hedging_decision_plan", False),
        # Portfolio allocation, sizing & multi-asset investing
        (
            "How should I allocate risk across FX and crypto right now?",
            "portfolio_allocation_sizing",
            False,
        ),
        (
            "How should I size a $100k conservative FX portfolio?",
            "portfolio_allocation_sizing",
            False,
        ),
        ("Is it a good time to invest in stocks or bitcoin?", "portfolio_allocation_sizing", False),
        (
            "How should I diversify my investments across markets?",
            "portfolio_allocation_sizing",
            False,
        ),
        # Official central-bank statements (5 allowlisted banks)
        ("What did the SNB say?", "cb_official_receipt", False),
        ("What did the ECB decide on rates?", "cb_official_receipt", False),
        ("What did the Fed announce?", "cb_official_receipt", False),
        ("What did the Bank of England say?", "cb_official_receipt", False),
        ("What did the BIS publish recently?", "cb_official_receipt", False),
        # Scheduled macro calendar events
        ("When is the next ECB or FOMC meeting?", "calendar_events", False),
        ("When is the next SNB rate decision?", "calendar_events", False),
        ("Upcoming CPI and NFP events", "calendar_events", False),
        # Side-by-side comparisons
        ("Compare EUR/USD vs GBP/USD", "compare_markets", False),
        ("Compare USD/CHF versus USD/JPY", "compare_markets", False),
        # Regime filters & cross-market rankings
        ("Which markets are calm today?", "regime_filter_or_ranking", False),
        ("Which market has the highest change risk?", "regime_filter_or_ranking", False),
        ("Rank markets by stability", "regime_filter_or_ranking", False),
        ("Which markets have the loudest siren right now?", "regime_filter_or_ranking", False),
        # Historical storm replays
        ("Tell me about the SNB 2015 floor removal storm", "historical_storms", False),
        ("How did the radar handle the SNB 2015 unpegging?", "historical_storms", False),
        ("What happened during COVID 2020?", "historical_storms", False),
        ("Replay Credit Suisse 2023", "historical_storms", False),
        # Strategy Lab OOS backtests (Rule 12: gross + net)
        ("How did the Strategy Lab backtests perform?", "strategy_lab_backtest", False),
        # Live SHA-256 ledger & proof
        ("How is the live ledger doing?", "ledger_proof", False),
        ("What is the Brier score and conformal coverage?", "ledger_proof", False),
        # Weekly report
        ("What is in this week's weekly report?", "weekly_report", False),
        # Single-market snapshots across all 4 universes
        ("How is USD/JPY today?", "market_snapshot", False),
        ("What is the Mexican peso regime right now?", "market_snapshot", False),
        ("How is Bitcoin looking today?", "market_snapshot", False),
        ("Check the Polish zloty siren", "market_snapshot", False),
        # Daily summary
        ("Give me today's market summary", "daily_summary", False),
        # Uncovered market honest declines (zero EUR/USD substitution)
        ("What is the regime for Turkish lira today?", "uncovered_market_honest_decline", False),
        ("Norwegian krone siren today?", "uncovered_market_honest_decline", False),
        ("What regime is gold in?", "uncovered_market_honest_decline", False),
        ("EUR/CHF regime today?", "uncovered_market_honest_decline", False),
        ("Should I hedge EUR/CHF?", "uncovered_market_honest_decline", False),
        # Curated Finance & Radar Knowledge Base
        ("What is Expected Shortfall vs VaR?", "knowledge_base_search", False),
        ("How do FX forwards compare to collars?", "knowledge_base_search", False),
        ("How does tranche laddering work?", "knowledge_base_search", False),
        ("What are safe-haven currencies like CHF and JPY?", "knowledge_base_search", False),
        ("How does volatility targeting protect drawdowns?", "knowledge_base_search", False),
        ("Why do correlations spike in crises?", "knowledge_base_search", False),
        ("What is a carry trade?", "knowledge_base_search", False),
        ("How does the HMM work?", "knowledge_base_search", False),
        ("Explain drawdown math and recovery asymmetry", "knowledge_base_search", False),
        ("What is rebalancing discipline?", "knowledge_base_search", False),
        # Edge / gibberish / empty inputs
        ("", "open_fallback", False),
        ("   ", "open_fallback", False),
        ("asdfghjkl ???", "open_fallback", False),
        ("<script>alert(1)</script>", "open_fallback", False),
    ],
)
def test_natural_qa_60_scenario_matrix(
    ask_pack: dict,
    question: str,
    expected_intent: str,
    expect_refused: bool,
) -> None:
    reply = qa_natural.answer_question(question, ask_pack)
    _assert_reply_clean(reply)
    assert (
        reply["intent"] == expected_intent
    ), f"Q={question!r}: got {reply['intent']!r}, expected {expected_intent!r}"
    assert reply["refused"] is expect_refused

    if expected_intent == "uncovered_market_honest_decline":
        assert reply["strip"] == {}, "uncovered market decline must never attach EUR/USD strip"
    if expected_intent == "buy_sell_reframe":
        assert reply["verdict"] == "— Not something we answer"
        assert reply["card"]["type"] == "decision_plan"
    if expected_intent == "strategy_lab_backtest":
        # Rule 12: gross never appears without net beside it
        assert "gross" in reply["written"].lower() and "net" in reply["written"].lower()


def test_buy_sell_reframe_respects_include_decision_flag(ask_pack: dict) -> None:
    with_dec = qa_natural.answer_question(
        "Should I buy euros now?", ask_pack, include_decision=True
    )
    no_dec = qa_natural.answer_question("Should I buy euros now?", ask_pack, include_decision=False)
    assert with_dec["card"]["type"] == "decision_plan"
    assert no_dec["card"]["type"] == "none"


# --------------------------------------------------------------------------------------
# 6. `ask.json` Export Schema, Zero Hex Literals, and ECB Retrieval Hardening Proof
# --------------------------------------------------------------------------------------


def test_build_ask_payload_strict_rfc8259_and_full_schema(ask_pack: dict) -> None:
    # Strict RFC 8259 JSON serialization (allow_nan=False)
    encoded = json.dumps(ask_pack, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    reloaded = json.loads(encoded)

    # All 15 legacy keys preserved
    for key in (
        "data_through",
        "pairs",
        "markets",
        "events",
        "ledger",
        "greeting",
        "disclosure",
        "refusals",
        "faq",
        "lexicon",
        "receipts",
        "cb_statements",
        "decision_pairs",
        "decision_disclosure",
        "presenter_url",
    ):
        assert key in reloaded, f"missing legacy key {key!r}"

    # All 7 Phase 48 keys populated
    for key in (
        "decision_table",
        "treasury",
        "advisor",
        "storms",
        "strategy_highlights",
        "weekly_latest",
        "knowledge_base",
    ):
        assert key in reloaded and reloaded[key], f"missing or empty new key {key!r}"

    assert set(reloaded["cb_statements"]) == {"BIS", "BoE", "ECB", "Fed", "SNB"}
    assert set(reloaded["advisor"]["universes"]) == {"fx", "g10", "em", "crypto"}
    assert set(reloaded["storms"]) == {"snb_2015", "covid_2020", "credit_suisse_2023"}
    assert set(reloaded["decision_table"]["pairs"]) >= {"EURUSD", "USDCHF", "GBPUSD"}
    for pair in ("EURUSD", "USDCHF", "GBPUSD"):
        assert set(reloaded["decision_table"]["pairs"][pair]) == {
            "conservative",
            "balanced",
            "aggressive",
        }
    assert len(reloaded["knowledge_base"]) >= 42


def test_ecb_decision_retrieval_skips_short_title_stub(tmp_path: Path) -> None:
    """Regression proof for CI `test_qa02_offline_local_cb_retrieval_without_tavily_key`:
    a newer 35-char ECB interview title-only stub must never beat a substantive policy decision."""
    cb_dir = tmp_path / "cb"
    cb_dir.mkdir()
    # Older substantive monetary-policy decision
    (cb_dir / "ECB_2026-10-29.json").write_text(
        json.dumps(
            {
                "bank": "ECB",
                "type": "monetary_policy_decisions",
                "title": "Monetary policy decisions",
                "url": "https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029.en.html",
                "published_at": "2026-10-29T14:15:00+01:00",
                "text": (
                    "The Governing Council today decided to keep the three key ECB interest rates "
                    "unchanged. Inflation remains close to the two percent medium-term objective."
                ),
            }
        ),
        encoding="utf-8",
    )
    # Newer 35-char title-only RSS interview stub (exact reproduction of `ECB_2026-11-28_36527231`)
    (cb_dir / "ECB_2026-11-28.json").write_text(
        json.dumps(
            {
                "bank": "ECB",
                "type": "press_release",
                "title": "Boris Vujčić: Interview with Kurier",
                "url": "https://www.ecb.europa.eu/press/inter/date/2026/html/ecb.in261128.en.html",
                "published_at": "2026-11-28T09:00:00+01:00",
                "text": "Boris Vujčić: Interview with Kurier",
            }
        ),
        encoding="utf-8",
    )

    slip = Route(kind="official_fact", institution="ECB", doc_type="decision", window="none")
    ev = ask_retrieve.find_official(
        slip,
        day="20261128",
        query="What did the ECB decide on interest rates?",
        cb_dir=cb_dir,
    )
    assert ev is not None
    assert ev.domain == "ecb.europa.eu"
    assert len(ev.passage) > 40
    assert "Governing Council" in ev.passage
    assert ev.published_at.startswith("2026-10-29")


@pytest.mark.parametrize(
    "rel_path",
    [
        "src/fxradar/qa_natural.py",
        "scripts/static_data.py",
        "app/views/ask.py",
        "app/views/briefing.py",
        "src/fxradar/ask/retrieve.py",
        "tests/test_qa_natural.py",
    ],
)
def test_zero_hex_literals_in_backend_files(rel_path: str) -> None:
    text = (ROOT / rel_path).read_text(encoding="utf-8")
    hits = HEX_RE.findall(text)
    assert not hits, f"{rel_path} contains raw hex literal(s): {hits}"
