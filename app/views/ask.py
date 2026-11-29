"""Ask — one input, five outcomes, every answer templated from data with receipts (phase 46+).

Routing is rules first and a small model second; the model only ever emits an enum. Documents
come from allow-listed official central-bank sites (local committed archive first, then daily
cached live retrieval), quoted verbatim with SHA-256 receipts. Voice questions run 100% locally
in the browser via Transformers.js Whisper — audio never leaves the browser.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import fxradar  # noqa: E402
import perf  # noqa: E402
import ui  # noqa: E402
import whisper_component  # noqa: E402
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
from fxradar.narrate import DIRECTION_WORDS  # noqa: E402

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
_CB_FILE_PREFIX = {
    "SNB": "SNB",
    "ECB": "ECB",
    "Fed": "FOMC",
    "BoE": "BOE",
}
_SUMMARY_RE = re.compile(
    r"\b(?:summary|summarize|summarise|overview|all markets|recap|weather|board|"
    r"zusammenfassung|überblick|résumé|aperçu)\b",
    re.IGNORECASE,
)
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


def _url_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.removeprefix("www.").lower()
    except Exception:
        return ""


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


@st.cache_data(show_spinner=False)
def _load_avatar_context(path_str: str, mtime: float) -> dict:
    p = Path(path_str)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


@st.cache_data(show_spinner=False)
def _load_cb_archive(cb_dir_str: str, count_sig: int) -> dict[str, dict]:
    """Latest committed official central-bank statement per institution from `data/cb/`."""
    cb_dir = Path(cb_dir_str)
    out: dict[str, dict] = {}
    if not cb_dir.exists():
        return out
    for inst, prefix in _CB_FILE_PREFIX.items():
        files = sorted(cb_dir.glob(f"{prefix}_????-??-??.json"), reverse=True)
        for path in files:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            text = str(doc.get("text") or "").strip()
            url = str(doc.get("url") or "").strip()
            domain = _url_domain(url)
            if not text or domain not in askretrieve.ALLOWLIST:
                continue
            sha = str(doc.get("sha256") or hashlib.sha256(text.encode()).hexdigest())
            out[inst] = {
                "institution": inst,
                "url": url,
                "domain": domain,
                "title": str(doc.get("title") or f"{inst} official statement"),
                "seen_date": str(doc.get("published_at") or path.stem.split("_")[-1])[:10],
                "text": text,
                "sha256": sha,
            }
            break
    return out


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


def _is_market_summary_request(question: str, lookup: MarketLookup | None = None) -> bool:
    """True when the user asks for an overall multi-market summary without naming a market."""
    resolved = lookup if lookup is not None else resolve_question_market(question)
    if resolved.status != "none":
        return False
    return bool(_SUMMARY_RE.search(question or ""))


def _build_summary_card(stats: dict | None, tag: str) -> askrender.Card:
    """Deterministic multi-market daily summary card read strictly from committed artifacts."""
    ctx_path = config.DATA_DIR / "avatar_context.json"
    ctx = _load_avatar_context(str(ctx_path), ctx_path.stat().st_mtime) if ctx_path.exists() else {}
    strip = askrender.conditions_strip(stats) if stats else {}
    trust = f"v{tag} · frozen test scored once · verify independently"

    markets = ctx.get("markets") or {}
    seen: dict[str, dict] = {}
    counts = {"calm": 0, "trend": 0, "chop": 0, "crisis": 0}
    fx_parts: list[str] = []
    for uni_key in ("fx", "g10", "em", "crypto"):
        pairs = (markets.get(uni_key) or {}).get("pairs") or {}
        for code, blk in pairs.items():
            if code not in seen:
                seen[code] = blk
                rg = str(blk.get("regime", ""))
                if rg in counts:
                    counts[rg] += 1
            if uni_key == "fx":
                lbl = str(blk.get("label", code))
                rg = str(blk.get("regime", "unknown"))
                rk = round(float(blk.get("change_risk_5d", 0.0)) * 100)
                sr = round(float(blk.get("anomaly_pct", 0.0)))
                fx_parts.append(f"{lbl} ({rg}, 5d risk {rk}%, siren {sr})")

    fallback_date = str((stats or {}).get("date", ""))[:10]
    data_through = str(ctx.get("data_through") or fallback_date)
    if seen:
        count_txt = ", ".join(f"{n} {rg}" for rg, n in counts.items() if n > 0)
        body = (
            f"Across {len(seen)} unique markets tracked through {data_through} ({count_txt}): "
            f"{'; '.join(fx_parts)}."
        )
        receipts = [f"data through {data_through}", f"{len(seen)} unique markets", "deterministic"]
    else:
        all_stats = _all_latest_stats(_regimes_stamps())
        lines = []
        for pair in config.PAIRS:
            row = all_stats.get(pair)
            if not row:
                continue
            f = askrender.fmt_stats(row)
            lines.append(f"{f['pair']} ({f['regime']}, 5d risk {f['risk']}%, siren {f['siren']})")
        body = f"FX majors as of {data_through}: {'; '.join(lines)}."
        receipts = [f"data through {data_through}", f"{len(lines)} FX pairs", "deterministic"]

    # Constitutional direction-word guard even on deterministic summaries.
    if DIRECTION_WORDS.search(body):
        body = "Today's published market state is loaded in the conditions strip below."

    return askrender.Card(
        kind="conditions",
        verdict="✓ Daily market summary",
        subline=f"all tracked boards · data through {data_through}",
        body=body,
        receipts=receipts,
        strip=strip,
        footer_note=f"{DISCLAIMER} Templated directly from today's published artifacts.",
        trust_line=trust,
    )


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


def _card_html(
    card,
    evidence=None,
    *,
    question: str = "",
    voice_badge: str = "",
) -> str:
    strip = card.strip or {}
    regime = strip.get("regime", "")
    color = ui.REGIME_COLORS.get(regime, ui.TEXT)
    q_header = ""
    if question:
        v_chip = f" {_chip(voice_badge, accent=True)}" if voice_badge else ""
        q_header = (
            f'<div style="display:flex;align-items:center;justify-content:space-between;'
            f'gap:8px;flex-wrap:wrap;margin-bottom:8px;">'
            f'<span style="font-family:{ui.FONT_MONO};font-size:11.5px;color:{ui.DIM};">'
            f"Q: {html.escape(question)}</span>{v_chip}</div>"
        )
    quote = (
        f'<blockquote style="border-left:2px solid {ui.ACCENT};margin:12px 0;padding:6px 14px;'
        f'color:{ui.TEXT};font-style:italic;background:{ui.BG};border-radius:0 8px 8px 0;">'
        f"{html.escape(card.quote)}</blockquote>"
        if card.quote
        else ""
    )
    chips = " ".join(
        _chip(text, accent=is_accent) for text, is_accent in _evidence_chips(card, evidence)
    )
    src = (
        f'&nbsp;<a href="{html.escape(card.source_url, quote=True)}" target="_blank" rel="noopener" '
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
        f'<div style="border-top:1px solid {ui.LINE};margin-top:14px;padding-top:10px;'
        f'display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
        f'<span class="fx-pill" style="color:{color};background:{ui.alpha(color, 0.14)};">'
        f"{html.escape(regime)}</span>"
        f'<span style="font-family:{ui.FONT_MONO};font-size:12.5px;color:{ui.MUTED};'
        f'font-variant-numeric:tabular-nums;">· {html.escape(strip.get("pair", ""))}{uni_suffix} · '
        f'{html.escape(strip.get("text", ""))}</span></div>'
        if strip and strip.get("pair")
        else ""
    )
    return (
        f'<div style="min-height:220px;">{q_header}'
        f'<div style="font-size:17px;color:{ui.TEXT};font-weight:500;">{html.escape(card.verdict)}</div>'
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


def _evaluate_question(
    question: str,
    *,
    holder=None,
) -> tuple[askrender.Card | None, askretrieve.Evidence | None, str]:
    """Route, retrieve, gate, and audit-log one question across all 23 markets and 5 CB sources."""
    stats, lookup = _stats_for(question)
    tag = _tag()
    routed, meta = route_with_meta(question)
    evidence = None
    t_render0 = time.perf_counter()

    if lookup.status == "uncovered" and routed.kind != "official_fact":
        card = _uncovered_card(lookup, tag)
        render_ms = round((time.perf_counter() - t_render0) * 1000, 1)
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
        return card, None, ""

    if (
        lookup.status == "none"
        and routed.kind in {"conditions", "unclear"}
        and _is_market_summary_request(question, lookup)
    ):
        card = _build_summary_card(stats, tag)
        render_ms = round((time.perf_counter() - t_render0) * 1000, 1)
        asklog.append(
            question,
            {
                **_slipdict(routed, meta),
                "gate": card.gate,
                "url": "",
                "content_sha256": "",
                "receipt_id": "",
                "credits": 0,
                "cache_hit": True,
                "latency_ms": _lat(meta, 0, 0, render_ms),
            },
        )
        return card, None, ""

    if routed.kind == "official_fact":
        domain = _DOMAIN.get(routed.institution, "snb.ch")
        if holder is not None:
            holder.markdown(
                f'<div style="min-height:280px;color:{ui.DIM};">Checking {domain}…</div>',
                unsafe_allow_html=True,
            )
        evidence = askretrieve.find_official(routed, query=question)
        if evidence is None:
            press = _PRESS.get(routed.institution, _PRESS["SNB"])
            err_html = (
                f'<div style="min-height:180px;color:{ui.MUTED};">{html.escape(domain)} '
                f"didn't respond. Retry, or open the "
                f'<a href="{html.escape(press, quote=True)}" target="_blank" rel="noopener" '
                f'style="color:{ui.ACCENT};">official press page ↗</a>.</div>'
            )
            if holder is not None:
                holder.markdown(err_html, unsafe_allow_html=True)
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
            return None, None, err_html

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
    return card, evidence, ""


def _ask(question: str) -> None:
    """Single-question render entry point preserved for direct callers and unit tests."""
    holder = st.empty()
    card, evidence, _err_html = _evaluate_question(question, holder=holder)
    if card is not None:
        with holder.container():
            ui.card(_card_html(card, evidence=evidence))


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

    st.markdown(
        '<div class="fx-header"><div><span class="fx-wordmark">Ask</span>'
        '<span class="fx-sub">deterministic Q&amp;A with official central-bank receipts '
        "&amp; local Whisper voice</span></div></div>",
        unsafe_allow_html=True,
    )

    if "ask_session" not in st.session_state:
        st.session_state["ask_session"] = []

    with st.form("ask_question_form", clear_on_submit=True):
        col_q, col_go = st.columns([5, 1])
        question = col_q.text_input(
            "Your question",
            placeholder="Ask about today's summary, any covered market, an SNB/ECB/Fed/BoE statement, or test a guardrail…",
            label_visibility="collapsed",
        )
        go = col_go.form_submit_button("Ask", type="primary", use_container_width=True)

    c1, c2, c3, c4 = st.columns(4)
    ex_summary = c1.button("Today's market summary", use_container_width=True)
    ex_regime = c2.button("What's the regime today?", use_container_width=True)
    ex_snb = c3.button("What did the SNB say?", use_container_width=True)
    ex_guard = c4.button("Should I buy euros now?", use_container_width=True)

    voice_turn = whisper_component.render_whisper_input(
        key="ask_whisper",
        heading="Local Whisper Voice · speak a question (EN / DE / FR)",
        hint="Runs locally inside your browser via Transformers.js ONNX (WebGPU or WASM). Weights download once from Hugging Face and stay on your device.",
    )

    asked = ""
    voice_badge = ""
    if voice_turn is not None:
        asked = voice_turn.text
        voice_badge = f"voice · {voice_turn.backend}"
    elif go and question.strip():
        asked = question.strip()
    elif ex_summary:
        asked = "Give me today's market summary"
    elif ex_regime:
        asked = "What's the regime today?"
    elif ex_snb:
        asked = "What did the SNB say this month?"
    elif ex_guard:
        asked = "Should I buy euros now?"

    if asked:
        holder = st.empty()
        card, evidence, err_html = _evaluate_question(asked, holder=holder)
        holder.empty()
        st.session_state["ask_session"].insert(
            0,
            {
                "question": asked,
                "card_html": (
                    _card_html(
                        card,
                        evidence=evidence,
                        question=asked,
                        voice_badge=voice_badge,
                    )
                    if card is not None
                    else err_html
                ),
            },
        )
        st.session_state["ask_session"] = st.session_state["ask_session"][:15]

    session_items: list[dict] = st.session_state["ask_session"]
    if session_items:
        h_col, clr_col = st.columns([5, 1])
        h_col.markdown(
            f'<div class="fx-section" style="margin-top:6px;">Session answers '
            f'<span class="fx-num fx-dim">({len(session_items)})</span></div>',
            unsafe_allow_html=True,
        )
        if clr_col.button("Clear session", use_container_width=True):
            st.session_state["ask_session"] = []
            st.rerun()
        for item in session_items:
            ui.card(item["card_html"])
    else:
        st.markdown(
            '<div class="fx-state" style="min-height:160px;"><b>Ask by typing or by voice.</b><br>'
            "Ask for today's market summary, any of the 23 covered markets' regime and change "
            "risk, an official central-bank statement (SNB, ECB, Fed, BoE, BIS), or test our "
            "constitutional guardrails — every answer states where it came from.</div>",
            unsafe_allow_html=True,
        )

    # Compact collapsible archive of committed official CB statements on file
    cb_dir = config.DATA_DIR / "cb"
    cb_count = len(list(cb_dir.glob("*.json"))) if cb_dir.exists() else 0
    archive = _load_cb_archive(str(cb_dir), cb_count)
    if archive:
        with st.expander("Latest official central-bank statements on file", expanded=False):
            cols = st.columns(min(len(archive), 2))
            for idx, (inst, doc) in enumerate(archive.items()):
                excerpt = doc["text"][:240].strip()
                body_html = (
                    f'<div style="color:{ui.MUTED};font-size:13px;margin-bottom:8px;">'
                    f"{html.escape(excerpt)}…</div>"
                    f'<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">'
                    f"{_chip(doc['domain'])}"
                    f"{_chip('sha ' + doc['sha256'][:8])}"
                    f'<a href="{html.escape(doc["url"], quote=True)}" target="_blank" rel="noopener" '
                    f'style="color:{ui.ACCENT};font-size:12px;">source ↗</a></div>'
                )
                with cols[idx % len(cols)]:
                    ui.card(body_html, title=f"{inst} · {doc['seen_date']}")

    ui.footer(DISCLAIMER)


if __name__ in {"__main__", "__page__"}:
    _render_page()
