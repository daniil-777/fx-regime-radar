"""Tests for `fxradar.realtime`, workflow automation, `app/perf.py`, and optimized Streamlit views."""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import yaml

from fxradar import answer_packs, config, narrate, realtime
from fxradar.docs.ingest import build_document_record, save_document
from fxradar.docs.retriever import HybridRetriever, RetrievalDiagnostics, RetrievalResult
from fxradar.docs.tavily import TavilyClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "app") not in sys.path:
    sys.path.insert(0, str(ROOT / "app"))

import perf  # noqa: E402
import ui  # noqa: E402


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_regimes_frame(
    pairs: list[str],
    dates: pd.DatetimeIndex,
    *,
    regime: str = "calm",
    risk_base: float = 0.14,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for p_idx, pair in enumerate(pairs):
        for d_idx, dt in enumerate(dates):
            risk = min(0.95, risk_base + 0.02 * p_idx + 0.005 * d_idx)
            rows.append(
                {
                    "date": dt,
                    "pair": pair,
                    "regime": regime,
                    "regime_prob": 0.88,
                    "days_in_regime": d_idx + 3,
                    "change_risk_5d": risk,
                    "risk_lo": max(0.0, risk - 0.08),
                    "risk_hi": min(1.0, risk + 0.18),
                    "anomaly_pct": 35.0 + p_idx,
                    "agreement": 1,
                    "top_drivers": ["vol_20", "hmm_entropy"],
                    "unused_heavy_col": f"payload_{pair}_{d_idx}",
                }
            )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------
# Part A: `src/fxradar/realtime.py` — Dataclasses, Engine, Causality, Loop, CLI, Pipeline Stage
# ---------------------------------------------------------------------------------------------


def test_market_prediction_point_frozen_roundtrip_and_nan_handling() -> None:
    pt = realtime.MarketPredictionPoint(
        pair="EURUSD",
        universe="fx",
        date="2026-11-26",
        regime="calm",
        regime_prob=0.91,
        change_risk_5d=0.16,
        risk_lo=0.04,
        risk_hi=0.33,
        anomaly_pct=41.5,
        agreement=0,
        top_drivers=("vol_20", "corr_20"),
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        pt.regime = "crisis"  # type: ignore[misc]

    as_dict = pt.to_dict()
    rebuilt = realtime.MarketPredictionPoint.from_dict(as_dict)
    assert rebuilt == pt

    nan_rebuilt = realtime.MarketPredictionPoint.from_dict(
        {
            **as_dict,
            "risk_lo": float("nan"),
            "risk_hi": float("inf"),
            "anomaly_pct": None,
            "agreement": float("nan"),
            "top_drivers": np.array(["vol_20", ""]),
        }
    )
    assert nan_rebuilt.risk_lo is None
    assert nan_rebuilt.risk_hi is None
    assert nan_rebuilt.anomaly_pct is None
    assert nan_rebuilt.agreement is None
    assert nan_rebuilt.top_drivers == ("vol_20",)


def test_realtime_pulse_enforces_check_narration_and_valid_provenance() -> None:
    base_kwargs: dict[str, Any] = {
        "generated_at_utc": "2026-11-26T12:00:00Z",
        "as_of": "2026-11-26",
        "data_through": "2026-11-26",
        "universes_covered": ("fx",),
        "predictions": (),
        "doc_mood": {},
        "news_mood": {},
        "data_health": {"overall_status": "healthy"},
    }
    pulse = realtime.RealtimePulse(
        **base_kwargs,
        summary_text="Through 2026-11-26, 3 markets are in calm regimes with low shift pressure.",
    )
    assert answer_packs.validate_provenance(pulse.to_provenance()) == []
    serialized = pulse.to_dict()
    assert serialized["disclaimer"] == config.DISCLAIMER
    assert answer_packs.validate_provenance(serialized["provenance"]) == []

    for bad_text in (
        "",
        "EUR/USD will rally strongly tomorrow.",
        "Traders should buy USD/CHF on bullish momentum.",
        "Sterling is expected to weaken sharply.",
    ):
        with pytest.raises(RuntimeError):
            realtime.RealtimePulse(**base_kwargs, summary_text=bad_text)


def test_engine_run_once_multi_universe_column_projected_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dates = pd.bdate_range("2026-11-20", periods=5)
    uni_pairs = {
        "fx": ["EURUSD", "USDCHF", "GBPUSD"],
        "g10": ["EURUSD", "USDJPY"],
        "em": ["USDMXN"],
        "crypto": ["BTC-USD"],
    }
    for uni, pairs in uni_pairs.items():
        out_dir = tmp_path if uni == "fx" else (tmp_path / uni)
        out_dir.mkdir(parents=True, exist_ok=True)
        _make_regimes_frame(pairs, dates, regime="chop" if uni == "crypto" else "calm").to_parquet(
            out_dir / "regimes.parquet", index=False
        )

    projected_calls: list[list[str] | None] = []
    real_read_parquet = pd.read_parquet

    def _spy_read_parquet(path: Any, *args: Any, **kwargs: Any) -> pd.DataFrame:
        if str(path).endswith("regimes.parquet"):
            projected_calls.append(kwargs.get("columns"))
        return real_read_parquet(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", _spy_read_parquet)

    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        now_fn=lambda: datetime(2026, 11, 26, 18, 0, tzinfo=UTC),
    )
    pulse = engine.run_once()

    assert pulse.universes_covered == ("fx", "g10", "em", "crypto")
    assert len(pulse.predictions) == 7
    assert pulse.data_through == "2026-11-26"
    assert len(projected_calls) == 4
    for cols in projected_calls:
        assert cols == list(realtime.PREDICTION_PARQUET_COLUMNS)
        assert "unused_heavy_col" not in (cols or [])
    assert narrate.check_narration(pulse.summary_text) == pulse.summary_text


def test_engine_run_once_as_of_point_in_time_filtering_excludes_future_rows(tmp_path: Path) -> None:
    dates = pd.to_datetime(["2026-08-05", "2026-08-10", "2026-08-17"])
    reg_df = _make_regimes_frame(["EURUSD"], dates, regime="calm")
    reg_df.loc[reg_df["date"] == pd.Timestamp("2026-08-17"), "regime"] = "crisis"
    reg_df.to_parquet(tmp_path / "regimes.parquet", index=False)

    docs_dir = tmp_path / "docs"
    early_doc = build_document_record(
        institution="ECB",
        doc_type="monetary_policy_statement",
        title="ECB July decision",
        url="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb_july.en.html",
        published_at="2026-08-06T12:15:00Z",
        text="The Governing Council decided to keep key ECB interest rates unchanged in an accommodative stance.",
    )
    future_doc = build_document_record(
        institution="FOMC",
        doc_type="monetary_policy_statement",
        title="FOMC late August statement",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260818a.htm",
        published_at="2026-08-18T18:00:00Z",
        text="The Committee decided to raise the policy rate and maintain a restrictive stance against inflation.",
    )
    save_document(early_doc, docs_dir=docs_dir)
    save_document(future_doc, docs_dir=docs_dir)

    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        now_fn=lambda: datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
    )
    pulse = engine.run_once(as_of="2026-08-10")

    assert pulse.as_of == "2026-08-10"
    assert pulse.data_through == "2026-08-10"
    assert len(pulse.predictions) == 1
    assert pulse.predictions[0].date == "2026-08-10"
    assert pulse.predictions[0].regime == "calm"
    assert pulse.doc_mood["n_documents"] == 1
    assert [inst["institution"] for inst in pulse.doc_mood["institutions"]] == ["ECB"]


def test_historical_as_of_blocks_live_tavily_and_feeds_with_zero_network_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dates = pd.bdate_range("2020-03-10", periods=5)
    _make_regimes_frame(["EURUSD"], dates, regime="crisis").to_parquet(
        tmp_path / "regimes.parquet", index=False
    )

    tavily_calls = 0
    feed_calls = 0

    def _forbidden_tavily_transport(
        url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float
    ):
        nonlocal tavily_calls
        tavily_calls += 1
        raise AssertionError(f"live Tavily network call attempted for historical as_of: {url}")

    def _spy_ingest_feeds(*args: Any, **kwargs: Any):
        nonlocal feed_calls
        feed_calls += 1
        raise AssertionError("live feed fetch attempted for historical as_of")

    monkeypatch.setattr(realtime, "ingest_feeds", _spy_ingest_feeds)
    tavily_client = TavilyClient(
        api_key="tvly-secret-test-key", transport=_forbidden_tavily_transport
    )
    retriever = HybridRetriever.from_directories(
        cb_dir=tmp_path / "cb",
        docs_dir=tmp_path / "docs",
        tavily_client=tavily_client,
    )
    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        retriever=retriever,
        now_fn=lambda: datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
    )

    pulse_explicit = engine.run_once(as_of="2020-03-16", live_news=True, fetch_feeds=True)
    pulse_auto = engine.run_once(
        as_of="2020-03-16", allow_live_if_configured=True, fetch_feeds=True
    )

    assert tavily_calls == 0
    assert feed_calls == 0
    assert (
        pulse_explicit.news_mood["retrieval_diagnostics"]["live_blocked_reason"]
        == "historical_as_of"
    )
    assert (
        pulse_auto.news_mood["retrieval_diagnostics"]["live_blocked_reason"] == "historical_as_of"
    )


def test_live_news_false_blocks_tavily_even_on_current_as_of_with_api_key(tmp_path: Path) -> None:
    dates = pd.bdate_range("2026-11-20", periods=5)
    _make_regimes_frame(["EURUSD"], dates).to_parquet(tmp_path / "regimes.parquet", index=False)

    tavily_calls = 0

    def _spy_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float):
        nonlocal tavily_calls
        tavily_calls += 1
        return 200, {}, {"results": []}

    tavily_client = TavilyClient(api_key="tvly-live-key", transport=_spy_transport)
    retriever = HybridRetriever.from_directories(
        cb_dir=tmp_path / "cb",
        docs_dir=tmp_path / "docs",
        tavily_client=tavily_client,
    )
    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        retriever=retriever,
        now_fn=lambda: datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
    )
    pulse = engine.run_once(live_news=False)
    assert tavily_calls == 0
    assert pulse.news_mood["retrieval_diagnostics"]["live_blocked_reason"] == "disabled"


def test_allow_live_if_configured_skips_cleanly_without_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr("fxradar.docs.tavily.TavilyClient._resolve_api_key", lambda self: None)
    dates = pd.bdate_range("2026-11-20", periods=3)
    _make_regimes_frame(["EURUSD"], dates).to_parquet(tmp_path / "regimes.parquet", index=False)

    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        now_fn=lambda: datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
    )
    pulse = engine.run_once(allow_live_if_configured=True)
    assert pulse.news_mood["retrieval_diagnostics"]["live_blocked_reason"] == "missing_api_key"


def test_mocked_ingest_feeds_and_hybrid_retriever_score_doc_and_news_mood(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dates = pd.bdate_range("2026-11-20", periods=5)
    _make_regimes_frame(["EURUSD", "USDCHF"], dates).to_parquet(
        tmp_path / "regimes.parquet", index=False
    )

    ecb_rec = build_document_record(
        institution="ECB",
        doc_type="monetary_policy_statement",
        title="ECB Monetary Policy Statement",
        url="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb_mp261125.en.html",
        published_at="2026-11-25T13:15:00Z",
        text="The Governing Council maintains a restrictive stance and remains vigilant to inflation risks.",
    )
    snb_rec = build_document_record(
        institution="SNB",
        doc_type="monetary_policy_statement",
        title="SNB Monetary Policy Assessment",
        url="https://www.snb.ch/en/publications/communication/press-releases/2026/pre_20261125",
        published_at="2026-11-25T08:30:00Z",
        text="The Swiss National Bank maintains an accommodative stance with ample liquidity.",
    )
    monkeypatch.setattr(realtime, "ingest_feeds", lambda **kw: [ecb_rec, snb_rec])

    from fxradar.docs.ingest import build_news_document_record

    wire_1 = build_news_document_record(
        url="https://www.reuters.com/markets/currencies/ecb-holds-policy-rate-steady-2026-11-25/",
        title="ECB holds policy rate steady amid inflation vigilance",
        published_at="2026-11-25T14:00:00Z",
        text="The European Central Bank kept its policy rate unchanged in Frankfurt while noting inflation.",
    )
    wire_1_dup = build_news_document_record(
        url="https://www.bloomberg.com/news/articles/2026-11-25/ecb-holds-policy-rate-steady-amid-inflation-vigilance",
        title="ECB holds policy rate steady amid inflation vigilance",
        published_at="2026-11-25T14:20:00Z",
        text="The European Central Bank kept its policy rate unchanged in Frankfurt while noting inflation.",
    )
    wire_2 = build_news_document_record(
        url="https://www.ft.com/content/snb-policy-assessment-november-2026",
        title="US nonfarm payrolls report shows steady labor market conditions",
        published_at="2026-11-25T15:00:00Z",
        text="Bureau of Labor Statistics nonfarm payrolls data pointed to balanced employment conditions.",
    )

    class _MockRetriever:
        class _Tavily:
            is_configured = True

        tavily = _Tavily()

        def retrieve_news(self, query: str, **kwargs: Any) -> RetrievalResult:
            assert kwargs["live"] is True
            return RetrievalResult(
                hits=(),
                diagnostics=RetrievalDiagnostics(
                    query=query,
                    as_of=None,
                    mode="news_only",
                    local_hits=0,
                    tavily_official_hits=0,
                    tavily_news_hits=3,
                    fused_hits=2,
                    live_blocked_reason=None,
                    credits_spent=1.0,
                ),
                records=(wire_1, wire_1_dup, wire_2),
            )

    engine = realtime.RealtimeUpdateEngine(
        data_dir=tmp_path,
        retriever=_MockRetriever(),  # type: ignore[arg-type]
        now_fn=lambda: datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
    )
    pulse = engine.run_once(fetch_feeds=True, live_news=True)

    assert pulse.doc_mood["n_documents"] == 2
    assert pulse.doc_mood["composite"]["active_banks"] == 2
    assert pulse.news_mood["n_items"] == 3
    assert pulse.news_mood["n_clusters"] == 2
    assert "deduplicated stories" in pulse.summary_text
    assert narrate.check_narration(pulse.summary_text) == pulse.summary_text


def test_write_pulse_uses_atomic_replace_and_rejects_directional_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dates = pd.bdate_range("2026-11-20", periods=3)
    _make_regimes_frame(["EURUSD"], dates).to_parquet(tmp_path / "regimes.parquet", index=False)

    replaced_targets: list[str] = []
    real_replace = os.replace

    def _spy_replace(src: Any, dst: Any) -> None:
        replaced_targets.append(Path(dst).name)
        real_replace(src, dst)

    monkeypatch.setattr("fxradar.external.atomic.os.replace", _spy_replace)

    engine = realtime.RealtimeUpdateEngine(data_dir=tmp_path)
    pulse = engine.run_once()
    out_path = engine.write_pulse(pulse)

    assert out_path == tmp_path / "realtime_pulse.json"
    assert out_path.exists()
    assert "realtime_pulse.json" in replaced_targets
    assert [p for p in tmp_path.iterdir() if ".tmp" in p.name] == []

    good_bytes = out_path.read_bytes()
    bad_payload = {**pulse.to_dict(), "summary_text": "Buy EUR/USD for huge upside rally."}
    with pytest.raises(RuntimeError):
        realtime.write_pulse(bad_payload, data_dir=tmp_path)
    assert out_path.read_bytes() == good_bytes


def test_run_loop_respects_max_iterations_stop_event_and_sleep_fn(tmp_path: Path) -> None:
    dates = pd.bdate_range("2026-11-20", periods=3)
    _make_regimes_frame(["EURUSD"], dates).to_parquet(tmp_path / "regimes.parquet", index=False)

    engine = realtime.RealtimeUpdateEngine(data_dir=tmp_path)
    assert engine.run_loop(interval_s=5.0, max_iterations=0) == []

    sleeps: list[float] = []
    pulses = engine.run_loop(
        interval_s=12.5,
        max_iterations=3,
        sleep_fn=sleeps.append,
        write=True,
    )
    assert len(pulses) == 3
    assert sleeps == [12.5, 12.5]
    assert (tmp_path / "realtime_pulse.json").exists()

    stop_ev = threading.Event()
    stop_sleeps: list[float] = []

    def _sleep_and_stop(sec: float) -> None:
        stop_sleeps.append(sec)
        stop_ev.set()

    stopped_pulses = engine.run_loop(
        interval_s=3.0,
        max_iterations=10,
        stop_event=stop_ev,
        sleep_fn=_sleep_and_stop,
    )
    assert len(stopped_pulses) == 1
    assert stop_sleeps == [3.0]


def test_realtime_cli_once_json_and_write_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dates = pd.bdate_range("2026-11-20", periods=4)
    _make_regimes_frame(["EURUSD", "GBPUSD"], dates).to_parquet(
        tmp_path / "regimes.parquet", index=False
    )

    rc = realtime.main(["--once", "--data-dir", str(tmp_path), "--write", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    disk_doc = json.loads((tmp_path / "realtime_pulse.json").read_text(encoding="utf-8"))
    assert parsed["as_of"] == "2026-11-25"
    assert len(parsed["predictions"]) == 2
    assert disk_doc == parsed
    assert not (tmp_path / "models").exists()
    assert list(tmp_path.glob("ledger*")) == []


def test_run_daily_registers_realtime_stage_right_after_doc_mood_and_fx_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_daily = _load_module("run_daily_realtime_test", ROOT / "pipelines" / "run_daily.py")
    stage_names = [name for name, _ in run_daily.STAGES]
    assert "doc_mood" in stage_names
    assert "realtime" in stage_names
    assert stage_names.index("realtime") == stage_names.index("doc_mood") + 1

    stages_map = dict(run_daily.STAGES)

    # Non-FX universes skip `realtime` cleanly
    monkeypatch.setattr(config, "UNIVERSE_NAME", "crypto")
    ctx_crypto: dict[str, Any] = {}
    stages_map["realtime"](ctx_crypto)
    assert ctx_crypto == {}

    # FX universe computes in memory and registers deferred atomic writer without premature disk I/O
    monkeypatch.setattr(config, "UNIVERSE_NAME", "fx")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    dates = pd.bdate_range("2026-11-20", periods=3)
    ctx_fx: dict[str, Any] = {
        "regimes": _make_regimes_frame(["EURUSD", "USDCHF", "GBPUSD"], dates),
        "doc_mood_summary": {
            "as_of": "2026-11-24",
            "n_documents": 0,
            "composite": None,
            "dispersion_alert": {"level": "low", "policy_dispersion": 0.0},
            "institutions": [],
            "summary_text": "No official policy communications are recorded through 2026-11-24.",
            "disclaimer": config.DISCLAIMER,
            "provenance": [],
        },
    }
    stages_map["realtime"](ctx_fx)
    assert "realtime_pulse" in ctx_fx
    assert "realtime_pulse.json" in ctx_fx["extra_writers"]
    assert not (tmp_path / "realtime_pulse.json").exists()

    ctx_fx["extra_writers"]["realtime_pulse.json"](ctx_fx)
    assert (tmp_path / "realtime_pulse.json").exists()


def test_github_workflows_daily_mood_pulse_and_deploy_fly_contracts() -> None:
    daily_txt = (ROOT / ".github/workflows/daily.yml").read_text(encoding="utf-8")
    daily_doc = yaml.safe_load(daily_txt)
    assert "TAVILY_API_KEY" in daily_txt
    assert "python -m fxradar.realtime --once --allow-live-if-configured --write" in daily_txt
    assert "refresh" in daily_doc["jobs"]

    mood_txt = (ROOT / ".github/workflows/mood-pulse.yml").read_text(encoding="utf-8")
    mood_doc = yaml.safe_load(mood_txt)
    triggers = mood_doc.get("on") or mood_doc.get(True)
    assert triggers["schedule"][0]["cron"] == "0 */4 * * 1-5"
    assert "workflow_dispatch" in triggers
    assert "[skip ci]" in mood_txt
    assert "data/realtime_pulse.json" in mood_txt
    assert "git reset -- models/ data/ledger* data/lexicon/" in mood_txt

    fly_txt = (ROOT / ".github/workflows/deploy-fly.yml").read_text(encoding="utf-8")
    fly_doc = yaml.safe_load(fly_txt)
    fly_triggers = fly_doc.get("on") or fly_doc.get(True)
    assert "v*" in fly_triggers["push"]["tags"]
    assert "workflow_dispatch" in fly_triggers
    assert "FLY_API_TOKEN" in fly_txt
    assert "deploy/fly/app.toml" in fly_txt
    assert "deploy/fly/presenter.toml" in fly_txt


# ---------------------------------------------------------------------------------------------
# Part B: `app/perf.py` & Optimized Streamlit Views (`overview`, `pairs`, `advisor`, `ask`)
# ---------------------------------------------------------------------------------------------


def test_perf_file_stamp_and_cache_invalidation_on_atomic_update(tmp_path: Path) -> None:
    perf.clear_all_caches()
    target = tmp_path / "sample.json"
    assert perf.file_stamp(target) == (str(target), -1, -1)
    assert perf.load_json(target) == {}

    target.write_text(json.dumps({"v": 1}), encoding="utf-8")
    s1 = perf.file_stamp(target)
    assert s1[1] > 0 and s1[2] > 0
    assert perf.load_json(target) == {"v": 1}

    # Atomic update with larger payload changes (mtime_ns, size) -> immediate cache invalidation
    target.write_text(json.dumps({"v": 2, "extra": "updated"}), encoding="utf-8")
    s2 = perf.file_stamp(target)
    assert s2 != s1
    assert perf.load_json(target) == {"v": 2, "extra": "updated"}


def test_perf_load_prices_close_enforces_three_column_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    perf.clear_all_caches()
    px_path = tmp_path / "prices.parquet"
    pd.DataFrame(
        {
            "date": pd.bdate_range("2026-11-20", periods=4),
            "pair": ["EURUSD"] * 4,
            "open": [1.05] * 4,
            "high": [1.06] * 4,
            "low": [1.04] * 4,
            "close": [1.052, 1.054, 1.051, 1.055],
        }
    ).to_parquet(px_path, index=False)

    seen_columns: list[Any] = []
    real_read_parquet = pd.read_parquet

    def _spy_read_parquet(path: Any, *args: Any, **kwargs: Any) -> pd.DataFrame:
        seen_columns.append(kwargs.get("columns"))
        return real_read_parquet(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", _spy_read_parquet)

    df = perf.load_prices_close(px_path)
    assert seen_columns == [["date", "pair", "close"]]
    assert list(df.columns) == ["date", "pair", "close"]
    assert len(df) == 4


def test_perf_load_regimes_by_pair_and_slice_as_of_exact_parity(tmp_path: Path) -> None:
    perf.clear_all_caches()
    dates = pd.bdate_range("2026-10-01", periods=25)
    raw_reg = _make_regimes_frame(["EURUSD", "USDCHF", "GBPUSD"], dates)
    shuffled_reg = raw_reg.sample(frac=1.0, random_state=42).reset_index(drop=True)
    reg_path = tmp_path / "regimes.parquet"
    shuffled_reg.to_parquet(reg_path, index=False)

    by_pair = perf.load_regimes_by_pair(reg_path)
    assert set(by_pair) == {"EURUSD", "USDCHF", "GBPUSD"}

    for cutoff_str in ("2026-10-09", "2026-10-23", "2026-11-04", "2026-12-01"):
        cutoff = pd.Timestamp(cutoff_str)
        for pair in ("EURUSD", "USDCHF", "GBPUSD"):
            fast_df = perf.slice_as_of(by_pair[pair], cutoff).reset_index(drop=True)
            naive_df = (
                shuffled_reg[(shuffled_reg["pair"] == pair) & (shuffled_reg["date"] <= cutoff)]
                .sort_values("date")
                .reset_index(drop=True)
            )
            pd.testing.assert_frame_equal(fast_df, naive_df)


def test_perf_load_realtime_pulse_sub_millisecond_cached_read(tmp_path: Path) -> None:
    perf.clear_all_caches()
    root_data = tmp_path / "data"
    g10_data = root_data / "g10"
    g10_data.mkdir(parents=True)

    dates = pd.bdate_range("2026-11-20", periods=3)
    _make_regimes_frame(["EURUSD"], dates).to_parquet(root_data / "regimes.parquet", index=False)
    engine = realtime.RealtimeUpdateEngine(data_dir=root_data)
    pulse = engine.run_once()
    engine.write_pulse(pulse)

    # Warm cache once and verify sub-universe fallback to root `data/realtime_pulse.json`
    loaded = perf.load_realtime_pulse(g10_data, fallback_dir=root_data)
    assert loaded["as_of"] == pulse.as_of

    t0 = time.perf_counter()
    for _ in range(100):
        res = perf.load_realtime_pulse(root_data)
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / 100.0
    assert res["summary_text"] == pulse.summary_text
    assert avg_ms < 1.0, f"expected cached load_realtime_pulse < 1ms, got {avg_ms:.3f}ms"


def test_perf_load_api_latest_concurrent_threadpool_speedup_and_failure_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    perf.clear_all_caches()
    pairs = ["EURUSD", "USDJPY", "GBPUSD", "USDCAD", "AUDUSD", "USDCHF"]

    class _FakeResp(io.BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *exc: Any) -> bool:
            return False

    def _slow_urlopen(url: str, timeout: float = 0.8) -> _FakeResp:
        time.sleep(0.06)
        pair = url.rsplit("/", 1)[-1]
        return _FakeResp(
            json.dumps({"pair": pair, "regime": "calm", "served_by": "rust"}).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _slow_urlopen)

    t0 = time.perf_counter()
    out = perf.load_api_latest("http://127.0.0.1:18080", pairs, timeout_s=0.8)
    elapsed = time.perf_counter() - t0

    assert list(out.keys()) == pairs
    assert out["USDJPY"]["served_by"] == "rust"
    # 6 sequential calls * 60ms = 360ms; concurrent ThreadPoolExecutor completes in ~65-150ms
    assert (
        elapsed < 0.25
    ), f"expected concurrent speedup (<0.25s vs 0.36s sequential), got {elapsed:.3f}s"

    # Empty URL and failing endpoint both degrade cleanly to `{}`
    assert perf.load_api_latest("", pairs) == {}

    def _failing_urlopen(url: str, timeout: float = 0.8) -> _FakeResp:
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _failing_urlopen)
    assert perf.load_api_latest("http://127.0.0.1:18081", pairs, timeout_s=0.2) == {}


def test_overview_mood_pulse_card_html_tokens_only_and_narration_guard() -> None:
    overview_mod = _load_module("fxr_overview_pulse_test", ROOT / "app/views/overview.py")
    hex_re = re.compile(r"#[0-9A-Fa-f]{6}\b")

    empty_html = overview_mod.mood_pulse_card_html({})
    assert "Institutional &amp; news mood pulse" in empty_html
    assert not hex_re.search(empty_html)

    populated_html = overview_mod.mood_pulse_card_html(
        {
            "doc_mood": {
                "composite": {"mood_index": 64.2},
                "dispersion_alert": {"level": "moderate"},
            },
            "news_mood": {"n_clusters": 4, "news_mood_index": 51.8},
            "summary_text": "Through 2026-11-26, institutional communication mood stands at 64.2/100.",
        }
    )
    assert "64/100" in populated_html
    assert "moderate" in populated_html
    assert ui.REGIME_COLORS["chop"] in populated_html
    assert "52/100" in populated_html
    assert "4</span> stories" in populated_html
    assert not hex_re.search((ROOT / "app/views/overview.py").read_text(encoding="utf-8"))

    # Tampered directional summary is stripped cleanly by `check_narration`
    guarded_html = overview_mod.mood_pulse_card_html(
        {
            "doc_mood": {"composite": {"mood_index": 50.0}, "dispersion_alert": {"level": "low"}},
            "news_mood": {"n_clusters": 1, "news_mood_index": 50.0},
            "summary_text": "Buy EUR/USD now for a bullish rally.",
        }
    )
    assert "bullish" not in guarded_html.lower()
    assert "rally" not in guarded_html.lower()


@pytest.mark.skipif(
    not (config.REGIMES_PATH.exists() and config.PRICES_PATH.exists()),
    reason="local artifacts not built",
)
def test_overview_and_pairs_views_render_smoke_with_mood_pulse() -> None:
    from streamlit.testing.v1 import AppTest

    at_ov = AppTest.from_file(str(ROOT / "app/views/overview.py"), default_timeout=60).run()
    assert not at_ov.exception, at_ov.exception
    ov_text = " ".join(m.value for m in at_ov.markdown)
    assert config.DISCLAIMER in ov_text
    assert "Institutional &amp; news mood pulse" in ov_text

    at_pairs = AppTest.from_file(str(ROOT / "app/views/pairs.py"), default_timeout=60).run()
    assert not at_pairs.exception, at_pairs.exception
    assert len(at_pairs.get("plotly_chart")) == 1
    assert any(config.DISCLAIMER in m.value for m in at_pairs.markdown)


def test_ask_and_advisor_views_use_perf_loaders_without_regression() -> None:
    ask_mod = _load_module("fxr_ask_perf_test", ROOT / "app/views/ask.py")
    adv_mod = _load_module("fxr_adv_perf_test", ROOT / "app/views/advisor.py")

    assert hasattr(ask_mod, "_ASK_REGIME_COLUMNS")
    assert "unused_heavy_col" not in ask_mod._ASK_REGIME_COLUMNS
    if config.REGIMES_PATH.exists():
        stats, lookup = ask_mod._stats_for("What's the regime for EUR/USD today?")
        assert lookup.status == "covered"
        assert stats is not None and stats["pair"] == "EURUSD"

    assert adv_mod.ADVISOR_FEATURE_COLUMNS == (
        "date",
        "pair",
        "vol_20",
        "vol_60",
        "vol_ratio",
        "mom_20",
        "corr_20",
    )


def test_zero_hex_color_literals_across_all_owned_python_files() -> None:
    hex_re = re.compile(r"#[0-9A-Fa-f]{6}\b")
    owned_py_files = (
        "src/fxradar/realtime.py",
        "pipelines/run_daily.py",
        "app/perf.py",
        "app/views/overview.py",
        "app/views/pairs.py",
        "app/views/advisor.py",
        "app/views/ask.py",
    )
    for rel in owned_py_files:
        content = (ROOT / rel).read_text(encoding="utf-8")
        assert not hex_re.search(content), f"forbidden hex colour literal in {rel}"
