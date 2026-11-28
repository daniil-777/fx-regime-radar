"""Tests for `fxradar.external`: atomic writers (ENG-02), PoliteHttpClient, PIT contracts, and diagnostics."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from fxradar import config
from fxradar.external import (
    EXTERNAL_SERIES_REGISTRY,
    PoliteHttpClient,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_parquet,
    atomic_write_text,
    diagnose_all,
    get_series_spec,
    validate_point_in_time,
    validate_series_frame,
)


def test_atomic_writers_roundtrip_and_leave_no_temp_files(tmp_path: Path) -> None:
    b_path = tmp_path / "sub" / "raw.bin"
    atomic_write_bytes(b_path, b"hello-bytes")
    assert b_path.read_bytes() == b"hello-bytes"

    t_path = tmp_path / "notes.txt"
    atomic_write_text(t_path, "plain text — utf8 ✓")
    assert t_path.read_text(encoding="utf-8") == "plain text — utf8 ✓"

    j_path = tmp_path / "strict.json"
    atomic_write_json(
        j_path,
        {"z": 1, "a": float("nan"), "inf": float("inf"), "num": np.float64(2.5)},
        sort_keys=True,
    )
    raw = j_path.read_text(encoding="utf-8")
    assert "NaN" not in raw and "Infinity" not in raw
    parsed = json.loads(raw)
    assert list(parsed.keys()) == ["a", "inf", "num", "z"]
    assert parsed["a"] is None and parsed["inf"] is None and parsed["num"] == 2.5

    pq_path = tmp_path / "frame.parquet"
    df = pd.DataFrame({"date": pd.to_datetime(["2026-01-02", "2026-01-05"]), "val": [1.2, 3.4]})
    atomic_write_parquet(pq_path, df)
    loaded = pd.read_parquet(pq_path)
    assert len(loaded) == 2 and list(loaded["val"]) == [1.2, 3.4]

    # Zero temporary files left behind anywhere in tmp_path
    leftovers = [p for p in tmp_path.rglob("*") if ".tmp" in p.name]
    assert leftovers == []


def test_atomic_write_preserves_existing_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pq_path = tmp_path / "prices.parquet"
    good = pd.DataFrame({"a": [1, 2, 3]})
    atomic_write_parquet(pq_path, good)
    before_bytes = pq_path.read_bytes()

    def _boom(*args, **kwargs):
        # Write partial garbage to the temp path if passed, then crash before os.replace
        if args:
            Path(args[0]).write_bytes(b"corrupted-half-written")
        raise OSError("simulated disk full during parquet write")

    bad_df = pd.DataFrame({"a": [9, 9]})
    monkeypatch.setattr(bad_df, "to_parquet", _boom)
    with pytest.raises(OSError, match="simulated disk full"):
        atomic_write_parquet(pq_path, bad_df)

    # Original artifact stays byte-for-byte intact and temp sibling is cleaned up
    assert pq_path.read_bytes() == before_bytes
    assert [p for p in tmp_path.iterdir() if ".tmp" in p.name] == []


def test_pipeline_stage_write_uses_atomic_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prices_sample: pd.DataFrame
) -> None:
    spec = importlib.util.spec_from_file_location(
        "run_daily_ext_test", config.ROOT / "pipelines" / "run_daily.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_daily_ext_test"] = mod
    spec.loader.exec_module(mod)

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "PRICES_PATH", tmp_path / "prices.parquet")
    monkeypatch.setattr(config, "FEATURES_PATH", tmp_path / "features.parquet")
    monkeypatch.setattr(config, "REGIMES_PATH", tmp_path / "regimes.parquet")
    monkeypatch.setattr(mod, "STATUS_PATH", tmp_path / "pipeline_status.json")

    replaced: list[str] = []
    real_replace = __import__("os").replace

    def _spy_replace(src, dst):
        replaced.append(Path(dst).name)
        return real_replace(src, dst)

    monkeypatch.setattr("fxradar.external.atomic.os.replace", _spy_replace)

    ctx = {
        "prices": prices_sample,
        "features": prices_sample[["date", "pair"]].assign(vol_20=0.08),
        "regimes": prices_sample[["date", "pair"]].assign(regime="calm"),
        "timings": {"data": 0.1},
    }
    mod.stage_write(ctx)
    assert {"prices.parquet", "features.parquet", "regimes.parquet", "pipeline_status.json"} <= set(
        replaced
    )
    assert [p for p in tmp_path.iterdir() if ".tmp" in p.name] == []


def test_polite_http_client_retries_backoff_and_conditional_etag_cache(tmp_path: Path) -> None:
    sleeps: list[float] = []
    calls: list[dict] = []

    responses = [
        types.SimpleNamespace(
            status_code=429, content=b"rate limit", headers={"Retry-After": "1.5"}
        ),
        types.SimpleNamespace(status_code=503, content=b"busy", headers={}),
        types.SimpleNamespace(
            status_code=200,
            content=b'{"rate": 0.91}',
            headers={"ETag": '"v1-etag"', "Last-Modified": "Wed, 26 Nov 2026 16:00:00 GMT"},
        ),
        types.SimpleNamespace(status_code=304, content=b"", headers={"ETag": '"v1-etag"'}),
    ]

    def _fake_transport(url: str, *, headers: dict, params=None, timeout: float = 30.0):
        calls.append({"url": url, "headers": dict(headers), "timeout": timeout})
        return responses.pop(0)

    client = PoliteHttpClient(
        timeout=12.0,
        max_retries=3,
        backoff_base=0.5,
        cache_dir=tmp_path / "http_cache",
        transport=_fake_transport,
        sleep_fn=sleeps.append,
    )

    first = client.get("https://example.org/ecb.json")
    assert first.status_code == 200
    assert first.from_cache is False
    assert first.json() == {"rate": 0.91}
    # Retry 1 honored Retry-After=1.5; retry 2 used exponential backoff 0.5 * 2^1 = 1.0
    assert sleeps == [1.5, 1.0]
    assert calls[0]["timeout"] == 12.0
    assert "fx-regime-radar" in calls[0]["headers"]["User-Agent"]

    # Second GET sends If-None-Match + If-Modified-Since and resolves 304 from disk cache
    second = client.get("https://example.org/ecb.json")
    assert second.status_code == 200
    assert second.from_cache is True
    assert second.json() == {"rate": 0.91}
    assert calls[-1]["headers"]["If-None-Match"] == '"v1-etag"'
    assert calls[-1]["headers"]["If-Modified-Since"] == "Wed, 26 Nov 2026 16:00:00 GMT"


def test_polite_http_client_404_does_not_retry_and_cache_fallback_works(tmp_path: Path) -> None:
    attempts = {"n": 0}

    def _not_found(url: str, *, headers: dict, params=None, timeout: float = 10.0):
        attempts["n"] += 1
        return types.SimpleNamespace(status_code=404, content=b"missing", headers={})

    client = PoliteHttpClient(max_retries=3, transport=_not_found, sleep_fn=lambda _: None)
    with pytest.raises(requests.HTTPError, match="404"):
        client.get("https://example.org/missing")
    assert attempts["n"] == 1

    # Seed cache then fail with TimeoutError to prove fallback_to_cache_on_error
    ok_then_timeout = [
        types.SimpleNamespace(status_code=200, content=b"cached-csv", headers={"ETag": '"e1"'})
    ]

    def _flaky(url: str, *, headers: dict, params=None, timeout: float = 10.0):
        if ok_then_timeout:
            return ok_then_timeout.pop(0)
        raise TimeoutError("upstream timed out")

    cached_client = PoliteHttpClient(
        max_retries=2,
        cache_dir=tmp_path / "cache2",
        transport=_flaky,
        sleep_fn=lambda _: None,
    )
    assert cached_client.get("https://example.org/series.csv").text() == "cached-csv"
    degraded = cached_client.get("https://example.org/series.csv", fallback_to_cache_on_error=True)
    assert degraded.from_cache is True and degraded.text() == "cached-csv"


def test_point_in_time_release_lag_rules_cover_fred_cot_and_ny_close() -> None:
    expected = {
        "yahoo_ohlc",
        "frankfurter_ecb",
        "DTWEXBGS",
        "VIXCLS",
        "DGS2",
        "USEPUINDXD",
        "eurchf_context",
        "cftc_cot_eur",
        "cb_statements",
    }
    assert expected <= set(EXTERNAL_SERIES_REGISTRY)

    # CFTC COT: Tuesday 2026-03-10 report is released Friday 2026-03-13 (not Wed/Thu!)
    cot_rule = get_series_spec("cot_eur_lev").release_lag
    assert cot_rule.available_date("2026-03-10") == pd.Timestamp("2026-03-13")
    assert not cot_rule.is_usable_on("2026-03-10", "2026-03-11")  # Wednesday = look-ahead!
    assert not cot_rule.is_usable_on("2026-03-10", "2026-03-12")  # Thursday = look-ahead!
    assert cot_rule.is_usable_on("2026-03-10", "2026-03-13")  # Friday = public

    # FRED lags: DTWEXBGS +8d weekly H.10; VIXCLS / DGS2 / USEPUINDXD +1d
    assert get_series_spec("DTWEXBGS").release_lag.available_date("2026-03-02") == pd.Timestamp(
        "2026-03-10"
    )
    for fred_id in ("VIXCLS", "DGS2", "USEPUINDXD"):
        rule = get_series_spec(fred_id).release_lag
        assert not rule.is_usable_on("2026-03-02", "2026-03-02")
        assert rule.is_usable_on("2026-03-02", "2026-03-03")

    # CB 17:00 America/New_York FX close cutoff (< 17:00 same day; >= 17:00 next weekday)
    cb_rule = get_series_spec("cb_statements").release_lag
    # 14:00 NY (scheduled FOMC) -> same trading day
    assert cb_rule.available_date("2025-03-19T14:00:00-04:00") == pd.Timestamp("2025-03-19")
    # 16:59:59 NY -> same trading day
    assert cb_rule.available_date("2025-03-19T16:59:59-04:00") == pd.Timestamp("2025-03-19")
    # Exact 17:00:00 NY on weekday -> rolls to next weekday (matches cb_features.effective_date)
    assert cb_rule.available_date("2025-03-19T17:00:00-04:00") == pd.Timestamp("2025-03-20")
    # 09:30 Zurich (04:30 NY) SNB -> same trading day
    assert cb_rule.available_date("2025-03-20T09:30:00+01:00") == pd.Timestamp("2025-03-20")
    # 17:30 NY (after FX close) -> next weekday
    assert cb_rule.available_date("2025-03-19T17:30:00-04:00") == pd.Timestamp("2025-03-20")
    # Friday 17:00 NY -> rolls to Monday
    assert cb_rule.available_date("2025-03-21T17:00:00-04:00") == pd.Timestamp("2025-03-24")
    # Friday 18:00 NY -> rolls to Monday
    assert cb_rule.available_date("2025-03-21T18:00:00-04:00") == pd.Timestamp("2025-03-24")
    # Sunday emergency FOMC (2020-03-15) -> Monday 2020-03-16
    assert cb_rule.available_date("2020-03-15T17:00:00-04:00") == pd.Timestamp("2020-03-16")

    # PIT validator catches Wednesday usage of Tuesday COT report
    violations = validate_point_in_time(["2026-03-10"], ["2026-03-11"], cot_rule)
    assert len(violations) == 1 and "2026-03-13" in violations[0]
    assert validate_point_in_time(["2026-03-10"], ["2026-03-13"], cot_rule) == []


def test_diagnose_all_on_committed_data_and_synthetic_degradation(tmp_path: Path) -> None:
    # Real data/ directory diagnostics
    real_report = diagnose_all(config.ROOT / "data")
    assert "series" in real_report and set(EXTERNAL_SERIES_REGISTRY) == set(real_report["series"])
    assert real_report["series"]["yahoo_ohlc"]["status"] == "healthy"
    assert real_report["series"]["cb_statements"]["row_count"] >= 150

    # Synthetic stale / degraded detection
    vix_spec = get_series_spec("VIXCLS")
    stale_df = pd.DataFrame({"date": ["2026-01-02", "2026-01-05"], "value": [15.2, 16.1]})
    stale_diag = validate_series_frame(stale_df, vix_spec, as_of="2026-02-15")
    assert stale_diag.status == "stale" and (stale_diag.staleness_days or 0) > 30

    bad_df = pd.DataFrame({"date": ["2026-01-02", "2026-01-02"], "value": [15.2, 999.0]})
    bad_diag = validate_series_frame(bad_df, vix_spec, as_of="2026-01-03")
    assert bad_diag.status == "degraded"
    assert bad_diag.duplicate_keys == 1 and bad_diag.bound_violations == 1

    empty_dir_report = diagnose_all(tmp_path)
    assert empty_dir_report["overall_status"] == "missing"
    assert empty_dir_report["counts"]["missing"] == len(EXTERNAL_SERIES_REGISTRY)
