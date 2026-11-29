"""FX Regime Radar — app entrypoint (router). Reads small artifacts only (CLAUDE.md rule 8).

Navigation (phase 31 IA): Radar = Overview · Ask · Briefing · Pairs · Treasury · Storms · Proof;
Analysis = Advisor · Regime space · Probability space · Model lab · Strategy lab · Arcade;
About = Methodology · Weekly report · Metrics.
Every page shares the design system (app/ui.py), the universe switch, and the scenario explorer.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Hosted deploys sometimes skip `pip install -e .`; the package lives in src/ next to app/.
sys.path.insert(1, str(Path(__file__).resolve().parents[1] / "src"))
import ui  # noqa: E402

st.set_page_config(
    page_title="FX Regime Radar",
    page_icon=":material/radar:",
    layout="wide",
    initial_sidebar_state="auto",
)
ui.inject_css()

VIEWS = Path(__file__).resolve().parent / "views"
pages = {
    "Radar": [
        st.Page(
            str(VIEWS / "overview.py"),
            title="Overview",
            icon=":material/radar:",
            default=True,
        ),
        st.Page(
            str(VIEWS / "ask.py"),
            title="Ask · Q&A",
            icon=":material/live_help:",
            url_path="ask",
        ),
        st.Page(
            str(VIEWS / "briefing.py"),
            title="Briefing · Avatar",
            icon=":material/record_voice_over:",
            url_path="briefing",
        ),
        st.Page(
            str(VIEWS / "pairs.py"),
            title="Pairs",
            icon=":material/currency_exchange:",
            url_path="pairs",
        ),
        st.Page(
            str(VIEWS / "treasury.py"),
            title="Treasury",
            icon=":material/account_balance:",
            url_path="treasury",
        ),
        st.Page(
            str(VIEWS / "storms.py"),
            title="Storms",
            icon=":material/thunderstorm:",
            url_path="storms",
        ),
        st.Page(
            str(VIEWS / "proof.py"),
            title="Proof",
            icon=":material/verified:",
            url_path="proof",
        ),
    ],
    "Analysis": [
        st.Page(
            str(VIEWS / "advisor.py"),
            title="Advisor",
            icon=":material/speed:",
            url_path="advisor",
        ),
        st.Page(
            str(VIEWS / "regime_space.py"),
            title="Regime space",
            icon=":material/deployed_code:",
            url_path="regime_space",
        ),
        st.Page(
            str(VIEWS / "probability_space.py"),
            title="Probability space",
            icon=":material/change_history:",
            url_path="probability_space",
        ),
        st.Page(
            str(VIEWS / "model_lab.py"),
            title="Model lab",
            icon=":material/science:",
            url_path="model_lab",
        ),
        st.Page(
            str(VIEWS / "strategy_lab.py"),
            title="Strategy lab",
            icon=":material/monitoring:",
            url_path="strategy_lab",
        ),
        st.Page(
            str(VIEWS / "arcade.py"),
            title="Arcade",
            icon=":material/target:",
            url_path="arcade",
        ),
    ],
    "About": [
        st.Page(
            str(VIEWS / "methodology.py"),
            title="Methodology",
            icon=":material/menu_book:",
            url_path="methodology",
        ),
        st.Page(
            str(VIEWS / "weekly.py"),
            title="Weekly report",
            icon=":material/newspaper:",
            url_path="weekly",
        ),
        st.Page(
            str(VIEWS / "metrics.py"),
            title="Metrics",
            icon=":material/bar_chart:",
            url_path="metrics",
        ),
    ],
}
nav = st.navigation(pages, position="sidebar", expanded=True)
ui.quick_nav(active=getattr(nav, "url_path", ""))
nav.run()
