"""Validators and structured health/staleness/gap diagnostics for external data artifacts."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fxradar import config
from fxradar.external.contracts import (
    EXTERNAL_SERIES_REGISTRY,
    ExternalSeriesSpec,
    ReleaseLagRule,
)

log = logging.getLogger(__name__)


@dataclass
class SeriesDiagnostic:
    """Structured health report for a single external series artifact."""

    name: str
    provider: str
    artifact_relpath: str
    status: str  # "healthy" | "stale" | "degraded" | "missing"
    exists: bool
    row_count: int = 0
    first_date: str | None = None
    last_date: str | None = None
    pit_ready_through: str | None = None
    staleness_days: int | None = None
    max_gap_days: int = 0
    n_gaps_over_limit: int = 0
    duplicate_keys: int = 0
    null_violations: int = 0
    bound_violations: int = 0
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_point_in_time(
    obs_stamps: Sequence[date | datetime | pd.Timestamp | str],
    target_dates: Sequence[date | pd.Timestamp | str],
    rule: ReleaseLagRule,
) -> list[str]:
    """Return human-readable violations for any `(obs, target_date)` pair that leaks future data."""
    if len(obs_stamps) != len(target_dates):
        raise ValueError("obs_stamps and target_dates must have equal length")
    violations: list[str] = []
    for idx, (obs, target) in enumerate(zip(obs_stamps, target_dates, strict=True)):
        if obs is None or pd.isna(obs):
            continue
        avail = rule.available_date(obs)
        tgt = pd.Timestamp(target).normalize()
        if avail > tgt:
            violations.append(
                f"row {idx}: observation {obs!s} available on {avail.date()} used at {tgt.date()}"
            )
    return violations


def validate_series_frame(
    df: pd.DataFrame,
    spec: ExternalSeriesSpec,
    *,
    as_of: date | pd.Timestamp | str | None = None,
) -> SeriesDiagnostic:
    """Validate an in-memory DataFrame against `spec` (columns, nulls, duplicates, gaps, bounds, staleness)."""
    issues: list[str] = []
    missing_cols = [c for c in spec.required_columns if c not in df.columns]
    if missing_cols:
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="degraded",
            exists=True,
            row_count=int(len(df)),
            issues=[f"missing required columns: {missing_cols}"],
        )

    if df.empty:
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="degraded",
            exists=True,
            row_count=0,
            issues=["artifact has 0 rows"],
        )

    null_count = int(df[list(spec.required_columns)].isna().sum().sum())
    if null_count > 0:
        issues.append(f"{null_count} null values in required columns")

    dup_count = 0
    if spec.key_columns and set(spec.key_columns) <= set(df.columns):
        dup_count = int(df.duplicated(subset=list(spec.key_columns)).sum())
        if dup_count > 0:
            issues.append(f"{dup_count} duplicate keys on {list(spec.key_columns)}")

    bound_count = 0
    if spec.value_col and spec.value_bounds and spec.value_col in df.columns:
        lo, hi = spec.value_bounds
        vals = pd.to_numeric(df[spec.value_col], errors="coerce")
        bound_count = int(((vals < lo) | (vals > hi)).sum())
        if bound_count > 0:
            issues.append(f"{bound_count} values outside bounds [{lo}, {hi}]")

    raw_dates = df[spec.date_col]
    parsed_dates = pd.to_datetime(raw_dates, utc=True, errors="coerce")
    bad_dates = int(parsed_dates.isna().sum())
    if bad_dates > 0:
        issues.append(f"{bad_dates} unparseable dates in {spec.date_col!r}")

    valid_dates = parsed_dates.dropna()
    first_str = str(valid_dates.min().date()) if len(valid_dates) else None
    last_ts = valid_dates.max() if len(valid_dates) else None
    last_str = str(last_ts.date()) if last_ts is not None else None

    # Gap analysis (grouped by pair when `pair` is part of key_columns, else whole series)
    max_gap = 0
    gaps_over = 0
    if len(valid_dates) >= 2:
        work = df.assign(_dt=parsed_dates.dt.tz_localize(None).dt.normalize()).dropna(
            subset=["_dt"]
        )
        groups = (
            [g for _, g in work.groupby("pair", sort=False)]
            if "pair" in spec.key_columns and "pair" in work.columns
            else [work]
        )
        for grp in groups:
            diffs = grp["_dt"].sort_values().drop_duplicates().diff().dt.days.dropna()
            if len(diffs):
                max_gap = max(max_gap, int(diffs.max()))
                gaps_over += int((diffs > spec.max_gap_days).sum())
        if gaps_over > 0:
            issues.append(
                f"{gaps_over} calendar gaps exceed {spec.max_gap_days}d (largest {max_gap}d)"
            )

    pit_ready: str | None = None
    if last_ts is not None:
        if spec.release_lag.kind == "ny_close_cutoff":
            last_raw = str(df.loc[valid_dates.idxmax(), spec.date_col])
            pit_ready = str(spec.release_lag.available_date(last_raw).date())
        else:
            pit_ready = str(spec.release_lag.available_date(last_ts.tz_localize(None)).date())

    staleness: int | None = None
    if last_ts is not None:
        ref = pd.Timestamp(as_of).normalize() if as_of is not None else pd.Timestamp(last_ts.date())
        staleness = max(0, int((ref - pd.Timestamp(last_ts.date())).days))

    status = "healthy"
    if (
        missing_cols
        or null_count > 0
        or dup_count > 0
        or bound_count > 0
        or bad_dates > 0
        or gaps_over > 0
    ):
        status = "degraded"
    elif staleness is not None and staleness > spec.max_staleness_days:
        status = "stale"
        issues.append(
            f"stale by {staleness}d (budget <= {spec.max_staleness_days}d as of {ref.date()})"
        )

    return SeriesDiagnostic(
        name=spec.name,
        provider=spec.provider,
        artifact_relpath=spec.artifact_relpath,
        status=status,
        exists=True,
        row_count=int(len(df)),
        first_date=first_str,
        last_date=last_str,
        pit_ready_through=pit_ready,
        staleness_days=staleness,
        max_gap_days=max_gap,
        n_gaps_over_limit=gaps_over,
        duplicate_keys=dup_count,
        null_violations=null_count,
        bound_violations=bound_count,
        issues=issues,
    )


def _diagnose_ecb_status(
    path: Path, spec: ExternalSeriesSpec, ref_as_of: pd.Timestamp
) -> SeriesDiagnostic:
    if not path.exists():
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="missing",
            exists=False,
            issues=[f"missing {spec.artifact_relpath}"],
        )
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="degraded",
            exists=True,
            issues=[f"invalid JSON in {spec.artifact_relpath}: {exc}"],
        )
    ecb = doc.get("ecb_check") or {}
    data_through = doc.get("data_through")
    staleness = (
        max(0, int((ref_as_of - pd.Timestamp(data_through).normalize()).days))
        if data_through
        else None
    )
    issues: list[str] = []
    if not isinstance(ecb, dict) or not ecb:
        status = "degraded"
        issues.append("ecb_check missing or empty in pipeline_status.json")
    elif "skipped" in ecb:
        status = "degraded"
        issues.append(f"ECB check skipped on last run: {ecb['skipped']}")
    else:
        bad_pairs = [
            p
            for p, s in ecb.items()
            if isinstance(s, dict) and float(s.get("mean_abs_pct", 0.0)) > config.ECB_FAIL_MEAN_PCT
        ]
        if bad_pairs:
            status = "degraded"
            issues.append(f"ECB deviation exceeds fail threshold for {bad_pairs}")
        elif staleness is not None and staleness > spec.max_staleness_days:
            status = "stale"
            issues.append(f"stale by {staleness}d (budget <= {spec.max_staleness_days}d)")
        else:
            status = "healthy"
    n_compared = sum(int(s.get("n_compared", 0)) for s in ecb.values() if isinstance(s, dict))
    return SeriesDiagnostic(
        name=spec.name,
        provider=spec.provider,
        artifact_relpath=spec.artifact_relpath,
        status=status,
        exists=True,
        row_count=n_compared,
        first_date=None,
        last_date=str(data_through) if data_through else None,
        pit_ready_through=str(data_through) if data_through else None,
        staleness_days=staleness,
        issues=issues,
    )


def _diagnose_cb_index(
    path: Path, spec: ExternalSeriesSpec, ref_as_of: pd.Timestamp
) -> SeriesDiagnostic:
    if not path.exists():
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="missing",
            exists=False,
            issues=[f"missing {spec.artifact_relpath}"],
        )
    try:
        idx = json.loads(path.read_text(encoding="utf-8"))
        docs = idx.get("docs") or []
        df = pd.DataFrame(docs)
    except Exception as exc:
        return SeriesDiagnostic(
            name=spec.name,
            provider=spec.provider,
            artifact_relpath=spec.artifact_relpath,
            status="degraded",
            exists=True,
            issues=[f"unreadable cb/index.json: {exc}"],
        )
    # Central-bank statements are episodic; check required fields, duplicates, and overall recency,
    # without penalising inter-meeting pauses as calendar gaps unless exceeding max_staleness_days.
    diag = validate_series_frame(df, spec, as_of=ref_as_of)
    # Per-bank meeting cadence is ~45-95 days; remove pooled-gap false alarms if overall recency holds.
    diag.issues = [i for i in diag.issues if "calendar gaps exceed" not in i]
    diag.n_gaps_over_limit = 0
    if not diag.issues:
        diag.status = (
            "stale"
            if (diag.staleness_days is not None and diag.staleness_days > spec.max_staleness_days)
            else "healthy"
        )
    return diag


def _infer_reference_as_of(
    base_dir: Path, explicit: date | pd.Timestamp | str | None
) -> pd.Timestamp:
    if explicit is not None:
        return pd.Timestamp(explicit).normalize()
    prices_path = base_dir / "prices.parquet"
    if prices_path.exists():
        try:
            px = pd.read_parquet(prices_path, columns=["date"])
            if not px.empty:
                return pd.Timestamp(px["date"].max()).normalize()
        except Exception as exc:
            log.debug("failed reading max date from %s: %s", prices_path, exc)
    status_path = base_dir / "pipeline_status.json"
    if status_path.exists():
        try:
            st = json.loads(status_path.read_text(encoding="utf-8"))
            if st.get("data_through"):
                return pd.Timestamp(st["data_through"]).normalize()
        except Exception as exc:
            log.debug("failed reading data_through from %s: %s", status_path, exc)
    return pd.Timestamp(datetime.now().date())


def diagnose_all(
    data_dir: Path | str | None = None,
    *,
    as_of: date | pd.Timestamp | str | None = None,
) -> dict[str, Any]:
    """Inspect every registered external data artifact under `data_dir` and return health metrics."""
    base = Path(data_dir) if data_dir is not None else config.DATA_DIR
    ref_as_of = _infer_reference_as_of(base, as_of)
    results: dict[str, dict[str, Any]] = {}

    for name, spec in EXTERNAL_SERIES_REGISTRY.items():
        path = base / spec.artifact_relpath
        if name == "frankfurter_ecb":
            diag = _diagnose_ecb_status(path, spec, ref_as_of)
        elif name == "cb_statements":
            diag = _diagnose_cb_index(path, spec, ref_as_of)
        elif not path.exists():
            diag = SeriesDiagnostic(
                name=spec.name,
                provider=spec.provider,
                artifact_relpath=spec.artifact_relpath,
                status="missing",
                exists=False,
                issues=[f"missing {spec.artifact_relpath}"],
            )
        else:
            try:
                df = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
                diag = validate_series_frame(df, spec, as_of=ref_as_of)
            except Exception as exc:
                diag = SeriesDiagnostic(
                    name=spec.name,
                    provider=spec.provider,
                    artifact_relpath=spec.artifact_relpath,
                    status="degraded",
                    exists=True,
                    issues=[f"read failure: {exc}"],
                )
        results[name] = diag.to_dict()

    counts = {"healthy": 0, "stale": 0, "degraded": 0, "missing": 0}
    for item in results.values():
        counts[item["status"]] = counts.get(item["status"], 0) + 1

    if counts["degraded"] > 0 or counts["missing"] > 0:
        overall = "degraded" if counts["degraded"] > 0 else "missing"
    elif counts["stale"] > 0:
        overall = "stale"
    else:
        overall = "healthy"

    return {
        "as_of": str(ref_as_of.date()),
        "data_dir": str(base),
        "overall_status": overall,
        "counts": counts,
        "series": results,
    }
