# FX Regime Radar

**[Library Reference →](docs/LIBRARY.md)** · **[Grounded Q&A Architecture →](docs/AGENTIC_SEARCH.md)** · **[Pre-Release PR Audit →](docs/PRE_RELEASE_PR_AUDIT_2026_11.md)** · **[2026-11 System Audit →](docs/AUDIT_2026_11.md)** · **[Document Mood Study →](reports/doc_mood_study.md)**

[![ci](https://github.com/daniil-777/fx-regime-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/daniil-777/fx-regime-radar/actions/workflows/ci.yml) [![daily refresh](https://github.com/daniil-777/fx-regime-radar/actions/workflows/daily.yml/badge.svg)](https://github.com/daniil-777/fx-regime-radar/actions/workflows/daily.yml) [![rust engine](https://github.com/daniil-777/fx-regime-radar/actions/workflows/rust.yml/badge.svg)](https://github.com/daniil-777/fx-regime-radar/actions/workflows/rust.yml) [![live record](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/daniil-777/fx-regime-radar/main/data/badges/live_record.json&style=flat-square)](#track-record--frozen-test-vs-live-forward-record) ![python](https://img.shields.io/badge/python-3.11-8A94A6?style=flat-square) ![version](https://img.shields.io/badge/version-2.43.0-8A94A6?style=flat-square) ![use](https://img.shields.io/badge/use-educational-8A94A6?style=flat-square)

<sub>Badges are real: <code>ci</code> runs lint + the full test suite on every push, <code>daily refresh</code> is the 06:00 UTC pipeline, <code>rust engine</code> replays 302 golden vectors against frozen weights, and <code>live record</code> is regenerated daily from the SHA-256 hash-chained ledger below.</sub>

<p align="center"><img src="assets/tetrahedron.gif" width="420" alt="EUR/USD's daily filtered regime probabilities as a path through the regime tetrahedron"></p>
<p align="center"><sub>Every day's filtered regime probabilities are one point in this 3-simplex tetrahedron — the full history moving through calm, trend, chop, and crisis.</sub></p>

![FX Regime Radar — the condition banner: regime word, change risk ± band, siren, consensus, trust strip](docs/screenshots/overview_v3.png)

A **weather station for currency markets** — shipped as both a **PEP 561 typed Python library & CLI (`fxradar`)** and a **production Rust + Streamlit system**. Across 23 markets (`fx`, `g10`, `em`, `crypto`) and 191+ official central-bank communications, it computes strictly point-in-time market regimes (`calm · trend · chop · crisis`), calibrated 5-day regime-change probabilities with conformal error bars, anomaly percentiles, institutional communication mood, and receipt-backed grounded Q&A. **Nothing here models price direction or gives trading advice — by constitutional design.**

**Live app:** https://fx-regime-radar.fly.dev · **AI presenter:** https://fx-regime-radar-presenter.fly.dev/avatar · **Static site:** https://daniil-777.github.io/fx-regime-radar/ · **Technical report (53 pp. PDF):** [docs/paper/FX_Regime_Radar_Report.pdf](docs/paper/FX_Regime_Radar_Report.pdf)

---

## 60-Second Overview

| Pillar | What It Does | Key Engineering Guarantee |
|---|---|---|
| **1. `fxradar` Python Library & CLI** ([`docs/LIBRARY.md`](docs/LIBRARY.md)) | Lazy-imported (`<10 ms`) SDK for 14-institution official documents & curated financial news (`fxradar.docs`, `fxradar.news`), multilingual RRF hybrid search (`HybridRetriever`, `TavilyClient`), multi-turn grounded Q&A (`RadarChatSession`), regime-conditional VaR/ES (`price_exposure`), and PIT data validation (`diagnose_all`). | Zero eager ML/LLM imports; two-tier domain isolation (`ALLOWLIST_DOMAINS` vs `NEWS_ALLOWLIST_DOMAINS`); historical `as_of` blocks live web calls (`0` sockets); SHA-256 receipts. |
| **2. Causal Market Models & Live Ledger** ([`src/fxradar/`](src/fxradar/)) | Filtered 4-state Gaussian HMM (*nowcast*), calibrated XGBoost + Mondrian conformal band (*5-day regime-change risk*), calm-only MLP autoencoder (*anomaly siren*), and Adams–MacKay BOCPD (*3-vote consensus*). | Truncation-invariant bit-for-bit; 5-day split embargo; every weekday forecast sealed in an append-only SHA-256 chain before outcomes exist. |
| **3. Rust `axum` Serving Wall & Grounded Presenter** ([`rust/fxradar-serve/`](rust/fxradar-serve/)) | Standalone Rust inference (`0.43 ms`/row), tiered API keys, SSRF-hardened signed webhooks, `/api/treasury`, and a voice/text AI presenter ([`docs/AGENTIC_SEARCH.md`](docs/AGENTIC_SEARCH.md)). | Replays 302 golden vectors on boot (`1e-8` feature / `1e-6` output parity or `exit(1)`); 5 output gates block ungrounded numbers and direction words. |

---

## Python Library & CLI Quickstart

Install in editable mode (`Python 3.11+`):

```bash
make setup   # or: pip install -r requirements.txt && pip install -e .
```

### 10-Line Python Tour (`import fxradar` in `<10 ms`)

```python
import fxradar

ret = fxradar.HybridRetriever.from_directories()
res = ret.retrieve("Leitzins", institution="SNB", as_of="2026-11-05", live=True)
pulse = fxradar.RealtimeUpdateEngine().run_once(as_of="2026-11-26")

chat = fxradar.RadarChatSession(as_of="2026-11-26")
t1, t2 = chat.ask("Regime on USD/JPY?"), chat.ask("What did the SNB decide?")
va = fxradar.price_exposure("EURUSD", 800_000, home_ccy="CHF", horizon_weeks=2)
print(res.hits[0].doc_id, res.diagnostics.live_blocked_reason, len(pulse.predictions))
print(t1.route, t2.receipts[0], va.var_99_home, fxradar.diagnose_all()["as_of"])
```

Full API signatures, dataclasses, and causality rules: **[`docs/LIBRARY.md`](docs/LIBRARY.md)**.

### 8-Command CLI (`fxradar` / `python -m fxradar`)

Every subcommand runs offline by default against local artifacts and supports `--json` and `--data-dir` (opt-in `--live` / `--live-news` calls allow-listed Tavily only on non-historical `as_of`):

```bash
fxradar status                                           # regimes, stability, ledger summary
fxradar mood --briefing                                  # CB mood index, dispersion & stances
fxradar pulse --allow-live-if-configured                 # unified regime + CB/news mood pulse
fxradar docs search "Leitzins" --institution SNB --k 3   # multilingual BM25F + optional --live RRF
fxradar news search "inflation policy rate" --days 7     # allow-listed financial & macro news
fxradar ask "What did the SNB decide?"                   # 5-gate grounded Q&A with receipts
fxradar diagnose-data                                    # external series freshness & lag checks
fxradar verify-ledger                                    # stdlib SHA-256 chain check (435 rows)
```

---

## Track record — frozen test vs live forward record

One table, two columns, same metric code. The left column is the out-of-sample number frozen in
phase 07 (test set 2019+, scored once). The right column is the one no backtest can fake: what the
deployed pipeline actually said, written down before the outcome existed.

<!-- live-record:start -->
| 5-day regime-change forecaster | frozen test · 2019+ · scored once (n = 5,922) | **live forward record** · since 2026-08-17 · 228 resolved of 243 |
|---|---|---|
| PR-AUC ↑ | 0.548 (base rate 0.162) | 0.722 |
| Brier ↓ | 0.102 (base rate 0.136) | 0.017 (base rate 0.043) |
| precision · recall @ 0.22 | 0.45 · 0.59 | 0.29 · 1.00 |
| positive rate | 16% | 2% |

**Since 2026-08-17: live PR-AUC 0.722 / Brier 0.017 on 228 unseen forecasts, vs frozen test PR-AUC 0.548 / Brier 0.102.** Every weekday the pipeline appends its just-published forecasts (one row per pair, newest date only, never backfilled) to an append-only SHA-256 hash-chained ledger (`data/ledger.parquet`) *before* the outcome exists; five trading days later each row is resolved against the regimes that actually arrived and scored with the same code as the frozen test. A model refit starts a new segment — it cannot rewrite this one. Chain ✓ verified · updated 2026-12-10.
<!-- live-record:end -->

**Don't trust us — verify** (standard library only on a fresh clone):

```bash
python scripts/verify_ledger.py     # or: fxradar verify-ledger
cat data/ledger_head.txt
```

Every row since `2026-08-18` hashes the four filtered probabilities, Mondrian split-conformal band (`risk_lo`, `risk_hi` — empirical 2019+ test coverage **91.6%** against a 90% nominal goal), three-model consensus votes, git SHA, and schema tag via `sha256(prev_hash | canonical_json)`. Post-deploy historical queries (`"what did you say on 2026-08-20?"`) cite the row's immutable `row_hash` receipt, whereas pre-deploy dates (`< 2026-08-17`) are explicitly tagged as causal pre-ledger replay.

---

## System Architecture

```mermaid
flowchart LR
    subgraph ingest ["1 · Point-in-Time Ingestion & Daily Pipeline (06:00 UTC)"]
        EXT["Yahoo OHLC · ECB · FRED (+1d/+8d)<br/>CFTC COT (Fri lag) · 191+ CB Docs (17:00 NY)"] --> FEAT["Causal Features &<br/>DocMoodScorer"]
        FEAT --> MODELS["4-State Filtered HMM · XGBoost + Conformal<br/>Calm MLP Siren · BOCPD Consensus"]
        MODELS --> ATOMIC["Crash-Safe Atomic Writes (os.replace)<br/>data/*.parquet · advisor.json · archive.json<br/>SHA-256 Hash-Chained Ledger"]
    end

    subgraph wall ["2 · Production Serving Wall (rust/fxradar-serve)"]
        BUNDLE[("models/bundle_v1.4.0<br/>JSON + ONNX + SHA-256")] --> SELF["Startup Self-Test<br/>302 Goldens (1e-8 / 1e-6)"]
        SELF --> AXUM["axum Service (0.43 ms/row)<br/>/api/score · /api/regimes · /api/treasury<br/>SSRF-Safe Signed Webhooks"]
    end

    subgraph surfaces ["3 · Grounded Surfaces (Read Artifacts Only)"]
        ATOMIC --> LIB["fxradar Python SDK & CLI<br/>HybridRetriever (RRF + Tavily)<br/>RadarChatSession · docs.news · price_exposure"]
        ATOMIC --> APP["Streamlit Console<br/>Zero runtime hmmlearn<br/>Source-tier & mood chips"]
        ATOMIC --> AVATAR["Grounded AI Presenter<br/>Deterministic lanes first<br/>5 Output Gates + Receipts"]
        AXUM --> AVATAR
        AXUM --> APP
    end
```

### The Four Market Models & Consensus

1. **Regimes — 4-State Filtered Gaussian HMM (`fxradar.hmm_model`)**: Fit on `2005–2016` only and evaluated exclusively with the causal forward algorithm (`alpha_t`), never smoothed posteriors. States (`calm`, `trend`, `chop`, `crisis`) are named by a frozen train-era volatility/momentum rule. Benchmarked against statistical jump models and GMM ablations in `fxradar.regime_models` ([`reports/model_lab.md`](reports/model_lab.md)).
2. **5-Day Change Risk — Calibrated XGBoost + Conformal Band (`fxradar.forecaster`, `fxradar.conformal`)**: Estimates the probability that the HMM regime changes within five trading days across time-ordered splits with a 5-day embargo, Platt validation calibration, SHAP top-3 drivers, and per-regime Mondrian split-conformal intervals.
3. **Anomaly Siren — Calm-Era Autoencoder (`fxradar.siren`)**: An `8-3-8` MLP trained solely on confident calm days; scores each day by its reconstruction-error percentile (`0–100`) against train-era calm history (SNB 2015-01-15 and Brexit rank at the top of USD/CHF and GBP/USD history; [`reports/siren_validation.md`](reports/siren_validation.md)).
4. **Second Opinion — Bayesian Online Changepoint Detection (`fxradar.bocpd`)**: From-scratch Adams–MacKay Normal-Inverse-Gamma detector (`hazard = 1/60`) voting alongside HMM crisis probability and trailing 80th-percentile realized volatility (`0/3` to `3/3` stress consensus).

| Forecaster benchmark (frozen 2019+ test, `n = 5,922`, scored once) | PR-AUC ↑ | Precision @ 0.22 | Recall @ 0.22 | Brier ↓ |
|---|---:|---:|---:|---:|
| **XGBoost champion (Platt-calibrated)** | **0.548** | 0.45 | 0.59 | **0.102** |
| HistGradientBoosting (`fxradar.forecaster_models`) | 0.546 | 0.45 | 0.59 | 0.102 |
| Logistic regression (same features) | 0.431 | 0.38 | 0.63 | 0.116 |
| One-feature rule (`days_in_regime > median`) | 0.143 | 0.11 | 0.38 | 0.584 |
| Base rate | 0.162 | 0.16 | 1.00 | 0.136 |

![calibration](reports/forecaster_calibration.png)

### Production Serving Wall (`rust/fxradar-serve`)

The Rust service imports nothing from Python. On startup it verifies SHA-256 hashes for all 9 files in `models/bundle_v1.4.0` and replays **302 golden vectors** from raw price windows through feature extraction, HMM forward filtering, and ONNX models (`max_abs_diff <= 1.9e-13` on features, `3.8e-7` on `change_risk_5d`); any mismatch aborts startup with `exit(1)`.

- **Security & Hardening (`v2.43.0`)**: SHA-256 hashed API keys and `avatar_sessions` in SQLite (raw secret returned once at creation), fixed 32-byte SHA-256 digest comparisons across auth/Stripe/ops/webhook signatures, and dual registration + pre-delivery DNS IP validation on webhooks (`https://` required, redirects disabled, loopback/RFC1918/link-local/metadata ranges blocked).
- **Latency**: `0.43 ms` single-row scoring (`p50 = 0.42 ms`, `p99 = 0.48 ms`, `~2,260 rows/s` single-threaded; [`rust/BENCH.md`](rust/BENCH.md)).

### Grounded AI Presenter, Q&A, Official Documents & Financial News

Both the Rust voice/text presenter (`/api/avatar/*`, [`docs/AGENTIC_SEARCH.md`](docs/AGENTIC_SEARCH.md)) and the Python `RadarChatSession` / Streamlit **Ask** surface follow the same safety architecture:

1. **Raw-utterance guards first**: EN/DE/FR price-direction and personal trade-advice prompts are refused *before* elliptical reference resolution (`"Will EUR/USD rally?"` followed by `"And USD/CHF?"` cannot launder a forecast request).
2. **Deterministic lanes before any LLM**: Market conditions across all 23 covered pairs (with explicit refusals on uncovered currencies such as `TRY`, `NOK`, `CNY`, or commodities — never silently substituting `EUR/USD`), sealed-ledger & archive lookups, `fxradar.scenario` exposure VaR/ES tables, cross-bank mood briefings, wire-deduplicated macro news (`fxradar.docs.news`), and multilingual `HybridRetriever` (`p50 = 0.57 ms` local inverted index + Reciprocal Rank Fusion over allow-listed `TavilyClient`) run deterministically; the LLM is strictly an optional novel-question tail.
3. **Two-tier source isolation & historical `as_of` firewall**: Tier-1 official institutions (`14` G10 central banks + multilateral/statistical agencies in `ALLOWLIST_DOMAINS`) and Tier-2 curated financial news outlets (`13` outlets in `NEWS_ALLOWLIST_DOMAINS`) are strictly separated — `official_fact` never admits commercial news URLs, and `HybridRetriever` makes **zero** live Tavily calls whenever `as_of` is historical (`live_blocked_reason == "historical_as_of"`).
4. **Parametric-memory wall ([`docs/why-we-refuse-the-backtest.md`](docs/why-we-refuse-the-backtest.md))**: Historical central-bank statements (`data/cb/*.json`) are scored exclusively by the memoryless, negation-aware, section-weighted `DocMoodScorer` over SHA-256-pinned lexicons (`data/lexicon/*`). Neural/LLM scorers (`FinBERT`, `claude-haiku-4-5`) enforce `published_at >= 2026-08-17` via `assert_live_only`.
5. **Five post-generation gates (`G1`–`G5`)**: Schema/enum validation, tier-isolated HTTPS domain allowlist, verbatim passage SHA-256 match, direction/advice vocabulary ban, and canonical numeric grounding against published artifacts (blocking user-planted numbers in sycophantic LLM replies).

---

## Honest Negative Results

Negative findings are reported alongside positive metrics rather than tuned away:

- **Mechanical trading strategies lose after realistic costs ([`reports/strategy_eval.md`](reports/strategy_eval.md), [`reports/stress_report.md`](reports/stress_report.md))**: Across 2019+ out-of-sample tests on `fx` with volatility-scaled transaction costs (4–7%/yr drag), net Sharpe ratios are negative across all rules (S1 trend `−1.23`, S2 mean reversion `−1.36`, S3 regime gate `−1.30`, blend `−2.18`; breakeven cost multipliers `0–0.1×`). Only `crypto`'s regime gate posts a modest positive net test Sharpe (`+0.34`, breakeven `1.55×`). This is a risk-weather and research instrument, not an alpha signal.
- **Macro/calendar challenger forecaster shows no frozen lift ([`reports/challenger_eval.md`](reports/challenger_eval.md))**: Adding scheduled FOMC/ECB/SNB/BoE/CPI/NFP countdowns, lagged FRED/VIX/2Y/EPU series, Friday-lagged CFTC COT positioning, Yang-Zhang volatility, and CB lexicon features scored `PR-AUC 0.544 / Brier 0.103` vs the simpler champion's `0.548 / 0.102`. The production bundle stays untouched unless the challenger beats the champion over ≥60 matured live ledger days.
- **Institutional document mood clusters with macro volatility regimes ([`reports/doc_mood_study.md`](reports/doc_mood_study.md))**: Across 191 FOMC/ECB/SNB/BoE statements (`2020–2026`, `1,781` trading days), negation-aware scoring flips 11 negated policy clauses (`5.8%` of statements), and high `regime_shift_pressure` days show a `1.04×` pooled lift in 5-day `|ret_1d|` and `chop`/`crisis` occupancy (`0.357` vs `0.343`). Under a strict 1,000-shuffle **20-trading-day moving-block permutation** placebo, pair-level correlations (`Spearman −0.048` to `+0.053`, `p >= 0.43`) sit inside the autocorrelation-safe null bands, confirming that communication mood is valuable as auditable policy context rather than a standalone short-horizon predictor.
- **Unscheduled peg breaks are unforecastable from price volatility ([`reports/storms/`](reports/storms/))**: Replaying the 15 January 2015 SNB floor removal strictly causally shows pre-shock USD/CHF change risk at `14–23%`; the anomaly siren hits `100` *on* the shock day (detection, not prediction).

---

## Covered Universes (23 Markets)

| Universe | Instruments | Notes | Frozen Out-of-Sample Score |
|---|---|---|---|
| **FX Majors** (`fx`, default) | `EUR/USD · USD/CHF · GBP/USD` | Bundle-locked (`models/bundle_v1.4.0`), 302 Rust golden vectors, primary live ledger since `2026-08-17`. | `PR-AUC 0.548 · Brier 0.102` (`n = 5,922`) |
| **FX G10** (`g10`) | `EUR/USD · USD/JPY · GBP/USD · USD/CAD · AUD/USD · USD/CHF · NZD/USD · EUR/GBP · EUR/JPY · USD/SEK` | Top free-floating BIS 2025 pairs (managed pegs `CNY`, `HKD`, `SGD`, `INR` and floored `EUR/CHF` excluded by construction). | `PR-AUC 0.551 · Brier 0.110` (`n = 19,746`) |
| **EM Majors** (`em`) | `USD/MXN · USD/BRL · USD/ZAR · USD/PLN · USD/RUB` | Free-floating EM majors + flagged post-2022 offshore indicative `USD/RUB` (`USD/TRY` excluded). | `PR-AUC 0.548 · Brier 0.135` (`n = 9,867`) |
| **Crypto Majors** (`crypto`) | `BTC-USD · ETH-USD · XRP-USD · BNB-USD · ADA-USD` | 7-day markets, train `<= 2020`, val `2021–22`, frozen test `2023+`. | `PR-AUC 0.574 · Brier 0.110` (`n = 6,579`) |

---

## Console Surfaces, Real-Time Pulse & Web Performance

- **Automatic Real-Time & Daily Pulse (`src/fxradar/realtime.py`, `fxradar pulse`)**: Combines column-projected regime & 5-day change-risk predictions across all 4 universes with institutional `summarize_mood_briefing`, wire-deduplicated `summarize_news_mood`, and `diagnose_all` into an atomically persisted `data/realtime_pulse.json` (verified by `narrate.check_narration` before write). Automated via `.github/workflows/daily.yml` (06:00 UTC weekdays), `.github/workflows/mood-pulse.yml` (every 4 hours UTC on weekdays, with an explicit `git reset` guard protecting `models/`, `data/ledger*`, and `data/lexicon/`), and `.github/workflows/deploy-fly.yml` (`v*` tag deploys).
- **Shared Zero-Copy/Projected Loaders (`app/perf.py`, Rule 8)**: Streamlit views (`Overview`, `Pairs`, `Advisor`, `Ask`, `Treasury`, `Storms`, `Regime Space`, `Probability Space`, `Model Lab`, `Proof`) share `@st.cache_data` loaders keyed by `(path, mtime_ns, size)` (`file_stamp`), column-projected Parquet reads (`["date", "pair", "close"]`), pre-sorted `O(1)`/`O(log N)` per-pair index slices, concurrent `ThreadPoolExecutor` Rust API polling (`load_api_latest`), and `<1 ms` Overview mood-pulse rendering — with zero runtime `hmmlearn` imports.
- **Single token source (`design/tokens.json`)**: Drives CSS, Plotly, Matplotlib, the ambient WebGL particle orb (`app/orb.py`), and `/widget.js`. `make lint-ui` enforces zero hex colour literals anywhere in `app/`, `src/`, `scripts/`, or `pipelines/` and scans 784 customer strings plus 6 rendered `public/*.html` pages for machinery leaks and direction/advice words.

---

## Configuration & Environment Variables

Every library module, CLI subcommand, and test runs **100% offline by default** with zero API keys. Optional environment variables unlock live enrichment, narration, or Rust service integration:

| Variable | Default | Scope & Behavior |
|---|---|---|
| `TAVILY_API_KEY` | *unset (offline)* | Enables allow-listed live `/search` & `/extract` in `TavilyClient`, `HybridRetriever(..., live=True)`, and `fxradar pulse --allow-live-if-configured` (automatically blocked on historical `as_of`). |
| `ANTHROPIC_API_KEY` | *unset (template)* | Enables optional `claude-haiku-4-5` novel-tail narration/Q&A behind the 5 constitutional output gates; deterministic templates run when unset. |
| `NEBIUS_API_KEY` | *unset (rules)* | Optional Token Factory enum-slip router fallback on the Ask surface (`allow_redirects=False`); rules handle all standard intents without a key. |
| `FXRADAR_API_URL` | *unset (parquet)* | Points Streamlit (`app/perf.py:load_api_latest`) at a live `fxradar-serve` Rust endpoint (`http://localhost:8080`) for concurrent real-time scoring cards. |
| `FXRADAR_ASK_ADVICE` | `0` *(off)* | Set to `1` to attach the deterministic `data/decision_table.json` hedge/wait/ladder panel on refused trade-advice prompts. |
| `FXRADAR_DATA_DIR` | `data/` | Overrides artifact root directory (also configurable per call via `--data-dir` or `data_dir=`). |
| `FLY_API_TOKEN` | *unset (skip)* | Used by `.github/workflows/deploy-fly.yml` on `v*` tags to deploy `presenter.toml` and `app.toml` (gracefully skipped when unset). |

---

## Developer Commands & Repository Layout

```bash
make setup           # create .venv, install pinned requirements + editable fxradar package
make lint            # ruff + black + make lint-ui (hex & static HTML/vocabulary gates)
make test-fast       # full pytest suite in parallel via pytest-xdist (offline, socket-blocked)
make check-all       # lint + test-fast + eval-ci + verify-ledger + Rust test/clippy/selftest
make pipeline        # run daily artifact refresh locally
make docs-mood       # score official documents & print institutional mood briefing
make doc-mood-study  # regenerate reports/doc_mood_study.md (block-permutation study)
make diagnose-data   # run point-in-time external series health & lag diagnostics
make run             # launch Streamlit dashboard on :8501
```

Run the Rust service directly:

```bash
cd rust/fxradar-serve
cargo run --release --bin selftest -- ../../models/bundle_v1.4.0
cargo run --release --bin fxradar-serve -- --bundle ../../models/bundle_v1.4.0 --data-dir ../../data
```

```text
src/fxradar/         Typed Python package: docs/, external/, qa/, ask/, realtime.py, scenario.py,
                     advisor.py, archive.py, cli.py, features.py, hmm_model.py, forecaster.py,
                     conformal.py, siren.py, bocpd.py, ledger.py, treasury.py (PEP 561 py.typed)
rust/fxradar-serve/  Standalone axum production server, ONNX/HMM parity gate, alerts, avatar brain
app/                 Streamlit router, shared perf.py cache/poller, and artifact-only views
pipelines/           run_daily.py — scheduled weekday pipeline with crash-safe atomic writes
data/                Committed Parquet/JSON artifacts, 191+ official CB statements, hash-chained ledger
models/              Frozen champion weights & models/bundle_v1.4.0 (manifest + SHA-256 + 302 goldens)
reports/             Frozen & live validation scoreboards, calibration plots, doc_mood_study.md
docs/                LIBRARY.md, PRE_RELEASE_PR_AUDIT_2026_11.md, AGENTIC_SEARCH.md, AUDIT_2026_11.md
tests/               710+ Python tests + 154 Rust unit/integration tests (offline, deterministic)
```

---

## Documentation Index

- **Python Library & CLI Reference**: [`docs/LIBRARY.md`](docs/LIBRARY.md)
- **Pre-Release Staff Engineering PR Audit (`v2.43.0`)**: [`docs/PRE_RELEASE_PR_AUDIT_2026_11.md`](docs/PRE_RELEASE_PR_AUDIT_2026_11.md)
- **Grounded Q&A & Voice Presenter Architecture**: [`docs/AGENTIC_SEARCH.md`](docs/AGENTIC_SEARCH.md) · [`docs/AVATAR.md`](docs/AVATAR.md)
- **2026-11 System Audit & Remediation Map**: [`docs/AUDIT_2026_11.md`](docs/AUDIT_2026_11.md)
- **Empirical Studies & Validation**: [`reports/doc_mood_study.md`](reports/doc_mood_study.md) · [`reports/forecaster_eval.md`](reports/forecaster_eval.md) · [`reports/hmm_validation.md`](reports/hmm_validation.md) · [`reports/strategy_eval.md`](reports/strategy_eval.md) · [`docs/CB_INDEX.md`](docs/CB_INDEX.md) · [`docs/why-we-refuse-the-backtest.md`](docs/why-we-refuse-the-backtest.md)
- **REST API, Treasury & Deployment**: [`docs/API.md`](docs/API.md) · [`docs/TREASURY.md`](docs/TREASURY.md) · [`docs/DEPLOY_ORACLE.md`](docs/DEPLOY_ORACLE.md) · [`docs/DEPLOY_CLOUD_RUN.md`](docs/DEPLOY_CLOUD_RUN.md)

---

**Educational tool. Not investment advice.**
