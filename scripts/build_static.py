#!/usr/bin/env python3
"""Build the full GitHub Pages web app into `public/` (16 views, left menu, zero external deps).

Every page bakes today's artifact state directly into HTML at build time (zero CLS, readable with
scripts disabled, one-fetch `state.json` under 50 KB), while `radar-ui.js` progressively enhances
each view with the complete interactive experience: Overview switcher & 90-day trace, Ask Q&A
session with verifiable CB receipts, Avatar Chat briefing (photorealistic studio presenter + browser voice +
grounded Q&A + live presenter stream), Pairs orb/charts/replay, Treasury exposure calculator &
tranche ladder, Storm replays, Proof in-browser SHA-256 chain verifier, Advisor sizing & Q&A, 3D
Regime & Probability spaces, Model lab, Strategy lab, Arcade calibration game, Methodology,
Weekly report archive, and public Metrics.

Every colour comes from `design/tokens.json` via `fxradar.tokens`, so `make lint-ui` stays green
and one token change repaints both surfaces at once.
"""

from __future__ import annotations

import html
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fxradar import tokens as tk  # noqa: E402

PUBLIC = ROOT / "public"
STATE = PUBLIC / "state.json"

DISCLAIMER = "Educational tool. Not investment advice."
NO_DIRECTION = (
    "Regimes, change risk and anomaly scores only. "
    "This system models no price direction and gives no personal recommendation."
)
PRESENTER_URL = "https://fx-regime-radar-presenter.fly.dev/avatar"
REPO_URL = "https://github.com/daniil-777/fx-regime-radar"

# Grouped left-sidebar navigation matching app/app.py 1-to-1.
NAV_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Radar",
        [
            ("index.html", "Overview"),
            ("ask.html", "Ask · Q&A"),
            ("briefing.html", "Briefing · Avatar"),
            ("pairs.html", "Pairs"),
            ("treasury.html", "Treasury"),
            ("storms.html", "Storms"),
            ("proof.html", "Proof"),
        ],
    ),
    (
        "Analysis",
        [
            ("advisor.html", "Advisor"),
            ("regime-space.html", "Regime space"),
            ("probability-space.html", "Probability space"),
            ("model-lab.html", "Model lab"),
            ("strategy-lab.html", "Strategy lab"),
            ("arcade.html", "Arcade"),
        ],
    ),
    (
        "About",
        [
            ("methodology.html", "Methodology"),
            ("weekly.html", "Weekly report"),
            ("metrics.html", "Metrics"),
        ],
    ),
]
NAV: list[tuple[str, str]] = [item for _, items in NAV_GROUPS for item in items]

REGIME_GLOSS = {
    "calm": "quiet conditions, moves within the usual range",
    "trend": "persistent directional movement, low day-to-day noise",
    "chop": "large moves without follow-through",
    "crisis": "disorderly, moves well outside the usual range",
}

LIGHT_CLASS = {"wait": "light-wait", "watch": "light-watch", "hedge": "light-hedge"}


# ---------------------------------------------------------------------------------------------
# stylesheet, generated from design/tokens.json (zero hardcoded hex, <= 2 keyframes)
# ---------------------------------------------------------------------------------------------


def stylesheet() -> str:
    t = tk.TOKENS
    s, txt, reg, acc = t["surface"], t["text"], tk.REGIME_COLORS, t["accent"]
    f, rad = t["font"], t["radius"]
    beacon_bg = tk.with_alpha(acc["beacon"], 0.14)
    beacon_bd = tk.with_alpha(acc["beacon"], 0.34)
    crisis_bg = tk.with_alpha(reg["crisis"], 0.14)
    calm_bg = tk.with_alpha(reg["calm"], 0.12)
    return f"""
:root{{color-scheme:dark;
--nimbus:{s['nimbus']};--front:{s['front']};--line:{s['line']};--line-hex:{s['line_hex']};
--grid:{s['grid']};
--tx1:{txt['primary']};--tx2:{txt['secondary']};--tx3:{txt['dim']};
--calm:{reg['calm']};--trend:{reg['trend']};--chop:{reg['chop']};--crisis:{reg['crisis']};
--beacon:{acc['beacon']};--beacon-bg:{beacon_bg};--beacon-bd:{beacon_bd};
--crisis-bg:{crisis_bg};--calm-bg:{calm_bg};
--disp:{f['display']};--ui:{f['ui']};--mono:{f['mono']};
--ease:cubic-bezier(.22,.61,.21,1);
--r-card:16px;--r-lg:20px;--r-sm:11px;--r-pill:{rad['pill']}px;
--rail:268px;--sp:8px;
--glass:color-mix(in srgb,var(--front) 78%,transparent);
--glass-hi:color-mix(in srgb,var(--front) 88%,var(--tx1) 5%);
--field:color-mix(in srgb,var(--tx1) 6%,transparent);
--field-hover:color-mix(in srgb,var(--tx1) 11%,transparent);
--rim:inset 0 1px 0 color-mix(in srgb,var(--tx1) 8%,transparent);
--shadow-soft:0 0 0 1px var(--line),var(--rim),0 8px 24px rgba(0,0,0,.22);
--shadow-lift:0 0 0 1px color-mix(in srgb,var(--beacon) 28%,var(--line)),var(--rim),0 18px 44px rgba(0,0,0,.38)}}
*{{box-sizing:border-box}}
[hidden]{{display:none!important}}
html{{-webkit-text-size-adjust:100%}}
body{{margin:0;color:var(--tx1);overflow-x:clip;
background:radial-gradient(920px 520px at 14% -8%,color-mix(in srgb,var(--beacon) 7%,transparent),transparent 62%),var(--nimbus);
font:400 15px/1.55 var(--ui);letter-spacing:-.011em;text-rendering:optimizeLegibility;
-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;
padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom)}}
::selection{{background:color-mix(in srgb,var(--beacon) 26%,transparent)}}
a{{color:var(--beacon);text-decoration:none}}
a:hover,a:focus-visible{{text-decoration:underline}}
:focus-visible{{outline:3px solid color-mix(in srgb,var(--beacon) 68%,transparent);outline-offset:2px;border-radius:6px}}
code{{background:var(--field);border:1px solid var(--line);border-radius:6px;padding:1px 6px;
font-family:var(--mono);font-size:12.5px;color:var(--beacon)}}
button,input,select,textarea{{font:inherit;color:var(--tx1)}}
a,button,.btn,.btn-sec,.seg,.qchip,.mbtn,input,select,textarea{{touch-action:manipulation}}
input,select,textarea{{background:color-mix(in srgb,var(--nimbus) 78%,var(--front));
border:1px solid var(--line-hex);border-radius:var(--r-sm);
padding:9px 12px;min-height:40px;width:100%;transition:border-color .2s var(--ease),background-color .2s var(--ease)}}
input:focus,select:focus,textarea:focus{{border-color:var(--beacon);background:var(--nimbus)}}
label{{display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--tx2)}}

/* frosted macOS sidebar shell + mobile top bar ---------------------------------------------- */
.shell{{display:flex;min-height:100vh}}
.sidebar{{position:fixed;top:0;left:0;bottom:0;width:var(--rail);background:var(--glass);
backdrop-filter:saturate(180%) blur(22px);-webkit-backdrop-filter:saturate(180%) blur(22px);
border-right:1px solid var(--line);display:flex;flex-direction:column;overflow-y:auto;
padding:16px 12px 20px;z-index:30}}
.sb-head{{padding:13px 14px;border-radius:14px;margin-bottom:12px;
background:linear-gradient(160deg,color-mix(in srgb,var(--beacon) 9%,var(--nimbus)),var(--nimbus));
border:1px solid var(--line);box-shadow:var(--rim)}}
.brand{{display:block;font-family:var(--disp);font-weight:500;font-size:16.5px;color:var(--tx1);
white-space:nowrap;letter-spacing:-.015em}}
.brand:hover,.brand:focus-visible{{text-decoration:none;color:var(--tx1)}}
.live{{display:inline-flex;align-items:center;gap:6px;color:var(--tx2);
font:400 11px/1.2 var(--mono);font-variant-numeric:tabular-nums;margin-top:8px;
padding:4px 10px;background:var(--field);border:1px solid var(--line);border-radius:var(--r-pill)}}
.dot{{width:7px;height:7px;border-radius:50%;background:var(--beacon);display:inline-block;
flex:0 0 auto}}
.dot.pulse{{animation:beat 2.4s ease-in-out infinite}}
@keyframes beat{{0%,100%{{opacity:1}}50%{{opacity:.35}}}}
.nav-grp{{margin:14px 0 5px;padding:0 12px;font:500 10.5px/1.2 var(--mono);color:var(--tx3);
letter-spacing:.11em;text-transform:uppercase}}
nav+.nav-grp{{border-top:1px solid var(--line);padding-top:14px;margin-top:14px}}
nav{{display:flex;flex-direction:column;gap:3px}}
nav a{{color:var(--tx2);padding:6px 10px;border-radius:12px;font-size:13.8px;letter-spacing:-.01em;
min-height:44px;display:inline-flex;align-items:center;gap:11px;touch-action:manipulation;
border:1px solid transparent;transition:background-color .2s var(--ease),border-color .2s var(--ease),color .2s var(--ease),box-shadow .2s var(--ease)}}
nav a:hover,nav a:focus-visible{{color:var(--tx1);background:var(--field);text-decoration:none}}
nav a[aria-current=page]{{color:var(--tx1);
background:color-mix(in srgb,var(--beacon) 13%,var(--front));
border-color:color-mix(in srgb,var(--beacon) 30%,transparent);
box-shadow:var(--rim),0 4px 14px rgba(0,0,0,.22);font-weight:500}}
.nav-ico-wrap{{width:28px;height:28px;flex:0 0 28px;border-radius:8px;display:grid;place-items:center;
background:var(--field);color:var(--tx2);
transition:background-color .2s var(--ease),color .2s var(--ease),box-shadow .2s var(--ease)}}
nav a:hover .nav-ico-wrap,nav a:focus-visible .nav-ico-wrap{{background:var(--field-hover);color:var(--tx1)}}
nav a[aria-current=page] .nav-ico-wrap{{background:color-mix(in srgb,var(--beacon) 22%,transparent);
color:var(--beacon);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--beacon) 38%,transparent)}}
.nav-ico{{width:18px;height:18px;display:block}}
.sb-foot{{margin-top:auto;padding:14px 10px 0;border-top:1px solid var(--line);
color:var(--tx3);font-size:11.5px;line-height:1.45}}
.mbar{{display:none;position:sticky;top:0;z-index:20;background:var(--glass);
backdrop-filter:saturate(180%) blur(20px);-webkit-backdrop-filter:saturate(180%) blur(20px);
border-bottom:1px solid var(--line);padding:8px 12px;align-items:center;gap:10px}}
.mbar-title{{display:flex;flex-direction:column;min-width:0;flex:1;gap:1px}}
.mbar-title .brand{{font-size:14px;line-height:1.18;overflow:hidden;text-overflow:ellipsis}}
.mbar-page{{font:500 11.5px/1.2 var(--mono);color:var(--beacon);overflow:hidden;
text-overflow:ellipsis;white-space:nowrap}}
.mbar-live{{margin:0 0 0 auto;flex:0 0 auto;padding:4px 8px;font-size:10.5px}}
.mbtn{{background:var(--field);border:1px solid var(--line);color:var(--tx1);
border-radius:11px;padding:6px 12px;min-width:44px;min-height:44px;display:inline-flex;
align-items:center;justify-content:center;cursor:pointer;font-size:15px;flex:0 0 auto;
transition:background-color .2s var(--ease),transform .15s var(--ease)}}
.mbtn:hover,.mbtn:focus-visible{{background:var(--field-hover)}}
.mbtn:active{{transform:scale(.97)}}
.backdrop{{display:none;position:fixed;inset:0;
background:color-mix(in srgb,var(--nimbus) 72%,transparent);
backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);z-index:25}}
.tabbar{{display:none}}
.content{{flex:1;min-width:0;margin-left:var(--rail);overflow-x:clip}}
.wrap{{max-width:1120px;margin:0 auto;padding:24px 32px 72px}}

/* quick-action bar -------------------------------------------------------------------------- */
.qbar{{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:0 0 14px;margin:0 0 18px;
border-bottom:1px solid var(--line)}}
.qlabel{{font:400 10.5px/1 var(--mono);color:var(--tx3);letter-spacing:.11em;
text-transform:uppercase;margin-right:4px}}
.qchip{{display:inline-flex;align-items:center;gap:5px;padding:6px 13px;min-height:34px;
border-radius:var(--r-pill);background:var(--field);border:1px solid transparent;
color:var(--tx2);font-size:12.5px;font-weight:500;white-space:nowrap;
transition:background-color .2s var(--ease),border-color .2s var(--ease),color .2s var(--ease),transform .15s var(--ease)}}
.qchip:hover,.qchip:focus-visible{{border-color:color-mix(in srgb,var(--beacon) 34%,transparent);
color:var(--tx1);background:var(--field-hover);text-decoration:none}}
.qchip[aria-current=page]{{background:color-mix(in srgb,var(--beacon) 15%,var(--front));
border-color:color-mix(in srgb,var(--beacon) 34%,transparent);color:var(--tx1);box-shadow:var(--rim)}}

/* condition banner & regime colours --------------------------------------------------------- */
.banner{{padding:18px 0 26px;border-bottom:1px solid var(--line);margin-bottom:26px}}
.eyebrow{{font:400 12px/1 var(--mono);color:var(--tx3);letter-spacing:.08em;
text-transform:uppercase;margin:0 0 12px}}
.cond-row{{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;flex-wrap:wrap}}
.word{{font-family:var(--disp);font-weight:500;font-size:clamp(44px,7vw,74px);line-height:1.02;
margin:0 0 10px;letter-spacing:-.035em;text-wrap:balance}}
.page-h1{{font-family:var(--disp);font-weight:500;font-size:clamp(26px,3.6vw,34px);line-height:1.12;
margin:4px 0 8px;letter-spacing:-.025em;text-wrap:balance}}
.sub{{color:var(--tx2);font-size:14.5px;margin:0 0 22px;max-width:72ch;text-wrap:pretty}}
.gloss{{color:var(--tx2);font-size:15px;margin:0 0 18px;max-width:56ch;text-wrap:pretty}}
.metrics{{display:flex;gap:30px;flex-wrap:wrap;font-family:var(--mono);font-size:13px;
font-variant-numeric:tabular-nums}}
.metrics div{{display:flex;flex-direction:column;gap:3px}}
.mlabel{{color:var(--tx3);font-size:11px;letter-spacing:.06em;text-transform:uppercase}}
.mval{{color:var(--tx1);font-size:20px;font-weight:500;letter-spacing:-.02em}}
.calm{{color:var(--calm)}}.trend{{color:var(--trend)}}.chop{{color:var(--chop)}}
.crisis{{color:var(--crisis)}}.beacon{{color:var(--beacon)}}
.bg-calm{{background:var(--calm)}}.bg-trend{{background:var(--trend)}}
.bg-chop{{background:var(--chop)}}.bg-crisis{{background:var(--crisis)}}
.light-wait{{color:var(--calm)}}.light-watch{{color:var(--chop)}}.light-hedge{{color:var(--crisis)}}
.bg-light-wait{{background:var(--calm)}}.bg-light-watch{{background:var(--chop)}}
.bg-light-hedge{{background:var(--crisis)}}

/* bento cards, grids, tables, Apple segmented controls -------------------------------------- */
h2{{font-family:var(--disp);font-weight:500;font-size:19px;letter-spacing:-.018em;margin:32px 0 14px}}
h3{{font-family:var(--mono);font-size:11.5px;font-weight:400;color:var(--tx3);margin:0 0 10px;
letter-spacing:.08em;text-transform:uppercase}}
.card{{background:color-mix(in srgb,var(--front) 88%,var(--nimbus));border:0;
border-radius:var(--r-card);padding:20px 22px;box-shadow:var(--shadow-soft);
animation:rise 0.15s var(--ease);transition:transform .24s var(--ease),box-shadow .24s var(--ease)}}
.card:hover,.card:focus-within{{box-shadow:var(--shadow-lift)}}
.card-click:hover,.card-click:focus-within{{transform:translateY(-2px);box-shadow:var(--shadow-lift)}}
@keyframes rise{{from{{opacity:0}}to{{opacity:1}}}}
.mini-card{{background:color-mix(in srgb,var(--nimbus) 76%,var(--front));border:1px solid var(--line);
border-radius:12px;padding:13px 14px}}
.grid{{display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(min(240px,100%),1fr))}}
.mini-grid{{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(min(155px,100%),1fr))}}
.kpi-row{{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(155px,100%),1fr))}}
.two-col{{display:grid;gap:18px;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr))}}
.form-grid{{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(145px,100%),1fr))}}
.ctrl-row{{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:18px}}
.seg-group{{display:inline-flex;gap:3px;flex-wrap:wrap;
background:color-mix(in srgb,var(--nimbus) 72%,var(--front));
border:1px solid var(--line);border-radius:var(--r-pill);padding:4px}}
.seg{{background:transparent;border:0;color:var(--tx2);padding:7px 14px;
border-radius:var(--r-pill);font-size:13px;cursor:pointer;min-height:36px;
transition:background-color .2s var(--ease),color .2s var(--ease),box-shadow .2s var(--ease),transform .15s var(--ease)}}
.seg:hover,.seg:focus-visible{{color:var(--tx1)}}
.seg.active{{background:var(--glass-hi);color:var(--tx1);box-shadow:var(--rim),0 2px 8px rgba(0,0,0,.28)}}
.btn{{background:color-mix(in srgb,var(--beacon) 16%,var(--front));
border:1px solid color-mix(in srgb,var(--beacon) 48%,transparent);color:var(--tx1);
border-radius:var(--r-pill);padding:9px 18px;min-height:40px;cursor:pointer;font-size:13.5px;
font-weight:500;white-space:nowrap;box-shadow:var(--rim);
transition:background-color .2s var(--ease),border-color .2s var(--ease),transform .15s var(--ease)}}
.btn:hover,.btn:focus-visible{{background:color-mix(in srgb,var(--beacon) 24%,var(--front));border-color:var(--beacon)}}
.btn-sec{{background:var(--field);border:1px solid var(--line);color:var(--tx2);
border-radius:var(--r-pill);padding:7px 14px;min-height:36px;cursor:pointer;font-size:12.5px;
font-weight:500;transition:border-color .2s var(--ease),color .2s var(--ease),background-color .2s var(--ease),transform .15s var(--ease)}}
.btn-sec:hover,.btn-sec:focus-visible{{color:var(--tx1);border-color:color-mix(in srgb,var(--beacon) 38%,transparent);background:var(--field-hover)}}
.btn-sec[aria-pressed=true]{{color:var(--crisis);border-color:var(--crisis);background:var(--crisis-bg)}}
.seg:active,.btn:active,.btn-sec:active,.qchip:active{{transform:scale(.97)}}
.kv{{display:flex;justify-content:space-between;align-items:center;gap:10px}}
.bar-track{{height:5px;background:var(--field);border-radius:var(--r-pill);overflow:hidden;margin-top:5px}}
.bar-track div{{height:100%;border-radius:var(--r-pill)}}
.scroll{{overflow-x:auto;-webkit-overflow-scrolling:touch}}
table{{border-collapse:collapse;width:100%;font-size:13.5px}}
th,td{{padding:10px 12px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}}
th{{color:var(--tx3);font-family:var(--mono);font-size:11px;font-weight:400;letter-spacing:.06em;
text-transform:uppercase;border-bottom:1px solid var(--line-hex)}}
td.num,th.num{{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums}}
tbody tr:last-child td{{border-bottom:0}}
tbody tr:hover td{{background:var(--field)}}
.pill{{display:inline-flex;align-items:center;gap:7px;white-space:nowrap}}
.trust-strip{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;
padding:11px 16px;background:color-mix(in srgb,var(--front) 86%,var(--nimbus));
box-shadow:var(--shadow-soft);border-radius:12px;font-size:12px;color:var(--tx2);margin-bottom:20px}}
.consensus-box{{text-align:right}}
.votes-row{{display:flex;gap:12px;margin-top:6px;font:400 12px/1 var(--mono);color:var(--tx2)}}
.vitem{{display:inline-flex;align-items:center;gap:5px}}
.pip{{width:8px;height:8px;border-radius:50%;border:1px solid var(--line-hex);display:inline-block}}
.trace{{display:block;margin-top:16px}}
.trace-axis{{display:flex;justify-content:space-between;font:400 11px/1 var(--mono);
color:var(--tx3);margin-top:4px}}
.alert-row{{display:flex;align-items:center;gap:10px;padding:10px 15px;
background:color-mix(in srgb,var(--front) 88%,var(--nimbus));
box-shadow:var(--shadow-soft);border-radius:12px;margin-bottom:8px;font-size:13.5px}}
canvas{{display:block;width:100%;max-width:100%}}

/* Ask Q&A, Local Whisper voice bar & Avatar Chat -------------------------------------------- */
.qa-card{{margin-bottom:14px;border-radius:18px}}
.qa-body{{max-width:72ch}}
.qa-p{{margin:0 0 8px;line-height:1.58}}
.qa-p:last-child{{margin-bottom:0}}
.qa-panel{{border-top:1px solid var(--line);margin-top:12px;padding-top:12px}}
.qa-tranche{{margin-bottom:8px}}
.qa-tranche:last-child{{margin-bottom:0}}
.qa-ctx{{font:400 11.5px/1.35 var(--mono);color:var(--beacon);
background:color-mix(in srgb,var(--beacon) 10%,var(--front));
border:1px solid color-mix(in srgb,var(--beacon) 28%,transparent);
border-radius:var(--r-pill);padding:5px 12px;margin:0 0 12px;display:inline-flex;
align-items:center;gap:6px;max-width:100%;overflow-wrap:anywhere}}
.followup-row{{display:flex;gap:7px;flex-wrap:wrap;align-items:center;margin-top:12px;
padding-top:10px;border-top:1px solid var(--line)}}
.fchip{{background:var(--field);border:1px solid color-mix(in srgb,var(--beacon) 28%,var(--line));
color:var(--tx1);border-radius:var(--r-pill);padding:6px 12px;min-height:34px;cursor:pointer;
font-size:12px;font-weight:500;text-align:left;touch-action:manipulation;
transition:border-color .2s var(--ease),background-color .2s var(--ease),transform .15s var(--ease)}}
.fchip:hover,.fchip:focus-visible{{border-color:var(--beacon);background:var(--field-hover)}}
.fchip:active{{transform:scale(.97)}}
.quote-box{{border-left:2px solid var(--beacon);margin:10px 0;padding:9px 14px;
color:var(--tx1);font-style:italic;background:color-mix(in srgb,var(--nimbus) 78%,var(--front));
border-radius:0 10px 10px 0}}
.chip-row{{display:flex;gap:7px;flex-wrap:wrap;align-items:center;margin-top:10px}}
.rchip{{font:400 11px/1.3 var(--mono);color:var(--tx2);background:var(--field);
border:1px solid var(--line);border-radius:var(--r-pill);padding:3px 10px}}
.cond-strip{{border-top:1px solid var(--line);margin-top:12px;padding-top:10px;
display:flex;align-items:center;gap:8px;flex-wrap:wrap}}
.whisper-bar{{display:flex;flex-direction:column;gap:8px;margin:10px 0 12px;padding:12px 14px;
background:color-mix(in srgb,var(--nimbus) 72%,var(--front));
border:1px solid var(--line);box-shadow:var(--rim);border-radius:14px}}
.whisper-row{{display:flex;gap:8px;flex-wrap:wrap;align-items:center}}
.whisper-bar select{{width:auto;min-height:34px;padding:5px 12px;font-size:12.5px;
background:var(--field);border:1px solid var(--line);border-radius:var(--r-pill);color:var(--tx1)}}
.whisper-bar label{{flex-direction:row;align-items:center;gap:6px;font-size:12px;color:var(--tx2);
cursor:pointer;white-space:nowrap}}
.whisper-bar input[type=checkbox]{{width:auto;min-height:auto}}
.whisper-status{{font:400 11.5px/1.35 var(--mono);color:var(--tx3)}}
.whisper-prog,.whisper-meter{{height:5px;width:100%;background:var(--field);
border:1px solid var(--line);border-radius:var(--r-pill);overflow:hidden}}
.whisper-prog-fill{{height:100%;width:0;background:var(--beacon);border-radius:var(--r-pill);
transition:width .12s linear}}
.whisper-meter-fill{{height:100%;width:0;background:var(--calm);border-radius:var(--r-pill);
transition:width .06s linear}}
.av-shell{{display:grid;gap:20px;grid-template-columns:284px minmax(0,1fr);align-items:start}}
.av-stage{{background:color-mix(in srgb,var(--front) 88%,var(--nimbus));box-shadow:var(--shadow-soft);
border-radius:20px;padding:22px 20px 20px;text-align:center}}
.av-frame{{position:relative;width:236px;height:236px;margin:0 auto 10px;display:grid;place-items:center}}
.av-portrait-clip{{width:220px;height:220px;border-radius:50%;overflow:hidden;position:relative;
background:var(--nimbus);box-shadow:0 0 0 1px var(--line),0 14px 34px rgba(0,0,0,.42),var(--rim)}}
.av-portrait{{display:block;width:220px;height:220px;object-fit:cover;object-position:center 20%;
will-change:transform;transform-origin:center 38%}}
.av-ring{{position:absolute;inset:0;width:236px;height:236px;pointer-events:none}}
.av-live-dot{{position:absolute;right:20px;bottom:20px;width:13px;height:13px;border-radius:50%;
background:var(--calm);box-shadow:0 0 0 3px var(--front),0 0 10px color-mix(in srgb,var(--calm) 55%,transparent)}}
.av-wave{{display:block;width:184px;height:30px;margin:2px auto 8px}}
.av-voice-meta{{font:400 11px/1.35 var(--mono);color:var(--tx3);margin:0 0 10px;min-height:15px}}
.av-log{{max-height:470px;overflow-y:auto;display:flex;flex-direction:column;gap:10px;
padding:16px;background:color-mix(in srgb,var(--front) 88%,var(--nimbus));
box-shadow:var(--shadow-soft);border-radius:18px}}
.av-msg{{padding:12px 15px;border-radius:16px;font-size:14px;line-height:1.55;max-width:92%}}
.av-msg.bot{{background:color-mix(in srgb,var(--nimbus) 82%,var(--front));
border:1px solid var(--line);border-bottom-left-radius:5px;align-self:flex-start}}
.av-msg.user{{background:color-mix(in srgb,var(--beacon) 14%,var(--front));
border:1px solid color-mix(in srgb,var(--beacon) 34%,transparent);
border-bottom-right-radius:5px;align-self:flex-end}}
.av-disclose{{display:flex;align-items:center;gap:8px;padding:10px 15px;
background:color-mix(in srgb,var(--front) 86%,var(--nimbus));box-shadow:var(--shadow-soft);
border-radius:12px;font-size:12.5px;color:var(--tx2);margin-bottom:16px}}
.live-frame-wrap{{position:relative;border-radius:18px;overflow:hidden;background:var(--nimbus);
border:1px solid var(--line);box-shadow:var(--shadow-lift);min-height:700px;height:min(76vh,780px)}}
.live-frame{{display:block;width:100%;height:100%;min-height:700px;border:0;background:transparent}}
.live-badge{{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:var(--r-pill);
font:400 11px/1.3 var(--mono);color:var(--beacon);background:color-mix(in srgb,var(--beacon) 12%,var(--front));
border:1px solid color-mix(in srgb,var(--beacon) 32%,transparent)}}
.live-overlay{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;
justify-content:center;gap:12px;padding:24px;text-align:center;
background:color-mix(in srgb,var(--front) 94%,var(--nimbus));transition:opacity .22s var(--ease)}}
.live-overlay.is-hidden{{opacity:0;pointer-events:none}}
.live-overlay img{{border-radius:50%;object-fit:cover;object-position:center 20%;
box-shadow:0 0 0 1px var(--line),0 10px 26px rgba(0,0,0,.38)}}

/* status & footer --------------------------------------------------------------------------- */
.badge{{display:inline-block;border:1px solid var(--chop);color:var(--chop);
border-radius:var(--r-pill);padding:3px 12px;font:400 12px/1.5 var(--mono);margin-bottom:14px}}
.state{{border:1px dashed var(--line-hex);border-radius:var(--r-card);padding:20px 22px;color:var(--tx2);
background:color-mix(in srgb,var(--front) 82%,var(--nimbus))}}
.state strong{{display:block;color:var(--tx1);font-weight:500;margin-bottom:6px}}
footer{{border-top:1px solid var(--line);margin-top:52px;padding:24px 32px 48px;color:var(--tx3);
font-size:13px}}
footer p{{margin:0 0 6px}}
.mono{{font-family:var(--mono);font-variant-numeric:tabular-nums}}
.tx2{{color:var(--tx2)}}.tx3{{color:var(--tx3)}}

@media (max-width:860px){{
  body.nav-open{{overflow:hidden;overscroll-behavior:none}}
  .sidebar{{width:min(84vw,300px);padding:calc(16px + env(safe-area-inset-top)) 12px calc(24px + env(safe-area-inset-bottom));
    transform:translateX(-100%);transition:transform .22s var(--ease)}}
  body.nav-open .sidebar{{transform:translateX(0)}}
  body.nav-open .backdrop{{display:block}}
  .mbar{{display:flex}}
  .tabbar{{position:fixed;left:0;right:0;bottom:0;z-index:24;
    display:grid;grid-template-columns:repeat(5,minmax(0,1fr));align-items:stretch;gap:2px;
    padding:6px 6px calc(6px + env(safe-area-inset-bottom));
    background:color-mix(in srgb,var(--front) 82%,transparent);
    backdrop-filter:saturate(180%) blur(22px);-webkit-backdrop-filter:saturate(180%) blur(22px);
    border-top:1px solid var(--line);box-shadow:var(--rim),0 -8px 26px rgba(0,0,0,.32)}}
  .tabbar a,.tabbar button{{display:flex;flex-direction:column;align-items:center;justify-content:center;
    gap:3px;min-height:48px;padding:5px 2px;border-radius:12px;border:1px solid transparent;
    background:transparent;color:var(--tx2);font:500 10.5px/1.1 var(--ui);letter-spacing:-.01em;
    text-decoration:none;cursor:pointer;box-shadow:none;-webkit-tap-highlight-color:transparent;
    touch-action:manipulation;transition:color .18s var(--ease),background-color .18s var(--ease),transform .15s var(--ease)}}
  .tabbar a:hover,.tabbar a:focus-visible,.tabbar button:hover,.tabbar button:focus-visible{{
    color:var(--tx1);background:var(--field);text-decoration:none}}
  .tabbar a:active,.tabbar button:active{{transform:scale(.95)}}
  .tabbar a[aria-current=page],.tabbar button[aria-expanded=true],.tabbar button[data-active=true]{{
    color:var(--beacon);background:color-mix(in srgb,var(--beacon) 12%,transparent);
    border-color:color-mix(in srgb,var(--beacon) 24%,transparent);box-shadow:var(--rim)}}
  .tabbar .tab-ico{{width:24px;height:24px;display:grid;place-items:center}}
  .tabbar .tab-lbl{{display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
  .content{{margin-left:0}}
  .wrap{{padding:16px 14px 28px}}
  footer,footer.wrap{{margin-top:28px;padding:20px 14px calc(88px + env(safe-area-inset-bottom))}}
  input,select,textarea{{font-size:16px}}
  .qbar,.seg-group{{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch;max-width:100%}}
  .qbar::-webkit-scrollbar,.seg-group::-webkit-scrollbar{{display:none}}
  .qlabel{{display:none}}
  .qchip,.seg{{min-height:44px;flex:0 0 auto;white-space:nowrap}}
  .qchip{{padding:8px 14px}}
  .btn,.btn-sec,.mbtn{{min-height:44px}}
  .fchip{{min-height:44px}}
  .scroll table th,.scroll table td{{padding:8px 9px}}
  .scroll table th:first-child,.scroll table td:first-child{{
    position:sticky;left:0;z-index:1;
    background:color-mix(in srgb,var(--front) 94%,var(--nimbus));box-shadow:1px 0 0 var(--line)}}
  .scroll table thead th:first-child{{z-index:2}}
  .scroll table tbody tr:hover td:first-child{{background:color-mix(in srgb,var(--tx1) 6%,var(--front))}}
  .whisper-row{{display:grid;grid-template-columns:1fr 1fr;gap:8px;align-items:center}}
  .whisper-bar select{{width:100%;min-width:0;min-height:44px;font-size:16px}}
  .whisper-row label{{grid-column:1 / -1;min-height:44px}}
  .av-shell{{grid-template-columns:1fr}}
  .av-stage{{padding:16px 14px}}
  .av-frame,.av-studio{{width:162px;height:162px}}
  .av-ring{{width:162px;height:162px}}
  .av-portrait-clip{{width:150px;height:150px}}
  .av-portrait{{width:150px;height:auto;aspect-ratio:1/1}}
  .av-live-dot{{right:11px;bottom:11px}}
  .av-log{{max-height:50dvh;padding:12px}}
  .live-frame-wrap,.live-frame{{min-height:460px;height:calc(100vh - 230px);height:calc(100dvh - 230px);max-height:620px}}
}}
@media (max-width:640px){{
  .card{{padding:15px 14px;border-radius:14px}}
  .banner{{padding:12px 0 18px;margin-bottom:18px}}
  .word{{font-size:clamp(38px,12vw,54px)}}
  .page-h1{{font-size:clamp(22px,6.5vw,28px)}}
  .metrics{{gap:14px 20px}}
  .mval{{font-size:18px}}
  .trust-strip{{padding:10px 12px;gap:8px}}
  .consensus-box{{text-align:left}}
  .av-msg{{max-width:96%;font-size:14px}}
  .ctrl-row{{gap:8px;margin-bottom:14px}}
  h2{{font-size:17.5px;margin:24px 0 10px}}
  .alert-row{{padding:9px 12px;font-size:13px}}
  .live-overlay{{padding:16px}}
}}
@media (max-width:520px){{
  .grid,.two-col,.form-grid{{grid-template-columns:1fr}}
  .kpi-row,.mini-grid{{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}}
}}
@media (prefers-reduced-motion:reduce){{
  *{{animation:none!important;transition:none!important}}
}}
""".strip()


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------


def esc(v: object) -> str:
    return html.escape(str(v), quote=True)


def num(v: object, places: int = 2, dash: str = "—") -> str:
    if v is None or isinstance(v, bool):
        return dash
    try:
        return f"{float(v):.{places}f}"
    except (TypeError, ValueError):
        return dash


def pct(v: object, dash: str = "—") -> str:
    if v is None:
        return dash
    try:
        return f"{float(v):.0f}"
    except (TypeError, ValueError):
        return dash


def _read_json(path: Path) -> dict | list | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def regime_pill(regime: str) -> str:
    """Regime is never colour alone: a dot AND the word."""
    r = esc(regime or "unknown")
    return f'<span class="pill"><span class="dot bg-{r}"></span><span class="{r}">{r}</span></span>'


def light_pill(light: str) -> str:
    """Traffic light with its own semantic classes (distinct from regime dots)."""
    raw = str(light or "—").lower()
    cls = LIGHT_CLASS.get(raw, "tx2")
    bg = f"bg-{cls}" if cls.startswith("light-") else ""
    dot = f'<span class="dot {bg}"></span>' if bg else ""
    return f'<span class="pill">{dot}<span class="{cls}" style="text-transform:uppercase;font-weight:500">{esc(light or "—")}</span></span>'


def all_pairs(state: dict) -> dict[str, dict]:
    """Deduplicated map of every market across universes, preserving FX majors first."""
    out: dict[str, dict] = {}
    markets = state.get("markets", {})
    # Put FX majors first so shared tickers (EURUSD, USDCHF, GBPUSD) keep canonical FX values.
    ordered_keys = ["fx"] + [k for k in markets if k != "fx"]
    for k in ordered_keys:
        uni = markets.get(k)
        if not isinstance(uni, dict):
            continue
        for code, blk in uni.get("pairs", {}).items():
            if code not in out:
                out[code] = blk
    return out


def lead_pair(state: dict) -> tuple[str, dict]:
    fx = state.get("markets", {}).get("fx", {}).get("pairs", {})
    if fx:
        code = next(iter(fx))
        return code, fx[code]
    pairs = all_pairs(state)
    code = next(iter(pairs), "")
    return code, pairs.get(code, {})


QUICK_BAR: tuple[tuple[str, str], ...] = (
    ("index.html", "Overview"),
    ("ask.html", "Ask · Q&A"),
    ("briefing.html", "Avatar Briefing"),
    ("pairs.html", "Pairs"),
    ("treasury.html", "Treasury"),
    ("proof.html", "Proof"),
    ("weekly.html", "Weekly"),
)


def _quick_bar_html(current_page: str) -> str:
    chips = "".join(
        f'<a class="qchip" href="{h}"{" aria-current=page" if h == current_page else ""}>{esc(lbl)}</a>'
        for h, lbl in QUICK_BAR
    )
    return (
        '<div class="qbar" role="navigation" aria-label="Page jump bar">'
        '<span class="qlabel">Jump</span>' + chips + "</div>"
    )


TAB_BAR: tuple[tuple[str, str], ...] = (
    ("index.html", "Overview"),
    ("ask.html", "Ask"),
    ("briefing.html", "Avatar"),
    ("pairs.html", "Pairs"),
)

TAB_MORE_ICON = (
    '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6" fill="currentColor" fill-opacity=".16"/>'
    '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/>'
    '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
    '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6" fill="currentColor" fill-opacity=".16"/>'
)

NAV_LABELS: dict[str, str] = dict(NAV)


def _whisper_bar_html(prefix: str) -> str:
    p = esc(prefix)
    return (
        f'<div id="{p}-whisper-bar" class="whisper-bar">'
        '<div class="whisper-row">'
        f'<select id="{p}-whisper-model" aria-label="Local Whisper model">'
        '<option value="whisper-base" selected>Whisper Base · ~77 MB (default)</option>'
        '<option value="whisper-tiny">Whisper Tiny · ~41 MB (fastest)</option>'
        '<option value="whisper-small">Whisper Small · ~249 MB (accurate)</option>'
        '<option value="whisper-large-v3-turbo">Whisper Large v3 Turbo · ~564 MB (WebGPU)</option>'
        "</select>"
        f'<select id="{p}-whisper-lang" aria-label="Voice language">'
        '<option value="auto" selected>Auto</option>'
        '<option value="english">English</option>'
        '<option value="german">Deutsch</option>'
        '<option value="french">Français</option>'
        "</select>"
        f'<label><input id="{p}-whisper-autosend" type="checkbox" checked><span>Auto-send</span></label>'
        "</div>"
        f'<span id="{p}-whisper-status" class="mono tx3 whisper-status" aria-live="polite">'
        "Local Whisper · loads on click (runs in browser)</span>"
        f'<div id="{p}-whisper-progress" class="whisper-prog" hidden>'
        f'<div id="{p}-whisper-progress-fill" class="whisper-prog-fill"></div></div>'
        f'<div id="{p}-whisper-meter" class="whisper-meter" hidden>'
        f'<div id="{p}-whisper-meter-fill" class="whisper-meter-fill"></div></div>'
        "</div>"
    )


NAV_ICONS: dict[str, str] = {
    "index.html": (
        '<path d="M12 12V3a9 9 0 0 1 6.36 2.64Z" fill="currentColor" fill-opacity=".18" stroke="none"/>'
        '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/>'
        '<path d="M12 12l6.36-6.36"/><circle cx="12" cy="12" r="1.3" fill="currentColor" stroke="none"/>'
    ),
    "ask.html": (
        '<path d="M4.5 5h15a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H9.5l-4.5 3v-3h-.5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/>'
        '<path d="M9.9 9.3a2.15 2.15 0 0 1 4.15.65c0 1.2-2.05 1.55-2.05 2.65"/>'
        '<circle cx="12" cy="14.9" r=".9" fill="currentColor" stroke="none"/>'
    ),
    "briefing.html": (
        '<circle cx="8.5" cy="8" r="3"/><path d="M3.2 19.2a5.3 5.3 0 0 1 10.6 0"/>'
        '<path d="M15.8 8.3a4.8 4.8 0 0 1 0 6.4"/><path d="M18.6 5.6a8.6 8.6 0 0 1 0 11.8"/>'
    ),
    "pairs.html": (
        '<path d="M4.2 10.2A8.2 8.2 0 0 1 18.4 6.5M19 3.6V7h-3.4"/>'
        '<path d="M19.8 13.8A8.2 8.2 0 0 1 5.6 17.5M5 20.4V17h3.4"/>'
        '<path d="M12 7.8v8.4M14 10c0-.9-.9-1.5-2-1.5s-2 .6-2 1.5c0 1.8 4 1.3 4 3.3 0 1-.9 1.6-2 1.6s-2-.6-2-1.6"/>'
    ),
    "treasury.html": (
        '<rect x="3.5" y="4" width="17" height="16" rx="3"/><path d="M7 20v1.5M17 20v1.5"/>'
        '<circle cx="12" cy="12" r="3.6"/>'
        '<path d="M12 8.4V6.8M12 17.2v-1.6M8.4 12H6.8M17.2 12h-1.6"/>'
        '<circle cx="12" cy="12" r="1.1" fill="currentColor" stroke="none"/>'
    ),
    "storms.html": (
        '<path d="M6.8 15.5H6a3.8 3.8 0 0 1-.6-7.5A5.3 5.3 0 0 1 15.8 7a3.6 3.6 0 0 1 1.7 8.5h-1.3"/>'
        '<path d="M12.8 11l-2.8 4.6h3.2L11 21"/>'
    ),
    "proof.html": (
        '<path d="M12 2.6L14.9 5l3.7.4.4 3.7L21.4 12 19 14.9l-.4 3.7-3.7.4L12 21.4 9.1 19l-3.7-.4-.4-3.7L2.6 12 5 9.1l.4-3.7L9.1 5Z" fill="currentColor" fill-opacity=".1"/>'
        '<path d="M8.8 12.2l2.1 2.2 4.5-4.6"/>'
    ),
    "advisor.html": (
        '<path d="M4.9 17.6A8.2 8.2 0 1 1 19.1 17.6"/>'
        '<path d="M5.6 13.5H4M12 7.1V5.5M18.4 13.5H20"/><path d="M12 13.5l3.6-4.3"/>'
        '<circle cx="12" cy="13.5" r="1.4" fill="currentColor" stroke="none"/>'
    ),
    "regime-space.html": (
        '<path d="M12 3l7.8 4.5L12 12 4.2 7.5Z" fill="currentColor" fill-opacity=".15" stroke="none"/>'
        '<path d="M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9L12 3z"/>'
        '<path d="M12 12l7.8-4.5M12 12L4.2 7.5M12 12v9"/>'
    ),
    "probability-space.html": (
        '<path d="M12 3.2L3.8 17.2 12 20.5 20.2 17.2Z"/><path d="M12 3.2V20.5"/>'
        '<path d="M3.8 17.2H20.2" stroke-dasharray="2 2.2" opacity=".55"/>'
        '<circle cx="12" cy="13.5" r="1.4" fill="currentColor" stroke="none"/>'
    ),
    "model-lab.html": (
        '<path d="M7.4 14.5h9.2l2.1 3.7a1.3 1.3 0 0 1-1.1 2H6.4a1.3 1.3 0 0 1-1.1-2Z" fill="currentColor" fill-opacity=".16" stroke="none"/>'
        '<path d="M9.2 3.5h5.6M10.2 3.5v5.2L5 18.2A1.8 1.8 0 0 0 6.6 20.8h10.8a1.8 1.8 0 0 0 1.6-2.6l-5.2-9.5V3.5"/>'
        '<path d="M7.4 14.5h9.2"/>'
    ),
    "strategy-lab.html": (
        '<path d="M6 16.5l3.8-4.2 3 2.2 5.7-7V19.5H6Z" fill="currentColor" fill-opacity=".14" stroke="none"/>'
        '<path d="M4 4.5v15h16"/><path d="M6 16.5l3.8-4.2 3 2.2 5.7-7"/>'
        '<circle cx="18.5" cy="7.5" r="1.5" fill="currentColor" stroke="none"/>'
    ),
    "arcade.html": (
        '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/>'
        '<circle cx="12" cy="12" r="1.3" fill="currentColor" stroke="none"/>'
        '<path d="M12 2.2v2.4M12 19.4v2.4M2.2 12h2.4M19.4 12h2.4"/>'
    ),
    "methodology.html": (
        '<path d="M12 6.5A3.5 3.5 0 0 0 8.5 4H3.5v14.5h5A3.5 3.5 0 0 1 12 20.5a3.5 3.5 0 0 1 3.5-2h5V4h-5A3.5 3.5 0 0 0 12 6.5zM12 6.5v14"/>'
    ),
    "weekly.html": (
        '<rect x="4" y="4.5" width="16" height="16" rx="2.5"/>'
        '<path d="M8.5 2.5v3.5M15.5 2.5v3.5M4 9h16M8 13h8M8 16.5h5"/>'
    ),
    "metrics.html": (
        '<path d="M3.5 19.5h17"/><rect x="5" y="12.5" width="3.2" height="7" rx="1"/>'
        '<rect x="10.4" y="8.5" width="3.2" height="11" rx="1"/>'
        '<rect x="15.8" y="4.5" width="3.2" height="15" rx="1" fill="currentColor" fill-opacity=".2"/>'
    ),
}


def _nav_icon(href: str) -> str:
    body = NAV_ICONS.get(href, "")
    if not body:
        return ""
    return (
        '<span class="nav-ico-wrap">'
        '<svg class="nav-ico" width="18" height="18" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true" focusable="false">{body}</svg></span>'
    )


def _tab_svg(body: str) -> str:
    return (
        '<span class="tab-ico">'
        '<svg class="nav-ico" width="18" height="18" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true" focusable="false">{body}</svg></span>'
    )


def _tab_bar_html(current_page: str) -> str:
    direct_pages = {h for h, _ in TAB_BAR}
    items = "".join(
        f'<a href="{h}"{" aria-current=page" if h == current_page else ""}>'
        f'{_tab_svg(NAV_ICONS.get(h, ""))}<span class="tab-lbl">{esc(lbl)}</span></a>'
        for h, lbl in TAB_BAR
    )
    more_active = ' data-active="true"' if current_page not in direct_pages else ""
    more_btn = (
        f'<button type="button" id="tab-more" aria-controls="sidebar" aria-expanded="false"{more_active}>'
        f'{_tab_svg(TAB_MORE_ICON)}<span class="tab-lbl">More</span></button>'
    )
    return '<nav class="tabbar" aria-label="Quick navigation">' + items + more_btn + "</nav>"


def _sidebar_html(current_page: str, through: str) -> str:
    groups = []
    for group_name, items in NAV_GROUPS:
        links = "".join(
            f'<a href="{h}"{" aria-current=page" if h == current_page else ""}>'
            f"{_nav_icon(h)}<span>{esc(label)}</span></a>"
            for h, label in items
        )
        groups.append(
            f'<div class="nav-grp">{esc(group_name)}</div><nav aria-label="{esc(group_name)}">{links}</nav>'
        )
    return (
        '<aside id="sidebar" class="sidebar" aria-label="Main navigation">'
        '<div class="sb-head">'
        '<a class="brand" href="index.html">FX Regime Radar</a>'
        f'<span class="live"><span class="dot pulse"></span>through {through}</span>'
        "</div>" + "".join(groups) + f'<div class="sb-foot"><strong>{DISCLAIMER}</strong><br>'
        "Causal filtered models · no price-direction forecast.</div>"
        "</aside>"
        '<div id="nav-backdrop" class="backdrop" aria-hidden="true"></div>'
    )


def shell(
    page: str,
    title: str,
    state: dict,
    body: str,
    *,
    heading: str = "",
    subtitle: str = "",
    page_id: str = "",
    use_ui_js: bool = True,
    use_qa_js: bool = False,
) -> str:
    stale = state.get("drift", {}).get("model_stale")
    through = esc(state.get("data_through", ""))
    nav_label = NAV_LABELS.get(page, title)
    badge = '<span class="badge">stale — the last build did not complete</span>' if stale else ""
    qa_js = '<script src="qa-engine.js" defer></script>\n' if use_qa_js else ""
    extra_js = '<script src="radar-ui.js" defer></script>' if use_ui_js else ""
    h1_html = f'<h1 class="page-h1">{esc(heading)}</h1>' if heading else ""
    sub_html = f'<p class="sub">{esc(subtitle)}</p>' if subtitle else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{esc(title)} · FX Regime Radar</title>
<meta name="description" content="Current market regime, 5-day change risk and anomaly readings for {len(all_pairs(state))} markets. {DISCLAIMER}">
<meta name="theme-color" content="{tk.TOKENS['surface']['nimbus']}">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="FX Radar">
<meta name="mobile-web-app-capable" content="yes">
<link rel="manifest" href="manifest.webmanifest">
<link rel="apple-touch-icon" href="icon-180.png">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<style>{stylesheet()}</style>
<link rel="preload" as="style" href="{tk.FONT_IMPORT}" onload="this.rel='stylesheet'">
</head>
<body data-page="{esc(page_id)}">
<div class="shell">
{_sidebar_html(page, through)}
<div class="content">
<header class="mbar">
<button type="button" id="nav-toggle" class="mbtn" aria-controls="sidebar" aria-expanded="false" aria-label="Toggle navigation menu">☰</button>
<div class="mbar-title">
<a class="brand" href="index.html">FX Regime Radar</a>
<span id="mbar-page" class="mbar-page">{esc(nav_label)}</span>
</div>
<span class="live mbar-live"><span class="dot pulse"></span>{through}</span>
</header>
<main class="wrap" data-through="{through}">
{_quick_bar_html(page)}
{h1_html}{sub_html}{badge}
{body}
</main>
<footer class="wrap">
<p><strong>{DISCLAIMER}</strong></p>
<p>{NO_DIRECTION}</p>
<p class="mono tx3">data through {through} · built {esc(state.get("generated_at", ""))} · <a href="state.json">state.json</a> · <a href="feed.xml">RSS</a> · <a href="docs/how-the-radar-works.html">how it works</a></p>
</footer>
</div>
</div>
{_tab_bar_html(page)}
<script src="app.js" defer></script>
{qa_js}{extra_js}
</body>
</html>
"""


# ---------------------------------------------------------------------------------------------
# shared summary & overview helpers
# ---------------------------------------------------------------------------------------------


def condition_banner(code: str, p: dict, state: dict) -> str:
    regime = str(p.get("regime", "unknown"))
    lo, hi = p.get("risk_lo"), p.get("risk_hi")
    band = f"{num(lo)} to {num(hi)}" if lo is not None and hi is not None else "—"
    return f"""<section class="banner">
<p class="eyebrow">{esc(p.get("label", code))} · through {esc(state.get("data_through", ""))}</p>
<p class="word {esc(regime)}">{esc(regime)}</p>
<p class="gloss">{esc(REGIME_GLOSS.get(regime, ""))} — day {esc(p.get("days_in_regime", "—"))} of this regime.</p>
<div class="metrics">
<div><span class="mlabel">change risk, 5 day</span><span class="mval">{num(p.get("change_risk_5d"))}</span><span class="tx3">band {esc(band)}</span></div>
<div><span class="mlabel">siren</span><span class="mval">{pct(p.get("anomaly_pct"))}<span class="tx3" style="font-size:13px"> of 100</span></span><span class="tx3">how unusual today is</span></div>
<div><span class="mlabel">model agreement</span><span class="mval">{esc(p.get("agreement", "—"))}<span class="tx3" style="font-size:13px"> of 3</span></span><span class="tx3">independent voters</span></div>
</div>
<div class="chip-row" style="margin-top:16px">
<a class="qchip" href="ask.html">Open Ask Q&amp;A session →</a>
<a class="qchip" href="briefing.html">Open Avatar chat briefing →</a>
<a class="qchip" href="weekly.html">Read weekly summary →</a>
<a class="qchip" href="treasury.html">Treasury calculator →</a>
</div>
</section>"""


def market_table(uni: dict, name: str) -> str:
    rows = []
    for code, p in uni.get("pairs", {}).items():
        lo, hi = p.get("risk_lo"), p.get("risk_hi")
        band = f"{num(lo)}–{num(hi)}" if lo is not None and hi is not None else "—"
        rows.append(
            f"<tr><td>{esc(p.get('label', code))}</td>"
            f"<td>{regime_pill(str(p.get('regime', '')))}</td>"
            f"<td class=num>{num(p.get('change_risk_5d'))}</td>"
            f"<td class='num tx3'>{esc(band)}</td>"
            f"<td class=num>{pct(p.get('anomaly_pct'))}</td>"
            f"<td class=num>{esc(p.get('days_in_regime', '—'))}</td>"
            f"<td class=num>{esc(p.get('agreement', '—'))}/3</td></tr>"
        )
    return f"""<h2>{esc(uni.get("label", name))}</h2>
<div class="card scroll"><table>
<thead><tr><th>market</th><th>regime</th><th class=num>change risk</th><th class=num>band</th>
<th class=num>siren</th><th class=num>days</th><th class=num>agree</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>"""


# ---------------------------------------------------------------------------------------------
# 16 pages (Radar · Analysis · About)
# ---------------------------------------------------------------------------------------------


def page_overview(state: dict) -> str:
    code, p = lead_pair(state)
    pairs = all_pairs(state)
    counts: dict[str, int] = {}
    for blk in pairs.values():
        r = str(blk.get("regime", "?"))
        counts[r] = counts.get(r, 0) + 1
    chips = "".join(
        f'<div class="card"><h3>{esc(r)}</h3>'
        f'<p class="mono" style="font-size:28px;margin:0;color:var(--{esc(r)})">{n}</p>'
        f'<p class="tx3" style="margin:4px 0 0;font-size:13px">of {len(pairs)} unique markets</p></div>'
        for r, n in sorted(counts.items(), key=lambda kv: -kv[1])
    )
    summary_parts = [f"{n} {r}" for r, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    summary_card = (
        '<div class="card" style="margin-bottom:20px">'
        "<h3>Executive daily summary</h3>"
        f'<p class="tx2" style="margin:0 0 10px">As of <span class="mono">{esc(state.get("data_through", ""))}</span>, '
        f'the radar tracks <span class="mono">{len(pairs)}</span> unique markets across FX majors, G10, emerging FX, and crypto '
        f"({esc(', '.join(summary_parts))}). "
        f'Lead pair <strong>{esc(p.get("label", code))}</strong> is in {regime_pill(str(p.get("regime", "unknown")))} '
        f'with 5-day change risk <span class="mono">{num(p.get("change_risk_5d"))}</span> and siren '
        f'<span class="mono">{pct(p.get("anomaly_pct"))}/100</span>.</p>'
        '<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:13.5px">'
        '<a href="briefing.html">Avatar chat briefing →</a>'
        '<a href="ask.html">Ask Q&amp;A with receipts →</a>'
        '<a href="weekly.html">Full weekly report →</a>'
        '<a href="proof.html">Verify SHA-256 ledger →</a>'
        "</div></div>"
    )
    tables = [market_table(uni, name) for name, uni in state.get("markets", {}).items()]
    body = (
        '<div id="overview-app">'
        + condition_banner(code, p, state)
        + summary_card
        + f'<h2>Today across every board</h2><div class="grid">{chips}</div>'
        + "\n".join(tables)
        + "</div>"
    )
    return shell("index.html", "Overview", state, body, page_id="overview")


def page_ask(state: dict) -> str:
    # Bake real cached CB receipts so Ask is verifiable & informative even without JS.
    receipt_cards = []
    cb_dir = ROOT / "data" / "cb"
    for bank, inst in (("SNB", "SNB"), ("ECB", "ECB"), ("FOMC", "Fed"), ("BOE", "BoE")):
        files = (
            sorted(cb_dir.glob(f"{bank}_????-??-??.json"), reverse=True) if cb_dir.exists() else []
        )
        if not files:
            continue
        doc = _read_json(files[0])
        if not isinstance(doc, dict) or not doc.get("text"):
            continue
        url = str(doc.get("url", ""))
        domain = url.split("/")[2].removeprefix("www.") if "://" in url else ""
        receipt_cards.append(
            f'<div class="card"><h3>{esc(inst)} · {esc(str(doc.get("published_at", ""))[:10])}</h3>'
            '<p class="tx2" style="font-size:13px;margin:0 0 8px">'
            "Official central-bank statement archived on file with SHA-256 receipt. "
            "Ask above for verbatim excerpts or open the official source.</p>"
            f'<div class="chip-row"><span class="rchip">{esc(domain)}</span>'
            f'<span class="rchip">sha {esc(str(doc.get("sha256", ""))[:8])}</span>'
            f'<a href="{esc(url)}" target="_blank" rel="noopener" style="font-size:12px">source ↗</a>'
            "</div></div>"
        )
    examples = [
        ("Summary of today", "Give me today's market summary"),
        ("Hedge €500k EUR/USD", "Should I hedge €500k EUR/USD over 4 weeks?"),
        (
            "CHF 250k GBP plan",
            "I have CHF 250,000 exposed to GBP, what conservative plan makes sense?",
        ),
        ("FX & crypto allocation", "How should I allocate risk across FX and crypto right now?"),
        ("VaR vs Expected Shortfall", "What is Expected Shortfall vs VaR?"),
        ("SNB statement", "What did the SNB say this month?"),
        ("ECB decision", "What did the ECB announce?"),
        ("Stocks or Bitcoin?", "Is it a good time to invest in stocks or bitcoin?"),
    ]
    ex_btns = "".join(
        f'<button type="button" class="btn-sec" data-ask-example="{esc(q)}">{esc(lbl)}</button>'
        for lbl, q in examples
    )
    body = f"""<div id="ask-app">
<div class="card" style="margin-bottom:16px">
<h3>Question &amp; answer session</h3>
<p class="tx2" style="margin:0 0 12px;font-size:14px">Ask naturally about any of the 23 tracked FX and crypto markets, structured hedging plans with your own exposure amount and horizon, portfolio risk budgets, official central-bank statements (SNB, ECB, Fed, BoE, BIS) with SHA-256 receipts, or investment risk concepts. Follow-up questions remember your active market, amount, horizon, and risk tolerance.</p>
<form id="ask-form" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
<input id="ask-input" type="text" placeholder="Ask about hedging €500k EUR/USD, FX &amp; crypto risk allocation, SNB/ECB statements, or any risk concept…" aria-label="Ask a question" style="flex:1;min-width:min(220px,100%)">
<button type="button" id="ask-mic" class="btn-sec" aria-pressed="false">Mic</button>
<button type="submit" class="btn">Ask</button>
</form>
{_whisper_bar_html("ask")}
<div class="chip-row" style="margin:0 0 12px">{ex_btns}</div>
<div style="display:flex;gap:14px;flex-wrap:wrap;align-items:center;border-top:1px solid var(--line);padding-top:10px">
<label style="flex-direction:row;align-items:center;gap:8px;cursor:pointer">
<input id="ask-decision-toggle" type="checkbox" checked style="width:auto;min-height:auto">
<span>Include deterministic hedging &amp; risk-sizing decision support</span>
</label>
<div style="margin-left:auto;display:flex;gap:8px">
<button type="button" id="ask-copy" class="btn-sec">Copy questions</button>
<button type="button" id="ask-clear" class="btn-sec">Clear session</button>
</div>
</div>
</div>
<div id="ask-ctx" class="qa-ctx" hidden></div>
<div id="ask-log">
<div class="state"><strong>Start a Q&amp;A session.</strong>Click any example above or type your own question. Every answer stays in your session log with deterministic hedging ladders, risk budgets, timestamps, and SHA-256 source receipts.</div>
</div>
<h2>Latest official central-bank statements on file</h2>
<div id="ask-cb-archive"><div class="grid">{"".join(receipt_cards)}</div></div>
</div>"""
    return shell(
        "ask.html",
        "Ask · Q&A",
        state,
        body,
        heading="Ask — question & answer session",
        subtitle="Conversational market Q&A, deterministic hedging & risk-sizing decision support, official central-bank receipts, and constitutional guardrails.",
        page_id="ask",
        use_qa_js=True,
    )


def page_briefing(state: dict) -> str:
    pack = _read_json(ROOT / "data" / "avatar_context.json") or {}
    greeting = str(
        pack.get("greeting")
        or f"Hello — I am FX Regime Radar's AI presenter. Data through {state.get('data_through', '')}."
    )
    disclosure = (
        "You are interacting with an AI presenter. Educational tool. Not investment advice."
    )
    prompts = [
        ("Daily summary", "Give me today's market summary"),
        ("Hedge €500k EUR/USD", "Should I hedge €500k EUR/USD over 4 weeks?"),
        ("Risk allocation", "How should I allocate risk across FX and crypto right now?"),
        ("Compare EUR/USD vs GBP/USD", "Compare EUR/USD vs GBP/USD"),
        ("Next scheduled event", "When is the next ECB or FOMC meeting?"),
        ("Latest SNB statement", "What did the SNB say?"),
        ("Live ledger proof", "How is the live ledger doing?"),
        ("VaR vs Shortfall", "What is Expected Shortfall vs VaR?"),
        ("Test refusal", "Will the euro rise next week?"),
    ]
    prompt_btns = "".join(
        f'<button type="button" class="btn-sec" data-av-prompt="{esc(q)}">{esc(lbl)}</button>'
        for lbl, q in prompts
    )
    # Photorealistic studio presenter frame built strictly from CSS custom properties (zero hex literals).
    presenter_stage = (
        '<div id="av-face" class="av-frame av-studio">'
        '<svg id="av-ring" class="av-ring" width="236" height="236" viewBox="0 0 236 236" aria-hidden="true">'
        '<circle cx="118" cy="118" r="114" fill="none" stroke="var(--line-hex)" stroke-width="1.5"/>'
        '<circle id="av-ring-arc" cx="118" cy="118" r="114" fill="none" stroke="var(--beacon)" '
        'stroke-width="2.5" stroke-linecap="round" stroke-dasharray="140 576" '
        'transform="rotate(-90 118 118)" opacity="0.65"/>'
        "</svg>"
        '<div class="av-portrait-clip">'
        '<img id="av-portrait" class="av-portrait" src="presenter.webp" width="220" height="220" '
        'alt="FX Regime Radar AI studio presenter" decoding="async" fetchpriority="high">'
        "</div>"
        '<span id="av-live-dot" class="av-live-dot" aria-hidden="true"></span>'
        "</div>"
        '<canvas id="av-wave" class="av-wave" width="184" height="30" aria-hidden="true"></canvas>'
    )
    body = f"""<div id="briefing-app">
<div class="av-disclose"><span class="dot"></span><span>{esc(disclosure)}</span></div>
<div class="ctrl-row">
<div class="seg-group" role="tablist" aria-label="Presenter mode">
<button type="button" id="av-mode-live" class="seg active" role="tab" aria-selected="true" aria-controls="av-pane-live">Live Video Presenter (Anam)</button>
<button type="button" id="av-mode-grounded" class="seg" role="tab" aria-selected="false" aria-controls="av-pane-grounded">Instant Studio Chat + Local Whisper</button>
</div>
<a href="{esc(PRESENTER_URL)}" target="_blank" rel="noopener" style="font-size:13px;margin-left:auto">Open full-screen studio ↗</a>
</div>

<div id="av-pane-live" role="tabpanel" aria-labelledby="av-mode-live">
<div class="card">
<div class="ctrl-row" style="margin-bottom:10px">
<h3 style="margin:0">Live Video Presenter</h3>
<span class="live-badge">Anam · Cara-4.1 Express</span>
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-left:auto">
<button type="button" id="av-back-grounded" class="btn-sec">Instant Studio Chat + Local Whisper</button>
<button type="button" id="av-live-reload" class="btn-sec">Reload stream</button>
</div>
</div>
<p class="tx2" style="margin:0 0 12px;font-size:13.5px">Real-time photorealistic WebRTC video grounded strictly in today's published FX Regime Radar numbers. Press Start session inside the studio to connect, or switch to Instant Studio Chat + Local Whisper anytime for on-device voice and offline answers.</p>
<div class="live-frame-wrap">
<div id="av-live-overlay" class="live-overlay">
<img src="presenter.webp" width="96" height="96" alt="FX Regime Radar studio presenter preview" decoding="async">
<div style="font-family:var(--disp);font-weight:500;font-size:15.5px">Connecting to live video studio…</div>
<p id="av-live-note" class="tx2" style="margin:0;max-width:46ch;font-size:13px">The live studio wakes on demand (a few seconds on cold start). Photorealistic WebRTC video streams automatically when active; otherwise the studio portrait takes over with browser speech.</p>
</div>
<iframe id="av-live-frame" class="live-frame" data-src="{esc(PRESENTER_URL)}" title="FX Regime Radar Live Video Presenter" allow="microphone; autoplay; camera; clipboard-write"></iframe>
</div>
</div>
</div>

<div id="av-pane-grounded" role="tabpanel" aria-labelledby="av-mode-grounded" style="display:none">
<div class="av-shell">
<div class="av-stage">
{presenter_stage}
<div style="font-family:var(--disp);font-weight:500;font-size:17px;letter-spacing:-.015em">FX Radar Presenter</div>
<div id="av-status" class="mono tx3" style="font-size:11.5px;margin:4px 0 6px">ready · grounded in today's pack</div>
<div id="av-voice-meta" class="av-voice-meta">studio presenter · browser voice</div>
<label style="flex-direction:row;align-items:center;justify-content:center;gap:8px;margin-bottom:10px;cursor:pointer">
<input id="av-voice" type="checkbox" checked style="width:auto;min-height:auto">
<span>Read answers aloud</span>
</label>
<div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
<button type="button" id="av-speak-btn" class="btn-sec">Speak reply</button>
<button type="button" id="av-mic" class="btn-sec" aria-pressed="false">Mic</button>
<button type="button" id="av-clear" class="btn-sec">Reset</button>
</div>
<p class="tx3" style="font-size:11.5px;margin:12px 0 0">Free on-device studio presenter with local Whisper voice and browser speech. Speaks exclusively from committed daily artifacts, the sealed ledger, official CB quotes, and methodology notes.</p>
</div>

<div>
<div id="av-log" class="av-log" aria-live="polite">
<div class="av-msg bot"><div>{esc(greeting)}</div>
<div class="chip-row"><span class="rchip">today's published state ({esc(state.get("data_through", ""))})</span><span class="rchip">the sealed forecast ledger</span></div>
</div>
</div>
<form id="av-form" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
<input id="av-input" type="text" placeholder="Ask the presenter about any market, summary, comparison, event, CB statement, or ledger…" aria-label="Message the AI presenter" style="flex:1;min-width:min(200px,100%)">
<button type="submit" class="btn">Send</button>
</form>
{_whisper_bar_html("av")}
<div class="chip-row">{prompt_btns}</div>
</div>
</div>
</div>
</div>"""
    return shell(
        "briefing.html",
        "Briefing · Live AI Presenter",
        state,
        body,
        heading="Briefing — live AI presenter",
        subtitle="Speak or type with a live photorealistic video presenter strictly grounded in today's published artifacts, or switch to instant on-device studio chat.",
        page_id="briefing",
        use_qa_js=True,
    )


def page_pairs(state: dict) -> str:
    sections = []
    for name, uni in state.get("markets", {}).items():
        cards = []
        for code, p in uni.get("pairs", {}).items():
            lo, hi = p.get("risk_lo"), p.get("risk_hi")
            band = f"{num(lo)} to {num(hi)}" if lo is not None and hi is not None else "—"
            cards.append(
                f'<div class="card"><h3>{esc(p.get("label", code))}</h3>'
                f'<p style="margin:0 0 12px;font-family:var(--disp);font-size:26px" class="{esc(p.get("regime", ""))}">{esc(p.get("regime", ""))}</p>'
                f"<table><tbody>"
                f'<tr><td class=tx3>change risk</td><td class=num>{num(p.get("change_risk_5d"))}</td></tr>'
                f'<tr><td class=tx3>band</td><td class="num tx3">{esc(band)}</td></tr>'
                f'<tr><td class=tx3>siren</td><td class=num>{pct(p.get("anomaly_pct"))}</td></tr>'
                f'<tr><td class=tx3>day of regime</td><td class=num>{esc(p.get("days_in_regime", "—"))}</td></tr>'
                f'<tr><td class=tx3>agreement</td><td class=num>{esc(p.get("agreement", "—"))}/3</td></tr>'
                f"</tbody></table></div>"
            )
        sections.append(
            f'<h2>{esc(uni.get("label", name))}</h2><div class="grid">{"".join(cards)}</div>'
        )
    body = '<div id="pairs-app"></div>' + "\n".join(sections)
    return shell(
        "pairs.html",
        "Pairs",
        state,
        body,
        heading="Every market, side by side",
        subtitle="Interactive regime orb, causal close-and-band chart, one-year replay, out-of-sample anatomy, and anomaly siren.",
        page_id="pairs",
    )


def page_treasury(state: dict) -> str:
    lights = state.get("treasury", {})
    pairs = all_pairs(state)
    if not lights:
        baked = (
            '<div class="state"><strong>No treasury reading published today.</strong>'
            "The daily build writes this file after the models score. If it is missing, the "
            "build did not finish — the Overview still shows the market state it did compute.</div>"
        )
    else:
        rows = []
        for code, blk in lights.items():
            label = pairs.get(code, {}).get("label", code)
            rows.append(
                f'<div class="card"><h3>{esc(label)}</h3>'
                f'<p style="margin:0 0 10px;font-family:var(--disp);font-size:24px">{light_pill(str(blk.get("light", "—")))}</p>'
                f'<p class="tx2" style="margin:0;font-size:14px">{esc(blk.get("reason", ""))}</p></div>'
            )
        baked = f'<div class="grid">{"".join(rows)}</div>'
    note = (
        '<div class="state" style="margin-top:24px"><strong>What this is, and what it is not.</strong>'
        "This light reflects how much risk the current regime carries and how close the next "
        "scheduled event is. It is not a view on where the rate will go, and it is not a "
        "recommendation for your situation. Sizing a hedge against a real exposure is a "
        "conversation with your bank or a licensed adviser.</div>"
    )
    body = baked + '<div id="treasury-calc" style="margin-top:20px"></div>' + note
    return shell(
        "treasury.html",
        "Treasury",
        state,
        body,
        heading="Risk conditions for hedgers",
        subtitle="Regime-conditional 1-week VaR & Expected Shortfall calculator, traffic light, and deterministic tranche ladder.",
        page_id="treasury",
    )


def page_storms(state: dict) -> str:
    replays = _read_json(ROOT / "data" / "storm_replays.json") or {}
    cards = []
    for entry in replays.values():
        st = entry.get("storyline") or {}
        lag = st.get("alarm_to_flip_days")
        lag_s = f"{lag:+d} d" if isinstance(lag, int) else "—"
        cards.append(
            f'<div class="card"><h3>{esc(entry.get("title", ""))} · {esc(entry.get("pair", ""))}</h3>'
            f'<p class="tx2" style="font-size:13.5px;margin:0 0 10px">{esc(entry.get("causal_note", ""))}</p>'
            f"<table><tbody>"
            f'<tr><td class=tx3>first alarm</td><td class=num>{esc(st.get("first_alarm") or "none")}</td></tr>'
            f'<tr><td class=tx3>first crisis</td><td class=num>{esc(st.get("first_crisis") or "none")}</td></tr>'
            f"<tr><td class=tx3>alarm → flip</td><td class=num>{esc(lag_s)}</td></tr>"
            f'<tr><td class=tx3>peak siren</td><td class=num>{pct(st.get("peak_siren_pct"))}</td></tr>'
            f"</tbody></table></div>"
        )
    fallback = (
        f'<div class="grid">{"".join(cards)}</div>'
        if cards
        else '<div class="state"><strong>Causal storm replays.</strong>Named episodes — the 2015 Swiss franc shock, Brexit, March 2020, and 2022 — replayed day by day with strict causal truncation.</div>'
    )
    body = f'<div id="storms-app">{fallback}</div>'
    return shell(
        "storms.html",
        "Storms",
        state,
        body,
        heading="When the weather turned",
        subtitle="Three flagship storms replayed day by day through the real causal scoring path, including honest misses.",
        page_id="storms",
    )


def page_proof(state: dict) -> str:
    led = state.get("ledger", {})
    live_full = _read_json(ROOT / "data" / "live_record.json") or {}
    fz = live_full.get("frozen_test") or {}
    cov = _read_json(ROOT / "data" / "conformal_coverage.json") or {}
    status = _read_json(ROOT / "data" / "status.json") or {}
    board = (
        _read_json(ROOT / "reports" / "live_scoreboard.json") or live_full.get("scoreboard") or []
    )
    resolved = led.get("n_resolved") or 0
    live = num(led.get("live_brier"), 3) if resolved else "not yet"
    base_brier = fz.get("base_rate_brier", 0.136)
    base_pr = fz.get("base_rate_pr_auc", 0.162)
    models_state = (
        "stale"
        if status.get("model_stale")
        else f"fresh (through {status.get('data_through', state.get('data_through', '—'))})"
    )
    rows = [
        ("days live", led.get("days_live", "—")),
        ("forecasts written", led.get("n_forecasts", "—")),
        ("resolved so far", resolved),
        ("live Brier score", live),
        (
            "frozen Brier (test, 2019+)",
            f"{num(led.get('frozen_brier'), 3)} (base rate {num(base_brier, 3)})",
        ),
        (
            "frozen PR-AUC (test, 2019+)",
            f"{num(led.get('frozen_pr_auc'), 3)} (base rate {num(base_pr, 3)})",
        ),
        (
            "precision / recall @ 0.22 (test)",
            f"{num(fz.get('precision'), 3)} / {num(fz.get('recall'), 3)}",
        ),
        ("conformal coverage (test, target 90%)", num(led.get("coverage_frozen"), 3)),
        ("models", models_state),
        ("chain head", led.get("chain_head_short", "—")),
    ]
    table = "".join(
        f"<tr><td class=tx2>{esc(k)}</td><td class=num>{esc(v)}</td></tr>" for k, v in rows
    )
    sb_rows = "".join(
        f"<tr><td>{esc(r.get('family', ''))}</td><td class=mono>{esc(r.get('model_version', ''))}</td>"
        f"<td class=mono>{esc(r.get('since') or '—')}</td>"
        f"<td class=mono>{esc(r.get('through') or '—')}</td>"
        f"<td class=num>{esc(r.get('n_forecasts', '—'))}</td>"
        f"<td class=num>{esc(r.get('n_resolved', '—'))}</td>"
        f"<td class=num>{num(r.get('brier'), 4)}</td>"
        f"<td class=num>{num(r.get('base_rate_brier'), 4)}</td>"
        f"<td class=num>{num(r.get('pr_auc'), 3)}</td>"
        f"<td class=num>{num(r.get('precision'), 2)}</td>"
        f"<td class=num>{num(r.get('recall'), 2)}</td></tr>"
        for r in board
    )
    sb_html = (
        '<h2>Live champion vs challenger scoreboard</h2><div class="card scroll"><table>'
        "<thead><tr><th>family</th><th>model version</th><th>since</th><th>through</th>"
        "<th class=num>forecasts</th><th class=num>resolved</th><th class=num>live Brier</th>"
        "<th class=num>base-rate Brier</th><th class=num>PR-AUC</th>"
        "<th class=num>precision</th><th class=num>recall</th></tr></thead>"
        f"<tbody>{sb_rows}</tbody></table></div>"
        if sb_rows
        else ""
    )
    per_reg = (cov.get("frozen_test") or {}).get("per_regime") or {}
    q_map = cov.get("q") or {}
    cov_rows = []
    for rg, v in per_reg.items():
        cov_val = v.get("coverage") if isinstance(v, dict) else v
        cov_str = f"{float(cov_val) * 100:.1f}%" if cov_val is not None else "—"
        cov_rows.append(
            f"<tr><td>{regime_pill(rg)}</td><td class=num>{num(q_map.get(rg), 3)}</td>"
            f"<td class=num>{cov_str}</td></tr>"
        )
    cov_html = (
        '<div class="two-col" style="margin-top:20px">'
        '<div class="card"><h3>120-day rolling coverage (frozen test, target 90%)</h3>'
        '<canvas id="proof-cov-canvas" aria-label="Rolling conformal coverage"></canvas></div>'
        '<div class="card scroll"><h3>Coverage by regime</h3><table>'
        "<thead><tr><th>regime</th><th class=num>conformal q</th><th class=num>empirical</th></tr></thead>"
        f"<tbody>{''.join(cov_rows)}</tbody></table></div></div>"
        if cov_rows
        else '<div class="card" style="margin-top:20px"><canvas id="proof-cov-canvas"></canvas></div>'
    )
    intro = (
        '<div class="state"><strong>Every forecast is written down before its outcome is known.</strong>'
        "The ledger is append-only and hash-chained: each row carries the hash of the one before "
        "it, so editing any past forecast changes every hash after it and the head no longer "
        "matches. You do not have to take our word for the record — recompute the chain right "
        "in your browser or with the standard-library Python verifier.</div>"
    )
    cli_snippet = (
        f"git clone {esc(REPO_URL)} &amp;&amp; cd fx-regime-radar\n"
        "python3 scripts/verify_ledger.py            # prints VALID/BROKEN + head hash\n"
        "cat data/ledger_head.txt                    # compare with the hash committed by the daily Action"
    )
    verify_box = (
        '<div class="card" style="margin-top:20px">'
        "<h3>Independent cryptographic verification</h3>"
        '<p class="tx2" style="margin:0 0 12px;font-size:13.5px">Recompute every SHA-256 link in '
        "<code>data/ledger.jsonl</code> directly inside your browser via Web Crypto, download the raw "
        "JSONL ledger, or verify on a fresh clone with standard-library Python only:</p>"
        '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px">'
        '<button type="button" id="proof-verify-btn" class="btn">Verify SHA-256 chain in browser</button>'
        '<a class="btn-sec" href="data/ledger.jsonl" download="ledger.jsonl">Download ledger.jsonl</a>'
        '<span id="proof-verify-out" class="mono tx2" style="font-size:13px">Ready · downloads data/ledger.jsonl on click</span>'
        "</div>"
        '<pre class="mono scroll" style="margin:0;padding:12px 14px;border-radius:12px;'
        'background:var(--nimbus);border:1px solid var(--line);font-size:12px;line-height:1.55;color:var(--tx2)">'
        f"{cli_snippet}</pre></div>"
    )
    body = f"""{intro}
<h2>The record so far</h2>
<div class="card scroll"><table><tbody>{table}</tbody></table></div>
<p class="tx3" style="font-size:13px;margin-top:12px">A live Brier score reads "not yet" until
forecasts mature. It is not zero — zero would mean a perfect score, and nothing has resolved.
We never report plain accuracy because regime transitions are rare (~16% base rate).</p>
{verify_box}
{sb_html}
{cov_html}
<div id="proof-extras"></div>"""
    return shell(
        "proof.html",
        "Proof",
        state,
        body,
        heading="The record, and how to check it",
        subtitle="Append-only SHA-256 forecast ledger, frozen 2019+ test benchmarks with base-rate comparisons, and conformal coverage.",
        page_id="proof",
    )


def page_advisor(state: dict) -> str:
    adv = _read_json(ROOT / "data" / "advisor.json") or {}
    ms = adv.get("markets") or {}
    cards = "".join(
        f'<div class="card"><div class="kv"><strong>{esc(m.get("label", k))}</strong>'
        f'{regime_pill(str(m.get("regime", "calm")))}</div>'
        f'<div class="mono tx2" style="font-size:13px;margin-top:8px">stability {pct(m.get("stability"))}/100 ({esc(m.get("stability_word", ""))}) · '
        f'risk budget {pct(float(m.get("risk_budget", {}).get("budget", 0)) * 100)}%</div></div>'
        for k, m in ms.items()
    )
    fallback = (
        f'<div class="grid">{cards}</div>'
        if cards
        else '<div class="state"><strong>Market Stability Index &amp; Risk Budget.</strong>Stability gauges, durability, sizing calculator, and grounded Q&amp;A across universes.</div>'
    )
    body = f'<div id="advisor-app">{fallback}</div>'
    return shell(
        "advisor.html",
        "Advisor",
        state,
        body,
        heading="Advisor — stability & risk budget",
        subtitle="Market Stability Index (0–100), regime durability, volatility-targeted sizing calculator, and grounded Q&A. No direction modelled.",
        page_id="advisor",
    )


def page_regime_space(state: dict) -> str:
    body = (
        '<div id="regime-space-app"><div class="state"><strong>Interactive 3D state-space portrait.</strong>'
        "Every historical trading day plotted by log volatility (X), 1-month momentum (Y), and a "
        "selectable Z-axis (HMM entropy, 20-day correlation, volatility ratio, 5-day change risk, or "
        "days in regime), with the latest 60-day trajectory highlighted. Drag the canvas to orbit.</div></div>"
    )
    return shell(
        "regime-space.html",
        "Regime space",
        state,
        body,
        heading="Regime space",
        subtitle="3D feature-space cloud and 60-day market trajectory across EUR/USD, USD/CHF, and GBP/USD.",
        page_id="regime-space",
    )


def page_probability_space(state: dict) -> str:
    body = (
        '<div id="prob-space-app"><div class="state"><strong>Regime probability tetrahedron &amp; PCA landscape.</strong>'
        "Left: the 4-state HMM simplex where every trading day sits inside a regular tetrahedron "
        "whose vertices are calm, trend, chop, and crisis. Right: the train-only PCA market landscape "
        "fitted exclusively on pre-2017 rows and projected forward without leakage. Drag either view to orbit.</div></div>"
    )
    return shell(
        "probability-space.html",
        "Probability space",
        state,
        body,
        heading="Probability space",
        subtitle="Filtered 4-state probability simplex and train-only PCA market landscape.",
        page_id="probability-space",
    )


def page_model_lab(state: dict) -> str:
    ml = _read_json(ROOT / "data" / "model_lab.json") or {}
    fc_rows = "".join(
        f"<tr><td>{esc(e.get('estimator', ''))}</td>"
        f"<td class=num>{num(e.get('threshold'), 2)}</td>"
        f"<td class=num>{num((e.get('val') or {}).get('pr_auc'), 3)}</td>"
        f"<td class=num>{num((e.get('test') or {}).get('pr_auc'), 3)}</td>"
        f"<td class=num>{num((e.get('test') or {}).get('brier'), 4)}</td></tr>"
        for e in (ml.get("forecasters") or [])
    )
    fallback = (
        '<div class="card scroll"><h3>Forecaster engines (frozen test, never accuracy)</h3><table>'
        "<thead><tr><th>engine</th><th class=num>thr</th><th class=num>val PR-AUC</th>"
        "<th class=num>test PR-AUC</th><th class=num>test Brier</th></tr></thead>"
        f"<tbody>{fc_rows}</tbody></table></div>"
        if fc_rows
        else '<div class="state"><strong>Model lab.</strong>Side-by-side comparison of the champion HMM against statistical jump and GMM lenses, plus XGBoost, HistGB, and Logistic forecasters.</div>'
    )
    body = f'<div id="model-lab-app">{fallback}</div>'
    return shell(
        "model-lab.html",
        "Model lab",
        state,
        body,
        heading="Model lab",
        subtitle="Compare the champion filtered HMM against Jump and GMM research lenses, plus frozen forecaster engines.",
        page_id="model-lab",
    )


def page_strategy_lab(state: dict) -> str:
    met = _read_json(ROOT / "data" / "strategy_metrics.json") or []
    rows = "".join(
        f"<tr><td>{esc(r.get('strategy', ''))}</td><td>{esc(r.get('kind', ''))}</td>"
        f"<td class=num>{num(float(r.get('cagr', 0)) * 100, 1)}%</td>"
        f"<td class=num>{num(r.get('sharpe'), 2)}</td>"
        f"<td class=num>{num(float(r.get('max_drawdown', 0)) * 100, 1)}%</td></tr>"
        for r in met
        if isinstance(r, dict) and r.get("split") == "test"
    )
    fallback = (
        '<div class="card scroll"><h3>Frozen test-split metrics (2019+, net &amp; gross)</h3><table>'
        "<thead><tr><th>strategy</th><th>kind</th><th class=num>CAGR</th>"
        "<th class=num>Sharpe</th><th class=num>max DD</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
        if rows
        else '<div class="state"><strong>Strategy lab.</strong>Research backtest demonstration on daily data with strict next-day lag and volatility-scaled transaction costs.</div>'
    )
    body = f'<div id="strategy-lab-app">{fallback}</div>'
    return shell(
        "strategy-lab.html",
        "Strategy lab",
        state,
        body,
        heading="Strategy lab",
        subtitle="Research demonstration on daily data — gross vs net of volatility-scaled costs, breakeven stress, and bootstrap drawdowns.",
        page_id="strategy-lab",
    )


def page_arcade(state: dict) -> str:
    body = (
        '<div id="arcade-app"><div class="state"><strong>Weekly calibration game &amp; storm gallery.</strong>'
        "Pick a local nickname (stored only in your browser), lock your 5-day regime-change probability "
        "before seeing the model's number, and explore five verified historical currency storms. "
        "No account, no email, no money — scored honestly by Brier score.</div></div>"
    )
    return shell(
        "arcade.html",
        "Arcade",
        state,
        body,
        heading="Arcade — calibration & storm gallery",
        subtitle="Lock your probability call before the model reveals its number, and read verified storm case studies.",
        page_id="arcade",
    )


def page_methodology(state: dict) -> str:
    pills = " ".join(regime_pill(r) for r in ("calm", "trend", "chop", "crisis"))
    body = f"""<div class="card" style="margin-bottom:16px">
<h3>Pipeline writes, app reads</h3>
<p class="tx2" style="margin:0">Every weekday a scheduled pipeline downloads daily prices, cleans corrupted prints (dropped, never repaired), builds strictly backward-looking features (returns, 20/60-day volatility, 5d/60d volatility ratio, 1-month momentum, intraday range, cross-pair correlation), scores filtered regimes with a hidden Markov model, and publishes immutable artifacts. Both the Streamlit console and this GitHub Pages web app read those artifacts only.</p>
</div>
<div class="card" style="margin-bottom:16px">
<h3>The regime model, in plain English</h3>
<p class="tx2" style="margin:0 0 10px">A hidden Markov model infers four unobserved market moods — {pills} — where moods are sticky through a learned transition matrix rather than flickering every day. States are fitted on 2005–2016 data only and named by a frozen rule: lowest average volatility is calm, highest is crisis; between the two remaining states, stronger momentum is trend and the other is chop.</p>
<p class="tx2" style="margin:0"><strong>Filtered vs smoothed — the honesty rule.</strong> Every probability here is strictly <em>filtered</em> ("given data up to and including day <em>t</em> only"), verified by truncation-invariance tests. Smoothed hindsight paths never appear anywhere in this project.</p>
</div>
<div class="card" style="margin-bottom:16px">
<h3>Out of sample &amp; the Orb</h3>
<p class="tx2" style="margin:0 0 10px"><strong>The orb</strong> on Pairs is a display of the same numbers as the cards: the regime sets its colour and motion (calm drifts, trend spins, chop jitters, crisis is fast and chaotic), the 5-day change risk scales the jitter, and a siren reading above 98 fires a decaying pulse. It computes nothing new.</p>
<p class="tx2" style="margin:0">The model is trained once on 2005–2016 and scored forward; the dashed line marks where the out-of-sample period begins (2017). Everything to the right is data the model had never seen when it was fitted, and the regime anatomy table is computed on that out-of-sample period only.</p>
</div>
<div class="card" style="margin-bottom:16px">
<h3>The Advisor page — stability, durability, risk budget</h3>
<p class="tx2" style="margin:0 0 10px"><strong>Market Stability Index (0–100).</strong> A transparent weighted mix of five instability signals, each 0–1: the filtered regime (calm 0 · trend 0.35 · chop 0.55 · crisis 1, blended with residual probability mass) at <span class="mono">35%</span>, 5-day regime-change risk at <span class="mono">20%</span>, siren percentile above 80 at <span class="mono">20%</span>, volatility front (vol_ratio above 1) at <span class="mono">15%</span>, and HMM entropy at <span class="mono">10%</span>. 100 = fair, below 55 unsettled, below 35 stormy.</p>
<p class="tx2" style="margin:0 0 10px"><strong>Durability.</strong> An HMM regime with self-transition probability <em>p</em> lasts <span class="mono">1/(1−p)</span> days on average. Because the chain is memoryless, a long run is not "due" to end — the change-risk gauge, not age, carries transition pressure.</p>
<p class="tx2" style="margin:0 0 10px"><strong>Risk budget.</strong> The share of your own normal position size justified by current conditions: <span class="mono">100%</span> by default; <span class="mono">×(1 − change risk)</span> when change risk exceeds <span class="mono">30%</span>; <span class="mono">×0.5</span> in crisis, <span class="mono">×0.8</span> in chop; <span class="mono">×0.7</span> when siren exceeds <span class="mono">90</span>; <span class="mono">0</span> above <span class="mono">98</span> (the siren stop). Never directional.</p>
<p class="tx2" style="margin:0"><strong>Ask the radar.</strong> The assistant receives a structured JSON snapshot of computed numbers and answers strictly from those fields — never predicting prices or giving personal advice, and uses deterministic templates with no API key required.</p>
</div>
<div class="card" style="margin-bottom:16px">
<h3>Change-risk forecaster, conformal intervals &amp; anomaly siren</h3>
<p class="tx2" style="margin:0 0 10px">An XGBoost forecaster trained on ≤2016 data, Platt-recalibrated on 2017–2018 validation, and scored once on 2019+ test estimates the 5-day probability of a regime transition (test PR-AUC <span class="mono">0.548</span> vs <span class="mono">0.162</span> base rate; test Brier <span class="mono">0.102</span> vs <span class="mono">0.136</span> base rate). Split-conformal bands target <span class="mono">90%</span> empirical coverage. An <strong>8-3-8 MLP autoencoder</strong> anomaly siren trained only on calm training days scores how unlike calm history today's features look (0–100 percentile).</p>
<p class="tx2" style="margin:0"><strong>The live ledger.</strong> Every weekday's published forecasts are appended to an immutable SHA-256 hash chain before outcomes are known, then resolved five trading days later using the exact same scoring code.</p>
</div>
<div class="card">
<h3>Limitations</h3>
<ul class="tx2" style="margin:0;padding-left:20px">
<li><strong>Daily data only:</strong> intraday shocks are averaged away; daily closes lag intraday extremes.</li>
<li><strong>Label boundary noise:</strong> filtered labels can flicker near state boundaries; read confidence alongside the regime word.</li>
<li><strong>Descriptive, never directional:</strong> no model here forecasts whether a currency pair moves higher or lower.</li>
<li><strong>Rare events &amp; Gaussian emissions:</strong> extreme shocks such as January 2015 CHF can dominate a single state; fat tails are absorbed into high-volatility states.</li>
</ul>
</div>"""
    return shell(
        "methodology.html",
        "Methodology",
        state,
        body,
        heading="Methodology",
        subtitle="How the causal pipeline, filtered HMM, conformal forecaster, MLP anomaly siren, Advisor stability index, and hash-chained ledger work.",
        page_id="methodology",
    )


def page_weekly(state: dict) -> str:
    wdir = ROOT / "docs" / "weekly"
    files = sorted(wdir.glob("????-??-??.md"), reverse=True) if wdir.exists() else []
    baked_items = []
    for f in files[:6]:
        txt = f.read_text(encoding="utf-8")
        title = f"Week of {f.stem}"
        summary = ""
        if txt.startswith("---"):
            for ln in txt.split("---", 2)[1].splitlines():
                if ln.startswith("title:"):
                    title = ln.split(":", 1)[1].strip().strip('"')
                elif ln.startswith("summary:"):
                    summary = ln.split(":", 1)[1].strip().strip('"')
        baked_items.append(
            f'<div class="card"><h3>{esc(f.stem)}</h3>'
            f'<p style="margin:0 0 6px;font-weight:500">{esc(title)}</p>'
            f'<p class="tx2" style="margin:0;font-size:13.5px">{esc(summary)}</p></div>'
        )
    fallback = (
        f'<div class="grid">{"".join(baked_items)}</div>'
        if baked_items
        else '<div class="state"><strong>Weekly FX weather report.</strong>Every Monday\'s published summary of regimes, change risk, treasury lights, and live ledger progress.</div>'
    )
    body = f'<div id="weekly-app">{fallback}</div>'
    return shell(
        "weekly.html",
        "Weekly report",
        state,
        body,
        heading="Weekly FX weather report",
        subtitle="Every Monday's structured summary of regimes, change risk, treasury conditions, and forward-test results — also available via RSS.",
        page_id="weekly",
    )


def page_metrics(state: dict) -> str:
    m = _read_json(ROOT / "data" / "metrics.json") or {}
    tiles_spec = [
        ("ledger_days_live", "Ledger days live", "hash-chained forward test"),
        ("report_subscribers", "Report subscribers", "opt-in list: none stored"),
        ("active_api_keys", "Active API keys", "keys with revoked = 0"),
        ("design_partners", "Design partners", "status = signed in tracking.csv"),
        ("mrr_chf", "MRR (CHF)", "sum of signed monthly_chf"),
    ]
    tiles = []
    for key, label, sub in tiles_spec:
        val = m.get(key, 0)
        shown = f"{float(val):,.0f}" if key == "mrr_chf" else str(val)
        cls = "" if val else " tx3"
        tiles.append(
            f'<div class="card"><h3>{esc(label)}</h3>'
            f'<div class="mono{cls}" style="font-size:28px;font-weight:500">{esc(shown)}</div>'
            f'<div class="tx3" style="font-size:12px;margin-top:4px">{esc(sub)}</div></div>'
        )
    body = (
        f'<div class="kpi-row" style="margin-bottom:20px">{"".join(tiles)}</div>'
        '<div class="card"><h3>What these numbers are</h3>'
        '<p class="tx2" style="margin:0 0 10px"><strong>Zeros are real zeros.</strong> Every figure above is read directly from committed artifacts (<code>live_record.json</code>, <code>keys.db</code>, <code>docs/outreach/tracking.csv</code>), never estimated, and nothing is tracked about visitors.</p>'
        f'<p class="mono tx3" style="margin:0 0 10px;font-size:12.5px">Forecasts recorded / resolved: {int(m.get("forecasts_recorded", 0))} / {int(m.get("forecasts_resolved", 0))} · '
        f'weekly reports published: {int(m.get("weekly_reports_published", 0))} · generated {esc(m.get("generated_at", "—"))}</p>'
        f'<p style="margin:0;font-size:13.5px"><a href="weekly.html">Weekly reports</a> · <a href="feed.xml">RSS feed</a> · <a href="proof.html">Verify ledger</a> · <a href="{esc(REPO_URL)}" target="_blank" rel="noopener">Source repository ↗</a></p>'
        "</div>"
    )
    return shell(
        "metrics.html",
        "Metrics",
        state,
        body,
        heading="Metrics",
        subtitle="The five public project numbers, read from committed artifacts — zeros are real zeros.",
        page_id="metrics",
    )


# ---------------------------------------------------------------------------------------------
# PWA
# ---------------------------------------------------------------------------------------------


def manifest() -> str:
    return json.dumps(
        {
            "name": "FX Regime Radar",
            "short_name": "FX Radar",
            "description": f"Market regime, change risk and anomaly readings. {DISCLAIMER}",
            "start_url": "./index.html",
            "scope": "./",
            "display": "standalone",
            "background_color": tk.TOKENS["surface"]["nimbus"],
            "theme_color": tk.TOKENS["surface"]["nimbus"],
            "icons": [
                {"src": "icon-180.png", "sizes": "180x180", "type": "image/png"},
                {
                    "src": "icon-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "any maskable",
                },
            ],
        },
        indent=1,
    )


def service_worker(context_version: str) -> str:
    """Cache the shell with Stale-While-Revalidate while keeping state.json fresh-checked."""
    files = json.dumps(
        ["./"]
        + [f"./{h}" for h, _ in NAV]
        + [
            "./app.js",
            "./qa-engine.js",
            "./radar-ui.js",
            "./presenter.webp",
            "./state.json",
            "./manifest.webmanifest",
        ]
    )
    return f"""// Generated by scripts/build_static.py — do not edit.
const VERSION = "fxradar-{context_version}";
const SHELL = {files};

self.addEventListener("install", (e) => {{
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
}});

self.addEventListener("activate", (e) => {{
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
}});

self.addEventListener("fetch", (e) => {{
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.endsWith("/state.json") || url.pathname === "/state.json") {{
    e.respondWith(
      fetch(e.request)
        .then((res) => {{
          if (res && res.ok) {{
            const copy = res.clone();
            caches.open(VERSION).then((c) => c.put(e.request, copy)).catch(() => {{}});
          }}
          return res;
        }})
        .catch(() => caches.match(e.request))
    );
    return;
  }}
  const isHtml = url.pathname.endsWith(".html");
  const cacheKey = isHtml ? url.origin + url.pathname : e.request;
  e.respondWith(
    caches.open(VERSION).then((cache) =>
      cache.match(cacheKey).then((hit) => {{
        const net = fetch(e.request)
          .then((res) => {{
            if (res && res.ok) cache.put(cacheKey, res.clone()).catch(() => {{}});
            return res;
          }})
          .catch(() => hit || caches.match("./index.html"));
        if (hit) {{
          e.waitUntil(net);
          return hit;
        }}
        return net;
      }})
    )
  );
}});
"""


APP_JS = """// Progressive shell controller: mobile drawer + swipe-close, bottom tab bar sync,
// instant soft-navigation router + hover prefetch, SW registration, and stale-build badge.
(function () {
  "use strict";

  var btn = document.getElementById("nav-toggle");
  var tabMore = document.getElementById("tab-more");
  var sidebar = document.getElementById("sidebar");
  var backdrop = document.getElementById("nav-backdrop");
  var mbarPage = document.getElementById("mbar-page");
  function setNav(open) {
    document.body.classList.toggle("nav-open", open);
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (tabMore) tabMore.setAttribute("aria-expanded", open ? "true" : "false");
  }
  function toggleNav() {
    setNav(!document.body.classList.contains("nav-open"));
  }
  if (btn) btn.addEventListener("click", toggleNav);
  if (tabMore) tabMore.addEventListener("click", toggleNav);
  if (backdrop) {
    backdrop.addEventListener("click", function () { setNav(false); });
  }
  if (sidebar) {
    var touchStartX = 0;
    var touchStartY = 0;
    var trackingSwipe = false;
    sidebar.addEventListener(
      "touchstart",
      function (e) {
        if (!document.body.classList.contains("nav-open") || !e.touches || e.touches.length !== 1) return;
        touchStartX = e.touches[0].clientX;
        touchStartY = e.touches[0].clientY;
        trackingSwipe = true;
      },
      { passive: true }
    );
    sidebar.addEventListener(
      "touchmove",
      function (e) {
        if (!trackingSwipe || !e.touches || e.touches.length !== 1) return;
        var dx = e.touches[0].clientX - touchStartX;
        var dy = e.touches[0].clientY - touchStartY;
        if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 14) {
          trackingSwipe = false;
        } else if (dx < -54 && Math.abs(dx) > Math.abs(dy) * 1.35) {
          trackingSwipe = false;
          setNav(false);
        }
      },
      { passive: true }
    );
    sidebar.addEventListener("touchend", function () { trackingSwipe = false; }, { passive: true });
    sidebar.addEventListener("touchcancel", function () { trackingSwipe = false; }, { passive: true });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") setNav(false);
  });

  // ---- instant client-side soft-navigation + hover prefetch ---------------------------------
  var BASE_DIR = location.pathname.replace(/[^/]*$/, "");
  var SHELL_PAGES = { "index.html": true };
  var NAV_LABELS = {};
  var sbLinks = document.querySelectorAll("#sidebar nav a");
  for (var i = 0; i < sbLinks.length; i++) {
    var hAttr = sbLinks[i].getAttribute("href") || "";
    if (hAttr && hAttr.indexOf("/") < 0 && hAttr.slice(-5) === ".html") {
      SHELL_PAGES[hAttr] = true;
      NAV_LABELS[hAttr] = (sbLinks[i].textContent || "").trim();
    }
  }

  function resolveShellFile(href) {
    try {
      var u = new URL(href, location.href);
      if (u.origin !== location.origin) return null;
      if (u.pathname.indexOf(BASE_DIR) !== 0) return null;
      var rel = u.pathname.slice(BASE_DIR.length) || "index.html";
      if (rel.indexOf("/") >= 0 || !SHELL_PAGES[rel]) return null;
      return { file: rel, url: u };
    } catch (e) {
      return null;
    }
  }

  var PAGE_CACHE = new Map();
  var mainEl = document.querySelector("main");
  var initialTarget = resolveShellFile(location.href);
  if (mainEl && initialTarget) {
    PAGE_CACHE.set(
      initialTarget.file,
      Promise.resolve({
        title: document.title,
        page: document.body.getAttribute("data-page") || "",
        mainHtml: mainEl.innerHTML,
        needsUiJs: !!document.querySelector('script[src*="radar-ui.js"]'),
        needsQaJs: !!document.querySelector('script[src*="qa-engine.js"]'),
      })
    );
  }

  function fetchPage(file) {
    if (PAGE_CACHE.has(file)) return PAGE_CACHE.get(file);
    var p = fetch(BASE_DIR + file)
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.text();
      })
      .then(function (htmlText) {
        var doc = new DOMParser().parseFromString(htmlText, "text/html");
        var nextMain = doc.querySelector("main");
        if (!nextMain) throw new Error("missing main");
        return {
          title: doc.title || document.title,
          page: (doc.body && doc.body.getAttribute("data-page")) || "",
          mainHtml: nextMain.innerHTML,
          needsUiJs: !!doc.querySelector('script[src*="radar-ui.js"]'),
          needsQaJs: !!doc.querySelector('script[src*="qa-engine.js"]'),
        };
      })
      .catch(function (err) {
        PAGE_CACHE.delete(file);
        throw err;
      });
    PAGE_CACHE.set(file, p);
    return p;
  }

  function syncActiveNav(file) {
    var links = document.querySelectorAll("#sidebar nav a, .qbar a.qchip, .tabbar a");
    var tabMatched = false;
    for (var j = 0; j < links.length; j++) {
      var lh = links[j].getAttribute("href") || "";
      if (lh === file) {
        links[j].setAttribute("aria-current", "page");
        if (links[j].closest && links[j].closest(".tabbar")) tabMatched = true;
      } else {
        links[j].removeAttribute("aria-current");
      }
    }
    if (tabMore) {
      if (tabMatched) tabMore.removeAttribute("data-active");
      else tabMore.setAttribute("data-active", "true");
    }
    if (mbarPage && NAV_LABELS[file]) {
      mbarPage.textContent = NAV_LABELS[file];
    }
  }

  function finishMount(entry, file, href) {
    function afterQa() {
      if (
        entry.needsUiJs &&
        !window.__fxRadarUiReady &&
        !document.querySelector('script[src*="radar-ui.js"]')
      ) {
        var s = document.createElement("script");
        s.src = BASE_DIR + "radar-ui.js";
        s.defer = true;
        document.body.appendChild(s);
        return;
      }
      window.dispatchEvent(
        new CustomEvent("fx:navigate", { detail: { page: entry.page, file: file, url: href } })
      );
    }
    if (entry.needsQaJs && !window.FXRadarQA) {
      var existingQa = document.querySelector('script[src*="qa-engine.js"]');
      if (existingQa) {
        existingQa.addEventListener("load", afterQa, { once: true });
        existingQa.addEventListener("error", afterQa, { once: true });
        return;
      }
      var qs = document.createElement("script");
      qs.src = BASE_DIR + "qa-engine.js";
      qs.defer = true;
      qs.addEventListener("load", afterQa, { once: true });
      qs.addEventListener("error", afterQa, { once: true });
      document.body.appendChild(qs);
      return;
    }
    afterQa();
  }

  var navSeq = 0;
  function navigateTo(target, push) {
    if (!mainEl || !window.DOMParser || !window.history || !history.pushState) {
      location.assign(target.url.href);
      return;
    }
    var seq = ++navSeq;
    fetchPage(target.file)
      .then(function (entry) {
        if (seq !== navSeq) return;
        document.title = entry.title;
        document.body.setAttribute("data-page", entry.page);
        mainEl.innerHTML = entry.mainHtml;
        syncActiveNav(target.file);
        setNav(false);
        if (push) {
          history.pushState(
            { file: target.file },
            entry.title,
            target.url.pathname + target.url.search + target.url.hash
          );
        }
        if (target.url.hash) {
          var anchor = document.getElementById(target.url.hash.slice(1));
          if (anchor) anchor.scrollIntoView();
          else window.scrollTo(0, 0);
        } else {
          window.scrollTo(0, 0);
        }
        finishMount(entry, target.file, target.url.href);
      })
      .catch(function () {
        if (seq === navSeq) location.assign(target.url.href);
      });
  }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
      return;
    }
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || !a.closest("#sidebar, .qbar, .mbar, .tabbar, main")) return;
    if ((a.target && a.target !== "_self") || a.hasAttribute("download")) return;
    var raw = a.getAttribute("href") || "";
    if (!raw || raw.charAt(0) === "#") return;
    var target = resolveShellFile(a.href);
    if (!target) return;
    if (target.url.pathname === location.pathname && target.url.search === location.search) {
      e.preventDefault();
      setNav(false);
      if (!target.url.hash) window.scrollTo(0, 0);
      return;
    }
    e.preventDefault();
    navigateTo(target, true);
  });

  function maybePrefetch(el) {
    if (!el || (navigator.connection && navigator.connection.saveData)) return;
    var a = el.closest ? el.closest("#sidebar nav a[href], .qbar a[href], .tabbar a[href]") : null;
    if (!a) return;
    var target = resolveShellFile(a.href);
    if (target && !PAGE_CACHE.has(target.file)) {
      fetchPage(target.file).catch(function () {});
    }
  }
  document.addEventListener("pointerover", function (e) {
    if (e.pointerType === "touch") return;
    maybePrefetch(e.target);
  });
  document.addEventListener("focusin", function (e) {
    maybePrefetch(e.target);
  });

  window.addEventListener("popstate", function () {
    var target = resolveShellFile(location.href);
    if (target) navigateTo(target, false);
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("sw.js").catch(function () {});
    });
  }

  var meta = document.querySelector("[data-through]");
  fetch("state.json", { cache: "no-cache" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (fresh) {
      if (!fresh || !meta) return;
      if (fresh.data_through && fresh.data_through !== meta.getAttribute("data-through")) {
        var b = document.createElement("p");
        b.className = "badge";
        b.setAttribute("role", "status");
        b.textContent = "A newer reading is published — reload for " + fresh.data_through;
        var main = document.querySelector("main");
        if (main) main.insertBefore(b, main.firstChild);
      }
    })
    .catch(function () {});
})();
"""


def write_icons() -> dict[str, int]:
    """Deterministic home-screen icons rendered from design/tokens.json."""
    from PIL import Image, ImageDraw  # noqa: PLC0415

    out: dict[str, int] = {}
    reg = tk.REGIME_COLORS
    order = [reg["calm"], reg["trend"], reg["chop"], reg["crisis"]]
    for size in (180, 512):
        img = Image.new("RGB", (size, size), tk.TOKENS["surface"]["nimbus"])
        d = ImageDraw.Draw(img)
        m = round(size * 0.22)
        cell = (size - 2 * m) // 2
        gap = max(2, round(size * 0.012))
        for i, colour in enumerate(order):
            x = m + (i % 2) * (cell + gap)
            y = m + (i // 2) * (cell + gap)
            d.rounded_rectangle(
                [x, y, x + cell - gap, y + cell - gap],
                radius=max(2, round(cell * 0.18)),
                fill=colour,
            )
        path = PUBLIC / f"icon-{size}.png"
        img.save(path, "PNG", optimize=True)
        out[path.name] = path.stat().st_size
    return out


# ---------------------------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------------------------


def build(state: dict | None = None, *, export_data: bool = True) -> dict[str, int]:
    if state is None:
        if not STATE.exists():
            raise SystemExit(
                "public/state.json is missing — run `python -m fxradar.public_state` first."
            )
        state = json.loads(STATE.read_text())

    PUBLIC.mkdir(parents=True, exist_ok=True)
    pages = {
        "index.html": page_overview(state),
        "ask.html": page_ask(state),
        "briefing.html": page_briefing(state),
        "pairs.html": page_pairs(state),
        "treasury.html": page_treasury(state),
        "storms.html": page_storms(state),
        "proof.html": page_proof(state),
        "advisor.html": page_advisor(state),
        "regime-space.html": page_regime_space(state),
        "probability-space.html": page_probability_space(state),
        "model-lab.html": page_model_lab(state),
        "strategy-lab.html": page_strategy_lab(state),
        "arcade.html": page_arcade(state),
        "methodology.html": page_methodology(state),
        "weekly.html": page_weekly(state),
        "metrics.html": page_metrics(state),
        "app.js": APP_JS,
        "manifest.webmanifest": manifest(),
        "sw.js": service_worker(str(state.get("context_version", "0"))),
    }

    written: dict[str, int] = {}
    for name, content in pages.items():
        path = PUBLIC / name
        path.write_text(content, encoding="utf-8")
        written[name] = len(content.encode("utf-8"))

    # Copy client Q&A engine, UI enhancement script, RSS feed, explainer page, and presenter widget.
    qa_js_src = ROOT / "scripts" / "qa_engine.js"
    if qa_js_src.exists():
        shutil.copyfile(qa_js_src, PUBLIC / "qa-engine.js")
        written["qa-engine.js"] = (PUBLIC / "qa-engine.js").stat().st_size

    ui_js_src = ROOT / "scripts" / "radar_ui.js"
    if ui_js_src.exists():
        shutil.copyfile(ui_js_src, PUBLIC / "radar-ui.js")
        written["radar-ui.js"] = (PUBLIC / "radar-ui.js").stat().st_size

    feed_src = ROOT / "docs" / "feed.xml"
    if feed_src.exists():
        shutil.copyfile(feed_src, PUBLIC / "feed.xml")
        written["feed.xml"] = (PUBLIC / "feed.xml").stat().st_size

    explainer_src = ROOT / "docs" / "how-the-radar-works.html"
    if explainer_src.exists():
        (PUBLIC / "docs").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(explainer_src, PUBLIC / "docs" / "how-the-radar-works.html")
        written["docs/how-the-radar-works.html"] = (
            (PUBLIC / "docs" / "how-the-radar-works.html").stat().st_size
        )

    presenter_src = ROOT / "assets" / "presenter.webp"
    if presenter_src.exists():
        shutil.copyfile(presenter_src, PUBLIC / "presenter.webp")
        written["presenter.webp"] = (PUBLIC / "presenter.webp").stat().st_size

    widget_src = ROOT / "rust/fxradar-serve/static/avatar.html"
    if widget_src.exists():
        shutil.copyfile(widget_src, PUBLIC / "avatar.html")
        written["avatar.html"] = (PUBLIC / "avatar.html").stat().st_size

    if export_data:
        import static_data  # noqa: PLC0415

        stale_pairs = PUBLIC / "data" / "pairs.json"
        if stale_pairs.exists():
            stale_pairs.unlink()
        written.update(static_data.export_all())

    written.update(write_icons())
    written["state.json"] = STATE.stat().st_size if STATE.exists() else 0
    return written


def main() -> None:
    sizes = build()
    total = sizes.get("index.html", 0) + sizes.get("state.json", 0) + sizes.get("app.js", 0)
    html_pages = [k for k in sizes if k.endswith(".html") and "/" not in k]
    print(f"built {len(html_pages)} pages into public/")
    for name, size in sorted(sizes.items(), key=lambda kv: -kv[1]):
        print(f"  {name:30s} {size:>8,} B")
    print(f"\nOverview cold load (html + state + app.js): {total:,} B")


if __name__ == "__main__":
    main()
