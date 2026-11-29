"""Advisor: market stability, regime durability, risk budgets and a grounded Q&A — never a direction."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

import perf  # noqa: E402
import ui  # noqa: E402
from fxradar import advisor, config  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402

ADVISOR_FEATURE_COLUMNS: tuple[str, ...] = (
    "date",
    "pair",
    "vol_20",
    "vol_60",
    "vol_ratio",
    "mom_20",
    "corr_20",
)


def _bundle_hmm_diag(models_dir: Path, pairs: tuple[str, ...]) -> dict[str, dict[str, float]]:
    """Read exact HMM self-transition diagonals from exported bundle JSONs (zero hmmlearn import)."""
    out: dict[str, dict[str, float]] = {}
    candidate_roots = [models_dir, config.ROOT / "models"]
    seen_dirs: set[Path] = set()
    for root in candidate_roots:
        if not root.exists():
            continue
        for bdir in sorted(root.glob("bundle_*")):
            resolved = bdir.resolve()
            if resolved in seen_dirs or not bdir.is_dir():
                continue
            seen_dirs.add(resolved)
            for p in pairs:
                hmm_path = bdir / f"hmm_{p}.json"
                if not hmm_path.exists():
                    continue
                spec = perf.load_json(hmm_path)
                names = spec.get("state_names") or []
                tmat = spec.get("transmat") or []
                if len(names) == len(tmat) and names:
                    out[p] = {str(names[i]): float(tmat[i][i]) for i in range(len(names))}
    return out


def _empirical_diag(regimes_df: pd.DataFrame, as_of: pd.Timestamp) -> dict[str, dict[str, float]]:
    """Causal empirical self-transition rates from regimes.parquet (dates <= as_of)."""
    out: dict[str, dict[str, float]] = {}
    sub = regimes_df[regimes_df["date"] <= as_of]
    if sub.empty:
        return out
    for p, g in sub.sort_values("date").groupby("pair"):
        same = g["regime"].eq(g["regime"].shift(1))
        out[str(p)] = {
            str(reg): float(same[g["regime"] == reg].mean())
            for reg in g["regime"].dropna().unique()
        }
    return out


def compute_transmat_diag(
    pairs: tuple[str, ...],
    models_dir: Path,
    advisor_doc: dict | None,
    regimes_df: pd.DataFrame,
    as_of: pd.Timestamp,
) -> dict[str, dict[str, float]]:
    """Resolve per-pair regime self-transition probabilities purely from artifacts (Rule 8, SURF-05).

    Precedence:
    1. Exported `models/bundle_*/hmm_<PAIR>.json` `transmat` diagonal (all 4 states, exact).
    2. Precomputed `data/<uni>/advisor.json` (`transmat_diag` or active regime `durability.self_prob`).
    3. Causal empirical self-transition rates from `regimes.parquet` (`date <= as_of`).
    """
    diag = _empirical_diag(regimes_df, as_of)
    if advisor_doc:
        for p, mapping in (advisor_doc.get("transmat_diag") or {}).items():
            if isinstance(mapping, dict):
                diag.setdefault(str(p), {}).update(
                    {str(k): float(v) for k, v in mapping.items() if v is not None}
                )
        for p, mkt in (advisor_doc.get("markets") or {}).items():
            reg = mkt.get("regime")
            sp = (mkt.get("durability") or {}).get("self_prob")
            if reg and sp is not None:
                diag.setdefault(str(p), {})[str(reg)] = float(sp)
    for p, bundle_map in _bundle_hmm_diag(models_dir, pairs).items():
        diag.setdefault(p, {}).update(bundle_map)
    return {p: diag[p] for p in pairs if p in diag}


def load_parquet(
    path: Path | str | perf.FileStamp,
    mtime: float | None = None,
    cols: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    return perf.load_parquet_projected(path, mtime, columns=cols)


def load_advisor_artifact(
    path: Path | str | perf.FileStamp,
    mtime: float | None = None,
) -> dict | None:
    doc = perf.load_json(path, mtime)
    return doc or None


@st.cache_data(show_spinner=False)
def _cached_snapshot(
    uni_name: str,
    reg_stamp: perf.FileStamp,
    feat_stamp: perf.FileStamp,
    px_stamp: perf.FileStamp,
    as_of: str,
    diag: dict,
) -> dict:
    from fxradar import universes

    r = perf.load_regimes(reg_stamp)
    f = perf.load_parquet_projected(feat_stamp, columns=ADVISOR_FEATURE_COLUMNS)
    p = perf.load_prices_close(px_stamp)
    return advisor.snapshot(
        r, f, p, transmat_diag=diag, as_of=pd.Timestamp(as_of), universe=universes.get(uni_name)
    )


def build_snapshot(
    uni_name: str,
    regimes_path: str,
    features_path: str,
    prices_path: str,
    mtime_r: float,
    mtime_f: float,
    mtime_p: float,
    as_of: str,
    diag: dict,
) -> dict:
    del mtime_r, mtime_f, mtime_p
    return _cached_snapshot(
        uni_name,
        perf.file_stamp(regimes_path),
        perf.file_stamp(features_path),
        perf.file_stamp(prices_path),
        as_of,
        diag,
    )


def _render_page() -> None:
    ui.sidebar(DISCLAIMER)
    uni_name, uni, dirs = ui.universe_selector()
    pairs = list(uni.pairs)
    data_dir = dirs["data"]
    regimes_path = data_dir / "regimes.parquet"
    features_path = data_dir / "features.parquet"
    prices_path = data_dir / "prices.parquet"
    advisor_path = data_dir / "advisor.json"

    if not (regimes_path.exists() and features_path.exists()):
        st.warning(
            f"No artifacts for {uni.label} yet — run `FXRADAR_UNIVERSE={uni_name} make pipeline`."
        )
        st.stop()

    reg_stamp = perf.file_stamp(regimes_path)
    regimes_all = perf.load_regimes(reg_stamp)
    _pair, as_of, time_machine, episode = ui.scenario_controls(uni, pairs, regimes_all)
    advisor_doc = load_advisor_artifact(advisor_path)
    as_of_str = str(as_of.date())

    if (
        not time_machine
        and advisor_doc is not None
        and advisor_doc.get("as_of") == as_of_str
        and set(advisor_doc.get("markets") or {}) == set(pairs)
    ):
        snap = advisor_doc
    else:
        diag = compute_transmat_diag(tuple(pairs), dirs["models"], advisor_doc, regimes_all, as_of)
        snap = _cached_snapshot(
            uni_name,
            reg_stamp,
            perf.file_stamp(features_path),
            perf.file_stamp(prices_path),
            as_of_str,
            diag,
        )
    markets = snap["markets"]

    # ---- header + KPI strip --------------------------------------------------------------------
    st.markdown(
        f'<div class="fx-header"><div><span class="fx-wordmark">Advisor</span>'
        f'<span class="fx-sub">{html.escape(uni.label)} · how stable, how durable, how much — never which way</span></div>'
        f'<div class="fx-right">as of <span class="fx-num">{html.escape(snap["as_of"])}</span></div></div>',
        unsafe_allow_html=True,
    )
    ui.mobile_bar(uni, pairs)
    if time_machine:
        label = episode if not episode.startswith("today") else f"viewing as of {snap['as_of']}"
        chop_border = ui.alpha(ui.REGIME_COLORS["chop"], 0.40)
        st.markdown(
            f'<div class="fx-card" style="border-color:{chop_border};padding:10px 16px;margin-bottom:12px">'
            f'<span style="color:{ui.REGIME_COLORS["chop"]};font-weight:500">Time machine — {html.escape(label)}.</span> '
            f'<span class="fx-muted">All numbers below were computable on {html.escape(snap["as_of"])}.</span></div>',
            unsafe_allow_html=True,
        )
    oc = ui.stability_color(snap["overall_stability"])
    n_stop = sum(1 for m in markets.values() if m["risk_budget"]["budget"] == 0)
    n_crisis = sum(1 for m in markets.values() if m["regime"] == "crisis")
    ui.kpi_strip(
        [
            ui.kpi(
                "overall stability",
                f'{snap["overall_stability"]:.0f}<span class="fx-muted" style="font-size:0.9rem">/100</span>',
                snap["overall_word"],
                oc,
            ),
            ui.kpi(
                "markets in crisis",
                str(n_crisis),
                "of " + str(len(markets)),
                ui.REGIME_COLORS["crisis"] if n_crisis else ui.TEXT,
            ),
            ui.kpi(
                "siren stops",
                str(n_stop),
                "markets where the budget is 0",
                ui.REGIME_COLORS["crisis"] if n_stop else ui.TEXT,
            ),
            ui.kpi(
                "avg risk budget",
                f'{100 * sum(m["risk_budget"]["budget"] for m in markets.values()) / max(len(markets), 1):.0f}%',
                "of your normal size",
                ui.TEXT,
            ),
        ]
    )

    # ---- what this is / is not -----------------------------------------------------------------
    st.markdown(
        '<div class="fx-card" style="padding:12px 16px"><span style="font-weight:500">What you get here.</span> '
        '<span class="fx-muted">A stability score (0–100) per market, how long regimes like today\'s usually last, and a <b>risk budget</b>: the share of your own normal position size the models justify right now — with the reasons. '
        "What you never get: a direction. No buy, no sell, no “this will go up”. The models describe conditions; sizing is where that is useful, and it is the only place we let them speak.</span></div>",
        unsafe_allow_html=True,
    )

    # ---- per-market cards ----------------------------------------------------------------------
    st.markdown(
        '<div class="fx-section">Markets — stability, durability, risk budget</div>',
        unsafe_allow_html=True,
    )
    cols = st.columns(max(len(markets), 1))
    for col, m in zip(cols, markets.values(), strict=False):
        color = ui.REGIME_COLORS[m["regime"]]
        rb = m["risk_budget"]
        d = m["durability"]
        reasons = "".join(f'<li style="margin:2px 0">{html.escape(r)}</li>' for r in rb["reasons"])
        budget_color = (
            ui.risk_color(1 - rb["budget"]) if rb["budget"] < 1 else ui.REGIME_COLORS["calm"]
        )
        body = (
            f'<div style="display:flex;justify-content:space-between;align-items:center"><span style="font-weight:500;font-size:1.05rem">{html.escape(m["label"])}</span>{ui.regime_pill(m["regime"])}</div>'
            f'<div style="display:flex;align-items:center;gap:14px;margin-top:6px">{ui.gauge_svg(m["stability"], 110, m["stability_word"])}'
            f'<div style="font-size:0.82rem"><div class="fx-muted">stability</div><div class="fx-num" style="font-size:1.1rem;color:{ui.stability_color(m["stability"])}">{m["stability"]:.0f}/100</div>'
            f'<div class="fx-muted" style="margin-top:6px">confidence {m["regime_prob"]:.0%} · change risk {m["change_risk_5d"]:.0%} · siren {m["anomaly_pct"]:.0f}</div></div></div>'
            f'<div class="fx-kv" style="margin-top:8px"><span>durability</span><span class="fx-num">day {d["days_in_regime"]}'
            + (f' of ~{d["typical_days"]:.0f} typical' if d.get("typical_days") else "")
            + "</span></div>"
            f'<div class="fx-kv" style="margin-top:10px"><span style="font-weight:500">risk budget</span><span class="fx-num" style="font-weight:500;color:{budget_color}">{rb["budget"]:.0%} of normal size</span></div>'
            f'<div class="fx-bar"><div style="width:{100 * rb["budget"]:.1f}%;background:{color}"></div></div>'
            f'<ul class="fx-muted" style="font-size:0.78rem;padding-left:16px;margin:6px 0 0 0">{reasons}</ul>'
            f'<div class="fx-kv" style="margin-top:8px"><span>allocation weight</span><span class="fx-num">{m.get("allocation_weight", 0):.0%}</span></div>'
        )
        with col:
            ui.card(body)

    # ---- calculator ----------------------------------------------------------------------------
    st.markdown(
        '<div class="fx-section">Turn the budget into a size — a calculator, not a recommendation</div>',
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1, 1, 2])
    with c1:
        capital = st.number_input(
            "your capital (any currency)", min_value=100.0, value=10_000.0, step=500.0
        )
    with c2:
        target_vol = st.number_input(
            "your normal annualised risk (vol target)",
            min_value=0.01,
            max_value=0.5,
            value=advisor.DEFAULT_TARGET_VOL,
            step=0.01,
            format="%.2f",
        )
    rows = []
    for m in markets.values():
        s = advisor.sizing(capital, target_vol, m["vol_20"], m["risk_budget"]["budget"])
        rows.append(
            {
                "market": m["label"],
                "realised vol": m["vol_20"] * 100,
                "risk budget %": m["risk_budget"]["budget"] * 100,
                "leverage": s["leverage"],
                "notional at full budget": advisor.sizing(capital, target_vol, m["vol_20"], 1.0)[
                    "notional"
                ],
                "notional now": s["notional"],
            }
        )
    tbl = pd.DataFrame(rows)
    with c3:
        ui.card(
            '<div class="fx-muted" style="font-size:0.8rem;margin-bottom:8px">notional = capital × (your vol target ÷ the market\'s realised vol) × risk budget, leverage capped at 2×. It answers “how much”, in either direction — the direction is yours.</div>'
            + ui.html_table(
                tbl,
                {
                    "realised vol": "{:.0f}%",
                    "risk budget %": "{:.0f}",
                    "leverage": "{:.2f}×",
                    "notional at full budget": "{:,.0f}",
                    "notional now": "{:,.0f}",
                },
            ),
            title="Sizing",
        )

    # ---- ask the radar -------------------------------------------------------------------------
    st.markdown('<div class="fx-section">Ask the radar</div>', unsafe_allow_html=True)
    q1, q2 = st.columns([3, 1])
    with q1:
        question = st.text_input(
            "Ask in plain words",
            placeholder="e.g. how stable is the market right now? how much should I risk in BTC/USD? what does chop mean?",
            key=f"q_{uni_name}",
        )
    with q2:
        st.markdown(
            '<div class="fx-muted" style="font-size:0.78rem;margin-top:30px">Answers come only from this page\'s numbers (a JSON snapshot); the assistant never uses news or its own market opinions and never gives a direction. Without an API key it answers from templates.</div>',
            unsafe_allow_html=True,
        )
    if question:
        text, source = advisor.answer(question, snap)
        badge_color = ui.REGIME_COLORS["trend"] if source == "llm" else ui.MUTED
        badge_bg = ui.alpha(badge_color, 0.13)
        badge_border = ui.alpha(badge_color, 0.33)
        ui.card(
            f'<div style="font-size:0.92rem;line-height:1.55">{html.escape(text)}</div>'
            f'<div class="fx-muted" style="font-size:0.72rem;margin-top:8px">'
            f'<span class="fx-pill" style="font-size:0.65rem;padding:2px 8px;color:{badge_color};background:{badge_bg};border:1px solid {badge_border}">'
            f'{"AI" if source == "llm" else "auto"}</span> &nbsp;grounded in the snapshot as of {html.escape(snap["as_of"])}</div>'
        )
    with st.expander("the snapshot the assistant sees (numbers only)"):
        st.code(
            json.dumps({k: v for k, v in snap.items() if k != "weights"}, indent=1, default=str)[
                :6000
            ],
            language="json",
        )

    ui.footer(
        DISCLAIMER, "· Risk budgets describe how much, never which way. Not investment advice."
    )


if __name__ in {"__main__", "__page__"}:
    _render_page()
