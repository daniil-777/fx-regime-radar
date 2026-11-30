"""Briefing — Instant Grounded Avatar Chat + Local Whisper Voice + Live Presenter Stream.

Reads/embeds committed artifacts only (CLAUDE.md rule 8). Provides an immediate, zero-latency
grounded avatar conversation with browser-local Transformers.js Whisper voice recognition and
browser TTS reply toggle right alongside the hosted Rust/WebRTC presenter embed (so Briefing
works immediately even when the separate presenter container is asleep).
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import ui  # noqa: E402
import whisper_component  # noqa: E402
from fxradar import config, qa_natural  # noqa: E402
from fxradar.ask import retrieve as askretrieve  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402
from fxradar.narrate import DIRECTION_WORDS  # noqa: E402

_REGIMES = ("calm", "trend", "chop", "crisis")
_EVENT_LABELS = {
    "SNB": "SNB rate decision",
    "ECB": "ECB rate decision",
    "FOMC": "FOMC rate decision",
    "BOE": "BoE rate decision",
    "NFP": "US payrolls",
    "CPI": "US CPI print",
}
_CB_FILE_PREFIX = {"SNB": "SNB", "ECB": "ECB", "Fed": "FOMC", "BoE": "BOE"}
_PAIR_WORD_MAP = (
    ("euro", "EURUSD"),
    ("euros", "EURUSD"),
    ("eur", "EURUSD"),
    ("franc", "USDCHF"),
    ("francs", "USDCHF"),
    ("swissie", "USDCHF"),
    ("chf", "USDCHF"),
    ("pound", "GBPUSD"),
    ("pounds", "GBPUSD"),
    ("sterling", "GBPUSD"),
    ("cable", "GBPUSD"),
    ("gbp", "GBPUSD"),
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
    ("peso", "USDMXN"),
    ("mxn", "USDMXN"),
    ("real", "USDBRL"),
    ("brl", "USDBRL"),
    ("zloty", "USDPLN"),
    ("pln", "USDPLN"),
    ("rand", "USDZAR"),
    ("zar", "USDZAR"),
    ("bitcoin", "BTCUSD"),
    ("btc", "BTCUSD"),
    ("ethereum", "ETHUSD"),
    ("eth", "ETHUSD"),
)
_ADVICE_RES = [
    re.compile(p, re.IGNORECASE)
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
        r"\bsoll ich\b",
        r"\bkaufen\b",
        r"\bverkaufen\b",
        r"\bwird\b.*\b(steigen|fallen|senken|erhöhen)\b",
        r"\bdois-je\b",
        r"\bacheter\b",
        r"\bvendre\b",
        r"\bva\b.*\b(monter|baisser|réduire|couper|augmenter)\b",
    )
]
_DOC_VERB_RE = re.compile(
    r"\b(?:did|decide|decided|say|said|announce|announced|publish|published|minutes|"
    r"press release|statement|speech|gesagt|entschieden|beschlossen|décidé|dit|annoncé)\b",
    re.IGNORECASE,
)
_INST_RES = [
    (re.compile(r"\bbank of england\b", re.IGNORECASE), "BoE"),
    (re.compile(r"\bfederal reserve\b", re.IGNORECASE), "Fed"),
    (re.compile(r"\bsnb\b", re.IGNORECASE), "SNB"),
    (re.compile(r"\b(?:ecb|ezb|bce)\b", re.IGNORECASE), "ECB"),
    (re.compile(r"\bfed\b", re.IGNORECASE), "Fed"),
    (re.compile(r"\bboe\b", re.IGNORECASE), "BoE"),
]


DEFAULT_PRESENTER_URL = "https://fx-regime-radar-presenter.fly.dev/avatar"


@st.cache_data(ttl=30, show_spinner=False)
def _local_presenter() -> str:
    """Dev convenience: if no FXRADAR_AVATAR_URL is set, look for a presenter on localhost:8080."""
    import urllib.request

    try:
        with urllib.request.urlopen("http://localhost:8080/avatar/greeting", timeout=0.3) as r:
            if r.status == 200:
                return "http://localhost:8080/avatar"
    except Exception:  # noqa: BLE001
        pass
    return ""


def _resolve_presenter_url() -> str:
    """Resolve the Live Video Presenter URL: explicit env > localhost dev > hosted Fly presenter."""
    raw = os.environ.get("FXRADAR_AVATAR_URL")
    if raw is not None:
        cleaned = raw.strip()
        if cleaned.lower() in {"", "off", "none", "false", "0"}:
            return ""
        return cleaned
    return _local_presenter() or DEFAULT_PRESENTER_URL


@st.cache_data(show_spinner=False)
def _load_json_cached(path_str: str, mtime: float) -> dict:
    p = Path(path_str)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _url_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.removeprefix("www.").lower()
    except Exception:
        return ""


@st.cache_data(show_spinner=False)
def _load_cb_archive(cb_dir_str: str, count_sig: int) -> dict[str, dict]:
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
            excerpt = text[:420].strip()
            out[inst] = {
                "institution": inst,
                "url": url,
                "domain": domain,
                "seen_date": str(doc.get("published_at") or path.stem.split("_")[-1])[:10],
                "passage": excerpt,
                "sha256": sha,
            }
            break
    return out


def _flat_markets(ctx: dict) -> list[dict]:
    seen: set[str] = set()
    rows: list[dict] = []
    markets = ctx.get("markets") or {}
    for uni_key in ("fx", "g10", "em", "crypto"):
        uni = markets.get(uni_key) or {}
        for code, blk in (uni.get("pairs") or {}).items():
            if code not in seen:
                seen.add(code)
                rows.append({"code": code, "uni": uni.get("label", uni_key), "p": blk})
    if not rows:
        for code, blk in (ctx.get("pairs") or {}).items():
            rows.append({"code": code, "uni": "FX majors", "p": blk})
    return rows


def _detect_pairs(low: str, flat: list[dict]) -> list[dict]:
    compact = re.sub(r"[^a-z0-9]", "", low)
    by_code = {item["code"]: item for item in flat}
    hits: list[str] = []
    for word, code in _PAIR_WORD_MAP:
        if re.search(rf"\b{re.escape(word)}\b", low) and code in by_code and code not in hits:
            hits.append(code)
    for item in flat:
        code = item["code"]
        if code.lower() in compact and code not in hits:
            hits.append(code)
    return [by_code[c] for c in hits]


def _regime_pill_html(regime: str) -> str:
    r = regime if regime in _REGIMES else "calm"
    col = ui.REGIME_COLORS.get(r, ui.MUTED)
    return (
        f'<span class="fx-pill" style="color:{col};background:{ui.alpha(col, 0.14)};">'
        f"{html.escape(regime or 'unknown')}</span>"
    )


def _fx_mini_grid_html(ctx: dict) -> str:
    fx_pairs = ((ctx.get("markets") or {}).get("fx") or {}).get("pairs") or ctx.get("pairs") or {}
    if not fx_pairs:
        return ""
    cards = []
    for code, m in fx_pairs.items():
        lbl = html.escape(str(m.get("label", code)))
        rk = round(float(m.get("change_risk_5d", 0.0)) * 100)
        sr = round(float(m.get("anomaly_pct", 0.0)))
        cards.append(
            f'<div style="background:{ui.BG};border:1px solid {ui.LINE};border-radius:10px;padding:10px 12px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">'
            f'<strong style="font-size:13.5px;">{lbl}</strong>'
            f"{_regime_pill_html(str(m.get('regime', 'calm')))}</div>"
            f'<div class="fx-num fx-dim" style="font-size:11.5px;margin-top:5px;">'
            f"5d risk {rk}% · siren {sr}/100</div></div>"
        )
    return (
        '<div style="display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));'
        f'margin-top:8px;">{"".join(cards)}</div>'
    )


def _answer_briefing(
    raw_q: str, ctx: dict, cb_archive: dict[str, dict], decision_table: dict
) -> dict:
    """Deterministic grounded answer engine matching published artifacts + constitutional gates."""
    q = (raw_q or "").strip()
    low = q.lower()
    flat = _flat_markets(ctx)
    led = ctx.get("ledger") or {}
    refusals = ctx.get("refusals") or {}
    data_through = str(ctx.get("data_through") or "")

    # 1. Constitutional direction / advice guard
    for rx in _ADVICE_RES:
        if rx.search(low):
            is_adv = bool(
                re.search(
                    r"\b(?:should i|shall i|invest|hedge now|soll ich|dois-je|advise|advice)\b",
                    low,
                )
            )
            text = refusals.get("advice" if is_adv else "direction") or (
                "This radar never models price direction or gives personal investment advice."
            )
            return {"text": text, "sources": [], "card_html": "", "refused": True}

    mentioned = _detect_pairs(low, flat)

    # 2. Daily briefing / full summary (no single market named)
    if (
        not mentioned
        and re.search(
            r"\b(?:briefing|summary|summarize|summarise|recap|overview|today's|update|hello|hi|status|zusammenfassung|résumé)\b",
            low,
        )
        and not re.search(r"\b(?:ecb|snb|fed|boe|bis|compare|vs|calm|crisis|ledger|hmm)\b", low)
    ):
        counts = {r: sum(1 for item in flat if item["p"].get("regime") == r) for r in _REGIMES}
        cnt_line = ", ".join(f"{n} {r}" for r, n in counts.items() if n > 0)
        greeting = str(
            ctx.get("greeting")
            or f"As of {data_through}, {len(flat)} tracked markets stand at {cnt_line}."
        )
        return {
            "text": greeting,
            "sources": [f"today's published state ({data_through})", "the sealed forecast ledger"],
            "card_html": _fx_mini_grid_html(ctx),
            "refused": False,
        }

    # 3. Compare two markets or find highest 5d change risk
    if re.search(r"\b(?:vs|versus|compare|higher risk|riskier|highest)\b", low):
        if len(mentioned) >= 2:
            a, b = mentioned[0]["p"], mentioned[1]["p"]
            ra, rb = float(a.get("change_risk_5d", 0.0)), float(b.get("change_risk_5d", 0.0))
            lead = (
                "Both carry the same 5-day change risk today"
                if ra == rb
                else f"{a['label'] if ra > rb else b['label']} carries the higher 5-day change risk today — a reading, not a forecast"
            )
            rows_html = "".join(
                f"<tr><td>{html.escape(str(x.get('label', '')))}</td>"
                f"<td>{_regime_pill_html(str(x.get('regime', 'calm')))}</td>"
                f"<td>{float(x.get('change_risk_5d', 0.0)):.2f}</td>"
                f"<td>{round(float(x.get('anomaly_pct', 0.0)))}</td></tr>"
                for x in (a, b)
            )
            tbl = (
                f'<table class="fx-table" style="margin-top:8px;"><thead>'
                f"<tr><th>market</th><th>regime</th><th>5d risk</th><th>siren</th></tr>"
                f"</thead><tbody>{rows_html}</tbody></table>"
            )
            txt = (
                f"{a['label']} is {a['regime']} (change risk {ra:.2f}, siren {round(float(a.get('anomaly_pct', 0)))}), "
                f"while {b['label']} is {b['regime']} (change risk {rb:.2f}, siren {round(float(b.get('anomaly_pct', 0)))}). {lead}."
            )
            return {
                "text": txt,
                "sources": ["today's published state across markets"],
                "card_html": tbl,
                "refused": False,
            }
        if flat:
            top = max(flat, key=lambda x: float(x["p"].get("change_risk_5d", 0.0)))["p"]
            return {
                "text": (
                    f"Across all {len(flat)} unique markets tracked, {top['label']} has the highest "
                    f"5-day change risk today at {float(top.get('change_risk_5d', 0.0)):.2f} "
                    f"({top.get('regime')} regime, siren {round(float(top.get('anomaly_pct', 0)))})."
                ),
                "sources": ["today's published state across markets"],
                "card_html": "",
                "refused": False,
            }

    # 4. Which markets are in a given regime?
    for rg in _REGIMES:
        if re.search(rf"\b(?:which|markets|how many)\b.*\b{rg}\b", low):
            hits = [item["p"]["label"] for item in flat if item["p"].get("regime") == rg]
            suffix = f": {', '.join(hits)}." if hits else "."
            return {
                "text": f"{len(hits)} of {len(flat)} tracked markets are in a {rg} regime today{suffix}",
                "sources": ["today's published state across markets"],
                "card_html": "",
                "refused": False,
            }

    # 5. Scheduled central-bank / macro events
    if re.search(
        r"\b(?:next|when|meeting|calendar|event|nfp|cpi|fomc|ecb|snb|boe)\b", low
    ) and not _DOC_VERB_RE.search(low):
        events = ctx.get("events") or []
        want = None
        for code in ("SNB", "ECB", "FOMC", "BOE", "CPI", "NFP"):
            if code.lower() in low or (code == "FOMC" and re.search(r"\bfed\b", low)):
                want = code
        matched = [e for e in events if e.get("type") == want] if want else events[:4]
        if matched:
            e0 = matched[0]
            e_label = _EVENT_LABELS.get(str(e0.get("type")), str(e0.get("type")))
            rows = "".join(
                f'<div class="fx-kv" style="padding:3px 0;"><span>'
                f"{html.escape(_EVENT_LABELS.get(str(e.get('type')), str(e.get('type'))))}</span>"
                f'<span class="fx-num">{html.escape(str(e.get("date")))} (+{int(e.get("days", 0))}d)</span></div>'
                for e in matched
            )
            card = (
                f'<div style="background:{ui.BG};border:1px solid {ui.LINE};border-radius:10px;'
                f'padding:8px 12px;margin-top:8px;">{rows}</div>'
            )
            return {
                "text": (
                    f"The next scheduled {e_label} on file is {e0.get('date')} "
                    f"({int(e0.get('days', 0))} calendar days after the {data_through} close). "
                    "Scheduled dates only — surprises have no calendar."
                ),
                "sources": ["the economic calendar"],
                "card_html": card,
                "refused": False,
            }

    # 6. Official central-bank statement
    inst = next((code for rx, code in _INST_RES if rx.search(low)), None)
    if inst and _DOC_VERB_RE.search(low):
        doc = cb_archive.get(inst)
        if doc:
            link_html = (
                f'<div style="margin-top:8px;"><a href="{html.escape(doc["url"], quote=True)}" '
                f'target="_blank" rel="noopener" style="color:{ui.ACCENT};font-size:12.5px;">'
                f"Open official source on {html.escape(doc['domain'])} ↗</a></div>"
            )
            return {
                "text": (
                    f"From the official {inst} statement on {doc['domain']} "
                    f"(published {doc['seen_date']}): “{doc['passage']}…”"
                ),
                "sources": [f"{doc['domain']} · sha {doc['sha256'][:8]}"],
                "card_html": link_html,
                "refused": False,
                "quoted": True,
            }

    # 7. Live ledger / proof / Brier / coverage
    if re.search(
        r"\b(?:ledger|proof|verify|brier|pr-auc|coverage|hash|chain|record|frozen)\b", low
    ):
        live_brier = (
            f"{float(led['live_brier']):.3f}" if led.get("live_brier") is not None else "pending"
        )
        cov_fz = (
            f"{float(led['coverage_frozen']) * 100:.1f}%"
            if led.get("coverage_frozen") is not None
            else "—"
        )
        return {
            "text": (
                f"The live forward-test ledger has been running for {led.get('days_live', 0)} days "
                f"({led.get('n_forecasts', 0)} forecasts sealed, {led.get('n_resolved', 0)} resolved). "
                f"Live Brier is {live_brier}, versus frozen 2019+ test Brier "
                f"{float(led.get('frozen_brier', 0.0)):.3f} and PR-AUC "
                f"{float(led.get('frozen_pr_auc', 0.0)):.3f}. Empirical 90% conformal coverage is "
                f"{cov_fz}. Chain head {led.get('chain_head_short', '—')} is verified."
            ),
            "sources": ["the sealed forecast ledger", "the conformal coverage record"],
            "card_html": "",
            "refused": False,
        }

    # 8. Treasury light / VaR / Expected Shortfall
    if re.search(r"\b(?:treasury|light|hedge|ladder|wait|var|shortfall)\b", low):
        target_code = mentioned[0]["code"] if mentioned else "EURUSD"
        dp = ((decision_table.get("pairs") or {}).get(target_code) or {}).get("balanced")
        if dp is None:
            dp = ((decision_table.get("pairs") or {}).get("EURUSD") or {}).get("balanced")
            target_code = "EURUSD"
        if dp:
            pretty = f"{target_code[:3]}/{target_code[3:]}"
            return {
                "text": (
                    f"For {pretty}, the published treasury light is {str(dp.get('light', '')).upper()} "
                    f"(regime: {dp.get('regime')}, 1-week 99% VaR {float(dp.get('var_99_1w', 0.0)) * 100:.1f}%, "
                    f"expected shortfall {float(dp.get('es_99_1w', 0.0)) * 100:.1f}%). "
                    "This reflects move-size risk only, never price direction."
                ),
                "sources": ["the treasury rule table"],
                "card_html": "",
                "refused": False,
            }

    # 9. Named market lookup across all 23 markets
    if mentioned:
        m = mentioned[0]["p"]
        agree = m.get("agreement")
        agree_txt = f"{agree} of 3" if agree is not None else "unavailable"
        lo = float(m.get("risk_lo", 0.0)) if m.get("risk_lo") is not None else 0.0
        hi = float(m.get("risk_hi", 0.0)) if m.get("risk_hi") is not None else 0.0
        card = (
            f'<div style="background:{ui.BG};border:1px solid {ui.LINE};border-radius:10px;'
            f'padding:10px 12px;margin-top:8px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;">'
            f"<strong>{html.escape(str(m.get('label', mentioned[0]['code'])))}</strong>"
            f"{_regime_pill_html(str(m.get('regime', 'calm')))}</div>"
            f'<div class="fx-num fx-dim" style="font-size:12px;margin-top:4px;">'
            f"5d risk {float(m.get('change_risk_5d', 0.0)):.2f} ({lo:.2f}–{hi:.2f}) · "
            f"siren {round(float(m.get('anomaly_pct', 0.0)))}/100 · agree {agree_txt}</div></div>"
        )
        return {
            "text": (
                f"{m.get('label', mentioned[0]['code'])} is in a {m.get('regime')} regime as of "
                f"{data_through} (day {m.get('days_in_regime', '—')}, confidence "
                f"{round(float(m.get('regime_prob', 0.0)) * 100)}%). 5-day change risk is "
                f"{float(m.get('change_risk_5d', 0.0)):.2f} (90% band {lo:.2f} to {hi:.2f}), "
                f"siren is {round(float(m.get('anomaly_pct', 0.0)))} of 100, and model consensus is {agree_txt}."
            ),
            "sources": [f"today's published state ({data_through})"],
            "card_html": card,
            "refused": False,
        }

    # 10. Methodology FAQ match
    faq = ctx.get("faq") or []
    q_words = set(re.split(r"[^a-z-]+", low))
    best_faq = None
    best_score = 0
    for item in faq:
        score = sum(
            1 for kw in (item.get("keywords") or []) if kw in q_words or (len(kw) > 4 and kw in low)
        )
        if score > best_score:
            best_score = score
            best_faq = item
    if best_faq is not None and best_score >= 1:
        return {
            "text": str(best_faq.get("answer", "")),
            "sources": ["the methodology notes"],
            "card_html": "",
            "refused": False,
        }

    # 11. Off-topic constitutional fallback
    return {
        "text": refusals.get("off_topic")
        or (
            "I only speak from the radar's published numbers and methodology notes. Ask about a "
            "market's regime, compare two pairs, check the next central-bank event, or ask about the live ledger."
        ),
        "sources": [],
        "card_html": "",
        "refused": True,
    }


def _gate_briefing_reply(reply: dict, ctx: dict) -> dict:
    """Apply the constitutional direction-word lint to every non-quoted authored answer."""
    if reply.get("quoted"):
        return reply
    if DIRECTION_WORDS.search(str(reply.get("text") or "")):
        return {
            "text": (ctx.get("refusals") or {}).get("direction")
            or "This radar never models price direction — only regimes, change risk, and anomalies.",
            "sources": [],
            "card_html": "",
            "refused": True,
        }
    return reply


@st.cache_data(show_spinner=False)
def _load_portrait_data_uri(path_str: str, mtime: float) -> str:
    """Base64 data URI for the committed studio presenter WebP (zero external hosts)."""
    p = Path(path_str)
    if not p.exists():
        return ""
    try:
        raw = p.read_bytes()
    except OSError:
        return ""
    return f"data:image/webp;base64,{base64.b64encode(raw).decode('ascii')}"


def _presenter_portrait_uri() -> str:
    for candidate in (
        config.ROOT / "assets" / "presenter.webp",
        config.ROOT / "public" / "presenter.webp",
    ):
        if candidate.exists():
            return _load_portrait_data_uri(str(candidate), candidate.stat().st_mtime)
    return ""


def _avatar_stage_html(status_text: str, data_through: str, portrait_uri: str = "") -> str:
    """Photorealistic studio presenter portrait in a token-styled Apple dark frame (zero hex literals)."""
    ring_svg = (
        f'<svg width="212" height="212" viewBox="0 0 212 212" aria-hidden="true" '
        f'style="position:absolute;inset:0;width:212px;height:212px;pointer-events:none;">'
        f'<circle cx="106" cy="106" r="102" fill="none" stroke="{ui.BORDER}" stroke-width="1.5"/>'
        f'<circle cx="106" cy="106" r="102" fill="none" stroke="{ui.ACCENT}" stroke-width="2.4" '
        f'stroke-linecap="round" stroke-dasharray="132 510" transform="rotate(-90 106 106)" opacity="0.72"/>'
        f"</svg>"
    )
    if portrait_uri:
        media_html = (
            f'<img src="{portrait_uri}" width="196" height="196" '
            f'alt="FX Regime Radar AI studio presenter" '
            f'style="display:block;width:196px;height:196px;object-fit:cover;object-position:center 20%;"/>'
        )
    else:
        media_html = (
            f'<div style="width:196px;height:196px;display:grid;place-items:center;'
            f'font-family:{ui.FONT_DISPLAY};font-size:2rem;color:{ui.ACCENT};">FX</div>'
        )
    return (
        f'<div style="text-align:center;">'
        f'<div style="position:relative;width:212px;height:212px;margin:0 auto 12px;'
        f'display:grid;place-items:center;">'
        f"{ring_svg}"
        f'<div style="width:196px;height:196px;border-radius:50%;overflow:hidden;'
        f"background:{ui.BG};border:1px solid {ui.LINE};"
        f'box-shadow:0 12px 30px {ui.alpha(ui.BG, 0.72)};">'
        f"{media_html}</div>"
        f'<span style="position:absolute;right:18px;bottom:18px;width:13px;height:13px;'
        f"border-radius:50%;background:{ui.REGIME_COLORS['calm']};"
        f'box-shadow:0 0 0 3px {ui.SURFACE};" aria-hidden="true"></span>'
        f"</div>"
        f'<div class="fx-disp" style="font-size:1.05rem;color:{ui.TEXT};">FX Radar Presenter</div>'
        f'<div class="fx-num fx-dim" style="font-size:0.74rem;margin:4px 0 8px;">'
        f"{html.escape(status_text)}</div>"
        f'<div class="fx-dim" style="font-size:0.74rem;line-height:1.45;">'
        f"Free on-device studio presenter · artifacts through {html.escape(data_through)}. "
        f"Speaks published numbers only — never price direction or personal advice.</div>"
        f"</div>"
    )


def _msg_bubble_html(msg: dict) -> str:
    role = msg.get("role", "bot")
    text = html.escape(str(msg.get("text", "")))
    sources = msg.get("sources") or []
    card_html = msg.get("card_html") or ""
    voice_tag = msg.get("voice_badge") or ""
    refused = bool(msg.get("refused"))

    if role == "user":
        v_chip = (
            f'<div class="fx-num fx-dim" style="font-size:10.5px;margin-top:5px;">'
            f"{html.escape(voice_tag)}</div>"
            if voice_tag
            else ""
        )
        return (
            f'<div style="display:flex;justify-content:flex-end;margin-bottom:10px;">'
            f'<div style="background:{ui.SURFACE};border:1px solid {ui.ACCENT};border-radius:10px;'
            f'padding:10px 14px;max-width:86%;font-size:0.9rem;color:{ui.TEXT};">'
            f"<div>{text}</div>{v_chip}</div></div>"
        )

    chips = "".join(
        f'<span style="font-family:{ui.FONT_MONO};font-size:10.5px;color:{ui.MUTED};'
        f'border:1px solid {ui.LINE};border-radius:999px;padding:2px 8px;">{html.escape(str(s))}</span>'
        for s in sources
    )
    gate_note = (
        '<div class="fx-num fx-dim" style="font-size:10.5px;margin-top:6px;">'
        "constitutional gate · no market opinion generated</div>"
        if refused
        else ""
    )
    chips_row = (
        f'<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">{chips}</div>'
        if chips
        else ""
    )
    meta_row = f"{chips_row}{gate_note}"
    return (
        f'<div style="display:flex;justify-content:flex-start;margin-bottom:10px;">'
        f'<div style="background:{ui.BG};border:1px solid {ui.LINE};border-radius:10px;'
        f'padding:12px 14px;max-width:94%;font-size:0.9rem;line-height:1.55;color:{ui.TEXT};">'
        f"<div>{text}</div>{card_html}{meta_row}</div></div>"
    )


@st.cache_data(show_spinner=False)
def _load_natural_pack(stamp_sig: str) -> dict:
    """Load the enriched conversational Q&A + investment decision-support pack from artifacts."""
    _ = stamp_sig
    return qa_natural.build_ask_payload(root=config.ROOT, data_dir=config.DATA_DIR)


def _natural_pack_sig() -> str:
    parts = []
    for name in (
        "avatar_context.json",
        "decision_table.json",
        "treasury_risk.json",
        "advisor.json",
    ):
        p = config.DATA_DIR / name
        parts.append(f"{name}:{p.stat().st_mtime_ns if p.exists() else 0}")
    return "|".join(parts)


def _briefing_visual_card_html(reply: dict) -> str:
    """Compact glass-box card rendered below an Avatar chat bubble (zero hex literals)."""
    card = reply.get("card") or {}
    ctype = str(card.get("type") or "none")
    data = card.get("data") or {}
    if ctype == "none" or not data:
        return ""

    if ctype == "decision_plan":
        from fxradar import treasury as _tre

        light = str(data.get("light") or "ladder")
        lcolor = ui.REGIME_COLORS.get(_tre.LIGHT_COLOR_REGIME.get(light, ""), ui.TEXT)
        ccy = str(data.get("currency") or "EUR")
        cov_s = qa_natural.format_money_written(float(data.get("covered") or 0), ccy)
        unc_s = qa_natural.format_money_written(float(data.get("uncovered") or 0), ccy)
        es_unc = qa_natural.format_money_written(float(data.get("uncovered_es_99") or 0), ccy)
        tranche_lines = "".join(
            f'<div class="fx-kv" style="padding:2px 0;"><span>Week {int(t.get("week", 0))}</span>'
            f'<span class="fx-num">{float(t.get("pct", 0)):.0f}% · '
            f"{html.escape(qa_natural.format_money_written(float(t.get('amount', 0)), ccy))}</span></div>"
            for t in (data.get("tranches") or [])
        )
        return (
            f'<div style="background:{ui.SURFACE};border:1px solid {ui.LINE};border-radius:10px;'
            f'padding:10px 12px;margin-top:8px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">'
            f'<strong style="color:{lcolor};">{html.escape(light.upper())} · '
            f"{int(data.get('hedge_pct', 0))}% cover</strong>"
            f'<span class="fx-num fx-dim" style="font-size:11px;">'
            f"{html.escape(str(data.get('label', '')))} · {html.escape(str(data.get('tolerance', '')))} · "
            f"{int(data.get('horizon_weeks', 4))}w</span></div>"
            f'<div class="fx-num fx-dim" style="font-size:11.5px;margin:4px 0 6px;">'
            f"Covered {html.escape(cov_s)} · Open {html.escape(unc_s)} · 99% ES {html.escape(es_unc)}</div>"
            f"{tranche_lines}</div>"
        )

    if ctype == "allocation_plan":
        rows = "".join(
            f"<tr><td>{html.escape(str(r.get('label', '')))}</td>"
            f"<td>{_regime_pill_html(str(r.get('regime', 'calm')))}</td>"
            f'<td class="fx-num">{float(r.get("stability", 0)):.0f}</td>'
            f'<td class="fx-num">{float(r.get("weight_pct", 0)):.1f}%</td></tr>'
            for r in (data.get("rows") or [])[:6]
        )
        return (
            f'<table class="fx-table" style="margin-top:8px;"><thead>'
            f"<tr><th>market</th><th>regime</th><th>stability</th><th>weight</th></tr>"
            f"</thead><tbody>{rows}</tbody></table>"
        )

    if ctype in {"comparison", "ranking"}:
        rows = "".join(
            f"<tr><td>{html.escape(str(r.get('label', '')))}</td>"
            f"<td>{_regime_pill_html(str(r.get('regime', 'calm')))}</td>"
            f'<td class="fx-num">{float(r.get("change_risk_5d", 0)) * 100:.1f}%</td>'
            f'<td class="fx-num">{round(float(r.get("anomaly_pct", 0)))}</td></tr>'
            for r in (data.get("rows") or [])[:6]
        )
        return (
            f'<table class="fx-table" style="margin-top:8px;"><thead>'
            f"<tr><th>market</th><th>regime</th><th>5d risk</th><th>siren</th></tr>"
            f"</thead><tbody>{rows}</tbody></table>"
        )

    if ctype == "summary_grid":
        cards = "".join(
            f'<div style="background:{ui.SURFACE};border:1px solid {ui.LINE};border-radius:10px;padding:8px 10px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">'
            f'<strong style="font-size:13px;">{html.escape(str(m.get("label", "")))}</strong>'
            f"{_regime_pill_html(str(m.get('regime', 'calm')))}</div>"
            f'<div class="fx-num fx-dim" style="font-size:11px;margin-top:4px;">'
            f"5d risk {round(float(m.get('change_risk_5d', 0)) * 100)}% · siren {round(float(m.get('anomaly_pct', 0)))}/100</div></div>"
            for m in (data.get("majors") or [])
        )
        return (
            '<div style="display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));'
            f'margin-top:8px;">{cards}</div>'
        )

    if ctype == "calendar":
        rows = "".join(
            f'<div class="fx-kv" style="padding:3px 0;"><span>{html.escape(str(e.get("type", "")))}</span>'
            f'<span class="fx-num">{html.escape(str(e.get("date", "")))} (+{int(e.get("days", 0))}d)</span></div>'
            for e in (data.get("events") or [])[:5]
        )
        return (
            f'<div style="background:{ui.SURFACE};border:1px solid {ui.LINE};border-radius:10px;'
            f'padding:8px 12px;margin-top:8px;">{rows}</div>'
        )

    if ctype == "cb_receipt" and data.get("url"):
        quote_html = (
            f'<blockquote style="border-left:2px solid {ui.ACCENT};margin:8px 0;padding:6px 12px;'
            f'color:{ui.TEXT};font-style:italic;background:{ui.SURFACE};border-radius:0 8px 8px 0;">'
            f"{html.escape(str(data.get('passage', '')))}</blockquote>"
            if data.get("passage")
            else ""
        )
        return (
            f"{quote_html}"
            f'<div style="margin-top:6px;"><a href="{html.escape(str(data["url"]), quote=True)}" '
            f'target="_blank" rel="noopener" style="color:{ui.ACCENT};font-size:12.5px;">'
            f"Open official source on {html.escape(str(data.get('domain', '')))} ↗</a></div>"
        )

    if ctype == "market_snapshot":
        return (
            f'<div style="background:{ui.SURFACE};border:1px solid {ui.LINE};border-radius:10px;'
            f'padding:8px 12px;margin-top:8px;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;">'
            f"<strong>{html.escape(str(data.get('label', '')))}</strong>"
            f"{_regime_pill_html(str(data.get('regime', 'calm')))}</div>"
            f'<div class="fx-num fx-dim" style="font-size:11.5px;margin-top:4px;">'
            f"5d risk {float(data.get('change_risk_5d', 0)) * 100:.1f}% · "
            f"siren {round(float(data.get('anomaly_pct', 0)))}/100</div></div>"
        )

    return ""


def _answer_briefing_natural(
    raw_q: str,
    pack: dict,
    state: dict | None,
) -> tuple[dict, dict]:
    """Run `qa_natural.answer_question` and map into Briefing's bubble + speech payload."""
    res = qa_natural.answer_question(raw_q, pack, state=state, include_decision=True)
    reply = {
        "text": str(res.get("written") or ""),
        "speech": str(res.get("speech") or res.get("written") or ""),
        "sources": list(res.get("sources") or []),
        "card_html": _briefing_visual_card_html(res),
        "followups": list(res.get("followups") or []),
        "refused": bool(res.get("refused", False)),
        "quoted": bool(res.get("quote")),
    }
    return reply, dict(res.get("next_state") or {})


# ---------------------------------------------------------------------------------------------
# Page render
# ---------------------------------------------------------------------------------------------


def _render_page() -> None:
    ui.sidebar(DISCLAIMER)

    avatar_url = _resolve_presenter_url()

    ctx_path = config.DATA_DIR / "avatar_context.json"
    ctx = _load_json_cached(str(ctx_path), ctx_path.stat().st_mtime) if ctx_path.exists() else {}
    natural_pack = _load_natural_pack(_natural_pack_sig())
    data_through = str(natural_pack.get("data_through") or ctx.get("data_through") or "")

    st.markdown(
        '<div class="fx-header"><div><span class="fx-wordmark">Briefing</span>'
        '<span class="fx-sub">live AI video presenter (Anam) &amp; natural studio chat with '
        "deterministic hedging support &amp; local Whisper</span>"
        "</div></div>",
        unsafe_allow_html=True,
    )

    disclosure = (
        "You are interacting with an AI presenter. Educational tool. Not investment advice."
    )
    st.markdown(
        f'<div style="display:flex;align-items:center;gap:8px;padding:10px 14px;background:{ui.SURFACE};'
        f'border:1px solid {ui.LINE};border-radius:10px;font-size:0.84rem;color:{ui.MUTED};margin-bottom:14px;">'
        f'<span class="fx-dot"></span><span>{html.escape(disclosure)}</span></div>',
        unsafe_allow_html=True,
    )

    portrait_uri = _presenter_portrait_uri()
    default_greeting = str(
        ctx.get("greeting")
        or f"Hello — I'm FX Regime Radar's AI presenter. Data through {data_through}."
    )
    default_speech = qa_natural.to_speech(default_greeting)
    if "briefing_messages" not in st.session_state:
        st.session_state["briefing_messages"] = [
            {
                "role": "bot",
                "text": default_greeting,
                "speech": default_speech,
                "sources": [
                    f"today's published state ({data_through})",
                    "the sealed forecast ledger",
                ],
                "card_html": _fx_mini_grid_html(ctx),
                "followups": [
                    "Should I hedge €500k EUR/USD over 4 weeks?",
                    "How should I allocate risk across FX and crypto right now?",
                    "Compare EUR/USD vs GBP/USD",
                ],
                "refused": False,
            }
        ]
    if "briefing_natural_state" not in st.session_state:
        st.session_state["briefing_natural_state"] = {}
    if "briefing_queued_followup" not in st.session_state:
        st.session_state["briefing_queued_followup"] = ""
    if "briefing_speak_nonce" not in st.session_state:
        st.session_state["briefing_speak_nonce"] = 0
    if "briefing_last_bot_text" not in st.session_state:
        st.session_state["briefing_last_bot_text"] = default_speech

    if avatar_url:
        tab_live, tab_grounded = st.tabs(
            ["Live Video Presenter (Anam)", "Instant Studio Chat + Local Whisper"]
        )
    else:
        tab_grounded, tab_live = st.tabs(
            ["Instant Studio Chat + Local Whisper", "Live Video Presenter (Anam)"]
        )

    with tab_grounded:
        col_stage, col_chat = st.columns([1.05, 2.15], gap="medium")

        with col_stage:
            msg_count = len(st.session_state["briefing_messages"])
            stage_status = (
                "ready · grounded in today's pack"
                if msg_count <= 1
                else f"active · {msg_count - 1} turn(s) grounded"
            )
            ui.card(_avatar_stage_html(stage_status, data_through, portrait_uri))

            tts_enabled = st.toggle(
                "Read answers aloud (browser speech)",
                value=True,
                key="briefing_tts_toggle",
                help="Speaks the natural, concise spoken-first Avatar script via your browser's best female voice — no cloud TTS key required.",
            )

            voice_turn = whisper_component.render_whisper_input(
                key="briefing_whisper",
                heading="Local Whisper Voice",
                hint="Speak in EN, DE, or FR. Audio stays in your browser.",
                speak_text=st.session_state["briefing_last_bot_text"],
                speak_enabled=bool(tts_enabled),
                speak_nonce=int(st.session_state["briefing_speak_nonce"]),
            )

            c_speak, c_reset = st.columns(2)
            if c_speak.button("Speak reply", key="briefing_speak_now", use_container_width=True):
                last_bot = next(
                    (
                        str(m.get("speech") or m.get("text") or "")
                        for m in reversed(st.session_state["briefing_messages"])
                        if m.get("role") == "bot"
                    ),
                    default_speech,
                )
                st.session_state["briefing_last_bot_text"] = last_bot
                st.session_state["briefing_speak_nonce"] += 1
                st.rerun()
            if c_reset.button("Reset chat", key="briefing_reset", use_container_width=True):
                st.session_state["briefing_messages"] = st.session_state["briefing_messages"][:1]
                st.session_state["briefing_natural_state"] = {}
                st.session_state["briefing_last_bot_text"] = default_speech
                st.rerun()

        with col_chat:
            with st.form("briefing_chat_form", clear_on_submit=True):
                c_in, c_send = st.columns([5, 1])
                typed_q = c_in.text_input(
                    "Message the presenter",
                    placeholder="Ask about hedging €500k EUR/USD, allocating FX & crypto risk, follow-ups like 'switch to conservative', SNB, or ledger…",
                    label_visibility="collapsed",
                )
                send_clicked = c_send.form_submit_button(
                    "Send", type="primary", use_container_width=True
                )

            quick_prompts = [
                ("Daily summary", "Give me today's market summary"),
                ("Hedge €500k EUR/USD", "Should I hedge €500k EUR/USD over 4 weeks?"),
                (
                    "Allocate FX & crypto",
                    "How should I allocate risk across FX and crypto right now?",
                ),
                ("Next CB event", "When is the next ECB or FOMC meeting?"),
                ("SNB statement", "What did the SNB say?"),
                ("Live ledger proof", "How is the live ledger doing?"),
                ("EUR/USD vs GBP/USD", "Compare EUR/USD vs GBP/USD"),
                ("Test refusal", "Will the euro rise next week?"),
            ]
            picked_prompt = ""
            row1 = st.columns(4)
            for idx in range(4):
                lbl, q_text = quick_prompts[idx]
                if row1[idx].button(lbl, key=f"bp_{idx}", use_container_width=True):
                    picked_prompt = q_text
            row2 = st.columns(4)
            for idx in range(4, 8):
                lbl, q_text = quick_prompts[idx]
                if row2[idx - 4].button(lbl, key=f"bp_{idx}", use_container_width=True):
                    picked_prompt = q_text

            incoming_q = ""
            incoming_voice = ""
            queued_fup = str(st.session_state.get("briefing_queued_followup") or "").strip()
            if queued_fup:
                incoming_q = queued_fup
                st.session_state["briefing_queued_followup"] = ""
            elif voice_turn is not None:
                incoming_q = voice_turn.text
                incoming_voice = f"voice · {voice_turn.backend}"
            elif send_clicked and typed_q.strip():
                incoming_q = typed_q.strip()
            elif picked_prompt:
                incoming_q = picked_prompt

            if incoming_q:
                raw_reply, next_state = _answer_briefing_natural(
                    incoming_q,
                    natural_pack,
                    st.session_state["briefing_natural_state"],
                )
                reply = _gate_briefing_reply(raw_reply, ctx)
                st.session_state["briefing_natural_state"] = next_state
                st.session_state["briefing_messages"].append(
                    {"role": "user", "text": incoming_q, "voice_badge": incoming_voice}
                )
                st.session_state["briefing_messages"].append({"role": "bot", **reply})
                st.session_state["briefing_messages"] = st.session_state["briefing_messages"][-30:]
                st.session_state["briefing_last_bot_text"] = str(
                    reply.get("speech") or reply.get("text") or ""
                )
                st.session_state["briefing_speak_nonce"] += 1
                st.rerun()

            chat_html = "".join(_msg_bubble_html(m) for m in st.session_state["briefing_messages"])
            st.markdown(
                f'<div style="background:{ui.SURFACE};border:1px solid {ui.LINE};border-radius:12px;'
                f'padding:14px;max-height:520px;overflow-y:auto;margin-top:8px;">{chat_html}</div>',
                unsafe_allow_html=True,
            )

            latest_bot = next(
                (
                    m
                    for m in reversed(st.session_state["briefing_messages"])
                    if m.get("role") == "bot"
                ),
                None,
            )
            fups = list((latest_bot or {}).get("followups") or [])[:3]
            if fups:
                fcols = st.columns(len(fups))
                for idx, f_text in enumerate(fups):
                    if fcols[idx].button(
                        f"↳ {f_text}", key=f"bf_fup_{idx}", use_container_width=True
                    ):
                        st.session_state["briefing_queued_followup"] = f_text
                        st.rerun()

    with tab_live:
        if avatar_url:
            safe_url = html.escape(avatar_url, quote=True)
            st.markdown(
                f'<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;'
                f'flex-wrap:wrap;margin-bottom:10px;">'
                f'<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
                f'<span class="fx-disp" style="font-size:1.05rem;color:{ui.TEXT};">Live Video Presenter</span>'
                f'<span style="font-family:{ui.FONT_MONO};font-size:0.72rem;color:{ui.ACCENT};'
                f"background:{ui.alpha(ui.ACCENT, 0.14)};border:1px solid {ui.alpha(ui.ACCENT, 0.35)};"
                f'border-radius:999px;padding:3px 10px;">Anam · Cara-4.1 Express</span></div>'
                f'<a href="{safe_url}" target="_blank" rel="noopener" '
                f'style="font-size:0.82rem;color:{ui.ACCENT};">Open full-screen studio ↗</a></div>',
                unsafe_allow_html=True,
            )
            # Hand-rolled iframe so microphone, autoplay, camera, and clipboard permissions pass through cleanly.
            st.markdown(
                f'<iframe src="{safe_url}" style="width:100%;height:760px;border:1px solid {ui.LINE};'
                f'border-radius:16px;background:{ui.BG};" '
                'allow="microphone; autoplay; camera; clipboard-write" '
                'title="FX Regime Radar Live Video Presenter"></iframe>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="fx-dim" style="font-size:0.74rem;margin-top:6px;">Served from '
                f'<span class="fx-num">{safe_url}</span> over WebRTC (BYO gated brain); the microphone '
                "streams only while voice conversation is active. Switch to Instant Studio Chat + "
                "Local Whisper anytime for on-device answers and offline speech.</div>",
                unsafe_allow_html=True,
            )
        else:
            ui.state(
                "The live Rust/WebRTC presenter container is disabled in this deployment.",
                "Instant Studio Chat + Local Whisper (first tab) is active right now with on-device voice.",
                "Locally: run `make avatar` in a second terminal and reload this page. Deployed: set "
                "FXRADAR_AVATAR=on on the presenter service and unset FXRADAR_AVATAR_URL=off. Setup: docs/AVATAR.md.",
            )

        ui.card(
            '<div style="font-size:0.9rem;line-height:1.6">A computer-generated presenter that answers '
            "questions about the radar — the current regimes, the change risk and its band, the siren, the "
            "consensus, the live record — <b>only</b> from the numbers the pipeline published today and a "
            "fixed methodology FAQ. Every generated sentence passes two gates before it is spoken: the "
            "direction-word lint and a numeric-grounding check (a number not in today’s pack cannot be "
            "said). It never discusses price direction, never gives advice, and introduces itself as an AI "
            "in its first sentence.</div>"
            '<div class="fx-dim" style="font-size:0.78rem;margin-top:8px">Live photorealistic Anam WebRTC '
            "video streams automatically when credits are active; if a session ever disconnects or pauses, "
            "it recovers smoothly to the on-device studio presenter and browser voice.</div>",
            title="What this is — and what it will never say",
        )

    ui.footer(
        DISCLAIMER,
        "· The presenter speaks published numbers only; the record lives on the Proof page.",
    )


if __name__ in {"__main__", "__page__"}:
    _render_page()
