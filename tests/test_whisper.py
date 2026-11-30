"""Tests for local browser Whisper voice recognition, Ask & Briefing integration, and contracts.

Verifies:
- Model catalog & metadata (`src/fxradar/whisper_stt.py`): verified `onnx-community/whisper-*`
  models, WebGPU vs WASM `dtype` settings, multilingual EN/DE/FR support, zero cloud speech APIs.
- Zero hex literals in all owned `.py` files (`CLAUDE.md` / `make lint-ui` contract).
- JS syntax parsing via `node --check` for both `app/whisper_component.py` (ESM) and
  `scripts/radar_ui.js` (lazy dynamic `import()` with zero cold-load penalty).
- Transcript sanitization, script-injection escaping, and offline Web Speech API fallback contracts.
- End-to-end Streamlit AppTest rendering of `app/views/ask.py` and `app/views/briefing.py`
  (summary prompt, offline SNB archive receipt fallback, constitutional guardrails, disclaimer).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

import whisper_component  # noqa: E402
from fxradar import whisper_stt  # noqa: E402
from fxradar.ask import config as askcfg  # noqa: E402
from fxradar.config import DISCLAIMER  # noqa: E402

HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
OWNED_PY_FILES = [
    ROOT / "src" / "fxradar" / "whisper_stt.py",
    ROOT / "app" / "whisper_component.py",
    ROOT / "app" / "views" / "ask.py",
    ROOT / "app" / "views" / "briefing.py",
]


def test_whisper_model_catalog_and_dtypes() -> None:
    keys = [m.key for m in whisper_stt.WHISPER_MODELS]
    assert keys == [
        "whisper-base",
        "whisper-tiny",
        "whisper-small",
        "whisper-large-v3-turbo",
    ]
    assert whisper_stt.DEFAULT_MODEL_KEY == "whisper-base"
    assert whisper_stt.TRANSFORMERS_JS_CDN.startswith(
        "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3."
    )
    assert whisper_stt.WHISPER_SAMPLE_RATE == 16_000

    for spec in whisper_stt.WHISPER_MODELS:
        assert spec.repo_id.startswith("onnx-community/whisper-")
        assert spec.multilingual is True
        assert spec.approx_mb_wasm > 0 and spec.approx_mb_webgpu > 0
        for dmap in (spec.dtype_wasm, spec.dtype_webgpu, spec.dtype_webgpu_fp16):
            assert set(dmap) == {"encoder_model", "decoder_model_merged"}
            assert all(v in {"fp32", "fp16", "q8", "q4", "q4f16"} for v in dmap.values())

    turbo = whisper_stt.get_model("whisper-large-v3-turbo")
    assert turbo.webgpu_recommended is True
    assert turbo.dtype_webgpu_fp16 == {"encoder_model": "q4f16", "decoder_model_merged": "q4f16"}


def test_whisper_validation_and_fallbacks() -> None:
    assert whisper_stt.validate_model_key("whisper-base") == "whisper-base"
    assert whisper_stt.validate_language_key("german") == "german"
    with pytest.raises(ValueError, match="Unknown local Whisper model"):
        whisper_stt.validate_model_key("openai-cloud-whisper")
    with pytest.raises(ValueError, match="Unknown language key"):
        whisper_stt.validate_language_key("klingon")

    assert whisper_stt.get_model("nonexistent").key == whisper_stt.DEFAULT_MODEL_KEY
    assert whisper_stt.get_model(None).key == whisper_stt.DEFAULT_MODEL_KEY
    assert whisper_stt.get_language("nonexistent").key == whisper_stt.DEFAULT_LANGUAGE
    assert whisper_stt.get_language(None).key == whisper_stt.DEFAULT_LANGUAGE

    cfg = whisper_stt.client_config()
    assert cfg["local_only"] is True
    assert cfg["cloud_upload"] is False
    assert cfg["sample_rate"] == 16_000
    lang_keys = [item["key"] for item in cfg["languages"]]
    assert lang_keys == ["auto", "english", "german", "french"]


def test_transcript_sanitization_and_script_escaping() -> None:
    assert whisper_stt.sanitize_transcript("  [BLANK_AUDIO]  What is EUR/USD\x00 today? \n") == (
        "What is EUR/USD today?"
    )
    assert whisper_stt.sanitize_transcript("[SILENCE] (music) [inaudible]") == ""
    assert whisper_stt.sanitize_transcript("Was hat die SNB beschlossen?") == (
        "Was hat die SNB beschlossen?"
    )
    assert whisper_stt.sanitize_transcript("Quel est le régime EUR/USD aujourd'hui?") == (
        "Quel est le régime EUR/USD aujourd'hui?"
    )
    long_q = "a" * 500
    assert len(whisper_stt.sanitize_transcript(long_q, max_len=120)) == 120

    dangerous = {"text": "</script><script>alert(1)</script><!--"}
    safe_json = whisper_stt.safe_json_for_script(dangerous)
    assert "</script>" not in safe_json
    assert "<!--" not in safe_json

    fallback_html = whisper_component.render_fallback_html(heading='<img src=x onerror="alert(1)">')
    assert '<img src=x onerror="alert(1)">' not in fallback_html
    assert "&lt;img" in fallback_html


@pytest.mark.parametrize("path", OWNED_PY_FILES, ids=lambda p: p.name)
def test_zero_hex_literals_in_owned_python_files(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    hits = HEX_RE.findall(text)
    assert not hits, f"{path.name} contains raw hex literal(s): {hits}"


def test_whisper_css_uses_tokens_and_respects_motion_budget() -> None:
    css = whisper_component.build_whisper_css()
    assert "@keyframes" not in css, "voice widget must not add ambient @keyframes"
    assert "prefers-reduced-motion" in css
    assert "44px" in css, "mobile touch targets must meet the 44px floor"


def test_whisper_component_js_parses_and_enforces_local_contract(tmp_path: Path) -> None:
    js = whisper_component.build_whisper_js()
    # No cloud speech upload endpoints anywhere
    for forbidden in ("api.openai.com", "speech.googleapis.com", "deepgram.com", "assemblyai.com"):
        assert forbidden not in js

    # Key local-Whisper & fallback contracts
    for contract in (
        "import(cdnUrl)",
        "navigator.gpu",
        "shader-f16",
        "useBrowserCache = true",
        "OfflineAudioContext",
        "automatic-speech-recognition",
        "SpeechRecognition",
        "setTriggerValue",
    ):
        assert contract in js, f"whisper component JS missing contract {contract!r}"

    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    mjs = tmp_path / "whisper_component.mjs"
    mjs.write_text(js, encoding="utf-8")
    proc = subprocess.run([node, "--check", str(mjs)], capture_output=True, text=True)
    assert proc.returncode == 0, f"whisper_component JS failed node --check:\n{proc.stderr}"


def test_radar_ui_js_lazy_whisper_and_fallback_contract() -> None:
    js_path = ROOT / "scripts" / "radar_ui.js"
    js = js_path.read_text(encoding="utf-8")

    # Zero top-level static imports (cold-load budget compliance)
    assert not re.search(r"^\s*import\s+", js, re.MULTILINE)
    assert "import(WHISPER_CDN)" in js
    assert "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1" in js
    assert "onnx-community/whisper-base" in js
    assert "onnx-community/whisper-large-v3-turbo" in js
    assert "SpeechRecognition" in js
    assert 'prefix: "ask"' in js
    assert 'prefix: "av"' in js
    for forbidden in ("api.openai.com", "speech.googleapis.com"):
        assert forbidden not in js

    node = shutil.which("node")
    if node is not None:
        proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
        assert proc.returncode == 0, f"radar_ui.js syntax error:\n{proc.stderr}"


def test_ask_view_renders_summary_offline_snb_and_guardrail(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(askcfg, "LOG_PATH", tmp_path / "ask_log.jsonl")
    at = AppTest.from_file(
        str((ROOT / "app" / "views" / "ask.py").resolve()), default_timeout=60
    ).run()
    assert not at.exception
    md_initial = "\n".join(m.value for m in at.markdown)
    assert DISCLAIMER in md_initial

    # 1. Click "Today's market summary" quick button
    summary_btn = next(b for b in at.button if "summary" in b.label.lower())
    at = summary_btn.click().run()
    assert not at.exception
    md_summary = "\n".join(m.value for m in at.markdown)
    assert "Daily market summary" in md_summary
    assert DISCLAIMER in md_summary

    # 2. Click "What did the SNB say?" — must succeed offline from committed CB archive with chips!
    snb_btn = next(b for b in at.button if "snb" in b.label.lower())
    at = snb_btn.click().run()
    assert not at.exception
    md_snb = "\n".join(m.value for m in at.markdown)
    assert "snb.ch" in md_snb
    assert ">official<" in md_snb
    assert "published " in md_snb
    assert "didn't respond" not in md_snb

    # 3. Click guardrail button — must refuse cleanly
    guard_btn = next(b for b in at.button if "buy euros" in b.label.lower())
    at = guard_btn.click().run()
    assert not at.exception
    md_guard = "\n".join(m.value for m in at.markdown)
    assert "Not something we answer" in md_guard


def test_briefing_view_renders_grounded_chat_snb_and_guardrail() -> None:
    at = AppTest.from_file(
        str((ROOT / "app" / "views" / "briefing.py").resolve()), default_timeout=60
    ).run()
    assert not at.exception
    md_initial = "\n".join(m.value for m in at.markdown)
    assert DISCLAIMER in md_initial
    assert "FX Radar Presenter" in md_initial
    assert "Anam · Cara-4.1 Express" in md_initial
    assert 'allow="microphone; autoplay; camera; clipboard-write"' in md_initial

    # Click "Daily summary" prompt
    sum_btn = next(b for b in at.button if b.label == "Daily summary")
    at = sum_btn.click().run()
    assert not at.exception
    md_after = "\n".join(m.value for m in at.markdown)
    assert (
        "Give me today&#x27;s market summary" in md_after
        or "Give me today's market summary" in md_after
    )

    # Click "SNB statement" prompt — verifies committed CB archive loads via fxradar.ask cleanly
    snb_btn = next(b for b in at.button if b.label == "SNB statement")
    at = snb_btn.click().run()
    assert not at.exception
    md_snb = "\n".join(m.value for m in at.markdown)
    assert "snb.ch" in md_snb

    # Click "Test refusal" prompt — constitutional gate must fire
    ref_btn = next(b for b in at.button if b.label == "Test refusal")
    at = ref_btn.click().run()
    assert not at.exception
    md_ref = "\n".join(m.value for m in at.markdown)
    assert "constitutional gate" in md_ref
