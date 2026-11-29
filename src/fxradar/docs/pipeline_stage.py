"""Offline-safe atomic daily pipeline stage for `fxradar.docs` (`pipeline_stage.py`).

Follows `pipelines/run_daily.py` Rule 8 invariants:
1. Computes `doc_mood.parquet` (point-in-time daily `PANEL_COLUMNS`) and `doc_mood_summary.json`
   (latest `MoodBriefing` + provenance receipts) strictly in memory from local `data/cb/` +
   `data/docs/` artifacts without touching the network.
2. Registers deferred crash-safe atomic writers (`fxradar.external.atomic`) in `ctx["extra_writers"]`
   so `data/` is untouched if any upstream or downstream stage fails.
3. Never touches sacred artifacts (`models/`, `data/ledger*`, `data/lexicon/*`).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fxradar import cb_text, config
from fxradar.docs.briefing import summarize_mood_briefing
from fxradar.docs.ingest import DOCS_DIR, load_all_documents
from fxradar.docs.mood import DocMoodScorer, build_market_mood_panel
from fxradar.external.atomic import atomic_write_json, atomic_write_parquet

log = logging.getLogger(__name__)

DOC_MOOD_PARQUET_PATH = config.DATA_DIR / "doc_mood.parquet"
DOC_MOOD_SUMMARY_PATH = config.DATA_DIR / "doc_mood_summary.json"


def write_doc_mood_parquet(panel: pd.DataFrame, path: Path = DOC_MOOD_PARQUET_PATH) -> Path:
    """Atomically write the daily point-in-time document mood panel parquet."""
    return atomic_write_parquet(path, panel, index=False)


def write_doc_mood_summary(summary: dict[str, Any], path: Path = DOC_MOOD_SUMMARY_PATH) -> Path:
    """Atomically write the latest cross-institution mood briefing JSON."""
    return atomic_write_json(path, summary, indent=1, sort_keys=True, trailing_newline=True)


def stage(
    ctx: dict[str, Any],
    *,
    cb_dir: Path | None = None,
    docs_dir: Path | None = None,
    parquet_path: Path | None = None,
    summary_path: Path | None = None,
) -> None:
    """Daily pipeline stage: score local official docs, build daily panel & briefing, register writers."""
    resolved_cb = cb_dir or (
        config.DATA_DIR / "cb" if (config.DATA_DIR / "cb").exists() else cb_text.CB_DIR
    )
    resolved_docs = docs_dir or DOCS_DIR
    out_parquet = parquet_path or DOC_MOOD_PARQUET_PATH
    out_summary = summary_path or DOC_MOOD_SUMMARY_PATH

    docs = load_all_documents(cb_dir=resolved_cb, docs_dir=resolved_docs)
    if "features" in ctx and len(ctx["features"]):
        dates = pd.to_datetime(ctx["features"]["date"].unique())
    elif "regimes" in ctx and len(ctx["regimes"]):
        dates = pd.to_datetime(ctx["regimes"]["date"].unique())
    elif docs:
        min_d = min(d.effective_timestamp for d in docs)
        max_d = max(d.effective_timestamp for d in docs)
        dates = pd.bdate_range(min_d, max_d)
    else:
        dates = pd.DatetimeIndex([])

    scorer = DocMoodScorer()
    panel = build_market_mood_panel(docs, dates, scorer=scorer)
    as_of_date = str(pd.Timestamp(dates.max()).date()) if len(dates) else None
    briefing = summarize_mood_briefing(docs, as_of=as_of_date, scorer=scorer)

    summary_payload: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **briefing.to_dict(),
    }

    ctx["doc_mood"] = panel
    ctx["doc_mood_summary"] = summary_payload
    writers = ctx.setdefault("extra_writers", {})
    writers["doc_mood.parquet"] = lambda c, p=out_parquet: write_doc_mood_parquet(c["doc_mood"], p)
    writers["doc_mood_summary.json"] = lambda c, p=out_summary: write_doc_mood_summary(
        c["doc_mood_summary"], p
    )
    log.info(
        "doc_mood: %d docs -> %d panel rows, as_of=%s",
        len(docs),
        len(panel),
        briefing.as_of,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ctx: dict[str, Any] = {}
    if config.FEATURES_PATH.exists():
        ctx["features"] = pd.read_parquet(config.FEATURES_PATH, columns=["date"])
    stage(ctx)
    for writer in ctx["extra_writers"].values():
        writer(ctx)
    print(
        f"wrote {DOC_MOOD_PARQUET_PATH.name} ({len(ctx['doc_mood'])} rows) "
        f"and {DOC_MOOD_SUMMARY_PATH.name} (as_of={ctx['doc_mood_summary']['as_of']})"
    )


if __name__ == "__main__":
    main()
