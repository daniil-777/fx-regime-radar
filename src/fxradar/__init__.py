"""FX Regime Radar — a weather station for currency markets (regimes, change risk, anomalies).

Public Python library surface (PEP 562 lazy attribute loading):
* `import fxradar` executes in <5ms with zero eager imports of heavy ML/LLM runtimes
  (`hmmlearn`, `xgboost`, `torch`, `transformers`, `anthropic`).
* Subpackages & modules (`docs`, `mood`, `external`, `qa`, `ask`, `scenario`, `advisor`, `archive`)
  and core types/functions (`DocumentRecord`, `DocMoodScorer`, `DocumentSearchIndex`,
  `build_market_mood_panel`, `RadarChatSession`, `price_exposure`, `diagnose_all`) load on demand.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

__version__ = "2.42.0"

if TYPE_CHECKING:
    from fxradar import advisor, archive, ask, cli, docs, external, qa, scenario
    from fxradar.docs import mood
    from fxradar.docs.mood import DocMoodScorer, build_market_mood_panel, latest_market_mood
    from fxradar.docs.schema import (
        DocMoodReading,
        DocumentRecord,
        MarketMoodComposite,
        SearchHit,
    )
    from fxradar.docs.search import DocumentSearchIndex
    from fxradar.external.validators import diagnose_all
    from fxradar.qa.chat import ChatTurnResponse, RadarChatSession
    from fxradar.scenario import price_exposure

_LAZY_SUBMODULES: dict[str, str] = {
    "advisor": "fxradar.advisor",
    "archive": "fxradar.archive",
    "ask": "fxradar.ask",
    "cli": "fxradar.cli",
    "docs": "fxradar.docs",
    "external": "fxradar.external",
    "mood": "fxradar.docs.mood",
    "qa": "fxradar.qa",
    "scenario": "fxradar.scenario",
}

_LAZY_SYMBOLS: dict[str, tuple[str, str]] = {
    "ChatTurnResponse": ("fxradar.qa.chat", "ChatTurnResponse"),
    "DocMoodReading": ("fxradar.docs.schema", "DocMoodReading"),
    "DocMoodScorer": ("fxradar.docs.mood", "DocMoodScorer"),
    "DocumentRecord": ("fxradar.docs.schema", "DocumentRecord"),
    "DocumentSearchIndex": ("fxradar.docs.search", "DocumentSearchIndex"),
    "MarketMoodComposite": ("fxradar.docs.schema", "MarketMoodComposite"),
    "RadarChatSession": ("fxradar.qa.chat", "RadarChatSession"),
    "SearchHit": ("fxradar.docs.schema", "SearchHit"),
    "build_market_mood_panel": ("fxradar.docs.mood", "build_market_mood_panel"),
    "diagnose_all": ("fxradar.external.validators", "diagnose_all"),
    "latest_market_mood": ("fxradar.docs.mood", "latest_market_mood"),
    "price_exposure": ("fxradar.scenario", "price_exposure"),
}

__all__ = [
    "__version__",
    "ChatTurnResponse",
    "DocMoodReading",
    "DocMoodScorer",
    "DocumentRecord",
    "DocumentSearchIndex",
    "MarketMoodComposite",
    "RadarChatSession",
    "SearchHit",
    "advisor",
    "archive",
    "ask",
    "build_market_mood_panel",
    "cli",
    "diagnose_all",
    "docs",
    "external",
    "latest_market_mood",
    "mood",
    "price_exposure",
    "qa",
    "scenario",
]


def __getattr__(name: str) -> Any:
    mod_path = _LAZY_SUBMODULES.get(name)
    if mod_path is not None:
        mod = importlib.import_module(mod_path)
        globals()[name] = mod
        return mod
    sym = _LAZY_SYMBOLS.get(name)
    if sym is not None:
        mod_name, attr_name = sym
        mod = importlib.import_module(mod_name)
        val = getattr(mod, attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
