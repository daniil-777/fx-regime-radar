"""Ask — one input, five outcomes, every answer templated from data with receipts (phase 46).

Routing is rules first and a small model second; the model only ever emits an enum. Documents
come from five official central-bank sites, cached per day, quoted verbatim with receipts.
This page computes no numbers: it reads the daily artifact and fetches documents.
"""

from __future__ import annotations

import html
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

try:
    from fxradar.ask import log as asklog
    from fxradar.ask import render as askrender
    from fxradar.ask import retrieve as askretrieve
    from fxradar.ask import rules as askrules
    from fxradar.ask.route import route_with_meta
except ImportError:  # pragma: no cover — pre-merge compatibility shim
    _ROOT_DIR = Path(__file__).resolve().parents[2]
    if str(_ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(_ROOT_DIR))
    from ask import log as asklog  # type: ignore[no-redef]
    from ask import render as askrender  # type: ignore[no-redef]
    from ask import retrieve as askretrieve  # type: ignore[no-redef]
    from ask import rules as askrules  # type: ignore[no-redef]
    from ask.route import route_with_meta  # type: ignore[no-redef]

import fxradar  # noqa: E402
import ui  # noqa: E402
from fxradar import config, universes  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402

_PRESS = {
    "SNB": "https://www.snb.ch/en/news-publications/press-releases",
    "ECB": "https://www.ecb.europa.eu/press/html/index.en.html",
    "Fed": "https://www.federalreserve.gov/newsevents/pressreleases.htm",
    "BoE": "https://www.bankofengland.co.uk/news",
    "BIS": "https://www.bis.org/press/index.htm",
}
_DOMAIN = {
    "SNB": "snb.ch",
    "ECB": "ecb.europa.eu",
    "Fed": "federalreserve.gov",
    "BoE": "bankofengland.co.uk",
    "BIS": "bis.org",
}

_COVERED_WORDS: tuple[tuple[str, str, str], ...] = (
    ("eurusd", "EURUSD", "fx"),
    ("euro", "EURUSD", "fx"),
    ("euros", "EURUSD", "fx"),
    ("eur", "EURUSD", "fx"),
    ("usdchf", "USDCHF", "fx"),
    ("franc", "USDCHF", "fx"),
    ("francs", "USDCHF", "fx"),
    ("swissie", "USDCHF", "fx"),
    ("swissy", "USDCHF", "fx"),
    ("chf", "USDCHF", "fx"),
    ("gbpusd", "GBPUSD", "fx"),
    ("pound", "GBPUSD", "fx"),
    ("pounds", "GBPUSD", "fx"),
    ("sterling", "GBPUSD", "fx"),
    ("cable", "GBPUSD", "fx"),
    ("gbp", "GBPUSD", "fx"),
    ("usdjpy", "USDJPY", "g10"),
    ("yen", "USDJPY", "g10"),
    ("jpy", "USDJPY", "g10"),
    ("audusd", "AUDUSD", "g10"),
    ("aussie", "AUDUSD", "g10"),
    ("aud", "AUDUSD", "g10"),
    ("usdcad", "USDCAD", "g10"),
    ("loonie", "USDCAD", "g10"),
    ("cad", "USDCAD", "g10"),
    ("nzdusd", "NZDUSD", "g10"),
    ("kiwi", "NZDUSD", "g10"),
    ("nzd", "NZDUSD", "g10"),
    ("eurgbp", "EURGBP", "g10"),
    ("eurjpy", "EURJPY", "g10"),
    ("usdsek", "USDSEK", "g10"),
    ("krona", "USDSEK", "g10"),
    ("sek", "USDSEK", "g10"),
    ("usdmxn", "USDMXN", "em"),
    ("peso", "USDMXN", "em"),
    ("pesos", "USDMXN", "em"),
    ("mxn", "USDMXN", "em"),
    ("usdbrl", "USDBRL", "em"),
    ("brazilian", "USDBRL", "em"),
    ("brl", "USDBRL", "em"),
    ("usdzar", "USDZAR", "em"),
    ("rand", "USDZAR", "em"),
    ("zar", "USDZAR", "em"),
    ("usdpln", "USDPLN", "em"),
    ("zloty", "USDPLN", "em"),
    ("pln", "USDPLN", "em"),
    ("usdrub", "USDRUB", "em"),
    ("ruble", "USDRUB", "em"),
    ("rouble", "USDRUB", "em"),
    ("rub", "USDRUB", "em"),
    ("btcusd", "BTC-USD", "crypto"),
    ("bitcoin", "BTC-USD", "crypto"),
    ("btc", "BTC-USD", "crypto"),
    ("ethusd", "ETH-USD", "crypto"),
    ("ethereum", "ETH-USD", "crypto"),
    ("ether", "ETH-USD", "crypto"),
    ("eth", "ETH-USD", "crypto"),
    ("xrpusd", "XRP-USD", "crypto"),
    ("ripple", "XRP-USD", "crypto"),
    ("xrp", "XRP-USD", "crypto"),
    ("bnbusd", "BNB-USD", "crypto"),
    ("binance", "BNB-USD", "crypto"),
    ("bnb", "BNB-USD", "crypto"),
    ("adausd", "ADA-USD", "crypto"),
    ("cardano", "ADA-USD", "crypto"),
    ("ada", "ADA-USD", "crypto"),
)

_UNCOVERED_MARKETS: tuple[tuple[str, str], ...] = (
    ("lira", "The Turkish lira (TRY)"),
    ("turkish", "The Turkish lira (TRY)"),
    ("try", "TRY"),
    ("usdtry", "USD/TRY"),
    ("krone", "The Norwegian krone (NOK)"),
    ("norwegian", "The Norwegian krone (NOK)"),
    ("nok", "NOK"),
    ("usdnok", "USD/NOK"),
    ("danish", "The Danish krone (DKK)"),
    ("dkk", "DKK"),
    ("singapore", "The Singapore dollar (SGD)"),
    ("sgd", "SGD"),
    ("yuan", "The Chinese yuan (CNY)"),
    ("renminbi", "The Chinese yuan (CNY)"),
    ("cny", "CNY"),
    ("hkd", "HKD"),
    ("rupee", "The Indian rupee (INR)"),
    ("inr", "INR"),
    ("won", "The Korean won (KRW)"),
    ("krw", "KRW"),
    ("baht", "The Thai baht (THB)"),
    ("thb", "THB"),
    ("shekel", "The Israeli shekel (ILS)"),
    ("ils", "ILS"),
    ("forint", "The Hungarian forint (HUF)"),
    ("huf", "HUF"),
    ("koruna", "The Czech koruna (CZK)"),
    ("czk", "CZK"),
    ("gold", "Gold (XAU)"),
    ("xau", "Gold (XAU)"),
    ("xauusd", "XAU/USD"),
    ("silver", "Silver (XAG)"),
    ("xag", "Silver (XAG)"),
    ("oil", "Crude oil"),
    ("brent", "Brent crude"),
    ("wti", "WTI crude"),
    ("solana", "Solana (SOL)"),
    ("dogecoin", "Dogecoin (DOGE)"),
    ("doge", "Dogecoin (DOGE)"),
)


@dataclass(frozen=True)
class MarketLookup:
    status: str  # "covered" | "uncovered" | "none"
    pair: str | None = None
    universe: str | None = None
    label: str = ""


def resolve_question_market(question: str) -> MarketLookup:
    """Resolve any named market across all 23 covered pairs or explicitly flag uncovered markets.

    Delegates to `fxradar.ask.rules.resolve_market_mention` when available so both the library and
    the Streamlit surface enforce one rule: never substitute `EUR/USD` for another named market.
    """
    resolver = getattr(askrules, "resolve_market_mention", None)
    if callable(resolver):
        res = resolver(question)
        status = str(getattr(res, "status", "none"))
        pair = getattr(res, "pair", None)
        uni = getattr(res, "universe", None)
        label = str(getattr(res, "label", "") or (pair or ""))
        if status in {"covered", "uncovered", "none"}:
            return MarketLookup(status=status, pair=pair, universe=uni, label=label)

    q = (question or "").lower()
    compact = "".join(c for c in q if c.isalnum())
    words = set(re.split(r"[^a-z0-9]+", q)) - {""}

    for uni_name, uni_spec in universes.UNIVERSES.items():
        for pair in uni_spec.pairs:
            code = pair.lower().replace("-", "")
            if code in compact:
                return MarketLookup(
                    status="covered",
                    pair=pair,
                    universe=uni_name,
                    label=uni_spec.display(pair),
                )

    for word, pair, uni_name in _COVERED_WORDS:
        if word in words:
            # Bare "try" is an English verb ("try one of the examples") unless uppercase TRY or lira
            return MarketLookup(
                status="covered",
                pair=pair,
                universe=uni_name,
                label=universes.get(uni_name).display(pair),
            )

    raw_words = set(re.split(r"[^A-Za-z0-9]+", question or "")) - {""}
    for word, label in _UNCOVERED_MARKETS:
        if word == "try":
            if "TRY" in raw_words or "usdtry" in compact or "eurtry" in compact:
                return MarketLookup(status="uncovered", label="TRY")
            continue
        if word in words or (len(word) >= 6 and word in compact):
            return MarketLookup(status="uncovered", label=label)

    return MarketLookup(status="none")


@st.cache_data(show_spinner=False)
def _tag() -> str:
    try:
        t = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            capture_output=True,
            text=True,
            cwd=config.ROOT,
            timeout=3,
        )
        return t.stdout.strip().lstrip("v") or fxradar.__version__
    except Exception:
        return fxradar.__version__


def _regimes_mtimes() -> tuple[tuple[str, float], ...]:
    stamps: list[tuple[str, float]] = []
    for uni_name in universes.UNIVERSES:
        p = config.universe_dirs(uni_name)["data"] / "regimes.parquet"
        if p.exists():
            stamps.append((uni_name, p.stat().st_mtime))
    return tuple(stamps)


@st.cache_data(show_spinner=False)
def _all_latest_stats(stamps: tuple[tuple[str, float], ...]) -> dict[str, dict]:
    """Latest regimes row per pair across every built universe (`fx` takes precedence on majors)."""
    by_pair: dict[str, dict] = {}
    for uni_name, _ in stamps:
        p = config.universe_dirs(uni_name)["data"] / "regimes.parquet"
        if not p.exists():
            continue
        uni_spec = universes.get(uni_name)
        r = pd.read_parquet(p)
        latest = r[r["date"] == r["date"].max()]
        for row in latest.itertuples():
            raw_pair = str(row.pair)
            if raw_pair in by_pair:
                continue
            d = row._asdict()
            # `askrender.fmt_stats` slices `pair[:3]/pair[3:]`, so normalise hyphenated codes
            d["pair"] = raw_pair.replace("-", "")
            d["raw_pair"] = raw_pair
            d["universe"] = uni_name
            d["universe_label"] = uni_spec.label
            by_pair[raw_pair] = d
            by_pair[d["pair"]] = d
    return by_pair


def _stats_for(question: str) -> tuple[dict | None, MarketLookup]:
    """Return `(stats_dict, MarketLookup)` without ever substituting `EUR/USD` for another market."""
    lookup = resolve_question_market(question)
    if lookup.status == "uncovered":
        return None, lookup
    all_stats = _all_latest_stats(_regimes_mtimes())
    if lookup.status == "covered" and lookup.pair:
        clean = lookup.pair.replace("-", "")
        found = all_stats.get(lookup.pair) or all_stats.get(clean)
        if found is not None:
            return found, lookup
        return None, MarketLookup(
            status="uncovered",
            pair=lookup.pair,
            universe=lookup.universe,
            label=lookup.label or lookup.pair,
        )
    lead = all_stats.get(config.PAIRS[0])
    return lead, lookup


def _chip(text: str, accent: bool = False) -> str:
    fg = ui.ACCENT if accent else ui.MUTED
    border = ui.alpha(ui.ACCENT, 0.45) if accent else ui.LINE
    return (
        f'<span style="font-family:{ui.FONT_MONO};font-size:11px;color:{fg};'
        f'border:1px solid {border};border-radius:99px;padding:2px 9px;">{html.escape(text)}</span>'
    )


def _evidence_chips(card, evidence=None) -> list[tuple[str, bool]]:
    """Combine `card.receipts` with publication date and document mood chips when available."""
    chips: list[tuple[str, bool]] = [
        (str(c), str(c).lower().startswith("mood")) for c in card.receipts
    ]
    existing_lower = " ".join(c.lower() for c, _ in chips)
    if evidence is not None:
        pub = str(
            getattr(evidence, "published_at", "") or getattr(evidence, "pub_date", "") or ""
        ).strip()
        if pub:
            pub_day = pub[:10]
            if pub_day.lower() not in existing_lower and "published" not in existing_lower:
                chips.append((f"published {pub_day}", False))
        mood = str(
            getattr(evidence, "mood", "")
            or getattr(evidence, "mood_label", "")
            or getattr(evidence, "doc_mood", "")
            or ""
        ).strip()
        if mood and mood.lower() not in existing_lower:
            label = mood if mood.lower().startswith("mood") else f"mood {mood}"
            chips.append((label, True))
    return chips


def _card_html(card, evidence=None) -> str:
    strip = card.strip or {}
    regime = strip.get("regime", "")
    color = ui.REGIME_COLORS.get(regime, ui.TEXT)
    quote = (
        f'<blockquote style="border-left:2px solid {ui.LINE};margin:12px 0;padding:4px 14px;'
        f'color:{ui.TEXT};font-style:italic;">{html.escape(card.quote)}</blockquote>'
        if card.quote
        else ""
    )
    chips = " ".join(
        _chip(text, accent=is_accent) for text, is_accent in _evidence_chips(card, evidence)
    )
    src = (
        f'&nbsp;<a href="{html.escape(card.source_url)}" style="color:{ui.ACCENT};font-size:12px;">view source ↗</a>'
        if card.source_url
        else ""
    )
    receipts = (
        f'<div style="margin:10px 0;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">{chips}{src}</div>'
        if chips or src
        else ""
    )
    advice_html = ""
    if card.advice:
        from fxradar import treasury as _tre

        a = card.advice
        lcolor = ui.REGIME_COLORS.get(_tre.LIGHT_COLOR_REGIME.get(a["light"], ""), ui.TEXT)
        advice_html = (
            f'<div style="border-top:1px solid {ui.LINE};margin-top:14px;padding-top:12px;">'
            f'<div style="font-family:{ui.FONT_MONO};font-size:10.5px;letter-spacing:.12em;'
            f'text-transform:uppercase;color:{ui.DIM};">{html.escape(a["heading"])}</div>'
            f'<div style="margin:8px 0 6px;"><span style="color:{lcolor};font-weight:500;'
            f'font-size:17px;">{html.escape(a["light"].upper())}</span>'
            f'<span style="font-family:{ui.FONT_MONO};font-size:12px;color:{ui.MUTED};"> · balanced tolerance</span></div>'
            f'<div style="color:{ui.MUTED};max-width:70ch;">{html.escape(a["text"])}</div>'
            f'<div style="color:{ui.DIM};font-size:12.5px;margin-top:6px;max-width:70ch;">'
            f'Review: {html.escape(a["review"])} · <a href="treasury" target="_self" '
            f'style="color:{ui.ACCENT};">full ladder on Treasury →</a></div>'
            f'<div style="font-family:{ui.FONT_MONO};font-size:11px;color:{ui.DIM};margin-top:8px;'
            f'max-width:70ch;">{html.escape(a["disclosure"])}</div>'
            f"</div>"
        )
    uni_suffix = (
        f' · {html.escape(str(strip["universe_label"]))}' if strip.get("universe_label") else ""
    )
    strip_html = (
        f'<div style="border-top:1px solid {ui.LINE};margin-top:14px;padding-top:10px;">'
        f'<span style="color:{color};font-weight:500;">{html.escape(regime)}</span>'
        f'<span style="font-family:{ui.FONT_MONO};font-size:12.5px;color:{ui.MUTED};'
        f'font-variant-numeric:tabular-nums;"> · {html.escape(strip.get("pair", ""))}{uni_suffix} · '
        f'{html.escape(strip.get("text", ""))}</span></div>'
        if strip and strip.get("pair")
        else ""
    )
    return (
        f'<div style="min-height:280px;">'
        f'<div style="font-size:17px;color:{ui.TEXT};">{html.escape(card.verdict)}</div>'
        f'<div style="font-family:{ui.FONT_MONO};font-size:11.5px;color:{ui.DIM};margin:2px 0 10px;">{html.escape(card.subline)}</div>'
        f'<div style="color:{ui.MUTED};max-width:70ch;">{html.escape(card.body)}</div>'
        f"{quote}{receipts}{advice_html}{strip_html}"
        f'<div style="font-size:12px;color:{ui.DIM};margin-top:12px;">{html.escape(card.footer_note)}</div>'
        f'<div style="font-family:{ui.FONT_MONO};font-size:11.5px;color:{ui.DIM};margin-top:4px;">{html.escape(card.trust_line)}</div>'
        f"</div>"
    )


def _uncovered_card(lookup: MarketLookup, tag: str):
    """Explicit refusal card for a named uncovered market — zero silent EUR/USD substitution."""
    covered_boards = ", ".join(u.label for u in universes.UNIVERSES.values())
    return askrender.Card(
        kind="out_of_scope",
        verdict=askrender.VERDICTS["out_of_scope"],
        subline="uncovered market · no substitution",
        body=(
            f"{lookup.label} isn't covered by FX Regime Radar, and we never substitute another "
            f"market's reading in its place. Covered boards: {covered_boards}."
        ),
        strip={},
        trust_line=f"v{tag} · frozen test scored once · verify independently",
    )


def _ask(question: str) -> None:
    stats, lookup = _stats_for(question)
    tag = _tag()
    routed, meta = route_with_meta(question)
    evidence = None
    holder = st.empty()
    t_render0 = time.perf_counter()

    if lookup.status == "uncovered" and routed.kind != "official_fact":
        card = _uncovered_card(lookup, tag)
        render_ms = round((time.perf_counter() - t_render0) * 1000, 1)
        with holder.container():
            ui.card(_card_html(card))
        asklog.append(
            question,
            {
                **_slipdict(routed, meta),
                "gate": card.gate,
                "url": "",
                "content_sha256": "",
                "receipt_id": "",
                "credits": 0,
                "cache_hit": False,
                "latency_ms": _lat(meta, 0, 0, render_ms),
            },
        )
        return

    if routed.kind == "official_fact":
        domain = _DOMAIN.get(routed.institution, "snb.ch")
        holder.markdown(
            f'<div style="min-height:280px;color:{ui.DIM};">Checking {domain}…</div>',
            unsafe_allow_html=True,
        )
        evidence = askretrieve.find_official(routed)
        if evidence is None:
            press = _PRESS.get(routed.institution, _PRESS["SNB"])
            holder.markdown(
                f'<div style="min-height:280px;color:{ui.MUTED};">{domain} didn\'t respond. '
                f'Retry, or open the <a href="{press}" style="color:{ui.ACCENT};">official press page ↗</a>.</div>',
                unsafe_allow_html=True,
            )
            asklog.append(
                question,
                {
                    **_slipdict(routed, meta),
                    "gate": "none",
                    "url": "",
                    "content_sha256": "",
                    "receipt_id": "",
                    "credits": 0,
                    "cache_hit": False,
                    "latency_ms": _lat(meta, 0, 0, 0),
                },
            )
            return

    if stats is None:
        card = _uncovered_card(lookup, tag)
    else:
        if lookup.status == "covered" and routed.kind == "unclear":
            routed = askrules.Route(
                kind="conditions",
                asset="crypto" if lookup.universe == "crypto" else "fx_pair",
                window="today",
                language=routed.language,
                router="rules",
            )
        uni_pairs = (
            list(universes.get(lookup.universe).pairs)
            if lookup.universe in universes.UNIVERSES
            else list(config.PAIRS)
        )
        clean_pairs = [p.replace("-", "") for p in uni_pairs]
        card = askrender.apply_gates(
            routed,
            askrender.render(routed, evidence, stats, clean_pairs, tag),
            evidence,
            stats,
            tag,
        )
        if card.strip and stats.get("universe") and stats.get("universe") != "fx":
            card.strip = {**card.strip, "universe_label": stats.get("universe_label", "")}
        if routed.kind == "out_of_scope" and lookup.status != "covered":
            # Do not attach an unrequested EUR/USD strip when refusing a non-FX asset class
            card.strip = {}

    render_ms = round((time.perf_counter() - t_render0) * 1000, 1)
    with holder.container():
        ui.card(_card_html(card, evidence=evidence))
    ev_lat = evidence.latency_ms if evidence else {}
    asklog.append(
        question,
        {
            **_slipdict(routed, meta),
            "gate": card.gate,
            "url": evidence.url if evidence else "",
            "content_sha256": evidence.content_sha256 if evidence else "",
            "receipt_id": evidence.receipt_id if evidence else "",
            "credits": evidence.credits if evidence else 0,
            "cache_hit": bool(ev_lat.get("cache_hit", False)),
            "latency_ms": _lat(meta, ev_lat.get("search", 0), ev_lat.get("extract", 0), render_ms),
        },
    )


def _slipdict(routed, meta) -> dict:
    return {
        "kind": routed.kind,
        "institution": routed.institution,
        "doc_type": routed.doc_type,
        "window": routed.window,
        "asset": routed.asset,
        "language": routed.language,
        "router": routed.router,
        "override": meta.get("override", "none"),
        "model_id": meta.get("model_id", "none"),
        "prompt_version": "ask-route-v1",
    }


def _lat(meta, search, extract, render_ms) -> dict:
    return {
        "rules": meta.get("latency_rules_ms", 0),
        "model": meta.get("latency_model_ms", 0),
        "search": search,
        "extract": extract,
        "render": render_ms,
    }


def _render_page() -> None:
    ui.sidebar(DISCLAIMER)
    st.title("Ask")
    question = st.text_input(
        "Your question", placeholder="What did the ECB decide?", label_visibility="collapsed"
    )
    go = st.button("Ask", type="primary", use_container_width=False)
    c1, c2, c3 = st.columns(3)
    ex1 = c1.button("What's the regime today?", use_container_width=True)
    ex2 = c2.button("What did the SNB say this month?", use_container_width=True)
    ex3 = c3.button("Should I buy euros now?", use_container_width=True)

    asked = (
        question
        if (go and question.strip())
        else (
            "What's the regime today?"
            if ex1
            else (
                "What did the SNB say this month?"
                if ex2
                else "Should I buy euros now?" if ex3 else ""
            )
        )
    )
    if asked:
        _ask(asked)
    else:
        st.markdown(
            f'<div style="min-height:280px;color:{ui.DIM};">Ask about today\'s conditions, an official '
            f"central-bank statement, or anything else — every answer says where it came from.</div>",
            unsafe_allow_html=True,
        )

    ui.footer(DISCLAIMER)


if __name__ in {"__main__", "__page__"}:
    _render_page()
