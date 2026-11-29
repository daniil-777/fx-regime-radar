# `fxradar` Python Library & CLI Reference (`v2.42.0`)

*Educational tool. Not investment advice.*

`fxradar` is a PEP 561 typed (`src/fxradar/py.typed`), lazy-imported Python 3.11+ library for **point-in-time central-bank document understanding & communication mood**, **deterministic hybrid official-document search**, **multi-turn receipt-backed grounded Q&A**, **regime-conditional FX exposure risk pricing**, and **causal market-regime diagnostics**.

---

## 1. Installation & Lazy-Import Guarantees

```bash
# Core runtime + CLI entrypoint (`fxradar`)
pip install -r requirements.txt
pip install -e .

# Optional extras: developer tooling (`pytest`, `ruff`, `black`) or post-deploy NLP (`transformers`, `torch`, `pypdf`)
pip install -e ".[dev]"
pip install -e ".[nlp]"
```

### Fast, Heavy-Dependency-Free Import (`PEP 562`)

`import fxradar` executes in **`<20 ms`** on cold start and pulls **zero** heavy ML or LLM packages (`hmmlearn`, `xgboost`, `torch`, `transformers`, `anthropic`) into `sys.modules`. Subpackages and top-level symbols load on demand via `fxradar.__getattr__`:

| Top-Level Attribute | Resolved Module / Symbol | Purpose |
|---|---|---|
| `fxradar.__version__` | `"2.42.0"` | Package version (aligned across `pyproject.toml`, Python, and Rust `Cargo.toml`) |
| `fxradar.docs` | `fxradar.docs` | Official document ingestion, discourse chunking, policy fact extraction, mood, briefing, search |
| `fxradar.mood` | `fxradar.docs.mood` | Negation-aware `DocMoodScorer` & truncation-invariant `build_market_mood_panel` |
| `fxradar.external` | `fxradar.external` | Atomic writers (`os.replace`), `PoliteHttpClient` (`304` cache), `ReleaseLagRule`, `diagnose_all` |
| `fxradar.qa` | `fxradar.qa` | Stateful multi-turn `RadarChatSession` and 5-gate verifier (`fxradar.qa.gates`) |
| `fxradar.ask` | `fxradar.ask` | Deterministic 23-market routing, offline/Tavily official retrieval, 5-gate card renderer |
| `fxradar.scenario` | `fxradar.scenario` | Regime-conditional VaR / Expected Shortfall & tranche calculator (`price_exposure`) |
| `fxradar.archive` | `fxradar.archive` | Bounded historical aggregates & sealed-ledger date lookup (`lookup_historical`) |
| `fxradar.advisor` | `fxradar.advisor` | Market Stability Index, regime durability, risk-budget sizing, and gated `advisor.answer` |
| `fxradar.cli` | `fxradar.cli` | 6-subcommand CLI (`fxradar` / `python -m fxradar`) |
| Convenience classes/functions | `DocumentRecord`, `DocMoodReading`, `DocMoodScorer`, `DocumentSearchIndex`, `MarketMoodComposite`, `SearchHit`, `build_market_mood_panel`, `latest_market_mood`, `RadarChatSession`, `ChatTurnResponse`, `price_exposure`, `diagnose_all` | Direct top-level imports (`from fxradar import RadarChatSession, DocumentSearchIndex, ...`) |

---

## 2. Constitutional Guarantees Across Every Module

1. **Strict Point-in-Time (`as_of`) Causality**:
   - **Date-only `as_of="YYYY-MM-DD"`** enforces the **`17:00 America/New_York` FX daily close rule** (`effective_date(published_at) <= as_of`): any statement published at or after `17:00` New York time rolls forward to the next session (`day + 1`), preventing post-close leakage onto day `t`.
   - **Timestamp `as_of` (`datetime` or ISO `"2025-06-05T13:00:00+00:00"`)** enforces exact instant causality (`record.pub_datetime <= parsed_as_of_dt`) and anchors recency/panel dates at `effective_date(parsed_as_of_dt)`.
   - **Search `idf` & `avgdl` isolation**: `DocumentSearchIndex.search(..., as_of=...)` slices the causal document prefix in `O(log N)` *before* computing BM25F inverse document frequencies or average field lengths — future documents never perturb historical scores even in the 12th decimal place.
2. **Parametric-Memory Wall (`2026-08-17`)**:
   - Pretrained neural/LLM models (`score_live_finbert`, `score_live_llm`) call `assert_live_only(record)` and raise `LiveOnlyError` on any document published before `2026-08-17`. Historical panels use only the memoryless `DocMoodScorer` over SHA-256-verified lexicons (`data/lexicon/*`).
3. **Zero Price Direction, Zero Unverified Numbers**:
   - Every authored summary (`summarize_mood_briefing`, `price_exposure`, `advisor.answer`, `RadarChatSession.ask`) is verified against the 62-word direction ban, trade-advice ban, and canonical numeric grounding (`fxradar.qa.gates.run_all_gates`). Every quote carries a verbatim SHA-256 receipt.

---

## 3. `fxradar.docs` — Document Understanding, Causal Mood & Search

### 3.1 Core Data Contracts (`fxradar.docs.schema`)

All records are `@dataclass(frozen=True)` and verify content SHA-256 hashes on construction (`__post_init__`):

- **`effective_date(published_at: str | datetime) -> pd.Timestamp`**: Maps an aware timestamp to the first calendar date whose `17:00 America/New_York` close follows publication (`>= 17:00:00` NY maps to `day + 1`).
- **`DocumentRecord`**: `(doc_id, institution, doc_type, title, url, domain, published_at, fetched_at, text, sha256, raw_doc_type="", source_tier="official_institution", etag=None, last_modified=None, artifact_path="data/cb")`. Helpers: `.pub_datetime`, `.effective_timestamp`, `.effective_date_str`, `.is_post_deploy()`, `.from_cb_doc(mapping)`, `.from_dict(mapping)`, `.to_provenance(as_of=None)`.
- **`SemanticSection`**: `(section_id, doc_id, section_type, index, text, char_start, char_end, token_count, confidence)` where `section_type` is one of `SECTION_TYPES`:
  `("decision", "inflation", "growth_labor", "financial_stability", "forward_guidance", "dissent_vote", "boilerplate")`.
- **`ContextualChunk`**: Pairs `context_header` (`"[ECB | monetary_policy_statement | 2026-10-29 | decision]"`) with verbatim `passage`, `passage_sha256`, `doc_sha256`, and exact `[char_start, char_end]` offsets into `doc.text`.
- **`ExtractedFact`**: `(fact_type, value, unit, raw_span, section_type, char_start, char_end, attributes)` across `FACT_TYPES`:
  `("rate_level", "rate_move_bps", "vote_split", "currency_mention", "pair_mention", "policy_horizon")`.
- **`DocMoodReading`**: Per-document reading (`tone` in `[-1, 1]`, `raw_lexicon_tone`, `uncertainty`, `stress_score`, `guidance_tilt`, `negated_hawk_count`, `negated_dove_count`, `section_tones`, `stance_label` in `{"hawkish", "dovish", "neutral"}`, `.chip_text`).
- **`MarketMoodComposite`**: Point-in-time cross-bank reading (`date`, `mood_index` `0..100`, `policy_dispersion`, `uncertainty_pulse`, `regime_shift_pressure` `0..1`, `aggregate_tone`, `mean_abs_surprise`, `active_banks`, `bank_tones`, `bank_surprises`).
- **`SearchHit`**: Ranked hit (`rank`, `score`, `bm25_score`, `ngram_score`, `recency_score`, `doc_id`, `institution`, `published_at`, `effective_date`, `section`, `context_header`, `passage`, `sha256`, `passage_sha256`, `mood: DocMoodReading | None`, `.to_provenance()`).

### 3.2 Ingestion & Discourse Understanding (`sources`, `ingest`, `understand`)

- **Allow-listed Official Publishers (`INSTITUTIONS`)**: `FOMC` (`federalreserve.gov`), `ECB` (`ecb.europa.eu`), `SNB` (`snb.ch`), `BOE` (`bankofengland.co.uk`), `BIS` (`bis.org`), `IMF` (`imf.org`), `EUROSTAT` (`ec.europa.eu`), `BLS` (`bls.gov`), `BEA` (`bea.gov`). Non-HTTPS or non-allowlisted URLs raise `DisallowedSourceError`.
- **`load_all_documents(*, cb_dir=..., docs_dir=..., as_of=None) -> list[DocumentRecord]`**: Loads committed `data/cb/*.json` and `data/docs/*.json` records with optional date or exact-timestamp `as_of` filtering.
- **`segment_document(record: DocumentRecord) -> list[SemanticSection]`**
- **`chunk_document(record: DocumentRecord, *, max_chars: int = 900, include_boilerplate: bool = False) -> list[ContextualChunk]`**
- **`extract_facts(record: DocumentRecord) -> list[ExtractedFact]`**

```python
from fxradar.docs import chunk_document, extract_facts, load_all_documents, segment_document

docs = load_all_documents(as_of="2026-11-05")
rec = docs[-1]

sections = segment_document(rec)
chunks = chunk_document(rec, max_chars=600)
facts = extract_facts(rec)

for fact in facts[:4]:
    print(f"{rec.doc_id} [{fact.section_type}] {fact.fact_type}={fact.value} {fact.unit} ({fact.raw_span!r})")
```

### 3.3 Negation-Aware Mood, Daily Panel & Executive Briefing (`mood`, `briefing`)

- **`DocMoodScorer().score_document(record) -> DocMoodReading`**: Inspects a 3-token window preceding every hawkish/dovish phrase (`not`, `no`, `unlikely`, `without`, `refrain from`, `rule out`, `pause`, `hold`, contractions) with a double-negation guard (`cannot rule out`), weighting `decision` (`1.50×`) and `forward_guidance` (`1.35×`) above `dissent_vote` (`0.60×`) and zeroing `boilerplate` (`0.00×`).
- **`build_market_mood_panel(docs, dates, *, k_surprise: int = 4, half_life_days: float = 14.0, scorer=None) -> pd.DataFrame`**: Produces 27 strictly causal daily columns (`mood_index`, `policy_dispersion`, `uncertainty_pulse`, `regime_shift_pressure`, plus per-bank `mood_<bank>_{tone,surprise,uncertainty,stress,days_since}`) — proven IEEE-754 `uint64` bit-for-bit truncation invariant.
- **`latest_market_mood(panel: pd.DataFrame) -> MarketMoodComposite | None`**
- **`summarize_mood_briefing(docs=None, *, as_of=None, institutions=None, scorer=None) -> MoodBriefing`**: Cross-bank stance comparison (`MoodBriefing.institutions` of `InstitutionBrief`, `dispersion_alert`, `by_institution("ECB")`, `compare_institutions("FOMC", "ECB")`, `summary_text`, `provenance`).

```python
import pandas as pd
from fxradar.docs import (
    DocMoodScorer,
    build_market_mood_panel,
    latest_market_mood,
    load_all_documents,
    summarize_mood_briefing,
)

docs = load_all_documents(as_of="2026-11-05")
scorer = DocMoodScorer()
reading = scorer.score_document(docs[-1])
print(reading.doc_id, reading.chip_text, reading.section_tone_map())

panel = build_market_mood_panel(docs, pd.bdate_range("2026-01-01", "2026-11-05"))
latest = latest_market_mood(panel)
print(latest.date, latest.mood_index, latest.policy_dispersion, latest.regime_shift_pressure)

briefing = summarize_mood_briefing(docs, as_of="2026-11-05")
print(briefing.summary_text)
print(briefing.compare_institutions("FOMC", "ECB"))
```

### 3.4 Sub-Millisecond Point-in-Time Hybrid Search (`fxradar.docs.search`)

`DocumentSearchIndex` combines BM25F across three fields (`context_header`, `section_type`, `passage`), character 4-gram overlap, and exponential causal recency (`p50 = 0.57 ms`, `p95 = 1.18 ms` across 191 central-bank statements on APFS):

```python
from fxradar.docs import DocumentSearchIndex

index = DocumentSearchIndex.from_directories()  # cached by directory mtime

# Date-only as_of enforces the 17:00 America/New_York close rule:
hits_day = index.search(
    "inflation balance sheet",
    institution="ECB",
    section="decision",
    as_of="2026-10-30",
    top_k=3,
)

# Timestamp as_of enforces exact instant causality (pub_datetime <= as_of):
hits_intraday = index.search(
    "monetary policy decision",
    institution="ECB",
    as_of="2025-06-05T13:00:00+00:00",
    window="90d",
    top_k=3,
)

for h in hits_day:
    print(h.rank, h.doc_id, h.section, h.mood.chip_text if h.mood else "", h.passage_sha256[:12])
```

---

## 4. `fxradar.qa` & `fxradar.ask` — Multi-Turn Grounded Q&A & Gates

### 4.1 Stateful Multi-Turn Chat (`RadarChatSession`)

```python
from fxradar.qa import RadarChatSession

session = RadarChatSession(as_of="2026-11-26")

# 1. Market conditions across any of the 23 covered pairs (fx / g10 / em / crypto)
r1 = session.ask("What is the current regime on EUR/USD?")
# 2. Elliptical follow-up inherits the active intent cleanly
r2 = session.ask("And USD/JPY?")
# 3. Sealed post-deploy ledger lookup (returns immutable row_hash receipt)
r3 = session.ask("What did you say about EUR/USD on 2026-08-20?")
# 4. Official central-bank communication + extracted facts + mood
r4 = session.ask("What did the SNB decide?")
# 5. Cross-bank institutional mood & policy dispersion
r5 = session.ask("What is the central bank mood?")
# 6. Regime-conditional exposure pricing
r6 = session.ask("Price €500,000 exposure in CHF over 4 weeks")
# 7. Direction/advice guardrail triggers BEFORE reference resolution (session state untouched)
r7 = session.ask("And should I buy now?")

for r in (r1, r2, r3, r4, r5, r6, r7):
    assert r.gate_report.passed
    print(f"[{r.turn_index}:{r.route}] {r.text}")
```

**`ChatTurnResponse` fields**:
- `turn_index: int`, `raw_question: str`, `resolved_question: str`, `route: str` (in `CHAT_ROUTES`)
- `text: str`, `quote: str` (verbatim official passage when `route == "official_fact"`)
- `pair: str | None`, `institution: str | None`, `section: str`
- `doc_mood: dict | None`, `facts: list[dict]`, `scenario: dict | None`, `archive_hit: dict | None`
- `provenance: list[dict]` (schema-validated via `answer_packs.validate_provenance`), `receipts: list[str]`
- `gate_report: GateReport`, `disclaimer: str`

### 4.2 Constitutional 5-Gate Verifier (`fxradar.qa.gates`)

Use `fxradar.qa.gates` directly whenever validating custom narration or external LLM output:

```python
from fxradar.qa.gates import detect_question_violation, run_all_gates

# Pre-generation raw-input check (catches EN / DE / FR direction & advice framings)
assert detect_question_violation("Wird EUR/USD morgen steigen?") == "direction"
assert detect_question_violation("What is the 5-day change risk on EUR/USD?") is None

# Post-generation 5-gate verification (G1 schema/route, G2 domain, G3 quote sha256, G4 direction/advice, G5 numbers)
snap = {"pair": "EURUSD", "regime": "calm", "change_risk_5d": 0.06, "stability": 84}
report = run_all_gates(
    "EUR/USD is in calm conditions with 6% five-day change risk and stability 84 of 100.",
    allowed_sources=[snap],
    route_kind="conditions",
)
assert report.passed
```

### 4.3 Deterministic Single-Turn Ask Surface (`fxradar.ask`)

- **`fxradar.ask.rules.resolve_market_mention(question: str) -> MarketResolution`**: Resolves all 23 covered pairs (`status="covered"`, `pair`, `universe`, `label`), flags named uncovered currencies/commodities (`status="uncovered"`, e.g. `TRY`, `NOK`, `CNY`, `XAU`/`gold`), or returns `status="none"`.
- **`fxradar.ask.retrieve.find_official(route, day, *, query="", as_of=None, cb_dir=None, search=None, extract=None) -> Evidence | None`**: Searches local `data/cb/*.json` deterministically via `DocumentSearchIndex` + `DocMoodScorer` + `extract_facts` (zero API keys required), falling back to allow-listed Tavily search only when configured.
- **`fxradar.ask.render.answer(question, stats, *, pair="EURUSD", ...) -> Card`**: Produces a 5-gate-checked UI card payload.

---

## 5. `fxradar.scenario` — Regime-Conditional Exposure Pricing

`price_exposure` performs pure deterministic table arithmetic over `data/treasury_risk.json` and `data/decision_table.json` (never predicting exchange-rate direction):

```python
from fxradar.scenario import price_exposure

res = price_exposure(
    "EURUSD",                    # pair ("EURUSD", "USDCHF", "GBPUSD") or currency ("EUR", "USD", "GBP")
    amount=800_000,              # positive notional in exposure_ccy
    home_ccy="CHF",              # reporting currency ("CHF", "EUR", "USD", "GBP")
    horizon_weeks=2,             # 1..52 weeks (scaled by sqrt(horizon_weeks))
    tolerance="balanced",        # "conservative" | "balanced" | "aggressive"
    hypothetical_move_pct=2.5,   # optional user-stated premise ("what would a 2.5% move cost?")
)

print(res.regime, res.light, res.hedge_ratio)         # e.g. "calm", "wait", 0.0
print(res.var_99_home, res.es_99_home)                # 99% VaR and Expected Shortfall in CHF
print(res.crisis_stress["es_99_uplift_home"])         # additional tail risk if regime were crisis
print(res.cost_of_waiting[0], res.tranches)           # 1w..12w VaR/ES schedule + tranche schedule
print(res.hypothetical["unhedged_impact_home"])       # arithmetic impact of user's 2.5% premise
print(res.text)                                       # gate-verified plain-English summary
```

---

## 6. `fxradar.external` — Atomic Writes, Polite HTTP & PIT Validation

### 6.1 Crash-Safe Atomic Writers (`fxradar.external.atomic`)

Stages outputs into a sibling temp file, flushes + `os.fsync`, and atomically swaps via `os.replace` (`NaN`/`±Inf` sanitized to `null` in JSON):

```python
from fxradar.external import (
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_parquet,
    atomic_write_text,
)

atomic_write_json("out/summary.json", {"as_of": "2026-11-26", "metric": float("nan")})
```

### 6.2 Conditional-Caching HTTP Client (`fxradar.external.http`)

```python
from fxradar.external import PoliteHttpClient

client = PoliteHttpClient(timeout=15.0, max_retries=3, cache_dir=".cache/http")
# Sends If-None-Match / If-Modified-Since automatically; serves cached bytes on HTTP 304.
# Pass `transport=fake_fn` in unit tests for zero-socket deterministic verification.
```

### 6.3 Point-in-Time Release-Lag Contracts & Diagnostics (`contracts`, `validators`)

`EXTERNAL_SERIES_REGISTRY` encodes explicit publication lags across Yahoo OHLC, Frankfurter ECB reference rates, FRED (`VIXCLS`/`DGS2`/`USEPUINDXD` `+1d`, weekly `DTWEXBGS` `+8d`), CFTC COT (`Tuesday` observation released `Friday` `+3d`), and `17:00 America/New_York` central-bank statements:

```python
from fxradar.external import (
    EXTERNAL_SERIES_REGISTRY,
    diagnose_all,
    validate_point_in_time,
)

report = diagnose_all(as_of="2026-11-26")
print(report["overall_status"], report["counts"])

cot_rule = EXTERNAL_SERIES_REGISTRY["cftc_cot_eur"].release_lag
# Tuesday 2026-10-06 COT observation is NOT public on Thursday 2026-10-08:
violations = validate_point_in_time(["2026-10-06"], ["2026-10-08"], cot_rule)
assert len(violations) == 1
```

---

## 7. `fxradar.archive` & Core Quantitative Modules

### Sealed Ledger vs Pre-Deploy Historical Replay (`fxradar.archive`)

```python
import json
from fxradar import archive, config

arch_doc = json.loads((config.DATA_DIR / "archive.json").read_text())
arch_doc.setdefault("sealed_ledger", archive._load_sealed_ledger_index())

post = archive.lookup_historical(arch_doc, "EURUSD", "2026-08-20")
# post["source"] == "sealed_ledger", post["row_hash_short"] == "<12-hex-receipt>"

pre = archive.lookup_historical(arch_doc, "USDCHF", "2015-01-15")
# pre["source"] == "causal_replay_pre_ledger" (never conflated with live sealed forecasts)
```

### Core Market-Model Modules (`src/fxradar/`)

| Module | Key Functions | Role |
|---|---|---|
| `fxradar.features` | `compute_features(prices)` | 8 strictly backward-looking features (`ret_1d`, `vol_20`, `vol_60`, `vol_ratio`, `vol_trend`, `mom_20`, `rng_hl`, `corr_20`) |
| `fxradar.hmm_model` | `fit_pair`, `filtered_probs`, `score_all` | 4-state Gaussian HMM fit on train era only; causal forward-filter inference |
| `fxradar.regime_models` | `get_regime_model("hmm" \| "jump" \| "gmm")` | Champion HMM vs statistical jump model (`λ`-penalized online rule) & GMM ablation |
| `fxradar.forecaster` | `train`, `predict_risk`, `explain_latest` | Embargoed (`5d`) XGBoost 5-day regime-change classifier + Platt calibration + SHAP |
| `fxradar.conformal` | `calibrate`, `interval` | Per-regime Mondrian split-conformal bands (`risk_lo`, `risk_hi`, 90% nominal) |
| `fxradar.siren` | `fit`, `score` | Calm-trained `8-3-8` MLP reconstruction-error percentile (`0–100`) |
| `fxradar.bocpd` | `run_bocpd` | Adams–MacKay Bayesian online changepoint detector (`P(change <= 5d)`) |
| `fxradar.ledger` | `append_today`, `resolve_due`, `verify_chain` | Append-only SHA-256 hash-chained live forecast ledger |

---

## 8. Command-Line Interface (`fxradar` / `python -m fxradar`)

Every subcommand accepts `--json` (machine-readable sorted JSON) and `--data-dir <path>`:

| Command | Options | Output |
|---|---|---|
| `fxradar status` | `--json`, `--data-dir` | Latest pair regimes, 5-day change risk & conformal bands, siren percentiles, overall Market Stability Index, and ledger chain status |
| `fxradar mood` | `--as-of`, `--briefing`, `--json`, `--data-dir` | Point-in-time Institutional Document Mood Index (`0..100`), policy dispersion, uncertainty pulse, `regime_shift_pressure`, per-bank tone/surprise, and optional cross-bank briefing |
| `fxradar docs search "<query>"` | `--institution`, `--doc-type`, `--section`, `--as-of`, `--k`, `--json`, `--data-dir` | Ranked verbatim passages from official statements with section tags, mood chips, and SHA-256 receipts |
| `fxradar ask "<question>"` | `--pair`, `--as-of`, `--json`, `--data-dir` | 5-gate-verified answer routed across 23 markets, sealed ledger, scenario VaR/ES, institutional mood, or official statements |
| `fxradar diagnose-data` | `--as-of`, `--json`, `--data-dir` | Health, staleness, gap, duplicate-key, and value-bound report across all external feeds |
| `fxradar verify-ledger` | `--path`, `--json`, `--data-dir` | Independent SHA-256 chain verification over `data/ledger.jsonl` and `data/ledger.parquet` (`exit 0` on `VALID`, `1` on `BROKEN`) |

---

*Educational tool. Not investment advice.*
