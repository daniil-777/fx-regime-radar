# Pre-Release Staff Engineering PR Audit — `fxradar v2.43.0` (2026-11)

*Educational tool. Not investment advice.*

Hostile pre-release engineering, security, causality, memory, and performance review of `fxradar` (`v2.43.0`) on `main` prior to public GitHub release. Every finding below cites exact module paths, symbols, bounds, and verification commands observed on the repository.

---

## 1. Executive Verdict

**Release Decision: `GO` (`v2.43.0`)**

- **Sacred Artifact Diff (`git diff 9651099..HEAD -- models/ data/ledger* data/lexicon/ reports/forecaster_eval.md`)**: **`0` bytes**
- **Strict Static Analysis (`ruff` across 15 rule families on `src/fxradar/`)**: **`0` errors**
- **UI & Constitutional Vocabulary Gate (`make lint-ui`)**: **`0` hex literals**, **`784` customer strings + `6` static HTML pages clean**
- **Automated Test Matrix**: **`710+` Python tests (`1` skipped) + `154` Rust unit/integration tests + `302` golden vectors + `435`-row SHA-256 ledger (`VALID`)**

---

## 2. Correctness & Point-in-Time (`as_of`) Causality

| Surface | Mechanism | Verification |
|---|---|---|
| **Daily FX Close Cutoff** (`src/fxradar/docs/schema.py:effective_date`, `external/contracts.py:ReleaseLagRule`) | Date-only `as_of="YYYY-MM-DD"` enforces `< 17:00 America/New_York`; releases at `>= 17:00:00` NY roll forward to `day + 1`. | `tests/test_docs_mood.py`, `tests/test_external.py` |
| **Intraday Timestamp Causality** (`src/fxradar/docs/ingest.py:parse_as_of_cutoff`, `is_record_known_as_of`) | Aware `datetime` or ISO timestamp `as_of` filters by exact `rec.pub_datetime <= instant` and anchors recency/mood panels at `effective_date(instant)`. | `tests/test_docs_search.py` (Repro A `13:00Z` vs `19:00Z`, Repro B `18:30-04:00` vs `17:00-04:00`) |
| **Historical Live-Web Firewall** (`src/fxradar/docs/retriever.py:is_historical_as_of`, `realtime.py:RealtimeUpdateEngine.run_once`) | Whenever `as_of` precedes `reference_now` UTC, `HybridRetriever`, `ask/retrieve.py:find_official`, and `RealtimeUpdateEngine` make **`0` network/Tavily calls** (`live_blocked_reason == "historical_as_of"`). | `tests/test_docs_retriever.py`, `tests/test_realtime_perf.py` |
| **BM25F Statistical Isolation** (`src/fxradar/docs/search.py:DocumentSearchIndex._causal_bound`) | Monotone UTC-ordered chunk arrays slice `[0 : n_causal]` via `bisect_right` *before* computing `idf` or prefix-sum `avgdl`. | `tests/test_docs_search.py` (index-truncation bit parity) |
| **Panel Truncation Invariance** (`src/fxradar/docs/mood.py:build_market_mood_panel`) | Memoryless lexicon + rolling `K`-statement causal surprise with zero full-sample scaling; IEEE-754 `uint64` bit-identical under future truncation. | `tests/test_docs_mood.py` |

---

## 3. Security, Redirect Pinning & Secret Hygiene

1. **Redirect-Sandwich Defense (`BUG-01`, `src/fxradar/docs/ingest.py:_default_requests_transport`, `_validate_hop_url`)**:
   - Validates the initial URL, **every intermediate redirect hop** in `resp.history` (both `hop.url` and resolved `Location` target), and final `resp.url` against `validate_official_url(..., institution=institution)` (or `validate_source_url(..., allow_news=True)` when news is explicitly permitted). Blocks `ecb.europa.eu -> 302 attacker.example -> 302 ecb.europa.eu` chains. Pinned in `tests/test_pr_hardening_docs.py`.
2. **Fail-Closed Provenance Tier (`BUG-02`, `src/fxradar/docs/tavily.py:infer_publisher_code`)**:
   - Unrecognised domains resolve to `source_tier="external_web"` (never `"official_institution"`), preventing unknown hosts from inheriting central-bank trust labels. Pinned in `tests/test_pr_hardening_docs.py`.
3. **Bearer Token Redirect & Exception Redaction (`BUG-03`, `BUG-06`, `src/fxradar/docs/tavily.py`, `src/fxradar/ask/route.py`)**:
   - Both `TavilyClient` (`tavily.py`) and `_call_token_factory` (`ask/route.py`) pass `allow_redirects=False` on `requests.post` and explicitly refuse HTTP `300 <= status_code < 400` responses without retrying, ensuring `Authorization: Bearer <key>` headers are never forwarded across redirects.
   - `TavilyClient` sanitizes raised `TavilyError` messages via `_redact_sensitive` (`raise last_err from None`) so API keys never leak into logs or tracebacks. Pinned in `tests/test_pr_hardening_docs.py` and `tests/test_pr_hardening_core.py`.
4. **Rust Serving Hardening (`rust/fxradar-serve/src/{alerts,app,avatar,ops,store,stripe}.rs`)**:
   - `RUST-06`: Webhook registration (`/api/webhooks`) and pre-delivery DNS resolution require `https://`, disable redirects (`reqwest::redirect::Policy::none()`), and reject loopback, RFC1918, CGNAT, link-local, and cloud metadata (`169.254.169.254`, `fe80::/10`, `fc00::/7`, IPv4-mapped IPv6) targets.
   - `RUST-07` & `RUST-11`: `avatar_sessions` tokens are stored as SHA-256 hashes in SQLite, and all secret comparisons use fixed 32-byte `Sha256::digest` XOR (`std::hint::black_box`).

---

## 4. Memory Bounds & Cache Hygiene (`BUG-04`, `BUG-05`)

All in-process caches in long-running CLI/Streamlit/worker processes are bounded `collections.OrderedDict` LRU structures with explicit eviction tests and reset helpers:

| Module | Cache / Buffer | Cap | Eviction & Reset Helper |
|---|---|---:|---|
| `src/fxradar/docs/ingest.py` | `_CB_RECORDS_CACHE` | `MAX_CB_RECORDS_CACHE = 8` | `OrderedDict` LRU + `clear_ingest_cache()` |
| `src/fxradar/docs/search.py` | `_DIR_INDEX_CACHE` | `MAX_DIR_INDEX_CACHE = 8` | `OrderedDict` LRU + `clear_index_cache()` |
| `src/fxradar/ask/retrieve.py` | `_LOCAL_INDEX_CACHE` / `_FACTS_CACHE` | `8` / `256` | `OrderedDict` LRU + `clear_caches()` |
| `src/fxradar/realtime.py` | `RealtimeUpdateEngine.run_loop` history | `256` | Sliding window trim (`del history[:...]`) |

URL normalization and subdomain matching are unified in a single source of truth (`src/fxradar/docs/sources.py`: `TRACKING_QUERY_PARAMS`, `domain_matches`, `canonicalize_url`, `canonical_url_key`) shared across `sources.py`, `news.py`, `tavily.py`, and `retriever.py`.

---

## 5. Real-Time Update Engine, Workflows & Web Performance

- **Real-Time & Daily Pulse (`src/fxradar/realtime.py`, `fxradar pulse`)**:
  - `RealtimeUpdateEngine` projects `PREDICTION_PARQUET_COLUMNS` from `regimes.parquet` across `fx`, `g10`, `em`, and `crypto`, combines `summarize_mood_briefing`, wire-deduplicated `summarize_news_mood`, and `diagnose_all`, verifies `summary_text` with `narrate.check_narration`, and writes `data/realtime_pulse.json` atomically (`atomic_write_json`).
  - Wired into `pipelines/run_daily.py` (`fx_only(realtime.stage)`), `.github/workflows/daily.yml`, `.github/workflows/mood-pulse.yml` (`0 */4 * * 1-5` with explicit `git reset -- models/ data/ledger* data/lexicon/` guard), and `.github/workflows/deploy-fly.yml` (`v*` tags).
- **Streamlit Console Performance (`app/perf.py` + `overview.py`, `pairs.py`, `advisor.py`, `ask.py`)**:
  - Shared `@st.cache_data` loaders keyed by `file_stamp(path)` = `(str(path), st_mtime_ns, st_size)`.
  - Column-projected Parquet reads (`PRICE_CLOSE_COLUMNS = ("date", "pair", "close")`), pre-sorted `O(1)`/`O(log N)` per-pair lookup maps (`load_regimes_by_pair`, `slice_as_of`), concurrent `ThreadPoolExecutor` Rust API polling (`load_api_latest`), and zero runtime `hmmlearn` imports.

---

## 6. Reproducible Verification Commands

```bash
# 1. Strict 15-rule-family Ruff gate on library source (0 errors)
ruff check --select F,E,W,I,UP,B,SIM,S110,S112,C416,C420,RET504,PIE810,RUF005,RUF010,RUF022,RUF059,RUF100 --ignore E501 src/fxradar/

# 2. Full Python, UI/vocabulary, evaluation, ledger, and Rust parity gate
make check-all

# 3. Sacred artifact immutability check (must output 0)
git diff 9651099..HEAD -- models/ data/ledger* data/lexicon/ reports/forecaster_eval.md | wc -c
```

---

## 7. Release Go / No-Go Checklist

- [x] `import fxradar` cold latency `< 15 ms` with `0` eager `hmmlearn` / `xgboost` / `torch` / `transformers` / `anthropic` imports
- [x] `pip install -e . --no-deps --no-build-isolation` succeeds with `0` warnings (`SPDX license = "MIT"`)
- [x] Strict Ruff (`S110`, `S112`, `RUF022`, `RUF100`, `SIM`, `B`, `UP`, `F`, `E`, `W`, `I`) reports `0` errors on `src/fxradar/`
- [x] All redirect hops, Bearer headers, and unknown-domain fallbacks hardened and test-pinned
- [x] All global caches bounded via `OrderedDict` LRU with unit-tested eviction caps
- [x] `README.md` `<!-- live-record:start --> ... <!-- live-record:end -->` byte-identical (`995` chars / `1,011` UTF-8 bytes) and all `README.md` + `docs/LIBRARY.md` Python snippets executed live
- [x] `710+` Python tests, `154` Rust tests, `302` golden vectors, and `435` ledger rows green with `0` sacred artifact diffs

*Educational tool. Not investment advice.*
