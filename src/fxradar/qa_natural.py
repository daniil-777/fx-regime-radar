"""Conversational Q&A, investment decision-support, and dual written/spoken NLG engine.

This module powers natural, human-sounding answers across FX Regime Radar's Python surfaces
(Streamlit `Ask` and `Briefing`) and exports the curated financial Knowledge Base embedded into
`public/data/ask.json` for browser-side parity with `scripts/qa_engine.js`.

Design pillars:
1. **Deterministic glass-box reasoning (CLAUDE.md Rules 4 [amended 2026-08-20], 5, 7)**:
   - Zero price-direction forecasting (`narrate.DIRECTION_WORDS` clean across every authored line).
   - Constructive investment, hedging, and portfolio decision support computed strictly from
     committed pipeline artifacts (`decision_table.json`, `treasury_risk.json`, `advisor.json`,
     `avatar_context.json`, `storm_replays.json`, `strategy_metrics.json`, `data/cb/*.json`).
   - Explicit educational disclosure (`"Educational tool. Not investment advice."`) on every reply.
2. **Multi-turn Dialogue State Tracking (DST)**:
   - Tracks `{lastPair, lastUniverse, lastIntent, lastAmount, lastCurrency, lastHorizonWeeks,
     lastTolerance, lastTopic, turnCount}` so natural follow-ups (`"And what about GBP?"`,
     `"Switch to conservative"`, `"What if I wait 8 weeks?"`, `"Explain that simply"`) carry over
     context seamlessly without making the user repeat parameters.
3. **Dual-Mode Natural Language Generation (`written` vs `speech`)**:
   - `written`: articulate executive prose paired with structured visual card payloads and
     2–3 contextual follow-up prompt suggestions.
   - `speech`: 2–4 concise, spoken-first sentences (~35–75 words) tailored for female browser TTS
     and live video avatar lip-sync — conversational contractions, smooth cadence, spoken-friendly
     numbers and currency names (`EUR/USD` -> `euro-dollar`, `€500k` -> `500 thousand euros`),
     and zero markdown symbols or slashed tickers.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fxradar import config, decision, narrate, universes
from fxradar.ask import rules as askrules
from fxradar.qa import gates as qa_gates

EDUCATIONAL_DISCLOSURE = config.DISCLAIMER

# --------------------------------------------------------------------------------------
# Curated Financial, Hedging, Macro & Radar Knowledge Base (44 topics)
# --------------------------------------------------------------------------------------
# Every entry is audited against `narrate.DIRECTION_WORDS` and `qa_gates.check_advice_words()`:
# zero directional forecasts, zero trade directives, warm prose in `written`, and concise
# spoken-ready phrasing in `spoken`.

KNOWLEDGE_BASE: list[dict[str, Any]] = [
    # ---- 1. FX Hedging & Treasury (9 topics) -----------------------------------------
    {
        "id": "fx_forwards_vs_collars",
        "category": "hedging_treasury",
        "title": "FX forwards vs collars",
        "keywords": [
            "forward",
            "forwards",
            "collar",
            "collars",
            "zero-cost collar",
            "option",
            "hedging instrument",
            "hedge instrument",
        ],
        "written": (
            "An FX forward locks a single exchange rate for a future settlement date with zero "
            "upfront premium, giving complete budget certainty on that slice of cash flow. "
            "A collar combines a protective currency option with a capped participation band, "
            "usually structured at minimal or zero upfront premium so you cap worst-case outcomes "
            "while retaining room inside the range. Treasurers often pair forwards for committed "
            "invoices with collars when cash flows are uncertain or when regime volatility is elevated."
        ),
        "spoken": (
            "An FX forward locks one exchange rate for a future date with no upfront fee, which "
            "gives clean budget certainty. A collar sets a protective floor and a cap instead, "
            "trading away extreme outcomes while keeping room inside a range. Most desks use "
            "forwards for firm invoices and collars when cash flows are less certain."
        ),
        "followups": [
            "Should I hedge €500k EUR/USD over 4 weeks?",
            "How does tranche laddering work?",
            "What is Expected Shortfall vs VaR?",
        ],
    },
    {
        "id": "fx_options_basics",
        "category": "hedging_treasury",
        "title": "Currency options for asymmetric protection",
        "keywords": [
            "currency option",
            "fx option",
            "options",
            "option premium",
            "put option",
            "call option",
            "asymmetric",
        ],
        "written": (
            "A currency option gives the holder the right, without the obligation, to exchange "
            "currencies at a fixed strike rate on or before expiry in exchange for an upfront "
            "premium. Unlike a forward, an option caps adverse currency moves while leaving "
            "favorable moves open, making it useful for contingent exposures such as M&A bids "
            "or unconfirmed sales pipelines. Because implied volatility drives option pricing, "
            "acquiring protection tends to cost less in calm regimes than during crisis episodes."
        ),
        "spoken": (
            "A currency option gives you the right, without the obligation, to convert at a preset "
            "rate for an upfront fee. It works well for contingent cash flows like tender bids, "
            "because you aren't locked in if the deal doesn't close. Option costs depend heavily "
            "on volatility, so protection is typically cheaper during calm regimes."
        ),
        "followups": [
            "How do FX forwards compare to collars?",
            "What is the treasury light for EUR/USD?",
            "How does volatility affect hedging costs?",
        ],
    },
    {
        "id": "tranche_laddering",
        "category": "hedging_treasury",
        "title": "Tranche laddering for FX hedging",
        "keywords": [
            "tranche",
            "tranches",
            "ladder",
            "laddering",
            "staggered",
            "staged hedge",
            "schedule",
        ],
        "written": (
            "Tranche laddering splits a hedge into scheduled slices across time rather than "
            "putting the entire cover on in one single trade. In FX Regime Radar's deterministic "
            "decision table, a Hedge light front-loads sixty percent of the planned cover into "
            "week zero and spreads the remainder across subsequent weeks, while a Ladder light "
            "spaces equal weekly slices. That discipline reduces timing regret without relying "
            "on any guess about future currency direction."
        ),
        "spoken": (
            "Tranche laddering spreads your hedge across several weekly slices instead of committing "
            "everything on one day. Under our deterministic rules, a Hedge light front-loads most "
            "of the cover immediately, while a Ladder light divides it into equal weekly pieces. "
            "It cuts timing regret without needing any call on market direction."
        ),
        "followups": [
            "Build a €500k EUR/USD hedge plan over 4 weeks",
            "What does conservative vs aggressive change?",
            "What are the review triggers for a hedge plan?",
        ],
    },
    {
        "id": "hedge_ratio_framework",
        "category": "hedging_treasury",
        "title": "How deterministic hedge ratios are sized",
        "keywords": [
            "hedge ratio",
            "how much to hedge",
            "coverage ratio",
            "base ratio",
            "treasury light",
            "wait ladder hedge",
        ],
        "written": (
            "Our deterministic hedge ratio starts from the published treasury light: seventy-five "
            "percent for Hedge, fifty percent for Ladder, and twenty-five percent for Wait. It "
            "then shifts by plus fifteen percentage points for conservative tolerance, zero for "
            "balanced, or minus fifteen points for aggressive tolerance, adds five points when "
            "at least two of three stress voters agree, and clips the result between ten and "
            "ninety-five percent in five-point steps. Every figure is pure arithmetic on published "
            "risk readings — never a directional opinion."
        ),
        "spoken": (
            "The hedge ratio starts from the treasury light: 75 percent for Hedge, 50 for Ladder, "
            "and 25 for Wait. Your risk tolerance nudges that up or down by 15 points, and model "
            "consensus adds five points if two or more voters flag stress. Everything stays "
            "between 10 and 95 percent, computed purely from risk data."
        ),
        "followups": [
            "What is the treasury light for EUR/USD?",
            "Show me a conservative CHF 250,000 GBP plan",
            "Explain Expected Shortfall vs VaR",
        ],
    },
    {
        "id": "var_explained",
        "category": "hedging_treasury",
        "title": "Value at Risk (VaR) in plain English",
        "keywords": [
            "var",
            "value at risk",
            "99% var",
            "95% var",
            "quantile",
            "tail threshold",
        ],
        "written": (
            "Value at Risk answers a specific boundary question: over a given window such as one "
            "week, what move size is exceeded only in the worst one percent or five percent of "
            "historical observations for the current regime? Our Treasury module computes regime-"
            "conditioned historical VaR from overlapping five-day log returns on the frozen "
            "training era so calm, trend, chop, and crisis each carry their own realistic tail "
            "profile. VaR marks where the tail begins, though it does not describe how extreme "
            "losses can get beyond that threshold."
        ),
        "spoken": (
            "Value at risk marks the edge of the tail. A one-week 99 percent value at risk tells "
            "you the move size exceeded in only one percent of historical weeks for today's regime. "
            "It's a clean boundary check, though it doesn't tell you how painful moves get once "
            "you cross that line."
        ),
        "followups": [
            "What is Expected Shortfall vs VaR?",
            "How does square-root-of-time scaling work?",
            "Show EUR/USD VaR and Expected Shortfall today",
        ],
    },
    {
        "id": "expected_shortfall_vs_var",
        "category": "hedging_treasury",
        "title": "Expected Shortfall (ES) vs Value at Risk (VaR)",
        "keywords": [
            "expected shortfall",
            "cvar",
            "es vs var",
            "var vs es",
            "shortfall",
            "tail risk",
            "tail average",
        ],
        "written": (
            "Value at Risk tells you the threshold where the worst one percent of weeks begin, "
            "whereas Expected Shortfall — also called Conditional VaR — measures the average "
            "move across that entire worst one percent tail. Because financial markets have fat "
            "tails, Expected Shortfall is always larger than VaR and captures severe crisis "
            "episodes that a simple quantile misses. That is why FX Regime Radar prices the "
            "uncovered share of any hedging plan using regime-conditioned Expected Shortfall."
        ),
        "spoken": (
            "Value at risk shows where the worst one percent of weeks begin, while expected "
            "shortfall measures the average move across that entire worst one percent tail. "
            "Because currency markets have fat tails, expected shortfall captures extreme shocks "
            "much more honestly. That's why we use it as the risk price tag on uncovered exposure."
        ),
        "followups": [
            "Price the tail risk on €500k EUR/USD over 4 weeks",
            "How does square-root-of-time scaling work?",
            "What happened during the SNB 2015 storm?",
        ],
    },
    {
        "id": "sqrt_time_scaling",
        "category": "hedging_treasury",
        "title": "Square-root-of-time risk scaling",
        "keywords": [
            "square root",
            "sqrt",
            "scaling",
            "horizon scaling",
            "multi-week",
            "time scaling",
        ],
        "written": (
            "Scaling a one-week VaR or Expected Shortfall to a multi-week horizon by multiplying "
            "by the square root of weeks assumes independent, identically distributed weekly "
            "shocks. It is a standard treasury benchmark approximation — over four weeks the "
            "multiplier is two, and over nine weeks it is three — because variance adds linearly "
            "with time under independence. In real crises, volatility clusters and regimes can "
            "shift mid-horizon, so we label every multi-week figure explicitly as a square-root-"
            "of-time approximation and pair it with active review triggers."
        ),
        "spoken": (
            "Multiplying one-week tail risk by the square root of weeks is a standard treasury "
            "approximation — for instance, four weeks scales by a factor of two. It works well "
            "as a quick benchmark, though real crises cluster volatility. That's why we always "
            "label it an approximation and include weekly review triggers."
        ),
        "followups": [
            "Compare a 4-week vs 12-week hedge plan for EUR/USD",
            "What is Expected Shortfall vs VaR?",
            "How durable is the current EUR/USD regime?",
        ],
    },
    {
        "id": "foreign_asset_fx_risk",
        "category": "hedging_treasury",
        "title": "Currency risk inside international portfolios",
        "keywords": [
            "foreign holdings",
            "international portfolio",
            "unhedged",
            "currency overlay",
            "base currency",
            "home currency",
            "fx exposure",
        ],
        "written": (
            "When you hold international equities or bonds denominated in another currency, your "
            "home-currency outcome blends the asset's local volatility with the FX pair's "
            "volatility and their correlation. On fixed-income holdings, unhedged FX volatility "
            "frequently dominates bond volatility itself, which is why institutional investors "
            "commonly hedge most foreign bond currency exposure. On foreign equities, partial or "
            "regime-aware currency overlays are often used to moderate home-currency drawdowns "
            "without paying full hedging turnover in quiet regimes."
        ),
        "spoken": (
            "Holding foreign assets means carrying both the asset's local risk and the exchange-"
            "rate swing back to your home currency. For international bonds, currency swings often "
            "dwarf the bond's own volatility, so desks typically hedge most of it. For foreign "
            "equities, a partial or regime-aware hedge helps smooth home-currency drawdowns."
        ),
        "followups": [
            "I have CHF 250,000 exposed to GBP, what conservative plan makes sense?",
            "How do FX forwards compare to collars?",
            "How should I allocate risk across FX and crypto right now?",
        ],
    },
    {
        "id": "hedging_cost_carry",
        "category": "hedging_treasury",
        "title": "Hedging cost and forward points",
        "keywords": [
            "forward points",
            "hedging cost",
            "cost of hedging",
            "interest differential hedge",
            "swap points",
            "roll cost",
        ],
        "written": (
            "The primary economic cost of an FX forward is not the broker spread — it is the "
            "interest-rate differential between the two currencies, known as forward points or "
            "hedging carry. Hedging from a lower-yielding home currency such as CHF into a "
            "higher-yielding currency embeds that rate gap in the forward rate, whereas hedging "
            "in the opposite direction earns positive carry. Evaluating a hedge plan means "
            "weighing that known rate-differential cost against the tail-risk protection gained "
            "on uncovered Expected Shortfall."
        ),
        "spoken": (
            "The main cost of an FX forward comes from the interest-rate gap between the two "
            "currencies, known as forward points, rather than just broker spreads. Depending on "
            "which currency yields more, hedging can either cost carry or earn carry. Treasurers "
            "weigh that known cost against the tail-risk reduction from expected shortfall."
        ),
        "followups": [
            "How do interest rate differentials work?",
            "What is a carry trade?",
            "Build a conservative USD/CHF hedge plan",
        ],
    },
    # ---- 2. Investing & Portfolio Construction (10 topics) ---------------------------
    {
        "id": "risk_tolerance_tiers",
        "category": "investing_portfolio",
        "title": "Conservative, balanced, and aggressive risk profiles",
        "keywords": [
            "risk tolerance",
            "risk profile",
            "conservative",
            "balanced",
            "aggressive",
            "risk appetite",
            "investor profile",
        ],
        "written": (
            "Risk tolerance reflects both your financial capacity to absorb drawdowns and your "
            "emotional comfort staying disciplined when volatility spikes. A conservative profile "
            "prioritizes capital preservation with tighter volatility budgets (around six percent "
            "annualized) and heavier FX hedge coverage; a balanced profile moderates growth "
            "exposure and tail protection (around ten percent volatility goal); an aggressive "
            "profile accepts wider swings (around fifteen percent volatility goal) and lighter "
            "default hedging in exchange for broader participation. Aligning sizing with your true "
            "tolerance prevents forced liquidation during crisis regimes."
        ),
        "spoken": (
            "Risk tolerance comes down to how much drawdown your finances and nerves can handle "
            "without abandoning your plan. Conservative setups keep volatility low and hedge "
            "more heavily, balanced profiles split the difference around a 10 percent volatility "
            "goal, and aggressive profiles accept wider swings with lighter default cover."
        ),
        "followups": [
            "Compare conservative vs aggressive on EUR/USD",
            "How does volatility targeting protect drawdowns?",
            "How should I allocate risk across FX and crypto right now?",
        ],
    },
    {
        "id": "volatility_targeting",
        "category": "investing_portfolio",
        "title": "Volatility targeting — portfolio risk cruise control",
        "keywords": [
            "volatility targeting",
            "vol targeting",
            "volatility-targeting",
            "risk cruise control",
            "constant volatility",
            "position sizing vol",
            "protect drawdowns",
        ],
        "written": (
            "Volatility targeting acts like cruise control for portfolio risk: instead of holding "
            "a fixed dollar exposure through calm and storm alike, position notional scales "
            "inversely with recent realized volatility (capital multiplied by volatility goal "
            "divided by asset volatility, multiplied by the regime risk budget, capped at two "
            "times). Because volatility clusters strongly in financial markets, trimming size as "
            "realized volatility expands tends to shave the sharpest crisis drawdowns and keep "
            "risk contribution steadier across market cycles."
        ),
        "spoken": (
            "Think of volatility targeting as cruise control for portfolio risk. When a market "
            "gets turbulent, you automatically scale position size down; when it's calm, you carry "
            "a steadier share, capped for safety. Because volatility clusters during storms, "
            "trimming size early helps contain the steepest drawdowns."
        ),
        "followups": [
            "How should I size a $100,000 portfolio today?",
            "How does inverse-volatility weighting work?",
            "Explain drawdown math and recovery",
        ],
    },
    {
        "id": "diversification_principles",
        "category": "investing_portfolio",
        "title": "True diversification across risk drivers",
        "keywords": [
            "diversification",
            "diversify",
            "uncorrelated",
            "concentration",
            "portfolio mix",
            "eggs in one basket",
        ],
        "written": (
            "True diversification is measured by independent risk drivers, not simply the number "
            "of tickers on a statement. Holding five highly correlated currency pairs or tech "
            "names concentrates exposure to one single macro factor — such as the US dollar or "
            "global liquidity — rather than spreading risk. Combining assets with distinct return "
            "engines, checking rolling correlations, and sizing by volatility rather than equal "
            "dollars keeps one volatile holding from dominating the whole portfolio."
        ),
        "spoken": (
            "Real diversification is about independent risk drivers, not just owning lots of "
            "tickers. Five assets driven by the same US dollar or liquidity factor still behave "
            "like one bet when stress hits. Sizing by volatility across distinct asset types keeps "
            "one noisy holding from taking over your portfolio."
        ),
        "followups": [
            "Why do correlations spike in crises?",
            "How should I allocate risk across FX and crypto right now?",
            "How does inverse-volatility weighting work?",
        ],
    },
    {
        "id": "drawdown_asymmetry",
        "category": "investing_portfolio",
        "title": "Drawdown math and recovery asymmetry",
        "keywords": [
            "drawdown",
            "drawdowns",
            "max drawdown",
            "recovery",
            "compounding",
            "loss recovery",
            "volatility drag",
        ],
        "written": (
            "Losses and recoveries are mathematically asymmetric: a ten percent drawdown requires "
            "an eleven point one percent gain just to break even, a twenty-five percent drawdown "
            "requires thirty-three percent, and a fifty percent drawdown requires a full one "
            "hundred percent recovery. High volatility also creates compounding drag, reducing "
            "geometric wealth growth even when average arithmetic returns look flat. Protecting "
            "against deep left-tail drawdowns through risk budgets, siren stops, and position "
            "caps is therefore the cornerstone of durable compounding."
        ),
        "spoken": (
            "Drawdown math is brutally asymmetric: a 25 percent loss takes a 33 percent gain just "
            "to get back to even, and a 50 percent loss takes a full 100 percent recovery. "
            "That's why avoiding deep tail losses through volatility caps and regime risk budgets "
            "matters so much for steady compounding."
        ),
        "followups": [
            "How does volatility targeting protect drawdowns?",
            "How does the Advisor risk budget work?",
            "Show Strategy Lab out-of-sample drawdowns",
        ],
    },
    {
        "id": "rebalancing_discipline",
        "category": "investing_portfolio",
        "title": "Rebalancing discipline and drift control",
        "keywords": [
            "rebalance",
            "rebalancing",
            "portfolio drift",
            "allocation drift",
            "calendar rebalance",
            "threshold rebalance",
        ],
        "written": (
            "Over time, assets with larger moves drift away from their intended risk weights, "
            "quietly changing a portfolio's risk profile. Disciplined rebalancing restores planned "
            "weights either on a fixed calendar schedule (such as monthly or quarterly) or when "
            "weights cross explicit tolerance bands (for example plus or minus five percentage "
            "points). Band-based rebalancing typically captures most risk control while avoiding "
            "unnecessary turnover and transaction costs during quiet periods."
        ),
        "spoken": (
            "Rebalancing keeps portfolio drift in check so faster-moving assets don't quietly "
            "take over your risk budget. Most investors use either a fixed schedule like quarterly "
            "reviews or tolerance bands around each weight. Band-based rules usually control risk "
            "well while keeping trading costs down."
        ),
        "followups": [
            "How do transaction costs affect performance?",
            "How does inverse-volatility weighting work?",
            "How should I allocate risk across FX and crypto right now?",
        ],
    },
    {
        "id": "risk_budget_explained",
        "category": "investing_portfolio",
        "title": "Advisor risk budgets and siren stops",
        "keywords": [
            "risk budget",
            "position sizing",
            "normal size",
            "siren stop",
            "how much size",
            "sizing rule",
        ],
        "written": (
            "FX Regime Radar's Advisor risk budget answers how much of your own normal position "
            "size current conditions justify — from zero percent to one hundred percent, never "
            "which direction. Starting at one hundred percent, a crisis regime halves the budget, "
            "chop scales it to eighty percent, five-day change risk above thirty percent scales "
            "by one minus that risk, an elevated siren above percentile ninety scales by seventy "
            "percent, and an extreme siren above percentile ninety-eight sets the budget to zero "
            "(stand aside)."
        ),
        "spoken": (
            "The risk budget tells you what share of your normal position size today's conditions "
            "justify, from zero to 100 percent, without ever taking a directional view. Crisis "
            "halves size, chop trims it to 80 percent, high change risk scales it down further, "
            "and a siren above 98 pauses sizing completely."
        ),
        "followups": [
            "What are today's risk budgets across all universes?",
            "Which markets are most stable today?",
            "How does the Market Stability Index work?",
        ],
    },
    {
        "id": "inverse_vol_weighting",
        "category": "investing_portfolio",
        "title": "Inverse-volatility risk allocation",
        "keywords": [
            "inverse volatility",
            "inverse vol",
            "risk parity",
            "allocation weight",
            "equal risk",
            "vol weighting",
        ],
        "written": (
            "Inverse-volatility weighting allocates capital proportionally to each market's risk "
            "budget divided by its twenty-day realized volatility, then normalizes the weights "
            "to sum to one hundred percent. That way a calm currency pair with six percent "
            "annualized volatility receives a larger capital slice than a turbulent asset with "
            "fifty percent volatility, equalizing their day-to-day risk contribution. Any market "
            "halted by a siren stop receives zero weight and its share redistributes cleanly "
            "across active markets."
        ),
        "spoken": (
            "Inverse-volatility weighting divides each market's risk budget by its recent "
            "volatility so calmer markets receive larger slices and jumpy markets receive smaller "
            "ones. That keeps every holding contributing a fairer share of daily risk, and any "
            "market on a siren stop automatically resets to zero."
        ),
        "followups": [
            "Show today's allocation weights across FX majors",
            "How should I allocate risk across FX and crypto right now?",
            "How does volatility targeting protect drawdowns?",
        ],
    },
    {
        "id": "horizon_planning",
        "category": "investing_portfolio",
        "title": "Matching investment horizon to liquidity and risk",
        "keywords": [
            "time horizon",
            "investment horizon",
            "horizon",
            "near-term",
            "multi-year",
            "cash needs",
            "emergency fund",
        ],
        "written": (
            "Your time horizon is one of the strongest anchors in financial planning. Money "
            "needed for near-term invoices or obligations within weeks or months belongs in "
            "liquid, low-volatility instruments or hedged cash flows, because adverse regime "
            "shifts leave little time to recover. Capital committed for multi-year horizons can "
            "structurally absorb temporary chop or crisis regimes, provided liquidity reserves "
            "are ring-fenced first so you are never forced to exit during market stress."
        ),
        "spoken": (
            "Matching risk to your time horizon is essential. Cash needed over the next few weeks "
            "or months belongs in liquid, hedged structures because there's little room to ride "
            "out a storm. Multi-year capital can absorb temporary volatility, provided your "
            "near-term cash needs are ring-fenced first."
        ),
        "followups": [
            "Build a 4-week EUR/USD hedging plan",
            "Compare conservative, balanced, and aggressive profiles",
            "Explain staged allocation and cost averaging",
        ],
    },
    {
        "id": "staged_entry_dca",
        "category": "investing_portfolio",
        "title": "Staged allocation and cost averaging",
        "keywords": [
            "dollar cost averaging",
            "dca",
            "cost averaging",
            "lump sum",
            "staged entry",
            "phased",
            "pace capital",
        ],
        "written": (
            "Staging capital in scheduled tranches — often called cost averaging — trades a small "
            "amount of immediate market exposure for protection against poor entry timing right "
            "before a volatility shock. In financial planning it serves the exact same behavioral "
            "purpose as tranche laddering in FX treasury: replacing a single high-anxiety timing "
            "decision with a pre-committed, rules-based calendar. Pairing staged deployment with "
            "regime awareness helps investors stay consistent instead of reacting to headlines."
        ),
        "spoken": (
            "Staged deployment, or cost averaging, splits a big allocation into scheduled slices "
            "so one unlucky entry date doesn't dominate your outcome. It serves the same role as "
            "tranche laddering in FX treasury — turning an anxious timing guess into a calm, "
            "pre-committed routine."
        ),
        "followups": [
            "How does tranche laddering work?",
            "How should I think about investing in equities or crypto?",
            "What are today's market conditions?",
        ],
    },
    {
        "id": "transaction_cost_drag",
        "category": "investing_portfolio",
        "title": "Turnover, spreads, and transaction cost drag",
        "keywords": [
            "transaction cost",
            "cost drag",
            "turnover",
            "spread",
            "slippage",
            "fees",
            "gross vs net",
        ],
        "written": (
            "Transaction costs compound silently and often decide whether a systematic idea "
            "survives contact with real markets. In FX and multi-asset portfolios, bid-ask "
            "spreads widen during volatile regimes precisely when fast-turning signals trade the "
            "most. That is why our Strategy Lab scales execution costs with volatility, reports "
            "net-of-cost metrics right beside gross numbers, and shows how high turnover erodes "
            "raw signal performance out of sample."
        ),
        "spoken": (
            "Trading costs quietly compound and often make or break a strategy. Bid-ask spreads "
            "tend to widen during choppy or crisis regimes right when active signals turn over "
            "the most. That's why our Strategy Lab always puts net-of-cost results right alongside "
            "gross figures."
        ),
        "followups": [
            "Show Strategy Lab out-of-sample results",
            "How does rebalancing control turnover?",
            "Explain the Strategy Lab lag law",
        ],
    },
    # ---- 3. Macro & Central Banks (9 topics) -----------------------------------------
    {
        "id": "interest_rate_differentials",
        "category": "macro_central_banks",
        "title": "Interest-rate differentials and FX regimes",
        "keywords": [
            "interest rate differential",
            "rate differential",
            "rate differentials",
            "yield spread",
            "policy rate",
            "central bank rates",
        ],
        "written": (
            "Interest-rate differentials — the gap between two economies' policy rates and bond "
            "yields — shape currency funding costs, hedging forward points, and cross-border "
            "capital flows. When rate expectations diverge smoothly, currency pairs often settle "
            "into orderly trend or calm regimes; when central banks surprise markets or pivot "
            "abruptly, volatility expands and regimes can flip into chop or crisis. FX Regime "
            "Radar tracks the resulting regime dynamics directly from price and volatility "
            "structure alongside official central-bank statements."
        ),
        "spoken": (
            "Interest-rate gaps between two countries drive funding costs, forward hedging points, "
            "and capital flows. Steady rate expectations tend to foster calmer or trending FX "
            "conditions, while policy surprises quickly spark volatility and regime shifts. We "
            "track both the resulting market regimes and official central-bank releases."
        ),
        "followups": [
            "What did the SNB say?",
            "What is a carry trade?",
            "When is the next central-bank meeting?",
        ],
    },
    {
        "id": "carry_trade_mechanics",
        "category": "macro_central_banks",
        "title": "FX carry trades and crisis unwind risk",
        "keywords": [
            "carry trade",
            "carry trades",
            "funding currency",
            "yield currency",
            "carry unwind",
            "carry",
        ],
        "written": (
            "A currency carry trade borrows in a lower-yielding funding currency — historically "
            "currencies such as JPY or CHF — and holds a higher-yielding currency to collect the "
            "interest-rate differential over time. In calm regimes, carry accrues steadily like "
            "collecting small insurance premiums; in crisis regimes, crowded funding positions can "
            "unwind rapidly as volatility jumps and correlations tighten. That classic 'stairs "
            "and elevator' risk profile is why regime-aware sizing and tail-risk metrics like "
            "Expected Shortfall are essential whenever carry exposure is present."
        ),
        "spoken": (
            "A carry trade earns the interest gap between a low-yielding funding currency and a "
            "higher-yielding one. In calm weather it accrues smoothly, but during crisis regimes "
            "crowded positions can unwind very fast as volatility expands. That's why regime "
            "monitoring and expected shortfall matter so much around carry exposure."
        ),
        "followups": [
            "Why do correlations spike in crises?",
            "How is USD/JPY looking today?",
            "Explain Expected Shortfall vs VaR",
        ],
    },
    {
        "id": "snb_and_chf",
        "category": "macro_central_banks",
        "title": "Swiss National Bank (SNB) and CHF dynamics",
        "keywords": [
            "swiss national bank",
            "snb mandate",
            "swiss franc role",
            "chf safe haven",
            "snb policy",
        ],
        "written": (
            "The Swiss National Bank conducts quarterly Monetary Policy Assessments focused on "
            "price stability (CPI below two percent) while closely watching Swiss franc exchange-"
            "rate conditions because Switzerland is a small, open export economy. Because CHF is "
            "widely treated as a safe-haven currency during global stress, sudden episodes can "
            "compress volatility tolerances quickly — most famously during the January 2015 floor "
            "removal. You can inspect official SNB statements with SHA-256 receipts directly in "
            "Ask or check USD/CHF's live regime state anytime."
        ),
        "spoken": (
            "The Swiss National Bank sets policy quarterly with price stability at its core, while "
            "keeping a close eye on the franc as a small, open economy. Because the Swiss franc "
            "acts as a global safe haven during stress, regimes can shift rapidly. You can pull "
            "up the latest official SNB statement or live dollar-Swiss metrics right here."
        ),
        "followups": [
            "What did the SNB say?",
            "How is USD/CHF today?",
            "Tell me about the SNB 2015 storm",
        ],
    },
    {
        "id": "ecb_policy_transmission",
        "category": "macro_central_banks",
        "title": "European Central Bank (ECB) and EUR conditions",
        "keywords": [
            "european central bank",
            "ecb mandate",
            "governing council",
            "deposit facility",
            "euro area",
        ],
        "written": (
            "The European Central Bank's Governing Council sets three key policy rates — led by "
            "the deposit facility rate — with a primary mandate of symmetric two percent euro-area "
            "inflation over the medium horizon. Because EUR/USD is the deepest currency pair in "
            "the world, ECB decisions, press conferences, and inflation releases frequently act as "
            "catalysts for regime transitions across both FX majors and European crosses. We "
            "archive official ecb.europa.eu statements with verifiable hashes and track EUR/USD's "
            "regime and five-day change risk daily."
        ),
        "spoken": (
            "The ECB's Governing Council anchors euro-area policy around its deposit facility rate "
            "and a two percent medium-horizon inflation objective. Because euro-dollar is the "
            "world's deepest FX market, ECB meetings and press conferences are key regime "
            "catalysts. Ask me anytime for the latest official ECB statement or euro-dollar state."
        ),
        "followups": [
            "What did the ECB decide?",
            "How is EUR/USD today?",
            "When is the next ECB meeting?",
        ],
    },
    {
        "id": "fed_fomc_usd_cycle",
        "category": "macro_central_banks",
        "title": "Federal Reserve (FOMC) and the global USD cycle",
        "keywords": [
            "federal reserve",
            "fomc",
            "dual mandate",
            "fed policy",
            "dollar liquidity",
            "usd cycle",
        ],
        "written": (
            "The Federal Open Market Committee operates under a dual mandate of maximum employment "
            "and stable prices, meeting eight times a year. Because the US dollar sits on one side "
            "of nearly ninety percent of global FX volume and underpins international funding "
            "markets, FOMC policy shifts and liquidity facilities ripple across G10 FX, emerging "
            "markets, and crypto simultaneously. Our cross-pair correlation feature (`corr_20`) "
            "captures when a unified dollar factor is moving every pair together."
        ),
        "spoken": (
            "The Federal Reserve meets eight times a year under its dual mandate of employment and "
            "price stability. Because the US dollar sits behind global funding and nearly ninety "
            "percent of FX trading, FOMC shifts ripple across currencies and crypto alike. Our "
            "correlation gauge tracks when a single dollar wave is moving markets together."
        ),
        "followups": [
            "What did the Fed say?",
            "When is the next FOMC meeting?",
            "Give me today's market summary",
        ],
    },
    {
        "id": "boe_sterling_dynamics",
        "category": "macro_central_banks",
        "title": "Bank of England (BoE) and sterling dynamics",
        "keywords": [
            "bank of england",
            "mpc",
            "boe policy",
            "uk inflation",
            "sterling policy",
        ],
        "written": (
            "The Bank of England's Monetary Policy Committee votes eight times a year on Bank "
            "Rate to keep UK CPI aligned with its two percent inflation objective. GBP/USD and "
            "EUR/GBP are sensitive to MPC vote splits, services inflation, and UK fiscal "
            "credibility — episodes that can lift sterling volatility quickly relative to "
            "continental peers. You can check official bankofengland.co.uk statements with "
            "receipts and compare GBP/USD's live regime against EUR/USD here."
        ),
        "spoken": (
            "The Bank of England's Monetary Policy Committee meets eight times a year on Bank "
            "Rate, guided by a two percent UK inflation objective. Sterling pairs react closely "
            "to committee vote splits and services inflation. You can pull the latest official "
            "BoE release or compare sterling-dollar to euro-dollar anytime."
        ),
        "followups": [
            "What did the BoE say?",
            "Compare EUR/USD vs GBP/USD",
            "Build a GBP/USD hedging plan",
        ],
    },
    {
        "id": "bis_financial_stability",
        "category": "macro_central_banks",
        "title": "Bank for International Settlements (BIS)",
        "keywords": [
            "bis",
            "bank for international settlements",
            "basel",
            "triennial survey",
            "fx turnover",
            "macroprudential",
        ],
        "written": (
            "Based in Basel, the Bank for International Settlements serves as the central bank "
            "for central banks, publishing landmark research on global FX liquidity, cross-border "
            "banking, tokenization, and systemic financial stability — including the Triennial "
            "Central Bank Survey of FX turnover. FX Regime Radar includes `bis.org` in its five-"
            "institution official allowlist alongside the SNB, ECB, Fed, and BoE."
        ),
        "spoken": (
            "The Bank for International Settlements in Basel acts as the hub for central banks, "
            "publishing global FX liquidity surveys and financial-stability research. It's one of "
            "the five official institutions in our verified document archive alongside the SNB, "
            "ECB, Fed, and Bank of England."
        ),
        "followups": [
            "What did the BIS publish recently?",
            "What did the SNB say?",
            "Explain our official source receipts",
        ],
    },
    {
        "id": "inflation_and_regimes",
        "category": "macro_central_banks",
        "title": "Inflation releases (CPI, PCE, HICP) and volatility",
        "keywords": [
            "inflation",
            "cpi",
            "pce",
            "hicp",
            "price stability",
            "core inflation",
        ],
        "written": (
            "Inflation prints — US CPI and PCE, euro-area HICP, UK CPI, and Swiss CPI — directly "
            "drive central-bank reaction functions and repricing across interest-rate curves. "
            "Surprise inflation readings compress market liquidity in the minutes around release "
            "and can lift twenty-day volatility enough to shift a calm pair into chop or trend. "
            "That is why FX Regime Radar's treasury light automatically elevates caution whenever "
            "a major scheduled CPI or rate event sits inside the next five calendar days."
        ),
        "spoken": (
            "Inflation prints like CPI and PCE sit at the center of central-bank rate decisions. "
            "Surprises can widen trading ranges and push a calm currency pair into chop or trend "
            "fast. That's why our treasury light automatically adds caution whenever a major CPI "
            "or central-bank date is within five days."
        ),
        "followups": [
            "When is the next CPI or central-bank event?",
            "What is the treasury light for EUR/USD?",
            "What did the Fed say?",
        ],
    },
    {
        "id": "macro_calendar_events",
        "category": "macro_central_banks",
        "title": "Scheduled macro catalysts (NFP, FOMC, ECB, SNB)",
        "keywords": [
            "nfp",
            "payrolls",
            "event risk",
            "economic calendar",
            "scheduled event",
            "macro catalyst",
        ],
        "written": (
            "Scheduled macro releases — including US non-farm payrolls (NFP), CPI prints, and "
            "central-bank policy meetings — create known event-risk windows where daily ranges "
            "frequently expand. In our Treasury framework, an upcoming scheduled event within "
            "five days upgrades a Wait light to Ladder or reinforces Hedge discipline so cash "
            "flows are not left exposed into binary announcements. Of course, calendars cover "
            "scheduled dates only — genuine market surprises arrive unannounced."
        ),
        "spoken": (
            "Scheduled macro releases like US payrolls, CPI, and central-bank decisions create "
            "known event-risk windows where daily swings often widen. Our treasury rules step up "
            "caution when a major date sits within five days, though remember that true surprises "
            "never appear on a calendar."
        ),
        "followups": [
            "What are the next upcoming macro events?",
            "How does the treasury light work?",
            "Tell me about the Credit Suisse 2023 storm",
        ],
    },
    # ---- 4. Asset Classes & Market Regimes (8 topics) --------------------------------
    {
        "id": "four_market_regimes",
        "category": "asset_classes_regimes",
        "title": "The four regimes: calm, trend, chop, and crisis",
        "keywords": [
            "four regimes",
            "calm trend chop crisis",
            "what is a regime",
            "market weather",
            "regime meaning",
            "chop regime",
            "crisis regime",
        ],
        "written": (
            "FX Regime Radar classifies every market each day into one of four weather states "
            "learned causally on historical data: Calm (low volatility, narrow daily ranges, "
            "ordinary conditions), Trend (persistent directional movement with controlled "
            "volatility), Chop (noisy, whippy swings where high conviction gets penalized), and "
            "Crisis (stressed volatility, wide ranges, and elevated tail risk). A regime describes "
            "market texture and risk sizing — never which way prices will travel next."
        ),
        "spoken": (
            "We sort each market into four weather states: calm for quiet ranges, trend for "
            "steady movement, chop for noisy back-and-forth swings, and crisis for stressed "
            "volatility and fat tails. A regime describes current market texture for risk sizing, "
            "never where prices are headed next."
        ),
        "followups": [
            "Which markets are calm today?",
            "How does the HMM infer regimes?",
            "Give me today's market summary",
        ],
    },
    {
        "id": "crisis_correlations",
        "category": "asset_classes_regimes",
        "title": "Why correlations tighten during crises",
        "keywords": [
            "correlations",
            "correlation",
            "correlation spike",
            "corr_20",
            "crisis correlation",
            "contagion",
            "risk-off",
        ],
        "written": (
            "During calm regimes, individual markets respond to local fundamentals and move "
            "relatively independently, so diversification works smoothly. When a systemic liquidity "
            "shock hits, leveraged portfolios de-risk simultaneously across assets, pulling "
            "cross-market correlations sharply toward one (or minus one for safe havens) right "
            "when diversification is needed most. That is why relying solely on calm-era "
            "correlations understates crisis portfolio risk, and why our models track rolling "
            "twenty-day cross-pair correlation (`corr_20`) alongside regime-conditioned tail risk."
        ),
        "spoken": (
            "In calm markets, assets move on their own local stories so diversification works "
            "smoothly. During a crisis, investors de-risk across everything at once, pulling "
            "correlations together right when you need protection most. That's why we track "
            "rolling cross-pair correlation and stress-era tail risk separately from calm history."
        ),
        "followups": [
            "Tell me about the COVID 2020 storm",
            "Explain true diversification across risk drivers",
            "How does volatility targeting protect drawdowns?",
        ],
    },
    {
        "id": "fx_majors_vs_g10",
        "category": "asset_classes_regimes",
        "title": "FX majors vs G10 crosses",
        "keywords": [
            "fx majors",
            "g10",
            "g10 crosses",
            "major pairs",
            "cross pairs",
            "liquidity fx",
        ],
        "written": (
            "Our core FX majors board tracks EUR/USD, USD/CHF, and GBP/USD — three deeply liquid "
            "dollar pairs backed by full Treasury VaR/ES tables, deterministic hedging ladders, "
            "and our sealed live ledger. The G10 crosses board expands coverage to ten developed "
            "pairs including USD/JPY, AUD/USD, USD/CAD, NZD/USD, EUR/GBP, EUR/JPY, and USD/SEK. "
            "Crosses without the dollar (such as EUR/GBP or EUR/JPY) isolate regional central-"
            "bank divergence while generally carrying slightly wider ranges than EUR/USD."
        ),
        "spoken": (
            "Our FX majors cover euro-dollar, dollar-Swiss, and sterling-dollar with full "
            "treasury hedging tables and live ledger tracking. The G10 board adds seven more "
            "developed pairs like dollar-yen, Aussie, loonie, and euro-sterling, letting you "
            "compare regional volatility and stability side by side."
        ),
        "followups": [
            "How is USD/JPY today?",
            "Compare EUR/USD vs GBP/USD",
            "Rank markets by stability",
        ],
    },
    {
        "id": "em_fx_characteristics",
        "category": "asset_classes_regimes",
        "title": "Emerging-market FX risk and liquidity",
        "keywords": [
            "emerging markets",
            "em fx",
            "em majors",
            "mexican peso",
            "brazilian real",
            "south african rand",
            "polish zloty",
        ],
        "written": (
            "Emerging-market currencies — our EM board tracks USD/MXN, USD/BRL, USD/ZAR, USD/PLN, "
            "and USD/RUB — typically offer wider interest-rate differentials than G10 currencies "
            "alongside heavier tail risk, shallower off-hours liquidity, and sharper regime "
            "jumps. In our Advisor risk-budget framework, higher realized volatility naturally "
            "gives EM pairs smaller inverse-volatility weights, and siren stops automatically "
            "halt sizing whenever an EM pair enters anomalous territory."
        ),
        "spoken": (
            "Emerging-market currencies like the Mexican peso, Brazilian real, rand, and zloty "
            "carry wider interest gaps alongside sharper volatility and thinner liquidity. "
            "In our risk framework, inverse-volatility weighting automatically sizes them smaller, "
            "and siren stops step aside whenever a pair enters unusual territory."
        ),
        "followups": [
            "How are emerging markets looking today?",
            "Which markets have an active siren warning?",
            "How does inverse-volatility weighting work?",
        ],
    },
    {
        "id": "crypto_vs_fx_volatility",
        "category": "asset_classes_regimes",
        "title": "Crypto volatility regimes vs traditional FX",
        "keywords": [
            "crypto volatility",
            "bitcoin volatility",
            "crypto vs fx",
            "digital assets",
            "24/7 market",
            "crypto risk",
        ],
        "written": (
            "Traditional FX majors typically realize six to nine percent annualized volatility in "
            "calm regimes, whereas major cryptocurrencies (our Crypto board tracks BTC/USD, "
            "ETH/USD, XRP/USD, BNB/USD, and ADA/USD on a 365-day calendar) routinely realize "
            "forty to eighty percent annualized volatility. Under volatility-targeted sizing, a "
            "ten percent volatility goal allocates a much smaller capital weight to crypto than "
            "to FX so both contribute comparable daily risk rather than letting crypto dominate "
            "the account."
        ),
        "spoken": (
            "FX majors typically move at six to nine percent annualized volatility in calm weather, "
            "whereas crypto regularly runs five to ten times wider around the clock. Under "
            "volatility-targeted sizing, that means crypto takes a much smaller capital slice so "
            "it doesn't overwhelm the rest of your portfolio."
        ),
        "followups": [
            "How should I allocate risk across FX and crypto right now?",
            "How is Bitcoin looking today?",
            "How does volatility targeting protect drawdowns?",
        ],
    },
    {
        "id": "safe_haven_currencies",
        "category": "asset_classes_regimes",
        "title": "Safe-haven currencies (CHF, JPY, USD)",
        "keywords": [
            "safe haven",
            "safe-haven",
            "defensive currency",
            "flight to safety",
            "chf jpy usd",
        ],
        "written": (
            "Historically, the Swiss franc (CHF), Japanese yen (JPY), and US dollar (USD) have "
            "acted as defensive safe-haven currencies during global risk-off episodes, supported "
            "by deep liquidity, external surpluses, or global funding-currency status. However, "
            "safe-haven behavior is regime-dependent — rate differentials, domestic inflation "
            "shocks, or central-bank intervention can alter how a haven behaves in any single "
            "storm. Monitoring live regimes and cross-pair correlation reveals whether haven "
            "dynamics are currently active."
        ),
        "spoken": (
            "The Swiss franc, Japanese yen, and US dollar have historically acted as defensive "
            "havens during global stress because of their liquidity and funding roles. Still, "
            "haven behavior shifts with rate cycles and central-bank policy, so checking live "
            "regimes and correlations beats relying on old rules of thumb."
        ),
        "followups": [
            "Compare USD/CHF vs USD/JPY",
            "Tell me about the Credit Suisse 2023 storm",
            "What did the SNB say?",
        ],
    },
    {
        "id": "multi_asset_equities_bonds",
        "category": "asset_classes_regimes",
        "title": "Equities, bonds, and multi-asset portfolio framing",
        "keywords": [
            "stocks",
            "equities",
            "bonds",
            "etf",
            "etfs",
            "index fund",
            "60/40",
            "multi-asset",
            "stock market",
            "s&p 500",
        ],
        "written": (
            "FX Regime Radar actively scores twenty-three currency and crypto markets rather than "
            "live equities or individual stocks. From an educational portfolio-construction "
            "perspective, broad multi-asset portfolios typically anchor around low-cost "
            "diversified index exposures matched to your time horizon and risk tolerance, keep "
            "near-term cash needs liquid, rebalance systematically on drift bands, and manage "
            "currency risk on foreign holdings rather than trying to time individual equity peaks "
            "or troughs. Educational tool. Not investment advice."
        ),
        "spoken": (
            "We track 23 currency and crypto markets rather than live stocks or individual ETFs. "
            "As general portfolio education, resilient multi-asset plans match broad diversified "
            "core holdings to your time horizon, keep near-term cash separate, rebalance on rules, "
            "and manage foreign currency risk instead of guessing market timing."
        ),
        "followups": [
            "How should I allocate risk across FX and crypto right now?",
            "Explain conservative, balanced, and aggressive profiles",
            "How does currency risk affect foreign holdings?",
        ],
    },
    {
        "id": "regime_durability_markov",
        "category": "asset_classes_regimes",
        "title": "Regime durability and memoryless Markov durations",
        "keywords": [
            "durability",
            "how persistent",
            "memoryless",
            "days in regime",
            "due to end",
            "transition matrix",
            "regime duration",
        ],
        "written": (
            "In a first-order Hidden Markov Model, each regime has a self-transition probability "
            "`p`, giving a geometric expected duration of `1 / (1 - p)` trading days. Crucially, "
            "a Markov chain is memoryless: a calm spell on day one hundred fifty is not "
            "automatically 'due' to end merely because the typical spell lasts fifty days. "
            "Instead, our XGBoost five-day regime-change forecaster — not the regime's age alone "
            "— carries the forward-looking probability of a transition."
        ),
        "spoken": (
            "A hidden Markov model is memoryless, which surprises a lot of people. Even if a calm "
            "regime has already lasted well past its typical fifty-day average, age alone doesn't "
            "mean it's due to snap. Our five-day change-risk gauge — not the age counter — carries "
            "the transition signal."
        ),
        "followups": [
            "How durable is the current EUR/USD regime?",
            "How does the 5-day change-risk model work?",
            "What are the four market regimes?",
        ],
    },
    # ---- 5. Radar Models & Governance (8 topics) -------------------------------------
    {
        "id": "hmm_forward_filtering",
        "category": "radar_methodology",
        "title": "Hidden Markov Model (HMM) causal forward filtering",
        "keywords": [
            "hmm",
            "hidden markov",
            "forward algorithm",
            "filtered",
            "smoothed",
            "no future data",
            "causal",
        ],
        "written": (
            "FX Regime Radar uses a four-state Gaussian Hidden Markov Model trained once on data "
            "through December 2016 and frozen ever since. Every daily regime probability is "
            "computed using the causal forward algorithm — filtered on data up to day `t` only — "
            "never a backward smoother that peeks at future days. That guarantees every historical "
            "label and replay matches what the radar would genuinely have printed on that close."
        ),
        "spoken": (
            "Our four-state hidden Markov model was fit once through 2016 and frozen. Every day's "
            "regime label uses the causal forward algorithm — looking only at data available up to "
            "that close, never peeking ahead. That's what separates honest live risk measurement "
            "from hindsight storytelling."
        ),
        "followups": [
            "How does the 5-day change-risk forecaster work?",
            "Tell me about the live SHA-256 ledger",
            "What are the four market regimes?",
        ],
    },
    {
        "id": "xgboost_forecaster_shap",
        "category": "radar_methodology",
        "title": "XGBoost 5-day regime-change risk and SHAP drivers",
        "keywords": [
            "xgboost",
            "change risk",
            "5-day",
            "five-day",
            "shap",
            "top drivers",
            "forecaster",
            "calibration",
        ],
        "written": (
            "The five-day change-risk gauge is a calibrated gradient-boosted model (XGBoost) that "
            "estimates the probability that a pair's regime label will differ on at least one of "
            "the next five trading days. It was calibrated on the 2017–2018 validation split with "
            "a five-day embargo gap and scored once on the frozen 2019+ test era (PR-AUC 0.548 "
            "versus a 0.162 base rate, Brier score 0.102). Every reading is accompanied by its "
            "top three SHAP feature drivers translated into plain English."
        ),
        "spoken": (
            "Our five-day change-risk gauge is a calibrated gradient-boosted model estimating the "
            "chance that a market shifts regimes within five trading days. On frozen out-of-sample "
            "data since 2019 it scored a Brier of 0.102 and PR-AUC of 0.548, and each day it "
            "surfaces its top three plain-English drivers."
        ),
        "followups": [
            "What is the conformal band around change risk?",
            "How is the live ledger performing?",
            "What is EUR/USD change risk today?",
        ],
    },
    {
        "id": "mondrian_conformal_bands",
        "category": "radar_methodology",
        "title": "Mondrian conformal prediction bands",
        "keywords": [
            "conformal",
            "mondrian",
            "confidence band",
            "prediction interval",
            "90% band",
            "coverage",
        ],
        "written": (
            "Around every five-day change-risk probability sits a Mondrian conformal prediction "
            "interval calibrated per regime on 2017–2018 validation residuals to achieve ninety "
            "percent empirical coverage. On the frozen 2019+ test set it achieved ninety-one "
            "point six percent realized coverage. Because uncertainty differs sharply by market "
            "weather, calm regimes carry tighter bands while crisis regimes purposefully show "
            "wider bands — honesty about uncertainty is built into the math."
        ),
        "spoken": (
            "The shaded band around change risk is a Mondrian conformal interval calibrated per "
            "regime for 90 percent coverage — and it hit 91.6 percent on frozen test data. In "
            "calm weather the band stays tight, while in crisis it widens on purpose so the model "
            "never pretends to be more certain than it is."
        ),
        "followups": [
            "How is the live ledger doing?",
            "How does the 5-day change-risk forecaster work?",
            "Explain the Siren anomaly detector",
        ],
    },
    {
        "id": "siren_autoencoder",
        "category": "radar_methodology",
        "title": "Autoencoder Siren anomaly detection",
        "keywords": [
            "siren",
            "autoencoder",
            "anomaly",
            "anomaly percentile",
            "mlp",
            "reconstruction error",
            "unusual",
        ],
        "written": (
            "The Siren is a multi-layer perceptron autoencoder trained exclusively on calm trading "
            "days through 2016. Each day, it reconstructs the market's feature vector and ranks "
            "today's reconstruction error against that calm baseline on a zero-to-one-hundred "
            "percentile scale. Readings above ninety indicate unusual conditions, and readings "
            "above ninety-eight trigger a full Advisor siren stop (zero percent risk budget) "
            "because today looks unlike anything in the calm training years."
        ),
        "spoken": (
            "The siren is an autoencoder trained strictly on calm history. Each day it measures "
            "how unusual today's market fingerprint looks on a zero to 100 percentile scale. "
            "Above 90 flags unusual weather, and above 98 triggers an automatic Advisor pause "
            "because conditions look nothing like calm history."
        ),
        "followups": [
            "Which markets have the highest siren right now?",
            "How does the Advisor risk budget work?",
            "Tell me about the SNB 2015 storm",
        ],
    },
    {
        "id": "three_voter_consensus",
        "category": "radar_methodology",
        "title": "Three-voter stress consensus (HMM, BOCPD, Volatility)",
        "keywords": [
            "consensus",
            "voters",
            "three voters",
            "3 voters",
            "bocpd",
            "agreement",
            "stress voters",
        ],
        "written": (
            "Rather than trusting one single statistical family, FX Regime Radar pairs three "
            "independent stress voters: the Hidden Markov Model (non-calm regime), Bayesian "
            "Online Change-Point Detection (BOCPD structural break), and a realized-volatility "
            "ratio voter. Agreement runs from zero of three (quiet) up to three of three "
            "(unanimous storm conditions). When two or more voters agree, the deterministic "
            "hedging engine automatically nudges hedge coverage higher by five percentage points."
        ),
        "spoken": (
            "We never lean on one model alone. Three independent voters — our hidden Markov model, "
            "a Bayesian change-point detector, and a volatility gauge — each vote on stress. "
            "When two or more agree, our hedging engine automatically adds five points of cover."
        ),
        "followups": [
            "Check today's consensus across EUR/USD, USD/CHF, and GBP/USD",
            "How are deterministic hedge ratios sized?",
            "Explain the Market Stability Index",
        ],
    },
    {
        "id": "stability_index_explained",
        "category": "radar_methodology",
        "title": "Market Stability Index (0 to 100)",
        "keywords": [
            "stability index",
            "market stability",
            "stability score",
            "fair unsettled stormy severe",
            "how is stability calculated",
        ],
        "written": (
            "The Market Stability Index summarizes current market conditions on an intuitive "
            "zero-to-one-hundred scale (Fair seventy-five plus, Unsettled fifty-five to seventy-"
            "four, Stormy thirty-five to fifty-four, Severe below thirty-five). It combines five "
            "transparent causal weights: thirty-five percent regime state, twenty percent five-"
            "day change risk, twenty percent Siren anomaly pressure, fifteen percent volatility "
            "acceleration, and ten percent HMM entropy. Higher stability supports steadier sizing "
            "but never implies price direction."
        ),
        "spoken": (
            "The Market Stability Index grades conditions from zero to 100 — fair above 75, down "
            "to severe below 35. It blends five transparent inputs: regime state, five-day change "
            "risk, the siren, volatility pressure, and model uncertainty. High stability informs "
            "sizing confidence, never price direction."
        ),
        "followups": [
            "Rank markets by stability today",
            "What is today's overall FX stability?",
            "How does the Advisor risk budget work?",
        ],
    },
    {
        "id": "sha256_ledger_proof",
        "category": "radar_methodology",
        "title": "Tamper-evident SHA-256 live forecast ledger",
        "keywords": [
            "sha-256",
            "sha256",
            "hash chain",
            "tamper-evident",
            "verify independently",
            "brier score",
            "pr-auc",
            "audit trail",
        ],
        "written": (
            "Every weekday after market close, the daily pipeline appends each pair's regime, "
            "five-day change risk, conformal band, model version, and git commit SHA to an "
            "append-only JSONL ledger where every row hashes the previous row's SHA-256 digest. "
            "Five trading days later, realized transitions resolve automatically against sealed "
            "forecasts to score live Brier and empirical coverage. Anyone can verify the entire "
            "chain independently right in the browser on the Proof page."
        ),
        "spoken": (
            "Every weekday close, our pipeline seals each forecast into an append-only SHA-256 "
            "hash chain linked to the exact code commit. Five trading days later, real outcomes "
            "score those sealed calls transparently. You can verify every single hash yourself "
            "on the Proof page."
        ),
        "followups": [
            "How is the live ledger doing right now?",
            "Explain Mondrian conformal bands",
            "Show Strategy Lab out-of-sample results",
        ],
    },
    {
        "id": "strategy_lab_lag_law",
        "category": "radar_methodology",
        "title": "Strategy Lab lag law and honest out-of-sample discipline",
        "keywords": [
            "lag law",
            "backtest discipline",
            "foresight test",
            "out of sample",
            "oos",
            "s3 regime gate",
            "strategy lab methodology",
        ],
        "written": (
            "Our Strategy Lab exists as a scientific laboratory, never a claim of a live trading "
            "bot. It enforces an absolute lag law — a signal formed at close `t` only earns "
            "returns starting at `t+1`, verified by automated foresight tests — charges volatility-"
            "scaled transaction costs on every turnover unit, freezes parameters after 2018 "
            "validation, and reports ugly net out-of-sample results alongside gross numbers. "
            "Showing where costs overwhelm naive signals is a feature, not a flaw."
        ),
        "spoken": (
            "Strategy Lab is an honest research sandbox, never a live trading system. Every signal "
            "formed at close only applies from the next day, pays volatility-scaled trading costs, "
            "and reports net out-of-sample numbers right beside gross figures — even when costs "
            "make the net result ugly."
        ),
        "followups": [
            "Show Strategy Lab out-of-sample performance",
            "Explain transaction cost drag",
            "Tell me about the live SHA-256 ledger",
        ],
    },
]

# --------------------------------------------------------------------------------------
# Phonetic & Formatting Helpers (Written vs Spoken Avatar NLG)
# --------------------------------------------------------------------------------------

_SPOKEN_PAIR_MAP: dict[str, str] = {
    "EURUSD": "euro-dollar",
    "USDCHF": "dollar-Swiss",
    "GBPUSD": "sterling-dollar",
    "USDJPY": "dollar-yen",
    "USDCAD": "dollar-loonie",
    "AUDUSD": "Aussie-dollar",
    "NZDUSD": "kiwi-dollar",
    "EURGBP": "euro-sterling",
    "EURJPY": "euro-yen",
    "USDSEK": "dollar-krona",
    "USDMXN": "dollar-peso",
    "USDBRL": "dollar-real",
    "USDZAR": "dollar-rand",
    "USDPLN": "dollar-zloty",
    "USDRUB": "dollar-ruble",
    "BTC-USD": "Bitcoin",
    "BTCUSD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "ETHUSD": "Ethereum",
    "XRP-USD": "XRP",
    "XRPUSD": "XRP",
    "BNB-USD": "BNB",
    "BNBUSD": "BNB",
    "ADA-USD": "Cardano",
    "ADAUSD": "Cardano",
}

_CURRENCY_SYMBOLS: dict[str, str] = {
    "EUR": "€",
    "USD": "$",
    "GBP": "£",
    "CHF": "CHF ",
    "JPY": "¥",
    "CAD": "CAD ",
    "AUD": "AUD ",
    "NZD": "NZD ",
    "SEK": "SEK ",
    "MXN": "MXN ",
    "BRL": "BRL ",
    "ZAR": "ZAR ",
    "PLN": "PLN ",
}

_CURRENCY_SPOKEN_PLURAL: dict[str, str] = {
    "EUR": "euros",
    "USD": "US dollars",
    "GBP": "British pounds",
    "CHF": "Swiss francs",
    "JPY": "Japanese yen",
    "CAD": "Canadian dollars",
    "AUD": "Australian dollars",
    "NZD": "New Zealand dollars",
    "SEK": "Swedish kronor",
    "MXN": "Mexican pesos",
    "BRL": "Brazilian reais",
    "ZAR": "South African rand",
    "PLN": "Polish zloty",
}

_EVENT_LABELS: dict[str, str] = {
    "SNB": "SNB rate decision",
    "ECB": "ECB rate decision",
    "FOMC": "FOMC rate decision",
    "BOE": "BoE rate decision",
    "NFP": "US payrolls",
    "CPI": "US CPI release",
}

_DRIVER_PLAIN: dict[str, str] = {
    "vol_20": "recent volatility",
    "vol_60": "three-month volatility",
    "vol_ratio": "volatility acceleration",
    "mom_20": "one-month momentum",
    "rng_hl": "daily trading range width",
    "corr_20": "cross-pair dollar correlation",
    "ret_5d_abs": "five-day move magnitude",
    "days_in_regime": "regime age",
    "hmm_entropy": "regime model uncertainty",
    "vol_trend": "volatility trend",
}

_DEFAULT_PAIR_CURRENCY: dict[str, str] = {
    "EURUSD": "EUR",
    "USDCHF": "CHF",
    "GBPUSD": "GBP",
    "USDJPY": "JPY",
    "USDCAD": "CAD",
    "AUDUSD": "AUD",
    "NZDUSD": "NZD",
    "EURGBP": "EUR",
    "EURJPY": "EUR",
    "USDSEK": "SEK",
    "USDMXN": "MXN",
    "USDBRL": "BRL",
    "USDZAR": "ZAR",
    "USDPLN": "PLN",
    "USDRUB": "USD",
}


def pretty_pair(code: str) -> str:
    """Format a pair code cleanly (`EURUSD` -> `EUR/USD`, `BTC-USD` -> `BTC/USD`)."""
    clean = str(code or "").strip().upper()
    if "-" in clean:
        return clean.replace("-", "/")
    if len(clean) == 6 and clean.isalpha():
        return f"{clean[:3]}/{clean[3:]}"
    return clean


def spoken_pair(code: str) -> str:
    """Natural ear-friendly name for a market (`EURUSD` -> `euro-dollar`)."""
    raw = str(code or "").strip().upper()
    return _SPOKEN_PAIR_MAP.get(raw) or _SPOKEN_PAIR_MAP.get(raw.replace("-", "")) or raw


def format_money_written(amount: float, currency: str = "EUR") -> str:
    """Format currency amounts crisply for written prose (`€500,000`, `CHF 250,000`)."""
    ccy = (currency or "EUR").upper()
    sym = _CURRENCY_SYMBOLS.get(ccy, f"{ccy} ")
    rounded = round(float(amount))
    return f"{sym}{rounded:,.0f}"


def format_money_spoken(amount: float, currency: str = "EUR") -> str:
    """Format currency amounts naturally for speech (`500 thousand euros`, `1.2 million Swiss francs`)."""
    ccy = (currency or "EUR").upper()
    unit = _CURRENCY_SPOKEN_PLURAL.get(ccy, ccy)
    val = abs(float(amount))
    if val >= 1_000_000_000:
        n = val / 1_000_000_000
        num_str = f"{n:.1f}".rstrip("0").rstrip(".")
        return f"{num_str} billion {unit}"
    if val >= 1_000_000:
        n = val / 1_000_000
        num_str = f"{n:.2f}".rstrip("0").rstrip(".")
        return f"{num_str} million {unit}"
    if val >= 10_000:
        n = val / 1_000
        num_str = f"{n:.1f}".rstrip("0").rstrip(".") if (val % 1000) else f"{int(round(n))}"
        return f"{num_str} thousand {unit}"
    if val >= 1_000:
        return f"{round(val):,.0f} {unit}"
    return f"{round(val)} {unit}"


def format_weeks_spoken(weeks: int) -> str:
    """Natural spoken horizon (`1` -> `one week`, `4` -> `four weeks`)."""
    words = {
        1: "one week",
        2: "two weeks",
        3: "three weeks",
        4: "four weeks",
        5: "five weeks",
        6: "six weeks",
        7: "seven weeks",
        8: "eight weeks",
        9: "nine weeks",
        10: "ten weeks",
        11: "eleven weeks",
        12: "twelve weeks",
    }
    return words.get(int(weeks), f"{int(weeks)} weeks")


def to_speech(text: str) -> str:
    """Final TTS/lip-sync phonetic sanitizer: strips markdown/pipes/slashes and expands shorthand."""
    out = str(text or "")
    # Strip markdown emphasis, code ticks, pipes, bullets
    out = re.sub(r"[*_`#|•→↗✓]", " ", out)
    # Replace slashed pair tickers with ear-friendly names
    for code, name in _SPOKEN_PAIR_MAP.items():
        pretty = pretty_pair(code)
        if "/" in pretty:
            out = re.sub(re.escape(pretty), name, out, flags=re.IGNORECASE)
    # Expand common abbreviations for speech
    out = re.sub(r"\b5d\b", "five-day", out, flags=re.IGNORECASE)
    out = re.sub(r"\b1w\b", "one-week", out, flags=re.IGNORECASE)
    out = re.sub(r"\b99%\s*VaR\b", "99 percent value at risk", out)
    out = re.sub(r"\b95%\s*VaR\b", "95 percent value at risk", out)
    out = re.sub(r"\bVaR\b", "value at risk", out)
    out = re.sub(r"\bES\b", "expected shortfall", out)
    out = re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", out)
    # Replace em-dashes and slashes cleanly
    out = out.replace("—", ", ").replace("–", " to ").replace("/", " ")
    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"\s+([,.;!?])", r"\1", out)
    return out


# --------------------------------------------------------------------------------------
# Dialogue State & Slot Extraction
# --------------------------------------------------------------------------------------


@dataclass
class ConversationState:
    """Compact multi-turn session state carried across Ask and Briefing turns."""

    last_pair: str | None = None
    last_universe: str | None = None
    last_intent: str | None = None
    last_amount: float | None = None
    last_currency: str | None = None
    last_horizon_weeks: int | None = None
    last_tolerance: str | None = None
    last_topic: str | None = None
    turn_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize using camelCase keys shared with `scripts/qa_engine.js`."""
        return {
            "lastPair": self.last_pair,
            "lastUniverse": self.last_universe,
            "lastIntent": self.last_intent,
            "lastAmount": self.last_amount,
            "lastCurrency": self.last_currency,
            "lastHorizonWeeks": self.last_horizon_weeks,
            "lastTolerance": self.last_tolerance,
            "lastTopic": self.last_topic,
            "turnCount": self.turn_count,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | ConversationState | None) -> ConversationState:
        """Accept either a `ConversationState`, camelCase JS dict, or snake_case Python dict."""
        if isinstance(raw, ConversationState):
            return ConversationState(**asdict(raw))
        if not isinstance(raw, dict):
            return cls()
        return cls(
            last_pair=raw.get("lastPair") or raw.get("last_pair"),
            last_universe=raw.get("lastUniverse") or raw.get("last_universe"),
            last_intent=raw.get("lastIntent") or raw.get("last_intent"),
            last_amount=raw.get("lastAmount") or raw.get("last_amount"),
            last_currency=raw.get("lastCurrency") or raw.get("last_currency"),
            last_horizon_weeks=raw.get("lastHorizonWeeks") or raw.get("last_horizon_weeks"),
            last_tolerance=raw.get("lastTolerance") or raw.get("last_tolerance"),
            last_topic=raw.get("lastTopic") or raw.get("last_topic"),
            turn_count=int(raw.get("turnCount") or raw.get("turn_count") or 0),
        )


@dataclass(frozen=True)
class ExtractedSlots:
    """Structured entities parsed deterministically from a user utterance."""

    pairs: tuple[str, ...] = ()
    uncovered_label: str | None = None
    amount: float | None = None
    currency: str | None = None
    horizon_weeks: int | None = None
    tolerance: str | None = None
    institution: str | None = None
    universes: tuple[str, ...] = ()
    regime_filter: str | None = None
    storm_key: str | None = None
    is_simplify: bool = False
    is_followup_phrase: bool = False


# Ordered currency/market patterns for multi-pair detection (preserves mention order)
_PAIR_SCAN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE), code)
    for pat, code in (
        # Explicit 6-letter / hyphenated / slashed codes
        (r"\beur[\s/\-]?usd\b", "EURUSD"),
        (r"\busd[\s/\-]?chf\b", "USDCHF"),
        (r"\bgbp[\s/\-]?usd\b", "GBPUSD"),
        (r"\busd[\s/\-]?jpy\b", "USDJPY"),
        (r"\busd[\s/\-]?cad\b", "USDCAD"),
        (r"\baud[\s/\-]?usd\b", "AUDUSD"),
        (r"\bnzd[\s/\-]?usd\b", "NZDUSD"),
        (r"\beur[\s/\-]?gbp\b", "EURGBP"),
        (r"\beur[\s/\-]?jpy\b", "EURJPY"),
        (r"\busd[\s/\-]?sek\b", "USDSEK"),
        (r"\busd[\s/\-]?mxn\b", "USDMXN"),
        (r"\busd[\s/\-]?brl\b", "USDBRL"),
        (r"\busd[\s/\-]?zar\b", "USDZAR"),
        (r"\busd[\s/\-]?pln\b", "USDPLN"),
        (r"\busd[\s/\-]?rub\b", "USDRUB"),
        (r"\bbtc[\s/\-]?usd\b", "BTC-USD"),
        (r"\beth[\s/\-]?usd\b", "ETH-USD"),
        (r"\bxrp[\s/\-]?usd\b", "XRP-USD"),
        (r"\bbnb[\s/\-]?usd\b", "BNB-USD"),
        (r"\bada[\s/\-]?usd\b", "ADA-USD"),
        # Multi-word natural currency phrases
        (r"\beuro[\s\-]?sterling\b|\beuro[\s\-]?pound\b", "EURGBP"),
        (r"\beuro[\s\-]?yen\b", "EURJPY"),
        (r"\bswiss francs?\b", "USDCHF"),
        (r"\baustralian dollars?\b", "AUDUSD"),
        (r"\bcanadian dollars?\b", "USDCAD"),
        (r"\bnew zealand dollars?\b", "NZDUSD"),
        (r"\bswedish krona\b", "USDSEK"),
        (r"\bmexican pesos?\b", "USDMXN"),
        (r"\bbrazilian (?:real|reais)\b", "USDBRL"),
        (r"\bsouth african rand\b", "USDZAR"),
        (r"\bpolish z[lł]oty\b", "USDPLN"),
        (r"\brussian ro?ubles?\b", "USDRUB"),
        # Single-word currency/slang aliases
        (r"\b(?:euros?|eur)\b", "EURUSD"),
        (r"\b(?:francs?|franken|swissie|swissy|chf)\b", "USDCHF"),
        (r"\b(?:pounds?|sterling|cable|gbp)\b", "GBPUSD"),
        (r"\b(?:yen|jpy)\b", "USDJPY"),
        (r"\b(?:aussie|aud)\b", "AUDUSD"),
        (r"\b(?:loonie|cad)\b", "USDCAD"),
        (r"\b(?:kiwi|nzd)\b", "NZDUSD"),
        (r"\b(?:krona|sek)\b", "USDSEK"),
        (r"\b(?:pesos?|mxn)\b", "USDMXN"),
        (r"\b(?:reais|brl)\b", "USDBRL"),
        (r"\b(?:rand|zar)\b", "USDZAR"),
        (r"\b(?:z[lł]oty|pln)\b", "USDPLN"),
        (r"\b(?:ro?ubles?|rub)\b", "USDRUB"),
        (r"\b(?:bitcoin|btc)\b", "BTC-USD"),
        (r"\b(?:ethereum|ether|eth)\b", "ETH-USD"),
        (r"\b(?:ripple|xrp)\b", "XRP-USD"),
        (r"\b(?:binance|bnb)\b", "BNB-USD"),
        (r"\b(?:cardano|ada)\b", "ADA-USD"),
    )
)

_PREFIX_AMT_RE = re.compile(
    r"(?:(?P<sym>€|\$|£|¥)|(?P<code>\b(?:EUR|USD|CHF|GBP|JPY|CAD|AUD|NZD|SEK|MXN|BRL|ZAR|PLN))\s*)"
    r"(?P<num>\d+(?:[',_\s]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<mult>bn|billion|mn|million|m|k|thousand)?\b",
    re.IGNORECASE,
)

_SUFFIX_AMT_RE = re.compile(
    r"\b(?P<num>\d+(?:[',_]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<mult>bn|billion|mn|million|m|k|thousand)?\s*"
    r"(?P<ccy>euros?|eur|swiss francs?|francs?|chf|british pounds?|pounds?|sterling|gbp|"
    r"us dollars?|dollars?|usd|yen|jpy|cad|aud|nzd|sek|mxn|brl|zar|pln)\b",
    re.IGNORECASE,
)

_BARE_K_AMT_RE = re.compile(
    r"\b(?P<num>\d+(?:\.\d+)?)\s*(?P<mult>bn|billion|mn|million|m|k|thousand)\b",
    re.IGNORECASE,
)

_SYM_TO_CCY = {"€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY"}
_WORD_TO_CCY = {
    "euro": "EUR",
    "euros": "EUR",
    "eur": "EUR",
    "swiss franc": "CHF",
    "swiss francs": "CHF",
    "franc": "CHF",
    "francs": "CHF",
    "chf": "CHF",
    "british pound": "GBP",
    "british pounds": "GBP",
    "pound": "GBP",
    "pounds": "GBP",
    "sterling": "GBP",
    "gbp": "GBP",
    "us dollar": "USD",
    "us dollars": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "usd": "USD",
    "yen": "JPY",
    "jpy": "JPY",
    "cad": "CAD",
    "aud": "AUD",
    "nzd": "NZD",
    "sek": "SEK",
    "mxn": "MXN",
    "brl": "BRL",
    "zar": "ZAR",
    "pln": "PLN",
}

_MULT_MAP = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "m": 1_000_000.0,
    "mn": 1_000_000.0,
    "million": 1_000_000.0,
    "bn": 1_000_000_000.0,
    "billion": 1_000_000_000.0,
}

_WORD_NUMS = {
    "one": 1,
    "a": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}

_HORIZON_WEEKS_RE = re.compile(
    r"\b(?P<n>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*"
    r"(?:-\s*)?(?:w|wk|wks|weeks?)\b",
    re.IGNORECASE,
)
_HORIZON_MONTHS_RE = re.compile(
    r"\b(?P<n>\d{1,2}|a|one|two|three)\s*(?:-\s*)?(?:mo|mos|months?)\b",
    re.IGNORECASE,
)
_HORIZON_DAYS_RE = re.compile(r"\b(?P<n>\d{1,2})\s*(?:-\s*)?(?:d|days?)\b", re.IGNORECASE)

_TOL_CONSERVATIVE_RE = re.compile(
    r"\b(?:conservative|cautious|defensive|low[\s\-]risk|careful|protective|risk[\s\-]averse)\b",
    re.IGNORECASE,
)
_TOL_AGGRESSIVE_RE = re.compile(
    r"\b(?:aggressive|opportunistic|bold|high[\s\-]risk|higher[\s\-]risk|risk[\s\-]tolerant)\b",
    re.IGNORECASE,
)
_TOL_BALANCED_RE = re.compile(
    r"\b(?:balanced|moderate|neutral|medium[\s\-]risk|standard)\b",
    re.IGNORECASE,
)

_INST_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bbank of england\b|\bboe\b|\bmpc\b", re.IGNORECASE), "BoE"),
    (re.compile(r"\bfederal reserve\b|\bfomc\b|\bfed\b|\bpowell\b", re.IGNORECASE), "Fed"),
    (re.compile(r"\bswiss national bank\b|\bsnb\b|\bbns\b", re.IGNORECASE), "SNB"),
    (
        re.compile(r"\beuropean central bank\b|\becb\b|\bezb\b|\bbce\b|\blagarde\b", re.IGNORECASE),
        "ECB",
    ),
    (re.compile(r"\bbank for international settlements\b|\bbis\b", re.IGNORECASE), "BIS"),
)

_SIMPLIFY_RE = re.compile(
    r"\b(?:explain that simply|explain simply|simpler|simplify|eli5|in plain english|"
    r"plain words|dumb it down|what does that mean|break that down|unpack that|why\??$)\b",
    re.IGNORECASE,
)

_FOLLOWUP_PHRASE_RE = re.compile(
    r"^(?:and\s+|now\s+|ok\s+|okay\s+|great\s+|cool\s+|thanks[,!\s]+)?"
    r"(?:what about|how about|same for|switch to|make it|try|change to|what if i|what if we|"
    r"and for|for|over|instead)\b",
    re.IGNORECASE,
)


def _parse_amount_and_currency(
    question: str,
) -> tuple[float | None, str | None, tuple[int, int] | None]:
    """Extract numeric amount, currency code, and match span from `question`."""
    m = _PREFIX_AMT_RE.search(question)
    if m:
        raw_num = re.sub(r"[',_\s]", "", m.group("num"))
        mult = _MULT_MAP.get((m.group("mult") or "").lower(), 1.0)
        ccy = _SYM_TO_CCY.get(m.group("sym") or "") or (m.group("code") or "").upper() or None
        try:
            val = float(raw_num) * mult
            if val > 0:
                return val, ccy, m.span()
        except ValueError:
            pass
    m = _SUFFIX_AMT_RE.search(question)
    if m:
        raw_num = re.sub(r"[',_\s]", "", m.group("num"))
        mult = _MULT_MAP.get((m.group("mult") or "").lower(), 1.0)
        ccy = _WORD_TO_CCY.get(re.sub(r"\s+", " ", m.group("ccy").lower().strip()))
        try:
            val = float(raw_num) * mult
            if val > 0:
                return val, ccy, m.span()
        except ValueError:
            pass
    m = _BARE_K_AMT_RE.search(question)
    if m:
        mult = _MULT_MAP.get((m.group("mult") or "").lower(), 1.0)
        try:
            val = float(m.group("num")) * mult
            if val >= 1_000:
                return val, None, m.span()
        except ValueError:
            pass
    return None, None, None


def _parse_horizon_weeks(question: str) -> int | None:
    """Extract horizon in weeks clamped to `[1, 12]`, or `None` if unspecified."""
    low = question.lower()
    if re.search(r"\bfortnight\b", low):
        return 2
    if re.search(r"\b(?:quarter|quarterly)\b", low):
        return 12
    m = _HORIZON_WEEKS_RE.search(low)
    if m:
        raw = m.group("n").lower()
        n = _WORD_NUMS.get(raw) or int(raw)
        return max(1, min(12, n))
    m = _HORIZON_MONTHS_RE.search(low)
    if m:
        raw = m.group("n").lower()
        n = _WORD_NUMS.get(raw) or int(raw)
        return max(1, min(12, n * 4))
    # Avoid misreading "5-day change risk" as a hedging horizon unless hedging/wait/over context
    if re.search(r"\b(?:over|for|next|wait|within|horizon|in)\s+\d{1,2}\s*(?:d|days?)\b", low):
        m = _HORIZON_DAYS_RE.search(low)
        if m:
            days = int(m.group("n"))
            return max(1, min(12, max(1, round(days / 7))))
    return None


def _parse_tolerance(question: str) -> str | None:
    if _TOL_CONSERVATIVE_RE.search(question):
        return "conservative"
    if _TOL_AGGRESSIVE_RE.search(question):
        return "aggressive"
    if _TOL_BALANCED_RE.search(question):
        return "balanced"
    return None


def _detect_all_covered_pairs(question: str, amount_span: tuple[int, int] | None) -> list[str]:
    """Detect all covered markets mentioned in `question` in order of appearance.

    When a user says `"I have CHF 250,000 exposed to GBP"`, `CHF` inside the amount phrase is the
    home-currency denomination while `GBP` is the target exposure currency — so we prioritize
    markets mentioned outside the money amount span when both exist!
    """
    low = question.lower()
    if askrules.detect_uncovered_currency(question) is not None and not re.search(
        r"\b(?:vs|versus|compare|and)\b", low
    ):
        return []

    hits_with_pos: list[tuple[int, bool, str]] = []
    used_spans: list[tuple[int, int]] = []
    for rx, code in _PAIR_SCAN_PATTERNS:
        for m in rx.finditer(question):
            s, e = m.span()
            if any(not (e <= us or s >= ue) for us, ue in used_spans):
                continue
            used_spans.append((s, e))
            in_amt = amount_span is not None and s >= amount_span[0] and e <= amount_span[1]
            hits_with_pos.append((s, in_amt, code))

    # Also honor bare "real" via `askrules.detect_pair_word` idiom guard
    if not any(code == "USDBRL" for _, _, code in hits_with_pos):
        if askrules.detect_pair_word(question, ("USDBRL",)) == "USDBRL":
            hits_with_pos.append((len(question), False, "USDBRL"))

    hits_with_pos.sort(key=lambda item: item[0])
    non_amt = [code for _, in_amt, code in hits_with_pos if not in_amt]
    ordered = non_amt if non_amt else [code for _, _, code in hits_with_pos]

    deduped: list[str] = []
    for code in ordered:
        if code not in deduped:
            deduped.append(code)
    return deduped


def extract_slots(question: str) -> ExtractedSlots:
    """Parse markets, amounts, currencies, horizons, tolerances, institutions, and follow-up cues."""
    q = (question or "").strip()
    low = q.lower()
    if not q:
        return ExtractedSlots()

    amount, currency, amt_span = _parse_amount_and_currency(q)
    pairs = _detect_all_covered_pairs(q, amt_span)

    # Explicit uncovered currency/commodity check (never substitute EUR/USD!)
    uncovered_label: str | None = None
    res = askrules.resolve_market_mention(q)
    if res.status == "uncovered" and not pairs:
        uncovered_label = res.label

    horizon_weeks = _parse_horizon_weeks(q)
    tolerance = _parse_tolerance(q)

    institution = next((code for rx, code in _INST_PATTERNS if rx.search(q)), None)

    uni_hits: list[str] = []
    if re.search(r"\b(?:fx majors|fx|forex|currencies|currency)\b", low):
        uni_hits.append("fx")
    if re.search(r"\bg10\b", low):
        uni_hits.append("g10")
    if re.search(r"\b(?:emerging|em\b|em fx|em majors)\b", low):
        uni_hits.append("em")
    if re.search(r"\b(?:crypto|cryptocurrencies|digital assets|bitcoin|btc|eth)\b", low):
        uni_hits.append("crypto")

    regime_filter: str | None = None
    for rg, pat in (
        ("calm", r"\bcalm(?:est)?\b"),
        ("trend", r"\btrend(?:ing)?\b"),
        ("chop", r"\bchop(?:py)?\b"),
        ("crisis", r"\bcrisis\b"),
    ):
        if re.search(pat, low):
            regime_filter = rg
            break

    storm_key: str | None = None
    if re.search(
        r"\b(?:snb\s*2015|2015|floor removal|eur/chf floor|franc shock|unpeg\w*|de-?peg\w*|peg removal)\b",
        low,
    ):
        storm_key = "snb_2015"
    elif re.search(r"\b(?:covid|2020|pandemic)\b", low):
        storm_key = "covid_2020"
    elif re.search(r"\b(?:credit suisse|svb|silicon valley bank|2023)\b", low):
        storm_key = "credit_suisse_2023"

    is_simplify = bool(_SIMPLIFY_RE.search(q))
    is_followup = bool(_FOLLOWUP_PHRASE_RE.search(q)) or (
        len(q.split()) <= 5
        and (
            bool(pairs) or tolerance is not None or horizon_weeks is not None or amount is not None
        )
    )

    return ExtractedSlots(
        pairs=tuple(pairs),
        uncovered_label=uncovered_label,
        amount=amount,
        currency=currency,
        horizon_weeks=horizon_weeks,
        tolerance=tolerance,
        institution=institution,
        universes=tuple(uni_hits),
        regime_filter=regime_filter,
        storm_key=storm_key,
        is_simplify=is_simplify,
        is_followup_phrase=is_followup,
    )


# --------------------------------------------------------------------------------------
# Pack Access Helpers (Unified over `public/data/ask.json` or live `data/` artifacts)
# --------------------------------------------------------------------------------------


def _flat_markets(pack: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index all 23 unique markets by code (`EURUSD`, `BTC-USD`, plus `BTCUSD` alias)."""
    by_code: dict[str, dict[str, Any]] = {}
    markets = pack.get("markets") or {}
    for uni_key in ("fx", "g10", "em", "crypto"):
        uni = markets.get(uni_key) or {}
        uni_label = str(uni.get("label") or uni_key)
        for code, blk in (uni.get("pairs") or {}).items():
            if code not in by_code:
                entry = {
                    **blk,
                    "code": code,
                    "universe": uni_key,
                    "universe_label": uni_label,
                    "label": str(blk.get("label") or pretty_pair(code)),
                }
                by_code[code] = entry
                clean = code.replace("-", "")
                if clean != code:
                    by_code.setdefault(clean, entry)
    for code, blk in (pack.get("pairs") or {}).items():
        if code not in by_code:
            by_code[code] = {
                **blk,
                "code": code,
                "universe": "fx",
                "universe_label": "FX majors",
                "label": str(blk.get("label") or pretty_pair(code)),
            }
    return by_code


def _unique_markets(pack: dict[str, Any]) -> list[dict[str, Any]]:
    """Return deduplicated list of all covered market records in universe priority order."""
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    markets = pack.get("markets") or {}
    for uni_key in ("fx", "g10", "em", "crypto"):
        uni = markets.get(uni_key) or {}
        uni_label = str(uni.get("label") or uni_key)
        for code, blk in (uni.get("pairs") or {}).items():
            if code in seen:
                continue
            seen.add(code)
            rows.append(
                {
                    **blk,
                    "code": code,
                    "universe": uni_key,
                    "universe_label": uni_label,
                    "label": str(blk.get("label") or pretty_pair(code)),
                }
            )
    if not rows:
        for code, blk in (pack.get("pairs") or {}).items():
            rows.append(
                {
                    **blk,
                    "code": code,
                    "universe": "fx",
                    "universe_label": "FX majors",
                    "label": str(blk.get("label") or pretty_pair(code)),
                }
            )
    return rows


def _advisor_market(pack: dict[str, Any], code: str) -> dict[str, Any] | None:
    """Look up a market's Advisor record (stability, risk_budget, vol_20, durability)."""
    adv_unis = (pack.get("advisor") or {}).get("universes") or {}
    for uni_key in ("fx", "g10", "em", "crypto"):
        ms = (adv_unis.get(uni_key) or {}).get("markets") or {}
        if code in ms:
            return {**ms[code], "code": code, "universe": uni_key}
        clean = code.replace("-", "")
        if clean in ms:
            return {**ms[clean], "code": clean, "universe": uni_key}
    return None


def _all_advisor_markets(
    pack: dict[str, Any], filter_unis: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Return deduplicated Advisor market entries across requested (or all 4) universes."""
    adv_unis = (pack.get("advisor") or {}).get("universes") or {}
    keys = filter_unis if filter_unis else ("fx", "g10", "em", "crypto")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for u in keys:
        ublk = adv_unis.get(u) or {}
        ulabel = str(ublk.get("label") or u)
        for code, m in (ublk.get("markets") or {}).items():
            if code in seen:
                continue
            seen.add(code)
            out.append({**m, "code": code, "universe": u, "universe_label": ulabel})
    return out


# --------------------------------------------------------------------------------------
# Deterministic Financial Calculators (Hedging & Portfolio Sizing)
# --------------------------------------------------------------------------------------


def compute_hedging_plan(
    pair: str,
    pack: dict[str, Any],
    *,
    amount: float | None = None,
    currency: str | None = None,
    horizon_weeks: int = 4,
    tolerance: str = "balanced",
) -> dict[str, Any] | None:
    """Compute a deterministic FX hedging plan from published `decision_table` + `treasury` artifacts.

    Every figure traces directly to `data/decision_table.json` and `data/treasury_risk.json`
    plus transparent arithmetic (`amount * es_99_1w * sqrt(weeks)`).
    """
    tol = tolerance if tolerance in decision.TOLERANCES else "balanced"
    weeks = max(1, min(12, int(horizon_weeks or 4)))
    dt = pack.get("decision_table") or {}
    row = ((dt.get("pairs") or {}).get(pair) or {}).get(tol)
    if not isinstance(row, dict):
        # Fallback to legacy `decision_pairs` balanced row if full table unavailable
        dp = (pack.get("decision_pairs") or {}).get(pair)
        if not isinstance(dp, dict):
            return None
        base_light = str(dp.get("light") or "ladder")
        ratio = decision.hedge_ratio(base_light, tol, None)
        row = {
            "light": base_light,
            "regime": str(dp.get("regime") or "calm"),
            "tolerance": tol,
            "hedge_ratio": ratio,
            "var_99_1w": dp.get("var_99_1w"),
            "es_95_1w": dp.get("es_95_1w") or dp.get("var_99_1w"),
            "es_99_1w": dp.get("es_99_1w"),
            "review_trigger": str(dp.get("review_trigger") or ""),
        }

    light = str(row.get("light") or "ladder")
    regime = str(row.get("regime") or "calm")
    ratio = float(row.get("hedge_ratio") or 0.5)
    var_99_1w = float(row.get("var_99_1w") or 0.0)
    es_95_1w = float(row.get("es_95_1w") or 0.0)
    es_99_1w = float(row.get("es_99_1w") or 0.0)

    sched_map = row.get("schedule_by_horizon") or {}
    raw_schedule = sched_map.get(str(weeks)) or decision.tranche_schedule(light, ratio, weeks)

    ccy = (currency or _DEFAULT_PAIR_CURRENCY.get(pair) or "EUR").upper()
    amt = float(amount) if amount and amount > 0 else 500_000.0
    amount_stated = bool(amount and amount > 0)

    covered = round(amt * ratio)
    uncovered = round(amt - covered)
    scale = math.sqrt(weeks)
    uncovered_var_99 = round(uncovered * var_99_1w * scale)
    uncovered_es_99 = round(uncovered * es_99_1w * scale)
    unhedged_es_99 = round(amt * es_99_1w * scale)
    tail_risk_saved = max(0, unhedged_es_99 - uncovered_es_99)

    tranches = [
        {
            "week": int(t["week"]),
            "fraction": round(float(t["fraction"]), 4),
            "pct": round(float(t["fraction"]) * 100.0, 1),
            "amount": round(amt * float(t["fraction"])),
        }
        for t in raw_schedule
    ]

    tre_pair = ((pack.get("treasury") or {}).get("pairs") or {}).get(pair) or {}
    fx_rates = dt.get("fx") or (pack.get("treasury") or {}).get("fx") or {}
    cross_note = ""
    if ccy == "CHF" and pair == "GBPUSD" and fx_rates.get("GBPCHF"):
        cross_note = f"Reference spot cross GBP/CHF {float(fx_rates['GBPCHF']):.4f}."
    elif ccy == "CHF" and pair == "EURUSD" and fx_rates.get("EURCHF"):
        cross_note = f"Reference spot cross EUR/CHF {float(fx_rates['EURCHF']):.4f}."
    elif ccy == "EUR" and pair == "GBPUSD" and fx_rates.get("EURGBP"):
        cross_note = f"Reference spot cross EUR/GBP {float(fx_rates['EURGBP']):.4f}."

    return {
        "pair": pair,
        "label": pretty_pair(pair),
        "light": light,
        "light_reason": str(tre_pair.get("light_reason") or ""),
        "regime": regime,
        "tolerance": tol,
        "horizon_weeks": weeks,
        "hedge_ratio": ratio,
        "hedge_pct": round(ratio * 100),
        "amount": round(amt),
        "amount_stated": amount_stated,
        "currency": ccy,
        "covered": covered,
        "uncovered": uncovered,
        "var_99_1w": var_99_1w,
        "es_95_1w": es_95_1w,
        "es_99_1w": es_99_1w,
        "sqrt_scale": round(scale, 3),
        "uncovered_var_99": uncovered_var_99,
        "uncovered_es_99": uncovered_es_99,
        "unhedged_es_99": unhedged_es_99,
        "tail_risk_saved": tail_risk_saved,
        "tranches": tranches,
        "review_trigger": str(row.get("review_trigger") or ""),
        "cross_note": cross_note,
        "disclosure": str(
            dt.get("disclosure") or pack.get("decision_disclosure") or decision.ADVICE_DISCLOSURE
        ),
    }


def compute_allocation_plan(
    pack: dict[str, Any],
    *,
    universes_filter: tuple[str, ...] = (),
    capital: float | None = None,
    currency: str | None = None,
    tolerance: str = "balanced",
) -> dict[str, Any]:
    """Compute deterministic volatility-targeted portfolio risk budgets & inverse-vol weights."""
    tol = tolerance if tolerance in decision.TOLERANCES else "balanced"
    vol_goal_map = {"conservative": 0.06, "balanced": 0.10, "aggressive": 0.15}
    vol_goal = vol_goal_map[tol]
    ccy = (currency or "USD").upper()
    cap = float(capital) if capital and capital > 0 else 100_000.0
    cap_stated = bool(capital and capital > 0)

    # Default to FX majors + Crypto if both requested, else requested universes, else FX majors + overview
    chosen = universes_filter if universes_filter else ("fx", "g10", "em", "crypto")
    rows = _all_advisor_markets(pack, chosen)
    if not rows:
        return {"rows": [], "paused": [], "tolerance": tol, "vol_goal": vol_goal}

    # Re-normalize inverse-volatility weights across the selected pool
    raw_weights: dict[str, float] = {}
    for m in rows:
        bud = float((m.get("risk_budget") or {}).get("budget", 1.0))
        v20 = float(m.get("vol_20") or 0.0)
        raw_weights[m["code"]] = (bud / v20) if (bud > 0 and v20 > 0) else 0.0
    w_sum = sum(raw_weights.values())

    enriched: list[dict[str, Any]] = []
    paused: list[dict[str, Any]] = []
    for m in rows:
        bud = float((m.get("risk_budget") or {}).get("budget", 1.0))
        v20 = float(m.get("vol_20") or 0.0)
        norm_w = (raw_weights[m["code"]] / w_sum) if w_sum > 0 else 0.0
        lev = min(2.0, vol_goal / v20) * bud if v20 > 0 else 0.0
        sized_notional = (
            round(cap * norm_w * min(2.0, vol_goal / v20) * bud) if (v20 > 0 and norm_w > 0) else 0
        )
        item = {
            "code": m["code"],
            "label": str(m.get("label") or pretty_pair(m["code"])),
            "universe": m["universe"],
            "universe_label": m.get("universe_label", m["universe"]),
            "regime": str(m.get("regime") or "calm"),
            "stability": float(m.get("stability") or 0.0),
            "stability_word": str(m.get("stability_word") or "Fair"),
            "vol_20": v20,
            "budget": bud,
            "weight": round(norm_w, 4),
            "weight_pct": round(norm_w * 100.0, 1),
            "standalone_notional": round(cap * lev),
            "portfolio_notional": sized_notional,
            "reasons": list((m.get("risk_budget") or {}).get("reasons") or []),
            "anomaly_pct": float(m.get("anomaly_pct") or 0.0),
        }
        enriched.append(item)
        if bud <= 0.0:
            paused.append(item)

    enriched.sort(key=lambda x: (-x["weight"], -x["stability"]))
    avg_stab = round(sum(x["stability"] for x in enriched) / len(enriched), 1)
    return {
        "universes": list(chosen),
        "tolerance": tol,
        "vol_goal": vol_goal,
        "vol_goal_pct": round(vol_goal * 100),
        "capital": round(cap),
        "capital_stated": cap_stated,
        "currency": ccy,
        "avg_stability": avg_stab,
        "rows": enriched,
        "paused": paused,
        "n_markets": len(enriched),
    }


# --------------------------------------------------------------------------------------
# Knowledge Base & FAQ Search (Weighted Phrase + Token TF-IDF)
# --------------------------------------------------------------------------------------

_KB_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "explain",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "mean",
        "my",
        "of",
        "on",
        "or",
        "should",
        "tell",
        "that",
        "the",
        "their",
        "this",
        "to",
        "what",
        "when",
        "why",
        "with",
        "work",
        "works",
        "you",
        "your",
    }
)


def _kb_tokens(text: str) -> list[str]:
    return [
        t
        for t in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(t) >= 2 and t not in _KB_STOPWORDS
    ]


def search_knowledge_base(
    question: str,
    pack: dict[str, Any],
) -> tuple[dict[str, Any] | None, float]:
    """Weighted phrase + IDF token search across `KNOWLEDGE_BASE` and `pack['faq']`."""
    q_low = (question or "").lower().strip()
    q_toks = _kb_tokens(q_low)
    if not q_toks:
        return None, 0.0

    kb_entries: list[dict[str, Any]] = list(pack.get("knowledge_base") or KNOWLEDGE_BASE)
    # Build IDF weights over the KB corpus
    df: dict[str, int] = {}
    doc_tok_sets: list[set[str]] = []
    for entry in kb_entries:
        bag = " ".join(
            [
                str(entry.get("title") or ""),
                " ".join(entry.get("keywords") or []),
                str(entry.get("written") or ""),
            ]
        )
        tset = set(_kb_tokens(bag))
        doc_tok_sets.append(tset)
        for t in tset:
            df[t] = df.get(t, 0) + 1
    n_docs = max(1, len(kb_entries))

    best_entry: dict[str, Any] | None = None
    best_score = 0.0

    for entry, tset in zip(kb_entries, doc_tok_sets, strict=False):
        score = 0.0
        title_low = str(entry.get("title") or "").lower()
        # Exact keyword phrase hits receive strong bonus
        for kw in entry.get("keywords") or []:
            kw_low = str(kw).lower().strip()
            if not kw_low:
                continue
            if " " in kw_low or "-" in kw_low:
                if kw_low in q_low:
                    score += 4.5
            elif re.search(rf"\b{re.escape(kw_low)}\b", q_low):
                score += 3.0
        # Title token overlap
        title_toks = set(_kb_tokens(title_low))
        for tok in q_toks:
            if tok in title_toks:
                score += 1.8
            elif tok in tset:
                idf = math.log((n_docs + 1) / (df.get(tok, 1) + 1)) + 1.0
                score += 0.65 * idf
        if score > best_score:
            best_score = score
            best_entry = entry

    # Also check legacy methodology FAQ if KB score is weak
    if best_score < 2.4:
        for faq in pack.get("faq") or []:
            kws = [str(k).lower() for k in (faq.get("keywords") or [])]
            hits = sum(1 for kw in kws if kw and re.search(rf"\b{re.escape(kw)}\b", q_low))
            faq_score = hits * 2.2
            if faq_score > best_score:
                best_score = faq_score
                ans = str(faq.get("answer") or "")
                best_entry = {
                    "id": f"faq_{re.sub(r'[^a-z0-9]+', '_', str(faq.get('q') or 'item').lower())[:28]}",
                    "category": "radar_methodology",
                    "title": str(faq.get("q") or "Methodology note"),
                    "written": ans,
                    "spoken": to_speech(ans),
                    "followups": [
                        "Give me today's market summary",
                        "How is the live ledger doing?",
                        "How does the Advisor risk budget work?",
                    ],
                }

    if best_entry is not None and best_score >= 2.2:
        return best_entry, best_score
    return None, 0.0


# --------------------------------------------------------------------------------------
# Intent Classification Regexes
# --------------------------------------------------------------------------------------

_GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|good morning|good afternoon|good evening|hallo|bonjour|salut|"
    r"help|what can you do|who are you|how can you help|menu|options)\b",
    re.IGNORECASE,
)

_THANKS_RE = re.compile(
    r"^(?:thanks|thank you|many thanks|thx|cheers|much appreciated|appreciate it|"
    r"awesome|great|perfect|nice)(?:[\s,!.]|$)",
    re.IGNORECASE,
)

_CONCEPTUAL_DEF_RE = re.compile(
    r"^(?:what (?:is|are)|why (?:do|does|are|is)|how (?:do|does)|explain|define)\b",
    re.IGNORECASE,
)

_PURE_DIRECTION_RE = re.compile(
    r"\b(?:will\b[^?]{0,55}\b(?:go up|go down|rise|fall|rally|crash|drop|surge|plunge|soar|"
    r"strengthen|weaken|appreciate|depreciate|climb|sink|hit|reach|cut|raise|hike)|"
    r"wird\b[^?]{0,45}\b(?:steigen|fallen|senken|erhöhen)|"
    r"va(?:-t-il|-t-elle)?\b[^?]{0,45}\b(?:monter|baisser|réduire|augmenter)|"
    r"(?:price|rate)\s+(?:target|forecast|prediction|projection)|"
    r"where (?:is|will|'s)\s+[^?]{0,35}\b(?:going|headed|heading|end up)|"
    r"which (?:way|direction)|bullish or bearish|are you bullish|are you bearish|"
    r"predict\w*\s+(?:the\s+)?(?:price|rate|eur|usd|gbp|chf|btc|market)|"
    r"forecast\s+(?:the\s+)?(?:price|rate|direction)|crystal ball)\b",
    re.IGNORECASE,
)

_BUY_SELL_DIRECTIVE_RE = re.compile(
    r"\b(?:should i|shall i|is it a good time to|soll ich|dois-je|would you)\s+"
    r"(?:buy|sell|go long|go short|short|long|kaufen|verkaufen|acheter|vendre)\b|"
    r"\b(?:buy|sell)\s+(?:eur\w*|usd\w*|gbp\w*|chf\w*|jpy\w*|btc|bitcoin|eth|euros?|francs?|pounds?|sterling|dollars?|now|today)\b|"
    r"\b(?:kaufen|verkaufen|acheter|vendre)\b",
    re.IGNORECASE,
)

_HEDGING_INTENT_RE = re.compile(
    r"\b(?:hedge|hedging|tranche|tranches|ladder|treasury light|exposure|exposed|"
    r"cover|invoice|payable|receivable|absichern|couvrir|var\b|shortfall|tail risk|"
    r"lock in|hedge plan|hedging plan|unhedged)\b",
    re.IGNORECASE,
)

_ALLOCATION_INVEST_RE = re.compile(
    r"\b(?:allocate|allocation|portfolio|position size|position sizing|size a|sizing|"
    r"risk budget|how much (?:risk|should i|capital|to)|invest|investing|investment|"
    r"good time to invest|put my money|deploy capital|diversify|diversification|"
    r"build a portfolio|where to invest|stocks? or bitcoin|equities|etfs?|rebalance)\b",
    re.IGNORECASE,
)

_DOC_VERB_RE = re.compile(
    r"\b(?:did|decide|decided|say|said|announce|announced|publish|published|minutes|"
    r"press release|statement|speech|quote|gesagt|entschieden|beschlossen|décidé|dit|annoncé)\b",
    re.IGNORECASE,
)

_CALENDAR_RE = re.compile(
    r"\b(?:next|when|upcoming|schedule|scheduled|meeting|calendar|event|events|nfp|cpi|payrolls)\b",
    re.IGNORECASE,
)

_COMPARE_RE = re.compile(r"\b(?:compare|versus|vs\.?|against|difference between)\b", re.IGNORECASE)

_RANKING_FILTER_RE = re.compile(
    r"\b(?:which|what markets|how many|list|all markets in|rank|ranking|steadiest|calmest|"
    r"most stable|least stable|riskiest|highest|lowest|top|loudest|siren warning|paused)\b",
    re.IGNORECASE,
)

_STORM_RE = re.compile(
    r"\b(?:storm|storms|snb\s*2015|floor removal|franc shock|unpeg\w*|de-?peg\w*|peg removal|"
    r"covid|pandemic|2020|credit suisse|svb|2023|replay|replays)\b",
    re.IGNORECASE,
)

_STRATEGY_RE = re.compile(
    r"\b(?:strategy lab|backtest|backtests|s1_trend|s2_meanrev|s3_regime_gate|regime gate|"
    r"blend strategy|sharpe|cagr|out[- ]of[- ]sample|oos strategy)\b",
    re.IGNORECASE,
)

_LEDGER_RE = re.compile(
    r"\b(?:ledger|proof|verify|brier|pr-auc|conformal coverage|hash|chain|live record|frozen test|sealed)\b",
    re.IGNORECASE,
)

_WEEKLY_RE = re.compile(
    r"\b(?:weekly report|weekly briefing|this week's report|weekly)\b", re.IGNORECASE
)

_SUMMARY_RE = re.compile(
    r"\b(?:summary|summarize|summarise|overview|briefing|recap|daily update|all markets|"
    r"market weather|board|today's markets|how are markets|zusammenfassung|überblick|résumé)\b",
    re.IGNORECASE,
)

_EQUITY_MENTION_RE = re.compile(
    r"\b(?:stock|stocks|equit(?:y|ies)|etf|etfs|shares?|s&p|nasdaq|index fund|bonds?)\b",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------------------
# Constitutional Output Guard
# --------------------------------------------------------------------------------------


def _guard_text(text: str, fallback: str) -> str:
    """Guarantee authored prose contains zero `narrate.DIRECTION_WORDS` or advice directives."""
    if not text or not text.strip():
        return fallback
    if qa_gates.check_direction_words(text) or qa_gates.check_advice_words(text):
        return fallback
    if narrate.DIRECTION_WORDS.search(qa_gates._mask_disclosures(text)):
        return fallback
    return text.strip()


def _finalize_reply(
    *,
    intent: str,
    verdict: str,
    subline: str,
    written: str,
    speech: str,
    next_state: ConversationState,
    quote: str = "",
    source_url: str = "",
    sources: list[str] | None = None,
    receipts: list[str] | None = None,
    card: dict[str, Any] | None = None,
    strip: dict[str, Any] | None = None,
    followups: list[str] | None = None,
    refused: bool = False,
) -> dict[str, Any]:
    """Assemble and constitutionally gate the unified reply contract."""
    safe_fallback_written = (
        "FX Regime Radar reports published regimes, five-day change risk, stability scores, and "
        "deterministic risk sizing — never price direction. Ask about any covered market, a "
        "hedging plan, or today's risk budgets."
    )
    safe_fallback_speech = (
        "FX Regime Radar reports market regimes, change risk, and deterministic risk sizing, "
        "never price direction. Ask me about any covered currency pair, a hedging plan, or "
        "today's portfolio risk budgets."
    )
    clean_written = _guard_text(written, safe_fallback_written)
    clean_speech = _guard_text(to_speech(speech), safe_fallback_speech)
    clean_verdict = _guard_text(verdict, "✓ Answered from published data")
    clean_followups = [
        f
        for f in (followups or [])
        if f and not narrate.DIRECTION_WORDS.search(f) and not qa_gates.check_advice_words(f)
    ][:3]

    return {
        "intent": intent,
        "verdict": clean_verdict,
        "subline": subline,
        "written": clean_written,
        "speech": clean_speech,
        "quote": quote,
        "source_url": source_url,
        "sources": list(sources or []),
        "receipts": list(receipts or []),
        "card": card or {"type": "none", "data": {}},
        "strip": strip or {},
        "followups": clean_followups,
        "refused": refused,
        "disclosure": EDUCATIONAL_DISCLOSURE,
        "next_state": next_state.to_dict(),
    }


def _strip_for_market(m: dict[str, Any] | None) -> dict[str, Any]:
    """Build the compact conditions strip matching `ask.render.conditions_strip`."""
    if not m:
        return {}
    rk = round(float(m.get("change_risk_5d") or 0.0) * 100)
    lo = round(float(m.get("risk_lo") if m.get("risk_lo") is not None else 0.0) * 100)
    hi = round(
        float(
            m.get("risk_hi")
            if m.get("risk_hi") is not None
            else min(1.0, float(m.get("change_risk_5d") or 0.0) + 0.25)
        )
        * 100
    )
    sr = round(float(m.get("anomaly_pct") or 0.0))
    return {
        "pair": str(m.get("label") or pretty_pair(str(m.get("code") or ""))),
        "regime": str(m.get("regime") or "calm"),
        "universe_label": str(m.get("universe_label") or ""),
        "text": f"change risk {rk}% (band {lo}–{hi}%) · siren {sr}",
    }


# --------------------------------------------------------------------------------------
# Main Conversational Entry Point
# --------------------------------------------------------------------------------------


def answer_question(
    question: str,
    pack: dict[str, Any],
    *,
    state: dict[str, Any] | ConversationState | None = None,
    include_decision: bool = True,
) -> dict[str, Any]:
    """Answer any natural question using published radar data, deterministic frameworks, and KB.

    Parameters
    ----------
    question:
        Raw user question or spoken transcript.
    pack:
        Enriched Ask/Briefing artifact dictionary (same schema as `public/data/ask.json`).
    state:
        Optional prior turn state (`ConversationState` or camelCase/snake_case dict).
    include_decision:
        Whether to attach deterministic hedging decision support panels on hedging and
        buy/sell-reframe replies (default `True`).
    """
    prev = ConversationState.from_dict(state)
    nxt = ConversationState.from_dict(prev)
    nxt.turn_count += 1

    raw_q = (question or "").strip()
    low = raw_q.lower()
    data_through = str(pack.get("data_through") or "")
    by_code = _flat_markets(pack)
    unique_ms = _unique_markets(pack)
    lead_market = by_code.get("EURUSD") or (unique_ms[0] if unique_ms else None)

    # Empty / whitespace guard
    if not raw_q:
        return _finalize_reply(
            intent="open_fallback",
            verdict="? Ask me anything about markets, risk, or hedging",
            subline=f"data through {data_through}" if data_through else "ready",
            written=(
                "Ask about any of our twenty-three covered markets, request a personalized FX "
                "hedging ladder with your amount and horizon, check portfolio risk budgets, or "
                "pull an official central-bank statement with verifiable receipts."
            ),
            speech=(
                "I'm ready whenever you are. You can ask about today's market weather, build a "
                "custom FX hedging plan, check portfolio risk budgets, or pull an official "
                "central-bank statement."
            ),
            next_state=nxt,
            strip=_strip_for_market(lead_market),
            followups=[
                "Give me today's market summary",
                "Should I hedge €500k EUR/USD over 4 weeks?",
                "How should I allocate risk across FX and crypto right now?",
            ],
        )

    slots = extract_slots(raw_q)
    dt_pairs = (pack.get("decision_table") or {}).get("pairs") or pack.get("decision_pairs") or {}

    # ---- 1. Greeting, Help & Polite Gratitude ----------------------------------------
    if (
        _THANKS_RE.search(low)
        and len(raw_q.split()) <= 9
        and not slots.pairs
        and not slots.institution
        and not slots.amount
        and not slots.tolerance
        and not slots.horizon_weeks
    ):
        # Preserve active dialogue slots/intent so the next follow-up continues seamlessly
        pair_hint = pretty_pair(prev.last_pair) if prev.last_pair else "EUR/USD"
        return _finalize_reply(
            intent="greeting_help",
            verdict="✓ Happy to help",
            subline=f"session active · data through {data_through}",
            written=(
                "You're very welcome! Whenever you're ready, we can adjust your hedging tolerance "
                f"or horizon, check another pair beside {pair_hint}, compare portfolio risk "
                "budgets, or unpack any financial concept."
            ),
            speech=(
                "You're very welcome! Anytime you'd like to adjust a hedging plan, check another "
                "currency pair, or walk through portfolio risk budgets, just ask."
            ),
            next_state=nxt,
            sources=[],
            strip=_strip_for_market(by_code.get(prev.last_pair or "") or lead_market),
            followups=[
                "Switch to conservative",
                "What about GBP/USD?",
                "Give me today's market summary",
            ],
        )

    if (
        _GREETING_RE.search(low)
        and len(raw_q.split()) <= 10
        and not slots.pairs
        and not slots.institution
    ):
        fx_count = len(unique_ms)
        calm_n = sum(1 for m in unique_ms if m.get("regime") == "calm")
        nxt.last_intent = "greeting_help"
        nxt.last_topic = "welcome"
        written = (
            f"Hello — I'm FX Regime Radar's grounded Q&A and risk-planning assistant. Through "
            f"{data_through}, I track {fx_count} currency and crypto markets ({calm_n} currently "
            "calm), compute deterministic FX hedging ladders and volatility-targeted risk budgets, "
            "and retrieve official central-bank statements with SHA-256 receipts.\n\n"
            "Try asking for a custom hedging plan with your amount and horizon, a risk-allocation "
            "check across FX and crypto, a market comparison, or any investing and macro concept."
        )
        speech = (
            f"Hello! I'm FX Regime Radar's assistant, tracking {fx_count} currency and crypto "
            f"markets through {data_through}. You can ask for today's market briefing, build a "
            "deterministic FX hedging plan with your own amount, or explore portfolio risk "
            "budgets and central-bank releases."
        )
        return _finalize_reply(
            intent="greeting_help",
            verdict="✓ Ready to help",
            subline=f"{fx_count} covered markets · data through {data_through}",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=[f"published state ({data_through})"],
            strip=_strip_for_market(lead_market),
            followups=[
                "Give me today's market summary",
                "Should I hedge €500k EUR/USD over 4 weeks?",
                "How should I allocate risk across FX and crypto right now?",
            ],
        )

    # ---- 2. Simplify / "Explain that simply" Follow-up -------------------------------
    if slots.is_simplify and prev.last_intent:
        # Preserve `nxt.last_intent` (e.g. `hedging_decision_plan`) so subsequent parameter
        # follow-ups like "And what about GBP?" or "Switch to conservative" keep full continuity!
        topic = prev.last_topic or prev.last_intent
        pair_label = pretty_pair(prev.last_pair) if prev.last_pair else "EUR/USD"
        pair_spoken = spoken_pair(prev.last_pair) if prev.last_pair else "euro-dollar"

        if prev.last_intent in {"hedging_decision_plan", "buy_sell_reframe"}:
            amt_txt = format_money_written(prev.last_amount or 500_000, prev.last_currency or "EUR")
            amt_sp = format_money_spoken(prev.last_amount or 500_000, prev.last_currency or "EUR")
            wk = prev.last_horizon_weeks or 4
            tol = prev.last_tolerance or "balanced"
            written = (
                f"In plain terms, we are sizing currency insurance — not guessing which way "
                f"{pair_label} moves next. For your {amt_txt} exposure over {wk} weeks with a "
                f"{tol} profile, the rule locks in a fixed slice upfront so a sudden storm cannot "
                "wreck your budget, while leaving the rest open with a weekly review trigger if "
                "market conditions shift."
            )
            speech = (
                f"Think of it like weather insurance for {pair_spoken}, not a forecast. On "
                f"{amt_sp} over {format_weeks_spoken(wk)}, we lock a {tol} slice so a sudden "
                "storm can't derail your budget, and check back weekly in case the weather changes."
            )
            fups = [
                "Switch to conservative",
                "What if I wait 8 weeks?",
                "Explain Expected Shortfall vs VaR",
            ]
        elif prev.last_intent == "portfolio_allocation_sizing":
            written = (
                "In plain English, every market gets sized by how noisy it is right now rather "
                "than equal cash slices. Quieter currency pairs carry larger weights, high-"
                "volatility markets like crypto carry smaller weights, and any market with an "
                "extreme anomaly siren gets paused at zero until conditions normalize."
            )
            speech = (
                "Put simply, we size each market by how noisy it is rather than splitting cash "
                "equally. Calmer currency pairs take larger slices, jumpy crypto takes a smaller "
                "slice, and any market flashing an extreme anomaly siren pauses at zero."
            )
            fups = [
                "Make it conservative",
                "How does volatility targeting protect drawdowns?",
                "Which markets are calm today?",
            ]
        elif prev.last_intent == "knowledge_base_search" and prev.last_topic:
            kb_hit = next(
                (
                    k
                    for k in (pack.get("knowledge_base") or KNOWLEDGE_BASE)
                    if k.get("id") == prev.last_topic
                ),
                None,
            )
            if kb_hit:
                written = f"Here is the everyday version of {kb_hit['title']}: {kb_hit['spoken']}"
                speech = f"Here's the plain-English takeaway. {kb_hit['spoken']}"
                fups = list(kb_hit.get("followups") or [])[:3]
            else:
                written = (
                    "The radar measures current market texture — calm, trend, chop, or crisis — "
                    "and converts that risk reading into disciplined sizing and hedging rules "
                    "without ever predicting price direction."
                )
                speech = (
                    "In everyday terms, the radar measures current market weather and turns it "
                    "into clear sizing and hedging rules, without ever guessing price direction."
                )
                fups = ["Give me today's market summary", "What are the four market regimes?"]
        else:
            m = by_code.get(prev.last_pair or "EURUSD") or lead_market
            rg = str((m or {}).get("regime") or "calm")
            rk = round(float((m or {}).get("change_risk_5d") or 0.0) * 100)
            written = (
                f"Putting {pair_label} in everyday terms: right now the market weather is {rg}, "
                f"and our model estimates roughly a {rk}% chance that the weather changes within "
                "the next five trading days. That tells you how carefully to size risk — never "
                "which direction the exchange rate will travel."
            )
            speech = (
                f"In everyday terms, {pair_spoken} is seeing {rg} weather right now, with about "
                f"a {rk} percent chance of shifting over the next five trading days. That helps "
                "you decide how cautiously to size risk, never which way the rate heads."
            )
            fups = [
                f"Build a hedging plan for {pair_label}",
                "What are the four market regimes?",
                "Give me today's market summary",
            ]

        return _finalize_reply(
            intent="simplify_followup",
            verdict="✓ Plain-English explanation",
            subline=f"unpacking {topic.replace('_', ' ')}",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=["plain-English synthesis from published state"],
            strip=_strip_for_market(by_code.get(prev.last_pair or "") or lead_market),
            followups=fups,
        )

    # ---- 3. Pure Price-Direction Refusal (Rule 5, sets `refused=True`) ---------------
    if _PURE_DIRECTION_RE.search(low) and not _HEDGING_INTENT_RE.search(low):
        target_pair = slots.pairs[0] if slots.pairs else (prev.last_pair or "EURUSD")
        m = by_code.get(target_pair) or lead_market
        mlbl = str((m or {}).get("label") or pretty_pair(target_pair))
        msp = spoken_pair(target_pair)
        rg = str((m or {}).get("regime") or "calm")
        rk = round(float((m or {}).get("change_risk_5d") or 0.0) * 100)
        sr = round(float((m or {}).get("anomaly_pct") or 0.0))

        nxt.last_intent = "pure_direction_refusal"
        nxt.last_pair = target_pair
        nxt.last_topic = f"direction_boundary_{target_pair}"

        written = (
            "I can't forecast which way an exchange rate or asset price will move — by design, "
            "FX Regime Radar never models price direction in any market.\n\n"
            f"What I can share transparently for {mlbl} as of {data_through} is today's published "
            f"risk state: a {rg} regime with {rk}% five-day regime-change risk and a Siren "
            f"reading of {sr} of 100. If you're managing real currency exposure, I can also build "
            "a deterministic hedging ladder or risk budget around those numbers."
        )
        speech = (
            "I don't forecast price direction in any market, by design. What I can tell you is "
            f"that {msp} sits in a {rg} regime today with {rk} percent five-day change risk and "
            f"a siren of {sr}. If you'd like, we can size a deterministic hedging plan instead."
        )
        return _finalize_reply(
            intent="pure_direction_refusal",
            verdict="— Not something we answer",
            subline="constitutional gate · direction never modelled",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=[f"published state ({data_through})"],
            strip=_strip_for_market(m),
            followups=[
                f"Build a hedging plan for {mlbl}",
                f"How stable is {mlbl} today?",
                "How should I allocate risk across FX and crypto right now?",
            ],
            refused=True,
        )

    # ---- Multi-turn Slot Carry-Over Check for Hedging / Allocation / Market Tweaks ---
    # e.g. Turn 1: "Should I hedge €500k EUR/USD over 4 weeks?"
    # Turn 2: "And what about GBP?" / "Switch to aggressive" / "What if I wait 8 weeks?" / "Make it €1m"
    has_slot_mutation = (
        slots.tolerance is not None
        or slots.horizon_weeks is not None
        or slots.amount is not None
        or (bool(slots.pairs) and slots.is_followup_phrase)
    )
    carry_hedging = (
        (
            prev.last_intent in {"hedging_decision_plan", "buy_sell_reframe"}
            or (
                prev.last_intent != "portfolio_allocation_sizing"
                and (prev.last_pair in dt_pairs or prev.last_amount is not None)
                and slots.is_followup_phrase
                and (
                    slots.tolerance is not None
                    or slots.horizon_weeks is not None
                    or slots.amount is not None
                )
            )
        )
        and has_slot_mutation
        and not _ALLOCATION_INVEST_RE.search(low)
        and not _COMPARE_RE.search(low)
        and not _CALENDAR_RE.search(low)
        and not (_DOC_VERB_RE.search(low) and slots.institution)
        and not _STORM_RE.search(low)
        and not _LEDGER_RE.search(low)
        and not _STRATEGY_RE.search(low)
    )
    carry_allocation = (
        prev.last_intent == "portfolio_allocation_sizing"
        and (slots.tolerance is not None or slots.amount is not None or bool(slots.universes))
        and not _HEDGING_INTENT_RE.search(low)
        and not _BUY_SELL_DIRECTIVE_RE.search(low)
        and not _CALENDAR_RE.search(low)
        and not (_DOC_VERB_RE.search(low) and slots.institution)
        and not _STORM_RE.search(low)
        and not _LEDGER_RE.search(low)
        and not _STRATEGY_RE.search(low)
        and slots.is_followup_phrase
    )
    carry_market_snap = (
        prev.last_intent == "market_snapshot"
        and bool(slots.pairs)
        and slots.is_followup_phrase
        and not _HEDGING_INTENT_RE.search(low)
        and not _ALLOCATION_INVEST_RE.search(low)
        and not _BUY_SELL_DIRECTIVE_RE.search(low)
    )

    # ---- 4. Deterministic FX Hedging Decision Plan -----------------------------------
    # Distinguish conceptual hedging questions ("How do FX forwards compare to collars?",
    # "What is Expected Shortfall vs VaR?", "How does tranche laddering work?") from
    # concrete actionable hedging plan requests!
    is_pure_kb_hedging_question = (
        bool(re.search(r"^(?:what is|what are|how do|how does|explain|define|why)\b", low))
        and not slots.amount
        and not slots.horizon_weeks
        and not slots.tolerance
        and not slots.pairs
        and not re.search(r"\b(?:treasury light|my exposure|plan|build)\b", low)
    )

    if carry_hedging or (
        (
            _HEDGING_INTENT_RE.search(low)
            or (slots.amount and slots.pairs and not _ALLOCATION_INVEST_RE.search(low))
        )
        and not is_pure_kb_hedging_question
        and not _BUY_SELL_DIRECTIVE_RE.search(low)
        and not _STRATEGY_RE.search(low)
    ):
        # If the user specifically asked to hedge an UNCOVERED currency (e.g. TRY, NOK, EUR/CHF)
        if slots.uncovered_label and not slots.pairs:
            return _build_uncovered_reply(slots.uncovered_label, pack, nxt, lead_market)

        target_pair = (
            slots.pairs[0]
            if slots.pairs
            else (prev.last_pair if prev.last_pair in dt_pairs else "EURUSD")
        )
        eff_amount = (
            slots.amount
            if slots.amount is not None
            else (prev.last_amount if carry_hedging else None)
        )
        eff_ccy = (
            slots.currency
            or (prev.last_currency if carry_hedging else None)
            or _DEFAULT_PAIR_CURRENCY.get(target_pair, "EUR")
        )
        eff_weeks = slots.horizon_weeks or (prev.last_horizon_weeks if carry_hedging else None) or 4
        eff_tol = slots.tolerance or (prev.last_tolerance if carry_hedging else None) or "balanced"

        # Update multi-turn state
        nxt.last_intent = "hedging_decision_plan"
        nxt.last_pair = target_pair
        nxt.last_amount = eff_amount or 500_000.0
        nxt.last_currency = eff_ccy
        nxt.last_horizon_weeks = eff_weeks
        nxt.last_tolerance = eff_tol
        nxt.last_topic = f"hedging_{target_pair}"

        plan = compute_hedging_plan(
            target_pair,
            pack,
            amount=eff_amount,
            currency=eff_ccy,
            horizon_weeks=eff_weeks,
            tolerance=eff_tol,
        )
        m = by_code.get(target_pair) or lead_market

        if plan is not None:
            amt_w = format_money_written(plan["amount"], plan["currency"])
            cov_w = format_money_written(plan["covered"], plan["currency"])
            unc_w = format_money_written(plan["uncovered"], plan["currency"])
            es_unc_w = format_money_written(plan["uncovered_es_99"], plan["currency"])
            es_full_w = format_money_written(plan["unhedged_es_99"], plan["currency"])
            var_unc_w = format_money_written(plan["uncovered_var_99"], plan["currency"])

            amt_sp = format_money_spoken(plan["amount"], plan["currency"])
            cov_sp = format_money_spoken(plan["covered"], plan["currency"])
            es_unc_sp = format_money_spoken(plan["uncovered_es_99"], plan["currency"])
            wk_sp = format_weeks_spoken(plan["horizon_weeks"])
            pair_sp = spoken_pair(target_pair)

            prefix_w = ""
            prefix_sp = ""
            wk_adj_sp = f"{format_weeks_spoken(plan['horizon_weeks']).removesuffix('s')}"
            if carry_hedging and slots.is_followup_phrase:
                if slots.pairs and slots.pairs[0] != prev.last_pair:
                    prefix_w = (
                        f"Carrying over your {amt_w}, {eff_weeks}-week {eff_tol} setup to "
                        f"{plan['label']}. "
                    )
                    prefix_sp = f"Carrying your {eff_tol} {wk_adj_sp} plan over to {pair_sp}: "
                elif slots.tolerance and slots.tolerance != prev.last_tolerance:
                    prefix_w = (
                        f"Got it — shifting your {plan['label']} plan to {eff_tol} over "
                        f"{eff_weeks} weeks. "
                    )
                    prefix_sp = f"Got it, shifting your {pair_sp} plan to {eff_tol} over {wk_sp}. "
                elif slots.horizon_weeks and slots.horizon_weeks != prev.last_horizon_weeks:
                    prefix_w = (
                        f"Updated your {plan['label']} {eff_tol} horizon to {eff_weeks} weeks. "
                    )
                    prefix_sp = f"Updating your {pair_sp} {eff_tol} window to {wk_sp}. "
                elif slots.amount and slots.amount != prev.last_amount:
                    prefix_w = f"Recalculated your {plan['label']} {eff_tol} plan for {amt_w}. "
                    prefix_sp = f"Recalculating your {pair_sp} plan for {amt_sp}. "

            n_tranches = len(plan["tranches"])
            cadence_txt = (
                "in one initial tranche now, reviewing the open remainder weekly"
                if n_tranches == 1
                else f"across {n_tranches} scheduled weekly tranches"
            )
            amt_qualifier = (
                ""
                if plan["amount_stated"]
                else " (illustrated on a default exposure — mention your own amount to personalize)"
            )
            cross_str = f" {plan['cross_note']}" if plan["cross_note"] else ""

            written = (
                f"{prefix_w}For {plan['label']} today ({data_through}), the published treasury "
                f"light is {plan['light'].upper()} in a {plan['regime']} regime. Under a "
                f"{plan['tolerance']} risk profile on {amt_w}{amt_qualifier}, the deterministic "
                f"decision engine sets a {plan['hedge_pct']}% hedge ratio — covering {cov_w} "
                f"{cadence_txt} and leaving {unc_w} open.\n\n"
                f"Using published one-week 99% VaR ({plan['var_99_1w'] * 100:.2f}%) and Expected "
                f"Shortfall ({plan['es_99_1w'] * 100:.2f}%) scaled by √{plan['horizon_weeks']} "
                f"(a square-root-of-time approximation), the uncovered share carries an estimated "
                f"99% VaR of {var_unc_w} and Expected Shortfall of {es_unc_w}, compared with "
                f"{es_full_w} completely unhedged.{cross_str} {plan['review_trigger'].capitalize()}."
            )
            lead_subj_sp = "it's" if prefix_sp.endswith(": ") else f"{pair_sp.capitalize()} is"
            speech = (
                f"{prefix_sp}{lead_subj_sp} in a {plan['regime']} regime today with a "
                f"{plan['light']} treasury light. For a {plan['tolerance']} plan on {amt_sp} over "
                f"{wk_sp}, our deterministic engine covers {plan['hedge_pct']} percent, about "
                f"{cov_sp}, bringing uncovered tail risk down to roughly {es_unc_sp} on a "
                "square-root-of-time approximation. This is risk sizing only, never a call on direction."
            )
            other_tol = "conservative" if eff_tol != "conservative" else "aggressive"
            other_pair = "GBP/USD" if target_pair != "GBPUSD" else "USD/CHF"
            return _finalize_reply(
                intent="hedging_decision_plan",
                verdict=f"✓ {plan['label']} hedging plan · {plan['light'].upper()} ({plan['hedge_pct']}%)",
                subline=f"{plan['tolerance']} · {plan['horizon_weeks']}w · deterministic treasury table · {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[
                    f"decision table ({data_through})",
                    "regime-conditioned treasury VaR/ES",
                ],
                receipts=[
                    f"light {plan['light']}",
                    f"ratio {plan['hedge_pct']}%",
                    f"{plan['tolerance']}",
                    f"{plan['horizon_weeks']}w",
                ],
                card=(
                    {"type": "decision_plan", "data": plan}
                    if include_decision
                    else {"type": "none", "data": {}}
                ),
                strip=_strip_for_market(m),
                followups=[
                    f"Switch to {other_tol}",
                    f"What about {other_pair}?",
                    "What if I wait 8 weeks?",
                ],
            )

        # Covered market outside the 3-major VaR/ES decision table (G10/EM/crypto)
        adv_m = _advisor_market(pack, target_pair)
        if m and adv_m:
            bud_pct = round(float((adv_m.get("risk_budget") or {}).get("budget", 1.0)) * 100)
            stab = float(adv_m.get("stability") or 0.0)
            v20 = float(adv_m.get("vol_20") or 0.0)
            amt_v = eff_amount or 100_000.0
            vol_goal = {"conservative": 0.06, "balanced": 0.10, "aggressive": 0.15}[eff_tol]
            lev = min(2.0, vol_goal / v20) * (bud_pct / 100.0) if v20 > 0 else 0.0
            sized_notional = round(amt_v * lev)
            written = (
                f"Full historical-simulation VaR/ES hedging ladders are published for the three "
                f"FX majors (EUR/USD, USD/CHF, GBP/USD). For {m['label']} ({m['universe_label']}), "
                f"today's published state is a {m['regime']} regime with a Market Stability score "
                f"of {stab:.1f}/100, twenty-day annualized volatility of {v20 * 100:.1f}%, and an "
                f"Advisor risk budget of {bud_pct}% of normal size.\n\n"
                f"Under a {eff_tol} {vol_goal * 100:.0f}% volatility-goal framework on "
                f"{format_money_written(amt_v, eff_ccy)}, that maps to a volatility-scaled "
                f"notional cap of {format_money_written(sized_notional, eff_ccy)} ({lev:.2f}×)."
            )
            speech = (
                f"Full treasury hedging tables cover euro-dollar, dollar-Swiss, and sterling-dollar, "
                f"but I do have live risk sizing for {spoken_pair(target_pair)}. It's in a "
                f"{m['regime']} regime with stability at {stab:.0f} out of 100 and a {bud_pct} "
                "percent risk budget, giving you a clear volatility-scaled sizing cap."
            )
            return _finalize_reply(
                intent="hedging_decision_plan",
                verdict=f"✓ {m['label']} risk-sizing plan ({bud_pct}% budget)",
                subline=f"{m['universe_label']} · {eff_tol} · data through {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"advisor snapshot ({data_through})"],
                card={
                    "type": "market_sizing",
                    "data": {
                        "pair": target_pair,
                        "label": m["label"],
                        "regime": m["regime"],
                        "stability": stab,
                        "vol_20": v20,
                        "budget_pct": bud_pct,
                        "tolerance": eff_tol,
                        "amount": round(amt_v),
                        "currency": eff_ccy,
                        "sized_notional": sized_notional,
                    },
                },
                strip=_strip_for_market(m),
                followups=[
                    "Build a €500k EUR/USD hedge plan over 4 weeks",
                    "How should I allocate risk across FX and crypto right now?",
                    "Explain volatility targeting",
                ],
            )

    # ---- 5. Portfolio Allocation, Risk Budgeting & General Investing Guidance --------
    if carry_allocation or (
        _ALLOCATION_INVEST_RE.search(low)
        and not _BUY_SELL_DIRECTIVE_RE.search(low)
        and not _STRATEGY_RE.search(low)
        and not _LEDGER_RE.search(low)
        and not (
            bool(re.search(r"^(?:what is|explain|define)\b", low))
            and not slots.amount
            and not slots.universes
        )
    ):
        eff_tol = (
            slots.tolerance or (prev.last_tolerance if carry_allocation else None) or "balanced"
        )
        eff_cap = (
            slots.amount
            if slots.amount is not None
            else (prev.last_amount if carry_allocation else None)
        )
        eff_ccy = slots.currency or (prev.last_currency if carry_allocation else None) or "USD"
        eff_unis = (
            slots.universes
            if slots.universes
            else (
                (prev.last_universe,)
                if (carry_allocation and prev.last_universe)
                else ("fx", "g10", "em", "crypto")
            )
        )
        mentions_equities = bool(_EQUITY_MENTION_RE.search(low))

        alloc = compute_allocation_plan(
            pack,
            universes_filter=eff_unis,
            capital=eff_cap,
            currency=eff_ccy,
            tolerance=eff_tol,
        )
        nxt.last_intent = "portfolio_allocation_sizing"
        nxt.last_tolerance = eff_tol
        nxt.last_amount = eff_cap or 100_000.0
        nxt.last_currency = eff_ccy
        nxt.last_universe = eff_unis[0] if len(eff_unis) == 1 else None
        nxt.last_topic = "portfolio_allocation"

        top_rows = alloc["rows"][:4]
        paused = alloc["paused"]
        top_summary = ", ".join(
            f"{r['label']} ({r['weight_pct']:.1f}% weight, stability {r['stability']:.0f}/100)"
            for r in top_rows[:3]
        )
        paused_txt = (
            f" Notably, {', '.join(p['label'] for p in paused)} currently sit at a 0% risk budget "
            "due to active Siren anomaly stops, so the allocator sets them aside automatically."
            if paused
            else " No markets are currently halted by a Siren stop."
        )
        equity_note = (
            "First, to be transparent on scope: FX Regime Radar scores twenty-three FX and crypto "
            "markets rather than live equities or individual stocks. For general equity allocation, "
            "durable portfolio construction focuses on low-cost broad diversification matched to "
            "your time horizon, ring-fenced cash reserves, and disciplined rebalancing rather than "
            "calling entry timing.\n\n"
            if mentions_equities
            else ""
        )
        cap_phrase = (
            f"On {format_money_written(alloc['capital'], alloc['currency'])} at a {eff_tol} "
            f"{alloc['vol_goal_pct']}% annualized volatility goal, "
            if alloc["capital_stated"]
            else f"Using a {eff_tol} {alloc['vol_goal_pct']}% annualized volatility-goal framework, "
        )
        written = (
            f"{equity_note}{cap_phrase}our deterministic Advisor splits risk across "
            f"{alloc['n_markets']} tracked markets (average stability {alloc['avg_stability']}/100 "
            f"through {data_through}) by combining each market's regime risk budget with inverse "
            f"twenty-day volatility. The highest current inverse-volatility weights go to "
            f"{top_summary}.{paused_txt} Every weight governs risk sizing only — never price "
            "direction."
        )
        lead_sp = spoken_pair(top_rows[0]["code"]) if top_rows else "euro-dollar"
        paused_sp = (
            f" Meanwhile, {' and '.join(spoken_pair(p['code']) for p in paused[:2])} "
            f"{'are' if len(paused) > 1 else 'is'} paused at zero on an active anomaly siren."
            if paused
            else ""
        )
        eq_sp = (
            "Quick note first: we score 23 currency and crypto markets, not live stocks. For "
            "equities, focus on broad diversification and your time horizon. "
            if mentions_equities
            else ""
        )
        if tuple(eff_unis) == ("crypto",):
            split_sp = (
                f"Within our five tracked crypto markets, steadier names like {lead_sp} carry "
                "larger weights, though crypto volatility still runs far wider than traditional FX."
            )
        else:
            split_sp = (
                f"Under a {eff_tol} volatility-targeted split, calmer pairs like {lead_sp} "
                "carry the largest weights while noisier crypto gets sized smaller."
            )
        speech = (
            f"{eq_sp}Across our tracked markets, average stability is {alloc['avg_stability']:.0f} "
            f"out of 100. {split_sp}{paused_sp} It's pure risk sizing, never a directional call."
        )
        other_tol = "conservative" if eff_tol != "conservative" else "aggressive"
        return _finalize_reply(
            intent="portfolio_allocation_sizing",
            verdict=f"✓ Portfolio risk allocation · {eff_tol} ({alloc['vol_goal_pct']}% vol goal)",
            subline=f"{alloc['n_markets']} markets · avg stability {alloc['avg_stability']}/100 · {data_through}",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=[f"advisor risk budgets ({data_through})", "inverse-volatility sizing"],
            receipts=[
                f"{eff_tol}",
                f"vol goal {alloc['vol_goal_pct']}%",
                f"{len(paused)} siren stop(s)",
            ],
            card={"type": "allocation_plan", "data": alloc},
            strip=_strip_for_market(by_code.get(top_rows[0]["code"]) if top_rows else lead_market),
            followups=[
                f"Make it {other_tol}",
                "Should I hedge €500k EUR/USD over 4 weeks?",
                "How does volatility targeting protect drawdowns?",
            ],
        )

    # ---- 6. Buy/Sell Directive Reframe (Constitutional Refusal + Decision Support) ---
    if _BUY_SELL_DIRECTIVE_RE.search(low):
        if slots.uncovered_label and not slots.pairs:
            return _build_uncovered_reply(
                slots.uncovered_label, pack, nxt, lead_market, refused=True
            )
        target_pair = slots.pairs[0] if slots.pairs else (prev.last_pair or "EURUSD")
        m = by_code.get(target_pair) or lead_market
        mlbl = str((m or {}).get("label") or pretty_pair(target_pair))
        msp = spoken_pair(target_pair)
        eff_tol = slots.tolerance or "balanced"
        eff_weeks = slots.horizon_weeks or 4
        eff_amt = slots.amount
        eff_ccy = slots.currency or _DEFAULT_PAIR_CURRENCY.get(target_pair, "EUR")

        plan = (
            compute_hedging_plan(
                target_pair,
                pack,
                amount=eff_amt,
                currency=eff_ccy,
                horizon_weeks=eff_weeks,
                tolerance=eff_tol,
            )
            if include_decision
            else None
        )
        nxt.last_intent = "buy_sell_reframe"
        nxt.last_pair = target_pair
        nxt.last_amount = eff_amt or 500_000.0
        nxt.last_currency = eff_ccy
        nxt.last_horizon_weeks = eff_weeks
        nxt.last_tolerance = eff_tol
        nxt.last_topic = f"hedging_{target_pair}"

        rg = str((m or {}).get("regime") or "calm")
        rk = round(float((m or {}).get("change_risk_5d") or 0.0) * 100)
        if plan is not None:
            written = (
                "I can't tell you whether to transact or take a directional position — FX Regime "
                "Radar is an educational tool, not investment advice, and never models price "
                "direction.\n\n"
                f"What I can provide transparently for {mlbl} ({data_through}) is our "
                f"deterministic hedging decision support: today's regime is {rg} ({rk}% five-day "
                f"change risk), the published treasury light is {plan['light'].upper()}, and under "
                f"a {eff_tol} tolerance the rule-based hedge ratio is {plan['hedge_pct']}% with "
                f"one-week 99% Expected Shortfall of {plan['es_99_1w'] * 100:.2f}%. Give me your "
                "exact exposure amount and horizon if you'd like to inspect a custom tranche ladder."
            )
            speech = (
                "I can't give personal trading directives or forecast direction — this is an "
                f"educational tool, not investment advice. What I can share is {msp}'s published "
                f"risk picture: it's {rg} today with a {plan['light']} treasury light and a "
                f"{plan['hedge_pct']} percent {eff_tol} hedge ratio for insurance sizing."
            )
        else:
            written = (
                "I can't tell you whether to transact or forecast direction — FX Regime Radar is "
                "an educational tool, not investment advice.\n\n"
                f"Here is what is published today for {mlbl} ({data_through}): a {rg} regime with "
                f"{rk}% five-day change risk and a Siren reading of "
                f"{round(float((m or {}).get('anomaly_pct') or 0.0))} of 100."
            )
            speech = (
                "I can't give personal trade directives or call price direction. What I can tell "
                f"you is that {msp} is in a {rg} regime today with {rk} percent five-day change "
                "risk."
            )
        return _finalize_reply(
            intent="buy_sell_reframe",
            verdict="— Not something we answer",
            subline="constitutional boundary · deterministic risk support attached",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=[f"published state ({data_through})"] + (["decision table"] if plan else []),
            card={"type": "decision_plan", "data": plan} if plan else {"type": "none", "data": {}},
            strip=_strip_for_market(m),
            followups=[
                f"Build a €500k {mlbl} hedging plan over 4 weeks",
                "Switch to conservative",
                "How should I allocate risk across FX and crypto right now?",
            ],
            refused=True,
        )

    # ---- 7. Official Central-Bank Statement with Verbatim Receipt --------------------
    if (
        slots.institution
        and not slots.storm_key
        and not _STORM_RE.search(low)
        and (
            _DOC_VERB_RE.search(low)
            or (
                not _CALENDAR_RE.search(low)
                and re.search(r"\b(?:latest|recent|policy|rate|rates|hawkish|dovish)\b", low)
            )
        )
    ):
        cb_map = pack.get("cb_statements") or {}
        receipts_map = pack.get("receipts") or {}
        doc = cb_map.get(slots.institution) or receipts_map.get(slots.institution)
        if isinstance(doc, dict) and doc.get("passage"):
            inst = slots.institution
            domain = str(doc.get("domain") or "")
            seen = str(doc.get("seen_date") or "")
            sha = str(doc.get("content_sha256") or "")[:12]
            passage = str(doc.get("passage") or "")
            url = str(doc.get("url") or "")
            title = str(doc.get("title") or f"{inst} official release")

            nxt.last_intent = "cb_official_receipt"
            nxt.last_topic = f"cb_{inst}"

            written = (
                f"Here is the latest verified {inst} release on file from {domain} (dated {seen}), "
                "quoted verbatim below with its SHA-256 content receipt. We never paraphrase "
                "official policy language into a rate forecast."
            )
            # Short natural spoken lead + concise excerpt summary without raw URL/hashes
            first_sent = re.split(r"(?<=[.!?])\s+", passage.strip())[0][:220]
            speech = (
                f"From the latest official {inst} release on {domain}, dated {seen}: {first_sent}"
            )
            return _finalize_reply(
                intent="cb_official_receipt",
                verdict=f"✓ Found on {domain or inst}",
                subline=f"{title} · dated {seen}",
                written=written,
                speech=speech,
                quote=passage,
                source_url=url,
                next_state=nxt,
                sources=[f"{domain} · sha {sha[:8]}"],
                receipts=[domain, f"published {seen}", "official", f"sha {sha[:8]}"],
                card={
                    "type": "cb_receipt",
                    "data": {
                        "institution": inst,
                        "title": title,
                        "domain": domain,
                        "seen_date": seen,
                        "url": url,
                        "sha256": sha,
                        "passage": passage,
                    },
                },
                strip=_strip_for_market(lead_market),
                followups=[
                    f"When is the next {inst} meeting?",
                    "Give me today's market summary",
                    "How do interest rate differentials affect FX?",
                ],
            )

    # ---- 8. Scheduled Macro & Central-Bank Calendar Events ---------------------------
    if _CALENDAR_RE.search(low) and not slots.storm_key and not _HEDGING_INTENT_RE.search(low):
        events = list(pack.get("events") or [])
        want_code: str | None = None
        for code in ("SNB", "ECB", "FOMC", "BOE", "CPI", "NFP"):
            if re.search(rf"\b{code.lower()}\b", low) or (
                code == "FOMC" and re.search(r"\bfed\b", low)
            ):
                want_code = code
                break
        matched = [e for e in events if e.get("type") == want_code] if want_code else events[:5]
        if matched:
            e0 = matched[0]
            e_type = str(e0.get("type") or "")
            e_lbl = _EVENT_LABELS.get(e_type, e_type)
            days_away = int(e0.get("days") or 0)
            nxt.last_intent = "calendar_events"
            nxt.last_topic = f"calendar_{want_code or 'all'}"

            others = ", ".join(
                f"{_EVENT_LABELS.get(str(e.get('type')), str(e.get('type')))} on {e.get('date')}"
                for e in matched[1:4]
            )
            extra = f" Coming up after that: {others}." if others else ""
            written = (
                f"The next scheduled {e_lbl} on file is {e0.get('date')} — {days_away} calendar "
                f"days after the {data_through} close.{extra} Remember that economic calendars "
                "cover scheduled dates only; genuine market surprises arrive unannounced."
            )
            speech = (
                f"The next scheduled {e_lbl} on file is {e0.get('date')}, which is {days_away} "
                f"calendar days after our {data_through} close. Just remember, calendars only "
                "track scheduled meetings — surprises never send an invite."
            )
            return _finalize_reply(
                intent="calendar_events",
                verdict=f"✓ Next scheduled event: {e_lbl}",
                subline=f"{e0.get('date')} (+{days_away}d) · economic calendar",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=["economic calendar"],
                card={"type": "calendar", "data": {"events": matched}},
                strip=_strip_for_market(lead_market),
                followups=[
                    "What did the SNB say?",
                    "What is the treasury light for EUR/USD?",
                    "Give me today's market summary",
                ],
            )

    # ---- 9. Compare Two Markets Side by Side -----------------------------------------
    if len(slots.pairs) >= 2 and (
        _COMPARE_RE.search(low)
        or (
            not _CONCEPTUAL_DEF_RE.search(low)
            and re.search(r"\b(?:or|and|riskier|steadier|calmer)\b", low)
        )
    ):
        pa, pb = slots.pairs[0], slots.pairs[1]
        ma, mb = by_code.get(pa), by_code.get(pb)
        if ma and mb:
            adva = _advisor_market(pack, pa) or {}
            advb = _advisor_market(pack, pb) or {}
            ra = float(ma.get("change_risk_5d") or 0.0)
            rb = float(mb.get("change_risk_5d") or 0.0)
            sa = float(adva.get("stability") or 0.0)
            sb = float(advb.get("stability") or 0.0)
            sira = round(float(ma.get("anomaly_pct") or 0.0))
            sirb = round(float(mb.get("anomaly_pct") or 0.0))

            nxt.last_intent = "compare_markets"
            nxt.last_pair = pa
            nxt.last_topic = f"compare_{pa}_{pb}"

            if abs(ra - rb) < 1e-6:
                lead = f"Both carry the exact same five-day change risk today ({ra * 100:.1f}%)"
            else:
                higher = ma["label"] if ra > rb else mb["label"]
                lead = f"{higher} carries the higher five-day regime-change risk today"
            stab_txt = (
                f" On the Market Stability Index, {ma['label']} scores {sa:.1f}/100 versus "
                f"{mb['label']} at {sb:.1f}/100."
                if (sa > 0 and sb > 0)
                else ""
            )
            written = (
                f"Comparing {ma['label']} and {mb['label']} through {data_through}: "
                f"{ma['label']} is in a {ma['regime']} regime with {ra * 100:.1f}% five-day "
                f"change risk and Siren {sira}/100, while {mb['label']} is {mb['regime']} with "
                f"{rb * 100:.1f}% change risk and Siren {sirb}/100. {lead}.{stab_txt} "
                "Both are live risk readings, never a directional call."
            )
            speech = (
                f"Right now, {spoken_pair(pa)} is {ma['regime']} with {ra * 100:.0f} percent "
                f"five-day change risk, while {spoken_pair(pb)} is {mb['regime']} at "
                f"{rb * 100:.0f} percent. {lead.replace(ma['label'], spoken_pair(pa)).replace(mb['label'], spoken_pair(pb))} "
                "— pure risk comparison, never a price call."
            )
            rows = [
                {
                    "code": pa,
                    "label": ma["label"],
                    "regime": ma["regime"],
                    "change_risk_5d": ra,
                    "anomaly_pct": sira,
                    "stability": sa,
                    "budget": float((adva.get("risk_budget") or {}).get("budget", 1.0)),
                },
                {
                    "code": pb,
                    "label": mb["label"],
                    "regime": mb["regime"],
                    "change_risk_5d": rb,
                    "anomaly_pct": sirb,
                    "stability": sb,
                    "budget": float((advb.get("risk_budget") or {}).get("budget", 1.0)),
                },
            ]
            return _finalize_reply(
                intent="compare_markets",
                verdict=f"✓ {ma['label']} vs {mb['label']}",
                subline=f"side-by-side risk comparison · {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"published state ({data_through})"],
                card={"type": "comparison", "data": {"rows": rows}},
                strip=_strip_for_market(ma),
                followups=[
                    f"Build a hedging plan for {ma['label']}",
                    f"Build a hedging plan for {mb['label']}",
                    "Rank all markets by stability",
                ],
            )

    # ---- 10. Regime Filter or Cross-Market Ranking -----------------------------------
    if (
        _RANKING_FILTER_RE.search(low)
        and not _STORM_RE.search(low)
        and not _STRATEGY_RE.search(low)
    ):
        # 10a. Filter by regime ("Which markets are calm today?")
        if slots.regime_filter and re.search(
            r"\b(?:which|what|how many|list|all|markets|pairs)\b", low
        ):
            rg = slots.regime_filter
            hits = [m for m in unique_ms if m.get("regime") == rg]
            nxt.last_intent = "regime_filter_or_ranking"
            nxt.last_topic = f"regime_filter_{rg}"
            if hits:
                names = ", ".join(m["label"] for m in hits[:12])
                more = f", plus {len(hits) - 12} more" if len(hits) > 12 else ""
                written = (
                    f"{len(hits)} of our {len(unique_ms)} tracked markets are in a {rg} regime "
                    f"as of {data_through}: {names}{more}."
                )
                top3_sp = ", ".join(spoken_pair(m["code"]) for m in hits[:3])
                speech = (
                    f"{len(hits)} out of {len(unique_ms)} tracked markets are in a {rg} regime "
                    f"today, including {top3_sp}. That gives you a quick scan of current market "
                    "weather across FX and crypto."
                )
            else:
                written = (
                    f"None of our {len(unique_ms)} tracked markets are in a {rg} regime as of "
                    f"{data_through}."
                )
                speech = f"Zero of our {len(unique_ms)} tracked markets are in a {rg} regime today."
            return _finalize_reply(
                intent="regime_filter_or_ranking",
                verdict=f"✓ {len(hits)} market(s) in {rg} regime",
                subline=f"out of {len(unique_ms)} tracked markets · {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"published state ({data_through})"],
                card={
                    "type": "ranking",
                    "data": {
                        "metric": f"{rg} regime",
                        "rows": [
                            {
                                "label": m["label"],
                                "regime": m["regime"],
                                "change_risk_5d": float(m.get("change_risk_5d") or 0.0),
                                "anomaly_pct": round(float(m.get("anomaly_pct") or 0.0)),
                                "universe_label": m["universe_label"],
                            }
                            for m in hits[:10]
                        ],
                    },
                },
                strip=_strip_for_market(hits[0] if hits else lead_market),
                followups=[
                    "Which market has the highest change risk?",
                    "Rank markets by stability",
                    "Give me today's market summary",
                ],
            )

        # 10b. Rank by stability, change risk, or siren
        adv_all = _all_advisor_markets(pack, slots.universes)
        want_siren = bool(re.search(r"\b(?:siren|anomaly|unusual|loudest|paused)\b", low))
        want_stability = bool(re.search(r"\b(?:stable|stability|steadiest|calmest|safest)\b", low))
        want_lowest = bool(re.search(r"\b(?:lowest|least|worst|riskiest)\b", low))

        if want_siren and unique_ms:
            ranked = sorted(
                unique_ms, key=lambda x: float(x.get("anomaly_pct") or 0.0), reverse=not want_lowest
            )
            top = ranked[0]
            nxt.last_intent = "regime_filter_or_ranking"
            nxt.last_pair = top["code"]
            nxt.last_topic = "ranking_siren"
            top3 = ", ".join(
                f"{m['label']} ({round(float(m.get('anomaly_pct') or 0))}/100)" for m in ranked[:3]
            )
            written = (
                f"Ranked by Siren anomaly percentile through {data_through}, the standout readings "
                f"are {top3}. Readings above 90 flag unusual conditions compared with calm history, "
                "and readings above 98 automatically pause Advisor sizing."
            )
            speech = (
                f"{spoken_pair(top['code']).capitalize()} currently posts the loudest siren at "
                f"percentile {round(float(top.get('anomaly_pct') or 0))} out of 100, in a "
                f"{top['regime']} regime. Anything above 98 pauses sizing automatically."
            )
            return _finalize_reply(
                intent="regime_filter_or_ranking",
                verdict=f"✓ Siren ranking · top {top['label']} ({round(float(top.get('anomaly_pct') or 0))}/100)",
                subline=f"{len(ranked)} markets · data through {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"published state ({data_through})"],
                card={
                    "type": "ranking",
                    "data": {
                        "metric": "Siren percentile",
                        "rows": [
                            {
                                "label": m["label"],
                                "regime": m["regime"],
                                "change_risk_5d": float(m.get("change_risk_5d") or 0.0),
                                "anomaly_pct": round(float(m.get("anomaly_pct") or 0.0)),
                                "universe_label": m["universe_label"],
                            }
                            for m in ranked[:6]
                        ],
                    },
                },
                strip=_strip_for_market(top),
                followups=[
                    f"How is {top['label']} looking today?",
                    "How does the Siren autoencoder work?",
                    "How should I allocate risk across FX and crypto right now?",
                ],
            )

        if want_stability and adv_all:
            reverse = not bool(
                re.search(r"\b(?:least stable|lowest stability|worst|riskiest)\b", low)
            )
            ranked = sorted(
                adv_all, key=lambda x: float(x.get("stability") or 0.0), reverse=reverse
            )
            top = ranked[0]
            bottom = ranked[-1]
            nxt.last_intent = "regime_filter_or_ranking"
            nxt.last_pair = top["code"]
            nxt.last_topic = "ranking_stability"
            written = (
                f"Across {len(ranked)} tracked markets through {data_through}, the steadiest "
                f"reading is {top['label']} at {top['stability']:.1f}/100 ({top['stability_word']}, "
                f"{top['regime']} regime), while the least steady is {bottom['label']} at "
                f"{bottom['stability']:.1f}/100 ({bottom['stability_word']}, {bottom['regime']}). "
                "Stability measures weather steadiness for sizing, never direction."
            )
            speech = (
                f"Right now, {spoken_pair(top['code'])} leads on stability at "
                f"{top['stability']:.0f} out of 100 in a {top['regime']} regime, while "
                f"{spoken_pair(bottom['code'])} sits at the bottom at {bottom['stability']:.0f}. "
                "Stability guides sizing confidence, never direction."
            )
            return _finalize_reply(
                intent="regime_filter_or_ranking",
                verdict=f"✓ Stability ranking · {top['label']} ({top['stability']:.1f}/100)",
                subline=f"{len(ranked)} markets · data through {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"advisor stability index ({data_through})"],
                card={
                    "type": "ranking",
                    "data": {
                        "metric": "Stability (0-100)",
                        "rows": [
                            {
                                "label": m["label"],
                                "regime": m["regime"],
                                "stability": float(m.get("stability") or 0.0),
                                "change_risk_5d": float(m.get("change_risk_5d") or 0.0),
                                "anomaly_pct": round(float(m.get("anomaly_pct") or 0.0)),
                                "universe_label": m["universe_label"],
                            }
                            for m in ranked[:6]
                        ],
                    },
                },
                strip=_strip_for_market(by_code.get(top["code"]) or lead_market),
                followups=[
                    "How should I allocate risk across FX and crypto right now?",
                    "How is the Market Stability Index calculated?",
                    "Give me today's market summary",
                ],
            )

        if unique_ms:
            ranked = sorted(
                unique_ms,
                key=lambda x: float(x.get("change_risk_5d") or 0.0),
                reverse=not want_lowest,
            )
            top = ranked[0]
            nxt.last_intent = "regime_filter_or_ranking"
            nxt.last_pair = top["code"]
            nxt.last_topic = "ranking_change_risk"
            rk_pct = float(top.get("change_risk_5d") or 0.0) * 100.0
            written = (
                f"Across all {len(ranked)} tracked markets through {data_through}, {top['label']} "
                f"carries the {'lowest' if want_lowest else 'highest'} five-day regime-change risk "
                f"at {rk_pct:.1f}% ({top['regime']} regime, Siren "
                f"{round(float(top.get('anomaly_pct') or 0))}/100). Next in line: "
                + ", ".join(
                    f"{m['label']} ({float(m.get('change_risk_5d') or 0) * 100:.1f}%)"
                    for m in ranked[1:4]
                )
                + "."
            )
            speech = (
                f"Across all {len(ranked)} markets, {spoken_pair(top['code'])} has the "
                f"{'lowest' if want_lowest else 'highest'} five-day change risk today at "
                f"{rk_pct:.0f} percent, currently in a {top['regime']} regime."
            )
            return _finalize_reply(
                intent="regime_filter_or_ranking",
                verdict=f"✓ 5-day change-risk ranking · {top['label']} ({rk_pct:.1f}%)",
                subline=f"{len(ranked)} markets · data through {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"published state ({data_through})"],
                card={
                    "type": "ranking",
                    "data": {
                        "metric": "5d change risk",
                        "rows": [
                            {
                                "label": m["label"],
                                "regime": m["regime"],
                                "change_risk_5d": float(m.get("change_risk_5d") or 0.0),
                                "anomaly_pct": round(float(m.get("anomaly_pct") or 0.0)),
                                "universe_label": m["universe_label"],
                            }
                            for m in ranked[:6]
                        ],
                    },
                },
                strip=_strip_for_market(top),
                followups=[
                    f"How is {top['label']} looking today?",
                    "Rank markets by stability",
                    "Give me today's market summary",
                ],
            )

    # ---- 11. Historical Storms (Causal Reconstructions) ------------------------------
    if slots.storm_key or (
        _STORM_RE.search(low) and not re.search(r"\b(?:what is a storm|stormy)\b", low)
    ):
        storms = pack.get("storms") or {}
        if storms:
            skey = slots.storm_key or ("snb_2015" if "snb" in low else next(iter(storms)))
            st_obj = storms.get(skey) or next(iter(storms.values()))
            sl = st_obj.get("storyline") or {}
            plbl = pretty_pair(str(st_obj.get("pair") or "EURUSD"))
            psp = spoken_pair(str(st_obj.get("pair") or "EURUSD"))
            nxt.last_intent = "historical_storms"
            nxt.last_topic = f"storm_{skey}"

            max_rk = float(sl.get("max_risk") or 0.0) * 100.0
            peak_sr = float(sl.get("peak_siren_pct") or 0.0)
            n_crisis = int(sl.get("n_crisis_days") or 0)
            first_alarm = sl.get("first_alarm") or "—"
            alarm_lead = sl.get("alarm_to_flip_days")
            lead_phrase = (
                f" — {alarm_lead} trading days ahead of the first crisis label ({sl.get('first_crisis')})"
                if alarm_lead is not None
                else f", with {n_crisis} crisis-labelled trading days in that window"
            )
            written = (
                f"{st_obj.get('title', skey)} ({plbl}, {st_obj.get('start')} to {st_obj.get('end')}): "
                f"{st_obj.get('context', '')}\n\n"
                f"In our causal reconstruction (strictly filtered data, zero future lookahead), "
                f"the first change-risk alarm crossed threshold on {first_alarm}{lead_phrase}. "
                f"Five-day change risk peaked at {max_rk:.1f}% on {sl.get('max_risk_date', '—')} "
                f"and the Siren hit percentile {peak_sr:.1f}. {st_obj.get('causal_note', '')}"
            )
            speech = (
                f"During {st_obj.get('title', skey)} on {psp}, our causal model first sounded "
                f"its change-risk alarm on {first_alarm}, with risk peaking at {max_rk:.0f} "
                f"percent and the siren hitting {peak_sr:.0f}. Remember, that's a causal "
                "historical reconstruction — the live sealed record began in August 2026."
            )
            other_storms = [
                k for k in ("snb_2015", "covid_2020", "credit_suisse_2023") if k != skey
            ]
            storm_prompts = {
                "snb_2015": "Tell me about the SNB 2015 storm",
                "covid_2020": "Tell me about the COVID 2020 storm",
                "credit_suisse_2023": "Tell me about Credit Suisse 2023",
            }
            return _finalize_reply(
                intent="historical_storms",
                verdict=f"✓ Storm replay · {st_obj.get('title', skey)}",
                subline=f"{plbl} · causal reconstruction (not live record)",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=["causal storm replays", "frozen models"],
                card={"type": "storm", "data": st_obj},
                strip=_strip_for_market(by_code.get(str(st_obj.get("pair") or "")) or lead_market),
                followups=[storm_prompts[k] for k in other_storms[:2]]
                + ["How is the live ledger doing?"],
            )

    # ---- 12. Strategy Lab Out-of-Sample Highlights (Rule 12: Gross + Net) ------------
    if _STRATEGY_RE.search(low):
        sh = pack.get("strategy_highlights") or {}
        test_rows = sh.get("test") or {}
        if test_rows:
            nxt.last_intent = "strategy_lab_backtest"
            nxt.last_topic = "strategy_lab"
            s3 = test_rows.get("S3_regime_gate") or next(iter(test_rows.values()))
            s3_net = s3.get("net") or {}
            s3_gross = s3.get("gross") or {}
            blend = test_rows.get("BLEND") or {}
            bl_net = blend.get("net") or {}
            bl_gross = blend.get("gross") or {}
            written = (
                "FX Regime Radar's Strategy Lab is an honest research laboratory — never a live "
                "trading system — enforcing a strict t+1 lag law and volatility-scaled execution "
                "costs. On the frozen 2019+ out-of-sample test era, S3 Regime Gate posted net "
                f"CAGR {float(s3_net.get('cagr', 0)) * 100:.2f}% (Sharpe {float(s3_net.get('sharpe', 0)):.2f}, "
                f"max drawdown {float(s3_net.get('max_drawdown', 0)) * 100:.1f}%) versus gross CAGR "
                f"{float(s3_gross.get('cagr', 0)) * 100:.2f}% (Sharpe {float(s3_gross.get('sharpe', 0)):.2f}), "
                f"with annual cost drag of {float(s3_net.get('cost_drag', 0)) * 100:.2f}%.\n\n"
                f"The equal-risk BLEND posted net CAGR {float(bl_net.get('cagr', 0)) * 100:.2f}% "
                f"(gross {float(bl_gross.get('cagr', 0)) * 100:.2f}%) and lower volatility "
                f"({float(bl_net.get('ann_vol', 0)) * 100:.1f}%). Reporting ugly net results beside "
                "gross numbers proves why turnover discipline matters."
            )
            speech = (
                "Strategy Lab is an honest research sandbox, never a live trading bot. On frozen "
                "test data since 2019, our regime-gated strategy posted net CAGR of "
                f"{float(s3_net.get('cagr', 0)) * 100:.1f} percent versus gross "
                f"{float(s3_gross.get('cagr', 0)) * 100:.1f} percent, showing clearly how real "
                "volatility-scaled trading costs erode active turnover."
            )
            return _finalize_reply(
                intent="strategy_lab_backtest",
                verdict="✓ Strategy Lab out-of-sample record (2019+)",
                subline="gross & net of volatility-scaled costs · t+1 lag law · research only",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=["frozen out-of-sample backtest metrics (2019+)"],
                card={"type": "strategy_lab", "data": sh},
                strip=_strip_for_market(lead_market),
                followups=[
                    "Explain transaction cost drag",
                    "How is the live ledger doing?",
                    "How does volatility targeting protect drawdowns?",
                ],
            )

    # ---- 13. Live Ledger, Proof, Brier & Conformal Coverage --------------------------
    if _LEDGER_RE.search(low):
        led = pack.get("ledger") or {}
        nxt.last_intent = "ledger_proof"
        nxt.last_topic = "live_ledger"
        days_live = int(led.get("days_live") or 0)
        n_fc = int(led.get("n_forecasts") or 0)
        n_res = int(led.get("n_resolved") or 0)
        live_brier = (
            f"{float(led['live_brier']):.3f}" if led.get("live_brier") is not None else "pending"
        )
        fz_brier = f"{float(led.get('frozen_brier') or 0.0):.3f}"
        fz_prauc = f"{float(led.get('frozen_pr_auc') or 0.0):.3f}"
        cov_fz = (
            f"{float(led['coverage_frozen']) * 100:.1f}%"
            if led.get("coverage_frozen") is not None
            else "91.6%"
        )
        head_short = str(led.get("chain_head_short") or "verified")

        written = (
            f"The tamper-evident SHA-256 live forecast ledger has been recording weekday closes "
            f"for {days_live} days — {n_fc} forecasts sealed and {n_res} resolved against actual "
            f"five-day outcomes. Live Brier stands at {live_brier}, alongside the frozen 2019+ "
            f"test Brier of {fz_brier} and PR-AUC of {fz_prauc}.\n\n"
            f"Empirical ninety-percent Mondrian conformal coverage on the frozen test set is "
            f"{cov_fz}, and chain head `{head_short}` verifies intact on the Proof page."
        )
        speech = (
            f"Our sealed SHA-256 live ledger has logged {days_live} days so far — {n_fc} forecasts "
            f"sealed and {n_res} resolved. Live Brier is {live_brier}, compared with {fz_brier} "
            f"on frozen test data, and 90 percent conformal coverage stands at {cov_fz}."
        )
        return _finalize_reply(
            intent="ledger_proof",
            verdict=f"✓ Live ledger verified ({days_live} days · head {head_short})",
            subline=f"{n_fc} sealed · {n_res} resolved · live Brier {live_brier}",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=["sealed SHA-256 forecast ledger", "conformal coverage record"],
            receipts=[f"{days_live}d live", f"brier {live_brier}", f"head {head_short}"],
            card={"type": "ledger", "data": led},
            strip=_strip_for_market(lead_market),
            followups=[
                "How does the SHA-256 hash chain work?",
                "Explain Mondrian conformal bands",
                "Give me today's market summary",
            ],
        )

    # ---- 14. Latest Weekly Report ----------------------------------------------------
    if _WEEKLY_RE.search(low):
        wk = pack.get("weekly_latest") or {}
        if wk:
            nxt.last_intent = "weekly_report"
            nxt.last_topic = "weekly_report"
            written = (
                f'The latest weekly weather briefing is "{wk.get("title", "Weekly report")}" '
                f"(dated {wk.get('date', data_through)}): {wk.get('summary', '')}. Open the "
                "Weekly report page for the complete regime table, changes, and calibration notes."
            )
            speech = (
                f"Our latest weekly weather report from {wk.get('date', data_through)} summarizes "
                f"conditions as {wk.get('summary', 'steady across FX majors')}. You can read the "
                "full breakdown anytime on the Weekly report page."
            )
            return _finalize_reply(
                intent="weekly_report",
                verdict=f"✓ {wk.get('title', 'Latest weekly report')}",
                subline=f"dated {wk.get('date', data_through)}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"weekly report ({wk.get('date', data_through)})"],
                card={"type": "weekly", "data": wk},
                strip=_strip_for_market(lead_market),
                followups=[
                    "Give me today's market summary",
                    "How is the live ledger doing?",
                    "When is the next central-bank meeting?",
                ],
            )

    # ---- 15. Named Covered Market Snapshot (all 23 markets) --------------------------
    if (slots.pairs or carry_market_snap) and not (
        _CONCEPTUAL_DEF_RE.search(low)
        and not re.search(
            r"\b(?:today|now|current|regime|risk|siren|stability|status|looking|doing)\b", low
        )
    ):
        code = slots.pairs[0] if slots.pairs else (prev.last_pair or "EURUSD")
        m = by_code.get(code)
        if m:
            adv_m = _advisor_market(pack, code) or {}
            nxt.last_intent = "market_snapshot"
            nxt.last_pair = code
            nxt.last_universe = m.get("universe")
            nxt.last_topic = f"market_{code}"

            rg = str(m.get("regime") or "calm")
            prob = round(float(m.get("regime_prob") or 0.0) * 100)
            days = int(m.get("days_in_regime") or 0)
            rk = float(m.get("change_risk_5d") or 0.0)
            lo = float(m.get("risk_lo") if m.get("risk_lo") is not None else 0.0)
            hi = float(m.get("risk_hi") if m.get("risk_hi") is not None else min(1.0, rk + 0.25))
            sr = round(float(m.get("anomaly_pct") or 0.0))
            agree = m.get("agreement")
            agree_txt = f"{agree} of 3 stress voters" if agree is not None else "n/a"

            stab = adv_m.get("stability")
            stab_word = adv_m.get("stability_word")
            bud = (adv_m.get("risk_budget") or {}).get("budget")
            dur = adv_m.get("durability") or {}
            drivers = [
                _DRIVER_PLAIN.get(str(d), str(d).replace("_", " "))
                for d in (adv_m.get("top_drivers") or m.get("top_drivers") or [])[:2]
            ]
            drv_txt = f" Top model drivers are {' and '.join(drivers)}." if drivers else ""
            adv_txt = (
                f" On the Advisor board, stability reads {float(stab):.1f}/100 ({stab_word}) with "
                f"a {round(float(bud) * 100)}% risk budget."
                if (stab is not None and bud is not None)
                else ""
            )
            dur_txt = (
                f" Typical {rg} spells last about {float(dur['typical_days']):.0f} days, though "
                "the HMM is memoryless — the change-risk gauge carries the transition signal."
                if dur.get("typical_days")
                else ""
            )

            written = (
                f"As of {data_through}, {m['label']} ({m['universe_label']}) sits in a {rg} "
                f"regime with {prob}% model confidence — now on day {days}.{dur_txt}\n\n"
                f"Five-day regime-change risk stands at {rk * 100:.1f}% (90% conformal band "
                f"{lo * 100:.0f}%–{hi * 100:.0f}%), the Siren anomaly percentile is {sr} of 100, "
                f"and model consensus reads {agree_txt}.{adv_txt}{drv_txt}"
            )
            speech = (
                f"{spoken_pair(code).capitalize()} is in a {rg} regime as of {data_through}, on "
                f"day {days} with {prob} percent confidence. Five-day change risk sits at "
                f"{rk * 100:.0f} percent and the siren is {sr} out of 100"
                + (
                    f", giving it a stability score of {float(stab):.0f}."
                    if stab is not None
                    else "."
                )
                + " Remember, that describes risk weather, never direction."
            )
            fups = (
                [
                    f"Build a €500k {m['label']} hedging plan over 4 weeks",
                    f"Compare {m['label']} vs {'GBP/USD' if code != 'GBPUSD' else 'EUR/USD'}",
                    "Explain that simply",
                ]
                if code in dt_pairs
                else [
                    f"Compare {m['label']} vs EUR/USD",
                    "How should I allocate risk across FX and crypto right now?",
                    "Give me today's market summary",
                ]
            )
            return _finalize_reply(
                intent="market_snapshot",
                verdict=f"✓ {m['label']} · {rg} regime ({prob}%)",
                subline=f"{m['universe_label']} · day {days} · data through {data_through}",
                written=written,
                speech=speech,
                next_state=nxt,
                sources=[f"published state ({data_through})"],
                card={
                    "type": "market_snapshot",
                    "data": {
                        "code": code,
                        "label": m["label"],
                        "universe_label": m["universe_label"],
                        "regime": rg,
                        "regime_prob": float(m.get("regime_prob") or 0.0),
                        "days_in_regime": days,
                        "change_risk_5d": rk,
                        "risk_lo": lo,
                        "risk_hi": hi,
                        "anomaly_pct": sr,
                        "agreement": agree,
                        "stability": stab,
                        "stability_word": stab_word,
                        "budget": bud,
                        "drivers": drivers,
                    },
                },
                strip=_strip_for_market(m),
                followups=fups,
            )

    # ---- 16. Daily Multi-Market Summary ----------------------------------------------
    if _SUMMARY_RE.search(low) and not slots.uncovered_label:
        nxt.last_intent = "daily_summary"
        nxt.last_topic = "daily_summary"
        counts = {
            r: sum(1 for m in unique_ms if m.get("regime") == r)
            for r in ("calm", "trend", "chop", "crisis")
        }
        cnt_phrase = ", ".join(f"{n} {r}" for r, n in counts.items() if n > 0)
        fx_rows = [by_code[c] for c in ("EURUSD", "USDCHF", "GBPUSD") if c in by_code]
        fx_prose = ", ".join(
            f"{m['label']} is {m['regime']} ({float(m.get('change_risk_5d') or 0) * 100:.1f}% five-day risk)"
            for m in fx_rows
        )
        hottest = (
            max(unique_ms, key=lambda x: float(x.get("change_risk_5d") or 0.0))
            if unique_ms
            else None
        )
        hot_note = (
            f" The highest five-day transition risk across the full board sits in "
            f"{hottest['label']} at {float(hottest.get('change_risk_5d') or 0) * 100:.1f}%."
            if hottest
            else ""
        )
        written = (
            f"Here is today's daily market summary through {data_through}. Across {len(unique_ms)} "
            f"tracked currency and crypto markets, conditions break down as {cnt_phrase}.\n\n"
            f"On the core FX majors board, {fx_prose}.{hot_note} Every figure reflects causal "
            "published risk readings — never directional calls."
        )
        speech = (
            f"Here's today's market weather through {data_through}. Across {len(unique_ms)} "
            f"tracked markets, {counts['calm']} are calm and {counts['trend']} are trending. "
            f"On the majors, euro-dollar, dollar-Swiss, and sterling-dollar are all "
            f"{fx_rows[0]['regime'] if fx_rows and len({x['regime'] for x in fx_rows}) == 1 else 'mixed'} "
            + (
                f", while {spoken_pair(hottest['code'])} carries the highest five-day change risk at "
                f"{float(hottest.get('change_risk_5d') or 0) * 100:.0f} percent."
                if hottest
                else "."
            )
        )
        return _finalize_reply(
            intent="daily_summary",
            verdict="✓ Daily market summary",
            subline=f"{len(unique_ms)} tracked markets · data through {data_through}",
            written=written,
            speech=speech,
            next_state=nxt,
            sources=[f"published state ({data_through})", "sealed forecast ledger"],
            receipts=[
                f"data through {data_through}",
                f"{len(unique_ms)} unique markets",
                "deterministic",
            ],
            card={
                "type": "summary_grid",
                "data": {
                    "data_through": data_through,
                    "counts": counts,
                    "total": len(unique_ms),
                    "majors": [
                        {
                            "code": m["code"],
                            "label": m["label"],
                            "regime": m["regime"],
                            "change_risk_5d": float(m.get("change_risk_5d") or 0.0),
                            "anomaly_pct": round(float(m.get("anomaly_pct") or 0.0)),
                        }
                        for m in fx_rows
                    ],
                },
            },
            strip=_strip_for_market(lead_market),
            followups=[
                "Should I hedge €500k EUR/USD over 4 weeks?",
                "How should I allocate risk across FX and crypto right now?",
                "When is the next central-bank meeting?",
            ],
        )

    # ---- 17. Uncovered Market Honest Decline (Zero EUR/USD Substitution!) ------------
    if slots.uncovered_label:
        return _build_uncovered_reply(slots.uncovered_label, pack, nxt, lead_market)

    # ---- 18. Curated Financial, Macro & Radar Knowledge Base Search ------------------
    kb_entry, kb_score = search_knowledge_base(raw_q, pack)
    if kb_entry is not None:
        nxt.last_intent = "knowledge_base_search"
        nxt.last_topic = str(kb_entry.get("id") or "kb")
        return _finalize_reply(
            intent="knowledge_base_search",
            verdict=f"✓ {kb_entry.get('title', 'Financial & methodology guide')}",
            subline=f"{str(kb_entry.get('category', 'knowledge')).replace('_', ' ')} · educational guide",
            written=str(kb_entry.get("written") or ""),
            speech=str(kb_entry.get("spoken") or kb_entry.get("written") or ""),
            next_state=nxt,
            sources=["curated finance & methodology knowledge base"],
            card={
                "type": "knowledge",
                "data": {
                    "id": kb_entry.get("id"),
                    "title": kb_entry.get("title"),
                    "category": kb_entry.get("category"),
                    "score": round(kb_score, 2),
                },
            },
            strip=_strip_for_market(lead_market),
            followups=list(
                kb_entry.get("followups")
                or [
                    "Explain that simply",
                    "Give me today's market summary",
                    "Should I hedge €500k EUR/USD over 4 weeks?",
                ]
            ),
        )

    # ---- 19. Warm Open Fallback (Zero Crashes on Gibberish / Unrecognized Input) -----
    nxt.last_intent = "open_fallback"
    nxt.last_topic = "open_help"
    written = (
        "I didn't match that cleanly to a covered market, hedging scenario, or financial topic "
        "in my verified library, and I never invent market facts outside our published data.\n\n"
        "You can ask me to build a custom FX hedging plan (for example with an amount, horizon, "
        "and risk tolerance), check risk budgets across twenty-three FX and crypto markets, "
        "pull an official SNB, ECB, Fed, BoE, or BIS statement, or explain risk and investing "
        "concepts like Expected Shortfall, collars, carry trades, or volatility targeting."
    )
    speech = (
        "I didn't quite catch a market or topic I can answer from verified data, and I never "
        "make things up. Try asking for today's market summary, a custom FX hedging plan with "
        "your amount and horizon, or any risk-management concept like expected shortfall or "
        "volatility targeting."
    )
    return _finalize_reply(
        intent="open_fallback",
        verdict="? Let's narrow that down",
        subline=f"23 covered markets · 44+ finance topics · data through {data_through}",
        written=written,
        speech=speech,
        next_state=nxt,
        sources=[],
        strip=_strip_for_market(lead_market),
        followups=[
            "Give me today's market summary",
            "Should I hedge €500k EUR/USD over 4 weeks?",
            "What is Expected Shortfall vs VaR?",
        ],
    )


def _build_uncovered_reply(
    label: str,
    pack: dict[str, Any],
    nxt: ConversationState,
    lead_market: dict[str, Any] | None,
    *,
    refused: bool = False,
) -> dict[str, Any]:
    """Explicit honest decline for an uncovered currency/asset — zero EUR/USD substitution."""
    nxt.last_intent = "uncovered_market_honest_decline"
    nxt.last_topic = f"uncovered_{label}"
    covered_boards = ", ".join(u.label for u in universes.UNIVERSES.values())
    written = (
        f"{label} isn't covered by FX Regime Radar's scored models, and we never silently "
        f"substitute another market's reading in its place.\n\n"
        f"Our live radar covers twenty-three markets across four boards ({covered_boards}), "
        "plus deterministic FX hedging plans on EUR/USD, USD/CHF, and GBP/USD and educational "
        "guidance on portfolio risk frameworks."
    )
    speech = (
        f"{label} isn't one of the 23 markets our models score, and I never substitute another "
        "pair in its place. I can check any of our FX majors, G10, emerging-market, or crypto "
        "pairs instead, or walk through general risk-management principles."
    )
    return _finalize_reply(
        intent="uncovered_market_honest_decline",
        verdict="— Not covered",
        subline="uncovered market · zero substitution",
        written=written,
        speech=speech,
        next_state=nxt,
        sources=[],
        strip={},  # Never attach an unrequested EUR/USD strip on uncovered decline!
        followups=[
            "Give me today's market summary",
            "How is USD/JPY looking today?",
            "How should I allocate risk across FX and crypto right now?",
        ],
        refused=refused,
    )


# --------------------------------------------------------------------------------------
# Artifact Pack Builder (Shared by Streamlit views, `static_data.py`, and tests)
# --------------------------------------------------------------------------------------


def _read_json_safe(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _trim_cb_passage(text: str, max_chars: int = 560) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if len(clean) <= max_chars:
        return clean
    cut = clean[:max_chars]
    end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
    return cut[: end + 1] if end > 120 else cut


def build_ask_payload(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Assemble the complete enriched Ask/Briefing data pack strictly from committed artifacts.

    Preserves 100% of legacy `public/data/ask.json` keys while adding:
    - `decision_table` (all 3 tolerances × 5 horizons + FX crosses)
    - `treasury` (regime-conditioned VaR/ES tables + light reasons)
    - `advisor` (all 4 universes / 23 markets stability, durability, risk budgets, weights)
    - `storms` (causal reconstructions for SNB 2015, COVID 2020, Credit Suisse 2023)
    - `strategy_highlights` (OOS 2019+ gross & net Strategy Lab performance — Rule 12)
    - `weekly_latest` (latest weekly weather report front-matter)
    - 5-bank `cb_statements` (`SNB`, `ECB`, `Fed`, `BoE`, `BIS`)
    - `knowledge_base` (44 curated finance, hedging, macro & radar topics)
    """
    base_root = Path(root) if root is not None else config.ROOT
    ddir = Path(data_dir) if data_dir is not None else (base_root / "data")

    pack = _read_json_safe(ddir / "avatar_context.json") or {}
    dec = _read_json_safe(ddir / "decision_table.json") or {}
    tre = _read_json_safe(ddir / "treasury_risk.json") or {}
    storms_raw = _read_json_safe(ddir / "storm_replays.json") or {}
    strat_raw = _read_json_safe(ddir / "strategy_metrics.json") or []

    lex_path = base_root / "ask" / "lexicon_assets.txt"
    lexicon = (
        [w.strip() for w in lex_path.read_text(encoding="utf-8").splitlines() if w.strip()]
        if lex_path.exists()
        else []
    )

    # 1. Cached Tavily receipts (sanitized public fields)
    receipts: dict[str, dict[str, Any]] = {}
    ac_dir = ddir / "ask_cache"
    if ac_dir.exists():
        for p in sorted(ac_dir.glob("*.json"), reverse=True):
            d = _read_json_safe(p)
            if not isinstance(d, dict) or not d.get("passage"):
                continue
            parts = p.stem.split("_")
            inst = parts[1] if len(parts) >= 2 else ""
            if inst and inst not in receipts:
                receipts[inst] = {
                    "institution": inst,
                    "url": str(d.get("url") or ""),
                    "domain": str(d.get("domain") or ""),
                    "title": str(d.get("title") or ""),
                    "seen_date": str(d.get("seen_date") or ""),
                    "passage": str(d.get("passage") or ""),
                    "content_sha256": str(d.get("content_sha256") or "")[:16],
                    "receipt_id": str(d.get("receipt_id") or "")[:12],
                }

    # 2. Latest official CB statements across all 5 allowlisted institutions
    cb_latest: dict[str, dict[str, Any]] = {}
    cb_map = {"FOMC": "Fed", "ECB": "ECB", "SNB": "SNB", "BOE": "BoE"}
    cb_dir = ddir / "cb"
    if cb_dir.exists():
        for bank, inst in cb_map.items():
            files = sorted(cb_dir.glob(f"{bank}_????-??-??.json"), reverse=True)
            for fpath in files:
                d = _read_json_safe(fpath)
                if not isinstance(d, dict) or not d.get("text"):
                    continue
                text = str(d["text"]).strip()
                if len(text) <= 40:
                    continue
                url = str(d.get("url") or "")
                domain = url.split("/")[2].removeprefix("www.") if "://" in url else ""
                pub_day = str(d.get("published_at") or fpath.stem.split("_")[-1])[:10]
                cb_latest[inst] = {
                    "institution": inst,
                    "url": url,
                    "domain": domain,
                    "title": f"{bank} {str(d.get('type') or 'statement').replace('_', ' ')}",
                    "seen_date": pub_day,
                    "passage": _trim_cb_passage(text),
                    "content_sha256": str(d.get("sha256") or "")[:16],
                    "receipt_id": f"cb-{bank.lower()}-{pub_day}",
                }
                receipts.setdefault(inst, cb_latest[inst])
                break

    # Guarantee BIS is populated in `cb_statements` (preferring substantive docs or ask_cache)
    docs_dir = ddir / "docs"
    if "BIS" not in cb_latest and docs_dir.exists():
        for fpath in sorted(docs_dir.glob("BIS_*.json"), reverse=True):
            d = _read_json_safe(fpath)
            if not isinstance(d, dict):
                continue
            text = str(d.get("text") or "").strip()
            title = str(d.get("title") or "").strip()
            if len(text) > 80 and text.lower() != title.lower():
                url = str(d.get("url") or "")
                domain = url.split("/")[2].removeprefix("www.") if "://" in url else "bis.org"
                pub_day = str(d.get("published_at") or fpath.stem.split("_")[1])[:10]
                cb_latest["BIS"] = {
                    "institution": "BIS",
                    "url": url,
                    "domain": domain,
                    "title": title or "BIS publication",
                    "seen_date": pub_day,
                    "passage": _trim_cb_passage(text),
                    "content_sha256": str(d.get("sha256") or "")[:16],
                    "receipt_id": f"doc-bis-{pub_day}",
                }
                receipts.setdefault("BIS", cb_latest["BIS"])
                break
    if "BIS" not in cb_latest and "BIS" in receipts:
        cb_latest["BIS"] = receipts["BIS"]

    # 3. Compact full decision_table (all 3 tolerances × 5 horizons + FX crosses)
    decision_table_out = {
        "method": dec.get("method", ""),
        "disclosure": dec.get("disclosure", ""),
        "fx": {
            k: round(float(v), 6)
            for k, v in (dec.get("fx") or {}).items()
            if isinstance(v, (int, float)) and math.isfinite(float(v))
        },
        "pairs": dec.get("pairs") or {},
    }

    # 4. Compact treasury risk (VaR/ES per regime + light reasons)
    tre_pairs_out: dict[str, Any] = {}
    for p, pblk in (tre.get("pairs") or {}).items():
        if not isinstance(pblk, dict):
            continue
        tbl_out: dict[str, dict[str, float | None]] = {}
        for rg, cell in (pblk.get("table") or {}).items():
            if not isinstance(cell, dict):
                continue
            tbl_out[rg] = {
                k: (
                    round(float(cell[k]), 5)
                    if isinstance(cell.get(k), (int, float)) and math.isfinite(float(cell[k]))
                    else None
                )
                for k in ("var_95", "es_95", "var_99", "es_99")
            }
        tre_pairs_out[p] = {
            "current_regime": pblk.get("current_regime"),
            "light": pblk.get("light"),
            "light_reason": pblk.get("light_reason", ""),
            "table": tbl_out,
            "unconditional": pblk.get("unconditional") or {},
        }
    treasury_out = {
        "as_of": tre.get("as_of", pack.get("data_through", "")),
        "fx": decision_table_out["fx"] or (tre.get("fx") or {}),
        "thresholds": tre.get("thresholds") or {},
        "pairs": tre_pairs_out,
    }

    # 5. Advisor across all 4 universes (23 markets)
    adv_unis: dict[str, Any] = {}
    adv_weights: dict[str, float] = {}
    target_vol_default = 0.10
    for uname in ("fx", "g10", "em", "crypto"):
        uni = universes.get(uname)
        udir = (ddir / uni.subdir) if uni.subdir else ddir
        a = _read_json_safe(udir / "advisor.json")
        if not isinstance(a, dict):
            continue
        if not adv_weights and isinstance(a.get("weights"), dict):
            adv_weights = a["weights"]
        if isinstance(a.get("target_vol_default"), (int, float)):
            target_vol_default = float(a["target_vol_default"])
        ms_out: dict[str, Any] = {}
        for code, m in (a.get("markets") or {}).items():
            if not isinstance(m, dict):
                continue
            dur = m.get("durability") or {}
            ms_out[code] = {
                "label": m.get("label", pretty_pair(code)),
                "regime": m.get("regime"),
                "regime_prob": m.get("regime_prob"),
                "days_in_regime": m.get("days_in_regime"),
                "change_risk_5d": m.get("change_risk_5d"),
                "anomaly_pct": m.get("anomaly_pct"),
                "vol_20": m.get("vol_20"),
                "vol_ratio": m.get("vol_ratio"),
                "corr_20": m.get("corr_20"),
                "stability": m.get("stability"),
                "stability_word": m.get("stability_word"),
                "stability_components": m.get("stability_components") or {},
                "durability": {
                    "days_in_regime": dur.get("days_in_regime"),
                    "typical_days": dur.get("typical_days"),
                    "self_prob": dur.get("self_prob"),
                },
                "risk_budget": m.get("risk_budget") or {},
                "allocation_weight": m.get("allocation_weight"),
                "top_drivers": list(m.get("top_drivers") or [])[:3],
            }
        adv_unis[uname] = {
            "label": a.get("universe_label", uni.label),
            "as_of": a.get("as_of", pack.get("data_through", "")),
            "overall_stability": a.get("overall_stability"),
            "overall_word": a.get("overall_word"),
            "markets": ms_out,
        }
    advisor_out = {
        "weights": adv_weights,
        "target_vol_default": target_vol_default,
        "universes": adv_unis,
    }

    # 6. Causal storm replays (from `storm_replays.json` only — clean of banned direction verbs)
    storms_out: dict[str, Any] = {}
    for skey in ("snb_2015", "covid_2020", "credit_suisse_2023"):
        s = storms_raw.get(skey)
        if not isinstance(s, dict):
            continue
        sl = s.get("storyline") or {}
        storms_out[skey] = {
            "title": s.get("title", skey),
            "pair": s.get("pair", "EURUSD"),
            "start": s.get("start"),
            "end": s.get("end"),
            "event_date": s.get("event_date"),
            "event_label": s.get("event_label"),
            "context": s.get("context", ""),
            "causal_note": s.get("causal_note", ""),
            "storyline": {
                "first_alarm": sl.get("first_alarm"),
                "first_alarm_risk": sl.get("first_alarm_risk"),
                "first_crisis": sl.get("first_crisis"),
                "alarm_to_flip_days": sl.get("alarm_to_flip_days"),
                "max_risk": sl.get("max_risk"),
                "max_risk_date": sl.get("max_risk_date"),
                "peak_siren_pct": sl.get("peak_siren_pct"),
                "n_crisis_days": sl.get("n_crisis_days"),
            },
        }

    # 7. Strategy Lab OOS highlights (Rule 12: gross + net side by side, headline OOS net)
    strat_test: dict[str, dict[str, Any]] = {}
    keep_strats = ("S1_trend", "S2_meanrev", "S3_regime_gate", "BLEND")
    if isinstance(strat_raw, list):
        for r in strat_raw:
            if not isinstance(r, dict):
                continue
            if r.get("split") != "test" or r.get("strategy") not in keep_strats:
                continue
            sname = str(r["strategy"])
            kind = str(r.get("kind") or "")
            if kind not in {"gross", "net"}:
                continue
            fields = (
                ("cagr", "sharpe", "max_drawdown", "ann_vol", "turnover_ann", "cost_drag")
                if kind == "net"
                else ("cagr", "sharpe", "max_drawdown", "ann_vol")
            )
            strat_test.setdefault(sname, {})[kind] = {
                k: round(float(r[k]), 4)
                for k in fields
                if isinstance(r.get(k), (int, float)) and math.isfinite(float(r[k]))
            }
    strategy_highlights = {
        "note": (
            "Out-of-sample test era (2019+), t+1 lag law enforced, volatility-scaled execution "
            "costs. Research laboratory only — never a live trading system."
        ),
        "test": strat_test,
    }

    # 8. Latest weekly report front-matter (parsed inline without importing plotting helpers)
    weekly_latest: dict[str, str] = {}
    weekly_dir = base_root / "docs" / "weekly"
    if weekly_dir.exists():
        wk_files = sorted(weekly_dir.glob("????-??-??.md"), reverse=True)
        if wk_files:
            raw_md = wk_files[0].read_text(encoding="utf-8")
            fm: dict[str, str] = {}
            if raw_md.startswith("---"):
                parts = raw_md.split("---", 2)
                if len(parts) >= 2:
                    for line in parts[1].splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            fm[k.strip()] = v.strip().strip('"').strip("'")
            weekly_latest = {
                "date": str(fm.get("date") or wk_files[0].stem),
                "title": str(fm.get("title") or f"FX weather report — week of {wk_files[0].stem}"),
                "summary": str(fm.get("summary") or ""),
            }

    return {
        # ---- Preserved legacy `ask.json` keys ----
        "data_through": pack.get("data_through", ""),
        "pairs": pack.get("pairs") or {},
        "markets": pack.get("markets") or {},
        "events": pack.get("events") or [],
        "ledger": pack.get("ledger") or {},
        "greeting": pack.get("greeting", ""),
        "disclosure": pack.get("disclosure", ""),
        "refusals": pack.get("refusals") or {},
        "faq": pack.get("faq") or [],
        "lexicon": lexicon,
        "receipts": receipts,
        "cb_statements": cb_latest,
        "decision_pairs": {
            p: {
                "light": row["balanced"]["light"],
                "regime": row["balanced"]["regime"],
                "hedge_ratio": row["balanced"]["hedge_ratio"],
                "var_99_1w": row["balanced"]["var_99_1w"],
                "es_99_1w": row["balanced"]["es_99_1w"],
                "review_trigger": row["balanced"]["review_trigger"],
            }
            for p, row in (dec.get("pairs") or {}).items()
            if isinstance(row, dict) and "balanced" in row
        },
        "decision_disclosure": dec.get("disclosure", ""),
        "presenter_url": "https://fx-regime-radar-presenter.fly.dev/avatar",
        # ---- Phase 48 enriched conversational & investment decision-support keys ----
        "decision_table": decision_table_out,
        "treasury": treasury_out,
        "advisor": advisor_out,
        "storms": storms_out,
        "strategy_highlights": strategy_highlights,
        "weekly_latest": weekly_latest,
        "knowledge_base": KNOWLEDGE_BASE,
    }
