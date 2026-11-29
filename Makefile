# FX Regime Radar — developer commands. Every target uses the project venv explicitly,
# so nothing depends on which python happens to be on your PATH.
PY      ?= python3.11
VENV    ?= .venv
BIN     := $(VENV)/bin
# the venv's interpreter when it exists; CI runners have no .venv, so fall back to `python`
PYTHON  := $(if $(wildcard $(BIN)/python),$(BIN)/python,python)
RUFF    := $(if $(wildcard $(BIN)/ruff),$(BIN)/ruff,ruff)
BLACK   := $(if $(wildcard $(BIN)/black),$(BIN)/black,black)
EVAL_BASE ?= http://127.0.0.1:8090
AVATAR_BASE ?= http://127.0.0.1:8080

.PHONY: setup test test-fast check-all lint fmt run pipeline ask-eval refit train-universe set-repo ledger viz3d gif docker docker-down lint-ui tokens rust-keys features-ext challenger event-study cb-fetch cb-features cb-gate docs-mood doc-mood-study diagnose-data avatar model-lab treasury weekly metrics storms verify-ledger

setup:            ## create venv and install everything (idempotent)
	test -d $(VENV) || $(PY) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -r requirements.txt
	$(BIN)/python -m pip install -e .

viz3d:            ## fit + persist the landscape embeddings (train rows only) for UNIVERSE — display layer
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.viz3d --fit

gif:              ## render assets/tetrahedron.gif (README header) — needs dev deps: pip install -r requirements-dev.txt
	$(PYTHON) -m pip install -q -r requirements-dev.txt
	$(PYTHON) scripts/make_gif.py

docker:           ## production stack locally: app image + Caddy on http://localhost (needs Docker)
	cd deploy && ( test -f .env || cp .env.example .env ) && docker compose up -d --build

docker-down:      ## stop the production stack
	cd deploy && docker compose down

test:             ## run the test suite quietly
	$(PYTHON) -m pytest -q

PYTEST_WORKERS ?= 4
test-fast:        ## run the test suite in parallel when pytest-xdist is installed
	@if $(PYTHON) -c "import xdist" 2>/dev/null; then \
	  OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 \
	  $(PYTHON) -m pytest -n $(PYTEST_WORKERS) --dist worksteal -q; \
	else \
	  $(PYTHON) -m pytest -q; \
	fi

check-all:        ## run full CI + local gates (lint, pytest, eval-ci, verify-ledger, Rust test/clippy/selftest)
	$(MAKE) lint
	$(MAKE) test-fast
	$(MAKE) eval-ci
	$(MAKE) verify-ledger
	cd rust/fxradar-serve && cargo test && cargo clippy -- -D warnings && cargo run --release --bin selftest -- ../../models/bundle_v1.4.0

treasury:         ## rebuild data/treasury_risk.json (regime-conditional VaR/ES + traffic light) from committed artifacts
	$(PYTHON) -m fxradar.treasury

weekly:           ## write this Monday's FX weather report (md + e-mail HTML + RSS) from committed artifacts
	$(PYTHON) -m fxradar.weekly

metrics:          ## refresh data/metrics.json (ledger days, subscribers, keys, partners, MRR — honest zeros)
	$(PYTHON) -m fxradar.metrics_page

storms:           ## replay the three flagship storms through the real scoring path (≈8 min) → data/storm_replays.json + reports/storms/
	$(PYTHON) -m fxradar.replay

rust-keys:        ## issue an API key for the Rust service: make rust-keys ARGS="--label acme --tier pro"
	cd rust/fxradar-serve && cargo run --release --bin keys -- --db ../../data/keys.db issue $(ARGS)

features-ext:     ## refresh context caches + rebuild data/features_ext.parquet (calendar, cross-asset, EPU, COT, Yang-Zhang)
	$(PYTHON) -m fxradar.features_ext --refresh

challenger:       ## (re)train the challenger forecaster on features + features_ext; frozen scoreboard in reports/challenger_eval.md
	$(PYTHON) -m fxradar.challenger --train

event-study:      ## placebo-tested event study figures -> reports/event_study_*.png
	$(PYTHON) scripts/event_study.py

cb-fetch:         ## fetch official central-bank statements into data/cb/ (idempotent, polite)
	$(PYTHON) -m fxradar.cb_text --backfill --since 2020

cb-features:      ## lexicon-score data/cb/ -> data/cb_features.parquet + event study report
	$(PYTHON) -m fxradar.cb_features
	$(PYTHON) scripts/cb_event_study.py

cb-gate:          ## print the Stage-2 gate with the real live counts (never scores when closed)
	$(PYTHON) -m fxradar.cb_llm

docs-mood:        ## print latest institutional document mood index and per-bank communication tone
	$(PYTHON) -m fxradar mood

doc-mood-study:   ## run causal central-bank communication mood vs volatility/regime study -> reports/doc_mood_study.md
	$(PYTHON) scripts/doc_mood_study.py

diagnose-data:    ## audit external market/macro/CB data freshness, release lags, and schema health
	$(PYTHON) -m fxradar diagnose-data

# `make avatar` starts the presenter in OPEN conversation mode (any topic; the direction and
# advice bans stay — they are the constitution). Keys are picked up from the environment or from
# .streamlit/secrets.toml (ANTHROPIC_API_KEY → LLM answers; ELEVENLABS_API_KEY → studio voice;
# ANAM_API_KEY → photoreal face). Keyless it still runs: drawn face + browser voice + gated FAQ.
avatar:           ## start the AI presenter (open mode, dev) → http://localhost:8080/avatar
	cd rust/fxradar-serve && cargo build --release --bin fxradar-serve
	@echo "presenter → http://localhost:8080/avatar  (Briefing page finds it automatically; Ctrl-C stops)"
	@sh -c '\
	  sec() { sed -n "s/^$$1 *= *\"\{0,1\}\([^\"]*\)\"\{0,1\}/\1/p" .streamlit/secrets.toml 2>/dev/null | head -1; }; \
	  export ANTHROPIC_API_KEY="$${ANTHROPIC_API_KEY:-$$(sec ANTHROPIC_API_KEY)}"; \
	  export ELEVENLABS_API_KEY="$${ELEVENLABS_API_KEY:-$$(sec ELEVENLABS_API_KEY)}"; \
	  export ANAM_API_KEY="$${ANAM_API_KEY:-$$(sec ANAM_API_KEY)}"; \
	  if [ -n "$$ANAM_API_KEY" ]; then export FXRADAR_AVATAR_VENDOR=anam; fi; \
	  [ -n "$$ANTHROPIC_API_KEY" ] && echo "  LLM answers: on (Anthropic key found)" || echo "  LLM answers: off — keyless FAQ (add ANTHROPIC_API_KEY for open conversation)"; \
	  [ -n "$$ELEVENLABS_API_KEY" ] && echo "  studio voice: on (ElevenLabs)" || echo "  studio voice: off — browser voice (add ELEVENLABS_API_KEY)"; \
	  [ -n "$$ANAM_API_KEY" ] && echo "  photoreal face: on (Anam)" || echo "  photoreal face: off — drawn presenter (add ANAM_API_KEY)"; \
	  FXRADAR_AVATAR=on FXRADAR_AVATAR_DEV=1 FXRADAR_AVATAR_OPEN=1 FXRADAR_AVATAR_ADVICE=1 \
	  ./rust/fxradar-serve/target/release/fxradar-serve --bundle models/bundle_v1.4.0 --data-dir data --bind 127.0.0.1:8080'

model-lab:        ## race every regime model (hmm/jump/gmm) + forecaster engine (xgb/histgb/logistic) -> reports/model_lab.md
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.model_lab

ask-eval:         ## phase 46: live router eval (needs NEBIUS_API_KEY + TAVILY_API_KEY; never in CI)
	$(PYTHON) scripts/ask_eval.py

verify-ledger:    ## public proof: recompute the ledger hash chain with the standard library only
	python3 scripts/verify_ledger.py

ledger:           ## append today's forecasts to the live forward-test ledger from the committed artifacts
	$(PYTHON) -m fxradar.ledger --record

# After forking: point the README badges (ci / daily / rust / live record) at your repository.
#   make set-repo REPO=you/fx-regime-radar
set-repo:         ## replace the OWNER/REPO badge placeholder in README.md
	@test -n "$(REPO)" || (echo "usage: make set-repo REPO=owner/name" && exit 1)
	sed -i.bak "s#OWNER/REPO#$(REPO)#g" README.md && rm -f README.md.bak

lint:             ## static checks: ruff (lint) + black (format check) + design-token enforcement
	$(RUFF) check .
	$(BLACK) --check .
	$(MAKE) lint-ui

lint-ui:          ## phase 31: no hex colour literal outside design/tokens.json (app/, src/, scripts/, pipelines/)
	@if grep -rnE "#[0-9A-Fa-f]{6}\b" app src scripts pipelines --include='*.py' ; then \
	  echo "lint-ui: hex literal found — use fxradar.tokens / app.ui tokens (design/tokens.json is the only source)"; exit 1; \
	else echo "lint-ui: ok — no hex literals outside design/tokens.json"; fi
	@$(PYTHON) scripts/lint_vocabulary.py

static:           ## phase 44: build public/ — the static customer surface
	$(PYTHON) -m fxradar.public_state
	$(PYTHON) scripts/build_static.py

budgets:          ## phase 44: enforce the performance budgets on public/ (CI gate)
	$(PYTHON) scripts/check_budgets.py

ablation:         ## phase 45: re-run every configuration and regenerate reports/ablation.md
	$(PYTHON) scripts/run_ablation.py --base $${FXRADAR_BASE:-http://localhost:8791} \
	  --ops-key $${FXRADAR_OPS_KEY:-demo_ops}

loadtest:         ## phase 45: concurrency measurement, appended to rust/BENCH.md
	$(PYTHON) scripts/load_test.py --base $${FXRADAR_BASE:-http://localhost:8791}

eval-snapshot:    ## freeze today's artifacts into eval/snapshot/<date> (only when re-baselining)
	$(PYTHON) eval/build_snapshot.py

eval-seed:        ## rebuild eval/golden.yaml from eval/authored/ with computed gold values
	$(PYTHON) eval/seed_golden.py

eval-record:      ## record fixtures against a service started ON THE SNAPSHOT (see docs/eval_process.md)
	$(PYTHON) eval/record_fixtures.py --base $(EVAL_BASE)

eval-ci:          ## hermetic scoring: no network, no model — the CI gate
	$(PYTHON) eval/run_eval.py --out reports/eval_ci.md --check

eval-report:      ## write reports/eval_baseline.md from the recorded fixtures
	$(PYTHON) eval/run_eval.py --out reports/eval_baseline.md

eval-smoke:       ## three structural questions against LIVE artifacts (never values)
	$(PYTHON) eval/smoke_live.py --base $(AVATAR_BASE)

tokens:           ## regenerate .streamlit/config.toml, design/tokens.css, widget-tokens.css and rust static tokens from design/tokens.json
	$(PYTHON) scripts/gen_tokens.py
	$(PYTHON) scripts/gen_widget_css.py

fmt:              ## auto-format and auto-fix imports
	$(RUFF) check --fix .
	$(BLACK) .

run:              ## start the Streamlit app (reads artifacts only)
	$(BIN)/streamlit run app/app.py

# UNIVERSE=fx (default) or crypto — selects instruments, splits, thresholds and artifact folders
UNIVERSE ?= fx
pipeline:         ## run the daily pipeline for a universe (the only place heavy compute happens)
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) pipelines/run_daily.py

train-universe:   ## build a new universe from scratch: data → features → HMM → validate → forecaster → siren → strategies → stress
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.data
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.features
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.hmm_model --refit
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.validate
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.forecaster --train
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.siren --train
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) pipelines/run_daily.py
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.strategies
	FXRADAR_UNIVERSE=$(UNIVERSE) $(PYTHON) -m fxradar.stress

# Deliberate model refit (monthly cadence). Example:
#   make refit TRAIN_END=2024-12-31 HMM_VERSION=0.4.1
# Refits invalidate the frozen out-of-sample evaluation, so the validation report is rebuilt.
TRAIN_END   ?= 2016-12-31
HMM_VERSION ?= 0.4.0
refit:            ## refit HMM on an expanded window, bump model version, re-validate, re-score
	$(PYTHON) -m fxradar.hmm_model --refit --train-end $(TRAIN_END) --version $(HMM_VERSION) --stability
	$(PYTHON) -m fxradar.validate
	$(PYTHON) pipelines/run_daily.py
	$(PYTHON) -m fxradar.export   # last act of a refit: pack the bundle that crosses the wall
