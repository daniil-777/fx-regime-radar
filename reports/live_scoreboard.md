# Live scoreboard — forward forecasts scored after maturity

Only rows whose 5-trading-day window has completed are scored; each model version is a
separate segment so a refit can never launder an earlier record. Metrics appear at 20 resolved rows; null means not yet defined, never 0.

Frozen test (2019+, scored once): PR-AUC 0.548 · Brier 0.102 (base rate 0.136) · n = 5922

| model version | family | since | through | forecasts | resolved | Brier ↓ | base-rate Brier | PR-AUC ↑ | precision | recall |
|---|---|---|---|---|---|---|---|---|---|---|
| `hmm=0.4.0|fc=1.1.0|siren=1.2.0` | champion | 2026-08-17 | 2026-12-23 | 270 | 255 | 0.039 | 0.065 | 0.489 | 0.43 | 0.64 |
| `challenger=1.0.0` | challenger | 2026-08-18 | 2026-12-23 | 267 | 252 | 0.042 | 0.066 | 0.495 | 0.42 | 0.71 |
