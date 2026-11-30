"""Wave 3B public Python library API, `fxradar.docs` <-> Q&A integration, and CLI tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import fxradar
from fxradar import answer_packs, cli, config
from fxradar.ask import config as ask_config
from fxradar.ask import render as ask_render
from fxradar.ask import retrieve as ask_retrieve
from fxradar.ask.rules import Route

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_ask_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee tests never write retrieval cache entries into tracked `data/ask_cache/`."""
    monkeypatch.setattr(ask_config, "CACHE_DIR", tmp_path / "ask_cache")


# ---------------------------------------------------------------------------------------------
# 1. Lazy Import Speed, Heavy-Dependency Isolation, PEP 561 `py.typed`, and Version Parity
# ---------------------------------------------------------------------------------------------


def test_import_fxradar_speed_and_zero_heavy_dependencies() -> None:
    """`import fxradar` must complete in <50ms post-startup and pull in zero ML/LLM heavy deps."""
    probe = (
        "import json, sys, time; "
        "t0 = time.perf_counter(); "
        "import fxradar; "
        "dt_ms = (time.perf_counter() - t0) * 1000.0; "
        "forbidden = ('hmmlearn', 'xgboost', 'torch', 'transformers', 'anthropic'); "
        "leaked = [m for m in sys.modules if any(m == f or m.startswith(f + '.') for f in forbidden)]; "
        "print(json.dumps({'version': fxradar.__version__, 'ms': round(dt_ms, 3), 'leaked': leaked}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        timeout=15,
        check=True,
    )
    data = json.loads(proc.stdout.strip())
    assert data["version"] == "2.47.0"
    assert data["leaked"] == [], f"eagerly imported forbidden modules: {data['leaked']}"
    assert data["ms"] < 50.0, f"`import fxradar` took {data['ms']}ms (budget <50ms)"


def test_py_typed_and_three_way_version_parity() -> None:
    py_typed = ROOT / "src" / "fxradar" / "py.typed"
    assert py_typed.is_file(), "PEP 561 marker src/fxradar/py.typed must exist"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    cargo = tomllib.loads(
        (ROOT / "rust" / "fxradar-serve" / "Cargo.toml").read_text(encoding="utf-8")
    )

    assert fxradar.__version__ == "2.47.0"
    assert pyproject["project"]["version"] == fxradar.__version__
    assert cargo["package"]["version"] == fxradar.__version__


def test_lazy_public_exports_and_dir() -> None:
    expected_attrs = (
        "docs",
        "mood",
        "news",
        "tavily",
        "retriever",
        "realtime",
        "external",
        "qa",
        "ask",
        "scenario",
        "advisor",
        "archive",
        "DocumentRecord",
        "DocMoodReading",
        "DocMoodScorer",
        "DocumentSearchIndex",
        "HybridRetriever",
        "TavilyClient",
        "NewsItem",
        "NewsCluster",
        "NewsMoodSnapshot",
        "RealtimePulse",
        "RealtimeUpdateEngine",
        "summarize_news_mood",
        "build_market_mood_panel",
        "RadarChatSession",
        "ChatTurnResponse",
        "price_exposure",
        "diagnose_all",
    )
    exported_dir = set(dir(fxradar))
    for name in expected_attrs:
        assert name in exported_dir, f"{name!r} missing from dir(fxradar)"
        obj = getattr(fxradar, name)
        assert obj is not None

    # Verify unified single-source-of-truth domain allowlists in `fxradar.docs`
    assert set(fxradar.docs.DEFAULT_OFFICIAL_DOMAINS) == set(fxradar.docs.ALLOWLIST_DOMAINS)
    assert set(fxradar.docs.DEFAULT_NEWS_DOMAINS) == set(fxradar.docs.NEWS_ALLOWLIST_DOMAINS)
    assert "bbc.co.uk" in fxradar.docs.DEFAULT_NEWS_DOMAINS

    # Identity parity with underlying concrete modules
    from fxradar.docs.mood import DocMoodScorer, build_market_mood_panel
    from fxradar.docs.schema import DocumentRecord
    from fxradar.docs.search import DocumentSearchIndex
    from fxradar.external.validators import diagnose_all
    from fxradar.qa.chat import RadarChatSession
    from fxradar.scenario import price_exposure

    assert fxradar.DocumentRecord is DocumentRecord
    assert fxradar.DocMoodScorer is DocMoodScorer
    assert fxradar.DocumentSearchIndex is DocumentSearchIndex
    assert fxradar.build_market_mood_panel is build_market_mood_panel
    assert fxradar.RadarChatSession is RadarChatSession
    assert fxradar.price_exposure is price_exposure
    assert fxradar.diagnose_all is diagnose_all

    with pytest.raises(AttributeError):
        _ = fxradar.nonexistent_symbol_xyz


# ---------------------------------------------------------------------------------------------
# 2. Integrated `fxradar.docs` <-> `fxradar.ask.retrieve` <-> `fxradar.qa.chat` Flow
# ---------------------------------------------------------------------------------------------


def test_docs_wired_into_ask_retrieve_and_radar_chat_session() -> None:
    # 1. Direct `ask.retrieve.find_official` carries `DocMoodReading`, `section`, `facts`, `sha256`
    slip = Route(
        kind="official_fact",
        institution="FOMC" if False else "Fed",
        doc_type="decision",
        window="none",
    )
    ev = ask_retrieve.find_official(
        slip,
        query="What did the FOMC decide on the target range in March 2022?",
        cb_dir=ROOT / "data" / "cb",
    )
    assert ev is not None
    assert ev.domain == "federalreserve.gov"
    assert ev.published_at.startswith("2022-03")
    assert ev.section in fxradar.docs.SECTION_TYPES
    assert len(ev.content_sha256) == 64
    assert len(ev.passage_sha256) == 64
    assert ev.doc_mood is not None
    for key in ("tone", "uncertainty", "stress", "stress_score", "stance_label", "sha256"):
        assert key in ev.doc_mood, f"missing {key!r} in Evidence.doc_mood"
    assert ev.doc_mood["sha256"] == ev.content_sha256
    assert isinstance(ev.facts, list) and len(ev.facts) >= 1

    # Card rendered from enriched Evidence passes all 5 Ask gates (G1..G5)
    stats = {
        "pair": "EURUSD",
        "regime": "calm",
        "change_risk_5d": 0.06,
        "risk_lo": 0.0,
        "risk_hi": 0.35,
        "anomaly_pct": 68.0,
    }
    card = ask_render.apply_gates(
        slip,
        ask_render.render(slip, ev, stats, list(config.PAIRS), fxradar.__version__),
        ev,
        stats,
        fxradar.__version__,
    )
    assert card.gate == "none"
    assert any(c.startswith("section ") for c in card.receipts)
    assert any(c.startswith("mood ") for c in card.receipts)

    # 2. `RadarChatSession` propagates `doc_mood`, `section`, `facts`, `sha256` receipt & `as_of`
    session = fxradar.RadarChatSession(data_dir=ROOT / "data")
    turn = session.ask("What did the SNB decide in March 2025?")
    assert turn.route == "official_fact"
    assert turn.gate_report.passed
    assert turn.section in fxradar.docs.SECTION_TYPES
    assert turn.doc_mood is not None
    assert -1.0 <= float(turn.doc_mood["tone"]) <= 1.0
    assert float(turn.doc_mood["uncertainty"]) >= 0.0
    assert 0.0 <= float(turn.doc_mood["stress"]) <= 1.0
    assert turn.doc_mood["stance_label"] in {"hawkish", "dovish", "neutral"}
    assert len(turn.doc_mood["sha256"]) == 64
    assert isinstance(turn.facts, list) and len(turn.facts) >= 1
    assert answer_packs.validate_provenance(turn.provenance[0]) == []
    assert turn.provenance[0]["locator"]["sha256"] == turn.doc_mood["sha256"]
    assert turn.provenance[0]["locator"]["section"] == turn.section

    # Point-in-time `as_of` cutoff strictly prevents post-cutoff document leakage in chat
    turn_2022 = session.ask("What did the ECB decide on interest rates?", as_of="2022-12-31")
    assert turn_2022.route == "official_fact"
    assert turn_2022.gate_report.passed
    assert turn_2022.evidence is not None
    assert turn_2022.evidence.published_at[:10] <= "2022-12-31"


# ---------------------------------------------------------------------------------------------
# 3. All 6 CLI Subcommands Offline (Human & `--json` Output)
# ---------------------------------------------------------------------------------------------


def test_cli_all_six_subcommands_json_and_human(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    data_dir = str(ROOT / "data")

    # 1. `status` (--json and plain)
    rc = cli.main(["status", "--data-dir", data_dir, "--json"])
    assert rc == 0
    status_json = json.loads(capsys.readouterr().out)
    assert status_json["version"] == "2.47.0"
    assert status_json["data_through"] != "unknown"
    assert len(status_json["pairs"]) >= 3
    assert status_json["ledger"]["chain_ok"] is True

    rc = cli.main(["status", "--data-dir", data_dir])
    assert rc == 0
    assert "FX Regime Radar v2.47.0" in capsys.readouterr().out

    # 2. `mood` (--json with --as-of and plain)
    rc = cli.main(["--json", "mood", "--data-dir", data_dir, "--as-of", "2026-11-26"])
    assert rc == 0
    mood_json = json.loads(capsys.readouterr().out)
    assert mood_json["status"] == "ok"
    assert 0.0 <= float(mood_json["mood_index"]) <= 100.0
    assert float(mood_json["policy_dispersion"]) >= 0.0
    assert set(mood_json["bank_tones"]).issubset({"FOMC", "ECB", "SNB", "BOE"})

    rc = cli.main(["mood", "--data-dir", data_dir])
    assert rc == 0
    assert "Institutional Document Mood" in capsys.readouterr().out

    # 3. `docs search` (--json with institution + as-of + k, and plain)
    rc = cli.main(
        [
            "docs",
            "search",
            "inflation",
            "--institution",
            "ECB",
            "--as-of",
            "2025-12-31",
            "--k",
            "3",
            "--data-dir",
            data_dir,
            "--json",
        ]
    )
    assert rc == 0
    docs_json = json.loads(capsys.readouterr().out)
    assert 1 <= docs_json["count"] <= 3
    for hit in docs_json["hits"]:
        assert hit["institution"] == "ECB"
        assert hit["effective_date"] <= "2025-12-31"
        assert hit["mood"] is not None
        assert len(hit["sha256"]) == 64

    rc = cli.main(
        [
            "docs",
            "search",
            "policy rate",
            "--institution",
            "SNB",
            "--k",
            "2",
            "--data-dir",
            data_dir,
        ]
    )
    assert rc == 0
    assert "Document search:" in capsys.readouterr().out

    # 4. `ask` (--json with --pair and --as-of, and plain)
    rc = cli.main(
        [
            "ask",
            "What is the regime today?",
            "--pair",
            "USD/JPY",
            "--data-dir",
            data_dir,
            "--json",
        ]
    )
    assert rc == 0
    ask_json = json.loads(capsys.readouterr().out)
    assert ask_json["route"] == "conditions"
    assert ask_json["pair"] == "USDJPY"
    assert ask_json["gate_report"]["passed"] is True

    rc = cli.main(
        ["ask", "What did the BoE decide?", "--as-of", "2025-12-31", "--data-dir", data_dir]
    )
    assert rc == 0
    assert "[official_fact]" in capsys.readouterr().out

    # 5. `diagnose-data` (--json and plain)
    rc = cli.main(["diagnose-data", "--data-dir", data_dir, "--as-of", "2026-11-27", "--json"])
    assert rc == 0
    diag_json = json.loads(capsys.readouterr().out)
    assert diag_json["overall_status"] in {"healthy", "degraded", "stale", "missing"}
    assert len(diag_json["series"]) >= 7

    rc = cli.main(["diagnose-data", "--data-dir", data_dir, "--as-of", "2026-11-27"])
    assert rc == 0
    assert "External data diagnostics" in capsys.readouterr().out

    # 6. `verify-ledger` (valid committed ledger -> 0, tampered copy -> 1)
    rc = cli.main(["verify-ledger", "--data-dir", data_dir, "--json"])
    assert rc == 0
    led_json = json.loads(capsys.readouterr().out)
    assert led_json["valid"] is True
    assert led_json["rows"] > 0
    assert len(led_json["head_hash"]) == 64

    tampered = tmp_path / "tampered_ledger.jsonl"
    first_line = (ROOT / "data" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[0]
    row_obj = json.loads(first_line)
    row_obj["regime"] = "crisis" if row_obj["regime"] != "crisis" else "calm"
    tampered.write_text(json.dumps(row_obj) + "\n", encoding="utf-8")

    rc_bad = cli.main(["verify-ledger", "--path", str(tampered), "--json"])
    assert rc_bad == 1
    bad_json = json.loads(capsys.readouterr().out)
    assert bad_json["valid"] is False


def test_python_m_fxradar_entrypoint(capsys: pytest.CaptureFixture[str]) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "fxradar", "--version"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        timeout=10,
        check=True,
    )
    assert proc.stdout.strip() == "fxradar 2.47.0"

    # Verify new Wave 5 `news search` and extended `docs search` diagnostics in CLI
    rc = cli.main(
        ["--json", "news", "search", "inflation", "--days", "7", "--data-dir", str(ROOT / "data")]
    )
    assert rc == 0
    news_payload = json.loads(capsys.readouterr().out)
    assert news_payload["diagnostics"]["mode"] == "news_only"
    assert news_payload["diagnostics"]["live_blocked_reason"] == "disabled"

    # Verify `fxradar pulse` CLI subcommand (offline, non-mutating)
    rc_pulse = cli.main(
        ["--json", "pulse", "--as-of", "2026-11-26", "--data-dir", str(ROOT / "data")]
    )
    assert rc_pulse == 0
    pulse_payload = json.loads(capsys.readouterr().out)
    assert len(pulse_payload["predictions"]) >= 3
    assert "doc_mood" in pulse_payload and "news_mood" in pulse_payload
    assert pulse_payload["news_mood"]["retrieval_diagnostics"]["live_blocked_reason"] == "disabled"
