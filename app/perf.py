"""Shared Streamlit artifact loaders & concurrent API poller (`app/perf.py`).

Performance & constitutional guarantees:
1. Every `@st.cache_data(show_spinner=False)` loader is keyed by `file_stamp(path)` =
   `(str(path), st_mtime_ns, st_size)` so pages (`overview`, `pairs`, `advisor`, `ask`) share a
   single in-memory copy and invalidate instantaneously on atomic file swaps.
2. Column-projected Parquet reads (`columns=["date", "pair", "close"]` on `prices.parquet` and
   projected columns on `regimes.parquet` / `features.parquet`) eliminate unused disk & Arrow I/O.
3. Pre-sorted per-pair dictionaries (`load_regimes_by_pair`, `load_prices_close_by_pair`) turn
   repeated per-pair filtering + sorting into O(1) dictionary lookups (and O(log N) `searchsorted`
   slices in Time Machine mode).
4. `load_api_latest` polls the Rust scoring service concurrently via `ThreadPoolExecutor`
   (`max_workers=min(8, max(1, len(pairs)))`) instead of blocking sequentially per pair.
5. Zero hex colour literals and zero model imports (`hmmlearn` / `xgboost`).
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

log = logging.getLogger(__name__)

PRICE_CLOSE_COLUMNS: tuple[str, ...] = ("date", "pair", "close")
PULSE_FILENAME = "realtime_pulse.json"
FileStamp = tuple[str, int, int]

__all__ = [
    "PRICE_CLOSE_COLUMNS",
    "PULSE_FILENAME",
    "FileStamp",
    "clear_all_caches",
    "file_stamp",
    "load_api_latest",
    "load_events",
    "load_json",
    "load_parquet_projected",
    "load_prices_close",
    "load_prices_close_by_pair",
    "load_realtime_pulse",
    "load_regimes",
    "load_regimes_by_pair",
    "slice_as_of",
]


def file_stamp(path: Path | str) -> FileStamp:
    """Return `(str(path), mtime_ns, size)` in one `stat()` syscall, or `(str(path), -1, -1)`."""
    p = Path(path)
    try:
        st_info = p.stat()
    except OSError:
        return (str(p), -1, -1)
    return (str(p), int(st_info.st_mtime_ns), int(st_info.st_size))


def _resolve_stamp(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
) -> FileStamp:
    if isinstance(path_or_stamp, tuple) and len(path_or_stamp) == 3:
        return (str(path_or_stamp[0]), int(path_or_stamp[1]), int(path_or_stamp[2]))
    p_str = str(path_or_stamp)
    if mtime_ns is not None and size is not None:
        return (p_str, int(mtime_ns), int(size))
    if mtime_ns is not None:
        # Backwards compatibility with legacy 2-arg `(path, mtime)` callers
        if float(mtime_ns) < 0:
            return (p_str, -1, -1)
        cur = file_stamp(p_str)
        return (p_str, int(float(mtime_ns) * 1_000_000_000), cur[2])
    return file_stamp(p_str)


@st.cache_data(show_spinner=False)
def _cached_load_json(path_str: str, mtime_ns: int, size: int) -> dict[str, Any]:
    if mtime_ns < 0 or size < 0:
        return {}
    try:
        data = json.loads(Path(path_str).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.debug("failed reading JSON artifact %s: %s", path_str, exc)
        return {}
    return data if isinstance(data, dict) else {}


def load_json(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    """Load a JSON dictionary artifact cached by `(path, mtime_ns, size)`."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    return _cached_load_json(p_str, m_ns, sz)


load_json.clear = _cached_load_json.clear  # type: ignore[attr-defined]


def _read_parquet_with_projection(
    path_str: str,
    columns: tuple[str, ...] | None,
) -> pd.DataFrame:
    if not columns:
        return pd.read_parquet(path_str)
    try:
        return pd.read_parquet(path_str, columns=list(columns))
    except Exception as exc:
        log.debug("falling back to schema-intersected projection on %s: %s", path_str, exc)
        import pyarrow.parquet as pq

        schema_cols = set(pq.read_schema(path_str).names)
        avail = [c for c in columns if c in schema_cols]
        return pd.read_parquet(path_str, columns=avail) if avail else pd.read_parquet(path_str)


@st.cache_data(show_spinner=False)
def _cached_load_parquet(
    path_str: str,
    mtime_ns: int,
    size: int,
    columns: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    if mtime_ns < 0 or size < 0:
        return pd.DataFrame(columns=list(columns) if columns else [])
    df = _read_parquet_with_projection(path_str, columns)
    if "date" in df.columns and not pd.api.types.is_datetime64_any_dtype(df["date"]):
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
    return df


def load_parquet_projected(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
    *,
    columns: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Load a Parquet artifact with optional column projection, cached by `(path, mtime_ns, size)`."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    cols_tuple = tuple(columns) if columns is not None else None
    return _cached_load_parquet(p_str, m_ns, sz, cols_tuple)


load_parquet_projected.clear = _cached_load_parquet.clear  # type: ignore[attr-defined]


@st.cache_data(show_spinner=False)
def _cached_load_regimes(
    path_str: str,
    mtime_ns: int,
    size: int,
    columns: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    if mtime_ns < 0 or size < 0:
        return pd.DataFrame(columns=list(columns) if columns else ["date", "pair", "regime"])
    df = _read_parquet_with_projection(path_str, columns)
    if "date" in df.columns and not pd.api.types.is_datetime64_any_dtype(df["date"]):
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
    return df


def load_regimes(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
    *,
    columns: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Load `regimes.parquet` (optionally column-projected) cached by `(path, mtime_ns, size)`."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    cols_tuple = tuple(columns) if columns is not None else None
    return _cached_load_regimes(p_str, m_ns, sz, cols_tuple)


load_regimes.clear = _cached_load_regimes.clear  # type: ignore[attr-defined]


@st.cache_data(show_spinner=False)
def _cached_load_prices_close(path_str: str, mtime_ns: int, size: int) -> pd.DataFrame:
    if mtime_ns < 0 or size < 0:
        return pd.DataFrame(columns=list(PRICE_CLOSE_COLUMNS))
    df = pd.read_parquet(path_str, columns=list(PRICE_CLOSE_COLUMNS))
    if not pd.api.types.is_datetime64_any_dtype(df["date"]):
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
    return df


def load_prices_close(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
) -> pd.DataFrame:
    """Load `prices.parquet` projecting only `columns=["date", "pair", "close"]`."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    return _cached_load_prices_close(p_str, m_ns, sz)


load_prices_close.clear = _cached_load_prices_close.clear  # type: ignore[attr-defined]


@st.cache_data(show_spinner=False)
def _cached_regimes_by_pair(
    path_str: str,
    mtime_ns: int,
    size: int,
    columns: tuple[str, ...] | None = None,
) -> dict[str, pd.DataFrame]:
    df = _cached_load_regimes(path_str, mtime_ns, size, columns)
    if df.empty or "pair" not in df.columns:
        return {}
    ordered = df.sort_values("date", kind="mergesort") if "date" in df.columns else df
    return {
        str(pair): grp.reset_index(drop=True) for pair, grp in ordered.groupby("pair", sort=False)
    }


def load_regimes_by_pair(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
    *,
    columns: Sequence[str] | None = None,
) -> dict[str, pd.DataFrame]:
    """Return pre-sorted `{pair: DataFrame}` dictionary from `regimes.parquet` for O(1) lookup."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    cols_tuple = tuple(columns) if columns is not None else None
    return _cached_regimes_by_pair(p_str, m_ns, sz, cols_tuple)


load_regimes_by_pair.clear = _cached_regimes_by_pair.clear  # type: ignore[attr-defined]


@st.cache_data(show_spinner=False)
def _cached_prices_close_by_pair(
    path_str: str,
    mtime_ns: int,
    size: int,
) -> dict[str, pd.DataFrame]:
    df = _cached_load_prices_close(path_str, mtime_ns, size)
    if df.empty or "pair" not in df.columns:
        return {}
    ordered = df.sort_values("date", kind="mergesort")
    return {
        str(pair): grp.reset_index(drop=True) for pair, grp in ordered.groupby("pair", sort=False)
    }


def load_prices_close_by_pair(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
) -> dict[str, pd.DataFrame]:
    """Return pre-sorted `{pair: DataFrame}` of `["date", "pair", "close"]` for O(1) lookup."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    return _cached_prices_close_by_pair(p_str, m_ns, sz)


load_prices_close_by_pair.clear = _cached_prices_close_by_pair.clear  # type: ignore[attr-defined]


def slice_as_of(
    pair_df: pd.DataFrame | None,
    as_of: pd.Timestamp | str | None = None,
) -> pd.DataFrame:
    """Slice a date-sorted per-pair DataFrame up to `as_of` in O(1) (latest) or O(log N) (`searchsorted`)."""
    if pair_df is None or pair_df.empty:
        return pd.DataFrame() if pair_df is None else pair_df
    if as_of is None:
        return pair_df
    cutoff = pd.Timestamp(as_of)
    dates = pair_df["date"]
    if dates.iloc[-1] <= cutoff:
        return pair_df
    idx = int(dates.searchsorted(cutoff, side="right"))
    return pair_df.iloc[:idx]


@st.cache_data(show_spinner=False)
def _cached_load_events(path_str: str, mtime_ns: int, size: int) -> pd.DataFrame:
    if mtime_ns < 0 or size < 0:
        return pd.DataFrame(columns=["date", "type", "source"])
    ev = pd.read_csv(path_str)
    ev["date"] = pd.to_datetime(ev["date"])
    return ev.sort_values("date", kind="mergesort").reset_index(drop=True)


def load_events(
    path_or_stamp: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
) -> pd.DataFrame:
    """Load pre-sorted scheduled macro events (`events.csv`) cached by `(path, mtime_ns, size)`."""
    p_str, m_ns, sz = _resolve_stamp(path_or_stamp, mtime_ns, size)
    return _cached_load_events(p_str, m_ns, sz)


load_events.clear = _cached_load_events.clear  # type: ignore[attr-defined]


def _resolve_pulse_path(
    data_dir_or_path: Path | str | FileStamp,
    fallback_dir: Path | str | None = None,
) -> Path | FileStamp:
    if isinstance(data_dir_or_path, tuple):
        return data_dir_or_path
    p = Path(data_dir_or_path)
    target = p if p.suffix.lower() == ".json" else (p / PULSE_FILENAME)
    if not target.exists() and fallback_dir is not None:
        fb = Path(fallback_dir)
        fb_target = fb if fb.suffix.lower() == ".json" else (fb / PULSE_FILENAME)
        if fb_target.exists():
            return fb_target
    return target


def load_realtime_pulse(
    data_dir_or_path: Path | str | FileStamp,
    mtime_ns: int | float | None = None,
    size: int | None = None,
    *,
    fallback_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Load `realtime_pulse.json` in `<1ms` via `(path, mtime_ns, size)` cache."""
    resolved = _resolve_pulse_path(data_dir_or_path, fallback_dir=fallback_dir)
    p_str, m_ns, sz = _resolve_stamp(resolved, mtime_ns, size)
    return _cached_load_json(p_str, m_ns, sz)


load_realtime_pulse.clear = _cached_load_json.clear  # type: ignore[attr-defined]


def _fetch_api_latest_concurrent(
    base_url: str,
    pairs: tuple[str, ...],
    timeout_s: float = 0.8,
) -> dict[str, Any]:
    if not base_url or not pairs:
        return {}
    max_workers = min(8, max(1, len(pairs)))

    def _get_one(pair_code: str) -> tuple[str, Any]:
        url = f"{base_url}/api/regimes/{pair_code}"
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return pair_code, json.loads(resp.read())

    fetched: dict[str, Any] = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
    futures = {pool.submit(_get_one, p): p for p in pairs}
    try:
        for fut in concurrent.futures.as_completed(futures):
            pair_code, payload = fut.result()
            fetched[pair_code] = payload
    except Exception as exc:
        log.debug("concurrent API poll degraded to local artifacts: %s", exc)
        pool.shutdown(wait=False, cancel_futures=True)
        return {}
    pool.shutdown(wait=True)
    return {p: fetched[p] for p in pairs if p in fetched}


@st.cache_data(show_spinner=False, ttl=60)
def _cached_api_latest(
    base_url: str,
    pairs: tuple[str, ...],
    timeout_s: float = 0.8,
) -> dict[str, Any]:
    return _fetch_api_latest_concurrent(base_url, pairs, timeout_s=timeout_s)


def load_api_latest(
    api_url: str,
    pairs: Sequence[str],
    timeout_s: float = 0.8,
) -> dict[str, Any]:
    """Fetch latest regime rows from the Rust service concurrently across `pairs`."""
    clean_url = str(api_url or "").strip().rstrip("/")
    pairs_tuple = tuple(str(p) for p in pairs)
    if not clean_url or not pairs_tuple:
        return {}
    return _cached_api_latest(clean_url, pairs_tuple, float(timeout_s))


load_api_latest.clear = _cached_api_latest.clear  # type: ignore[attr-defined]


def clear_all_caches() -> None:
    """Clear all `@st.cache_data` caches owned by `app/perf.py`."""
    _cached_load_json.clear()
    _cached_load_parquet.clear()
    _cached_load_regimes.clear()
    _cached_load_prices_close.clear()
    _cached_regimes_by_pair.clear()
    _cached_prices_close_by_pair.clear()
    _cached_load_events.clear()
    _cached_api_latest.clear()
