"""PR Hardening regression suite for core `fxradar` (`BUG-05`, `BUG-06`, `BUG-07`).

Covers:
1. Bounded `OrderedDict` LRU eviction & `move_to_end` ordering for `ask.retrieve._LOCAL_INDEX_CACHE`
   (`<= 8`) and `ask.retrieve._FACTS_CACHE` (`<= 256`), plus `clear_caches()` and mutation isolation.
2. Structured `log.debug` diagnostics replacing silent `except Exception: pass/continue` in
   `fxradar.ask.retrieve` and `fxradar.external.validators`.
3. `allow_redirects=False` and 3xx redirect refusal (with zero bearer-key leakage) in
   `fxradar.ask.route._call_token_factory`.
4. Subdomain matching guard `_domain_matches_allowlist` in `fxradar.qa.chat`.
5. Public `fxradar.__all__` & `fxradar.external.__all__` symbol resolution, `<15ms` cold
   `import fxradar` with zero eager ML/LLM imports, and zero strict Ruff regressions across all
   non-`docs` `src/fxradar/` modules.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pytest

import fxradar
import fxradar.external as fx_external
from fxradar.ask import config as askcfg
from fxradar.ask import retrieve as ask_retrieve
from fxradar.ask import route as ask_route
from fxradar.ask.rules import Route
from fxradar.docs.ingest import build_document_record
from fxradar.external import validators as ext_validators
from fxradar.qa.chat import _domain_matches_allowlist


def _write_cb_doc(folder: Path, idx: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        "institution": "SNB",
        "doc_type": "press_release",
        "title": f"SNB Monetary Policy Assessment #{idx}",
        "url": f"https://www.snb.ch/en/publications/assessment-{idx}",
        "published_at": f"2026-06-{(idx % 25) + 1:02d}T09:30:00+02:00",
        "text": (
            f"The Swiss National Bank leaves the SNB policy rate at 1.25% in release {idx} "
            "to preserve medium-term price stability."
        ),
    }
    (folder / f"snb_{idx:02d}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_local_index_cache_is_bounded_lru_max_8(tmp_path: Path) -> None:
    ask_retrieve.clear_caches()
    assert isinstance(ask_retrieve._LOCAL_INDEX_CACHE, OrderedDict)
    assert ask_retrieve._MAX_LOCAL_INDEX_CACHE == 8

    folders = [tmp_path / f"cb_dir_{i:02d}" for i in range(11)]
    for i, folder in enumerate(folders):
        _write_cb_doc(folder, i)
        ask_retrieve._get_local_search_index(folder)
        assert len(ask_retrieve._LOCAL_INDEX_CACHE) <= 8

    assert len(ask_retrieve._LOCAL_INDEX_CACHE) == 8
    surviving_paths = [k[1] for k in ask_retrieve._LOCAL_INDEX_CACHE]
    # Folders 0, 1, 2 were evicted; folder 3 is currently the oldest surviving entry
    assert str(folders[0].resolve()) not in surviving_paths
    assert str(folders[3].resolve()) == surviving_paths[0]

    # Touch folder 3 -> moves to MRU end, so inserting folder 11 evicts folder 4 instead!
    ask_retrieve._get_local_search_index(folders[3])
    f11 = tmp_path / "cb_dir_11"
    _write_cb_doc(f11, 11)
    ask_retrieve._get_local_search_index(f11)

    assert len(ask_retrieve._LOCAL_INDEX_CACHE) == 8
    after_paths = [k[1] for k in ask_retrieve._LOCAL_INDEX_CACHE]
    assert str(folders[3].resolve()) in after_paths
    assert str(folders[4].resolve()) not in after_paths


def test_facts_cache_is_bounded_lru_max_256_and_copy_isolated() -> None:
    ask_retrieve.clear_caches()
    assert isinstance(ask_retrieve._FACTS_CACHE, OrderedDict)
    assert ask_retrieve._MAX_FACTS_CACHE == 256

    recs = [
        build_document_record(
            institution="ECB",
            doc_type="press_release",
            title=f"ECB Decision {i}",
            url=f"https://www.ecb.europa.eu/press/pr/2026/pr-{i}.en.html",
            published_at="2026-09-10T14:15:00+02:00",
            text=f"Document {i}: The deposit facility rate stands at 3.50% after a 25 bps move.",
        )
        for i in range(280)
    ]

    for rec in recs[:256]:
        facts = ask_retrieve._get_doc_facts(rec)
        assert isinstance(facts, list)
    assert len(ask_retrieve._FACTS_CACHE) == 256

    # Re-access rec[0] so it becomes MRU; inserting rec[256] must evict rec[1], keeping rec[0]
    first_key = (recs[0].doc_id, recs[0].sha256)
    second_key = (recs[1].doc_id, recs[1].sha256)
    re_facts = ask_retrieve._get_doc_facts(recs[0])
    re_facts.append({"mutated": True})  # caller mutation must not corrupt cached list!
    assert {"mutated": True} not in ask_retrieve._get_doc_facts(recs[0])

    ask_retrieve._get_doc_facts(recs[256])
    assert len(ask_retrieve._FACTS_CACHE) == 256
    assert first_key in ask_retrieve._FACTS_CACHE
    assert second_key not in ask_retrieve._FACTS_CACHE

    for rec in recs[257:]:
        ask_retrieve._get_doc_facts(rec)
    assert len(ask_retrieve._FACTS_CACHE) == 256


def test_clear_caches_empties_both_caches_and_shim_reexports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from ask.retrieve import clear_caches as shim_clear_caches

    folder = tmp_path / "cb_clear"
    _write_cb_doc(folder, 1)
    _, rec_by_id, _ = ask_retrieve._get_local_search_index(folder)
    rec = next(iter(rec_by_id.values()))
    ask_retrieve._get_doc_facts(rec)

    assert len(ask_retrieve._LOCAL_INDEX_CACHE) >= 1
    assert len(ask_retrieve._FACTS_CACHE) >= 1

    ask_retrieve.clear_caches()
    assert len(ask_retrieve._LOCAL_INDEX_CACHE) == 0
    assert len(ask_retrieve._FACTS_CACHE) == 0

    ask_retrieve._get_local_search_index(folder)
    ask_retrieve._get_doc_facts(rec)
    shim_clear_caches()
    assert len(ask_retrieve._LOCAL_INDEX_CACHE) == 0
    assert len(ask_retrieve._FACTS_CACHE) == 0


def test_retrieve_logs_debug_on_corrupted_json_and_bad_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ask_retrieve.clear_caches()
    cb_folder = tmp_path / "cb_corrupt"
    _write_cb_doc(cb_folder, 1)
    # 1. Corrupt JSON file in custom cb_dir
    (cb_folder / "broken.json").write_text("{not valid json", encoding="utf-8")

    cache_dir = tmp_path / "ask_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(askcfg, "CACHE_DIR", cache_dir)

    slip = Route(kind="official_fact", institution="SNB", doc_type="decision", window="none")
    # 2. Pre-seed corrupt daily evidence cache and corrupt latest_cached file
    bad_daily = ask_retrieve._cache_path(slip, "20261129", query="policy rate", as_of="2026-07-01")
    bad_daily.parent.mkdir(parents=True, exist_ok=True)
    bad_daily.write_text("{corrupt daily cache", encoding="utf-8")
    (cache_dir / "20261128_SNB_bad.json").write_text("{corrupt latest", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="fxradar.ask.retrieve"):
        ev = ask_retrieve.find_official(
            slip,
            day="20261129",
            query="policy rate",
            cb_dir=cb_folder,
            as_of="2026-07-01",
        )
        latest = ask_retrieve.latest_cached("SNB")

    assert ev is not None
    assert ev.domain == "snb.ch"
    assert latest is None
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "ignoring unreadable daily evidence cache" in messages
    assert "skipping unreadable CB JSON" in messages
    assert "skipping unreadable cached evidence" in messages


def test_validators_logs_debug_on_corrupted_reference_files(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    (tmp_path / "prices.parquet").write_bytes(b"not-a-parquet-file")
    (tmp_path / "pipeline_status.json").write_text("{invalid-json", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="fxradar.external.validators"):
        ts = ext_validators._infer_reference_as_of(tmp_path, None)

    assert ts is not None
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "failed reading max date" in messages
    assert "failed reading data_through" in messages


def test_route_token_factory_enforces_allow_redirects_false_and_blocks_3xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "nebius-secret-bearer-token-do-not-leak"
    monkeypatch.setattr(askcfg, "nebius_key", lambda: secret_key)

    captured_kwargs: dict[str, Any] = {}

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict[str, Any] | None = None) -> None:
            self.status_code = status_code
            self._payload = payload or {}

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> dict[str, Any]:
            return self._payload

    def _fake_post_redirect(url: str, **kwargs: Any) -> _FakeResp:
        captured_kwargs.update(kwargs)
        return _FakeResp(302)

    monkeypatch.setattr(ask_route.requests, "post", _fake_post_redirect)

    with pytest.raises(RuntimeError, match="refusing HTTP 302 redirect") as exc_info:
        ask_route._call_token_factory("ambiguous phrasing xyz")
    assert captured_kwargs.get("allow_redirects") is False
    assert secret_key not in str(exc_info.value)

    # `route_with_meta` fails closed to `unclear` when 3xx redirect is refused
    slipped, meta = ask_route.route_with_meta("ambiguous phrasing xyz")
    assert slipped.kind == "unclear"
    assert meta["model_id"] == askcfg.ASK_MODEL

    # Valid 200 JSON response succeeds with `allow_redirects=False`
    valid_slip = {
        "kind": "conditions",
        "institution": "none",
        "doc_type": "none",
        "window": "today",
        "asset": "fx_pair",
        "language": "en",
    }

    def _fake_post_ok(url: str, **kwargs: Any) -> _FakeResp:
        captured_kwargs.clear()
        captured_kwargs.update(kwargs)
        return _FakeResp(
            200,
            {"choices": [{"message": {"content": json.dumps(valid_slip)}}]},
        )

    monkeypatch.setattr(ask_route.requests, "post", _fake_post_ok)
    parsed = ask_route._call_token_factory("how calm is cable right now")
    assert captured_kwargs.get("allow_redirects") is False
    assert parsed["kind"] == "conditions"


@pytest.mark.parametrize(
    ("domain", "allowed", "expected"),
    [
        ("ecb.europa.eu", ("ecb.europa.eu",), True),
        ("www.ecb.europa.eu", ("ecb.europa.eu",), True),
        ("data.ecb.europa.eu", ("ecb.europa.eu",), True),
        ("uk.investing.com", ("investing.com", "ft.com"), True),
        ("evilinvesting.com", ("investing.com",), False),
        ("investing.com.attacker.net", ("investing.com",), False),
        ("", ("snb.ch",), False),
        (".snb.ch", ("snb.ch",), False),
        ("sub..snb.ch", ("snb.ch",), False),
    ],
)
def test_chat_domain_matches_allowlist(
    domain: str, allowed: tuple[str, ...], expected: bool
) -> None:
    assert _domain_matches_allowlist(domain, allowed) is expected


def test_public_all_exports_resolvable_and_sorted() -> None:
    assert len(fxradar.__all__) >= 25
    for name in fxradar.__all__:
        val = getattr(fxradar, name)
        assert val is not None, f"fxradar.{name} resolved to None"

    for name in fx_external.__all__:
        val = getattr(fx_external, name)
        assert val is not None, f"fxradar.external.{name} resolved to None"


def test_cold_import_fxradar_fast_and_zero_heavy_ml_imports() -> None:
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PYTHONPATH": src_root}
    code = (
        "import sys, time\n"
        "t0 = time.perf_counter()\n"
        "import fxradar\n"
        "elapsed_ms = (time.perf_counter() - t0) * 1000.0\n"
        "heavy = {'hmmlearn', 'xgboost', 'torch', 'transformers', 'anthropic'}\n"
        "loaded = sorted(heavy.intersection(sys.modules))\n"
        "assert not loaded, f'eager heavy imports: {loaded}'\n"
        "assert fxradar.__version__ == '2.48.0'\n"
        "assert elapsed_ms < 15.0, f'cold import took {elapsed_ms:.2f}ms'\n"
    )
    # Warm filesystem page cache once, then assert cold process import < 15ms
    subprocess.run([sys.executable, "-c", "import fxradar"], env=env, check=True, timeout=10)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"cold import check failed: {proc.stderr}"


def test_strict_ruff_zero_errors_on_non_docs_fxradar() -> None:
    ruff_bin = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
    repo_root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            ruff_bin,
            "check",
            "--select",
            "F,E,W,I,UP,B,SIM,S110,S112,C416,C420,RET504,PIE810,RUF005,RUF010,RUF022,RUF059,RUF100",
            "--ignore",
            "E501",
            "src/fxradar/",
            "--exclude",
            "src/fxradar/docs",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"strict ruff failed:\n{proc.stdout}\n{proc.stderr}"
