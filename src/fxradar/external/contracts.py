"""Declarative external data contracts and point-in-time publication-lag rules.

Every external series entering FX Regime Radar declares:
1. Its provider, upstream identifier, local artifact path, and required schema columns;
2. Its point-in-time `ReleaseLagRule` (when an observation dated `d` becomes usable on trading day
   `t` without look-ahead leakage);
3. Its staleness, calendar-gap, and plausible value-bound budgets for automated health checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

import pandas as pd

NY_TZ = ZoneInfo("America/New_York")
NY_CLOSE_HOUR = 17  # Standard 17:00 America/New_York FX daily close cutoff


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@dataclass(frozen=True)
class ReleaseLagRule:
    """Point-in-time availability rule mapping an observation stamp to its first usable FX session.

    Modes:
    * `calendar_days`: observation dated `d` is usable on `d + lag_days` (matches `features_ext`
      `align_asof`, e.g. +8d for weekly Monday FRED `DTWEXBGS`, +1d for `VIXCLS`/`DGS2`/`USEPUINDXD`).
    * `weekly_weekday_release`: CFTC COT report "as of Tuesday" (`report_weekday=1`) released Friday
      15:30 ET (`release_weekday=4`, `+3` days; never usable on Wednesday or Thursday).
    * `ny_close_cutoff`: timestamped official statement is usable on trading day `t` iff published
      strictly before `17:00 America/New_York` on `t`; releases at or after 17:00 NY or on weekends
      roll forward to the next weekday FX session (matching `cb_features.effective_date`).
    """

    kind: Literal["calendar_days", "weekly_weekday_release", "ny_close_cutoff"]
    lag_days: int = 0
    report_weekday: int | None = None
    release_weekday: int | None = None
    cutoff_hour_ny: int = NY_CLOSE_HOUR
    rationale: str = ""

    def available_date(self, obs: date | datetime | pd.Timestamp | str) -> pd.Timestamp:
        """First daily FX session date (`00:00` normalized Timestamp) on which `obs` is public."""
        if self.kind == "ny_close_cutoff":
            if isinstance(obs, str):
                dt = datetime.fromisoformat(obs)
            elif isinstance(obs, pd.Timestamp):
                dt = obs.to_pydatetime()
            elif isinstance(obs, datetime):
                dt = obs
            elif isinstance(obs, date):
                dt = datetime.combine(obs, time(self.cutoff_hour_ny, 0), tzinfo=NY_TZ)
            else:
                raise TypeError(f"unsupported timestamp type {type(obs).__name__}")
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=NY_TZ)
            ny_dt = dt.astimezone(NY_TZ)
            ny_day = ny_dt.date()
            if ny_day.weekday() >= 5:
                return pd.Timestamp(_next_weekday(ny_day))
            after_close = (ny_dt.hour, ny_dt.minute, ny_dt.second, ny_dt.microsecond) >= (
                self.cutoff_hour_ny,
                0,
                0,
                0,
            )
            eff = _next_weekday(ny_day + timedelta(days=1)) if after_close else ny_day
            return pd.Timestamp(eff)

        base_day = pd.Timestamp(obs).normalize()
        if self.kind == "weekly_weekday_release":
            offset = self.lag_days
            if self.release_weekday is not None:
                days_ahead = (self.release_weekday - base_day.weekday()) % 7
                offset = max(offset, days_ahead)
            return base_day + pd.Timedelta(days=offset)

        return base_day + pd.Timedelta(days=self.lag_days)

    def is_usable_on(
        self, obs: date | datetime | pd.Timestamp | str, as_of: date | pd.Timestamp | str
    ) -> bool:
        """True iff `obs` has been publicly released on or before `as_of`."""
        return bool(self.available_date(obs) <= pd.Timestamp(as_of).normalize())


@dataclass(frozen=True)
class ExternalSeriesSpec:
    """Declarative specification for one external market, macro, positioning, or document feed."""

    name: str
    provider: str
    source_id: str
    artifact_relpath: str
    date_col: str
    required_columns: tuple[str, ...]
    frequency: Literal["daily", "weekly", "event"]
    max_staleness_days: int
    max_gap_days: int
    release_lag: ReleaseLagRule
    key_columns: tuple[str, ...] = ("date",)
    value_col: str | None = "value"
    value_bounds: tuple[float, float] | None = None
    allow_forward_fill_raw: bool = False
    description: str = ""


EXTERNAL_SERIES_REGISTRY: dict[str, ExternalSeriesSpec] = {
    "yahoo_ohlc": ExternalSeriesSpec(
        name="yahoo_ohlc",
        provider="yahoo_finance",
        source_id="EURUSD=X,CHF=X,GBPUSD=X",
        artifact_relpath="prices.parquet",
        date_col="date",
        required_columns=("date", "pair", "open", "high", "low", "close"),
        key_columns=("pair", "date"),
        value_col="close",
        value_bounds=(0.0001, 2_000_000.0),
        frequency="daily",
        max_staleness_days=5,
        max_gap_days=30,  # EURUSD August 2008 Yahoo source hole (~24d) stays honest, never filled
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=0,
            rationale="Completed daily bars only (date < run_date UTC); holidays stay missing.",
        ),
        allow_forward_fill_raw=False,
        description="Cleaned daily FX OHLC bars from Yahoo Finance.",
    ),
    "frankfurter_ecb": ExternalSeriesSpec(
        name="frankfurter_ecb",
        provider="frankfurter_ecb",
        source_id="ECB_1600_CET_FIXING",
        artifact_relpath="pipeline_status.json",
        date_col="last_run_utc",
        required_columns=("ecb_check",),
        key_columns=(),
        value_col=None,
        frequency="daily",
        max_staleness_days=7,
        max_gap_days=7,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=0,
            rationale="ECB reference rates set ~14:15 CET and published ~16:00 CET on TARGET days.",
        ),
        description="Independent ECB reference-rate cross-validation via Frankfurter.",
    ),
    "DTWEXBGS": ExternalSeriesSpec(
        name="DTWEXBGS",
        provider="fred",
        source_id="DTWEXBGS",
        artifact_relpath="context/dxy.csv",
        date_col="date",
        required_columns=("date", "value"),
        value_bounds=(50.0, 200.0),
        frequency="daily",
        max_staleness_days=16,
        max_gap_days=14,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=8,
            rationale="Fed H.10 weekly Monday release covering prior week's daily observations.",
        ),
        description="Nominal Broad U.S. Dollar Index (FRED H.10).",
    ),
    "VIXCLS": ExternalSeriesSpec(
        name="VIXCLS",
        provider="fred",
        source_id="VIXCLS",
        artifact_relpath="context/vix.csv",
        date_col="date",
        required_columns=("date", "value"),
        value_bounds=(5.0, 120.0),
        frequency="daily",
        max_staleness_days=7,
        max_gap_days=10,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=1,
            rationale="Cboe VIX 16:15 ET close posted on FRED the next business day.",
        ),
        description="Cboe Volatility Index close (FRED VIXCLS).",
    ),
    "DGS2": ExternalSeriesSpec(
        name="DGS2",
        provider="fred",
        source_id="DGS2",
        artifact_relpath="context/us2y.csv",
        date_col="date",
        required_columns=("date", "value"),
        value_bounds=(-2.0, 25.0),
        frequency="daily",
        max_staleness_days=7,
        max_gap_days=10,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=1,
            rationale="Fed H.15 2-year constant-maturity Treasury yield posted next business day.",
        ),
        description="2-Year U.S. Treasury Constant Maturity Rate (FRED DGS2).",
    ),
    "USEPUINDXD": ExternalSeriesSpec(
        name="USEPUINDXD",
        provider="fred",
        source_id="USEPUINDXD",
        artifact_relpath="context/epu.csv",
        date_col="date",
        required_columns=("date", "value"),
        value_bounds=(0.0, 2000.0),
        frequency="daily",
        max_staleness_days=7,
        max_gap_days=10,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=1,
            rationale="Baker-Bloom-Davis daily US EPU index computed from next morning's newspapers.",
        ),
        description="Daily US Economic Policy Uncertainty Index (FRED USEPUINDXD).",
    ),
    "eurchf_context": ExternalSeriesSpec(
        name="eurchf_context",
        provider="yahoo_finance",
        source_id="EURCHF=X",
        artifact_relpath="context/eurchf.csv",
        date_col="date",
        required_columns=("date", "value"),
        value_bounds=(0.7, 2.0),
        frequency="daily",
        max_staleness_days=7,
        max_gap_days=30,
        release_lag=ReleaseLagRule(
            kind="calendar_days",
            lag_days=0,
            rationale="Completed daily Yahoo snapshot for EURCHF context series.",
        ),
        description="EUR/CHF daily close context series (challenger input only).",
    ),
    "cftc_cot_eur": ExternalSeriesSpec(
        name="cftc_cot_eur",
        provider="cftc_tff",
        source_id="099741",
        artifact_relpath="context/cot_eur_lev.csv",
        date_col="report_date",
        required_columns=("report_date", "lev_money_long", "lev_money_short"),
        key_columns=("report_date",),
        value_col=None,
        frequency="weekly",
        max_staleness_days=14,
        max_gap_days=21,
        release_lag=ReleaseLagRule(
            kind="weekly_weekday_release",
            lag_days=3,
            report_weekday=1,  # Tuesday position snapshot
            release_weekday=4,  # Friday 15:30 ET release
            rationale="CFTC Traders in Financial Futures Tuesday positions released Friday 15:30 ET.",
        ),
        description="CFTC TFF Euro FX leveraged-money positioning.",
    ),
    "cb_statements": ExternalSeriesSpec(
        name="cb_statements",
        provider="central_bank_official",
        source_id="FOMC,ECB,SNB,BOE",
        artifact_relpath="cb/index.json",
        date_col="published_at",
        required_columns=("bank", "type", "url", "published_at", "sha256"),
        key_columns=("bank", "published_at"),
        value_col=None,
        frequency="event",
        max_staleness_days=75,  # Scheduled monetary-policy meetings occur ~every 6 weeks per bank
        max_gap_days=90,
        release_lag=ReleaseLagRule(
            kind="ny_close_cutoff",
            cutoff_hour_ny=NY_CLOSE_HOUR,
            rationale="Statements published < 17:00 America/New_York map to same day; >= 17:00 NY to next weekday.",
        ),
        description="Official FOMC, ECB, SNB, and BoE monetary-policy statements.",
    ),
}


def get_series_spec(name: str) -> ExternalSeriesSpec:
    """Look up a registered `ExternalSeriesSpec` by key or FRED/context alias."""
    aliases = {
        "dxy": "DTWEXBGS",
        "vix": "VIXCLS",
        "us2y": "DGS2",
        "epu": "USEPUINDXD",
        "eurchf": "eurchf_context",
        "cot": "cftc_cot_eur",
        "cot_eur_lev": "cftc_cot_eur",
        "prices": "yahoo_ohlc",
        "ecb": "frankfurter_ecb",
        "cb": "cb_statements",
    }
    canonical = aliases.get(name, name)
    if canonical not in EXTERNAL_SERIES_REGISTRY:
        raise KeyError(
            f"unknown external series {name!r}; registered: {sorted(EXTERNAL_SERIES_REGISTRY)}"
        )
    return EXTERNAL_SERIES_REGISTRY[canonical]
