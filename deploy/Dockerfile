# FX Regime Radar — the Streamlit app as one self-contained image (rule 8: it only READS artifacts).
# Build from the repo root:  docker build -f deploy/Dockerfile -t fxradar-app .
# Runs on amd64 and arm64 (Oracle Ampere A1): every dependency ships aarch64 wheels, nothing compiles.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    STREAMLIT_SERVER_ENABLE_WEBSOCKET_COMPRESSION=true \
    STREAMLIT_RUNNER_FAST_RERUNS=true \
    STREAMLIT_RUNNER_MAGIC_ENABLED=false \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 radar

WORKDIR /app

# 1) Third-party runtime deps ONLY (cached layer — untouched when src/ or app/ changes).
#    Pipeline/offline/dev-only packages (shap/numba/llvmlite, onnx*, matplotlib, xgboost, yfinance,
#    pytest, black, ruff) are excluded from the read-only app image (rule 8), saving ~400 MB.
COPY requirements.txt ./
RUN grep -vE '^(#|[[:space:]]*$|-e |yfinance|xgboost|shap|matplotlib|pytest|black|ruff|onnx|skl2onnx)' requirements.txt > /tmp/requirements-app.txt \
 && pip install -r /tmp/requirements-app.txt \
 && rm -f /tmp/requirements-app.txt

# 2) Editable package metadata & source (fast layer when only src/ changes).
COPY --chown=radar:radar pyproject.toml README.md ./
COPY --chown=radar:radar src ./src
RUN pip install --no-deps -e . \
 && chown -R radar:radar /app/src

# 3) Artifacts & runtime files — least-frequently changed first for optimal Docker layer reuse.
#    In compose deployments data/, models/ and reports/ can also be bind-mounted from the host.
COPY --chown=radar:radar models ./models
COPY --chown=radar:radar reports ./reports
COPY --chown=radar:radar docs ./docs
COPY --chown=radar:radar design ./design
COPY --chown=radar:radar config ./config
COPY --chown=radar:radar eval ./eval
COPY --chown=radar:radar prompts ./prompts
COPY --chown=radar:radar ask ./ask
COPY --chown=radar:radar data ./data
COPY --chown=radar:radar public ./public
COPY --chown=radar:radar assets/presenter.webp ./assets/presenter.webp
COPY --chown=radar:radar .streamlit ./.streamlit
COPY --chown=radar:radar app ./app

USER radar
# Pre-compile bytecode at build time so cold starts skip parsing .py files.
RUN python -m compileall -q app src ask

# PORT is injected by Cloud Run (8080); everywhere else the default 8501 applies.
ENV PORT=8501
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fs "http://127.0.0.1:${PORT}/_stcore/health" || exit 1
CMD ["sh", "-c", "exec streamlit run app/app.py --server.port=${PORT} --server.address=0.0.0.0 --server.fileWatcherType=none"]
