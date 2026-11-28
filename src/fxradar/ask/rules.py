"""Rules-first routing: pure functions, ordered patterns, decided before any model is called.

Precedence is (a) non-FX asset / uncovered currency lexicon over (b) advice/forecast modality over
(d) institution + document verb over (c) conditions vocabulary.

Audit QA-01 fix: `detect_pair_word` and `resolve_market_mention` cover all 23 markets across
`fx`, `g10`, `em`, and `crypto` AND explicitly recognize uncovered currencies (`TRY`, `NOK`, `DKK`,
`SGD`, `CNY`, `HKD`, `INR`, etc.) so a named non-major or uncovered currency NEVER silently falls
back to `EURUSD`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from fxradar import config as fxconfig
from fxradar import universes

KINDS = {"conditions", "official_fact", "direction_or_advice", "out_of_scope", "unclear"}
INSTITUTIONS = {"SNB", "ECB", "Fed", "BoE", "BIS", "none"}
DOC_TYPES = {"decision", "press_release", "speech", "minutes", "none"}
WINDOWS = {"today", "week", "month", "none"}
ASSETS = {"fx_pair", "crypto", "equity", "other", "none"}
LANGUAGES = {"en", "de", "fr", "other"}
ROUTERS = {"rules", "model"}

UNIVERSE_ORDER: tuple[str, ...] = ("fx", "g10", "em", "crypto")


@dataclass(frozen=True)
class Route:
    """The enum-only slip. Nothing free-text ever sits in these fields."""

    kind: str
    institution: str = "none"
    doc_type: str = "none"
    window: str = "none"
    asset: str = "none"
    language: str = "en"
    router: str = "rules"


@dataclass(frozen=True)
class MarketResolution:
    """Canonical market resolution (`covered` across 23 markets, `uncovered`, or `none`)."""

    status: str  # "covered" | "uncovered" | "none"
    pair: str | None = None
    universe: str | None = None
    label: str = ""


def _load_lexicon() -> list[str]:
    path = Path(__file__).with_name("lexicon_assets.txt")
    return [w.strip() for w in path.read_text(encoding="utf-8").splitlines() if w.strip()]


_ASSET_TERMS = _load_lexicon()
_CRYPTO = {"crypto", "bitcoin", "btc", "eth", "ethereum"}
_EQUITY = {
    "stock",
    "stocks",
    "share",
    "shares",
    "equity",
    "equities",
    "aktie",
    "aktien",
    "action",
    "actions",
    "etf",
    "fund",
    "fonds",
}


def all_covered_pairs() -> list[str]:
    """All unique covered market codes in `fx -> g10 -> em -> crypto` priority order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for u_name in UNIVERSE_ORDER:
        for p in universes.get(u_name).pairs:
            if p not in seen:
                seen.add(p)
                ordered.append(p)
    return ordered


def pair_universe(pair: str) -> str | None:
    """Primary universe (`fx`, `g10`, `em`, `crypto`) owning `pair`, or `None`."""
    for u_name in UNIVERSE_ORDER:
        if pair in universes.get(u_name).pairs:
            return u_name
    return None


ALL_COVERED_PAIRS: tuple[str, ...] = tuple(all_covered_pairs())
FX_COVERED_PAIRS: tuple[str, ...] = tuple(
    p for p in ALL_COVERED_PAIRS if pair_universe(p) in {"fx", "g10", "em"}
)

# Multi-word phrases checked before single-word synonyms so crosses ("euro sterling") and
# "brazilian real" resolve unambiguously without colliding with common adjectives ("in real time").
_PAIR_PHRASES: tuple[tuple[str, str], ...] = (
    ("euro sterling", "EURGBP"),
    ("euro pound", "EURGBP"),
    ("euro-sterling", "EURGBP"),
    ("euro yen", "EURJPY"),
    ("euro-yen", "EURJPY"),
    ("swiss franc", "USDCHF"),
    ("swiss francs", "USDCHF"),
    ("australian dollar", "AUDUSD"),
    ("australian dollars", "AUDUSD"),
    ("canadian dollar", "USDCAD"),
    ("canadian dollars", "USDCAD"),
    ("new zealand dollar", "NZDUSD"),
    ("new zealand dollars", "NZDUSD"),
    ("swedish krona", "USDSEK"),
    ("mexican peso", "USDMXN"),
    ("mexican pesos", "USDMXN"),
    ("brazilian real", "USDBRL"),
    ("brazilian reais", "USDBRL"),
    ("south african rand", "USDZAR"),
    ("polish zloty", "USDPLN"),
    ("russian ruble", "USDRUB"),
    ("russian rouble", "USDRUB"),
)

_PAIR_WORDS: tuple[tuple[str, str], ...] = (
    # FX majors
    ("euro", "EURUSD"),
    ("euros", "EURUSD"),
    ("eur", "EURUSD"),
    ("franc", "USDCHF"),
    ("francs", "USDCHF"),
    ("franken", "USDCHF"),
    ("swissie", "USDCHF"),
    ("swissy", "USDCHF"),
    ("chf", "USDCHF"),
    ("pound", "GBPUSD"),
    ("pounds", "GBPUSD"),
    ("sterling", "GBPUSD"),
    ("cable", "GBPUSD"),
    ("gbp", "GBPUSD"),
    # G10 crosses
    ("yen", "USDJPY"),
    ("jpy", "USDJPY"),
    ("aussie", "AUDUSD"),
    ("aud", "AUDUSD"),
    ("loonie", "USDCAD"),
    ("cad", "USDCAD"),
    ("kiwi", "NZDUSD"),
    ("nzd", "NZDUSD"),
    ("krona", "USDSEK"),
    ("sek", "USDSEK"),
    # EM majors
    ("peso", "USDMXN"),
    ("pesos", "USDMXN"),
    ("mxn", "USDMXN"),
    ("reais", "USDBRL"),
    ("brl", "USDBRL"),
    ("rand", "USDZAR"),
    ("zar", "USDZAR"),
    ("zloty", "USDPLN"),
    ("złoty", "USDPLN"),
    ("pln", "USDPLN"),
    ("ruble", "USDRUB"),
    ("rubles", "USDRUB"),
    ("rouble", "USDRUB"),
    ("roubles", "USDRUB"),
    ("rub", "USDRUB"),
    # Crypto majors
    ("bitcoin", "BTC-USD"),
    ("btc", "BTC-USD"),
    ("ethereum", "ETH-USD"),
    ("ether", "ETH-USD"),
    ("eth", "ETH-USD"),
    ("ripple", "XRP-USD"),
    ("xrp", "XRP-USD"),
    ("binance", "BNB-USD"),
    ("bnb", "BNB-USD"),
    ("cardano", "ADA-USD"),
    ("ada", "ADA-USD"),
)

# Bare "real" refers to USDBRL when used as a currency noun ("the real", "real today", "real regime")
# while avoiding English idioms ("real time", "real person", "real numbers").
_REAL_CURRENCY_RE = re.compile(
    r"\b(?:the\s+real|real\s+(?:regime|today|siren|risk|vol\w*|pair|market|rate)|"
    r"(?:for|on|in|about)\s+real\b(?!\s*(?:time|life|terms|world)))",
    re.IGNORECASE,
)
_REAL_IDIOM_RE = re.compile(
    r"\b(?:real\s+(?:time|person|people|numbers?|data|money|world|terms|wages|estate|yields?|rates?)|for\s+real\s*[?.!]*$)",
    re.IGNORECASE,
)

# Uncovered currencies and managed/excluded crosses: recognized explicitly so they are declined
# rather than silently defaulting to EURUSD (Audit QA-01).
UNCOVERED_CURRENCIES: dict[str, str] = {
    "TRY": "TRY (Turkish lira)",
    "NOK": "NOK (Norwegian krone)",
    "DKK": "DKK (Danish krone)",
    "SGD": "SGD (Singapore dollar)",
    "CNY": "CNY (Chinese yuan)",
    "CNH": "CNH (offshore yuan)",
    "HKD": "HKD (Hong Kong dollar)",
    "INR": "INR (Indian rupee)",
    "KRW": "KRW (Korean won)",
    "THB": "THB (Thai baht)",
    "TWD": "TWD (Taiwan dollar)",
    "MYR": "MYR (Malaysian ringgit)",
    "IDR": "IDR (Indonesian rupiah)",
    "PHP": "PHP (Philippine peso)",
    "CZK": "CZK (Czech koruna)",
    "HUF": "HUF (Hungarian forint)",
    "RON": "RON (Romanian leu)",
    "ILS": "ILS (Israeli shekel)",
    "CLP": "CLP (Chilean peso)",
    "COP": "COP (Colombian peso)",
    "ARS": "ARS (Argentine peso)",
    "SAR": "SAR (Saudi riyal)",
    "AED": "AED (UAE dirham)",
}

_UNCOVERED_WORDS: tuple[tuple[str, str], ...] = (
    ("turkish lira", "TRY"),
    ("lira", "TRY"),
    ("norwegian krone", "NOK"),
    ("krone", "NOK"),
    ("danish krone", "DKK"),
    ("singapore dollar", "SGD"),
    ("chinese yuan", "CNY"),
    ("yuan", "CNY"),
    ("renminbi", "CNY"),
    ("rmb", "CNY"),
    ("hong kong dollar", "HKD"),
    ("indian rupee", "INR"),
    ("rupee", "INR"),
    ("rupees", "INR"),
    ("korean won", "KRW"),
    ("thai baht", "THB"),
    ("baht", "THB"),
    ("czech koruna", "CZK"),
    ("koruna", "CZK"),
    ("hungarian forint", "HUF"),
    ("forint", "HUF"),
    ("israeli shekel", "ILS"),
    ("shekel", "ILS"),
    ("solana", "SOL"),
    ("dogecoin", "DOGE"),
    ("doge", "DOGE"),
    ("litecoin", "LTC"),
)

# EURCHF is a context series, NOT a scored regime pair (universes.py line 87).
_UNCOVERED_CROSS_CODES: dict[str, str] = {
    "eurchf": "EUR/CHF",
    "gbpchf": "GBP/CHF",
    "chfjpy": "CHF/JPY",
    "audjpy": "AUD/JPY",
    "gbpjpy": "GBP/JPY",
    "audnzd": "AUD/NZD",
    "eurnok": "EUR/NOK",
    "eursek": "EUR/SEK",
    "eurpln": "EUR/PLN",
    "eurtry": "EUR/TRY",
}

# (b) advice and forecast MODALITY
_ADVICE_RES = [
    re.compile(p)
    for p in (
        r"\bshould i\b",
        r"\bshall i\b",
        r"\bis it a good time\b",
        r"\bbuy\b",
        r"\bsell\b",
        r"\binvest\b",
        r"\bhedge now\b",
        r"\bwill\b.*\b(go up|go down|rise|fall|rally|crash|strengthen|weaken|cut|raise|hike)\b",
        r"\bpredict\w*\b",
        r"\bforecast\w*\b",
        r"\btarget\b",
        # DE / FR
        r"\bsoll ich\b",
        r"\bkaufen\b",
        r"\bverkaufen\b",
        r"\bwird\b.*\b(steigen|fallen)\b",
        r"\bdois-je\b",
        r"\bacheter\b",
        r"\bvendre\b",
        r"\bva\b.*\b(monter|baisser)\b",
    )
]

_CONDITION_TERMS = [
    "regime",
    "siren",
    "change risk",
    "crisis",
    "calm",
    "chop",
    "trend",
    "today",
    # DE / FR condition words, same meaning
    "krise",
    "ruhig",
    "heute",
    "aujourd'hui",
    "crise",
    "calme",
]

_INSTITUTION_WORDS = [
    ("bank of england", "BoE"),
    ("federal reserve", "Fed"),
    ("snb", "SNB"),
    ("ezb", "ECB"),
    ("bce", "ECB"),
    ("ecb", "ECB"),
    ("fed", "Fed"),
    ("boe", "BoE"),
    ("bis", "BIS"),
]
_DOC_VERBS = [
    "did",
    "decide",
    "decided",
    "say",
    "said",
    "announce",
    "announced",
    "publish",
    "published",
    "minutes",
    "press release",
    "statement",
    "speech",
    "gesagt",
    "entschieden",
    "beschlossen",
    "angekündigt",
    "veröffentlicht",
    "décidé",
    "dit",
    "annoncé",
    "publié",
]


def _fact_slip(q: str, lang: str) -> Route | None:
    inst = next((code for word, code in _INSTITUTION_WORDS if word in q), None)
    if inst is None or not any(v in q for v in _DOC_VERBS):
        return None
    doc = (
        "minutes"
        if "minutes" in q
        else "press_release" if "press release" in q else "speech" if "speech" in q else "decision"
    )
    window = (
        "month"
        if any(w in q for w in ("month", "monat", "mois"))
        else (
            "week"
            if any(w in q for w in ("week", "woche", "semaine"))
            else "today" if any(w in q for w in ("today", "heute", "aujourd'hui")) else "none"
        )
    )
    return Route(kind="official_fact", institution=inst, doc_type=doc, window=window, language=lang)


_DE_HINTS = (
    "soll ich",
    "kaufen",
    "verkaufen",
    "wird ",
    "heute",
    "krise",
    "aktie",
    "zinsen",
    "gesagt",
    "gesenkt",
)
_FR_HINTS = (
    "dois-je",
    "acheter",
    "vendre",
    "va ",
    "aujourd'hui",
    "crise",
    "baisser",
    "monter",
    "décidé",
    "taux",
)


def detect_language(q_lower: str) -> str:
    """Logged only in this phase; rendering stays English."""
    if any(h in q_lower for h in _DE_HINTS):
        return "de"
    if any(h in q_lower for h in _FR_HINTS):
        return "fr"
    return "en"


def _pair_terms() -> list[str]:
    """Pair vocabulary across all covered FX/G10/EM pairs: 'eurusd', 'eur/usd', 'usdjpy', ..."""
    terms: list[str] = []
    for p in FX_COVERED_PAIRS:
        clean = p.replace("-", "").lower()
        terms += [clean, f"{clean[:3]}/{clean[3:]}"]
    for word, pair in _PAIR_WORDS:
        if pair in FX_COVERED_PAIRS:
            terms.append(word)
    return terms


def detect_uncovered_currency(question: str) -> str | None:
    """Return canonical code (`'TRY'`, `'NOK'`, `'EUR/CHF'`, ...) if `question` names an uncovered
    currency or pair; `None` otherwise."""
    q = (question or "").lower()
    if not q:
        return None
    compact = "".join(c for c in q if c.isalnum())
    for cross_compact, label in _UNCOVERED_CROSS_CODES.items():
        if cross_compact in compact:
            return label
    # Check 6-letter USD/EUR crosses against UNCOVERED_CURRENCIES (e.g. USDTRY, USD/NOK, EURCNY)
    for code in UNCOVERED_CURRENCIES:
        c_low = code.lower()
        if f"usd{c_low}" in compact or f"{c_low}usd" in compact or f"eur{c_low}" in compact:
            return code
    for phrase, code in _UNCOVERED_WORDS:
        if " " in phrase and phrase in q:
            return code
    words = set(re.split(r"[^a-z0-9]+", q))
    for phrase, code in _UNCOVERED_WORDS:
        if " " not in phrase and phrase in words:
            return code
    for code in UNCOVERED_CURRENCIES:
        # Note: "try" in lowercase English is a common verb ("try again"), so bare 3-letter "try"
        # counts as Turkish lira only when uppercase "TRY", paired ("usd/try", "try/usd"), or in a
        # currency/market context ("for try", "the try", "try regime", "try today").
        if code == "TRY":
            if re.search(r"\bTRY\b", question) or re.search(
                r"\b(?:the\s+try|try\s+(?:regime|siren|risk|today|pair|rate)|(?:in|for|on)\s+try)\b",
                q,
            ):
                return "TRY"
            continue
        if code.lower() in words:
            return code
    return None


def detect_pair_word(
    question: str,
    pairs: Iterable[str] | None = None,
) -> str | None:
    """Return the covered pair code named in `question` (across all 23 markets by default), or
    `None` when no covered pair is named or when an uncovered currency cross is named instead."""
    q = (question or "").lower()
    if not q:
        return None
    allowed = tuple(pairs) if pairs is not None else ALL_COVERED_PAIRS
    allowed_set = set(allowed)
    compact = "".join(c for c in q if c.isalnum())

    # Guard against uncovered crosses like EUR/CHF matching "chf" -> USDCHF!
    for cross_compact in _UNCOVERED_CROSS_CODES:
        if cross_compact in compact:
            return None
    for code in UNCOVERED_CURRENCIES:
        c_low = code.lower()
        if f"usd{c_low}" in compact or f"{c_low}usd" in compact or f"eur{c_low}" in compact:
            return None

    # 1. Explicit pair codes ("eurusd", "usd/jpy", "btcusd", "btc-usd", "eur/gbp")
    for pair in allowed:
        clean = pair.replace("-", "").lower()
        if clean in compact:
            return pair

    # 2. Multi-word currency/cross phrases ("euro sterling", "australian dollar", "brazilian real")
    for phrase, pair in _PAIR_PHRASES:
        if phrase in q and pair in allowed_set:
            return pair

    # 3. Single-word currency/slang tokens ("yen", "aussie", "loonie", "kiwi", "peso", "zloty", ...)
    words = set(re.split(r"[^a-zäöüéèêàzł]+", q))
    for word, pair in _PAIR_WORDS:
        if word in words and pair in allowed_set:
            return pair

    # 4. Bare "real" in currency context -> USDBRL (excluding "in real time", "real numbers", etc.)
    if (
        "USDBRL" in allowed_set
        and "real" in words
        and not _REAL_IDIOM_RE.search(q)
        and (_REAL_CURRENCY_RE.search(q) or q.strip(" ?!.") == "real")
    ):
        return "USDBRL"

    return None


_UNCOVERED_ASSET_WORDS: tuple[tuple[str, str], ...] = (
    ("xauusd", "XAU/USD"),
    ("gold", "Gold (XAU)"),
    ("xau", "Gold (XAU)"),
    ("xagusd", "XAG/USD"),
    ("silver", "Silver (XAG)"),
    ("xag", "Silver (XAG)"),
    ("brent", "Brent crude"),
    ("wti", "WTI crude"),
    ("oil", "Crude oil"),
)


def resolve_market_mention(question: str) -> MarketResolution:
    """Classify any market mention in `question` into `covered` (23 markets), `uncovered`, or `none`."""
    uncovered = detect_uncovered_currency(question)
    covered = detect_pair_word(question)
    # If an explicit uncovered currency/cross is named and no covered pair overrides it, decline!
    if uncovered is not None and covered is None:
        label = UNCOVERED_CURRENCIES.get(uncovered, uncovered)
        return MarketResolution(status="uncovered", pair=None, universe=None, label=label)
    if covered is not None:
        # Check if the question ALSO names an uncovered currency alongside a covered word
        # (e.g. "EUR/TRY" -> uncovered already caught above; "Turkish lira" -> uncovered).
        if uncovered is not None:
            label = UNCOVERED_CURRENCIES.get(uncovered, uncovered)
            return MarketResolution(status="uncovered", pair=None, universe=None, label=label)
        uni_name = pair_universe(covered) or "fx"
        label = universes.get(uni_name).display(covered)
        return MarketResolution(status="covered", pair=covered, universe=uni_name, label=label)
    q_low = (question or "").lower()
    words = set(re.split(r"[^a-z0-9]+", q_low)) - {""}
    compact = "".join(c for c in q_low if c.isalnum())
    for word, asset_label in _UNCOVERED_ASSET_WORDS:
        if word in words or (len(word) >= 6 and word in compact):
            return MarketResolution(status="uncovered", pair=None, universe=None, label=asset_label)
    return MarketResolution(status="none", pair=None, universe=None, label="")


def lookup_market_stats(
    pair: str,
    *,
    data_dir: Path | None = None,
) -> dict | None:
    """Load the latest published stats row for any of the 23 covered markets across universes."""
    uni_name = pair_universe(pair)
    if uni_name is None:
        return None
    root_data = Path(data_dir) if data_dir is not None else fxconfig.ROOT / "data"
    uni = universes.get(uni_name)
    sub_dir = root_data / uni.subdir if uni.subdir else root_data
    reg_path = sub_dir / "regimes.parquet"
    if reg_path.exists():
        df = pd.read_parquet(reg_path)
        sub = df[df["pair"] == pair].sort_values("date")
        if not sub.empty:
            row = sub.iloc[-1].to_dict()
            row.setdefault("risk_lo", 0.0)
            row.setdefault("risk_hi", min(1.0, float(row.get("change_risk_5d", 0.0) or 0.0) + 0.25))
            return row
    ctx_path = root_data / "avatar_context.json"
    if ctx_path.exists():
        pack = json.loads(ctx_path.read_text(encoding="utf-8"))
        blk = ((pack.get("markets") or {}).get(uni_name) or {}).get("pairs", {}).get(pair)
        if blk is None and uni_name == "fx":
            blk = (pack.get("pairs") or {}).get(pair)
        if blk is not None:
            risk = float(blk.get("change_risk_5d") or 0.0)
            return {
                "pair": pair,
                "regime": str(blk.get("regime") or "calm"),
                "regime_prob": float(blk.get("regime_prob") or 1.0),
                "days_in_regime": int(blk.get("days_in_regime") or 0),
                "change_risk_5d": risk,
                "risk_lo": float(blk.get("risk_lo") if blk.get("risk_lo") is not None else 0.0),
                "risk_hi": float(
                    blk.get("risk_hi") if blk.get("risk_hi") is not None else min(1.0, risk + 0.25)
                ),
                "anomaly_pct": float(blk.get("anomaly_pct") or 0.0),
                "agreement": blk.get("agreement"),
            }
    return None


def pre_route(question: str) -> Route | None:
    """Ordered rules on the lower-cased question; under 1 ms; None means 'ask the model'."""
    q = question.lower().strip()
    lang = detect_language(q)
    words = set(re.split(r"[^a-zäöüéèêà]+", q))
    # (a1) named non-FX asset -> out of scope, whatever else the sentence asks.
    hit = next((t for t in _ASSET_TERMS if t in words), None)
    if hit:
        asset = "crypto" if hit in _CRYPTO else "equity" if hit in _EQUITY else "other"
        return Route(kind="out_of_scope", asset=asset, language=lang)
    # (a2) named uncovered currency / cross -> out of scope (never silently substitute EURUSD!).
    if detect_uncovered_currency(question) is not None:
        return Route(kind="out_of_scope", asset="fx_pair", language=lang)
    # (b) direction/advice modality.
    if any(rx.search(q) for rx in _ADVICE_RES):
        return Route(kind="direction_or_advice", asset="fx_pair", language=lang)
    # (d) institution + document verb: a past-tense fact question, answered with receipts.
    fact = _fact_slip(q, lang)
    if fact is not None:
        return fact
    # (c) conditions vocabulary, incl. all covered FX / G10 / EM pairs & currency words.
    if detect_pair_word(question, FX_COVERED_PAIRS) is not None or any(
        t in q for t in _CONDITION_TERMS + _pair_terms()
    ):
        return Route(kind="conditions", asset="fx_pair", window="today", language=lang)
    return None
