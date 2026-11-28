"""Parametric-memory wall for post-deploy live neural/LLM document scoring (`live_scorers.py`).

Constitutional rule (Phase 29/30):
Pretrained models (`ProsusAI/finbert`, frontier LLMs) carry post-publication market reactions in
their weights. Scoring any document published prior to `DEPLOY_DATE` (`2026-08-17`) is forbidden.
`assert_live_only` runs BEFORE any heavy library (`transformers`, `torch`, `anthropic`) is imported
or any scorer callable is invoked.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fxradar import cb_finbert, cb_llm
from fxradar.cb_finbert import LiveOnlyError
from fxradar.cb_llm import GateClosedError
from fxradar.cb_text import DEPLOY_DATE
from fxradar.docs.schema import DocumentRecord, effective_date, parse_aware_datetime

__all__ = [
    "DEPLOY_DATE",
    "GateClosedError",
    "LiveFinBertReading",
    "LiveLlmReading",
    "LiveOnlyError",
    "assert_live_only",
    "live_gate_status",
    "score_live_finbert",
    "score_live_llm",
]


@dataclass(frozen=True)
class LiveFinBertReading:
    """Typed receipt for one post-deploy FinBERT document score."""

    doc_id: str
    institution: str
    published_at: str
    sha256: str
    model_id: str
    revision: str
    n_chunks: int
    p_positive: float
    p_negative: float
    p_neutral: float
    finbert_tone: float
    scored_at_utc: str


@dataclass(frozen=True)
class LiveLlmReading:
    """Typed receipt for one gated post-deploy Stage-2 LLM document score."""

    doc_id: str
    institution: str
    published_at: str
    sha256: str
    hawkishness: float
    uncertainty: float
    prompt_version: str
    model: str


def _extract_pub_info(
    item: DocumentRecord | Mapping[str, Any] | str | datetime | date,
) -> tuple[str, date, date]:
    """Return `(label, local_pub_date, ny_effective_date)` for live-only verification."""
    if isinstance(item, DocumentRecord):
        return item.doc_id, item.pub_date, item.effective_timestamp.date()
    if isinstance(item, Mapping):
        pub_raw = str(item["published_at"])
        dt = parse_aware_datetime(pub_raw)
        label = str(item.get("doc_id") or item.get("bank") or item.get("institution") or "doc")
        return label, dt.date(), effective_date(dt).date()
    if isinstance(item, datetime):
        dt = parse_aware_datetime(item)
        return dt.isoformat(), dt.date(), effective_date(dt).date()
    if isinstance(item, date):
        return item.isoformat(), item, item
    if isinstance(item, str):
        text = item.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            d = date.fromisoformat(text)
            return text, d, d
        dt = parse_aware_datetime(text)
        return text, dt.date(), effective_date(dt).date()
    raise TypeError(f"unsupported input to assert_live_only: {type(item).__name__}")


def assert_live_only(
    target: (
        DocumentRecord
        | Mapping[str, Any]
        | str
        | datetime
        | date
        | Iterable[DocumentRecord | Mapping[str, Any] | str | datetime | date]
    ),
    *,
    deploy_date: date = DEPLOY_DATE,
) -> None:
    """Raise `LiveOnlyError` if ANY item predates `deploy_date` (`2026-08-17`).

    Must execute BEFORE importing `transformers`, `torch`, or `anthropic`.
    """
    if isinstance(target, (DocumentRecord, Mapping, str, datetime, date)):
        items = [target]
    else:
        items = list(target)

    violations: list[tuple[str, str]] = []
    for item in items:
        label, pub_d, eff_d = _extract_pub_info(item)
        if pub_d < deploy_date or eff_d < deploy_date:
            violations.append((label, pub_d.isoformat()))

    if violations:
        raise LiveOnlyError(
            f"parametric-memory wall: refusing to score {len(violations)} pre-deploy document(s) "
            f"(deploy_date={deploy_date.isoformat()}): {violations[:5]}"
        )


def _to_cb_dict(doc: DocumentRecord | Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    if isinstance(doc, DocumentRecord):
        return doc.doc_id, doc.to_cb_doc()
    rec = DocumentRecord.from_dict(doc)
    return rec.doc_id, rec.to_cb_doc()


def score_live_finbert(
    docs: Iterable[DocumentRecord | Mapping[str, Any]],
    *,
    deploy_date: date = DEPLOY_DATE,
    scorer: Callable[[str], dict[str, float]] | None = None,
    out_path: Path = cb_finbert.SCORES_PATH,
) -> list[LiveFinBertReading]:
    """Score post-deploy documents with pinned FinBERT (`assert_live_only` enforced first)."""
    doc_list = list(docs)
    assert_live_only(doc_list, deploy_date=deploy_date)
    if not doc_list:
        return []

    id_by_sha: dict[str, str] = {}
    cb_dicts: list[dict[str, Any]] = []
    for item in doc_list:
        doc_id, cb_doc = _to_cb_dict(item)
        id_by_sha[str(cb_doc["sha256"])] = doc_id
        cb_dicts.append(cb_doc)

    raw_results = cb_finbert.score_live(
        cb_dicts,
        deploy_date=deploy_date,
        scorer=scorer,
        out_path=out_path,
    )
    return [
        LiveFinBertReading(
            doc_id=id_by_sha.get(str(r["sha256"]), f"{r['bank']}_{r['date']}"),
            institution=str(r["bank"]),
            published_at=str(r["published_at"]),
            sha256=str(r["sha256"]),
            model_id=str(r["model_id"]),
            revision=str(r["revision"]),
            n_chunks=int(r["n_chunks"]),
            p_positive=float(r["p_positive"]),
            p_negative=float(r["p_negative"]),
            p_neutral=float(r["p_neutral"]),
            finbert_tone=float(r["finbert_tone"]),
            scored_at_utc=str(r["scored_at_utc"]),
        )
        for r in raw_results
    ]


def live_gate_status(
    docs: Iterable[DocumentRecord | Mapping[str, Any]] | None = None,
    *,
    deploy_date: date = DEPLOY_DATE,
    effect_ok: bool | None = None,
) -> dict[str, Any]:
    """Inspect the Stage-2 LLM gate status without invoking any model."""
    if docs is None:
        counts = cb_llm.live_counts(deploy_date=deploy_date)
    else:
        cb_dicts = [_to_cb_dict(d)[1] for d in docs]
        counts = cb_llm.live_counts(cb_dicts, deploy_date=deploy_date)
    return cb_llm.gate_status(counts, effect_ok=effect_ok)


def score_live_llm(
    doc: DocumentRecord | Mapping[str, Any],
    *,
    deploy_date: date = DEPLOY_DATE,
    client: Any = None,
    gate: dict[str, Any] | None = None,
    api_key: str | None = None,
    receipts_path: Path = cb_llm.RECEIPTS_PATH,
    ops_path: Path = cb_llm.OPS_LOG_PATH,
) -> LiveLlmReading | None:
    """Score one post-deploy document via gated Stage-2 LLM (`assert_live_only` enforced first)."""
    assert_live_only(doc, deploy_date=deploy_date)
    doc_id, cb_doc = _to_cb_dict(doc)
    parsed = cb_llm.score_live(
        cb_doc,
        client=client,
        deploy_date=deploy_date,
        gate=gate,
        api_key=api_key,
        receipts_path=receipts_path,
        ops_path=ops_path,
    )
    if parsed is None:
        return None
    return LiveLlmReading(
        doc_id=doc_id,
        institution=str(cb_doc["bank"]),
        published_at=str(cb_doc["published_at"]),
        sha256=str(cb_doc["sha256"]),
        hawkishness=float(parsed["hawkishness"]),
        uncertainty=float(parsed["uncertainty"]),
        prompt_version=cb_llm.PROMPT_VERSION,
        model=cb_llm.MODEL,
    )
