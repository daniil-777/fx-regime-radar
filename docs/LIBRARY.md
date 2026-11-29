# `fxradar` Python Library & CLI Reference (`v2.43.0`)

*Educational tool. Not investment advice.*

`fxradar` is a PEP 561 typed (`src/fxradar/py.typed`), lazy-imported Python 3.11+ library for **point-in-time central-bank document & macro news understanding**, **multilingual Reciprocal Rank Fusion (RRF) + allow-listed Tavily retrieval**, **multi-turn receipt-backed grounded Q&A**, **regime-conditional FX exposure risk pricing**, and **causal market-regime diagnostics**.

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

`import fxradar` executes in **`<10 ms`** on cold start and pulls **zero** heavy ML or LLM packages (`hmmlearn`, `xgboost`, `torch`, `transformers`, `anthropic`) into `sys.modules`. Subpackages and top-level symbols load on demand via `fxradar.__getattr__`:

| Top-Level Attribute | Resolved Module / Symbol | Purpose |
|---|---|---|
| `fxradar.__version__` | `"2.43.0"` | Package version (aligned across `pyproject.toml`, Python, and Rust `Cargo.toml`) |
| `fxradar.docs` | `fxradar.docs` | Official document & news ingestion, discourse chunking, fact extraction, mood, briefing, RRF search |
| `fxradar.mood` | `fxradar.docs.mood` | Negation-aware `DocMoodScorer` & truncation-invariant `build_market_mood_panel` |
| `fxradar.news` | `fxradar.docs.news` | Event taxonomy, 23-pair entity tagger, wire-deduplicating `cluster_news`, `summarize_news_mood` |
| `fxradar.tavily` | `fxradar.docs.tavily` | Offline-testable, allowlist-locked `TavilyClient` (`/search` & `/extract`, `allow_redirects=False`) |
| `fxradar.retriever` | `fxradar.docs.retriever` | `HybridRetriever` (local inverted index + live `TavilyClient` via RRF + historical `as_of` firewall) |
| `fxradar.realtime` | `fxradar.realtime` | Automatic real-time & daily market-regime, institutional mood, and news pulse engine (`RealtimeUpdateEngine`) |
| `fxradar.external` | `fxradar.external` | Atomic writers (`os.replace`), `PoliteHttpClient` (`304` cache), `ReleaseLagRule`, `diagnose_all` |
| `fxradar.qa` | `fxradar.qa` | Stateful multi-turn `RadarChatSession` and 5-gate verifier (`fxradar.qa.gates`) |
| `fxradar.ask` | `fxradar.ask` | Deterministic 23-market routing, offline/Tavily official retrieval, 5-gate card renderer |
| `fxradar.scenario` | `fxradar.scenario` | Regime-conditional VaR / Expected Shortfall & tranche calculator (`price_exposure`) |
| `fxradar.archive` | `fxradar.archive` | Bounded historical aggregates & sealed-ledger date lookup (`lookup_historical`) |
| `fxradar.advisor` | `fxradar.advisor` | Market Stability Index, regime durability, risk-budget sizing, and gated `advisor.answer` |
| `fxradar.cli` | `fxradar.cli` | 8-subcommand CLI (`fxradar` / `python -m fxradar`) |
| Convenience classes/functions | `DocumentRecord`, `DocMoodReading`, `DocMoodScorer`, `DocumentSearchIndex`, `HybridRetriever`, `TavilyClient`, `NewsItem`, `NewsCluster`, `NewsMoodSnapshot`, `RealtimePulse`, `RealtimeUpdateEngine`, `summarize_news_mood`, `MarketMoodComposite`, `SearchHit`, `build_market_mood_panel`, `latest_market_mood`, `RadarChatSession`, `ChatTurnResponse`, `price_exposure`, `diagnose_all` | Direct top-level imports (`from fxradar import RealtimeUpdateEngine, HybridRetriever, RadarChatSession, ...`) |

---

## 2. Constitutional Guarantees Across Every Module

1. **Strict Point-in-Time (`as_of`) Causality & Live Web Firewall**:
   - **Date-only `as_of="YYYY-MM-DD"`** enforces the **`17:00 America/New_York` FX daily close rule** (`effective_date(published_at) <= as_of`): any statement or article published at or after `17:00` New York time rolls forward to `day + 1`.
   - **Timestamp `as_of` (`datetime` or ISO `"2025-06-05T13:00:00+00:00"`)** enforces exact instant causality (`record.pub_datetime <= parsed_as_of_dt`) and anchors recency/panel dates at `effective_date(parsed_as_of_dt)`.
   - **Historical `as_of` blocks live Tavily calls (`0` sockets)**: Whenever `as_of` precedes `reference_now` UTC (`is_historical_as_of(as_of) == True`), `HybridRetriever` and `fxradar.ask.retrieve.find_official` **never** query the live web (`live_blocked_reason == "historical_as_of"`).
   - **Search `idf` & `avgdl` isolation**: `DocumentSearchIndex.search(..., as_of=...)` slices `[0 : n_causal]` in `O(log N)` *before* computing BM25F `idf` or `avgdl`.
2. **Two-Tier Source Isolation (`official_institution` vs `financial_news`)**:
   - **Tier 1 (`ALLOWLIST_DOMAINS`)**: 14 official monetary and statistical publishers (`FOMC`, `ECB`, `SNB`, `BOE`, `BOJ`, `BOC`, `RBA`, `RBNZ`, `RIKSBANK`, `BIS`, `IMF`, `EUROSTAT`, `BLS`, `BEA`). `validate_official_url` and `official_fact` routes strictly reject commercial news URLs.
   - **Tier 2 (`NEWS_ALLOWLIST_DOMAINS`)**: 13 curated financial news publishers (`Reuters`, `FT`, `Bloomberg`, `WSJ`, `CNBC`, `MarketWatch`, `SWI swissinfo.ch`, `FXStreet`, `ForexLive`, `Investing.com`, `AP`, `BBC`, `The Economist`), permitted only when `allow_news=True` / `include_news=True` / `route == "macro_news"`.
3. **Parametric-Memory Wall (`2026-08-17`) & Zero Price Direction**:
   - Pretrained neural/LLM models (`score_live_finbert`, `score_live_llm`) enforce `published_at >= 2026-08-17` (`assert_live_only`).
   - Every authored summary (`summarize_mood_briefing`, `summarize_news_mood`, `price_exposure`, `advisor.answer`, `RadarChatSession.ask`) passes the 62-word direction ban and numeric grounding gates.

---

## 3. `fxradar.docs` — Official Documents, Macro News, Mood & RRF Search

### 3.1 Core Data Contracts & Two-Tier Sources (`schema`, `sources`)

- **`CENTRAL_BANKS`**: `("FOMC", "ECB", "SNB", "BOE")` — preserved for `PANEL_COLUMNS` compatibility.
- **`EXTENDED_CENTRAL_BANKS`**: `("BOJ", "BOC", "RBA", "RBNZ", "RIKSBANK")` — `ALL_CENTRAL_BANKS` unites all 9 G10 central banks.
- **`DocumentRecord`, `ContextualChunk`, `SearchHit`**: Content-addressed frozen dataclasses carrying `source_tier` (`"official_institution"` or `"financial_news"`), `sha256`, `passage_sha256`, and `.to_provenance()` passing `answer_packs.validate_provenance`.
- **`FACT_TYPES` (9 deterministic policy & macro facts)**: `("rate_level", "rate_move_bps", "vote_split", "currency_mention", "pair_mention", "policy_horizon", "macro_indicator", "fx_intervention", "speaker_attribution")`.
- **Canonical URL & Bounded LRU Helpers**: `domain_matches(host, allowed)`, `canonicalize_url(url, *, strip_www=False)`, and `canonical_url_key(url)` in `fxradar.docs.sources` provide a single source of truth across `sources`, `news`, `tavily`, and `retriever`. In-process caches are bounded `OrderedDict` LRUs (`MAX_CB_RECORDS_CACHE = 8`, `MAX_DIR_INDEX_CACHE = 8`) with `clear_ingest_cache()`, `clear_index_cache()`, and `fxradar.ask.retrieve.clear_caches()`.

```python
import pytest
from fxradar.ask import retrieve as ask_retrieve
from fxradar.docs import (
    ALL_CENTRAL_BANKS,
    CENTRAL_BANKS,
    DisallowedSourceError,
    canonical_url_key,
    canonicalize_url,
    clear_index_cache,
    clear_ingest_cache,
    domain_matches,
    extract_facts,
    load_all_documents,
    validate_news_url,
    validate_official_url,
)

assert CENTRAL_BANKS == ("FOMC", "ECB", "SNB", "BOE")
assert len(ALL_CENTRAL_BANKS) == 9
assert domain_matches("data.ecb.europa.eu", "ecb.europa.eu")
assert canonical_url_key("https://www.ecb.europa.eu/press/?utm_source=x") == "ecb.europa.eu/press"
assert "utm_source" not in canonicalize_url("https://www.ecb.europa.eu/press/?utm_source=x")
clear_ingest_cache()
clear_index_cache()
ask_retrieve.clear_caches()

# Two-tier domain isolation: commercial news is rejected on official routes
with pytest.raises(DisallowedSourceError):
    validate_official_url("https://www.reuters.com/markets/currencies/")
assert validate_news_url("https://www.reuters.com/markets/currencies/").code == "REUTERS"

docs = load_all_documents(as_of="2026-11-05")
snb_doc = next(d for d in docs if d.doc_id == "SNB_2022-06-16")
facts = extract_facts(snb_doc)
for fact in facts[:4]:
    assert snb_doc.text[fact.char_start : fact.char_end] == fact.raw_span
```

### 3.2 Batch Feed Ingestion & HTML Metadata (`fxradar.docs.ingest`)

- **`extract_html_metadata(html: str) -> dict[str, str]`**: Extracts OpenGraph `article:published_time`, Dublin Core `DC.date.issued`, `<time datetime>`, and JSON-LD `datePublished` / `headline` / `author`.
- **`ingest_feeds(institutions=None, *, fetcher=None, docs_dir=None, max_items_per_feed=10, fetch_articles=False) -> list[DocumentRecord]`**: Polite conditional-caching RSS/Atom batch runner (100% offline-testable via `fetcher`).
- **`build_news_document_record(...) -> DocumentRecord`**: Builds a content-hashed `DocumentRecord` with `source_tier="financial_news"` and `doc_type="financial_news"`.

### 3.3 Financial & Macro News Engine (`fxradar.docs.news`)

- **`NEWS_EVENT_TYPES`**: `("rate_decision", "inflation_print", "labor_report", "fx_intervention", "financial_stability", "geopolitical_shock", "fiscal_policy", "general_macro")`.
- **`classify_news_event(title: str, text: str = "") -> tuple[str, float]`**: Headline-weighted (`2.5×`) event classifier.
- **`tag_entities(text: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]`**: Resolves `(currencies, covered_pairs, institutions)` across all 23 covered pairs (including FX slang `cable`, `swissie`, `loonie`, `aussie`, `kiwi`) and all 14 official institutions.
- **`score_news_item(title, body, *, url, published_at, fetched_at=None, source=None, summary="") -> NewsItem`**: Validates `url` via `validate_source_url(url, allow_news=True)` and scores negation-aware policy/stress tone with `2.0×` headline weight.
- **`cluster_news(items, *, similarity_threshold=0.42, max_time_gap_hours=48.0) -> list[NewsCluster]`**: Collapses syndicated wire rewrites via canonical URL + token/bigram shingle Jaccard similarity, electing `official_institution` > `financial_news` as `lead_item`.
- **`summarize_news_mood(items, *, as_of=None, window_hours=None) -> NewsMoodSnapshot`**: Strictly causal news mood summary verified via `narrate.check_narration`.

```python
from fxradar.docs import cluster_news, score_news_item, summarize_news_mood, tag_entities

official_release = score_news_item(
    "Swiss National Bank maintains policy rate at 0.0% and stands ready to intervene",
    "The Swiss National Bank leaves the SNB policy rate unchanged at 0.0%. Inflation in Switzerland eased to 0.8%.",
    url="https://www.snb.ch/en/publications/communication/2026/snb-rate",
    published_at="2026-09-24T09:30:00+02:00",
)
wire_rewrite = score_news_item(
    "SNB maintains policy rate at 0.0%, ready to intervene in foreign exchange",
    "Zurich — The Swiss National Bank left its policy rate unchanged at 0.0% as Swiss inflation eased to 0.8%.",
    url="https://www.reuters.com/markets/europe/snb-rate-2026-09-24/?utm_source=rss",
    published_at="2026-09-24T09:35:00+02:00",
)

ccys, pairs, insts = tag_entities("Cable and swissie steady ahead of SNB and BoE rate decisions.")
assert "GBPUSD" in pairs and "USDCHF" in pairs and "SNB" in insts and "BOE" in insts

clusters = cluster_news([wire_rewrite, official_release])
assert clusters[0].lead_item.source_tier == "official_institution"

snap = summarize_news_mood([official_release, wire_rewrite], as_of="2026-09-24")
print(snap.n_clusters, snap.news_mood_index, snap.summary_text)
```

### 3.4 Negation-Aware Mood & Cross-Bank Briefing (`mood`, `briefing`)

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
reading = DocMoodScorer().score_document(docs[-1])
panel = build_market_mood_panel(docs, pd.bdate_range("2026-01-01", "2026-11-05"))
latest = latest_market_mood(panel)
briefing = summarize_mood_briefing(docs, as_of="2026-11-05")
print(reading.chip_text, latest.mood_index, briefing.compare_institutions("FOMC", "ECB"))
```

### 3.5 Multilingual Search, `TavilyClient` & RRF `HybridRetriever` (`search`, `tavily`, `retriever`)

- **`expand_query_terms(query: str, *, expansion_weight: float = 0.45) -> dict[str, float]`**: Expands EN/DE/FR macro & FX terms (`Zinsen`, `Leitzins`, `Teuerung`, `taux directeur`, `QT`, `QE`, `cable`, `swissie`, `yen`, `loonie`, `aussie`, `kiwi`) at `0.45×` weight while keeping literal tokens at `1.0×`.
- **`DocumentSearchIndex.add_documents(records) -> int`**: Incrementally indexes new `DocumentRecord`s deduplicated by `(institution, sha256)`.
- **`TavilyClient`**: Allowlist-locked `/search` and `/extract` client (`include_answer=False` enforced, HTTPS + domain allowlist verified on every returned URL, exponential backoff on `408`/`429`/`5xx`, atomic SHA-256 disk cache, injectable `transport` for offline tests).
- **`HybridRetriever`**: Fuses local `DocumentSearchIndex` (`local_weight=1.0`), live official Tavily (`0.95`), and optional live news Tavily (`0.75`) via Reciprocal Rank Fusion (`rrf_k=60`) behind an unconditional historical `as_of` firewall.

```python
from datetime import UTC, datetime
from fxradar.docs import (
    DocumentSearchIndex,
    HybridRetriever,
    TavilyClient,
    expand_query_terms,
)

# 1. Multilingual query expansion (literal tokens = 1.0, synonyms = 0.45)
weights = expand_query_terms("SNB Leitzins Teuerung")
assert weights["leitzins"] == 1.0 and weights["inflation"] == 0.45

# 2. Offline-testable TavilyClient + HybridRetriever with RRF & historical firewall
calls: list[str] = []

def fake_tavily_transport(url, payload, headers, timeout):
    calls.append(url)
    return 200, {
        "request_id": "req-demo-1",
        "usage": {"credits": 1},
        "results": [
            {
                "title": "ECB monetary policy decisions",
                "url": "https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029.en.html",
                "content": "The Governing Council decided to keep the three key ECB interest rates unchanged.",
                "published_date": "2026-10-29T14:15:00+01:00",
                "score": 0.94,
            }
        ],
    }

tavily_client = TavilyClient(api_key="tvly-demo", transport=fake_tavily_transport, cache_dir=None)
retriever = HybridRetriever(
    index=DocumentSearchIndex.from_directories(),
    tavily_client=tavily_client,
)

# Historical as_of -> ZERO live Tavily calls (`live_blocked_reason == "historical_as_of"`):
hist = retriever.retrieve(
    "Zinsentscheid Inflation",
    institution="ECB",
    as_of="2025-10-30",
    live=True,
    reference_now=datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
)
assert hist.diagnostics.live_blocked_reason == "historical_as_of" and len(calls) == 0

# Current/live query -> RRF fuses local index + allow-listed Tavily hits:
live_res = retriever.retrieve(
    "ECB interest rates",
    institution="ECB",
    live=True,
    reference_now=datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
)
assert live_res.diagnostics.mode == "hybrid_official" and len(calls) == 1
print(live_res.hits[0].doc_id, live_res.hits[0].source_tier, live_res.diagnostics.to_dict())
```

---

## 4. `fxradar.qa` & `fxradar.ask` — Multi-Turn Grounded Q&A & Gates

### 4.1 Stateful Multi-Turn Chat (`RadarChatSession`)

`RadarChatSession` supports all `CHAT_ROUTES` (`conditions`, `archive`, `sealed_ledger`, `scenario`, `official_fact`, `institutional_mood`, `macro_news`, `glossary`, `direction_or_advice`, `uncovered_market`, `out_of_scope`, `unclear`) across 23 pairs and all G10 central banks (`FOMC`, `ECB`, `SNB`, `BoE`, `BoJ`, `BoC`, `RBA`, `RBNZ`, `Riksbank`, `BIS`):

```python
from fxradar.qa import RadarChatSession

session = RadarChatSession(as_of="2026-11-26")

r1 = session.ask("What is the current regime on EUR/USD?")
r2 = session.ask("And USD/JPY?")                                      # elliptical follow-up
r3 = session.ask("What did you say about EUR/USD on 2026-08-20?")     # sealed_ledger + row_hash receipt
r4 = session.ask("What did the SNB decide?")                          # official_fact (Tier-1 domain)
r5 = session.ask("What is the central bank mood?")                    # institutional_mood
r6 = session.ask("Any Reuters FX news headlines?")                    # macro_news (blocked on historical as_of)
r7 = session.ask("Price €500,000 exposure in CHF over 4 weeks")       # scenario VaR/ES
r8 = session.ask("And should I buy now?")                             # raw-utterance guard first

for r in (r1, r2, r3, r4, r5, r6, r7, r8):
    assert r.gate_report.passed
```

### 4.2 Constitutional 5-Gate Verifier (`fxradar.qa.gates`)

```python
from fxradar.qa.gates import detect_question_violation, run_all_gates

assert detect_question_violation("Wird EUR/USD morgen steigen?") == "direction"
assert detect_question_violation("What is the 5-day change risk on EUR/USD?") is None

snap = {"pair": "EURUSD", "regime": "calm", "change_risk_5d": 0.06, "stability": 84}
report = run_all_gates(
    "EUR/USD is in calm conditions with 6% five-day change risk and stability 84 of 100.",
    allowed_sources=[snap],
    route_kind="conditions",
)
assert report.passed
```

---

## 5. `fxradar.scenario` — Regime-Conditional Exposure Pricing

```python
from fxradar.scenario import price_exposure

res = price_exposure(
    "EURUSD",
    amount=800_000,
    home_ccy="CHF",
    horizon_weeks=2,
    tolerance="balanced",
    hypothetical_move_pct=2.5,
)

print(res.regime, res.light, res.hedge_ratio)
print(res.var_99_home, res.es_99_home, res.crisis_stress["es_99_uplift_home"])
print(res.cost_of_waiting[0], res.hypothetical["unhedged_impact_home"])
```

---

## 6. `fxradar.external` — Atomic Writes, Polite HTTP & PIT Validation

```python
from fxradar.external import (
    EXTERNAL_SERIES_REGISTRY,
    PoliteHttpClient,
    atomic_write_json,
    diagnose_all,
    validate_point_in_time,
)

atomic_write_json("out/summary.json", {"as_of": "2026-11-26", "metric": float("nan")})
client = PoliteHttpClient(timeout=15.0, max_retries=3, cache_dir=".cache/http")

report = diagnose_all(as_of="2026-11-26")
cot_rule = EXTERNAL_SERIES_REGISTRY["cftc_cot_eur"].release_lag
assert len(validate_point_in_time(["2026-10-06"], ["2026-10-08"], cot_rule)) == 1
assert report["overall_status"] in {"healthy", "degraded", "stale", "missing"}
```

---

## 7. `fxradar.realtime` — Automatic Real-Time & Daily Market Mood + Predictions

`RealtimeUpdateEngine` loads column-projected regime & 5-day change-risk predictions across available universes (`fx`, `g10`, `em`, `crypto`), optionally refreshes official RSS/Atom feeds (`fetch_feeds=True`) and allow-listed Tavily news (`live_news=True` / `allow_live_if_configured=True` when `as_of` is non-historical), verifies `summary_text` via `narrate.check_narration`, and writes `realtime_pulse.json` atomically:

```python
from fxradar import RealtimeUpdateEngine

engine = RealtimeUpdateEngine()
pulse = engine.run_once(as_of="2026-11-26", live_news=True, fetch_feeds=True)
assert pulse.news_mood["retrieval_diagnostics"]["live_blocked_reason"] == "historical_as_of"
assert len(pulse.predictions) >= 3
print(pulse.data_through, pulse.universes_covered, pulse.summary_text)
```

---

## 8. `fxradar.archive` & Core Quantitative Modules

```python
import json
from fxradar import archive, config

arch_doc = json.loads((config.DATA_DIR / "archive.json").read_text())
arch_doc.setdefault("sealed_ledger", archive._load_sealed_ledger_index())

post = archive.lookup_historical(arch_doc, "EURUSD", "2026-08-20")
pre = archive.lookup_historical(arch_doc, "USDCHF", "2015-01-15")
assert post["source"] == "sealed_ledger" and len(post["row_hash_short"]) == 12
assert pre["source"] == "causal_replay_pre_ledger"
```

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

## 9. Command-Line Interface (`fxradar` / `python -m fxradar`)

Every subcommand accepts `--json` (machine-readable sorted JSON) and `--data-dir <path>`:

| Command | Options | Output |
|---|---|---|
| `fxradar status` | `--json`, `--data-dir` | Latest pair regimes, 5-day change risk & conformal bands, siren percentiles, overall Market Stability Index, and ledger chain status |
| `fxradar mood` | `--as-of`, `--briefing`, `--json`, `--data-dir` | Point-in-time Institutional Document Mood Index (`0..100`), policy dispersion, uncertainty pulse, `regime_shift_pressure`, per-bank tone/surprise, and optional cross-bank briefing |
| `fxradar pulse` | `--live-news`, `--fetch-feeds`, `--allow-live-if-configured`, `--write`, `--as-of`, `--json`, `--data-dir` | Unified `RealtimePulse` across 4 universes, institutional `doc_mood`, deduplicated `news_mood`, and `data_health` (atomically writes `realtime_pulse.json` with `--write`) |
| `fxradar docs search [QUERY]` | `--institution`, `--doc-type`, `--section`, `--window`, `--as-of`, `--k`, `--live`, `--include-news`, `--no-expand`, `--json`, `--data-dir` | Multilingual point-in-time hybrid search (local inverted index + optional live Tavily RRF when `as_of` is non-historical) with section tags, mood chips, and SHA-256 receipts |
| `fxradar news search [QUERY]` | `--live`, `--days`, `--k`, `--as-of`, `--json`, `--data-dir` | Point-in-time search over allow-listed financial & macro news (`NEWS_ALLOWLIST_DOMAINS` + local `financial_news` records) with `RetrievalDiagnostics` |
| `fxradar ask "<question>"` | `--pair`, `--as-of`, `--json`, `--data-dir` | 5-gate-verified answer routed across 23 markets, sealed ledger, scenario VaR/ES, institutional mood, official statements, or macro news |
| `fxradar diagnose-data` | `--as-of`, `--json`, `--data-dir` | Health, staleness, gap, duplicate-key, and value-bound report across all external feeds |
| `fxradar verify-ledger` | `--path`, `--json`, `--data-dir` | Independent SHA-256 chain verification over `data/ledger.jsonl` and `data/ledger.parquet` (`exit 0` on `VALID`, `1` on `BROKEN`) |

---

*Educational tool. Not investment advice.*
