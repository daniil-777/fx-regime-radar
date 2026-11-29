"""Command-line interface (`fxradar` / `python -m fxradar`).

Subcommands (every subcommand supports `--json` and `--data-dir`):
* `status`        — latest regimes, overall stability, data_through, live ledger summary
* `mood`          — latest institutional document mood index, dispersion, per-bank tone & surprise
* `docs search`   — deterministic point-in-time hybrid search over official policy documents
* `ask`           — grounded Q&A across 23 markets, archive/ledger, exposure risk, and official docs
* `diagnose-data` — external series staleness, release-lag, and schema health diagnostics
* `verify-ledger` — cryptographic SHA-256 hash-chain verification of the forward-test ledger
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fxradar

_LEDGER_V1_FIELDS = [
    "date",
    "pair",
    "regime",
    "change_risk_5d",
    "anomaly_pct",
    "model_version",
    "recorded_at_utc",
]
_LEDGER_V2_FIELDS = [
    "date",
    "pair",
    "regime",
    "p_calm",
    "p_trend",
    "p_chop",
    "p_crisis",
    "change_risk_5d",
    "risk_lo",
    "risk_hi",
    "conformal_q",
    "anomaly_pct",
    "bocpd_run_length",
    "bocpd_p_change_5d",
    "vote_hmm",
    "vote_bocpd",
    "vote_vol",
    "agreement",
    "model_version",
    "git_sha",
    "schema",
    "correction_of",
    "recorded_at_utc",
]
_LEDGER_GENESIS = "0" * 64


def _resolve_data_dir(raw: str | Path | None) -> Path:
    if raw is not None:
        return Path(raw)
    from fxradar import config  # noqa: PLC0415

    return config.DATA_DIR


def _emit(payload: dict[str, Any], *, as_json: bool, human_lines: Sequence[str]) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    else:
        print("\n".join(human_lines))


def _verify_jsonl_chain(path: Path) -> tuple[bool, str, int]:
    """Pure-stdlib SHA-256 chain verifier over `ledger.jsonl`."""
    prev = _LEDGER_GENESIS
    n_rows = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        fields = _LEDGER_V1_FIELDS if row.get("schema") in (None, 1) else _LEDGER_V2_FIELDS
        payload = json.dumps({c: row.get(c) for c in fields}, sort_keys=True)
        expect = hashlib.sha256(f"{prev}|{payload}".encode()).hexdigest()
        if row.get("prev_hash", prev) != prev or row.get("row_hash") != expect:
            return False, prev, n_rows
        prev = str(row["row_hash"])
        n_rows += 1
    return True, prev, n_rows


def _cmd_status(args: argparse.Namespace) -> int:
    import pandas as pd  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    adv_path = data_dir / "advisor.json"
    reg_path = data_dir / "regimes.parquet"
    live_path = data_dir / "live_record.json"
    jsonl_path = data_dir / "ledger.jsonl"

    adv_doc = json.loads(adv_path.read_text(encoding="utf-8")) if adv_path.exists() else {}
    live_doc = json.loads(live_path.read_text(encoding="utf-8")) if live_path.exists() else {}

    pairs_rows: list[dict[str, Any]] = []
    data_through = str(adv_doc.get("as_of") or "")
    if reg_path.exists():
        reg = pd.read_parquet(reg_path)
        if len(reg):
            max_dt = reg["date"].max()
            data_through = str(pd.Timestamp(max_dt).date())
            latest = reg[reg["date"] == max_dt].sort_values("pair")
            for row in latest.to_dict("records"):
                pairs_rows.append(
                    {
                        "pair": str(row["pair"]),
                        "regime": str(row["regime"]),
                        "change_risk_5d": round(float(row.get("change_risk_5d") or 0.0), 4),
                        "risk_lo": round(float(row.get("risk_lo") or 0.0), 4),
                        "risk_hi": round(float(row.get("risk_hi") or 0.0), 4),
                        "anomaly_pct": round(float(row.get("anomaly_pct") or 0.0), 1),
                    }
                )
    elif adv_doc.get("markets"):
        for pair, blk in sorted(adv_doc["markets"].items()):
            pairs_rows.append(
                {
                    "pair": str(pair),
                    "regime": str(blk.get("regime") or "calm"),
                    "change_risk_5d": round(float(blk.get("change_risk_5d") or 0.0), 4),
                    "risk_lo": 0.0,
                    "risk_hi": 0.0,
                    "anomaly_pct": round(float(blk.get("anomaly_pct") or 0.0), 1),
                }
            )

    chain_ok = bool(live_doc.get("chain_ok", False))
    n_forecasts = int(live_doc.get("n_forecasts") or 0)
    if jsonl_path.exists() and not live_doc:
        chain_ok, _, n_forecasts = _verify_jsonl_chain(jsonl_path)

    ledger_info = {
        "status": str(live_doc.get("status") or ("verified" if chain_ok else "unavailable")),
        "model_version": live_doc.get("model_version"),
        "since": live_doc.get("since"),
        "through": live_doc.get("through"),
        "days_recorded": int(live_doc.get("days_recorded") or 0),
        "n_forecasts": n_forecasts,
        "n_resolved": int(live_doc.get("n_resolved") or 0),
        "chain_ok": chain_ok,
    }
    stability = adv_doc.get("overall_stability")
    word = adv_doc.get("overall_word")

    payload = {
        "version": fxradar.__version__,
        "data_through": data_through or "unknown",
        "overall_stability": stability,
        "overall_word": word,
        "pairs": pairs_rows,
        "ledger": ledger_info,
    }

    stab_str = f"{stability}/100 ({word})" if stability is not None else "unavailable"
    lines = [
        f"FX Regime Radar v{fxradar.__version__} · data through {payload['data_through']} · stability {stab_str}",
    ]
    for p in pairs_rows:
        lines.append(
            f"  {p['pair']:<8} regime={p['regime']:<7} "
            f"change_risk_5d={p['change_risk_5d'] * 100:5.1f}% "
            f"[{p['risk_lo'] * 100:4.1f}%..{p['risk_hi'] * 100:4.1f}%] "
            f"siren={p['anomaly_pct']:4.0f}"
        )
    lines.append(
        f"Ledger: {ledger_info['n_forecasts']} forecasts ({ledger_info['n_resolved']} resolved, "
        f"{ledger_info['days_recorded']} days) · chain_ok={ledger_info['chain_ok']}"
    )
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _build_fallback_mood_briefing(
    docs: Sequence[Any],
    comp: Any,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Deterministic cross-bank briefing payload used when `fxradar.docs.briefing` is not present."""
    from fxradar.docs.mood import DocMoodScorer  # noqa: PLC0415
    from fxradar.docs.understand import chunk_document, extract_facts  # noqa: PLC0415

    scorer = DocMoodScorer()
    latest_by_inst: dict[str, Any] = {}
    for rec in docs:
        prev = latest_by_inst.get(rec.institution)
        if prev is None or rec.published_at >= prev.published_at:
            latest_by_inst[rec.institution] = rec

    institutions_out: dict[str, Any] = {}
    for inst in sorted(latest_by_inst):
        rec = latest_by_inst[inst]
        rdg = scorer.score_document(rec)
        chunks = chunk_document(rec, max_chars=450, include_boilerplate=False)
        facts = [
            {
                "fact_type": f.fact_type,
                "value": f.value,
                "unit": f.unit,
                "raw_span": f.raw_span,
                "section_type": f.section_type,
            }
            for f in extract_facts(rec)
        ]
        institutions_out[inst] = {
            "doc_id": rec.doc_id,
            "published_at": rec.published_at,
            "stance_label": rdg.stance_label,
            "tone": round(rdg.tone, 4),
            "uncertainty": round(rdg.uncertainty, 4),
            "stress_score": round(rdg.stress_score, 4),
            "lead_passage": chunks[0].passage if chunks else "",
            "sha256": rec.sha256,
            "facts": facts,
        }

    disp = float(comp.policy_dispersion) if comp is not None else 0.0
    alert = "elevated_dispersion" if disp >= 0.35 else "aligned"
    summary_text = (
        f"As of {comp.date if comp is not None else (as_of or 'unknown')}, institutional document "
        f"mood index is {comp.mood_index:.1f}/100 with cross-bank policy dispersion {disp:.3f} "
        f"({alert.replace('_', ' ')})."
        if comp is not None
        else "No active central-bank mood composite available."
    )
    return {
        "as_of": comp.date if comp is not None else as_of,
        "dispersion_alert": alert,
        "summary_text": summary_text,
        "summary": summary_text,
        "institutions": institutions_out,
    }


def _cmd_mood(args: argparse.Namespace) -> int:
    import pandas as pd  # noqa: PLC0415

    from fxradar.docs.ingest import coerce_as_of_date, load_all_documents  # noqa: PLC0415
    from fxradar.docs.mood import build_market_mood_panel, latest_market_mood  # noqa: PLC0415
    from fxradar.docs.schema import effective_date  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    all_docs = load_all_documents(
        cb_dir=data_dir / "cb",
        docs_dir=data_dir / "docs",
    )
    if args.as_of:
        ao_txt = args.as_of.strip()
        if "T" in ao_txt or " " in ao_txt:
            parsed_dt = datetime.fromisoformat(ao_txt.replace("Z", "+00:00"))
            if parsed_dt.tzinfo is None:
                parsed_dt = parsed_dt.replace(tzinfo=UTC)
            docs = [d for d in all_docs if d.pub_datetime <= parsed_dt]
            target_ts = effective_date(parsed_dt)
        else:
            target_ts = coerce_as_of_date(ao_txt)
            docs = [d for d in all_docs if d.effective_timestamp <= target_ts]
    else:
        docs = all_docs
        target_ts = pd.Timestamp("1970-01-01")

    if not docs:
        payload: dict[str, Any] = {
            "status": "empty",
            "n_documents": 0,
            "composite": None,
        }
        _emit(
            payload,
            as_json=bool(args.json),
            human_lines=["Institutional document mood: no documents found."],
        )
        return 0

    if not args.as_of:
        reg_path = data_dir / "regimes.parquet"
        max_doc_ts = max(r.effective_timestamp for r in docs)
        if reg_path.exists():
            reg = pd.read_parquet(reg_path, columns=["date"])
            max_reg_ts = pd.Timestamp(reg["date"].max()).normalize() if len(reg) else max_doc_ts
            target_ts = max(max_doc_ts, max_reg_ts)
        else:
            target_ts = max_doc_ts

    panel = build_market_mood_panel(docs, [target_ts])
    comp = latest_market_mood(panel)
    comp_dict = comp.to_dict() if comp is not None else {}
    payload = {
        "status": "ok" if comp is not None else "empty",
        "n_documents": len(docs),
        **comp_dict,
    }

    briefing_dict: dict[str, Any] | None = None
    if getattr(args, "briefing", False):
        try:
            from fxradar.docs.briefing import summarize_mood_briefing  # noqa: PLC0415

            raw_brief = summarize_mood_briefing(docs, as_of=args.as_of)
            if hasattr(raw_brief, "to_dict"):
                briefing_dict = raw_brief.to_dict()
            elif isinstance(raw_brief, dict):
                briefing_dict = dict(raw_brief)
            else:
                briefing_dict = {"summary": str(raw_brief)}
        except ImportError:
            briefing_dict = _build_fallback_mood_briefing(docs, comp, as_of=args.as_of)
        payload["briefing"] = briefing_dict

    if comp is None:
        lines = [f"Institutional document mood ({len(docs)} docs): no active reading."]
    else:
        lines = [
            f"Institutional Document Mood · as of {comp.date} ({comp.active_banks} active banks, {len(docs)} docs)",
            f"  mood_index={comp.mood_index:.1f}/100  policy_dispersion={comp.policy_dispersion:.3f}  "
            f"uncertainty_pulse={comp.uncertainty_pulse:.4f}  regime_shift_pressure={comp.regime_shift_pressure:.3f}",
        ]
        surp_map = dict(comp.bank_surprises)
        for bank, tone in comp.bank_tones:
            surp = surp_map.get(bank)
            surp_txt = f"{surp:+.3f}" if surp is not None else "n/a"
            lines.append(f"  {bank:<5} tone={tone:+.3f}  surprise={surp_txt}")
        if briefing_dict is not None:
            summary_line = str(
                briefing_dict.get("summary_text")
                or briefing_dict.get("summary")
                or briefing_dict.get("text")
                or briefing_dict.get("headline")
                or ""
            )
            if summary_line:
                lines.append(f"  briefing: {summary_line}")
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _cmd_docs_search(args: argparse.Namespace) -> int:
    from fxradar.docs.retriever import HybridRetriever  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    retriever = HybridRetriever.from_directories(
        cb_dir=data_dir / "cb",
        docs_dir=data_dir / "docs",
    )
    res = retriever.retrieve(
        args.query or "",
        institution=args.institution,
        doc_type=args.doc_type,
        section=args.section,
        window=getattr(args, "window", None),
        as_of=args.as_of,
        top_k=args.k,
        live=bool(getattr(args, "live", False)),
        include_news=bool(getattr(args, "include_news", False)),
        expand_query=not bool(getattr(args, "no_expand", False)),
    )
    hits = list(res.hits)
    payload = {
        "query": args.query or "",
        "institution": args.institution,
        "as_of": args.as_of,
        "count": len(hits),
        "hits": [h.to_dict() for h in hits],
        "diagnostics": res.diagnostics.to_dict(),
    }

    lines = [
        f"Document search: {len(hits)} hit(s) for {args.query!r}"
        + (f" (institution={args.institution})" if args.institution else "")
        + (f" (as_of={args.as_of})" if args.as_of else "")
        + f" [mode={res.diagnostics.mode}]"
    ]
    for h in hits:
        mood_str = h.mood.chip_text if h.mood is not None else "n/a"
        snippet = h.passage.replace("\n", " ")
        if len(snippet) > 180:
            snippet = snippet[:177] + "..."
        lines.append(
            f"  [{h.rank}] {h.institution} · {h.published_at[:10]} · {h.section} · "
            f"mood {mood_str} · sha {h.sha256[:12]}"
        )
        lines.append(f'      "{snippet}"')
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _cmd_news_search(args: argparse.Namespace) -> int:
    from fxradar.docs.retriever import HybridRetriever  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    retriever = HybridRetriever.from_directories(
        cb_dir=data_dir / "cb",
        docs_dir=data_dir / "docs",
    )
    res = retriever.retrieve_news(
        args.query or "",
        as_of=args.as_of,
        days=args.days,
        top_k=args.k,
        live=bool(args.live),
    )
    hits = list(res.hits)
    payload = {
        "query": args.query or "",
        "as_of": args.as_of,
        "days": args.days,
        "count": len(hits),
        "hits": [h.to_dict() for h in hits],
        "diagnostics": res.diagnostics.to_dict(),
    }

    lines = [
        f"News search: {len(hits)} hit(s) for {args.query!r} "
        f"(days={args.days}, live={bool(args.live)})"
        + (f" (as_of={args.as_of})" if args.as_of else "")
    ]
    if res.diagnostics.live_blocked_reason and args.live:
        lines.append(f"  note: live search skipped ({res.diagnostics.live_blocked_reason})")
    for h in hits:
        mood_str = h.mood.chip_text if h.mood is not None else "n/a"
        snippet = h.passage.replace("\n", " ")
        if len(snippet) > 180:
            snippet = snippet[:177] + "..."
        lines.append(
            f"  [{h.rank}] {h.domain} · {h.published_at[:10]} · mood {mood_str} · sha {h.sha256[:12]}"
        )
        lines.append(f'      "{snippet}"')
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    from fxradar.ask import rules as ask_rules  # noqa: PLC0415
    from fxradar.qa.chat import RadarChatSession  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    session = RadarChatSession(data_dir=data_dir, as_of=args.as_of)
    if args.pair:
        res = ask_rules.resolve_market_mention(args.pair)
        session.state.active_pair = (
            res.pair if res.status == "covered" else args.pair.upper().replace("/", "")
        )
    resp = session.ask(args.question, as_of=args.as_of)
    payload = resp.to_dict()

    lines = [f"[{resp.route}] {resp.text}"]
    if resp.quote:
        lines.append(f'  "{resp.quote}"')
    if resp.receipts:
        lines.append("  receipts: " + " · ".join(resp.receipts))
    lines.append(f"  {resp.disclaimer}")
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _cmd_diagnose_data(args: argparse.Namespace) -> int:
    from fxradar.external.validators import diagnose_all  # noqa: PLC0415

    data_dir = _resolve_data_dir(args.data_dir)
    payload = diagnose_all(data_dir=data_dir, as_of=args.as_of)
    counts = payload.get("counts") or {}
    series_map = payload.get("series") or {}

    lines = [
        f"External data diagnostics · as of {payload.get('as_of')} · status={payload.get('overall_status')} · "
        f"healthy={counts.get('healthy', 0)}/{len(series_map)} "
        f"(degraded={counts.get('degraded', 0)}, stale={counts.get('stale', 0)}, missing={counts.get('missing', 0)})"
    ]
    for name, item in series_map.items():
        stale = item.get("staleness_days")
        age = f"{stale}d" if stale is not None else "n/a"
        lines.append(
            f"  {name:<18} status={str(item.get('status', '')):<8} rows={int(item.get('row_count') or 0):<6} "
            f"latest={str(item.get('last_date') or 'none'):<12} staleness={age}"
        )
    _emit(payload, as_json=bool(args.json), human_lines=lines)
    return 0


def _cmd_verify_ledger(args: argparse.Namespace) -> int:
    data_dir = _resolve_data_dir(args.data_dir)
    jsonl_path = Path(args.path) if args.path else data_dir / "ledger.jsonl"
    parquet_path = data_dir / "ledger.parquet"

    ok = False
    head = _LEDGER_GENESIS
    n_rows = 0
    parquet_ok: bool | None = None
    target_used = str(jsonl_path)

    if jsonl_path.exists():
        ok, head, n_rows = _verify_jsonl_chain(jsonl_path)
        if args.path is None and parquet_path.exists():
            import pandas as pd  # noqa: PLC0415

            pq_df = pd.read_parquet(parquet_path, columns=["prev_hash", "row_hash"])
            pq_head = str(pq_df["row_hash"].iloc[-1]) if len(pq_df) else _LEDGER_GENESIS
            parquet_ok = (len(pq_df) == n_rows) and (pq_head == head)
            ok = ok and parquet_ok
    elif args.path is None and parquet_path.exists():
        from fxradar import ledger as ledger_mod  # noqa: PLC0415

        df = ledger_mod.load(parquet_path)
        parquet_ok = ledger_mod.verify_chain(df)
        ok = parquet_ok
        n_rows = len(df)
        head = str(df["row_hash"].iloc[-1]) if len(df) else _LEDGER_GENESIS
        target_used = str(parquet_path)

    payload = {
        "valid": ok,
        "rows": n_rows,
        "head_hash": head,
        "path": target_used,
        "parquet_verified": parquet_ok,
    }
    state_word = "VALID" if ok else "BROKEN"
    _emit(
        payload,
        as_json=bool(args.json),
        human_lines=[f"{state_word} rows={n_rows} head={head}"],
    )
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    root_shared = argparse.ArgumentParser(add_help=False)
    root_shared.add_argument(
        "--json",
        dest="_root_json",
        action="store_true",
        default=False,
        help="emit structured JSON output",
    )
    root_shared.add_argument(
        "--data-dir",
        dest="_root_data_dir",
        type=Path,
        default=None,
        help="override artifact data directory (defaults to fxradar.config.DATA_DIR)",
    )

    leaf_shared = argparse.ArgumentParser(add_help=False)
    leaf_shared.add_argument(
        "--json",
        dest="json",
        action="store_true",
        default=False,
        help="emit structured JSON output",
    )
    leaf_shared.add_argument(
        "--data-dir",
        dest="data_dir",
        type=Path,
        default=None,
        help="override artifact data directory (defaults to fxradar.config.DATA_DIR)",
    )

    parser = argparse.ArgumentParser(
        prog="fxradar",
        description="FX Regime Radar — regimes, change risk, institutional mood, and grounded Q&A.",
        parents=[root_shared],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"fxradar {fxradar.__version__}",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser(
        "status",
        parents=[leaf_shared],
        help="show latest regimes, stability index, data_through, and live ledger summary",
    )
    p_status.set_defaults(func=_cmd_status)

    p_mood = sub.add_parser(
        "mood",
        parents=[leaf_shared],
        help="show latest institutional document mood index, dispersion, and per-bank tone",
    )
    p_mood.add_argument("--as-of", default=None, help="point-in-time cutoff date (YYYY-MM-DD)")
    p_mood.add_argument(
        "--briefing",
        action="store_true",
        default=False,
        help="include deterministic cross-bank stance comparison and policy facts briefing",
    )
    p_mood.set_defaults(func=_cmd_mood)

    p_docs = sub.add_parser(
        "docs",
        help="search and inspect official institutional communications",
    )
    p_docs.add_argument("--json", dest="_docs_json", action="store_true", default=False)
    p_docs.add_argument("--data-dir", dest="_docs_data_dir", type=Path, default=None)
    docs_sub = p_docs.add_subparsers(dest="docs_command", required=True)
    p_docs_search = docs_sub.add_parser(
        "search",
        parents=[leaf_shared],
        help="point-in-time hybrid search over official statements",
    )
    p_docs_search.add_argument("query", nargs="?", default="", help="search query string")
    p_docs_search.add_argument(
        "--institution", default=None, help="filter by institution (e.g. ECB, FOMC, SNB, BOE, BOJ)"
    )
    p_docs_search.add_argument("--doc-type", default=None, help="filter by document type")
    p_docs_search.add_argument("--section", default=None, help="filter by discourse section")
    p_docs_search.add_argument(
        "--window", default=None, help="recency window (e.g. week, month, 30d, year)"
    )
    p_docs_search.add_argument(
        "--as-of", default=None, help="point-in-time cutoff date or timestamp"
    )
    p_docs_search.add_argument(
        "--k", type=int, default=5, help="maximum number of hits (default: 5)"
    )
    p_docs_search.add_argument(
        "--live",
        action="store_true",
        default=False,
        help="augment local corpus with allow-listed live Tavily search when non-historical",
    )
    p_docs_search.add_argument(
        "--include-news",
        action="store_true",
        default=False,
        help="also include allow-listed financial news tier when --live is enabled",
    )
    p_docs_search.add_argument(
        "--no-expand",
        action="store_true",
        default=False,
        help="disable multilingual and FX synonym query expansion",
    )
    p_docs_search.set_defaults(func=_cmd_docs_search)

    p_news = sub.add_parser(
        "news",
        help="search allow-listed financial and macro news",
    )
    p_news.add_argument("--json", dest="_news_json", action="store_true", default=False)
    p_news.add_argument("--data-dir", dest="_news_data_dir", type=Path, default=None)
    news_sub = p_news.add_subparsers(dest="news_command", required=True)
    p_news_search = news_sub.add_parser(
        "search",
        parents=[leaf_shared],
        help="point-in-time search over allow-listed macro and FX news",
    )
    p_news_search.add_argument("query", nargs="?", default="", help="news search query string")
    p_news_search.add_argument(
        "--live",
        action="store_true",
        default=False,
        help="query allow-listed live Tavily news when non-historical",
    )
    p_news_search.add_argument(
        "--days", type=int, default=7, help="lookback window in days (default: 7)"
    )
    p_news_search.add_argument(
        "--k", type=int, default=5, help="maximum number of hits (default: 5)"
    )
    p_news_search.add_argument(
        "--as-of", default=None, help="point-in-time cutoff date or timestamp"
    )
    p_news_search.set_defaults(func=_cmd_news_search)

    p_ask = sub.add_parser(
        "ask",
        parents=[leaf_shared],
        help="ask a grounded question across 23 pairs, sealed ledger, scenario VaR, or CB statements",
    )
    p_ask.add_argument("question", help="natural-language question")
    p_ask.add_argument("--pair", default=None, help="default market pair context (e.g. USDJPY)")
    p_ask.add_argument("--as-of", default=None, help="point-in-time cutoff date (YYYY-MM-DD)")
    p_ask.set_defaults(func=_cmd_ask)

    p_diag = sub.add_parser(
        "diagnose-data",
        parents=[leaf_shared],
        help="run external data freshness, release-lag, and schema diagnostics",
    )
    p_diag.add_argument(
        "--as-of", default=None, help="reference date/timestamp for staleness checks"
    )
    p_diag.set_defaults(func=_cmd_diagnose_data)

    p_verify = sub.add_parser(
        "verify-ledger",
        parents=[leaf_shared],
        help="verify the SHA-256 hash chain of the forward-test ledger",
    )
    p_verify.add_argument("--path", type=Path, default=None, help="explicit path to ledger.jsonl")
    p_verify.set_defaults(func=_cmd_verify_ledger)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.json = bool(
        getattr(args, "json", False)
        or getattr(args, "_docs_json", False)
        or getattr(args, "_news_json", False)
        or getattr(args, "_root_json", False)
    )
    args.data_dir = (
        getattr(args, "data_dir", None)
        or getattr(args, "_docs_data_dir", None)
        or getattr(args, "_news_data_dir", None)
        or getattr(args, "_root_data_dir", None)
    )
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
