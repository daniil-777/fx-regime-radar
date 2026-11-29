"""Centralized, mtime-keyed artifact & derived-compute cache for all Streamlit views.

Why this module lives outside `app/views/`:
- In Streamlit `st.navigation`, page scripts re-execute on every page switch; keeping the
  `@st.cache_resource` / `@st.cache_data` functions in an imported module means every view shares
  one in-process cache instead of re-reading `regimes.parquet`, `prices.parquet`, `features.parquet`
  and JSON artifacts per page.
- Large read-only Parquet DataFrames use `@st.cache_resource` (bounded, keyed by `(path, mtime,
  columns)`) so reruns skip pickle round-trips (which otherwise cost ~175 ms per call on
  `regimes.parquet` because of its list-valued `top_drivers` column) and avoid duplicating memory
  across sessions. Callers MUST treat returned Parquet DataFrames as read-only (slice or `.copy()`
  before mutating).
- Small JSON/text/bytes/CSV/YAML artifacts and derived summaries use `@st.cache_data(ttl=None,
  show_spinner=False)` keyed explicitly by `(path, mtime, ...)` so cross-universe caches never
  collide and daily artifact refreshes invalidate automatically.
- Heavy libraries (`hmmlearn`, `sklearn`, `scipy`, `fxradar.viz3d`) are imported lazily inside the
  cached helpers that need them so lightweight views never pay multi-second import costs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

REGIME_ORDER: tuple[str, ...] = ("calm", "trend", "chop", "crisis")
REGIME_CODE: dict[str, int] = {r: i for i, r in enumerate(REGIME_ORDER)}

# Columns in regimes.parquet that no dashboard view reads; skipping list-object columns cuts load time.
_REGIMES_SKIP_COLS: frozenset[str] = frozenset({"top_drivers_ch"})


def mtime(path: Path | str) -> float:
    """Return file/directory mtime, or -1.0 when the path does not exist."""
    p = Path(path)
    return os.path.getmtime(p) if p.exists() else -1.0


def dir_latest_mtime(directory: Path | str, pattern: str = "????-??-??.md") -> tuple[str, float]:
    """Return `(newest_filename, mtime)` matching `pattern` inside `directory`, or `("", -1.0)`."""
    d = Path(directory)
    if not d.exists():
        return "", -1.0
    files = sorted(d.glob(pattern))
    if not files:
        return "", -1.0
    newest = files[-1]
    return newest.name, os.path.getmtime(newest)


# --------------------------------------------------------------------------------------
# Shared read-only Parquet loaders (zero-copy across reruns & page switches)
# --------------------------------------------------------------------------------------
@st.cache_resource(ttl=None, show_spinner=False, max_entries=24)
def load_regimes(path: str, mtime_val: float) -> pd.DataFrame:
    """Read `regimes.parquet` once per `(path, mtime)` using column projection, sorted by pair/date.

    Read-only shared DataFrame: callers must filter or `.copy()` rather than mutating in place.
    """
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return pd.DataFrame()
    import pyarrow.parquet as pq

    cols = [c for c in pq.read_schema(p).names if c not in _REGIMES_SKIP_COLS]
    df = pd.read_parquet(p, columns=cols)
    if "pair" in df.columns and "date" in df.columns:
        df = df.sort_values(["pair", "date"], kind="mergesort").reset_index(drop=True)
    return df


@st.cache_resource(ttl=None, show_spinner=False, max_entries=24)
def load_prices(
    path: str,
    mtime_val: float,
    columns: tuple[str, ...] = ("date", "pair", "close"),
) -> pd.DataFrame:
    """Read `prices.parquet` with Parquet column projection, sorted by pair/date.

    Read-only shared DataFrame: callers must filter or `.copy()` rather than mutating in place.
    """
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=list(columns))
    df = pd.read_parquet(p, columns=list(columns))
    if "pair" in df.columns and "date" in df.columns:
        df = df.sort_values(["pair", "date"], kind="mergesort").reset_index(drop=True)
    return df


@st.cache_resource(ttl=None, show_spinner=False, max_entries=24)
def load_features(
    path: str,
    mtime_val: float,
    columns: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    """Read `features.parquet` with optional column projection. Read-only shared DataFrame."""
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_parquet(p, columns=list(columns) if columns else None)
    if "pair" in df.columns and "date" in df.columns:
        df = df.sort_values(["pair", "date"], kind="mergesort").reset_index(drop=True)
    return df


@st.cache_resource(ttl=None, show_spinner=False, max_entries=24)
def load_parquet(
    path: str,
    mtime_val: float,
    columns: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    """Generic column-projected Parquet loader for `ledger`, `model_lab`, etc. Read-only shared."""
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return pd.DataFrame()
    return pd.read_parquet(p, columns=list(columns) if columns else None)


# --------------------------------------------------------------------------------------
# Small artifact loaders (JSON, text, bytes, CSV, YAML, optional Rust API)
# --------------------------------------------------------------------------------------
@st.cache_data(ttl=None, show_spinner=False, max_entries=128)
def load_json(path: str, mtime_val: float) -> Any:
    """Read a JSON artifact keyed by `(path, mtime)`; returns `{}` when missing."""
    _ = mtime_val
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else {}


@st.cache_data(ttl=None, show_spinner=False, max_entries=64)
def load_text(path: str, mtime_val: float) -> str:
    """Read a UTF-8 text/markdown artifact keyed by `(path, mtime)`; returns `""` when missing."""
    _ = mtime_val
    p = Path(path)
    return p.read_text() if p.exists() else ""


@st.cache_data(ttl=None, show_spinner=False, max_entries=16)
def load_bytes(path: str, mtime_val: float) -> bytes:
    """Read raw file bytes keyed by `(path, mtime)` (e.g. for ledger download buttons)."""
    _ = mtime_val
    p = Path(path)
    return p.read_bytes() if p.exists() else b""


@st.cache_data(ttl=None, show_spinner=False, max_entries=16)
def load_events(path: str, mtime_val: float) -> pd.DataFrame:
    """Read the scheduled macro-event calendar (`events.csv`) with parsed timestamps."""
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=["date", "type", "source"])
    ev = pd.read_csv(p)
    ev["date"] = pd.to_datetime(ev["date"])
    return ev.sort_values("date").reset_index(drop=True)


@st.cache_data(ttl=None, show_spinner=False, max_entries=8)
def load_storms_yaml(path: str, mtime_val: float) -> list[dict]:
    """Read verified Arcade storm gallery entries once per `(path, mtime)`."""
    _ = mtime_val
    p = Path(path)
    if not p.exists():
        return []
    from fxradar import arcade

    return arcade.load_storms(p)


@st.cache_data(ttl=60, show_spinner=False, max_entries=16)
def load_api_latest(api_url: str, pairs: tuple[str, ...]) -> dict:
    """Newest row per pair from the Rust scoring service if configured; `{}` on any error."""
    base = api_url.rstrip("/")
    if not base:
        return {}
    import urllib.request

    out: dict = {}
    for p in pairs:
        try:
            with urllib.request.urlopen(f"{base}/api/regimes/{p}", timeout=1.5) as r:
                out[p] = json.loads(r.read())
        except Exception:  # noqa: BLE001 — any failure falls back to committed artifacts
            return {}
    return out


# --------------------------------------------------------------------------------------
# Derived analytics & model-artifact caches shared across views
# --------------------------------------------------------------------------------------
@st.cache_data(ttl=None, show_spinner=False, max_entries=64)
def load_regime_runs(path: str, mtime_val: float, pair: str) -> pd.DataFrame:
    """Consecutive same-regime days merged into `(regime, start, end)` bands for one pair."""
    r = load_regimes(path, mtime_val)
    g = r[r["pair"] == pair].reset_index(drop=True)
    if g.empty:
        return pd.DataFrame(columns=["regime", "start", "end"])
    new_run = g["regime"].ne(g["regime"].shift(1)).cumsum()
    runs = g.groupby(new_run).agg(
        regime=("regime", "first"), start=("date", "first"), end=("date", "last")
    )
    runs["end"] = runs["start"].shift(-1).fillna(runs["end"])
    return runs.reset_index(drop=True)


@st.cache_data(ttl=None, show_spinner=False, max_entries=64)
def load_anatomy(
    path_r: str,
    mtime_r: float,
    path_p: str,
    mtime_p: float,
    pair: str,
    oos_start: str,
    ann_days: int,
) -> pd.DataFrame:
    """Out-of-sample regime anatomy for one pair (same definitions as the validation report)."""
    r = load_regimes(path_r, mtime_r)
    p = load_prices(path_p, mtime_p)
    g = (
        r[r["pair"] == pair][["date", "pair", "regime"]]
        .merge(p[p["pair"] == pair], on=["date", "pair"])
        .sort_values("date")
    )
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


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_storm_closes(path: str, mtime_val: float, pair: str, start: str, end: str) -> pd.DataFrame:
    """Slice one storm's close prices from the shared cached `prices.parquet`."""
    px = load_prices(path, mtime_val)
    sub = px[(px["pair"] == pair) & (px["date"] >= start) & (px["date"] <= end)]
    return sub.reset_index(drop=True)


@st.cache_data(ttl=None, show_spinner=False, max_entries=16)
def load_hmm_diag(models_dir: str, pairs: tuple[str, ...], mtime_val: float) -> dict:
    """Self-transition probability per regime from the saved HMM models (for Advisor durability).

    Fast path: reads `transmat` directly from the exported JSON bundle when it matches the
    manifest's HMM version (sub-millisecond, avoids importing hmmlearn/sklearn/scipy).
    Fallback: lazily imports `fxradar.hmm_model` for universes without JSON bundles.
    """
    _ = mtime_val
    mdir = Path(models_dir)
    manifest_path = mdir / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text())
            hmm_ver = (manifest.get("hmm") or {}).get("version")
            bundle_rel = (manifest.get("bundle") or {}).get("path")
            bundle_dir = (
                (mdir.parent / bundle_rel)
                if bundle_rel
                else next(iter(sorted(mdir.glob("bundle_v*"), reverse=True)), None)
            )
            if bundle_dir and bundle_dir.is_dir():
                fast: dict[str, dict[str, float]] = {}
                for p in pairs:
                    jp = bundle_dir / f"hmm_{p}.json"
                    if not jp.exists():
                        fast = {}
                        break
                    doc = json.loads(jp.read_text())
                    if hmm_ver and doc.get("version") != hmm_ver:
                        fast = {}
                        break
                    names = doc.get("state_names") or []
                    mat = doc.get("transmat") or []
                    if len(names) != len(mat) or not names:
                        fast = {}
                        break
                    fast[p] = {str(names[i]): float(mat[i][i]) for i in range(len(names))}
                if len(fast) == len(pairs):
                    return fast
        except Exception:  # noqa: BLE001 — fall through to joblib loader
            pass
    try:
        from fxradar import hmm_model as hm

        bundles = hm.load_bundles(pairs=list(pairs), models_dir=mdir)
        return {
            p: {b.mapping[i]: float(b.model.transmat_[i, i]) for i in range(hm.N_STATES)}
            for p, b in bundles.items()
        }
    except Exception:  # noqa: BLE001 — durability is optional display context
        return {}


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_advisor_snapshot(
    uni_name: str,
    path_r: str,
    mtime_r: float,
    path_f: str,
    mtime_f: float,
    path_p: str,
    mtime_p: float,
    as_of_iso: str,
    diag: dict,
) -> dict:
    """Build the Advisor JSON snapshot using the shared cached Parquet tables."""
    from fxradar import advisor, universes

    r = load_regimes(path_r, mtime_r)
    f = load_features(path_f, mtime_f)
    p = load_prices(path_p, mtime_p)
    return advisor.snapshot(
        r,
        f,
        p,
        transmat_diag=diag,
        as_of=pd.Timestamp(as_of_iso),
        universe=universes.get(uni_name),
    )


@st.cache_resource(ttl=None, show_spinner=False, max_entries=16)
def load_space(path_r: str, mtime_r: float, path_f: str, mtime_f: float) -> pd.DataFrame:
    """`features` inner-joined to `regimes` with only the columns Regime Space draws. Read-only."""
    r = load_regimes(path_r, mtime_r)
    keep_f = ("date", "pair", "vol_20", "mom_20", "corr_20", "vol_ratio")
    f = load_features(path_f, mtime_f, keep_f)
    keep_r = ["date", "pair", "regime", "regime_prob", "hmm_entropy", "days_in_regime"]
    if "change_risk_5d" in r.columns:
        keep_r.append("change_risk_5d")
    df = f.merge(r[keep_r], on=["date", "pair"], how="inner")
    df = df.dropna(subset=["vol_20", "mom_20"]).sort_values(["pair", "date"], kind="mergesort")
    df["vol_pct"] = df["vol_20"] * 100.0
    df["mom_pct"] = df["mom_20"] * 100.0
    return df.reset_index(drop=True)


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_landscape(
    path_r: str,
    mtime_r: float,
    path_f: str,
    mtime_f: float,
    pair: str,
    as_of_iso: str,
    lookback: str,
    zcol: str,
    nx: int = 48,
    ny: int = 40,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Smoothed 2-D regime density terrain keyed by scalar slice params (no array hashing)."""
    space_all = load_space(path_r, mtime_r, path_f, mtime_f)
    as_of = pd.Timestamp(as_of_iso)
    g = space_all[(space_all["pair"] == pair) & (space_all["date"] <= as_of)]
    if zcol in g.columns:
        g = g.dropna(subset=[zcol])
    if lookback != "all":
        yrs = int(lookback[:-1])
        g = g[g["date"] >= as_of - pd.DateOffset(years=yrs)]

    vol_pct = g["vol_pct"].to_numpy()
    mom_pct = g["mom_pct"].to_numpy()
    regime_idx = g["regime"].map(REGIME_CODE).to_numpy()

    lx = np.log10(np.clip(vol_pct, 0.5, None))
    xe = np.linspace(lx.min() - 0.02, lx.max() + 0.02, nx + 1)
    ye = np.linspace(mom_pct.min() - 0.2, mom_pct.max() + 0.2, ny + 1)
    k = np.array([1, 4, 6, 4, 1], dtype=float)
    k = np.outer(k, k)
    k /= k.sum()

    def smooth(h: np.ndarray) -> np.ndarray:
        p = np.pad(h, 2, mode="edge")
        out = np.zeros_like(h)
        for i in range(5):
            for j in range(5):
                out += k[i, j] * p[i : i + h.shape[0], j : j + h.shape[1]]
        return out

    per = []
    for i in range(len(REGIME_ORDER)):
        m = regime_idx == i
        h, _, _ = np.histogram2d(lx[m], mom_pct[m], bins=[xe, ye])
        per.append(smooth(h))
    per_arr = np.stack(per)
    total = per_arr.sum(axis=0)
    dom = per_arr.argmax(axis=0).astype(float)
    empty = total < 0.35
    if empty.any() and (~empty).any():
        from scipy import ndimage

        _, (ix, iy) = ndimage.distance_transform_edt(empty, return_indices=True)
        dom = dom[ix, iy]
    z = np.log1p(total)
    z[empty] = np.nan
    return xe, ye, z.T, dom.T


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_model_lab_runs(
    path: str, mtime_val: float, model: str, pair: str
) -> tuple[pd.DataFrame, bool]:
    """Regime runs for one `(model, pair)` in Model Lab, downsampling flickery lenses once."""
    import ui

    lab = load_parquet(path, mtime_val)
    sel = lab[(lab["model"] == model) & (lab["pair"] == pair)].sort_values("date")
    runs = ui.runs_from_labels(sel["date"], sel["regime"])
    downsampled = False
    if len(runs) > 350:
        wk = (
            sel.set_index("date")["regime"]
            .resample("W")
            .agg(lambda x: x.mode().iloc[0] if len(x) else None)
            .dropna()
        )
        runs = ui.runs_from_labels(pd.Series(wk.index), wk.reset_index(drop=True))
        downsampled = True
    return runs, downsampled


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_model_lab_heatmap(
    path: str, mtime_val: float, pair: str, models: tuple[str, ...]
) -> tuple[list, np.ndarray, np.ndarray]:
    """Vectorized `(dates, z_codes, labels)` for the stacked lens heatmap in Model Lab.

    Replaces an O(N_dates) column-wise `.apply(lambda row: row.map(CODE))` over ~5,500 dates
    with a single pre-mapped pivot (~50x faster).
    """
    lab = load_parquet(path, mtime_val)
    sub = lab[lab["pair"] == pair][["model", "date", "regime"]].drop_duplicates(
        subset=["model", "date"], keep="first"
    )
    wide_lbl = sub.pivot(index="model", columns="date", values="regime").reindex(list(models))
    sub_code = sub.assign(_code=sub["regime"].map(REGIME_CODE))
    wide_code = sub_code.pivot(index="model", columns="date", values="_code").reindex(list(models))
    return (
        list(wide_lbl.columns),
        wide_code.to_numpy(dtype=float),
        wide_lbl.to_numpy(),
    )


@st.cache_data(ttl=None, show_spinner=False, max_entries=16)
def load_strategy_curves(path: str, mtime_val: float, names: tuple[str, ...]) -> pd.DataFrame:
    """Pooled equal-weight net returns per strategy with Parquet column projection."""
    b = load_parquet(path, mtime_val, ("date", "strategy", "ret_net"))
    b = b[b["strategy"].isin(names)]
    return b.groupby(["date", "strategy"])["ret_net"].mean().unstack()


@st.cache_resource(ttl=None, show_spinner=False, max_entries=8)
def load_viz3d_inputs(data_dir: str, models_dir: str, mtime_r: float, mtime_f: float):
    """Features, regimes and frozen HMM bundles for Probability Space (reuses cached Parquets)."""
    from fxradar import hmm_model as hm

    features = load_features(str(Path(data_dir) / "features.parquet"), mtime_f)
    regimes = load_regimes(str(Path(data_dir) / "regimes.parquet"), mtime_r)
    pairs = sorted(regimes["pair"].unique())
    bundles = hm.load_bundles(pairs=pairs, models_dir=Path(models_dir))
    return features, regimes, bundles


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_prob_frame(
    data_dir: str, models_dir: str, mtime_r: float, mtime_f: float, pair: str
) -> pd.DataFrame:
    """Filtered 4-state probability frame for one pair in Probability Space."""
    from fxradar import viz3d

    features, regimes, bundles = load_viz3d_inputs(data_dir, models_dir, mtime_r, mtime_f)
    return viz3d.probability_frame(pair, features, regimes, bundles[pair])


@st.cache_data(ttl=None, show_spinner=False, max_entries=32)
def load_land_frame(
    data_dir: str, models_dir: str, mtime_r: float, mtime_f: float, pair: str
) -> pd.DataFrame:
    """Feature frame for the PCA market landscape in Probability Space."""
    from fxradar import viz3d

    features, regimes, _ = load_viz3d_inputs(data_dir, models_dir, mtime_r, mtime_f)
    return viz3d.landscape_frame(pair, features, regimes)


@st.cache_resource(ttl=None, show_spinner=False, max_entries=24)
def load_viz3d_embedding(models_dir: str, pair: str, mtime_val: float):
    """Frozen train-only PCA embedding for Probability Space."""
    _ = mtime_val
    from fxradar import viz3d

    return viz3d.load_embedding(pair, Path(models_dir))


@st.cache_resource(ttl=None, show_spinner=False, max_entries=16)
def load_tetrahedron_fig(
    data_dir: str,
    models_dir: str,
    mtime_r: float,
    mtime_f: float,
    pair: str,
    display_label: str,
    color_by: str,
    template: str,
):
    """Cached 3D regime tetrahedron Plotly figure."""
    from fxradar import viz3d

    frame = load_prob_frame(data_dir, models_dir, mtime_r, mtime_f, pair)
    return viz3d.tetrahedron_figure(frame, display_label, color_by, template=template)


@st.cache_resource(ttl=None, show_spinner=False, max_entries=16)
def load_landscape_fig(
    data_dir: str,
    models_dir: str,
    mtime_r: float,
    mtime_f: float,
    emb_mtime: float,
    pair: str,
    display_label: str,
    template: str,
):
    """Cached 3D PCA market landscape Plotly figure."""
    from fxradar import viz3d

    emb = load_viz3d_embedding(models_dir, pair, emb_mtime)
    lframe = load_land_frame(data_dir, models_dir, mtime_r, mtime_f, pair)
    return viz3d.landscape_figure(lframe, emb, display_label, template=template)


@st.cache_data(ttl=None, show_spinner=False, max_entries=8)
def load_latest_weekly(
    weekly_dir: str, latest_name: str, latest_mtime: float
) -> tuple[str, dict, str] | None:
    """Read the newest Monday report from `docs/weekly/` keyed on its filename and mtime."""
    _ = latest_mtime
    if not latest_name:
        return None
    from fxradar.weekly import read_front_matter

    path = Path(weekly_dir) / latest_name
    if not path.exists():
        return None
    text = path.read_text()
    fm = read_front_matter(text)
    body = text.split("---", 2)[2] if text.startswith("---") else text
    return path.stem, fm, body
