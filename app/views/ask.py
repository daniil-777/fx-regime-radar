"""Ask — one input, five outcomes, every answer templated from data with receipts (phase 46).

Routing is rules first and a small model second; the model only ever emits an enum. Documents
come from allow-listed official central-bank sites, cached per day, quoted verbatim with receipts.
This page computes no numbers: it reads the daily artifact and fetches documents.
"""

from __future__ import annotations

import html
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import fxradar  # noqa: E402
import perf  # noqa: E402
import ui  # noqa: E402
from fxradar import config, universes  # noqa: E402
from fxradar.ask import log as asklog  # noqa: E402
from fxradar.ask import render as askrender  # noqa: E402
from fxradar.ask import retrieve as askretrieve  # noqa: E402
from fxradar.ask import rules as askrules  # noqa: E402
from fxradar.ask.route import route_with_meta  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402
from fxradar.docs.sources import (  # noqa: E402
    infer_institution_from_url,
    infer_news_source_from_url,
)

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
_ASK_REGIME_COLUMNS: tuple[str, ...] = (
    "date",
    "pair",
    "regime",
    "regime_prob",
    "days_in_regime",
    "change_risk_5d",
    "risk_lo",
    "risk_hi",
    "anomaly_pct",
    "agreement",
)


@dataclass(frozen=True)
class MarketLookup:
    status: str  # "covered" | "uncovered" | "none"
    pair: str | None = None
    universe: str | None = None
    label: str = ""


def resolve_question_market(question: str) -> MarketLookup:
    """Resolve any named market across all 23 covered pairs or explicitly flag uncovered markets.

    Delegates to `fxradar.ask.rules.resolve_market_mention` so both the library and the Streamlit
    surface enforce one rule: never substitute `EUR/USD` for another named market.
    """
    res = askrules.resolve_market_mention(question)
    status = str(getattr(res, "status", "none"))
    pair = getattr(res, "pair", None)
    uni = getattr(res, "universe", None)
    label = str(getattr(res, "label", "") or (pair or ""))
    if status in {"covered", "uncovered", "none"}:
        return MarketLookup(status=status, pair=pair, universe=uni, label=label)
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
            check=False,
        )
        return t.stdout.strip().lstrip("v") or fxradar.__version__
    except Exception as exc:
        perf.log.debug("git tag lookup fell back to package version: %s", exc)
        return fxradar.__version__


def _regimes_stamps() -> tuple[tuple[str, perf.FileStamp], ...]:
    stamps: list[tuple[str, perf.FileStamp]] = []
    for uni_name in universes.UNIVERSES:
        p = config.universe_dirs(uni_name)["data"] / "regimes.parquet"
        st_tuple = perf.file_stamp(p)
        if st_tuple[1] >= 0:
            stamps.append((uni_name, st_tuple))
    return tuple(stamps)


@st.cache_data(show_spinner=False)
def _all_latest_stats(
    stamps: tuple[tuple[str, perf.FileStamp], ...],
) -> dict[str, dict]:
    """Latest regimes row per pair across built universes via projected `app/perf.py` loaders."""
    by_pair: dict[str, dict] = {}
    for uni_name, reg_stamp in stamps:
        uni_spec = universes.get(uni_name)
        grouped = perf.load_regimes_by_pair(reg_stamp, columns=_ASK_REGIME_COLUMNS)
        for raw_pair, grp in grouped.items():
            if grp.empty or raw_pair in by_pair:
                continue
            d = grp.iloc[-1].to_dict()
            # `askrender.fmt_stats` slices `pair[:3]/pair[3:]`, so normalise hyphenated codes
            d["pair"] = raw_pair.replace("-", "")
            d["raw_pair"] = raw_pair
            d["universe"] = uni_name
            d["universe_label"] = uni_spec.label
            by_pair[raw_pair] = d
            by_pair[d["pair"]] = d
    return by_pair


def _stats_for(question: str) -> tuple[dict | None, MarketLookup]:
    """Return `(stats_dict, MarketLookup)` without substituting `EUR/USD` for another market."""
    lookup = resolve_question_market(question)
    if lookup.status == "uncovered":
        return None, lookup
    all_stats = _all_latest_stats(_regimes_stamps())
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


def _resolve_source_tier_chip(card, evidence) -> str:
    """Resolve `'official'` or `'news'` tier badge from `evidence` or `card.source_url`."""
    raw_tier = str(getattr(evidence, "source_tier", "") or "").strip().lower()
    if raw_tier in {"financial_news", "news"}:
        return "news"
    if raw_tier in {"official_institution", "official"}:
        return "official"

    candidates: list[str] = []
    ev_url = str(getattr(evidence, "url", "") or "").strip()
    if ev_url:
        candidates.append(ev_url)
    ev_dom = str(getattr(evidence, "domain", "") or "").strip().lstrip(".")
    if ev_dom:
        candidates.append(f"https://{ev_dom}/")
    card_url = str(getattr(card, "source_url", "") or "").strip()
    if card_url:
        candidates.append(card_url)

    for probe in candidates:
        if infer_news_source_from_url(probe) is not None:
            return "news"
        if infer_institution_from_url(probe) is not None:
            return "official"
    return ""


def _evidence_chips(card, evidence=None) -> list[tuple[str, bool]]:
    """Combine `card.receipts` with source-tier, publication-date, and document-mood chips."""
    chips: list[tuple[str, bool]] = [
        (str(c), str(c).lower().startswith("mood")) for c in card.receipts
    ]
    existing_exact = {c.strip().lower() for c, _ in chips}
    existing_joined = " ".join(c.lower() for c, _ in chips)

    if evidence is not None or getattr(card, "source_url", ""):
        tier_label = _resolve_source_tier_chip(card, evidence)
        if (
            tier_label
            and tier_label not in existing_exact
            and f"tier {tier_label}" not in existing_exact
        ):
            chips.append((tier_label, tier_label == "official"))

    if evidence is not None:
        pub = str(
            getattr(evidence, "published_at", "") or getattr(evidence, "pub_date", "") or ""
        ).strip()
        if pub:
            pub_day = pub[:10]
            if pub_day.lower() not in existing_joined and "published" not in existing_joined:
                chips.append((f"published {pub_day}", False))
        mood = str(
            getattr(evidence, "mood", "")
            or getattr(evidence, "mood_label", "")
            or getattr(evidence, "doc_mood", "")
            or ""
        ).strip()
        if mood and mood.lower() not in existing_joined:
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
        f'&nbsp;<a href="{html.escape(card.source_url)}" '
        f'style="color:{ui.ACCENT};font-size:12px;">view source ↗</a>'
        if card.source_url
        else ""
    )
    receipts = (
        f'<div style="margin:10px 0;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">'
        f"{chips}{src}</div>"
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
            f'<span style="font-family:{ui.FONT_MONO};font-size:12px;color:{ui.MUTED};">'
            f" · balanced tolerance</span></div>"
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
        f'<div style="font-family:{ui.FONT_MONO};font-size:11.5px;color:{ui.DIM};margin:2px 0 10px;">'
        f"{html.escape(card.subline)}</div>"
        f'<div style="color:{ui.MUTED};max-width:70ch;">{html.escape(card.body)}</div>'
        f"{quote}{receipts}{advice_html}{strip_html}"
        f'<div style="font-size:12px;color:{ui.DIM};margin-top:12px;">'
        f"{html.escape(card.footer_note)}</div>"
        f'<div style="font-family:{ui.FONT_MONO};font-size:11.5px;color:{ui.DIM};margin:4px 0 0;">'
        f"{html.escape(card.trust_line)}</div>"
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
        evidence = askretrieve.find_official(routed, query=question)
        if evidence is None:
            press = _PRESS.get(routed.institution, _PRESS["SNB"])
            holder.markdown(
                f'<div style="min-height:280px;color:{ui.MUTED};">{domain} didn\'t respond. '
                f'Retry, or open the <a href="{press}" style="color:{ui.ACCENT};">'
                f"official press page ↗</a>.</div>",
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
            f'<div style="min-height:280px;color:{ui.DIM};">'
            f"Ask about today's conditions, an official central-bank statement, or anything else "
            f"— every answer says where it came from.</div>",
            unsafe_allow_html=True,
        )

    ui.footer(DISCLAIMER)


if __name__ in {"__main__", "__page__"}:
    _render_page()
