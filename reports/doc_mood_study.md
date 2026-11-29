# Document Mood & Regime-Shift Pressure — Offline Empirical Study

*Educational tool. Not investment advice.*

## 1. Study Scope & Causal Design

- **Official Corpus**: **191** central-bank statements (`data/cb/*.json`, spanning `2020-01-29` through `2026-11-05`) scored solely by the memoryless, negation-aware, section-weighted `DocMoodScorer` (`fxradar.docs.mood`). Pretrained neural/LLM models (`FinBERT`, `claude-haiku-4-5`) are excluded from historical evaluation by the `2026-08-17` parametric-memory wall.
- **Point-in-Time Alignment**: Every document enters the daily mood panel at the first `17:00 America/New_York` FX close after publication (`effective_date <= t`) across **1781** trading days (`2020-01-23` to `2026-11-26`).
- **Strictly Non-Directional Outcomes (`t+1 .. t+5`)**: 5-day forward mean absolute daily return magnitude (`|ret_1d|` in basis points/day) and 5-day forward occupancy/entry into `chop` or `crisis` regimes. Signed returns and price levels are never modeled or tested.
- **Autocorrelation-Safe Placebo**: Moving-block permutation (`1000` shuffles of `20`-trading-day blocks, seed `202611`) preserves serial persistence in both policy mood and realized volatility while testing the null of no temporal relationship.

## 2. Corpus & Negation-Aware Discourse Diagnostics

- Statements containing negated hawkish/dovish clauses (`<= 3` tokens): **11 / 191** (5.8%), totalling **11** polarity-flipped phrase hits; mean absolute shift vs unweighted `cb_lexicon` tone = **0.074**.

| Institution | Statements | First Effective Date | Latest Effective Date | Mean Tone | SD Tone | Mean Uncertainty | Mean Financial Stress |
|---|---:|---|---|---:|---:|---:|---:|
| FOMC | 57 | 2020-01-29 | 2026-10-28 | +0.445 | 0.490 | 0.0147 | 0.000 |
| ECB | 55 | 2020-01-23 | 2026-10-29 | -0.177 | 0.600 | 0.0068 | 0.055 |
| SNB | 27 | 2020-03-19 | 2026-09-24 | -0.108 | 0.323 | 0.0194 | 0.003 |
| BOE | 52 | 2020-01-30 | 2026-11-05 | +0.037 | 0.413 | 0.0141 | 0.000 |

## 3. Daily Point-in-Time `regime_shift_pressure` vs 5-Day Volatility & Stress Regimes

| Pair | Trading Days | Spearman(Pressure, 5d \|ret\|) | 95% Block-Placebo Band | p-val (vol) | High−Low 5d \|ret\| (bps/d) | Spearman(Pressure, 5d chop/crisis) | 95% Block-Placebo Band | p-val (stress) | High−Low Stress Rate |
|---|---:|---:|---|---:|---:|---:|---|---:|---:|
| EURUSD | 1776 | +0.031 | [-0.112, +0.114] | 0.585 | +1.86 bps | +0.053 | [-0.132, +0.134] | 0.433 | +0.075 |
| USDCHF | 1776 | +0.018 | [-0.102, +0.094] | 0.704 | +2.61 bps | -0.001 | [-0.137, +0.134] | 0.991 | -0.001 |
| GBPUSD | 1776 | -0.006 | [-0.116, +0.105] | 0.904 | +0.31 bps | -0.048 | [-0.126, +0.132] | 0.448 | -0.034 |

Pooled across all 3 pairs (`n = 5328` pair-days): high-pressure days exhibit a 5-day `chop`/`crisis` rate of **0.357** vs **0.343** on low-pressure days (lift ratio **1.04x**), and forward `|ret_1d|` lift ratio **1.04x** (pooled Spearman vs vol `+0.015`, dispersion vs regime flip `+0.019`).

## 4. Honest Empirical Reading & Limitations

1. **Volatility & Regime Persistence**: Both central-bank uncertainty/dispersion and currency volatility cluster across macro episodes (notably March 2020 COVID stress and the 2022–2023 inflation/tightening cycle). Under strict 20-day moving-block permutation, the 95% null bands are substantially wider than naive iid day-shuffle bands because low-frequency macro regimes drive both communication tone dispersion and realized FX ranges.
2. **Role in the System**: `regime_shift_pressure`, `policy_dispersion`, and `uncertainty_pulse` provide interpretable, causal macro context around volatility backdrop and cross-bank policy divergence. Where a pair-level statistic lies inside its 20-day block-permutation band (`p >= 0.05`), incremental predictive power beyond slow-moving volatility clustering is modest on a ~6.8-year sample of ~191 statements.
3. **Constitutional Boundary**: Production champion models (`models/bundle_v1.4.0`) remain untouched. Document mood features serve operator diagnostics, grounded Q&A provenance, and challenger volatility/regime research — never directional forecasts or trading advice.

*Educational tool. Not investment advice.*
