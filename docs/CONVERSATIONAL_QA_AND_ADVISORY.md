# Conversational Q&A, Natural Avatar Speech & Deterministic Investment Decision Support

> **Compliance Notice:** *Educational tool. Not investment advice.* FX Regime Radar models market regimes, five-day transition probabilities, anomalies, and deterministic risk-sizing frameworks — never price direction. Offering personalized financial decision support to third parties in Switzerland requires legal review under **FinSA (FIDLEG)** and **FINMA Circular 08/2024**.

---

## 1. Purpose & Design Philosophy

Financial AI assistants typically fail users in one of two ways:

1. **Robotic rigidity:** emitting terse semicolon-delimited telemetry dumps (`EUR/USD (calm, 5d risk 6%, siren 70); ...`), losing context on follow-up questions (`"And what about GBP?"`), and flatly shutting down legitimate risk-sizing or investing questions with a dead-end refusal.
2. **Unbounded hallucination:** improvising directional forecasts (`"EUR/USD will rise next month"`) or ungrounded trade directives (`"Buy now"`), violating regulatory boundaries and fabricating numbers not backed by any model.

Phase 48 resolves this tension across **both** the Python Streamlit application (`src/fxradar/qa_natural.py`, `app/views/ask.py`, `app/views/briefing.py`) and the zero-backend GitHub Pages static web application (`scripts/qa_engine.js`, `scripts/radar_ui.js`, `public/data/ask.json`) through a unified **glass-box conversational architecture**:

- **Every number is deterministic and traceable** to committed daily pipeline artifacts (`avatar_context.json`, `decision_table.json`, `treasury_risk.json`, `advisor.json`, `storm_replays.json`, `strategy_metrics.json`, `data/cb/*.json`, `docs/weekly/*.md`) — upholding `CLAUDE.md` Rule 8 (*pipeline writes, app reads*).
- **Every investment, hedging, and portfolio question is answered constructively** using auditable quantitative risk frameworks (regime-conditioned historical VaR/ES, deterministic hedge ratios and tranche ladders, Market Stability scores, volatility-targeted risk budgets, and inverse-volatility allocation weights) while strictly upholding `CLAUDE.md` Rules 4 (amended 2026-08-20), 5, and 7.
- **Dual-Mode Natural Language Generation (`written` vs `speech`)** produces warm, structured executive prose paired with visual cards for reading surfaces, and concise, natural, lip-sync-friendly speech scripts for browser TTS and the Anam live video presenter.

---

## 2. Research Foundations: Natural Written & Spoken Financial UX

Our NLG and dialogue design draws on four established conversational-AI and financial-UX principles:

### 2.1 Dual-Channel Separation (`written` vs `speech`)

Reading and listening place fundamentally different cognitive loads on a user:

| Dimension | Written Q&A (`written`) | Spoken Avatar (`speech`) |
| --- | --- | --- |
| **Structure** | 1–2 articulate paragraphs (executive lead + analytical rationale) | Strictly 2–4 concise sentences (~35–75 words) |
| **Formatting** | Clean prose + structured glass-box visual cards (tables, tranche ladders, KPIs) | Zero markdown (`*`, `#`, `` ` ``), zero pipes/bullets, zero slashed tickers |
| **Number & Ticker Phrasing** | Precision tabular values (`€500,000`, `EUR/USD`, `2.68%`, `√4`) | Ear-friendly speech (`500 thousand euros`, `euro-dollar`, `2.7 percent`, `four weeks`) |
| **Voice Cadence** | Professional, approachable analytical prose | Natural contractions (`it's`, `here's`, `that's`, `doesn't`), commas/periods as breath metronomes |
| **Progressive Disclosure** | Inline visual card + 2–3 clickable contextual follow-up chips | Voice delivers the crisp takeaway while visual tables render below the bubble |

A dedicated phonetic sanitizer (`to_speech()` in Python and `toSpeech()` in JS) enforces a final safety pass on every spoken string, converting tickers (`EUR/USD` → `euro-dollar`, `USD/CHF` → `dollar-Swiss`, `GBP/USD` → `sterling-dollar`, `USD/JPY` → `dollar-yen`, `BTC/USD` → `Bitcoin`), shorthand (`5d` → `five-day`, `1w` → `one-week`, `99% VaR` → `99 percent value at risk`, `ES` → `expected shortfall`), and punctuation into natural cadence for female TTS synthesis and Anam lip-sync.

### 2.2 Multi-Turn Dialogue State Tracking (DST) & Anaphora

Natural financial conversations iterate on parameters rather than restating a full specification every turn. Both engines maintain a compact, serializable dialogue state object:

```json
{
  "lastPair": "EURUSD",
  "lastUniverse": "fx",
  "lastIntent": "hedging_decision_plan",
  "lastAmount": 500000.0,
  "lastCurrency": "EUR",
  "lastHorizonWeeks": 4,
  "lastTolerance": "balanced",
  "lastTopic": "hedging_EURUSD",
  "turnCount": 1
}
```

Supported multi-turn patterns:

- **Pair carry-over:** `"And what about GBP?"` or `"Same for USD/CHF"` retains the active intent (`hedging_decision_plan` or `market_snapshot`), amount, currency, horizon, and risk tolerance while swapping the pair.
- **Parameter mutation:** `"Switch to conservative"`, `"Make it aggressive"`, `"What if I wait 8 weeks?"`, or `"Make it €1m"` mutates only the named slot and opens with an explicit confirmation (`"Got it — shifting your GBP/USD plan to conservative over 4 weeks."`).
- **Progressive simplification:** `"Explain that simply"`, `"What does that mean?"`, or `"Why?"` unpacks `lastTopic` into jargon-free everyday analogies.

### 2.3 Constructive Reframing of Boundary Queries

Rather than answering `"Should I buy euros now?"` with an opaque error message, the engine draws a crisp distinction between three query classes:

1. **Pure directional forecasting** (`"Will the euro rise next week?"`, `"What's your price target for GBP?"`): transparently refused (`refused: true`), explaining that direction is never modelled, while surfacing today's live regime, 5-day change risk, and Siren reading.
2. **Buy/sell trade directives** (`"Should I buy euros now?"`): explicitly declines issuing a trade directive (`verdict: "— Not something we answer"`, `refused: true`), and — when decision support is enabled — attaches the deterministic hedging table row (treasury light, rule-based hedge ratio, 1-week 99% Expected Shortfall) framed strictly as insurance sizing.
3. **Actionable hedging, sizing & portfolio questions** (`"Should I hedge €500k EUR/USD over 4 weeks?"`, `"How should I allocate risk across FX and crypto?"`, `"Is it a good time to invest in stocks or bitcoin?"`): answered directly and constructively via the deterministic engines below, explicitly noting scope boundaries whenever non-covered asset classes (e.g., live equities) are mentioned.

---

## 3. Architecture & Shared Data Contract

```mermaid
flowchart LR
    A["Committed Daily Artifacts (data/*, docs/weekly/*)"] --> B["fxradar.qa_natural.build_ask_payload()"]
    B --> C["scripts/static_data.py -> public/data/ask.json"]
    B --> D["Streamlit Ask & Briefing (app/views/ask.py, briefing.py)"]
    C --> E["GitHub Pages Web Engine (scripts/qa_engine.js + radar_ui.js)"]
    D --> F["Unified Reply Contract (written + speech + card + followups + next_state)"]
    E --> F
```

### 3.1 Enriched `public/data/ask.json` Schema

`scripts/static_data.py` exports `public/data/ask.json` using strict RFC 8259 JSON (`allow_nan=False`, all non-finite floats sanitized to `null`). All 15 legacy keys are preserved for backwards compatibility, alongside 7 Phase 48 additions:

- `decision_table`: full deterministic hedging table (`EURUSD`, `USDCHF`, `GBPUSD` × `conservative` / `balanced` / `aggressive` × horizons `1, 2, 4, 8, 12` weeks + `fx` cross rates + method & disclosure).
- `treasury`: regime-conditioned historical `var_95`, `es_95`, `var_99`, `es_99` tables and `light_reason` per pair.
- `advisor`: Market Stability Index (`0–100`), durability (`days_in_regime`, `typical_days`, `self_prob`), deterministic `risk_budget` (including active Siren stops at `0%`), inverse-volatility `allocation_weight`, `vol_20`, and `top_drivers` across all **4 universes / 23 unique markets** (`fx`: 3, `g10`: 10, `em`: 5, `crypto`: 5).
- `storms`: causal reconstructions for `snb_2015`, `covid_2020`, and `credit_suisse_2023` (first alarm date, lead time to crisis flip, peak 5-day risk, peak Siren percentile, explicit causal-vs-live note).
- `strategy_highlights`: frozen 2019+ out-of-sample gross and net metrics (`cagr`, `sharpe`, `max_drawdown`, `ann_vol`, `turnover_ann`, `cost_drag`) across `S1_trend`, `S2_meanrev`, `S3_regime_gate`, and `BLEND` (upholding Rule 12: net always shown beside gross).
- `weekly_latest`: newest `docs/weekly/YYYY-MM-DD.md` front-matter (`date`, `title`, `summary`).
- `cb_statements`: all 5 allowlisted official institutions (`SNB`, `ECB`, `Fed`, `BoE`, `BIS`) with verbatim excerpts, domain, date, URL, and SHA-256 content hashes.
- `knowledge_base`: **44 curated topics** across 5 domains (`hedging_treasury`, `investing_portfolio`, `macro_central_banks`, `asset_classes_regimes`, `radar_methodology`), each carrying `{id, category, title, keywords, written, spoken, followups}`.

---

## 4. NLU Pipeline: Slot Extraction & 19-Intent Router

### 4.1 Deterministic Slot Extraction (`extract_slots`)

Before intent routing, every utterance passes through pure, sub-millisecond regex extractors:

- **23 Covered Markets & Aliases:** full parity with `fxradar.ask.rules` across FX majors, G10 crosses, EM majors, and Crypto majors (codes like `EUR/USD`, `BTC-USD`, natural names like `"Swiss franc"`, `"Mexican peso"`, `"Brazilian real"` with the `"real time"` idiom guard, and desk slang like `"cable"`, `"swissie"`, `"loonie"`, `"aussie"`, `"kiwi"`). Multi-market mentions preserve appearance order (`"Compare EUR/USD vs GBP/USD"` → `("EURUSD", "GBPUSD")`). When a currency appears inside a money amount alongside an exposure currency (`"I have CHF 250,000 exposed to GBP"`), the exposure currency (`GBPUSD`) is prioritized as the target market while `CHF` is captured as the denomination currency.
- **Explicit Uncovered Market Detection:** recognizes `TRY`, `NOK`, `DKK`, `SGD`, `CNY`, `CNH`, `HKD`, `INR`, `KRW`, `EUR/CHF`, `GBP/CHF`, `gold`/`XAU`, `silver`/`XAG`, `oil`/`WTI`/`Brent`, `SOL`, `DOGE`, `LTC`, etc., routing them to an honest decline (`uncovered_market_honest_decline`) with **zero silent `EUR/USD` substitution**.
- **Amounts & Currencies:** parses symbol prefixes (`€500k`, `$1.5m`, `£750k`), ISO prefixes (`CHF 250'000`, `EUR 1.2m`), word suffixes (`500k euros`, `250,000 Swiss francs`, `1.5 million dollars`), Swiss apostrophe separators (`250'000`), and bare shorthand (`500k`).
- **Horizons (`1–12` weeks):** parses weeks (`4w`, `eight weeks`, `fortnight` → `2w`), months (`1–3 months` → `4–12w`, `quarter` → `12w`), and contextual day windows (`over 14 days` → `2w`), clamped to `[1, 12]`.
- **Risk Tolerances:** maps synonyms into `conservative` (`cautious`, `defensive`, `low-risk`, `risk-averse`), `balanced` (`moderate`, `neutral`, default), and `aggressive` (`opportunistic`, `bold`, `risk-tolerant`).

### 4.2 Ordered Intent Hierarchy

1. `greeting_help` — warm onboarding and capability overview.
2. `simplify_followup` — jargon-free explanation of `state.lastTopic`.
3. `pure_direction_refusal` — Rule 5 refusal (`refused: true`) + live risk pivot.
4. `hedging_decision_plan` — deterministic FX hedging ratios, tranche schedules, and tail-risk pricing (plus multi-turn parameter mutations).
5. `portfolio_allocation_sizing` — volatility-targeted risk budgets and inverse-volatility allocation across universes (including constructive educational framing for equity/multi-asset questions).
6. `buy_sell_reframe` — Rule 4/5 refusal (`refused: true`) paired with deterministic decision-support card when enabled.
7. `cb_official_receipt` — verbatim official central-bank statements (SNB, ECB, Fed, BoE, BIS) with SHA-256 receipts (delegated in Streamlit Ask to the full `fxradar.ask.retrieve` + Tavily v3 pipeline).
8. `calendar_events` — next scheduled SNB/ECB/FOMC/BoE/CPI/NFP dates.
9. `compare_markets` — side-by-side comparison of any two covered markets.
10. `regime_filter_or_ranking` — cross-market regime counts and rankings by stability, 5-day change risk, or Siren percentile.
11. `historical_storms` — causal reconstructions of SNB 2015, COVID 2020, and Credit Suisse 2023.
12. `strategy_lab_backtest` — frozen 2019+ out-of-sample gross vs net backtest record (Rule 12).
13. `ledger_proof` — tamper-evident SHA-256 live ledger, Brier score, PR-AUC, and Mondrian conformal coverage.
14. `weekly_report` — newest weekly weather report summary.
15. `market_snapshot` — deep single-market reading across all 23 markets (regime, confidence, durability, change risk + conformal band, Siren, 3-voter consensus, stability, risk budget, plain-English drivers).
16. `daily_summary` — executive natural-prose overview of all 23 markets + FX majors card.
17. `uncovered_market_honest_decline` — transparent scope boundary with zero pair substitution.
18. `knowledge_base_search` — weighted phrase + IDF token search across 44 curated topics + legacy methodology FAQ.
19. `open_fallback` — graceful, crash-free guidance on unrecognized or empty input.

---

## 5. Deterministic Investment & Hedging Decision-Support Formulas

### 5.1 FX Hedging Plan (`compute_hedging_plan`)

Built directly on `fxradar.decision` and `data/decision_table.json`:

1. **Base hedge ratio from treasury light:** `hedge → 0.75`, `ladder → 0.50`, `wait → 0.25`.
2. **Tolerance adjustment:** `conservative → +0.15`, `balanced → 0.00`, `aggressive → -0.15`.
3. **Consensus stress nudge:** `+0.05` if `agreement >= 2` of 3 voters.
4. **Quantization & bounds:** clipped to `[0.10, 0.95]` in `5%` increments.
5. **Tranche schedule (`horizon_weeks` ∈ `[1, 12]`):**
   - `hedge`: `60%` of cover in Week `0`, remainder split equally over subsequent weeks (`n = min(horizon, 4)`).
   - `ladder`: equal weekly tranches over `n = min(horizon, 4)` weeks.
   - `wait`: single initial tranche in Week `0`, open remainder reviewed weekly.
6. **Uncovered tail-risk price tag (square-root-of-time approximation):**
   - `covered = round(amount × hedge_ratio)`, `uncovered = amount - covered`
   - `uncovered_var_99 = round(uncovered × var_99_1w × √horizon_weeks)`
   - `uncovered_es_99 = round(uncovered × es_99_1w × √horizon_weeks)`
   - `unhedged_es_99 = round(amount × es_99_1w × √horizon_weeks)`
   - Multi-week scaling is explicitly disclosed as a `√time` approximation paired with immediate review triggers (regime flip, `2/3` consensus, or conformal band breach).

### 5.2 Volatility-Targeted Portfolio Allocation (`compute_allocation_plan`)

Built directly on `fxradar.advisor`:

- **Annualized volatility goal by profile:** `conservative = 6%`, `balanced = 10%`, `aggressive = 15%` (each position's leverage strictly capped at `2.0×`).
- **Deterministic risk budget `b_i ∈ [0, 1]`:** starts at `1.0`; `× 0.5` in `crisis`, `× 0.8` in `chop`, `× (1 - change_risk_5d)` when `change_risk_5d > 0.30`, `× 0.7` when `anomaly_pct > 90`, and `0.0` (automatic Siren stop) when `anomaly_pct > 98`.
- **Inverse-volatility weights:** `w_i ∝ b_i / vol_20_i`, normalized to sum to `1.0` across active markets so low-volatility FX majors carry steadier capital slices while high-volatility crypto contributes proportional daily risk and paused Siren-stop markets drop cleanly to `0%`.

---

## 6. Central-Bank Offline Retrieval Hardening (`src/fxradar/ask/retrieve.py`)

During CI verification, `tests/test_ask_render.py::test_qa02_offline_local_cb_retrieval_without_tavily_key` surfaced an edge case in `_search_local_cb()`: a freshly ingested ECB RSS item (`data/docs/ECB_2026-11-28_36527231.json`) contained only its 35-character title (`"Boris Vujčić: Interview with Kurier"`), which outranked the full 2,777-character ECB Governing Council decision (`data/cb/ECB_2026-10-29.json`) under pure recency browsing when generic query terms were stripped.

Two surgical safeguards in `_search_local_cb()` eliminate this permanently while preserving strict point-in-time `as_of` causality:

1. **Decision doc-type preference:** when `route.doc_type == "decision"`, search first with `doc_type="monetary_policy_statement"` (covering FOMC, ECB, SNB, and BoE formal policy statements via `sources._DOC_TYPE_ALIASES`), falling back to `doc_type=None` only when no formal statement exists.
2. **Substantive-passage selection:** expand default shortlist `pool_k` from `5` to `20` and pick the highest-ranked hit with a substantive passage (`len(passage) > 40` and `passage.lower() != title.lower()`), falling back to `hits[0]` only if no substantive candidate exists.

---

## 7. Compliance, Safety & Verification Invariants

Every change is verified by automated tests (`tests/test_qa_natural.py`, `tests/test_ask_render.py`, `tests/test_whisper.py`, `make lint-ui`, `scripts/lint_vocabulary.py`):

1. **Zero price-direction vocabulary:** every authored string (`written`, `speech`, `verdict`, `followups`, and all 44 `KNOWLEDGE_BASE` entries) is asserted clean against `narrate.DIRECTION_WORDS` and `qa_gates.check_direction_words(..., strict_llm=True)` + `qa_gates.check_advice_words()`.
2. **Mandatory educational disclosure:** every reply includes `"Educational tool. Not investment advice."` (`CLAUDE.md` Rule 7).
3. **Zero `#RRGGBB` hex literals in `.py` files:** all Streamlit UI cards consume `app/ui.py` design tokens derived from `design/tokens.json` (`make lint-ui`).
4. **Zero XSS vectors:** all rendered card HTML in Python (`html.escape`) and JS (`esc`) escapes user input, artifact strings, and URLs strictly.
5. **Verbatim official quotes:** central-bank passages are never rewritten or altered, preserving SHA-256 receipt integrity (Gate G3).
