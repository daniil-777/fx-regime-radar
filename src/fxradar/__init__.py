"""FX Regime Radar — a weather station for currency markets (regimes, change risk, anomalies).

Public Python library surface (PEP 562 lazy attribute loading):
* `import fxradar` executes in <15ms with zero eager imports of heavy ML/LLM runtimes
  (`hmmlearn`, `xgboost`, `torch`, `transformers`, `anthropic`).
* Subpackages & modules (`docs`, `mood`, `news`, `tavily`, `retriever`, `realtime`, `external`,
  `qa`, `ask`, `scenario`, `advisor`, `archive`, `cli`) and core types/functions (`DocumentRecord`,
  `DocMoodScorer`, `DocumentSearchIndex`, `HybridRetriever`, `TavilyClient`, `NewsItem`,
  `NewsCluster`, `NewsMoodSnapshot`, `RealtimePulse`, `RealtimeUpdateEngine`,
  `summarize_news_mood`, `build_market_mood_panel`, `RadarChatSession`, `price_exposure`,
  `diagnose_all`) load on demand.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

__version__ = "2.45.0"

if TYPE_CHECKING:
    from fxradar import advisor, archive, ask, cli, docs, external, qa, realtime, scenario
    from fxradar.docs import mood, news, retriever, tavily
    from fxradar.docs.mood import DocMoodScorer, build_market_mood_panel, latest_market_mood
    from fxradar.docs.news import NewsCluster, NewsItem, NewsMoodSnapshot, summarize_news_mood
    from fxradar.docs.retriever import HybridRetriever
    from fxradar.docs.schema import (
        DocMoodReading,
        DocumentRecord,
        MarketMoodComposite,
        SearchHit,
    )
    from fxradar.docs.search import DocumentSearchIndex
    from fxradar.docs.tavily import TavilyClient
    from fxradar.external.validators import diagnose_all
    from fxradar.qa.chat import ChatTurnResponse, RadarChatSession
    from fxradar.realtime import RealtimePulse, RealtimeUpdateEngine
    from fxradar.scenario import price_exposure

_LAZY_SUBMODULES: dict[str, str] = {
    "advisor": "fxradar.advisor",
    "archive": "fxradar.archive",
    "ask": "fxradar.ask",
    "cli": "fxradar.cli",
    "docs": "fxradar.docs",
    "external": "fxradar.external",
    "mood": "fxradar.docs.mood",
    "news": "fxradar.docs.news",
    "qa": "fxradar.qa",
    "realtime": "fxradar.realtime",
    "retriever": "fxradar.docs.retriever",
    "scenario": "fxradar.scenario",
    "tavily": "fxradar.docs.tavily",
}

_LAZY_SYMBOLS: dict[str, tuple[str, str]] = {
    "ChatTurnResponse": ("fxradar.qa.chat", "ChatTurnResponse"),
    "DocMoodReading": ("fxradar.docs.schema", "DocMoodReading"),
    "DocMoodScorer": ("fxradar.docs.mood", "DocMoodScorer"),
    "DocumentRecord": ("fxradar.docs.schema", "DocumentRecord"),
    "DocumentSearchIndex": ("fxradar.docs.search", "DocumentSearchIndex"),
    "HybridRetriever": ("fxradar.docs.retriever", "HybridRetriever"),
    "MarketMoodComposite": ("fxradar.docs.schema", "MarketMoodComposite"),
    "NewsCluster": ("fxradar.docs.news", "NewsCluster"),
    "NewsItem": ("fxradar.docs.news", "NewsItem"),
    "NewsMoodSnapshot": ("fxradar.docs.news", "NewsMoodSnapshot"),
    "RadarChatSession": ("fxradar.qa.chat", "RadarChatSession"),
    "RealtimePulse": ("fxradar.realtime", "RealtimePulse"),
    "RealtimeUpdateEngine": ("fxradar.realtime", "RealtimeUpdateEngine"),
    "SearchHit": ("fxradar.docs.schema", "SearchHit"),
    "TavilyClient": ("fxradar.docs.tavily", "TavilyClient"),
    "build_market_mood_panel": ("fxradar.docs.mood", "build_market_mood_panel"),
    "diagnose_all": ("fxradar.external.validators", "diagnose_all"),
    "latest_market_mood": ("fxradar.docs.mood", "latest_market_mood"),
    "price_exposure": ("fxradar.scenario", "price_exposure"),
    "summarize_news_mood": ("fxradar.docs.news", "summarize_news_mood"),
}

__all__ = [
    "ChatTurnResponse",
    "DocMoodReading",
    "DocMoodScorer",
    "DocumentRecord",
    "DocumentSearchIndex",
    "HybridRetriever",
    "MarketMoodComposite",
    "NewsCluster",
    "NewsItem",
    "NewsMoodSnapshot",
    "RadarChatSession",
    "RealtimePulse",
    "RealtimeUpdateEngine",
    "SearchHit",
    "TavilyClient",
    "__version__",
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
    "news",
    "price_exposure",
    "qa",
    "realtime",
    "retriever",
    "scenario",
    "summarize_news_mood",
    "tavily",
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
