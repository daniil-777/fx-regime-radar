"""Automatic real-time & daily market mood + regime/change-risk update engine (`fxradar.realtime`).

Constitutional invariants:
1. Non-directional & non-advisory narration: every `RealtimePulse.summary_text` is verified by
   `fxradar.narrate.check_narration` (both at construction and before atomic disk persistence).
2. Point-in-time causality firewall: whenever `as_of` is historical or `live_news=False`, live
   Tavily search and live RSS feed fetching are strictly blocked (`0` network sockets in tests and
   offline runs).
3. Crash-safe persistence: `write_pulse` writes `data/realtime_pulse.json` via
   `fxradar.external.atomic.atomic_write_json` (`tempfile` + `fsync` + `os.replace`) and never
   touches sacred artifacts (`models/`, `data/ledger*`, `data/lexicon/`).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fxradar import config, narrate, universes
from fxradar.docs.briefing import summarize_mood_briefing
from fxradar.docs.ingest import (
    PoliteDocumentFetcher,
    ingest_feeds,
    is_record_known_as_of,
    load_all_documents,
    load_ingested_records,
    parse_as_of_cutoff,
)
from fxradar.docs.mood import DocMoodScorer
from fxradar.docs.news import NewsItem, score_news_item, summarize_news_mood
from fxradar.docs.retriever import HybridRetriever, is_historical_as_of
from fxradar.docs.schema import (
    DocumentRecord,
    build_provenance_record,
    effective_date_iso,
)
from fxradar.docs.sources import DisallowedSourceError
from fxradar.external.atomic import atomic_write_json
from fxradar.external.validators import diagnose_all

log = logging.getLogger(__name__)

PULSE_FILENAME = "realtime_pulse.json"
DEFAULT_UNIVERSES: tuple[str, ...] = ("fx", "g10", "em", "crypto")
PREDICTION_PARQUET_COLUMNS: tuple[str, ...] = (
    "date",
    "pair",
    "regime",
    "regime_prob",
    "change_risk_5d",
    "risk_lo",
    "risk_hi",
    "anomaly_pct",
    "agreement",
    "top_drivers",
)
DEFAULT_NEWS_QUERY = "foreign exchange central bank monetary policy inflation"

__all__ = [
    "DEFAULT_UNIVERSES",
    "PREDICTION_PARQUET_COLUMNS",
    "PULSE_FILENAME",
    "MarketPredictionPoint",
    "RealtimePulse",
    "RealtimeUpdateEngine",
    "build_parser",
    "main",
    "stage",
    "write_pulse",
]


def _opt_float(val: Any, digits: int = 6) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, digits)


def _opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return int(round(num))


def _extract_drivers(val: Any) -> tuple[str, ...]:
    if val is None:
        return ()
    if isinstance(val, str):
        cleaned = val.strip()
        return (cleaned,) if cleaned else ()
    try:
        items = list(val)
    except TypeError:
        return ()
    return tuple(str(x).strip() for x in items if x is not None and str(x).strip())


@dataclass(frozen=True)
class MarketPredictionPoint:
    """Point-in-time regime and 5-day change-risk prediction for one market pair."""

    pair: str
    universe: str
    date: str
    regime: str
    regime_prob: float
    change_risk_5d: float
    risk_lo: float | None
    risk_hi: float | None
    anomaly_pct: float | None
    agreement: int | None
    top_drivers: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "pair": self.pair,
            "universe": self.universe,
            "date": self.date,
            "regime": self.regime,
            "regime_prob": self.regime_prob,
            "change_risk_5d": self.change_risk_5d,
            "risk_lo": self.risk_lo,
            "risk_hi": self.risk_hi,
            "anomaly_pct": self.anomaly_pct,
            "agreement": self.agreement,
            "top_drivers": list(self.top_drivers),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MarketPredictionPoint:
        return cls(
            pair=str(data["pair"]),
            universe=str(data["universe"]),
            date=str(data["date"]),
            regime=str(data["regime"]),
            regime_prob=float(data["regime_prob"]),
            change_risk_5d=float(data["change_risk_5d"]),
            risk_lo=_opt_float(data.get("risk_lo")),
            risk_hi=_opt_float(data.get("risk_hi")),
            anomaly_pct=_opt_float(data.get("anomaly_pct"), digits=2),
            agreement=_opt_int(data.get("agreement")),
            top_drivers=_extract_drivers(data.get("top_drivers")),
        )


@dataclass(frozen=True)
class RealtimePulse:
    """Unified point-in-time snapshot of predictions, institutional/news mood, and data health."""

    generated_at_utc: str
    as_of: str
    data_through: str
    universes_covered: tuple[str, ...]
    predictions: tuple[MarketPredictionPoint, ...]
    doc_mood: dict[str, Any]
    news_mood: dict[str, Any]
    data_health: dict[str, Any]
    summary_text: str
    disclaimer: str = config.DISCLAIMER

    def __post_init__(self) -> None:
        narrate.check_narration(self.summary_text)

    def to_provenance(self, *, retrieved_at: str | None = None) -> dict[str, Any]:
        return build_provenance_record(
            kind="artifact_cell",
            locator={
                "artifact": f"data/{PULSE_FILENAME}",
                "as_of": self.as_of,
                "data_through": self.data_through,
                "universes": list(self.universes_covered),
                "n_predictions": len(self.predictions),
            },
            as_of=self.as_of,
            retrieved_at=retrieved_at or self.generated_at_utc,
            source_tier="published_artifact",
            display_label="published market mood and regime pulse",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at_utc": self.generated_at_utc,
            "as_of": self.as_of,
            "data_through": self.data_through,
            "universes_covered": list(self.universes_covered),
            "predictions": [p.to_dict() for p in self.predictions],
            "doc_mood": dict(self.doc_mood),
            "news_mood": dict(self.news_mood),
            "data_health": dict(self.data_health),
            "summary_text": self.summary_text,
            "disclaimer": self.disclaimer,
            "provenance": self.to_provenance(),
        }


def _resolve_base_data_dir(data_dir: Path | str | None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    if config.UNIVERSE_NAME == "fx":
        return config.DATA_DIR
    return config.ROOT / "data"


def _universe_regimes_path(base_data_dir: Path, uni_name: str) -> Path:
    spec = universes.UNIVERSES.get(uni_name)
    subdir = spec.subdir if spec is not None else ("" if uni_name == "fx" else uni_name)
    return (
        (base_data_dir / subdir / "regimes.parquet")
        if subdir
        else (base_data_dir / "regimes.parquet")
    )


def _read_regimes_projected(path: Path) -> pd.DataFrame:
    """Read only prediction-relevant columns from `regimes.parquet` via Arrow projection."""
    try:
        return pd.read_parquet(path, columns=list(PREDICTION_PARQUET_COLUMNS))
    except Exception as exc:
        log.debug("retrying projected parquet read with schema intersection on %s: %s", path, exc)
        import pyarrow.parquet as pq

        schema_names = set(pq.read_schema(path).names)
        avail = [c for c in PREDICTION_PARQUET_COLUMNS if c in schema_names]
        return pd.read_parquet(path, columns=avail) if avail else pd.read_parquet(path)


def _extract_universe_predictions(
    df: pd.DataFrame,
    uni_name: str,
    as_of_eff: pd.Timestamp | None,
) -> tuple[list[MarketPredictionPoint], str | None]:
    if df.empty or "date" not in df.columns or "pair" not in df.columns:
        return [], None

    dates = pd.to_datetime(df["date"])
    if as_of_eff is not None:
        mask = dates.dt.normalize() <= as_of_eff
        work = df.loc[mask].copy()
        work["_dt"] = dates.loc[mask]
    else:
        work = df.copy()
        work["_dt"] = dates

    if work.empty:
        return [], None

    max_dt_str = str(pd.Timestamp(work["_dt"].max()).date())
    latest_df = work.sort_values("_dt", kind="mergesort").groupby("pair", sort=False).tail(1)
    by_pair = {str(row["pair"]): row for _, row in latest_df.iterrows()}

    known_order = (
        list(universes.UNIVERSES[uni_name].pairs) if uni_name in universes.UNIVERSES else []
    )
    ordered_pairs = [p for p in known_order if p in by_pair]
    extra_pairs = sorted(p for p in by_pair if p not in set(ordered_pairs))

    points: list[MarketPredictionPoint] = []
    for pair_code in [*ordered_pairs, *extra_pairs]:
        row = by_pair[pair_code]
        prob = _opt_float(row.get("regime_prob"), digits=4)
        risk = _opt_float(row.get("change_risk_5d"), digits=4)
        points.append(
            MarketPredictionPoint(
                pair=pair_code,
                universe=uni_name,
                date=str(pd.Timestamp(row["_dt"]).date()),
                regime=str(row.get("regime") or "calm"),
                regime_prob=prob if prob is not None else 0.0,
                change_risk_5d=risk if risk is not None else 0.0,
                risk_lo=_opt_float(row.get("risk_lo"), digits=4),
                risk_hi=_opt_float(row.get("risk_hi"), digits=4),
                anomaly_pct=_opt_float(row.get("anomaly_pct"), digits=1),
                agreement=_opt_int(row.get("agreement")),
                top_drivers=_extract_drivers(row.get("top_drivers")),
            )
        )
    return points, max_dt_str


def _build_pulse_summary(
    *,
    data_through: str,
    universes_covered: Sequence[str],
    predictions: Sequence[MarketPredictionPoint],
    doc_mood: Mapping[str, Any],
    news_mood: Mapping[str, Any],
) -> str:
    """Compose a strictly non-directional, `check_narration`-verified summary sentence."""
    if predictions:
        counts = {"calm": 0, "trend": 0, "chop": 0, "crisis": 0}
        for pt in predictions:
            if pt.regime in counts:
                counts[pt.regime] += 1
        peak_pt = max(predictions, key=lambda p: (p.change_risk_5d, p.pair))
        uni_txt = ", ".join(universes_covered) if universes_covered else "local"
        pred_clause = (
            f"Through {data_through} across {len(predictions)} market readings ({uni_txt}), "
            f"{counts['calm']} are in calm, {counts['trend']} in trend, "
            f"{counts['chop']} in chop, and {counts['crisis']} in crisis regimes "
            f"(peak 5-day change risk {peak_pt.change_risk_5d * 100:.0f}% on {peak_pt.pair})."
        )
    else:
        pred_clause = f"Through {data_through}, 0 scored market regime readings are available."

    comp = doc_mood.get("composite")
    disp_alert = doc_mood.get("dispersion_alert") or {}
    if isinstance(comp, Mapping) and comp.get("mood_index") is not None:
        disp_lvl = str(disp_alert.get("level") or "low")
        disp_val = float(comp.get("policy_dispersion") or 0.0)
        pressure_val = float(comp.get("regime_shift_pressure") or 0.0)
        n_banks = int(comp.get("active_banks") or 0)
        cb_clause = (
            f"Institutional communication mood stands at {float(comp['mood_index']):.1f}/100 "
            f"across {n_banks} active central banks ({disp_lvl} policy dispersion {disp_val:.2f}, "
            f"shift pressure {pressure_val:.2f})."
        )
    else:
        cb_clause = "Institutional communication mood has 0 active central bank readings."

    n_clusters = int(news_mood.get("n_clusters") or 0)
    if n_clusters > 0:
        n_idx = float(news_mood.get("news_mood_index") or 50.0)
        n_press = float(news_mood.get("regime_shift_pressure") or 0.0)
        news_clause = (
            f"Allowlisted macro news mood stands at {n_idx:.1f}/100 across "
            f"{n_clusters} deduplicated stories (shift pressure {n_press:.2f})."
        )
    else:
        news_clause = "Allowlisted macro news has 0 recorded stories in the active window."

    return narrate.check_narration(f"{pred_clause} {cb_clause} {news_clause}")


def write_pulse(
    pulse: RealtimePulse | Mapping[str, Any],
    data_dir: Path | str | None = None,
) -> Path:
    """Atomically write `realtime_pulse.json` under `data_dir` after verifying narration safety."""
    resolved_dir = _resolve_base_data_dir(data_dir)
    payload = pulse.to_dict() if isinstance(pulse, RealtimePulse) else dict(pulse)
    narrate.check_narration(str(payload.get("summary_text") or ""))
    out_path = resolved_dir / PULSE_FILENAME
    return atomic_write_json(
        out_path,
        payload,
        indent=2,
        sort_keys=True,
        trailing_newline=True,
    )


class RealtimeUpdateEngine:
    """Point-in-time safe real-time & daily market mood + predictions update engine."""

    def __init__(
        self,
        data_dir: Path | str | None = None,
        *,
        cb_dir: Path | None = None,
        docs_dir: Path | None = None,
        fetcher: PoliteDocumentFetcher | None = None,
        retriever: HybridRetriever | None = None,
        scorer: DocMoodScorer | None = None,
        http_cache_dir: Path | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.data_dir = _resolve_base_data_dir(data_dir)
        self.cb_dir = Path(cb_dir) if cb_dir is not None else (self.data_dir / "cb")
        self.docs_dir = Path(docs_dir) if docs_dir is not None else (self.data_dir / "docs")
        cache_root = http_cache_dir or (Path(tempfile.gettempdir()) / "fxradar_http_cache")
        self.fetcher = fetcher or PoliteDocumentFetcher(cache_dir=cache_root)
        self._retriever = retriever
        self.scorer = scorer or DocMoodScorer()
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    def _build_retriever(self, *, persist_live: bool) -> HybridRetriever:
        if self._retriever is not None:
            return self._retriever
        return HybridRetriever.from_directories(
            cb_dir=self.cb_dir,
            docs_dir=self.docs_dir,
            persist_dir=self.docs_dir if persist_live else None,
        )

    def _collect_news_items(
        self,
        *,
        news_records: Sequence[DocumentRecord],
        news_hits: Sequence[Any],
        as_of_cutoff: str | date | datetime | pd.Timestamp,
    ) -> list[NewsItem]:
        local_news_docs: list[DocumentRecord] = []
        for candidate_dir in (self.docs_dir, self.docs_dir / "news"):
            if candidate_dir.exists():
                for rec in load_ingested_records(candidate_dir):
                    if rec.source_tier == "financial_news" or rec.doc_type == "financial_news":
                        local_news_docs.append(rec)

        combined_docs = [*local_news_docs, *news_records]
        seen_keys: set[tuple[str, str]] = set()
        seen_urls: set[str] = set()
        items: list[NewsItem] = []

        for rec in combined_docs:
            if not is_record_known_as_of(rec, as_of_cutoff):
                continue
            dedup_key = (rec.institution, rec.sha256)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            if rec.url:
                seen_urls.add(rec.url)
            try:
                items.append(
                    score_news_item(
                        rec.title,
                        rec.text,
                        url=rec.url,
                        published_at=rec.published_at,
                        fetched_at=rec.fetched_at,
                        scorer=self.scorer,
                    )
                )
            except (DisallowedSourceError, ValueError) as exc:
                log.debug("skipping news record %s during mood scoring: %s", rec.doc_id, exc)

        for hit in news_hits:
            hit_url = str(getattr(hit, "url", "") or "").strip()
            if not hit_url or hit_url in seen_urls:
                continue
            hit_title = str(getattr(hit, "title", "") or "").strip()
            hit_passage = str(getattr(hit, "passage", "") or "").strip()
            hit_pub = str(getattr(hit, "published_at", "") or "").strip()
            hit_ret = str(getattr(hit, "retrieved_at", "") or "").strip() or None
            if not hit_title or not hit_pub:
                continue
            try:
                scored_hit = score_news_item(
                    hit_title,
                    hit_passage,
                    url=hit_url,
                    published_at=hit_pub,
                    fetched_at=hit_ret,
                    scorer=self.scorer,
                )
            except (DisallowedSourceError, ValueError) as exc:
                log.debug("skipping search hit %s during news mood scoring: %s", hit_url, exc)
                continue
            seen_urls.add(hit_url)
            items.append(scored_hit)

        return items

    def run_once(
        self,
        *,
        as_of: str | date | datetime | pd.Timestamp | None = None,
        fetch_feeds: bool = False,
        live_news: bool = False,
        allow_live_if_configured: bool = False,
        persist_fetched_docs: bool = False,
        universes_to_load: Sequence[str] = DEFAULT_UNIVERSES,
        in_memory_regimes: Mapping[str, pd.DataFrame] | None = None,
        precomputed_doc_mood: Mapping[str, Any] | None = None,
        news_query: str = DEFAULT_NEWS_QUERY,
        news_days: int = 7,
        news_top_k: int = 8,
        reference_now: datetime | None = None,
    ) -> RealtimePulse:
        """Compute one complete `RealtimePulse` across universes, official docs, and macro news."""
        now_utc = (reference_now or self._now_fn()).astimezone(UTC)
        generated_at_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        historical = is_historical_as_of(as_of, reference_now=now_utc)

        as_of_eff: pd.Timestamp | None = None
        explicit_as_of_str: str | None = None
        if as_of is not None:
            instant, eff_day = parse_as_of_cutoff(as_of)
            as_of_eff = eff_day
            explicit_as_of_str = (
                instant.replace(microsecond=0).isoformat()
                if instant is not None
                and isinstance(as_of, (datetime, str))
                and ("T" in str(as_of) or isinstance(as_of, datetime))
                else str(eff_day.date())
            )

        # 1. Column-projected regime & 5-day change-risk predictions across available universes
        covered_unis: list[str] = []
        all_points: list[MarketPredictionPoint] = []
        uni_max_dates: dict[str, str] = {}

        for uni_name in universes_to_load:
            mem_df = in_memory_regimes.get(uni_name) if in_memory_regimes is not None else None
            if mem_df is not None:
                avail_cols = [c for c in PREDICTION_PARQUET_COLUMNS if c in mem_df.columns]
                reg_df = mem_df[avail_cols] if avail_cols else mem_df
            else:
                reg_path = _universe_regimes_path(self.data_dir, uni_name)
                if not reg_path.exists():
                    continue
                reg_df = _read_regimes_projected(reg_path)

            pts, uni_dt = _extract_universe_predictions(reg_df, uni_name, as_of_eff)
            if pts and uni_dt is not None:
                covered_unis.append(uni_name)
                all_points.extend(pts)
                uni_max_dates[uni_name] = uni_dt

        if "fx" in uni_max_dates:
            data_through = uni_max_dates["fx"]
        elif uni_max_dates:
            data_through = max(uni_max_dates.values())
        elif as_of_eff is not None:
            data_through = str(as_of_eff.date())
        else:
            data_through = effective_date_iso(now_utc)

        resolved_as_of = explicit_as_of_str or data_through
        cutoff_for_docs: str | date | datetime | pd.Timestamp = (
            as_of if as_of is not None else resolved_as_of
        )

        # 2. Optional official central-bank feed refresh (strictly blocked on historical `as_of`)
        fetched_official: list[DocumentRecord] = []
        if fetch_feeds and not historical:
            try:
                fetched_official = ingest_feeds(
                    fetcher=self.fetcher,
                    docs_dir=self.docs_dir if persist_fetched_docs else None,
                )
            except Exception as exc:
                log.warning("official feed refresh degraded to local corpus: %s", exc)
        elif fetch_feeds and historical:
            log.debug("blocking live feed ingestion for historical as_of=%s", resolved_as_of)

        # 3. Institutional communication mood briefing (`summarize_mood_briefing`)
        if precomputed_doc_mood is not None and not fetch_feeds and as_of is None:
            doc_mood_dict = dict(precomputed_doc_mood)
        else:
            local_docs = load_all_documents(
                cb_dir=self.cb_dir,
                docs_dir=self.docs_dir,
                as_of=cutoff_for_docs,
            )
            merged_official: list[DocumentRecord] = []
            seen_doc_keys: set[tuple[str, str]] = set()
            for rec in [*local_docs, *fetched_official]:
                if rec.source_tier != "official_institution" or rec.doc_type == "financial_news":
                    continue
                if not is_record_known_as_of(rec, cutoff_for_docs):
                    continue
                key = (rec.institution, rec.sha256)
                if key in seen_doc_keys:
                    continue
                seen_doc_keys.add(key)
                merged_official.append(rec)

            briefing = summarize_mood_briefing(
                merged_official,
                as_of=cutoff_for_docs,
                scorer=self.scorer,
            )
            doc_mood_dict = briefing.to_dict()

        # 4. Allow-listed macro news retrieval & deduplicated mood (`HybridRetriever` + `summarize_news_mood`)
        retriever = self._build_retriever(persist_live=persist_fetched_docs and not historical)
        tavily_ready = bool(getattr(getattr(retriever, "tavily", None), "is_configured", False))
        want_live = bool(live_news) or (bool(allow_live_if_configured) and tavily_ready)
        effective_live = bool(want_live and not historical)

        news_res = retriever.retrieve_news(
            news_query,
            as_of=as_of,
            days=news_days,
            top_k=news_top_k,
            live=effective_live,
            reference_now=now_utc,
        )
        diag_dict = news_res.diagnostics.to_dict()
        if (live_news or allow_live_if_configured) and historical:
            diag_dict["live_blocked_reason"] = "historical_as_of"
        elif allow_live_if_configured and not live_news and not tavily_ready:
            diag_dict["live_blocked_reason"] = "missing_api_key"

        news_items = self._collect_news_items(
            news_records=news_res.records,
            news_hits=news_res.hits,
            as_of_cutoff=cutoff_for_docs,
        )
        news_snapshot = summarize_news_mood(news_items, as_of=cutoff_for_docs)
        news_mood_dict = {
            **news_snapshot.to_dict(),
            "retrieval_diagnostics": diag_dict,
        }
        if persist_fetched_docs and not historical and (fetch_feeds or effective_live):
            atomic_write_json(
                self.docs_dir / "news_mood_summary.json",
                news_mood_dict,
                indent=2,
                sort_keys=True,
                trailing_newline=True,
            )

        # 5. External data freshness & schema diagnostics (`diagnose_all`)
        health_as_of = str(as_of_eff.date()) if as_of_eff is not None else data_through
        data_health = diagnose_all(data_dir=self.data_dir, as_of=health_as_of)

        summary_text = _build_pulse_summary(
            data_through=data_through,
            universes_covered=covered_unis,
            predictions=all_points,
            doc_mood=doc_mood_dict,
            news_mood=news_mood_dict,
        )

        return RealtimePulse(
            generated_at_utc=generated_at_utc,
            as_of=resolved_as_of,
            data_through=data_through,
            universes_covered=tuple(covered_unis),
            predictions=tuple(all_points),
            doc_mood=doc_mood_dict,
            news_mood=news_mood_dict,
            data_health=data_health,
            summary_text=summary_text,
            disclaimer=config.DISCLAIMER,
        )

    def write_pulse(
        self,
        pulse: RealtimePulse | Mapping[str, Any],
        data_dir: Path | str | None = None,
    ) -> Path:
        """Persist `pulse` atomically to `<data_dir>/realtime_pulse.json`."""
        return write_pulse(pulse, data_dir=data_dir or self.data_dir)

    def run_loop(
        self,
        interval_s: float = 900.0,
        max_iterations: int | None = None,
        stop_event: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        *,
        write: bool = False,
        fetch_feeds: bool = False,
        live_news: bool = False,
        allow_live_if_configured: bool = False,
        persist_fetched_docs: bool = False,
        on_pulse: Callable[[RealtimePulse], None] | None = None,
    ) -> list[RealtimePulse]:
        """Continuously refresh `RealtimePulse` on `interval_s` cadence until stopped."""
        if interval_s < 0:
            raise ValueError(f"interval_s must be >= 0, got {interval_s}")
        if max_iterations is not None and max_iterations < 0:
            raise ValueError(f"max_iterations must be >= 0, got {max_iterations}")
        if max_iterations == 0:
            return []

        history: list[RealtimePulse] = []
        iteration = 0
        max_retained = 256

        while True:
            if stop_event is not None and stop_event.is_set():
                break

            pulse = self.run_once(
                fetch_feeds=fetch_feeds,
                live_news=live_news,
                allow_live_if_configured=allow_live_if_configured,
                persist_fetched_docs=persist_fetched_docs,
            )
            if write:
                self.write_pulse(pulse)
            if on_pulse is not None:
                on_pulse(pulse)

            history.append(pulse)
            if max_iterations is None and len(history) > max_retained:
                del history[: len(history) - max_retained]

            iteration += 1
            if max_iterations is not None and iteration >= max_iterations:
                break
            if stop_event is not None and stop_event.is_set():
                break

            if stop_event is not None and sleep_fn is time.sleep:
                if stop_event.wait(timeout=interval_s):
                    break
            else:
                sleep_fn(interval_s)

        return history


def stage(ctx: dict[str, Any], *, data_dir: Path | None = None) -> None:
    """Offline-safe daily pipeline stage registering deferred atomic write of `realtime_pulse.json`."""
    resolved_dir = _resolve_base_data_dir(data_dir)
    in_mem: dict[str, pd.DataFrame] = {}
    if isinstance(ctx.get("regimes"), pd.DataFrame):
        in_mem[config.UNIVERSE_NAME] = ctx["regimes"]

    engine = RealtimeUpdateEngine(data_dir=resolved_dir)
    pulse = engine.run_once(
        fetch_feeds=False,
        live_news=False,
        allow_live_if_configured=False,
        persist_fetched_docs=False,
        in_memory_regimes=in_mem or None,
        precomputed_doc_mood=ctx.get("doc_mood_summary"),
    )
    payload = pulse.to_dict()
    ctx["realtime_pulse"] = payload
    ctx.setdefault("extra_writers", {})[PULSE_FILENAME] = lambda c, d=resolved_dir: write_pulse(
        c["realtime_pulse"], data_dir=d
    )
    log.info(
        "realtime: %d predictions across %s (as_of=%s)",
        len(pulse.predictions),
        ",".join(pulse.universes_covered) or "none",
        pulse.as_of,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m fxradar.realtime",
        description="Automatic real-time & daily market mood + predictions update engine.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="run a single update pass and exit",
    )
    parser.add_argument(
        "--live-news",
        action="store_true",
        default=False,
        help="query allow-listed live Tavily macro/FX news when non-historical",
    )
    parser.add_argument(
        "--fetch-feeds",
        action="store_true",
        default=False,
        help="politely refresh allow-listed official central-bank RSS/Atom feeds",
    )
    parser.add_argument(
        "--allow-live-if-configured",
        action="store_true",
        default=False,
        help="enable allow-listed live news automatically when TAVILY_API_KEY is present",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        default=False,
        help="atomically write data/realtime_pulse.json (and fetched docs when enabled)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="override base data directory (defaults to fxradar.config.DATA_DIR)",
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="point-in-time cutoff date or ISO timestamp (blocks live network if historical)",
    )
    parser.add_argument(
        "--interval-s",
        type=float,
        default=900.0,
        help="polling interval in seconds when running in loop mode (default: 900)",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="maximum loop iterations when --once is not set",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="emit structured JSON output",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    engine = RealtimeUpdateEngine(data_dir=args.data_dir)
    persist_docs = bool(
        args.write and (args.fetch_feeds or args.live_news or args.allow_live_if_configured)
    )

    if args.once or args.as_of is not None:
        pulse = engine.run_once(
            as_of=args.as_of,
            fetch_feeds=bool(args.fetch_feeds),
            live_news=bool(args.live_news),
            allow_live_if_configured=bool(args.allow_live_if_configured),
            persist_fetched_docs=persist_docs,
        )
        out_path: Path | None = None
        if args.write:
            out_path = engine.write_pulse(pulse)
        if args.json:
            print(json.dumps(pulse.to_dict(), indent=2, sort_keys=True))
        else:
            print(pulse.summary_text)
            if out_path is not None:
                print(f"wrote {out_path}")
        return 0

    pulses = engine.run_loop(
        interval_s=float(args.interval_s),
        max_iterations=args.max_iterations,
        write=bool(args.write),
        fetch_feeds=bool(args.fetch_feeds),
        live_news=bool(args.live_news),
        allow_live_if_configured=bool(args.allow_live_if_configured),
        persist_fetched_docs=persist_docs,
    )
    if pulses:
        last = pulses[-1]
        if args.json:
            print(json.dumps(last.to_dict(), indent=2, sort_keys=True))
        else:
            print(last.summary_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
