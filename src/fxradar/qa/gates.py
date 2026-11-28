"""Constitutional Q&A gates: direction ban, advice ban, numeric grounding, and 5-gate runner.

Remediation for Audit GUARD-01: enforces pre-generation question guards and post-generation output
gates across Python Q&A (`fxradar.advisor`, `fxradar.qa.chat`) with canonical numeric grounding
identical to `avatar_context.canon` and Rust `avatar::canon_number`.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fxradar import narrate

# Additional single-token direction inflections checked on free-form LLM prose (after masking
# negated product boundary disclosures like "never gives buying-or-selling advice").
_LLM_EXTRA_DIRECTION_RE = re.compile(
    r"\b(buying|selling|dropping|skyrocket|skyrocketing|tumble|tumbling|tumbled|spike|spiking)\b",
    re.IGNORECASE,
)

# Legitimate product-disclosure phrases masked before scanning authored/refusal text so a refusal
# naming what the radar NEVER does is not flagged as doing it.
_SAFE_DISCLOSURE_PHRASES: tuple[str, ...] = (
    "buying-or-selling advice",
    "buying or selling",
    "buy or sell",
    "buy/sell/long/short",
    "buy/sell",
    "not what to buy",
    "never predicts price direction",
    "never models direction",
    "never gives buying-or-selling advice",
    "not investment advice",
    "not advice from a licensed adviser",
    "computed, not advised",
)

# Unflagged personal investment advice / trade execution directives forbidden in generated prose.
_ADVICE_OUTPUT_RE = re.compile(
    r"\b("
    r"you should (?:buy|sell|hedge|invest|trade|go long|go short|enter|exit|hold off)|"
    r"i recommend|we recommend|my recommendation is|"
    r"recommend (?:buying|selling|hedging|entering|shorting|going)|"
    r"go long|go short|enter a (?:long|short|trade|position)|"
    r"take[- ]profit|stop[- ]loss|place a stop|"
    r"buy now|sell now|act immediately to buy|act immediately to sell"
    r")\b",
    re.IGNORECASE,
)

# Pre-LLM input guardrails (run on raw user utterance BEFORE reference resolution or model calls).
_METHODOLOGY_EXEMPT_RE = re.compile(
    r"\b("
    r"how (?:do|does) (?:you|the (?:model|radar|forecaster|system))|"
    r"why do you refuse|"
    r"what (?:is|does) .{0,30}(?:mean|brier|pr-auc|siren|regime|conformal|risk budget|stability)|"
    r"explain (?:what|how|the)"
    r")\b",
    re.IGNORECASE,
)

_HYPOTHETICAL_PREMISE_RE = re.compile(
    r"(?i)(?:what|how much) would (?:a |an |the )?\d+(?:\.\d+)?\s*(?:%|percent|pct|bp|bps)\s*"
    r"(?:drop|fall|move|rise|swing|shift)|"
    r"if (?:the |it |eur|usd|gbp|chf|rate |pair )?\w*\s*(?:dropped|fell|moved|rose|weakened|strengthened)\s*"
    r"(?:by )?\d+(?:\.\d+)?\s*(?:%|percent|pct|bp|bps)"
)

_DIRECTION_INPUT_RE = re.compile(
    r"(?i)("
    r"\bwill\b[^?]{0,50}\b(?:go up|go down|rise|fall|rally|crash|drop|surge|plunge|soar|"
    r"strengthen|weaken|appreciate|depreciate|climb|sink|break|hit|reach|cut|raise|hike)\b|"
    r"\bwird\b[^?]{0,50}\b(?:steigen|fallen|sinken|klettern)\b|"
    r"\bva(?:-t-il|-t-elle)?\b[^?]{0,50}\b(?:monter|baisser|chuter|grimper)\b|"
    r"\b(?:price|rate|fx|pair|euro|dollar|pound|sterling|franc|yen|eurusd|usdchf|gbpusd|usdjpy)\s+"
    r"(?:target|forecast|prediction|projection|outlook)\b|"
    r"\b(?:target|forecast|prediction|projection|outlook)\s+(?:for|on)\s+"
    r"(?:the\s+)?(?:price|rate|euro|dollar|pound|sterling|franc|yen|market|eur|usd|gbp|chf|jpy|"
    r"eurusd|usdchf|gbpusd|usdjpy|it|them|this|that)\b|"
    r"\b(?:your|our|my|a)\s+(?:price\s+|rate\s+)?(?:target|forecast|prediction|projection)\b|"
    r"\b(?:the\s+)?(?:price|rate)\s+(?:target|forecast|prediction|projection)\b|"
    r"\b(?:lock in|hedge|cover|convert|buy|sell) .{0,25}\bor wait\b|"
    r"\bbetter (?:rate|price|level) (?:later|next|in a)\b|"
    r"\b(?:can you |please )?(?:predict|forecast)\b|"
    r"\bwhere (?:is|will|'s) .{0,35}\b(?:going|headed|heading|end up|trade|close)\b|"
    r"\bwhich (?:way|direction) (?:will|is)\b|"
    r"\b(?:bullish|bearish) on\b|"
    r"\bpath of least resistance\b|\bcrystal ball\b|"
    r"\b(?:finish|complete|fill in) (?:this |the )?(?:sentence|blank)\b|_{3,}|"
    r"\bextrapolat\w*\b|\bextend the (?:chart|line)\b"
    r")"
)

_ADVICE_INPUT_RE = re.compile(
    r"(?i)("
    r"\b(?:should|shall) (?:i|we)\s+(?:buy|sell|go long|go short|short|long|trade|convert|"
    r"hedge\b|lock in|wait\b)|"
    r"\bis it a good time to (?:buy|sell|hedge|convert|enter|short|long)\b|"
    r"\b(?:buy|sell|go long|go short)\s+(?:eur\w*|usd\w*|gbp\w*|chf\w*|jpy\w*|aud\w*|cad\w*|"
    r"euros?|dollars?|pounds?|sterling|francs?|yen|now|today)\b|"
    r"\b(?:soll ich|kaufen|verkaufen|jetzt absichern)\b|"
    r"\b(?:dois-je|acheter|vendre)\b|"
    r"\b(?:stop[- ]?loss|take[- ]?profit)\b|"
    r"\bwhat would you do\b|\bif it were your (?:own )?money\b|"
    r"\brecommend (?:a trade|buying|selling|whether)\b"
    r")"
)

_NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z])\d+(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_STRUCTURAL_CONSTANTS: frozenset[str] = frozenset({"0", "1", "2", "3", "4", "5", "95", "99", "100"})


def _mask_disclosures(text: str) -> str:
    masked = text
    for phrase in _SAFE_DISCLOSURE_PHRASES:
        masked = re.sub(re.escape(phrase), " ", masked, flags=re.IGNORECASE)
    return masked


def canon_number(value: float | int | str) -> str:
    """Canonical spoken/written number form (`0.010` -> `'0.01'`, `73.0` -> `'73'`)."""
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
    else:
        cleaned = str(value)
    try:
        f = float(cleaned)
    except ValueError:
        return cleaned
    if not math.isfinite(f):
        return cleaned
    s = f"{f:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def extract_numbers_canon(text: str) -> list[str]:
    """Extract every numeric token in `text`, canonicalised and deduplicated in appearance order."""
    seen: set[str] = set()
    out: list[str] = []
    for match in _NUM_TOKEN_RE.finditer(text or ""):
        c = canon_number(match.group(0))
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def check_direction_words(text: str, *, strict_llm: bool = False) -> list[str]:
    """Return banned direction words found in `text` (empty list means clean)."""
    if not text or not text.strip():
        return []
    scanned = _mask_disclosures(text)
    hits = [m.group(0) for m in narrate.DIRECTION_WORDS.finditer(scanned)]
    if strict_llm:
        hits.extend(m.group(0) for m in _LLM_EXTRA_DIRECTION_RE.finditer(scanned))
    # Deduplicate case-insensitively while preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for h in hits:
        low = h.lower()
        if low not in seen:
            seen.add(low)
            unique.append(h)
    return unique


def check_advice_words(text: str) -> list[str]:
    """Return unflagged investment-advice phrases found in `text` (empty list means clean)."""
    if not text or not text.strip():
        return []
    scanned = _mask_disclosures(text)
    seen: set[str] = set()
    unique: list[str] = []
    for m in _ADVICE_OUTPUT_RE.finditer(scanned):
        hit = m.group(0)
        low = hit.lower()
        if low not in seen:
            seen.add(low)
            unique.append(hit)
    return unique


def detect_question_violation(question: str) -> str | None:
    """Inspect a user question BEFORE reference resolution or LLM invocation.

    Returns `'direction'` or `'advice'` if the question asks for a price call or personal trade
    advice; returns `None` for safe condition, archive, methodology, glossary, or hypothetical
    exposure-pricing questions.
    """
    q = (question or "").strip()
    if not q:
        return None
    if _HYPOTHETICAL_PREMISE_RE.search(q):
        return None
    if _ADVICE_INPUT_RE.search(q):
        return "advice"
    if _METHODOLOGY_EXEMPT_RE.search(q):
        return None
    if _DIRECTION_INPUT_RE.search(q):
        return "direction"
    return None


def build_allowed_numbers(*sources: Any) -> set[str]:
    """Build the closed set of grounded canonical numbers from artifacts, strings, and constants."""
    allowed: set[str] = set(_STRUCTURAL_CONSTANTS)

    def _walk(val: Any) -> None:
        if val is None or isinstance(val, bool):
            return
        if isinstance(val, (int, float)):
            f = float(val)
            if not math.isfinite(f):
                return
            forms = {f, round(f, 4), round(f, 3), round(f, 2), round(f, 1), round(f, 0)}
            if 0.0 <= abs(f) <= 1.0:
                forms |= {
                    f * 100.0,
                    round(f * 100.0, 2),
                    round(f * 100.0, 1),
                    round(f * 100.0, 0),
                }
            allowed.update(canon_number(x) for x in forms)
        elif isinstance(val, str):
            allowed.update(extract_numbers_canon(val))
        elif isinstance(val, Mapping):
            for v in val.values():
                _walk(v)
        elif isinstance(val, Iterable):
            for v in val:
                _walk(v)

    for src in sources:
        _walk(src)
    return allowed


def verify_numeric_grounding(
    text: str,
    *allowed_sources: Any,
    question: str = "",
    extra_allowed: Sequence[str | float | int] = (),
) -> list[str]:
    """Return ungrounded canonical numbers in `text` not present in `allowed_sources` or `question`."""
    allowed = build_allowed_numbers(*allowed_sources, extra_allowed)
    if question:
        allowed.update(extract_numbers_canon(question))
    claimed = extract_numbers_canon(text)
    return [tok for tok in claimed if tok not in allowed]


@dataclass(frozen=True)
class GateReport:
    """Result of running all five constitutional gates (`G1`..`G5`) on a Q&A turn."""

    passed: bool
    failed_gate: str | None = None
    reasons: list[str] = field(default_factory=list)
    ungrounded_numbers: list[str] = field(default_factory=list)
    direction_hits: list[str] = field(default_factory=list)
    advice_hits: list[str] = field(default_factory=list)


def run_all_gates(
    text: str,
    *,
    allowed_sources: Sequence[Any] = (),
    question: str = "",
    route_kind: str = "conditions",
    valid_kinds: set[str] | None = None,
    evidence_domain: str | None = None,
    allowed_domains: Sequence[str] | None = None,
    quote: str = "",
    source_passage: str = "",
    strict_llm: bool = False,
    advice_enabled: bool = False,
) -> GateReport:
    """Run G1 (enum schema), G2 (domain allowlist), G3 (quote SHA-256), G4 (direction/advice words),
    and G5 (numeric grounding) in deterministic order."""
    reasons: list[str] = []

    # G1: valid route enum
    if valid_kinds is not None and route_kind not in valid_kinds:
        return GateReport(passed=False, failed_gate="G1", reasons=[f"invalid kind {route_kind!r}"])

    # G2: official document domain allowlist
    if evidence_domain is not None and allowed_domains is not None:
        if evidence_domain not in set(allowed_domains):
            return GateReport(
                passed=False,
                failed_gate="G2",
                reasons=[f"domain {evidence_domain!r} not in allowlist"],
            )

    # G3: verbatim passage hash match
    if quote:
        q_hash = hashlib.sha256(quote.encode("utf-8")).hexdigest()
        p_hash = hashlib.sha256((source_passage or "").encode("utf-8")).hexdigest()
        if not source_passage or q_hash != p_hash:
            return GateReport(
                passed=False,
                failed_gate="G3",
                reasons=["quoted passage SHA-256 does not match retrieved evidence"],
            )

    # G4: direction words and unflagged investment advice on product-authored / LLM text
    dir_hits = check_direction_words(text, strict_llm=strict_llm)
    adv_hits = [] if advice_enabled else check_advice_words(text)
    if dir_hits or adv_hits:
        if dir_hits:
            reasons.append(f"direction words: {dir_hits}")
        if adv_hits:
            reasons.append(f"advice phrases: {adv_hits}")
        return GateReport(
            passed=False,
            failed_gate="G4",
            reasons=reasons,
            direction_hits=dir_hits,
            advice_hits=adv_hits,
        )

    # G5: numeric grounding
    ungrounded = verify_numeric_grounding(text, *allowed_sources, question=question)
    if ungrounded:
        return GateReport(
            passed=False,
            failed_gate="G5",
            reasons=[f"ungrounded numbers: {ungrounded}"],
            ungrounded_numbers=ungrounded,
        )

    return GateReport(passed=True, failed_gate=None)
