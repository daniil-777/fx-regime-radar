"""Pairs — one market in depth. Reads small artifacts only (CLAUDE.md rule 8); no models here.

Close with filtered regime bands (and the orb — the one ambient element), the weather card of the
selected pair, out-of-sample regime anatomy, the anomaly siren. Universe switch and the scenario
explorer ("as of" date) live in the sidebar; every number is filtered/causal, so replaying history is
legitimate and nothing after the chosen date is drawn.
"""

from __future__ import annotations

import html
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import orb  # noqa: E402
import perf  # noqa: E402
import ui  # noqa: E402
from fxradar import narrate  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402

REGIME_ORDER = ["calm", "trend", "chop", "crisis"]

load_regimes = perf.load_regimes
load_prices = perf.load_prices_close
load_json = perf.load_json
load_api_latest = perf.load_api_latest


@st.cache_data(show_spinner=False)
def _cached_regime_runs(
    reg_stamp: perf.FileStamp,
    pair: str,
) -> pd.DataFrame:
    by_pair = perf.load_regimes_by_pair(reg_stamp)
    g = by_pair.get(pair, pd.DataFrame())
    if g.empty:
        return pd.DataFrame(columns=["regime", "start", "end"])
    new_run = g["regime"].ne(g["regime"].shift(1)).cumsum()
    runs = g.groupby(new_run).agg(
        regime=("regime", "first"), start=("date", "first"), end=("date", "last")
    )
    runs["end"] = runs["start"].shift(-1).fillna(runs["end"])
    return runs.reset_index(drop=True)


def regime_runs(
    path_or_stamp: Path | str | perf.FileStamp,
    mtime: float | None = None,
    pair: str = "",
) -> pd.DataFrame:
    """Consecutive same-regime days merged into bands: regime, start, end."""
    if isinstance(mtime, str) and not pair:
        pair = mtime
        stamp = (
            perf.file_stamp(path_or_stamp)
            if not isinstance(path_or_stamp, tuple)
            else path_or_stamp
        )
    else:
        stamp = (
            perf.file_stamp(path_or_stamp)
            if not isinstance(path_or_stamp, tuple)
            else path_or_stamp
        )
    return _cached_regime_runs(stamp, pair)


@st.cache_data(show_spinner=False)
def _cached_anatomy(
    reg_stamp: perf.FileStamp,
    px_stamp: perf.FileStamp,
    pair: str,
    oos_start: str,
    ann_days: int,
) -> pd.DataFrame:
    """Out-of-sample regime anatomy for one pair (using pre-sorted per-pair dict lookup)."""
    r_pair = perf.load_regimes_by_pair(reg_stamp).get(pair, pd.DataFrame())
    p_pair = perf.load_prices_close_by_pair(px_stamp).get(pair, pd.DataFrame())
    if r_pair.empty or p_pair.empty:
        return pd.DataFrame(
            columns=[
                "regime",
                "days",
                "share %",
                "mean run (d)",
                "ann. vol %",
                "mean ret (bp)",
                "worst dd %",
            ]
        )
    g = r_pair.merge(p_pair, on=["date", "pair"]).sort_values("date", kind="mergesort")
    g["ret"] = np.log(g["close"] / g["close"].shift(1))
    g = g[g["date"] >= pd.Timestamp(oos_start)]
    new_run = g["regime"].ne(g["regime"].shift(1)).cumsum()
    run_len = g.groupby(new_run).agg(regime=("regime", "first"), length=("regime", "size"))
    rows = []
    for regime in REGIME_ORDER:
        rr = g.loc[g["regime"] == regime, "ret"].dropna()
        eq = np.exp(rr.cumsum())
        rows.append(
            {
                "regime": regime,
                "days": int(len(rr)),
                "share %": 100 * len(rr) / max(len(g), 1),
                "mean run (d)": (
                    float(run_len.loc[run_len["regime"] == regime, "length"].mean())
                    if len(rr)
                    else np.nan
                ),
                "ann. vol %": (
                    float(rr.std(ddof=1) * np.sqrt(ann_days) * 100) if len(rr) > 1 else np.nan
                ),
                "mean ret (bp)": float(rr.mean() * 1e4) if len(rr) else np.nan,
                "worst dd %": float((eq / eq.cummax() - 1).min() * 100) if len(rr) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def anatomy(
    path_r: Path | str | perf.FileStamp,
    mtime_r: float,
    path_p: Path | str | perf.FileStamp,
    mtime_p: float,
    pair: str,
    oos_start: str,
    ann_days: int,
) -> pd.DataFrame:
    del mtime_r, mtime_p
    reg_stamp = path_r if isinstance(path_r, tuple) else perf.file_stamp(path_r)
    px_stamp = path_p if isinstance(path_p, tuple) else perf.file_stamp(path_p)
    return _cached_anatomy(reg_stamp, px_stamp, pair, oos_start, ann_days)


def _render_page() -> None:
    ui.sidebar(DISCLAIMER)
    uni_name, uni, dirs = ui.universe_selector()
    pairs = list(uni.pairs)
    data_dir = dirs["data"]
    prices_path, regimes_path = data_dir / "prices.parquet", data_dir / "regimes.parquet"
    report_path, status_path = data_dir / "report.json", data_dir / "pipeline_status.json"
    oos_start = pd.Timestamp(uni.val_start)
    api_url = os.environ.get("FXRADAR_API_URL", "").rstrip("/")

    if not (regimes_path.exists() and prices_path.exists()):
        st.warning(
            f"No artifacts for the {uni.label} universe yet — run `FXRADAR_UNIVERSE={uni_name} make pipeline`."
        )
        st.stop()

    reg_stamp = perf.file_stamp(regimes_path)
    px_stamp = perf.file_stamp(prices_path)
    regimes_all = load_regimes(reg_stamp)
    regimes_by_pair_all = perf.load_regimes_by_pair(reg_stamp)
    prices_by_pair_all = perf.load_prices_close_by_pair(px_stamp)
    status = load_json(status_path)
    drift_status = load_json(data_dir / "status.json")
    report = load_json(report_path)

    # ---- scenario explorer (shared with the Advisor page) ----------------------------------------
    pair, as_of, time_machine, _episode = ui.scenario_controls(uni, pairs, regimes_all)
    regimes_by_pair = {p: perf.slice_as_of(regimes_by_pair_all.get(p), as_of) for p in pairs}
    prices_by_pair = {p: perf.slice_as_of(prices_by_pair_all.get(p), as_of) for p in pairs}
    api_latest = load_api_latest(api_url, pairs) if not time_machine else {}
    non_empty_dates = [df["date"].iloc[-1] for df in regimes_by_pair.values() if not df.empty]
    data_through = max(non_empty_dates) if non_empty_dates else as_of

    # --------------------------------------------------------------------------------------
    # header + trust strip
    # --------------------------------------------------------------------------------------
    updated = status.get("last_run_utc", "")
    right = f'data through <span class="fx-num">{data_through:%Y-%m-%d}</span>'
    if updated and not time_machine:
        right += f' · updated <span class="fx-num">{html.escape(updated[:16].replace("T", " "))} UTC</span>'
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
        f'<div class="fx-header"><div><span class="fx-wordmark">Pairs</span>'
        f'<span class="fx-sub">{html.escape(uni.display(pair))} in depth · {html.escape(uni.label)}</span></div>'
        f'<div class="fx-right">{right}</div></div>',
        unsafe_allow_html=True,
    )
    ui.trust_strip(data_dir)
    ui.mobile_bar(uni, pairs)
    if time_machine:
        st.markdown(
            f'<div class="fx-card" style="border-color:{ui.alpha(ui.REGIME_COLORS["chop"], 0.4)};padding:10px 16px;margin-bottom:12px">'
            f'<span style="color:{ui.REGIME_COLORS["chop"]};font-weight:500">Time machine — viewing as of {as_of:%Y-%m-%d}.</span> '
            '<span class="fx-muted">Everything on this page was computable on that day: regimes are filtered (no hindsight), change risk and the siren use only rows up to it, and nothing after the date is drawn. '
            "Narration is the deterministic template. Choose “today” in the sidebar to return.</span></div>",
            unsafe_allow_html=True,
        )

    # --------------------------------------------------------------------------------------
    # the selected pair's weather card (full detail) — O(1) per-pair lookup
    # --------------------------------------------------------------------------------------
    gp = regimes_by_pair.get(pair, pd.DataFrame())
    g = prices_by_pair.get(pair, pd.DataFrame())
    if gp.empty or g.empty:
        ui.state(
            "No data for this pair as of this date.",
            "The artifacts start later than the chosen day.",
            "Move the as-of date forward in the sidebar.",
        )
        st.stop()
    latest = gp.iloc[-1]
    if pair in api_latest:
        latest = pd.Series(
            {**latest.to_dict(), **{k: v for k, v in api_latest[pair].items() if k in latest.index}}
        )
    color = ui.REGIME_COLORS[latest["regime"]]
    closes = g["close"].tail(20)
    px_fmt = "{:.4f}" if closes.iloc[-1] < 100 else "{:,.0f}"
    if time_machine:
        stats = narrate.build_stats(pair, gp, None, g)
        narration_entry = {
            "text": narrate.template_narrate(stats),
            "generated_at": f"{as_of:%Y-%m-%d} (replay)",
            "source": "template",
        }
    else:
        narration_entry = report.get(pair)
    card_left, card_right = st.columns([3, 2])
    with card_left:
        ui.card(
            f'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">'
            f'<span style="font-weight:500;font-size:1.05rem">{uni.display(pair)}</span>{ui.regime_pill(latest["regime"], large=True)}</div>'
            f'<div class="fx-muted" style="font-size:0.82rem;margin-bottom:6px">{ui.REGIME_BLURB[latest["regime"]]}</div>'
            f"{ui.confidence_bar(latest['regime_prob'], color)}"
            f'<div class="fx-kv" style="margin-top:6px"><span>day <span class="fx-num">{int(latest["days_in_regime"])}</span> of this regime</span>'
            f'<span>last close <span class="fx-num">{px_fmt.format(closes.iloc[-1])}</span></span></div>'
            f"{ui.sparkline_svg(closes, color)}"
            f'<div class="fx-kv"><span>20-day close</span><span class="fx-num">{(closes.iloc[-1] / closes.iloc[0] - 1) * 100:+.2f}%</span></div>'
            + (
                ui.risk_gauge(
                    latest["change_risk_5d"],
                    list(latest["top_drivers"]),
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
                latest.get("consensus_text"),
            )
        )
    with card_right:
        ui.card(
            ui.narration(narration_entry)
            or '<div class="fx-muted">No narration for this pair yet.</div>',
            title="what the numbers say",
        )

    # --------------------------------------------------------------------------------------
    # main panel: close with regime bands (cut at as_of)
    # --------------------------------------------------------------------------------------
    runs = _cached_regime_runs(reg_stamp, pair)
    runs = runs[runs["start"] <= as_of].copy()
    runs["end"] = runs["end"].clip(upper=as_of)
    legend = " ".join(ui.regime_pill(r) for r in REGIME_ORDER)
    sel_g = gp
    sel = latest
    orb_col, title_col = st.columns([1, 5], vertical_alignment="center")
    with orb_col, st.container(key="fx_orb"):
        orb.render(
            str(sel["regime"]),
            float(sel.get("change_risk_5d", 0.0) or 0.0),
            float(sel.get("anomaly_pct", 0.0) or 0.0),
            size=150,
            pair=pair,
        )
    with title_col:
        st.markdown(
            f'<div style="display:flex;justify-content:space-between;align-items:center;margin:0 0 -4px 2px">'
            f'<span style="font-weight:500">{uni.display(pair)} — close with filtered regime bands{" · as of " + as_of.strftime("%Y-%m-%d") if time_machine else ""}</span><span>{legend}</span></div>',
            unsafe_allow_html=True,
        )
    markers = load_json(data_dir / "event_markers.json")
    fig = go.Figure()
    for etype, symbol in (
        ("SNB", "diamond"),
        ("ECB", "circle"),
        ("FOMC", "square"),
        ("BOE", "triangle-up"),
    ):
        dates = [pd.Timestamp(d) for d in (markers.get(etype) or [])]
        dates = [d for d in dates if len(g) and g["date"].min() <= d <= as_of]
        if dates:
            fig.add_trace(
                go.Scatter(
                    x=dates,
                    y=[0.05] * len(dates),
                    yaxis="y2",
                    mode="markers",
                    name=etype,
                    marker=dict(symbol=symbol, size=6, color=ui.DIM),
                    hovertemplate=f"{etype} decision · %{{x|%Y-%m-%d}}<extra></extra>",
                    showlegend=False,
                )
            )
    fig.add_trace(
        go.Scatter(
            x=g["date"],
            y=g["close"],
            mode="lines",
            name="close",
            line=dict(color=ui.TEXT, width=1.1),
            hovertemplate="%{x|%Y-%m-%d}<br>%{y}<extra></extra>",
        )
    )
    shapes = ui.regime_bands(runs)
    if len(g) and g["date"].min() < oos_start <= as_of:
        shapes.append(
            dict(
                type="line",
                xref="x",
                yref="paper",
                x0=oos_start,
                x1=oos_start,
                y0=0,
                y1=1,
                line=dict(color=ui.MUTED, width=1, dash="dash"),
            )
        )
    annotations = (
        [
            dict(
                x=oos_start,
                y=1.02,
                xref="x",
                yref="paper",
                text="out-of-sample →",
                showarrow=False,
                font=dict(color=ui.MUTED, size=11),
                xanchor="left",
            )
        ]
        if len(g) and g["date"].min() < oos_start <= as_of
        else []
    )
    if time_machine:
        shapes.append(
            dict(
                type="line",
                xref="x",
                yref="paper",
                x0=as_of,
                x1=as_of,
                y0=0,
                y1=1,
                line=dict(color=ui.REGIME_COLORS["chop"], width=1.5),
            )
        )
        annotations.append(
            dict(
                x=as_of,
                y=1.02,
                xref="x",
                yref="paper",
                text="as of",
                showarrow=False,
                font=dict(color=ui.REGIME_COLORS["chop"], size=11),
                xanchor="right",
            )
        )
    fig.update_layout(
        template=ui.PLOTLY_TEMPLATE,
        shapes=shapes,
        height=430,
        margin=dict(l=40, r=20, t=30, b=40),
        annotations=annotations,
        xaxis=dict(
            rangeselector=dict(
                buttons=[
                    dict(count=1, label="1y", step="year", stepmode="backward"),
                    dict(count=3, label="3y", step="year", stepmode="backward"),
                    dict(step="all", label="max"),
                ],
                bgcolor=ui.SURFACE,
                activecolor=ui.BORDER,
                bordercolor=ui.BORDER,
                font=dict(color=ui.TEXT, family=ui.FONT_UI),
            ),
        ),
        yaxis=dict(
            fixedrange=False,
            type="log" if uni.name == "crypto" else "linear",
            dtick="D2" if uni.name == "crypto" else None,
            tickformat=",.5~g",
        ),
        yaxis2=dict(overlaying="y", range=[0, 1], visible=False, fixedrange=True),
        xaxis_range=[g["date"].min(), as_of] if len(g) else None,
        showlegend=False,
    )
    if markers:
        st.markdown(
            '<div class="fx-dim" style="font-size:0.72rem;margin:-8px 0 8px 2px">baseline markers = scheduled central-bank decisions (◆ SNB · ● ECB · ■ FOMC · ▲ BoE), known in advance — surprises have no marker</div>',
            unsafe_allow_html=True,
        )
    replay_on = st.toggle(
        "Replay the last year",
        key=f"replay_{pair}",
        help="Press ▶ to watch the last ~250 trading days draw themselves, day by day, exactly as "
        "they were published — motion here is interaction, never decoration. Everything drawn is "
        "filtered/causal, so the replay is honest by construction.",
    )
    if replay_on and len(g) >= 40:
        rg = (
            g.tail(250)
            .merge(sel_g[["date", "regime"]], on="date", how="left")
            .reset_index(drop=True)
        )
        rg["regime"] = rg["regime"].ffill().fillna("calm")
        rruns = runs[runs["end"] >= rg["date"].iloc[0]].copy()
        rruns["start"] = rruns["start"].clip(lower=rg["date"].iloc[0])
        step_idx = list(range(2, len(rg), 2))
        if step_idx[-1] != len(rg) - 1:
            step_idx.append(len(rg) - 1)

        def _slice(k: int) -> list:
            head = rg.iloc[: k + 1]
            return [
                go.Scatter(
                    x=head["date"],
                    y=head["close"],
                    mode="lines",
                    line=dict(color=ui.TEXT, width=1.1),
                    hovertemplate="%{x|%Y-%m-%d}<br>%{y}<extra></extra>",
                ),
                go.Scatter(
                    x=[head["date"].iloc[-1]],
                    y=[head["close"].iloc[-1]],
                    mode="markers",
                    marker=dict(size=7, color=ui.REGIME_COLORS[str(rg["regime"].iloc[k])]),
                    hoverinfo="skip",
                ),
            ]

        rfig = go.Figure(data=_slice(step_idx[0]))
        rfig.frames = [
            go.Frame(data=_slice(k), name=f"{rg['date'].iloc[k]:%Y-%m-%d}") for k in step_idx
        ]
        pad = (rg["close"].max() - rg["close"].min()) * 0.06
        rfig.update_layout(
            template=ui.PLOTLY_TEMPLATE,
            shapes=ui.regime_bands(rruns),
            height=430,
            margin=dict(l=40, r=20, t=30, b=40),
            xaxis_range=[rg["date"].iloc[0], rg["date"].iloc[-1]],
            yaxis=dict(
                range=[rg["close"].min() - pad, rg["close"].max() + pad], tickformat=",.5~g"
            ),
            showlegend=False,
            updatemenus=[
                dict(
                    type="buttons",
                    direction="left",
                    x=0.0,
                    y=1.12,
                    bgcolor=ui.SURFACE,
                    bordercolor=ui.BORDER,
                    font=dict(color=ui.TEXT),
                    buttons=[
                        dict(
                            label="▶ play",
                            method="animate",
                            args=[
                                None,
                                dict(
                                    frame=dict(duration=45, redraw=False),
                                    transition=dict(duration=0),
                                    fromcurrent=True,
                                ),
                            ],
                        ),
                        dict(
                            label="❚❚",
                            method="animate",
                            args=[
                                [None],
                                dict(frame=dict(duration=0, redraw=False), mode="immediate"),
                            ],
                        ),
                    ],
                )
            ],
        )
        st.plotly_chart(rfig, width="stretch", config={"displayModeBar": False})
        st.markdown(
            '<div class="fx-dim" style="font-size:0.72rem;margin:-8px 0 8px 2px">replaying the published record, two trading days per frame; the moving point wears the regime of its day</div>',
            unsafe_allow_html=True,
        )
    else:
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # --------------------------------------------------------------------------------------
    # regime anatomy (out of sample, full history)
    # --------------------------------------------------------------------------------------
    an = _cached_anatomy(reg_stamp, px_stamp, pair, uni.val_start, uni.trading_days)
    an_html = ui.html_table(
        an,
        {
            "share %": "{:.1f}",
            "mean run (d)": "{:.0f}",
            "ann. vol %": "{:.1f}",
            "mean ret (bp)": "{:+.1f}",
            "worst dd %": "{:.1f}",
        },
    )
    for rname in REGIME_ORDER:
        an_html = an_html.replace(f"<td>{rname}</td>", f"<td>{ui.regime_pill(rname)}</td>")
    ui.card(
        f'<div class="fx-muted" style="font-size:0.82rem;margin-bottom:8px">Out-of-sample since {html.escape(uni.val_start)} (full history, not the as-of view) — how each label has behaved once the model could no longer see the data. Regimes describe conditions, not direction.</div>{an_html}',
        title=f"Regime anatomy — {uni.display(pair)}",
    )

    # --------------------------------------------------------------------------------------
    # anomaly siren — O(1) per-pair lookup
    # --------------------------------------------------------------------------------------
    if "anomaly_pct" in gp.columns:
        st.markdown(
            '<div style="font-weight:500;margin:6px 0 8px 2px">Anomaly siren — how unlike a calm day is today?</div>',
            unsafe_allow_html=True,
        )
        scols = st.columns(len(pairs))
        for col, p in zip(scols, pairs, strict=True):
            gs = regimes_by_pair.get(p, pd.DataFrame())
            if gs.empty:
                continue
            latest_s = gs.iloc[-1]
            two_years_cut = gs["date"].iloc[-1] - pd.DateOffset(years=2)
            cut_idx = int(gs["date"].searchsorted(two_years_cut, side="left"))
            two_years = gs.iloc[cut_idx:]
            body = ui.siren_dial(latest_s["anomaly_pct"], uni.display(p)) + ui.sparkline_svg(
                two_years["anomaly_pct"],
                ui.siren_color(latest_s["anomaly_pct"]),
                width=300,
                height=40,
            )
            body += (
                '<div class="fx-kv"><span>2-year anomaly percentile</span><span class="fx-num">'
                + f'{two_years["anomaly_pct"].iloc[-1]:.0f}'
                + "</span></div>"
            )
            with col:
                ui.card(body)
        loud = gp.nlargest(8, "anomaly_score")[
            ["date", "regime", "anomaly_score", "anomaly_pct"]
        ].copy()
        loud["date"] = loud["date"].dt.strftime("%Y-%m-%d")
        loud = loud.rename(columns={"anomaly_score": "score", "anomaly_pct": "percentile"})
        ui.card(
            '<div class="fx-muted" style="font-size:0.82rem;margin-bottom:8px">The days the autoencoder found hardest to reconstruct — history the model never learnt as "normal". Detection only: nothing here predicts.</div>'
            + ui.html_table(loud, {"score": "{:.2f}", "percentile": "{:.1f}"}),
            title=f"Loudest days in history — {uni.display(pair)}"
            + (f" (up to {as_of:%Y-%m-%d})" if time_machine else ""),
        )

    ui.footer(DISCLAIMER, "· Regimes are filtered (causal) HMM states; see Methodology.")


if __name__ in {"__main__", "__page__"}:
    _render_page()
