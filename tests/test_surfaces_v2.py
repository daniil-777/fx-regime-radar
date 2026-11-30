"""Wave-2 surface, packaging, version alignment, and static vocabulary lint tests."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

import fxradar
from fxradar import config

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------------------------
# 1. Zero runtime `hmmlearn` / `fxradar.hmm_model` import in `app/views/advisor.py` (SURF-05)
# ---------------------------------------------------------------------------------------------


def test_advisor_view_has_zero_hmmlearn_or_hmm_model_imports() -> None:
    src = (ROOT / "app/views/advisor.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"hmmlearn", "hmm_model", "load_bundles"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not any(f in alias.name for f in forbidden), alias.name
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            assert not any(f in mod_name for f in forbidden), mod_name
            for alias in node.names:
                assert alias.name not in forbidden, alias.name
        elif isinstance(node, ast.Attribute):
            assert node.attr != "load_bundles"

    # Subprocess proof: importing `app/views/advisor.py` never pulls `hmmlearn` or `fxradar.hmm_model`
    # into `sys.modules` at runtime.
    probe = (
        "import importlib.util, sys; "
        f"spec = importlib.util.spec_from_file_location('adv_view_probe', {str(ROOT / 'app/views/advisor.py')!r}); "
        "mod = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(mod); "
        "bad = [m for m in sys.modules if m == 'hmmlearn' or m.startswith('hmmlearn.') or m == 'fxradar.hmm_model']; "
        "assert not bad, bad"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_advisor_view_reads_bundle_json_and_empirical_fallback_without_hmmlearn() -> None:
    adv_view = _load_module("fxr_advisor_view_test", ROOT / "app/views/advisor.py")
    regimes = pd.DataFrame(
        {
            "date": pd.date_range("2026-08-01", periods=6, freq="B"),
            "pair": ["USDJPY"] * 6,
            "regime": ["calm", "calm", "calm", "chop", "chop", "calm"],
        }
    )
    diag = adv_view.compute_transmat_diag(
        ("EURUSD", "USDJPY"),
        config.ROOT / "models",
        advisor_doc=None,
        regimes_df=regimes,
        as_of=pd.Timestamp("2026-08-10"),
    )
    if (config.ROOT / "models/bundle_v1.4.0/hmm_EURUSD.json").exists():
        assert set(diag["EURUSD"]) == {"calm", "trend", "chop", "crisis"}
        assert 0.90 < diag["EURUSD"]["calm"] < 1.0
    assert "USDJPY" in diag
    assert 0.0 <= diag["USDJPY"]["calm"] <= 1.0


# ---------------------------------------------------------------------------------------------
# 2. Version alignment & packaging (`pyproject.toml`, `fxradar.__init__`, `Cargo.toml`, `ask.py`)
# ---------------------------------------------------------------------------------------------


def test_version_alignment_and_pyproject_metadata() -> None:
    expected = "2.47.0"
    assert fxradar.__version__ == expected

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    proj = pyproject["project"]
    assert proj["version"] == expected
    deps = {re.split(r"[><=~!;\s]", d, maxsplit=1)[0].lower() for d in proj["dependencies"]}
    for required in (
        "pandas",
        "numpy",
        "pyarrow",
        "hmmlearn",
        "scikit-learn",
        "xgboost",
        "streamlit",
    ):
        assert required in deps, f"missing runtime dependency {required!r} in pyproject.toml"

    opt = proj["optional-dependencies"]
    assert {"dev", "nlp"} <= set(opt)
    assert any(d.startswith("pytest") for d in opt["dev"])
    assert any(d.startswith("transformers") for d in opt["nlp"])
    assert proj["scripts"]["fxradar"] == "fxradar.cli:main"
    assert pyproject["tool"]["setuptools"]["package-data"]["fxradar"] == ["py.typed", "ask/*.txt"]

    cargo = tomllib.loads((ROOT / "rust/fxradar-serve/Cargo.toml").read_text(encoding="utf-8"))
    assert cargo["package"]["version"] == expected

    ask_src = (ROOT / "app/views/ask.py").read_text(encoding="utf-8")
    assert "2.41.0" not in ask_src
    assert "fxradar.__version__" in ask_src


# ---------------------------------------------------------------------------------------------
# 3. `app/views/ask.py` multi-universe lookup, uncovered-market refusal, and document chips
# ---------------------------------------------------------------------------------------------


def test_ask_view_market_resolution_and_evidence_chips(monkeypatch) -> None:
    ask_view = _load_module("fxr_ask_view_test", ROOT / "app/views/ask.py")

    # Fallback tag when git fails uses `fxradar.__version__`
    ask_view._tag.clear()
    monkeypatch.setattr(
        ask_view.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("no git")),
    )
    assert ask_view._tag() == fxradar.__version__
    ask_view._tag.clear()

    # Covered non-FX markets resolve to their own pair/universe, never EURUSD
    yen = ask_view.resolve_question_market("How is the yen doing today?")
    assert yen.status == "covered" and yen.pair == "USDJPY" and yen.universe == "g10"
    peso = ask_view.resolve_question_market("What's the regime for the peso?")
    assert peso.status == "covered" and peso.pair == "USDMXN" and peso.universe == "em"
    btc = ask_view.resolve_question_market("How is BTC-USD right now?")
    assert btc.status == "covered" and btc.pair == "BTC-USD" and btc.universe == "crypto"

    # Uncovered currencies/assets never fall back to EUR/USD
    for q in (
        "What's the regime for the Turkish lira today?",
        "How is the Norwegian krone doing?",
        "What regime is gold in?",
    ):
        stats, lookup = ask_view._stats_for(q)
        assert lookup.status == "uncovered", q
        assert stats is None, q
        card = ask_view._uncovered_card(lookup, fxradar.__version__)
        rendered = ask_view._card_html(card)
        assert "Not covered" in rendered
        assert "EUR/USD" not in rendered

    # Document publication date + mood chips render cleanly with zero hex literals
    @dataclass
    class DummyCard:
        verdict: str = "✓ Found on ecb.europa.eu"
        subline: str = "decision · seen 26 Nov 2026"
        body: str = ""
        quote: str = (
            "The Governing Council decided to keep the three key ECB interest rates unchanged."
        )
        receipts: list[str] = field(default_factory=lambda: ["ecb.europa.eu", "sha 12345678"])
        source_url: str = "https://www.ecb.europa.eu/press/pr/html/index.en.html"
        advice: dict = field(default_factory=dict)
        strip: dict = field(default_factory=dict)
        footer_note: str = config.DISCLAIMER
        trust_line: str = f"v{fxradar.__version__}"

    @dataclass
    class DummyEvidence:
        published_at: str = "2026-10-17T12:15:00Z"
        mood: str = "neutral (0.02)"
        source_tier: str = "official_institution"

    html_out = ask_view._card_html(DummyCard(), evidence=DummyEvidence())
    assert ">official<" in html_out
    assert "published 2026-10-17" in html_out
    assert "mood neutral (0.02)" in html_out

    # News-tier evidence surfaces a clean `news` tier chip
    news_card = DummyCard(
        verdict="✓ Found on reuters.com",
        receipts=["reuters.com", "sha 87654321"],
        source_url="https://www.reuters.com/markets/currencies/fx-update/",
    )
    news_ev = DummyEvidence(source_tier="financial_news")
    news_html = ask_view._card_html(news_card, evidence=news_ev)
    assert ">news<" in news_html

    # `_ask` passes `query=question` into `askretrieve.find_official`
    captured_kwargs: dict[str, object] = {}

    class _DummyHolder:
        def markdown(self, *a, **kw) -> None:
            pass

        def container(self):
            class _Ctx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *exc):
                    return False

            return _Ctx()

    def _fake_find_official(route_obj, *a, **kw):
        captured_kwargs["route"] = route_obj
        captured_kwargs.update(kw)
        return None

    monkeypatch.setattr(ask_view.st, "empty", lambda: _DummyHolder())
    monkeypatch.setattr(ask_view.askretrieve, "find_official", _fake_find_official)
    monkeypatch.setattr(ask_view.asklog, "append", lambda *a, **kw: None)
    ask_view._ask("What did the ECB decide on inflation?")
    assert captured_kwargs.get("query") == "What did the ECB decide on inflation?"


def test_edited_python_files_contain_zero_hex_color_literals() -> None:
    hex_re = re.compile(r"#[0-9A-Fa-f]{6}\b")
    for rel in (
        "app/views/advisor.py",
        "app/views/ask.py",
        "scripts/lint_vocabulary.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not hex_re.search(text), f"hex colour literal found in {rel}"


# ---------------------------------------------------------------------------------------------
# 4. Static vocabulary & direction/advice lint (`scripts/lint_vocabulary.py`, SURF-07)
# ---------------------------------------------------------------------------------------------


def test_static_vocabulary_lint_passes_public_and_catches_direction_words(tmp_path) -> None:
    lint_mod = _load_module("fxr_lint_vocab_test", ROOT / "scripts/lint_vocabulary.py")

    # Existing committed `public/` passes cleanly
    assert lint_mod.offenders() == []

    # Legitimate disclosures + script/style blocks pass cleanly
    clean_dir = tmp_path / "clean_public"
    clean_dir.mkdir()
    (clean_dir / "index.html").write_text(
        "<!doctype html><html><head>"
        "<style>.rise { opacity: 1; }</style>"
        "<script>const debug = 'buy sell rally query parquet';</script>"
        "</head><body>"
        "<p>Educational tool. Not investment advice.</p>"
        "<p>This radar never models direction and falls back cleanly when volatility is rising.</p>"
        "</body></html>",
        encoding="utf-8",
    )
    assert lint_mod.public_html_offenders(clean_dir) == []

    # Directional / buy-sell copy in visible HTML is caught
    bad_dir = tmp_path / "bad_public"
    bad_dir.mkdir()
    (bad_dir / "pairs.html").write_text(
        "<!doctype html><body><p>EUR/USD looks bullish — buy the rally today.</p></body>",
        encoding="utf-8",
    )
    hits = lint_mod.public_html_offenders(bad_dir)
    assert len(hits) == 1 and "direction/advice" in hits[0]
