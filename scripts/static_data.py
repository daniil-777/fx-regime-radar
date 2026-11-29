#!/usr/bin/env python3
"""Export compact, read-only JSON bundles into `public/data/` for the full GitHub Pages app.

Every number comes strictly from committed pipeline artifacts (rule 8: pipeline writes, app reads).
No secrets, no API keys, no personal data, no internal paths ever leave this script.
`public/state.json` remains untouched as the tiny (<50 KB) CDN-safe one-fetch overview artifact;
these supplementary bundles power the interactive charts, calculators, 3D spaces, storm replays,
Ask-with-receipts, Advisor, Model lab, Strategy lab, Arcade, and Weekly reports on GitHub Pages.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from fxradar import config, universes, viz3d  # noqa: E402
from fxradar.weekly import WEEKLY_DIR, read_front_matter  # noqa: E402

PUBLIC_DATA = ROOT / "public" / "data"
REGIME_ORDER = ["calm", "trend", "chop", "crisis"]
REGIME_IDX = {r: i for i, r in enumerate(REGIME_ORDER)}


def _rjson(path: Path) -> dict | list | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _f(v: object, nd: int = 4) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return round(x, nd)


def _sanitize(obj: object) -> object:
    """Recursively replace non-finite floats (NaN/Inf) with None so output is strict RFC 8259 JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    return obj


def _write(name: str, payload: object) -> int:
    PUBLIC_DATA.mkdir(parents=True, exist_ok=True)
    path = PUBLIC_DATA / name
    text = json.dumps(
        _sanitize(payload), separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    path.write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


def _available_universes() -> list[str]:
    out = [
        n
        for n in universes.UNIVERSES
        if (config.universe_dirs(n)["data"] / "regimes.parquet").exists()
        and (config.universe_dirs(n)["data"] / "prices.parquet").exists()
    ]
    return out or ["fx"]


def _runs_from_df(df: pd.DataFrame) -> list[list]:
    """Compress consecutive same-regime days into [start_date, end_date, regime_idx]."""
    if df.empty:
        return []
    g = df[["date", "regime"]].sort_values("date").reset_index(drop=True)
    new_run = g["regime"].ne(g["regime"].shift(1)).cumsum()
    runs = g.groupby(new_run).agg(
        regime=("regime", "first"), start=("date", "first"), end=("date", "last")
    )
    runs["end"] = runs["start"].shift(-1).fillna(runs["end"])
    return [
        [f"{r.start:%Y-%m-%d}", f"{r.end:%Y-%m-%d}", REGIME_IDX.get(str(r.regime), 0)]
        for r in runs.itertuples(index=False)
    ]


def _anatomy(reg: pd.DataFrame, px: pd.DataFrame, pair: str, oos_start: str, ann_days: int) -> list:
    g = (
        reg[reg["pair"] == pair]
        .merge(px[px["pair"] == pair], on=["date", "pair"])
        .sort_values("date")
    )
    if g.empty:
        return []
    g["ret"] = np.log(g["close"] / g["close"].shift(1))
    g = g[g["date"] >= pd.Timestamp(oos_start)]
    if g.empty:
        return []
    new_run = g["regime"].ne(g["regime"].shift(1)).cumsum()
    run_len = g.groupby(new_run).agg(regime=("regime", "first"), length=("regime", "size"))
    rows = []
    for regime in REGIME_ORDER:
        rr = g.loc[g["regime"] == regime, "ret"].dropna()
        eq = np.exp(rr.cumsum()) if len(rr) else pd.Series(dtype=float)
        rows.append(
            {
                "regime": regime,
                "days": int(len(rr)),
                "share": round(100.0 * len(rr) / max(len(g), 1), 1),
                "mean_run": (
                    round(float(run_len.loc[run_len["regime"] == regime, "length"].mean()), 1)
                    if len(rr)
                    else None
                ),
                "ann_vol": (
                    round(float(rr.std(ddof=1) * math.sqrt(ann_days) * 100), 1)
                    if len(rr) > 1
                    else None
                ),
                "mean_ret_bp": round(float(rr.mean() * 1e4), 1) if len(rr) else None,
                "worst_dd": (
                    round(float((eq / eq.cummax() - 1).min() * 100), 1) if len(rr) else None
                ),
            }
        )
    return rows


def export_overview() -> dict:
    """Per-universe overview bundle: banner trace, sparklines, narrations, alerts, decision cards."""
    uni_names = _available_universes()
    fx_tre = _rjson(config.DATA_DIR / "treasury_risk.json") or {}
    events_path = config.DATA_DIR / "events.csv"
    events_df = pd.read_csv(events_path) if events_path.exists() else pd.DataFrame()
    if not events_df.empty:
        events_df["date"] = pd.to_datetime(events_df["date"])

    out_unis: dict[str, dict] = {}
    for uname in uni_names:
        uni = universes.get(uname)
        ddir = config.universe_dirs(uname)["data"]
        reg = pd.read_parquet(ddir / "regimes.parquet")
        px = pd.read_parquet(ddir / "prices.parquet", columns=["date", "pair", "close"])
        report = _rjson(ddir / "report.json") or {}
        live = _rjson(ddir / "live_record.json") or {}
        cov = _rjson(ddir / "conformal_coverage.json") or {}
        drift = _rjson(ddir / "status.json") or {}
        tre = _rjson(ddir / "treasury_risk.json") or (fx_tre if uni.trading_days == 252 else {})

        data_through = pd.to_datetime(reg["date"]).max()
        next_event = None
        if not events_df.empty:
            nxt = events_df[events_df["date"] > data_through].sort_values("date").head(1)
            if len(nxt):
                e = nxt.iloc[0]
                next_event = {
                    "type": str(e["type"]),
                    "date": f"{e['date']:%Y-%m-%d}",
                    "days": int((e["date"] - data_through).days),
                }

        pairs_out: dict[str, dict] = {}
        alerts: list[dict] = []
        for pair in uni.pairs:
            gp = reg[reg["pair"] == pair].sort_values("date")
            pp = px[px["pair"] == pair].sort_values("date")
            if gp.empty or pp.empty:
                continue
            latest = gp.iloc[-1]
            trail = gp.tail(90)
            closes20 = pp["close"].tail(20)
            regime = str(latest["regime"])
            risk = _f(latest.get("change_risk_5d"), 3)
            siren = _f(latest.get("anomaly_pct"), 1)
            agree = int(latest["agreement"]) if pd.notna(latest.get("agreement")) else None
            rep_entry = report.get(pair) or {}
            tp = (tre.get("pairs") or {}).get(pair) or {}
            t_light = tp.get("light")
            t_reason = tp.get("light_reason", "")
            chf_wait = None
            if t_light:
                cell = (tp.get("table") or {}).get(str(tp.get("current_regime", regime)), {})
                es99 = cell.get("es_99")
                rate = (tre.get("fx") or {}).get("EURCHF") or 1.0
                if es99:
                    chf_wait = round(500_000 * float(es99) * 2.0 * float(rate))

            raw_drv = latest.get("top_drivers")
            top_drivers = (
                [str(x) for x in list(raw_drv)]
                if raw_drv is not None and not isinstance(raw_drv, float)
                else []
            )
            pairs_out[pair] = {
                "label": uni.display(pair),
                "regime": regime,
                "regime_prob": _f(latest.get("regime_prob"), 3),
                "days_in_regime": int(latest["days_in_regime"]),
                "change_risk_5d": risk,
                "risk_lo": _f(latest.get("risk_lo"), 3),
                "risk_hi": _f(latest.get("risk_hi"), 3),
                "anomaly_pct": siren,
                "agreement": agree,
                "votes": [
                    int(latest.get("vote_hmm", 0) or 0),
                    int(latest.get("vote_bocpd", 0) or 0),
                    int(latest.get("vote_vol", 0) or 0),
                ],
                "consensus_text": (
                    str(latest.get("consensus_text"))
                    if pd.notna(latest.get("consensus_text"))
                    else ""
                ),
                "top_drivers": top_drivers,
                "close": _f(closes20.iloc[-1], 4 if float(closes20.iloc[-1]) < 100 else 2),
                "ret_20d_pct": (
                    round((float(closes20.iloc[-1]) / float(closes20.iloc[0]) - 1) * 100, 2)
                    if len(closes20) >= 2 and float(closes20.iloc[0]) > 0
                    else 0.0
                ),
                "spark": [_f(x, 4 if float(x) < 100 else 1) for x in closes20],
                "trace_risk": (
                    [_f(x, 3) for x in trail["change_risk_5d"]] if "change_risk_5d" in trail else []
                ),
                "trace_lo": [_f(x, 3) for x in trail["risk_lo"]] if "risk_lo" in trail else [],
                "trace_hi": [_f(x, 3) for x in trail["risk_hi"]] if "risk_hi" in trail else [],
                "narration": {
                    "text": rep_entry.get("text", ""),
                    "source": rep_entry.get("source", "template"),
                    "generated_at": str(rep_entry.get("generated_at", ""))[:16].replace("T", " "),
                },
                "treasury_light": t_light,
                "treasury_reason": t_reason,
                "treasury_chf_wait": chf_wait,
            }
            if regime == "crisis":
                alerts.append(
                    {
                        "level": "crisis",
                        "text": f"{uni.display(pair)} is in a crisis regime (confidence {float(latest['regime_prob']):.0%})",
                    }
                )
            if (siren or 0) > 98:
                alerts.append(
                    {
                        "level": "crisis",
                        "text": f"{uni.display(pair)}: siren at percentile {siren:.0f} — today looks unlike any calm day",
                    }
                )
            if (risk or 0) > 0.4:
                alerts.append(
                    {
                        "level": "chop",
                        "text": f"{uni.display(pair)}: 5-day regime-change risk {risk:.0%}",
                    }
                )
            if agree == 3:
                alerts.append(
                    {
                        "level": "crisis",
                        "text": f"{uni.display(pair)}: 3/3 voters agree — storm conditions",
                    }
                )

        m = live.get("metrics") or {}
        fz = live.get("frozen_test") or {}
        cov_live = (cov.get("live") or {}).get("coverage")
        cov_test = (cov.get("frozen_test") or {}).get("overall")
        out_unis[uname] = {
            "name": uname,
            "label": uni.label,
            "data_through": f"{data_through:%Y-%m-%d}",
            "order": list(pairs_out.keys()),
            "pairs": pairs_out,
            "alerts": alerts,
            "next_event": next_event,
            "model_stale": bool(drift.get("model_stale", False)),
            "drift_watch": any(
                v.get("status") == "watch" for v in (drift.get("features") or {}).values()
            ),
            "trust": {
                "days_live": int(live.get("days_recorded", 0) or 0),
                "n_forecasts": int(live.get("n_forecasts", 0) or 0),
                "n_resolved": int(live.get("n_resolved", 0) or 0),
                "min_resolved": int(live.get("min_resolved", 20) or 20),
                "live_brier": _f(m.get("brier"), 3),
                "frozen_brier": _f(fz.get("brier"), 3),
                "coverage_live": _f(cov_live, 3),
                "coverage_frozen": _f(cov_test, 3),
                "coverage_n": int((cov.get("frozen_test") or {}).get("n", 0) or 0),
                "chain_head": str(live.get("head_hash", ""))[:10],
                "chain_ok": bool(live.get("chain_ok", False)),
            },
        }
    return {"universes": out_unis, "order": uni_names}


def export_pairs() -> dict:
    """In-depth pair series, regime bands, replay frames, anatomy, siren, and episodes."""
    uni_names = _available_universes()
    markers = _rjson(config.DATA_DIR / "event_markers.json") or {}
    out: dict[str, dict] = {}
    for uname in uni_names:
        uni = universes.get(uname)
        ddir = config.universe_dirs(uname)["data"]
        reg = pd.read_parquet(ddir / "regimes.parquet")
        px = pd.read_parquet(ddir / "prices.parquet", columns=["date", "pair", "close"])
        reg["date"] = pd.to_datetime(reg["date"])
        px["date"] = pd.to_datetime(px["date"])
        pairs_out: dict[str, dict] = {}
        for pair in uni.pairs:
            gp = reg[reg["pair"] == pair].sort_values("date")
            pp = px[px["pair"] == pair].sort_values("date")
            if gp.empty or pp.empty:
                continue
            # Keep daily for last 3 years (~780 pts) and weekly before that for crisp zoom
            cut = pp["date"].max() - pd.DateOffset(years=3)
            early = pp[pp["date"] < cut].iloc[::5]
            recent = pp[pp["date"] >= cut]
            comb = pd.concat([early, recent], ignore_index=True)
            nd = 4 if float(pp["close"].iloc[-1]) < 100 else 2
            dates_s = [f"{d:%Y-%m-%d}" for d in comb["date"]]
            closes_s = [_f(x, nd) for x in comb["close"]]

            # Replay: last ~250 trading days every 2nd day
            rg = (
                pp.tail(250)
                .merge(gp[["date", "regime"]], on="date", how="left")
                .reset_index(drop=True)
            )
            rg["regime"] = rg["regime"].ffill().fillna("calm")
            replay_pts = [
                [
                    f"{r.date:%Y-%m-%d}",
                    _f(r.close, nd),
                    REGIME_IDX.get(str(r.regime), 0),
                ]
                for r in rg.iloc[::2].itertuples(index=False)
            ]
            if len(rg) and replay_pts[-1][0] != f"{rg['date'].iloc[-1]:%Y-%m-%d}":
                last_r = rg.iloc[-1]
                replay_pts.append(
                    [
                        f"{last_r['date']:%Y-%m-%d}",
                        _f(last_r["close"], nd),
                        REGIME_IDX.get(str(last_r["regime"]), 0),
                    ]
                )

            # Siren 2y spark + loudest 8 days
            two_yr = gp[gp["date"] >= gp["date"].max() - pd.DateOffset(years=2)]
            siren_spark = [_f(x, 0) for x in two_yr["anomaly_pct"].iloc[::4]]
            loud = gp.nlargest(8, "anomaly_score")
            loud_rows = [
                {
                    "date": f"{r.date:%Y-%m-%d}",
                    "regime": str(r.regime),
                    "score": _f(r.anomaly_score, 2),
                    "pct": _f(r.anomaly_pct, 1),
                }
                for r in loud.itertuples(index=False)
            ]

            # Known episode causal snapshots for time-machine exploration
            ep_snaps = []
            for d_str, ep_label in uni.known_events.get(pair, ()):
                sub = gp[gp["date"] <= pd.Timestamp(d_str)]
                if sub.empty:
                    continue
                row = sub.iloc[-1]
                ep_snaps.append(
                    {
                        "date": d_str,
                        "label": ep_label,
                        "regime": str(row["regime"]),
                        "regime_prob": _f(row["regime_prob"], 2),
                        "days_in_regime": int(row["days_in_regime"]),
                        "change_risk_5d": _f(row.get("change_risk_5d"), 2),
                        "anomaly_pct": _f(row.get("anomaly_pct"), 0),
                    }
                )

            pairs_out[pair] = {
                "label": uni.display(pair),
                "oos_start": uni.val_start,
                "log_scale": uname == "crypto",
                "dates": dates_s,
                "closes": closes_s,
                "runs": _runs_from_df(gp),
                "replay": replay_pts,
                "anatomy": _anatomy(reg, px, pair, uni.val_start, uni.trading_days),
                "siren_spark": siren_spark,
                "loudest": loud_rows,
                "episodes": ep_snaps,
            }
        out[uname] = {"label": uni.label, "pairs": pairs_out}
    return {"universes": out, "markers": markers}


def export_treasury() -> dict:
    tre = _rjson(config.DATA_DIR / "treasury_risk.json") or {}
    dec = _rjson(config.DATA_DIR / "decision_table.json") or {}
    return {"treasury": tre, "decision": dec}


def export_storms() -> dict:
    replays = _rjson(config.DATA_DIR / "storm_replays.json") or {}
    px = pd.read_parquet(config.PRICES_PATH, columns=["date", "pair", "close"])
    px["date"] = pd.to_datetime(px["date"])
    out: dict[str, dict] = {}
    for key, entry in replays.items():
        pair = entry["pair"]
        sub_px = px[
            (px["pair"] == pair)
            & (px["date"] >= pd.Timestamp(entry["start"]))
            & (px["date"] <= pd.Timestamp(entry["end"]))
        ].sort_values("date")
        close_map = {f"{r.date:%Y-%m-%d}": _f(r.close, 4) for r in sub_px.itertuples(index=False)}
        rows = [
            {
                "date": str(r["date"])[:10],
                "close": close_map.get(str(r["date"])[:10]),
                "regime": r["regime"],
                "prob": _f(r.get("regime_prob"), 2),
                "risk": _f(r.get("change_risk_5d"), 3),
                "lo": _f(r.get("risk_lo"), 3),
                "hi": _f(r.get("risk_hi"), 3),
                "siren": _f(r.get("anomaly_pct"), 1),
                "votes": str(r.get("consensus_text") or "")[:9],
            }
            for r in entry.get("rows", [])
            if r.get("pair") == pair
        ]
        # Extract readable prose from reports/storms/<key>_<pair>.md (matching storms.py:243-258:
        # Buildup / Alarm timing / Aftermath before Day by day, plus The other pairs / Sidebar after)
        md_path = config.REPORTS_DIR / "storms" / f"{key}_{pair}.md"
        prose_sections = []
        if md_path.exists():
            txt = md_path.read_text(encoding="utf-8")
            body = re.split(r"^## Day by day\s*$", txt, maxsplit=1, flags=re.M)
            prose_part = body[0].split("## Buildup", 1)
            combined = "## Buildup" + prose_part[1] if len(prose_part) > 1 else ""
            tail = body[1] if len(body) > 1 else ""
            extra = re.split(r"^## (?=The other pairs|Sidebar)", tail, maxsplit=1, flags=re.M)
            if len(extra) > 1:
                combined = (combined.rstrip() + "\n\n## " + extra[1]).strip()
            for sec in re.split(r"^## ", combined, flags=re.M):
                sec = sec.strip()
                if not sec:
                    continue
                lines = sec.splitlines()
                cleaned_lines = []
                for ln in lines[1:]:
                    s = ln.strip()
                    if not s or (s.startswith("_Generated ") and s.endswith("_")):
                        continue
                    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
                    s = s.replace("`", "")
                    if s.startswith("- "):
                        s = "• " + s[2:]
                    cleaned_lines.append(s)
                if cleaned_lines:
                    prose_sections.append(
                        {
                            "heading": lines[0].strip(),
                            "text": " ".join(cleaned_lines),
                        }
                    )
        out[key] = {
            "key": key,
            "title": entry.get("title", key),
            "pair": pair,
            "start": entry.get("start"),
            "end": entry.get("end"),
            "event_date": entry.get("event_date"),
            "event_label": entry.get("event_label"),
            "threshold": entry.get("threshold", 0.22),
            "model_version": entry.get("model_version", ""),
            "causal_note": entry.get("causal_note", ""),
            "selection_rule": entry.get("selection_rule", ""),
            "storyline": entry.get("storyline") or {},
            "rows": rows,
            "prose": prose_sections,
        }
    return {"storms": out, "order": list(out.keys())}


def export_proof() -> dict:
    live = _rjson(config.DATA_DIR / "live_record.json") or {}
    cov = _rjson(config.DATA_DIR / "conformal_coverage.json") or {}
    status = _rjson(config.DATA_DIR / "status.json") or {}
    board = _rjson(config.REPORTS_DIR / "live_scoreboard.json") or []
    cb_idx = _rjson(config.DATA_DIR / "cb" / "index.json") or {}
    head_txt = (
        (config.DATA_DIR / "ledger_head.txt").read_text(encoding="utf-8").strip().split()
        if (config.DATA_DIR / "ledger_head.txt").exists()
        else []
    )

    # Compact rolling coverage (sample every ~5th point so chart is ~70 pts)
    roll = (cov.get("frozen_test") or {}).get("rolling_120d") or {}
    roll_items = list(roll.items())
    step = max(1, len(roll_items) // 90)
    roll_compact = [[k, _f(v, 3)] for k, v in roll_items[::step]]
    if roll_items and roll_compact[-1][0] != roll_items[-1][0]:
        roll_compact.append([roll_items[-1][0], _f(roll_items[-1][1], 3)])

    # Newest 15 ledger rows + raw canonical chain rows for in-browser SHA-256 verification
    newest_rows = []
    chain_lines = []
    jsonl_path = config.DATA_DIR / "ledger.jsonl"
    if jsonl_path.exists():
        raw_lines = [ln for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        chain_lines = raw_lines
        for ln in reversed(raw_lines[-15:]):
            r = json.loads(ln)
            newest_rows.append(
                {
                    "date": str(r.get("date", ""))[:10],
                    "pair": r.get("pair"),
                    "regime": r.get("regime"),
                    "risk": _f(r.get("change_risk_5d"), 3),
                    "lo": _f(r.get("risk_lo"), 2),
                    "hi": _f(r.get("risk_hi"), 2),
                    "agreement": r.get("agreement"),
                    "siren": _f(r.get("anomaly_pct"), 0),
                    "model_version": r.get("model_version"),
                    "git_sha": r.get("git_sha"),
                    "outcome": r.get("outcome"),
                    "row_hash": str(r.get("row_hash", ""))[:12],
                }
            )
    return {
        "live": live,
        "scoreboard": board,
        "coverage": {
            "q": cov.get("q") or {},
            "frozen_test": {
                "overall": _f((cov.get("frozen_test") or {}).get("overall"), 4),
                "n": (cov.get("frozen_test") or {}).get("n", 0),
                "per_regime": (cov.get("frozen_test") or {}).get("per_regime") or {},
                "rolling": roll_compact,
            },
            "live": cov.get("live") or {},
        },
        "drift": status,
        "cb_summary": {
            "n_docs": cb_idx.get("n_docs", 0),
            "per_bank": cb_idx.get("per_bank") or {},
            "first": cb_idx.get("first"),
            "last": cb_idx.get("last"),
        },
        "head": head_txt,
        "newest_rows": newest_rows,
        "n_chain_rows": len(chain_lines),
        # Ship the exact jsonl lines in a separate file only loaded on click for verification
    }, chain_lines


def export_ask_and_briefing() -> dict:
    """Official cached receipts, CB statements, FAQ, refusals, and decision rows for Ask + Briefing."""
    pack = _rjson(config.DATA_DIR / "avatar_context.json") or {}
    dec = _rjson(config.DATA_DIR / "decision_table.json") or {}
    lex_path = ROOT / "ask" / "lexicon_assets.txt"
    lexicon = (
        [w.strip() for w in lex_path.read_text(encoding="utf-8").splitlines() if w.strip()]
        if lex_path.exists()
        else []
    )

    # Cached Tavily receipts (sanitized public fields only)
    receipts: dict[str, dict] = {}
    ac_dir = config.DATA_DIR / "ask_cache"
    if ac_dir.exists():
        for p in sorted(ac_dir.glob("*.json"), reverse=True):
            d = _rjson(p)
            if not isinstance(d, dict) or not d.get("passage"):
                continue
            parts = p.stem.split("_")
            inst = parts[1] if len(parts) >= 2 else ""
            if inst and inst not in receipts:
                receipts[inst] = {
                    "institution": inst,
                    "url": d.get("url", ""),
                    "domain": d.get("domain", ""),
                    "title": d.get("title", ""),
                    "seen_date": d.get("seen_date", ""),
                    "passage": d.get("passage", ""),
                    "content_sha256": str(d.get("content_sha256", ""))[:16],
                    "receipt_id": str(d.get("receipt_id", ""))[:12],
                }

    # Latest official CB statements from data/cb/ (guaranteeing SNB, ECB, Fed, BoE always have a receipt)
    cb_latest: dict[str, dict] = {}
    cb_map = {"FOMC": "Fed", "ECB": "ECB", "SNB": "SNB", "BOE": "BoE"}
    cb_dir = config.DATA_DIR / "cb"
    if cb_dir.exists():
        for bank, inst in cb_map.items():
            files = sorted(cb_dir.glob(f"{bank}_????-??-??.json"), reverse=True)
            if not files:
                continue
            d = _rjson(files[0])
            if not isinstance(d, dict) or not d.get("text"):
                continue
            text = str(d["text"])
            cut = text[:560]
            end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
            passage = cut[: end + 1] if len(text) > 560 and end > 120 else cut
            url = str(d.get("url", ""))
            domain = url.split("/")[2].removeprefix("www.") if "://" in url else ""
            cb_latest[inst] = {
                "institution": inst,
                "url": url,
                "domain": domain,
                "title": f"{bank} {d.get('type', 'statement').replace('_', ' ')}",
                "seen_date": str(d.get("published_at", ""))[:10],
                "passage": passage,
                "content_sha256": str(d.get("sha256", ""))[:16],
                "receipt_id": f"cb-{bank.lower()}-{str(d.get('published_at', ''))[:10]}",
            }
            receipts.setdefault(inst, cb_latest[inst])

    return {
        "data_through": pack.get("data_through", ""),
        "pairs": pack.get("pairs") or {},
        "markets": pack.get("markets") or {},
        "events": pack.get("events") or [],
        "ledger": pack.get("ledger") or {},
        "greeting": pack.get("greeting", ""),
        "disclosure": pack.get("disclosure", ""),
        "refusals": pack.get("refusals") or {},
        "faq": pack.get("faq") or [],
        "lexicon": lexicon,
        "receipts": receipts,
        "cb_statements": cb_latest,
        "decision_pairs": {
            p: {
                "light": row["balanced"]["light"],
                "regime": row["balanced"]["regime"],
                "hedge_ratio": row["balanced"]["hedge_ratio"],
                "var_99_1w": row["balanced"]["var_99_1w"],
                "es_99_1w": row["balanced"]["es_99_1w"],
                "review_trigger": row["balanced"]["review_trigger"],
            }
            for p, row in (dec.get("pairs") or {}).items()
            if isinstance(row, dict) and "balanced" in row
        },
        "decision_disclosure": dec.get("disclosure", ""),
        "presenter_url": "https://fx-regime-radar-presenter.fly.dev/avatar",
    }


def export_advisor() -> dict:
    from fxradar.advisor import GLOSSARY, STABILITY_WEIGHTS

    uni_names = _available_universes()
    snaps = {}
    for uname in uni_names:
        ddir = config.universe_dirs(uname)["data"]
        a = _rjson(ddir / "advisor.json")
        if a:
            snaps[uname] = a
    return {
        "universes": snaps,
        "order": list(snaps.keys()),
        "glossary": GLOSSARY,
        "weights": STABILITY_WEIGHTS,
    }


def export_space() -> dict:
    """Compact 3D feature space + tetrahedron probabilities + PCA landscape for FX majors."""
    reg = pd.read_parquet(config.REGIMES_PATH)
    feat = pd.read_parquet(config.FEATURES_PATH)
    keep_f = ["date", "pair", "vol_20", "mom_20", "corr_20", "vol_ratio"]
    keep_r = [
        "date",
        "pair",
        "regime",
        "regime_prob",
        "hmm_entropy",
        "days_in_regime",
        "change_risk_5d",
        "anomaly_pct",
    ]
    keep_r = [c for c in keep_r if c in reg.columns]
    merged = (
        feat[keep_f]
        .merge(reg[keep_r], on=["date", "pair"], how="inner")
        .dropna(subset=["vol_20", "mom_20"])
    )
    merged["vol_pct"] = merged["vol_20"] * 100.0
    merged["mom_pct"] = merged["mom_20"] * 100.0

    _, _, bundles = viz3d.load_inputs(config.DATA_DIR, config.MODELS_DIR)
    pairs_out: dict[str, dict] = {}
    for pair in config.PAIRS:
        g = merged[merged["pair"] == pair].sort_values("date").reset_index(drop=True)
        if g.empty:
            continue
        # Sample ~500 history points + full last 120-day trail for smooth 60fps canvas orbit
        step = max(1, len(g) // 520)
        hist = g.iloc[::step]
        trail = g.tail(120)
        today = g.iloc[-1]

        def _pts(df: pd.DataFrame) -> list:
            return [
                [
                    _f(r.vol_pct, 2),
                    _f(r.mom_pct, 2),
                    _f(r.hmm_entropy, 3),
                    _f(r.corr_20, 2),
                    _f(r.vol_ratio, 2),
                    _f(getattr(r, "change_risk_5d", 0.0), 3),
                    int(r.days_in_regime),
                    REGIME_IDX.get(str(r.regime), 0),
                    f"{r.date:%Y-%m-%d}",
                ]
                for r in df.itertuples(index=False)
            ]

        cent = {}
        for rname in REGIME_ORDER:
            sub = g[g["regime"] == rname]
            if len(sub):
                cent[rname] = [
                    _f(sub["vol_pct"].median(), 2),
                    _f(sub["mom_pct"].median(), 2),
                    _f(sub["hmm_entropy"].median(), 3),
                    _f(sub["corr_20"].median(), 2),
                    _f(sub["vol_ratio"].median(), 2),
                    _f(sub["change_risk_5d"].median(), 3) if "change_risk_5d" in sub else 0.0,
                    _f(sub["days_in_regime"].median(), 1),
                ]

        # Probability tetrahedron points
        pframe = viz3d.probability_frame(pair, feat, reg, bundles[pair])
        p_step = max(1, len(pframe) // 450)
        p_hist = (
            pd.concat([pframe.iloc[::p_step], pframe.tail(60)])
            .drop_duplicates(subset=["date"])
            .sort_values("date")
        )
        tetra_pts = [
            [
                _f(r.p_calm, 3),
                _f(r.p_trend, 3),
                _f(r.p_chop, 3),
                _f(r.p_crisis, 3),
                _f(r.anomaly_pct, 0),
                REGIME_IDX.get(str(r.regime), 0),
                f"{r.date:%Y-%m-%d}",
            ]
            for r in p_hist.itertuples(index=False)
        ]

        # Train-only PCA landscape embedding
        pca_pts = []
        pca_meta = {}
        emb_path = viz3d.embedding_path(pair, config.MODELS_DIR)
        if emb_path.exists():
            emb = viz3d.load_embedding(pair, config.MODELS_DIR)
            lframe = viz3d.landscape_frame(pair, feat, reg)
            coords = emb.transform(lframe)
            lframe = lframe.assign(pc1=coords[:, 0], pc2=coords[:, 1], pc3=coords[:, 2])
            l_step = max(1, len(lframe) // 500)
            l_sub = (
                pd.concat([lframe.iloc[::l_step], lframe.tail(60)])
                .drop_duplicates(subset=["date"])
                .sort_values("date")
            )
            pca_pts = [
                [
                    _f(r.pc1, 3),
                    _f(r.pc2, 3),
                    _f(r.pc3, 3),
                    REGIME_IDX.get(str(r.regime), 0),
                    f"{r.date:%Y-%m-%d}",
                ]
                for r in l_sub.itertuples(index=False)
            ]
            pca_meta = {
                "n_fit_rows": emb.n_fit_rows,
                "train_end": emb.train_end,
                "explained": [round(float(v), 3) for v in emb.explained],
            }

        pairs_out[pair] = {
            "label": config.UNIVERSE.display(pair),
            "today": {
                "date": f"{today['date']:%Y-%m-%d}",
                "regime": str(today["regime"]),
                "prob": _f(today["regime_prob"], 3),
                "days": int(today["days_in_regime"]),
                "vol_pct": _f(today["vol_pct"], 1),
                "vol_rank": round(float(100 * (g["vol_pct"] < today["vol_pct"]).mean())),
                "mom_pct": _f(today["mom_pct"], 1),
                "probs": {r: _f(pframe.iloc[-1][f"p_{r}"], 3) for r in REGIME_ORDER},
                "siren": _f(today.get("anomaly_pct"), 0),
            },
            "hist": _pts(hist),
            "trail": _pts(trail),
            "centroids": cent,
            "tetra": tetra_pts,
            "pca": pca_pts,
            "pca_meta": pca_meta,
        }
    return {"pairs": pairs_out, "order": list(pairs_out.keys())}


def export_model_lab() -> dict:
    meta = _rjson(config.DATA_DIR / "model_lab.json") or {}
    lab_path = config.DATA_DIR / "model_lab.parquet"
    if not lab_path.exists():
        return {"meta": meta, "series": {}}
    lab = pd.read_parquet(lab_path)
    px = pd.read_parquet(config.PRICES_PATH, columns=["date", "pair", "close"])
    lab["date"] = pd.to_datetime(lab["date"])
    px["date"] = pd.to_datetime(px["date"])
    series: dict[str, dict] = {}
    for pair in config.PAIRS:
        pp = px[px["pair"] == pair].sort_values("date")
        # Weekly sample of close (~1000 pts across 20 years -> very compact & crisp)
        pp_w = pp.iloc[::5]
        models_out: dict[str, list] = {}
        for m in ("hmm", "jump", "gmm"):
            sel = lab[(lab["model"] == m) & (lab["pair"] == pair)].sort_values("date")
            if sel.empty:
                continue
            runs = _runs_from_df(sel)
            if len(runs) > 350:
                wk = (
                    sel.set_index("date")["regime"]
                    .resample("W")
                    .agg(lambda x: x.mode().iloc[0] if len(x) else None)
                    .dropna()
                )
                wk_df = pd.DataFrame({"date": wk.index, "regime": wk.values})
                runs = _runs_from_df(wk_df)
            models_out[m] = runs
        series[pair] = {
            "label": config.UNIVERSE.display(pair),
            "dates": [f"{d:%Y-%m-%d}" for d in pp_w["date"]],
            "closes": [_f(x, 4) for x in pp_w["close"]],
            "models": models_out,
        }
    return {"meta": meta, "series": series, "pairs": list(series.keys())}


def export_strategy_lab() -> dict:
    names = ["S1_trend", "S2_meanrev", "S3_regime_gate", "BLEND"]
    uni_names = _available_universes()
    out: dict[str, dict] = {}
    for uname in uni_names:
        uni = universes.get(uname)
        ddir = config.universe_dirs(uname)["data"]
        bt_path = ddir / "backtests.parquet"
        met = _rjson(ddir / "strategy_metrics.json")
        att = _rjson(ddir / "strategy_attribution.json")
        stress = _rjson(ddir / "stress_tests.json")
        if not (bt_path.exists() and met and att):
            continue
        b = pd.read_parquet(bt_path)
        b = b[b["strategy"].isin(names)]
        pooled = b.groupby(["date", "strategy"])["ret_net"].mean().unstack().sort_index()
        eq = (1.0 + pooled).cumprod()
        dd = eq / eq.cummax() - 1.0
        # Weekly subsample (~500-1000 points max) to keep JSON light
        step = max(1, len(eq) // 450)
        eq_s = eq.iloc[::step]
        dd_s = dd.iloc[::step]
        out[uname] = {
            "label": uni.label,
            "val_start": uni.val_start,
            "test_start": uni.test_start,
            "dates": [f"{d:%Y-%m-%d}" for d in eq_s.index],
            "equity": {n: [_f(x, 4) for x in eq_s[n]] for n in names if n in eq_s},
            "drawdown": {n: [_f(x, 4) for x in dd_s[n]] for n in names if n in dd_s},
            "metrics": [r for r in met if r.get("strategy") in names],
            "attribution": att.get("attribution_test") or [],
            "corr": att.get("corr_test") or {},
            "stress": stress or {},
        }
    return {"universes": out, "order": list(out.keys())}


def export_arcade() -> dict:
    reg = pd.read_parquet(config.REGIMES_PATH)
    reg["date"] = pd.to_datetime(reg["date"])
    cards = []
    for pair in config.PAIRS:
        gp = reg[reg["pair"] == pair].sort_values("date")
        if gp.empty:
            continue
        last = gp.iloc[-1]
        d = last["date"]
        iso = d.isocalendar()
        cards.append(
            {
                "pair": pair,
                "label": config.UNIVERSE.display(pair),
                "regime": str(last["regime"]),
                "days_in_regime": int(last["days_in_regime"]),
                "call_date": f"{d:%Y-%m-%d}",
                "week_key": f"{iso.year}-W{iso.week:02d}",
                "model_risk": _f(last.get("change_risk_5d"), 3),
            }
        )
    storms_path = config.DATA_DIR / "storms.yaml"
    storms = []
    if storms_path.exists():
        raw = yaml.safe_load(storms_path.read_text(encoding="utf-8")) or {}
        for s in raw.get("storms") or []:
            if s.get("verified"):
                p = str(s["pair"])
                storms.append(
                    {
                        "id": s["id"],
                        "title": s["title"],
                        "date": s["date"],
                        "pair": p,
                        "label": f"{p[:3]}/{p[3:]}" if len(p) == 6 else p,
                        "regime_next_day": s["regime_next_day"],
                        "siren_pct": _f(s["siren_pct"], 0),
                        "story": str(s["story"]).strip(),
                    }
                )
    return {"cards": cards, "storms": storms}


def export_weekly() -> dict:
    reports = []
    if WEEKLY_DIR.exists():
        for p in sorted(WEEKLY_DIR.glob("????-??-??.md"), reverse=True):
            txt = p.read_text(encoding="utf-8")
            fm = read_front_matter(txt)
            body = txt.split("---", 2)[2].strip() if txt.startswith("---") else txt
            reports.append(
                {
                    "date": fm.get("date", p.stem),
                    "title": fm.get("title", f"FX weather report — week of {p.stem}"),
                    "summary": fm.get("summary", ""),
                    "markdown": body,
                }
            )
    return {"reports": reports}


def export_metrics() -> dict:
    return _rjson(config.DATA_DIR / "metrics.json") or {}


def export_all() -> dict[str, int]:
    """Build every supplementary JSON file under `public/data/` and return {filename: bytes}."""
    sizes: dict[str, int] = {}
    sizes["data/overview.json"] = _write("overview.json", export_overview())
    pairs_bundle = export_pairs()
    sizes["data/pairs_meta.json"] = _write(
        "pairs_meta.json",
        {
            "order": list(pairs_bundle["universes"].keys()),
            "labels": {k: v["label"] for k, v in pairs_bundle["universes"].items()},
            "pairs": {k: list(v["pairs"].keys()) for k, v in pairs_bundle["universes"].items()},
            "markers": pairs_bundle["markers"],
        },
    )
    for uname, udata in pairs_bundle["universes"].items():
        sizes[f"data/pairs_{uname}.json"] = _write(f"pairs_{uname}.json", udata)
    sizes["data/treasury.json"] = _write("treasury.json", export_treasury())
    sizes["data/storms.json"] = _write("storms.json", export_storms())
    proof_obj, chain_lines = export_proof()
    sizes["data/proof.json"] = _write("proof.json", proof_obj)
    # Ship ledger.jsonl alongside for the browser SHA-256 chain verifier
    chain_path = PUBLIC_DATA / "ledger.jsonl"
    chain_text = "\n".join(chain_lines) + ("\n" if chain_lines else "")
    chain_path.write_text(chain_text, encoding="utf-8")
    sizes["data/ledger.jsonl"] = len(chain_text.encode("utf-8"))
    sizes["data/ask.json"] = _write("ask.json", export_ask_and_briefing())
    sizes["data/advisor.json"] = _write("advisor.json", export_advisor())
    sizes["data/space.json"] = _write("space.json", export_space())
    sizes["data/model_lab.json"] = _write("model_lab.json", export_model_lab())
    sizes["data/strategy_lab.json"] = _write("strategy_lab.json", export_strategy_lab())
    sizes["data/arcade.json"] = _write("arcade.json", export_arcade())
    sizes["data/weekly.json"] = _write("weekly.json", export_weekly())
    sizes["data/metrics.json"] = _write("metrics.json", export_metrics())
    return sizes


if __name__ == "__main__":
    written = export_all()
    for name, sz in sorted(written.items()):
        print(f"  {name:24s} {sz:>8,} B")
    print(f"total: {sum(written.values()):,} B across {len(written)} files")
