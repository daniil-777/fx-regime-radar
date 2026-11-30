"""The static customer surface (phase 44).

`scripts/check_budgets.py` is the CI gate over the built output. These tests cover the things a
byte-and-structure gate cannot see: that the builder escapes what it renders, that a missing or
partial artifact produces a designed state rather than a traceback, and that the two surfaces cannot
drift apart on colour.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_static", ROOT / "scripts/build_static.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["build_static"] = mod
    spec.loader.exec_module(mod)
    return mod


bs = _load_builder()


@pytest.fixture
def state() -> dict:
    from fxradar import config
    from fxradar import public_state as ps

    pack = json.loads((config.DATA_DIR / "avatar_context.json").read_text())
    return ps.build(pack)


def test_markup_from_the_artifact_is_escaped(state: dict) -> None:
    """Everything rendered comes from an artifact this repo writes, so injection is not the threat —
    a pair label containing an ampersand is. Broken markup on the customer surface is the failure.
    """
    hostile = json.loads(json.dumps(state))
    uni = next(iter(hostile["markets"].values()))
    code = next(iter(uni["pairs"]))
    uni["pairs"][code]["label"] = '<script>alert("x")</script> & "quoted"'
    html = bs.page_overview(hostile)
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html
    assert "&amp;" in html


def test_a_missing_treasury_block_renders_a_designed_state(state: dict) -> None:
    """Empty is a first-class state: say what happened and what to do, never a blank panel."""
    without = dict(state, treasury={})
    html = bs.page_treasury(without)
    assert "No treasury reading published today" in html
    assert "did not finish" in html
    assert "Educational tool. Not investment advice." in html


def test_a_pair_with_missing_numbers_shows_a_dash_not_a_zero(state: dict) -> None:
    """A change risk of 0.00 and a change risk we do not have are different facts, and the second
    one must never be rendered as the first."""
    partial = json.loads(json.dumps(state))
    uni = next(iter(partial["markets"].values()))
    code = next(iter(uni["pairs"]))
    uni["pairs"][code] = {"label": "TEST", "regime": "calm"}
    html = bs.page_pairs(partial)
    assert "—" in html
    row = html.split("TEST", 1)[1][:600]
    assert "0.00" not in row, "a missing number was rendered as zero"


def test_an_unknown_regime_does_not_break_the_page(state: dict) -> None:
    odd = json.loads(json.dumps(state))
    uni = next(iter(odd["markets"].values()))
    code = next(iter(uni["pairs"]))
    uni["pairs"][code]["regime"] = "unheard_of"
    html = bs.page_overview(odd)
    assert "unheard_of" in html
    assert "Educational tool" in html


def test_every_page_carries_the_disclaimer_and_the_no_direction_statement(state: dict) -> None:
    builders = (
        bs.page_overview,
        bs.page_ask,
        bs.page_briefing,
        bs.page_pairs,
        bs.page_treasury,
        bs.page_storms,
        bs.page_proof,
        bs.page_advisor,
        bs.page_regime_space,
        bs.page_probability_space,
        bs.page_model_lab,
        bs.page_strategy_lab,
        bs.page_arcade,
        bs.page_methodology,
        bs.page_weekly,
        bs.page_metrics,
    )
    for build in builders:
        html = build(state)
        assert "Educational tool. Not investment advice." in html
        assert "no price direction" in html, f"{build.__name__} omits the rule-5 statement"
        assert 'id="sidebar"' in html, f"{build.__name__} omits the left sidebar menu"
        for grp in ("Radar", "Analysis", "About"):
            assert grp in html, f"{build.__name__} omits sidebar group {grp}"


def test_proof_labels_frozen_test_honestly_with_base_rates(state: dict) -> None:
    """Rule 2 & 3: frozen test numbers must never be mislabelled as validation, and base rates appear."""
    html = bs.page_proof(state)
    assert "frozen Brier (test, 2019+)" in html
    assert "frozen Brier (validation)" not in html
    assert "base rate" in html
    assert 'id="proof-verify-btn"' in html


def test_overview_ask_and_briefing_expose_summary_qa_and_avatar_chat(state: dict) -> None:
    ov = bs.page_overview(state)
    assert "Executive daily summary" in ov
    assert 'href="ask.html"' in ov
    assert 'href="briefing.html"' in ov
    assert 'href="weekly.html"' in ov

    ask_html = bs.page_ask(state)
    assert 'id="ask-form"' in ask_html
    assert 'id="ask-decision-toggle" type="checkbox" checked' in ask_html
    assert 'id="ask-ctx"' in ask_html
    assert '<script src="qa-engine.js" defer></script>' in ask_html
    assert "Give me today&#x27;s market summary" in ask_html
    assert '<script src="qa-engine.js" defer></script>' not in ov

    br_html = bs.page_briefing(state)
    assert '<script src="qa-engine.js" defer></script>' in br_html
    assert 'id="av-portrait"' in br_html
    assert 'src="presenter.webp"' in br_html
    assert 'width="220" height="220"' in br_html
    assert 'id="av-wave"' in br_html
    assert 'id="av-speak-btn"' in br_html
    assert 'id="av-form"' in br_html
    assert 'id="av-voice"' in br_html
    assert 'id="av-mic"' in br_html
    assert 'id="av-mode-live"' in br_html
    assert 'id="av-mode-live" class="seg active"' in br_html
    assert "Anam · Cara-4.1 Express" in br_html
    assert 'allow="microphone; autoplay; camera; clipboard-write"' in br_html
    assert 'id="av-pane-live" role="tabpanel"' in br_html
    assert (
        'id="av-pane-grounded" role="tabpanel" aria-labelledby="av-mode-grounded" style="display:none"'
        in br_html
    )
    assert (
        "You are interacting with an AI presenter. Educational tool. Not investment advice."
        in br_html
    )


def test_all_pairs_preserves_fx_majors_over_g10_overlap(state: dict) -> None:
    fx_eur = state["markets"]["fx"]["pairs"]["EURUSD"]
    merged = bs.all_pairs(state)
    assert merged["EURUSD"] == fx_eur


def test_public_data_bundles_are_strict_rfc8259_json() -> None:
    """Browsers reject Python's non-standard NaN/Infinity tokens in JSON.parse()."""
    data_dir = ROOT / "public" / "data"
    if not data_dir.exists():
        pytest.skip("public/data not built yet")
    files = sorted(data_dir.glob("*.json"))
    assert files, "expected exported JSON bundles in public/data/"

    def _forbid(token: str):
        raise ValueError(f"non-standard JSON token {token!r}")

    for p in files:
        json.loads(p.read_text(encoding="utf-8"), parse_constant=_forbid)


def test_no_colour_is_written_by_hand(state: dict) -> None:
    """Both surfaces consume `design/tokens.json`; the moment one carries its own hex they drift.

    The generated CSS naturally contains hex values — that is the point of generating it. What must
    not happen is a literal appearing anywhere other than through the token module.
    """
    from fxradar import tokens as tk

    css = bs.stylesheet()
    allowed = set()
    for group in ("surface", "text", "accent"):
        allowed |= {v for v in tk.TOKENS[group].values() if isinstance(v, str)}
    allowed |= set(tk.REGIME_COLORS.values())
    import re

    for found in re.findall(r"#[0-9A-Fa-f]{6}", css):
        assert any(
            found.lower() == a.lower() for a in allowed
        ), f"{found} is in the stylesheet but not in design/tokens.json"


def test_the_treasury_page_refuses_to_read_as_advice(state: dict) -> None:
    """Rule 5 and rule 7 apply hardest here: a traffic light is the surface most easily mistaken
    for a recommendation, so the page says what it is not, on the page, not in a footnote."""
    html = bs.page_treasury(state)
    assert "not a view on where the rate will go" in html
    assert "not a recommendation" in html
    assert "licensed adviser" in html


def test_proof_reports_an_unresolved_ledger_honestly(state: dict) -> None:
    empty = json.loads(json.dumps(state))
    empty["ledger"]["n_resolved"] = 0
    empty["ledger"]["live_brier"] = None
    html = bs.page_proof(empty)
    assert "not yet" in html
    assert "would mean a perfect score" in html


def test_the_service_worker_is_keyed_to_the_context_version() -> None:
    a = bs.service_worker("2026-08-20")
    b = bs.service_worker("2026-08-21")
    assert a != b, "a new day's build must not be served from yesterday's cache"
    assert "2026-08-20" in a
    assert "caches.delete" in a


def test_the_manifest_is_valid_json_and_installable() -> None:
    m = json.loads(bs.manifest())
    assert m["display"] == "standalone"
    assert m["start_url"].endswith("index.html")
    assert any("maskable" in (i.get("purpose") or "") for i in m["icons"])
    assert "Not investment advice" in m["description"]


def test_mobile_native_shell_tabbar_pwa_and_touch_rules(state: dict) -> None:
    import re

    ov = bs.page_overview(state)
    br = bs.page_briefing(state)
    pr = bs.page_proof(state)

    for page_html, expected_label in (
        (ov, "Overview"),
        (br, "Briefing · Avatar"),
        (pr, "Proof"),
    ):
        assert '<meta name="apple-mobile-web-app-capable" content="yes">' in page_html
        assert (
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">'
            in page_html
        )
        assert f'<span id="mbar-page" class="mbar-page">{expected_label}</span>' in page_html
        assert '<nav class="tabbar" aria-label="Quick navigation">' in page_html
        tabbar = page_html.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
        for href in ("index.html", "ask.html", "briefing.html", "pairs.html"):
            assert f'href="{href}"' in tabbar
        assert 'id="tab-more"' in tabbar

    ov_tab = ov.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
    assert 'href="index.html" aria-current=page' in ov_tab
    assert 'data-active="true"' not in ov_tab

    pr_tab = pr.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
    assert (
        'id="tab-more" aria-controls="sidebar" aria-expanded="false" data-active="true"' in pr_tab
    )

    css = bs.stylesheet()
    for needle in (
        "body.nav-open{overflow:hidden",
        "touch-action:manipulation",
        "input,select,textarea{font-size:16px}",
        "env(safe-area-inset-bottom)",
        "minmax(min(310px,100%),1fr)",
        "minmax(min(240px,100%),1fr)",
        "position:sticky;left:0",
        "min-height:460px;height:calc(100vh - 230px);height:calc(100dvh - 230px);max-height:620px",
        ".av-portrait{width:150px;height:auto;aspect-ratio:1/1}",
        ".av-log{max-height:50dvh",
    ):
        assert needle in css, f"missing mobile stylesheet rule: {needle!r}"

    assert len(re.findall(r"insertBefore|prepend\(", bs.APP_JS)) <= 1
    for hook in (
        "tab-more",
        "mbar-page",
        ".tabbar",
        "touchstart",
        "touchmove",
        "needsQaJs",
        "qa-engine.js",
        "FXRadarQA",
    ):
        assert hook in bs.APP_JS, f"APP_JS missing hook {hook!r}"
    assert "./qa-engine.js" in bs.service_worker("2026-11-30")


def test_streamlit_and_avatar_mobile_css_guardrails() -> None:
    ui_src = (ROOT / "app/ui.py").read_text(encoding="utf-8")
    for needle in (
        "font-size: 16px !important",
        "touch-action: manipulation",
        ".fx-quickbar, .fx-qnav",
        "env(safe-area-inset-bottom)",
        "min-height: 44px",
    ):
        assert needle in ui_src, f"app/ui.py missing mobile rule {needle!r}"

    av_src = (ROOT / "rust/fxradar-serve/static/avatar.html").read_text(encoding="utf-8")
    for needle in (
        "viewport-fit=cover",
        "height:100dvh",
        "touch-action:manipulation",
        "font-size:16px",
        "min-height:44px",
        "overflow-x:clip",
    ):
        assert needle in av_src, f"avatar.html missing mobile rule {needle!r}"
