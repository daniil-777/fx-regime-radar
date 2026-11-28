"""Ask configuration: pinned model, prompt version, endpoints, keys, paths.

Keys are env-only (Streamlit secrets on Community Cloud), reusing the narrator's pattern —
never committed, never logged.
"""

from __future__ import annotations

import os

from fxradar import config as fxconfig

ASK_MODEL = "meta-llama/Meta-Llama-3.1-8B-Instruct-fast"
ASK_MODEL_ANTHROPIC = "claude-haiku-4-5"
PROMPT_VERSION = "ask-route-v1"

NEBIUS_URL = "https://api.tokenfactory.nebius.com/v1/chat/completions"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"

MODEL_TIMEOUT_S = 4
SEARCH_TIMEOUT_S = 6
EXTRACT_TIMEOUT_S = 6

CACHE_DIR = fxconfig.DATA_DIR / "ask_cache"
LOG_PATH = fxconfig.DATA_DIR / "ask_log.jsonl"


def _key(name: str) -> str | None:
    """Env first, Streamlit secrets second (the narrator's pattern). None if absent."""
    value = os.environ.get(name)
    if value:
        return value
    try:  # pragma: no cover - st.secrets only exists under Streamlit
        import streamlit as st

        return st.secrets.get(name)  # type: ignore[no-any-return]
    except Exception:
        return None


def nebius_key() -> str | None:
    return _key("NEBIUS_API_KEY")


def tavily_key() -> str | None:
    return _key("TAVILY_API_KEY")


def anthropic_key() -> str | None:
    return _key("ANTHROPIC_API_KEY")
