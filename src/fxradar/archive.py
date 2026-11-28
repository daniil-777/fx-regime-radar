"""The archive: the history and aggregates the serving side may answer from, bounded by design.

Written because an audit found the assistant answering historical, aggregation and comparative
questions with `gate pass` and a card about **today** — "how many crisis days has EUR/USD had this
year?" came back with a picture of the current regime. Nothing was fabricated, but a confident
non-answer is worse than a refusal: the user has no way to tell that the question was never
addressed, and the failure is invisible in every metric that counts gates.

This artifact is what makes those questions answerable at all, and it is deliberately a CLOSED SET
of shapes rather than a query engine. The serving side can count, look up a date, quote a typical
duration and compare two periods — and when a question falls outside those shapes it must say so
rather than reach for something adjacent. A bounded archive that admits its limits is worth more
than an open one that improvises.

Audit AE-07 extension: post-deploy forecasts recorded in `data/ledger.parquet` / `data/ledger.jsonl`
are indexed in `sealed_ledger` by `(pair, date)` with their immutable `row_hash` receipt, while
pre-deploy historical dates are explicitly tagged `"causal_replay_pre_ledger"` so historical
backtest replay is never confused with a live sealed forecast.
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fxradar import config
from fxradar.external.atomic import atomic_write_text

log = logging.getLogger(__name__)

ARCHIVE_PATH = config.DATA_DIR / "archive.json"
DAILY_PAIRS = ("EURUSD", "USDCHF", "GBPUSD")
DAILY_YEARS = 15
DEPLOY_DATE_STR = "2026-08-17"  # Phase-20 live ledger inception date


def _clean_float(val: Any, ndigits: int | None = None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, ndigits) if ndigits is not None else f


def _clean_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or pd.isna(val):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _load_sealed_ledger_index(
    ledger_df: pd.DataFrame | None = None,
    data_dir: Path | None = None,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Read `ledger.parquet` or `ledger.jsonl` (read-only) into `{pair: {YYYY-MM-DD: entry}}`."""
    base = Path(data_dir) if data_dir is not None else config.DATA_DIR
    records: list[dict[str, Any]] = []
    if ledger_df is not None:
        records = ledger_df.to_dict("records")
    else:
        pq_path = base / "ledger.parquet"
        jl_path = base / "ledger.jsonl"
        if pq_path.exists():
            records = pd.read_parquet(pq_path).to_dict("records")
        elif jl_path.exists():
            for line in jl_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    records.append(json.loads(line))

    index: dict[str, dict[str, dict[str, Any]]] = {}
    # Track whether a champion entry is already stored for (pair, date) so challenger rows do not
    # overwrite the primary published forecast, while champion corrections (later in file) update it.
    has_champion: set[tuple[str, str]] = set()
    for rec in records:
        pair = str(rec.get("pair") or "").strip()
        raw_date = rec.get("date")
        row_hash = str(rec.get("row_hash") or "").strip()
        if not pair or raw_date is None or not row_hash:
            continue
        date_str = str(pd.Timestamp(raw_date).date())
        model_version = str(rec.get("model_version") or "")
        is_challenger = model_version.startswith("challenger")
        if is_challenger and (pair, date_str) in has_champion:
            continue
        if not is_challenger:
            has_champion.add((pair, date_str))

        entry = {
            "regime": str(rec.get("regime") or ""),
            "change_risk_5d": _clean_float(rec.get("change_risk_5d"), 4),
            "risk_lo": _clean_float(rec.get("risk_lo"), 4),
            "risk_hi": _clean_float(rec.get("risk_hi"), 4),
            "agreement": _clean_int(rec.get("agreement")),
            "anomaly_pct": _clean_float(rec.get("anomaly_pct"), 1),
            "row_hash": row_hash,
            "model_version": model_version,
            "recorded_at_utc": (
                str(rec["recorded_at_utc"]) if rec.get("recorded_at_utc") else None
            ),
            "outcome": _clean_float(rec.get("outcome"), 1),
        }
        index.setdefault(pair, {})[date_str] = entry
    return index


def build(
    regimes: pd.DataFrame,
    cube: pd.DataFrame | None,
    pack: dict,
    storms: dict | None = None,
    *,
    ledger_df: pd.DataFrame | None = None,
    data_dir: Path | None = None,
) -> dict:
    """Everything the archive room may answer from, and nothing else."""
    base_dir = Path(data_dir) if data_dir is not None else config.DATA_DIR
    df = regimes.copy()
    df["date"] = pd.to_datetime(df["date"])
    df["month"] = df["date"].dt.to_period("M").astype(str)
    df["year"] = df["date"].dt.year.astype(str)

    latest = df.sort_values("date").groupby("pair").tail(1)

    # --- today, across every board ---------------------------------------------------------------
    by_regime_today: dict[str, list[str]] = {}
    for row in latest.itertuples():
        by_regime_today.setdefault(str(row.regime), []).append(str(row.pair))
    # the pack knows about markets the regimes frame for this universe does not carry
    for board in (pack.get("markets") or {}).values():
        for code, blk in (board.get("pairs") or {}).items():
            regime = str(blk.get("regime") or "")
            if regime and code not in [p for ps in by_regime_today.values() for p in ps]:
                by_regime_today.setdefault(regime, []).append(code)

    pairs: dict[str, dict] = {}
    for pair, rows in df.groupby("pair"):
        rows = rows.sort_values("date")
        # monthly counts by regime
        months: dict[str, dict[str, int]] = {}
        for (month, regime), n in rows.groupby(["month", "regime"]).size().items():
            months.setdefault(str(month), {})[str(regime)] = int(n)
        years: dict[str, dict[str, int]] = {}
        for (year, regime), n in rows.groupby(["year", "regime"]).size().items():
            years.setdefault(str(year), {})[str(regime)] = int(n)
        entry: dict = {
            "months": months,
            "years": years,
            "first_date": f"{rows['date'].min():%Y-%m-%d}",
            "last_date": f"{rows['date'].max():%Y-%m-%d}",
        }
        if pair in DAILY_PAIRS:
            cutoff = rows["date"].max() - pd.DateOffset(years=DAILY_YEARS)
            recent = rows[rows["date"] >= cutoff]
            entry["daily"] = {f"{r.date:%Y-%m-%d}": str(r.regime) for r in recent.itertuples()}
            entry["daily_risk"] = {
                f"{r.date:%Y-%m-%d}": (
                    None if pd.isna(r.change_risk_5d) else round(float(r.change_risk_5d), 4)
                )
                for r in recent.itertuples()
            }
            entry["daily_siren"] = {
                f"{r.date:%Y-%m-%d}": (
                    None if pd.isna(r.anomaly_pct) else round(float(r.anomaly_pct), 1)
                )
                for r in recent.itertuples()
            }
        pairs[str(pair)] = entry

    # --- typical durations, from the cube where available ------------------------------------------
    runs: dict[str, dict[str, dict]] = {}
    if cube is not None and not cube.empty:
        rr = cube[cube["rollup"] == "regime_runs"]
        for row in rr.itertuples():
            runs.setdefault(str(row.pair), {})[str(row.regime)] = {
                "episodes": int(row.episodes),
                "mean_days": round(float(row.mean_days), 1),
                "median_days": round(float(row.median_days), 1),
                "longest_days": int(row.longest_days),
            }

    events: dict[str, dict] = {}
    if cube is not None and not cube.empty and "event_type" in cube.columns:
        ew = cube[cube["rollup"] == "event_window"]
        for row in ew.itertuples():
            key = str(row.event_type)
            entry = events.setdefault(key, {"pairs": {}, "n_events": int(row.n_events)})
            before = getattr(row, "mean_change_risk_before", None)
            after = getattr(row, "mean_change_risk_after", None)
            entry["pairs"][str(row.pair)] = {
                "mean_change_risk_before": (
                    None if before is None or pd.isna(before) else round(float(before), 4)
                ),
                "mean_change_risk_after": (
                    None if after is None or pd.isna(after) else round(float(after), 4)
                ),
            }

    episodes: dict[str, dict] = {}
    for name, ep in (storms or {}).items():
        episodes[str(name)] = {
            "title": ep.get("title", name),
            "pair": ep.get("pair", ""),
            "start": ep.get("start", ""),
            "end": ep.get("end", ""),
        }

    # Today's reading for EVERY market, so the archive can answer "which is the most X" without a
    # scan and without the caller having to chain two lookups by hand.
    today: dict[str, dict] = {}
    for row in latest.itertuples():
        today[str(row.pair)] = {
            "regime": str(row.regime),
            "risk": None if pd.isna(row.change_risk_5d) else round(float(row.change_risk_5d), 4),
            "siren": None if pd.isna(row.anomaly_pct) else round(float(row.anomaly_pct), 1),
        }
    for board in (pack.get("markets") or {}).values():
        for code, blk in (board.get("pairs") or {}).items():
            today.setdefault(
                str(code),
                {
                    "regime": str(blk.get("regime") or ""),
                    "risk": blk.get("change_risk_5d"),
                    "siren": blk.get("anomaly_pct"),
                },
            )

    led = pack.get("ledger") or {}
    next_events = []
    events_path = base_dir / "events.csv"
    if events_path.exists():
        ev = pd.read_csv(events_path)
        ev["date"] = pd.to_datetime(ev["date"])
        cut = df["date"].max()
        future = ev[ev["date"] > cut].sort_values("date")
        for name, g in future.groupby("type", sort=False):
            d = g["date"].iloc[0]
            days = max(0, len(pd.bdate_range(cut, d)) - 1)
            next_events.append({"name": str(name), "date": str(d.date()), "days": int(days)})
        next_events.sort(key=lambda e: e["date"])

    sealed_ledger = _load_sealed_ledger_index(ledger_df=ledger_df, data_dir=base_dir)

    return {
        "today": today,
        "next_events": next_events,
        "ledger": {
            "days_live": led.get("days_live"),
            "n_forecasts": led.get("n_forecasts"),
            "n_resolved": led.get("n_resolved"),
            "chain_head_short": led.get("chain_head_short"),
            "live_brier": led.get("live_brier"),
            "frozen_brier": led.get("frozen_brier"),
        },
        "sealed_ledger": sealed_ledger,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_through": str(pack.get("data_through") or ""),
        "note": (
            "A closed set of shapes, not a query engine. The serving side may count today's "
            "regimes, look up a date, quote a typical duration, compare two periods and read "
            "an event window — and must refuse anything else rather than answer with an "
            "adjacent number."
        ),
        "daily_pairs": list(DAILY_PAIRS),
        "daily_years": DAILY_YEARS,
        "markets_total": sum(len(v) for v in by_regime_today.values()),
        "counts_today": {k: len(v) for k, v in sorted(by_regime_today.items())},
        "by_regime_today": {k: sorted(v) for k, v in sorted(by_regime_today.items())},
        "pairs": pairs,
        "runs": runs,
        "events": events,
        "episodes": episodes,
    }


def _pretty_pair(pair: str) -> str:
    p = pair.replace("-", "")
    return f"{p[:3]}/{p[3:]}" if len(p) == 6 else pair


def _find_sealed_entry(sealed_ledger: dict, pair: str, norm_date: str) -> dict[str, Any] | None:
    if not isinstance(sealed_ledger, dict):
        return None
    by_pair = sealed_ledger.get(pair)
    if isinstance(by_pair, dict) and norm_date in by_pair:
        return by_pair[norm_date]
    if (pair, norm_date) in sealed_ledger:
        return sealed_ledger[(pair, norm_date)]
    composite = f"{pair}:{norm_date}"
    if composite in sealed_ledger:
        return sealed_ledger[composite]
    return None


def lookup_historical(archive_doc: dict, pair: str, date_str: str) -> dict[str, Any]:
    """Look up `(pair, date_str)` in `archive_doc`, preferring `sealed_ledger` with `row_hash`
    receipts and tagging pre-deploy backtest rows explicitly as `"causal_replay_pre_ledger"`."""
    norm_pair = re.sub(r"[^A-Za-z0-9-]", "", (pair or "")).upper()
    if len(norm_pair) == 6 and "-" in norm_pair:
        norm_pair = norm_pair.replace("-", "")
    norm_date = str(pd.Timestamp(date_str).date())
    pretty = _pretty_pair(norm_pair)

    sealed_entry = _find_sealed_entry(archive_doc.get("sealed_ledger") or {}, norm_pair, norm_date)
    if sealed_entry is not None:
        regime = str(sealed_entry.get("regime") or "")
        risk = sealed_entry.get("change_risk_5d")
        lo = sealed_entry.get("risk_lo")
        hi = sealed_entry.get("risk_hi")
        agreement = sealed_entry.get("agreement")
        rhash = str(sealed_entry.get("row_hash") or "")
        short_hash = rhash[:12]
        parts = [f"On {norm_date}, the sealed ledger forecast for {pretty} was {regime}"]
        if risk is not None:
            parts.append(f"change risk {float(risk) * 100:.0f}%")
        if lo is not None and hi is not None:
            parts.append(f"band {float(lo) * 100:.0f}–{float(hi) * 100:.0f}%")
        if agreement is not None:
            parts.append(f"stress consensus {int(agreement)} of 3")
        text = ", ".join(parts) + f" (sealed receipt {short_hash})."
        return {
            "found": True,
            "pair": norm_pair,
            "date": norm_date,
            "source": "sealed_ledger",
            "provenance_tag": "sealed_ledger",
            "regime": regime,
            "change_risk_5d": risk,
            "risk_lo": lo,
            "risk_hi": hi,
            "agreement": agreement,
            "anomaly_pct": sealed_entry.get("anomaly_pct"),
            "row_hash": rhash,
            "row_hash_short": short_hash,
            "model_version": sealed_entry.get("model_version"),
            "recorded_at_utc": sealed_entry.get("recorded_at_utc"),
            "outcome": sealed_entry.get("outcome"),
            "text": text,
        }

    is_pre_ledger = norm_date < DEPLOY_DATE_STR
    tag = "causal_replay_pre_ledger" if is_pre_ledger else "causal_replay_unsealed"
    pair_hist = (archive_doc.get("pairs") or {}).get(norm_pair) or {}
    daily = pair_hist.get("daily") or {}
    if norm_date in daily:
        regime = str(daily[norm_date])
        risk = (pair_hist.get("daily_risk") or {}).get(norm_date)
        siren = (pair_hist.get("daily_siren") or {}).get(norm_date)
        parts = [f"On {norm_date}, causal pre-ledger replay for {pretty} reads {regime}"]
        if not is_pre_ledger:
            parts = [f"On {norm_date}, causal archive history for {pretty} reads {regime}"]
        if risk is not None:
            parts.append(f"change risk {float(risk) * 100:.0f}%")
        if siren is not None:
            parts.append(f"siren {float(siren):.0f} of 100")
        suffix = (
            " (pre-ledger historical replay; live ledger began 2026-08-17)."
            if is_pre_ledger
            else " (no sealed ledger entry recorded for that date)."
        )
        return {
            "found": True,
            "pair": norm_pair,
            "date": norm_date,
            "source": tag,
            "provenance_tag": tag,
            "regime": regime,
            "change_risk_5d": risk,
            "risk_lo": None,
            "risk_hi": None,
            "agreement": None,
            "anomaly_pct": siren,
            "row_hash": None,
            "row_hash_short": None,
            "model_version": None,
            "recorded_at_utc": None,
            "outcome": None,
            "text": ", ".join(parts) + suffix,
        }

    reason = (
        "date precedes daily archive window or falls on a market holiday/weekend"
        if norm_pair in DAILY_PAIRS
        else "daily date lookup is stored only for the three FX majors (monthly aggregates exist)"
    )
    return {
        "found": False,
        "pair": norm_pair,
        "date": norm_date,
        "source": tag,
        "provenance_tag": tag,
        "regime": None,
        "change_risk_5d": None,
        "risk_lo": None,
        "risk_hi": None,
        "agreement": None,
        "anomaly_pct": None,
        "row_hash": None,
        "row_hash_short": None,
        "model_version": None,
        "recorded_at_utc": None,
        "outcome": None,
        "reason": reason,
        "text": f"No daily reading is stored for {pretty} on {norm_date} ({reason}).",
    }


def stage(ctx: dict) -> None:
    regimes = ctx.get("regimes")
    pack = ctx.get("avatar_context")
    if regimes is None or not pack:
        return
    cube = ctx.get("rollups")
    if cube is None and (config.DATA_DIR / "rollups.parquet").exists():
        cube = pd.read_parquet(config.DATA_DIR / "rollups.parquet")
    storms = None
    storm_path = config.DATA_DIR / "storm_replays.json"
    if storm_path.exists():
        raw = json.loads(storm_path.read_text())
        storms = (
            raw if isinstance(raw, dict) else {e.get("id", str(i)): e for i, e in enumerate(raw)}
        )
    archive = build(regimes, cube, pack, storms, ledger_df=ctx.get("ledger"))
    ctx["archive"] = archive
    ctx.setdefault("extra_writers", {})["archive.json"] = lambda c: atomic_write_text(
        ARCHIVE_PATH, json.dumps(c["archive"], indent=1)
    )
    log.info(
        "archive: %d markets, %d with daily history, %d event types, %d sealed pairs",
        len(archive["pairs"]),
        len(archive["daily_pairs"]),
        len(archive["events"]),
        len(archive["sealed_ledger"]),
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    data = config.DATA_DIR
    regimes = pd.read_parquet(data / "regimes.parquet")
    cube = (
        pd.read_parquet(data / "rollups.parquet") if (data / "rollups.parquet").exists() else None
    )
    pack = json.loads((data / "avatar_context.json").read_text())
    storms = None
    if (data / "storm_replays.json").exists():
        raw = json.loads((data / "storm_replays.json").read_text())
        storms = (
            raw if isinstance(raw, dict) else {e.get("id", str(i)): e for i, e in enumerate(raw)}
        )
    archive = build(regimes, cube, pack, storms)
    atomic_write_text(ARCHIVE_PATH, json.dumps(archive, indent=1))
    size = ARCHIVE_PATH.stat().st_size / 1e6
    print(f"wrote {ARCHIVE_PATH.name}: {size:.2f} MB")
    print(f"  today: {archive['counts_today']} across {archive['markets_total']} markets")
    print(f"  daily history: {archive['daily_pairs']} ({archive['daily_years']}y)")
    print(f"  durations for {len(archive['runs'])} markets · {len(archive['events'])} event types")


if __name__ == "__main__":
    main()
