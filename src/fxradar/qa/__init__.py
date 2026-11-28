"""Grounded Q&A gates and stateful multi-turn chat engine (`fxradar.qa`)."""

from __future__ import annotations

from fxradar.qa.chat import CHAT_ROUTES, ChatSessionState, ChatTurnResponse, RadarChatSession
from fxradar.qa.gates import (
    GateReport,
    build_allowed_numbers,
    canon_number,
    check_advice_words,
    check_direction_words,
    detect_question_violation,
    extract_numbers_canon,
    run_all_gates,
    verify_numeric_grounding,
)

__all__ = [
    "CHAT_ROUTES",
    "ChatSessionState",
    "ChatTurnResponse",
    "GateReport",
    "RadarChatSession",
    "build_allowed_numbers",
    "canon_number",
    "check_advice_words",
    "check_direction_words",
    "detect_question_violation",
    "extract_numbers_canon",
    "run_all_gates",
    "verify_numeric_grounding",
]
