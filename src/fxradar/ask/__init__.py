"""Ask-with-receipts (phase 46, relocated to `fxradar.ask` in Wave 2 / PKG-01):
one input, five enum-decided outcomes, templates only.

Rules route first; the Token Factory / Anthropic enum classifier second (fail closed); retrieval
checks daily cache and local `data/cb/*.json` official statements before allow-listed Tavily;
five gates run before anything renders.
"""

from __future__ import annotations

from fxradar.ask import config, log, render, retrieve, route, rules
from fxradar.ask.render import Card, apply_gates
from fxradar.ask.retrieve import ALLOWLIST, Evidence, find_official
from fxradar.ask.route import route as route_question
from fxradar.ask.route import route_with_meta
from fxradar.ask.rules import (
    MarketResolution,
    Route,
    detect_pair_word,
    detect_uncovered_currency,
    pre_route,
    resolve_market_mention,
)

__all__ = [
    "ALLOWLIST",
    "Card",
    "Evidence",
    "MarketResolution",
    "Route",
    "apply_gates",
    "config",
    "detect_pair_word",
    "detect_uncovered_currency",
    "find_official",
    "log",
    "pre_route",
    "render",
    "resolve_market_mention",
    "retrieve",
    "route",
    "route_question",
    "route_with_meta",
    "rules",
]
