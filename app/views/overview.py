"""Overview — the condition banner. Reads small artifacts only (CLAUDE.md rule 8); no models here.

The full market state readable in three seconds from two metres: the regime word huge in its
colour, one metrics line (change risk ± band, siren), the quiet 90-day risk trace, the three-dot
consensus; then the Institutional & News Mood Pulse, the three decisions a treasurer makes with it
(next scheduled storm, treasury light, interval coverage), the trust strip, and one compact weather
card per market. The detailed charts live on the Pairs page. Universe switch and the scenario
explorer ("as of" date) sit in the sidebar; every number is filtered/causal, so replaying history
is legitimate and nothing after the chosen date is drawn.
"""

from __future__ import annotations

import html
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import perf  # noqa: E402
import ui  # noqa: E402
from fxradar import config, narrate  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402

REGIME_ORDER = ["calm", "trend", "chop", "crisis"]
EVENT_LABEL = {
    "SNB": "SNB rate decision",
    "ECB": "ECB rate decision",
    "FOMC": "FOMC rate decision",
    "BOE": "BoE rate decision",
    "NFP": "US payrolls",
    "CPI": "US CPI print",
}

load_regimes = perf.load_regimes
load_prices = perf.load_prices_close
load_json = perf.load_json
load_events = perf.load_events
load_realtime_pulse = perf.load_realtime_pulse
load_api_latest = perf.load_api_latest


def mood_pulse_card_html(pulse: Mapping[str, Any] | None) -> str:
    """Format the compact Institutional & News Mood Pulse card using `ui.*` tokens only."""
    if not pulse:
        return (
            '<div class="fx-card" style="padding:10px 16px;margin-bottom:12px">'
            '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap">'
            '<span class="fx-eyebrow">Institutional &amp; news mood pulse</span>'
            '<span class="fx-dim" style="font-size:0.76rem">non-directional communication &amp; macro mood · awaiting scheduled refresh</span>'
            "</div></div>"
        )

    doc_mood = pulse.get("doc_mood") or {}
    comp = doc_mood.get("composite") if isinstance(doc_mood, Mapping) else None
    disp = doc_mood.get("dispersion_alert") if isinstance(doc_mood, Mapping) else None
    news_mood = pulse.get("news_mood") or {}

    if isinstance(comp, Mapping) and comp.get("mood_index") is not None:
        cb_idx = float(comp["mood_index"])
        disp_lvl = str((disp or {}).get("level") or "low")
        disp_color = (
            ui.REGIME_COLORS["crisis"]
            if disp_lvl == "elevated"
            else (ui.REGIME_COLORS["chop"] if disp_lvl == "moderate" else ui.REGIME_COLORS["calm"])
        )
        cb_part = (
            f'institutional <span class="fx-num" style="color:{ui.TEXT}">{cb_idx:.0f}/100</span>'
            f' · dispersion <span style="color:{disp_color}">{html.escape(disp_lvl)}</span>'
        )
    else:
        cb_part = 'institutional <span class="fx-dim">0 active banks</span>'

    n_clusters = int(news_mood.get("n_clusters") or 0) if isinstance(news_mood, Mapping) else 0
    if n_clusters > 0:
        n_idx = float(news_mood.get("news_mood_index") or 50.0)
        story_word = "story" if n_clusters == 1 else "stories"
        news_part = (
            f'macro news <span class="fx-num" style="color:{ui.TEXT}">{n_idx:.0f}/100</span>'
            f' (<span class="fx-num">{n_clusters}</span> {story_word})'
        )
    else:
        news_part = 'macro news <span class="fx-dim">0 stories in window</span>'

    raw_summary = str(pulse.get("summary_text") or "").strip()
    verified_summary = ""
    if raw_summary:
        try:
            verified_summary = narrate.check_narration(raw_summary)
        except RuntimeError:
            verified_summary = ""

    summary_line = (
        f'<div class="fx-muted fx-clamp2" style="font-size:0.78rem;margin-top:4px" '
        f'title="{html.escape(verified_summary)}">{html.escape(verified_summary)}</div>'
        if verified_summary
        else ""
    )
    return (
        f'<div class="fx-card" style="padding:10px 16px;margin-bottom:12px;border-color:{ui.LINE}">'
        f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap">'
        f'<span class="fx-eyebrow">Institutional &amp; news mood pulse</span>'
        f'<span style="font-family:{ui.FONT_MONO};font-size:0.76rem;color:{ui.MUTED}">'
        f"{cb_part} &nbsp;·&nbsp; {news_part}</span></div>"
        f"{summary_line}</div>"
    )


def _render_page() -> None:
    ui.sidebar(DISCLAIMER)
    uni_name, uni, dirs = ui.universe_selector()
    pairs = list(uni.pairs)
    data_dir = dirs["data"]
    prices_path, regimes_path = data_dir / "prices.parquet", data_dir / "regimes.parquet"
    report_path, status_path = data_dir / "report.json", data_dir / "pipeline_status.json"
    api_url = os.environ.get("FXRADAR_API_URL", "")

    if not (regimes_path.exists() and prices_path.exists()):
        ui.state(
            f"No artifacts for the {uni.label} universe yet.",
            "The dashboard reads files the pipeline writes; none exist for this universe.",
            f"Run `FXRADAR_UNIVERSE={uni_name} make pipeline` once, then reload.",
        )
        st.stop()

    regimes_all = load_regimes(regimes_path)
    regimes_by_pair_all = perf.load_regimes_by_pair(regimes_path)
    prices_by_pair_all = perf.load_prices_close_by_pair(prices_path)
    _status = load_json(status_path)
    drift_status = load_json(data_dir / "status.json")
    report = load_json(report_path)
    live = load_json(data_dir / "live_record.json")

    tre_path = data_dir / "treasury_risk.json"
    if not tre_path.exists() and uni.trading_days == 252:
        tre_path = config.ROOT / "data" / "treasury_risk.json"
    treasury = load_json(tre_path)
    coverage = load_json(data_dir / "conformal_coverage.json")

    ev_path = data_dir / "events.csv"
    if not ev_path.exists():
        ev_path = config.ROOT / "data" / "events.csv"
    events = load_events(ev_path)
    pulse = load_realtime_pulse(data_dir, fallback_dir=config.ROOT / "data")

    # ---- scenario explorer (shared with the other pages) ----------------------------------------
    pair, as_of, time_machine, _episode = ui.scenario_controls(uni, pairs, regimes_all)
    regimes_by_pair = {p: perf.slice_as_of(regimes_by_pair_all.get(p), as_of) for p in pairs}
    prices_by_pair = {p: perf.slice_as_of(prices_by_pair_all.get(p), as_of) for p in pairs}
    api_latest = load_api_latest(api_url, pairs) if not time_machine else {}
    non_empty_dates = [df["date"].iloc[-1] for df in regimes_by_pair.values() if not df.empty]
    data_through = max(non_empty_dates) if non_empty_dates else as_of

    # --------------------------------------------------------------------------------------
    # header: wordmark · live dot · data through · drift badge
    # --------------------------------------------------------------------------------------
    days_live = int(live.get("days_recorded", 0) or 0)
    live_label = f"live · day {days_live}" if days_live else "live · first run pending"
    right = f'data through <span class="fx-num">{data_through:%Y-%m-%d}</span>'
    if drift_status and not time_machine:
        right += " " + ui.stale_badge(drift_status)
    if api_latest:
        served = str(next(iter(api_latest.values())).get("served_by", "rust"))
        trend_col = ui.REGIME_COLORS["trend"]
        right += (
            f' <span class="fx-pill" style="font-size:0.65rem;padding:2px 8px;'
            f"color:{trend_col};background:{ui.alpha(trend_col, 0.12)};"
            f'border:1px solid {ui.alpha(trend_col, 0.35)}">served by {html.escape(served)}</span>'
        )
    st.markdown(
        f'<div class="fx-header"><div style="display:flex;align-items:baseline;gap:18px;flex-wrap:wrap">'
        f'<span class="fx-wordmark">FX regime radar</span>'
        f'<span class="fx-sub">{html.escape(uni.label)} · market weather, updated daily</span>'
        f"{'' if time_machine else ui.live_dot(live_label)}</div>"
        f'<div class="fx-right">{right}</div></div>',
        unsafe_allow_html=True,
    )
    ui.mobile_bar(uni, pairs)
    if time_machine:
        st.markdown(
            f'<div class="fx-card" style="border-color:{ui.alpha(ui.REGIME_COLORS["chop"], 0.4)};padding:10px 16px;margin-bottom:12px">'
            f'<span style="color:{ui.REGIME_COLORS["chop"]};font-weight:500">Time machine — viewing as of {as_of:%Y-%m-%d}.</span> '
            '<span class="fx-muted">Everything on this page was computable on that day: regimes are filtered (no hindsight), change risk and the siren use only rows up to it, and nothing after the date is drawn. '
            "Choose “today” in the sidebar to return.</span></div>",
            unsafe_allow_html=True,
        )

    # --------------------------------------------------------------------------------------
    # signature 1: the condition banner (selected pair)
    # --------------------------------------------------------------------------------------
    sel_g = regimes_by_pair.get(pair, pd.DataFrame())
    if sel_g.empty:
        ui.state(
            "No data for this pair as of this date.",
            "The artifacts start later than the chosen day.",
            "Move the as-of date forward in the sidebar.",
        )
        st.stop()
    sel = sel_g.iloc[-1]
    if pair in api_latest:
        sel = pd.Series(
            {**sel.to_dict(), **{k: v for k, v in api_latest[pair].items() if k in sel.index}}
        )
    trail = sel_g.tail(90)
    trace = ui.risk_trace_svg(
        trail["change_risk_5d"] if "change_risk_5d" in trail else pd.Series(dtype=float),
        trail.get("risk_lo"),
        trail.get("risk_hi"),
        ui.REGIME_COLORS[sel["regime"]],
    )
    ui.condition_banner(
        uni.display(pair),
        f"{data_through:%a %d %b %Y}",
        str(sel["regime"]),
        sel.get("change_risk_5d"),
        sel.get("risk_lo"),
        sel.get("risk_hi"),
        sel.get("anomaly_pct"),
        sel.get("agreement"),
        {k: sel.get(k) for k in ("vote_hmm", "vote_bocpd", "vote_vol")},
        trace,
        eyebrow_extra=" · time machine" if time_machine else "",
    )
    try:
        st.page_link(str(Path(__file__).with_name("ask.py")), label="Ask →")
    except Exception as exc:
        perf.log.debug("standalone page_link fallback: %s", exc)
        st.markdown('<a href="ask" target="_self">Ask →</a>', unsafe_allow_html=True)
    if trace:
        st.markdown(
            '<div class="fx-dim" style="font-size:0.72rem;margin:-6px 0 6px 0">90-day change-risk trace · shaded = 90 % conformal band · regime word and dot carry the state, colour only repeats it</div>',
            unsafe_allow_html=True,
        )

    # --------------------------------------------------------------------------------------
    # signature 2: the trust strip + presenter chip + Institutional & News Mood Pulse (<1ms)
    # --------------------------------------------------------------------------------------
    ui.trust_strip(data_dir)
    if (config.ROOT / "data" / "avatar_context.json").exists() and not time_machine:
        st.markdown(
            f'<div style="margin:-6px 0 10px 0"><span class="fx-pill" style="font-size:0.7rem;padding:3px 10px;'
            f'color:{ui.ACCENT};background:{ui.alpha(ui.ACCENT, 0.1)};border:1px solid {ui.alpha(ui.ACCENT, 0.3)}">'
            "Ask the radar · AI presenter — see Briefing</span></div>",
            unsafe_allow_html=True,
        )
    if not time_machine:
        st.markdown(mood_pulse_card_html(pulse), unsafe_allow_html=True)

    # --------------------------------------------------------------------------------------
    # the three decisions: next scheduled storm · treasury light · interval coverage
    # --------------------------------------------------------------------------------------
    c1, c2, c3 = st.columns(3)
    with c1:
        nxt_idx = int(events["date"].searchsorted(as_of, side="right")) if len(events) else 0
        nxt = events.iloc[nxt_idx : nxt_idx + 1] if nxt_idx < len(events) else events.iloc[0:0]
        if len(nxt):
            e = nxt.iloc[0]
            days = int((e["date"] - as_of).days)
            tone = ui.REGIME_COLORS["chop"] if days <= 5 else ui.MUTED
            ui.card(
                f'<div style="font-size:1.05rem;font-weight:500">{html.escape(EVENT_LABEL.get(str(e["type"]), str(e["type"])))}</div>'
                f'<div class="fx-num" style="font-size:0.82rem;color:{tone};margin-top:3px">in {days} day{"s" if days != 1 else ""} · {e["date"]:%a %d %b}</div>'
                '<div class="fx-dim" style="font-size:0.74rem;margin-top:4px">scheduled dates only — surprises have no calendar</div>',
                title="next scheduled storm",
            )
        else:
            ui.card(
                '<div class="fx-muted">No event calendar loaded.</div><div class="fx-dim" style="font-size:0.74rem;margin-top:4px">data/events.csv is written by the calendar step (phase 23).</div>',
                title="next scheduled storm",
            )
    with c2:
        tp = (treasury.get("pairs") or {}).get(pair, {})
        fx = treasury.get("fx") or {}
        light = str(tp.get("light", "")) if not time_machine else ""
        if light:
            lc = {
                "hedge": ui.REGIME_COLORS["crisis"],
                "ladder": ui.REGIME_COLORS["chop"],
                "wait": ui.REGIME_COLORS["calm"],
            }.get(light, ui.MUTED)
            reg = str(tp.get("current_regime", sel["regime"]))
            cell = (tp.get("table") or {}).get(reg, {})
            es99 = cell.get("es_99")
            amount, weeks = 500_000, 4
            rate = fx.get("EURCHF") or 1.0
            chf = amount * float(es99) * (weeks**0.5) * float(rate) if es99 else None
            ui.card(
                f'<div style="display:flex;align-items:center;gap:8px;font-size:1.05rem;font-weight:500;text-transform:capitalize">'
                f'<span class="fx-pip" style="background:{lc};border-color:{lc}"></span>{html.escape(light)}</div>'
                + (
                    f'<div class="fx-num fx-muted" style="font-size:0.82rem;margin-top:3px">waiting risk ≈ CHF {chf:,.0f} <span class="fx-dim">(99% ES · €500k · 4 weeks)</span></div>'
                    if chf
                    else ""
                )
                + f'<div class="fx-dim fx-clamp2" style="font-size:0.74rem;margin-top:4px" title="{html.escape(str(tp.get("light_reason", "")))}">{html.escape(str(tp.get("light_reason", "")))}</div>',
                title=f"treasury light · {html.escape(uni.display(pair))}",
            )
        else:
            ui.card(
                '<div class="fx-muted">Treasury light not available for this view.</div><div class="fx-dim" style="font-size:0.74rem;margin-top:4px">'
                + (
                    "the light is computed for today only, not for the time machine"
                    if time_machine
                    else "run `make treasury` to write data/treasury_risk.json"
                )
                + "</div>",
                title="treasury light",
            )
    with c3:
        cv_live = (coverage.get("live") or {}) if coverage else {}
        cv_test = (coverage.get("frozen_test") or {}) if coverage else {}
        if cv_live.get("coverage") is not None:
            ui.card(
                f'<div class="fx-num" style="font-size:1.35rem;font-weight:500">{cv_live["coverage"]:.1%}</div>'
                f'<div class="fx-dim fx-num" style="font-size:0.78rem">target 90 · {cv_live.get("n", 0)} scored rows · live</div>',
                title="interval coverage · live",
            )
        elif cv_test.get("overall") is not None:
            ui.card(
                f'<div class="fx-num" style="font-size:1.35rem;font-weight:500">{cv_test["overall"]:.1%}</div>'
                f'<div class="fx-dim fx-num" style="font-size:0.78rem">target 90 · frozen test n = {cv_test.get("n", 0):,} · live band warming up</div>',
                title="interval coverage · frozen test",
            )
        else:
            ui.card(
                '<div class="fx-muted">No coverage receipt yet.</div><div class="fx-dim" style="font-size:0.74rem;margin-top:4px">written by the conformal step of the pipeline.</div>',
                title="interval coverage",
            )

    # --------------------------------------------------------------------------------------
    # alerts (only when there is something to act on) — O(1) per-pair lookup
    # --------------------------------------------------------------------------------------
    latest_rows = {p: df.iloc[-1] for p, df in regimes_by_pair.items() if not df.empty}
    alerts: list[tuple[str, str]] = []
    for p, r in latest_rows.items():
        if r["regime"] == "crisis":
            alerts.append(
                (
                    ui.REGIME_COLORS["crisis"],
                    f"{uni.display(p)} is in a crisis regime (confidence {r['regime_prob']:.0%})",
                )
            )
        if float(r.get("anomaly_pct", 0) or 0) > 98:
            alerts.append(
                (
                    ui.REGIME_COLORS["crisis"],
                    f"{uni.display(p)}: siren at percentile {float(r['anomaly_pct']):.0f} — today looks unlike any calm day",
                )
            )
        if float(r.get("change_risk_5d", 0) or 0) > 0.4:
            alerts.append(
                (
                    ui.REGIME_COLORS["chop"],
                    f"{uni.display(p)}: 5-day regime-change risk {float(r['change_risk_5d']):.0%}",
                )
            )
        if int(r.get("agreement", 0) or 0) == 3:
            alerts.append(
                (
                    ui.REGIME_COLORS["crisis"],
                    f"{uni.display(p)}: 3/3 voters agree — storm conditions",
                )
            )
    if alerts:
        st.markdown(
            "".join(
                f'<div class="fx-alert" style="border-color:{ui.alpha(c, 0.35)}"><span style="width:8px;height:8px;border-radius:50%;background:{c};display:inline-block"></span><span>{html.escape(t)}</span></div>'
                for c, t in alerts
            ),
            unsafe_allow_html=True,
        )

    # --------------------------------------------------------------------------------------
    # one compact weather card per market (the banner shows the selected one in full)
    # --------------------------------------------------------------------------------------
    st.markdown('<div class="fx-section">All markets</div>', unsafe_allow_html=True)
    if len(pairs) > 4:
        table_rows = []
        for p in pairs:
            gp = regimes_by_pair.get(p, pd.DataFrame())
            px_df = prices_by_pair.get(p, pd.DataFrame())
            if gp.empty or px_df.empty:
                continue
            latest = gp.iloc[-1]
            closes = px_df["close"].tail(20)
            px_fmt = "{:.4f}" if closes.iloc[-1] < 100 else "{:,.2f}"
            table_rows.append(
                {
                    "label": uni.display(p),
                    "regime": str(latest["regime"]),
                    "regime_prob": float(latest["regime_prob"]),
                    "days_in_regime": int(latest["days_in_regime"]),
                    "change_risk": float(latest.get("change_risk_5d", 0.0) or 0.0),
                    "risk_lo": latest.get("risk_lo") if pd.notna(latest.get("risk_lo")) else None,
                    "risk_hi": latest.get("risk_hi") if pd.notna(latest.get("risk_hi")) else None,
                    "agreement": (
                        int(latest["agreement"]) if pd.notna(latest.get("agreement")) else None
                    ),
                    "anomaly_pct": latest.get("anomaly_pct"),
                    "close": px_fmt.format(closes.iloc[-1]),
                    "closes": closes,
                }
            )
        ui.card(
            ui.market_table(table_rows)
            + '<div class="fx-dim" style="font-size:0.74rem;margin-top:8px">Pick a market in the header or sidebar to read it in full (banner above, detail on the Pairs page). Regimes describe conditions, never direction.</div>'
        )
    else:
        for col, p in ui.grid(pairs, per_row=3):
            gp = regimes_by_pair.get(p, pd.DataFrame())
            px_df = prices_by_pair.get(p, pd.DataFrame())
            if gp.empty or px_df.empty:
                with col:
                    ui.card(
                        f'<span style="font-weight:500">{uni.display(p)}</span><div class="fx-muted">no data as of this date</div>'
                    )
                continue
            latest = gp.iloc[-1]
            if p in api_latest:
                latest = pd.Series(
                    {
                        **latest.to_dict(),
                        **{k: v for k, v in api_latest[p].items() if k in latest.index},
                    }
                )
            color = ui.REGIME_COLORS[latest["regime"]]
            closes = px_df["close"].tail(20)
            px_fmt = "{:.4f}" if closes.iloc[-1] < 100 else "{:,.0f}"
            if time_machine:
                stats = narrate.build_stats(p, gp, None, px_df)
                narration_entry = {
                    "text": narrate.template_narrate(stats),
                    "generated_at": f"{as_of:%Y-%m-%d} (replay)",
                    "source": "template",
                }
            else:
                narration_entry = report.get(p)
            body = (
                f'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">'
                f'<span style="font-weight:500;font-size:1rem">{uni.display(p)}</span>{ui.regime_pill(latest["regime"], large=True)}</div>'
                f'<div class="fx-muted" style="font-size:0.8rem;margin-bottom:4px">{ui.REGIME_BLURB[latest["regime"]]}</div>'
                f"{ui.confidence_bar(latest['regime_prob'], color)}"
                f'<div class="fx-kv" style="margin-top:4px"><span>day <span class="fx-num">{int(latest["days_in_regime"])}</span> of this regime</span>'
                f'<span>close <span class="fx-num">{px_fmt.format(closes.iloc[-1])}</span></span></div>'
                f"{ui.sparkline_svg(closes, color)}"
                + (
                    ui.risk_gauge(
                        latest["change_risk_5d"],
                        None,
                        lo=latest.get("risk_lo"),
                        hi=latest.get("risk_hi"),
                        regime=str(latest["regime"]),
                    )
                    if "change_risk_5d" in latest and pd.notna(latest["change_risk_5d"])
                    else ""
                )
                + ui.consensus_meter(
                    latest.get("agreement"),
                    {k: latest.get(k) for k in ("vote_hmm", "vote_bocpd", "vote_vol")},
                    None,
                )
                + (
                    f'<div class="fx-kv" style="margin-top:6px"><span>siren</span><span class="fx-num" style="color:{ui.siren_color(float(latest["anomaly_pct"]))}">{float(latest["anomaly_pct"]):.0f}/100</span></div>'
                    if pd.notna(latest.get("anomaly_pct"))
                    else ""
                )
                + ui.narration(narration_entry, compact=True)
            )
            with col:
                ui.card(body)

    ui.footer(
        DISCLAIMER,
        "· Risk information, never direction forecasts. Details per market on the Pairs page; the record on Proof.",
    )


if __name__ in {"__main__", "__page__"}:
    _render_page()
