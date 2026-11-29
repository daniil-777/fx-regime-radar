"""Local browser-side Whisper speech-to-text catalog and validation helpers.

All speech recognition in FX Regime Radar runs strictly in the user's browser via
Transformers.js (ONNX Runtime Web — WebGPU when available, WASM fallback everywhere).
Model weights are downloaded once from Hugging Face Hub (`onnx-community/whisper-*`)
into the browser's local storage; user microphone audio never leaves the browser and
no cloud speech API key is ever used.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

TRANSFORMERS_JS_VERSION = "3.8.1"
TRANSFORMERS_JS_CDN = (
    f"https://cdn.jsdelivr.net/npm/@huggingface/transformers@{TRANSFORMERS_JS_VERSION}"
)
WHISPER_SAMPLE_RATE = 16_000
DEFAULT_MODEL_KEY = "whisper-base"
DEFAULT_LANGUAGE = "auto"


@dataclass(frozen=True)
class WhisperModelSpec:
    """Verified browser-runnable ONNX Whisper model entry from `onnx-community`."""

    key: str
    repo_id: str
    label: str
    short_label: str
    approx_mb_wasm: int
    approx_mb_webgpu: int
    webgpu_recommended: bool
    badge: str
    dtype_wasm: dict[str, str]
    dtype_webgpu: dict[str, str]
    dtype_webgpu_fp16: dict[str, str]
    multilingual: bool
    notes: str

    def to_client_dict(self) -> dict:
        """Return JSON-serializable metadata for the browser Whisper engine."""
        return asdict(self)


@dataclass(frozen=True)
class WhisperLanguageSpec:
    """Supported spoken language preset for multilingual Whisper + Web Speech fallback."""

    key: str
    label: str
    whisper_lang: str | None  # None omits `language` for multilingual auto-detect
    speech_api_lang: str  # BCP-47 tag used only if Web Speech API fallback is invoked

    def to_client_dict(self) -> dict:
        return asdict(self)


# Sizes verified against Hugging Face Hub `onnx-community/whisper-*/tree/main/onnx`.
WHISPER_MODELS: tuple[WhisperModelSpec, ...] = (
    WhisperModelSpec(
        key="whisper-base",
        repo_id="onnx-community/whisper-base",
        label="Whisper Base · ~77 MB (balanced · default)",
        short_label="Base (~77 MB)",
        approx_mb_wasm=77,
        approx_mb_webgpu=146,
        webgpu_recommended=False,
        badge="Balanced · CPU & WebGPU",
        dtype_wasm={"encoder_model": "q8", "decoder_model_merged": "q8"},
        dtype_webgpu={"encoder_model": "fp32", "decoder_model_merged": "q4"},
        dtype_webgpu_fp16={"encoder_model": "fp16", "decoder_model_merged": "fp16"},
        multilingual=True,
        notes="Fast multilingual EN/DE/FR balance; downloads once and runs smoothly on CPU or WebGPU.",
    ),
    WhisperModelSpec(
        key="whisper-tiny",
        repo_id="onnx-community/whisper-tiny",
        label="Whisper Tiny · ~41 MB (fastest)",
        short_label="Tiny (~41 MB)",
        approx_mb_wasm=41,
        approx_mb_webgpu=76,
        webgpu_recommended=False,
        badge="Fastest · CPU & mobile",
        dtype_wasm={"encoder_model": "q8", "decoder_model_merged": "q8"},
        dtype_webgpu={"encoder_model": "fp32", "decoder_model_merged": "q4"},
        dtype_webgpu_fp16={"encoder_model": "fp16", "decoder_model_merged": "fp16"},
        multilingual=True,
        notes="Smallest footprint and fastest initial load; great for quick questions on mobile or CPU.",
    ),
    WhisperModelSpec(
        key="whisper-small",
        repo_id="onnx-community/whisper-small",
        label="Whisper Small · ~249 MB (high accuracy)",
        short_label="Small (~249 MB)",
        approx_mb_wasm=249,
        approx_mb_webgpu=410,
        webgpu_recommended=True,
        badge="WebGPU recommended",
        dtype_wasm={"encoder_model": "q8", "decoder_model_merged": "q8"},
        dtype_webgpu={"encoder_model": "fp32", "decoder_model_merged": "q4"},
        dtype_webgpu_fp16={"encoder_model": "fp16", "decoder_model_merged": "q4"},
        multilingual=True,
        notes="Higher accuracy on accented speech and financial terminology across EN/DE/FR.",
    ),
    WhisperModelSpec(
        key="whisper-large-v3-turbo",
        repo_id="onnx-community/whisper-large-v3-turbo",
        label="Whisper Large v3 Turbo · ~564 MB (WebGPU flagship)",
        short_label="Large v3 Turbo (~564 MB · WebGPU)",
        approx_mb_wasm=759,
        approx_mb_webgpu=564,
        webgpu_recommended=True,
        badge="WebGPU flagship",
        dtype_wasm={"encoder_model": "q4", "decoder_model_merged": "q4"},
        dtype_webgpu={"encoder_model": "q4", "decoder_model_merged": "q4"},
        dtype_webgpu_fp16={"encoder_model": "q4f16", "decoder_model_merged": "q4f16"},
        multilingual=True,
        notes="Flagship 809M-parameter turbo model (4-layer decoder); best on desktop WebGPU.",
    ),
)

WHISPER_MODEL_MAP: dict[str, WhisperModelSpec] = {m.key: m for m in WHISPER_MODELS}

WHISPER_LANGUAGES: tuple[WhisperLanguageSpec, ...] = (
    WhisperLanguageSpec(
        key="auto", label="Auto (EN/DE/FR)", whisper_lang=None, speech_api_lang="en-US"
    ),
    WhisperLanguageSpec(
        key="english", label="English", whisper_lang="english", speech_api_lang="en-US"
    ),
    WhisperLanguageSpec(
        key="german", label="Deutsch", whisper_lang="german", speech_api_lang="de-DE"
    ),
    WhisperLanguageSpec(
        key="french", label="Français", whisper_lang="french", speech_api_lang="fr-FR"
    ),
)

WHISPER_LANGUAGE_MAP: dict[str, WhisperLanguageSpec] = {
    lang.key: lang for lang in WHISPER_LANGUAGES
}

_NON_SPEECH_ARTIFACT_RE = re.compile(
    r"(?:\[(?:blank_audio|silence|inaudible|music|applause|laughter|no speech)\]"
    r"|\((?:music|silence|applause|laughter|inaudible)\))",
    re.IGNORECASE,
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def validate_model_key(key: str) -> str:
    """Validate a Whisper model key against the known local ONNX catalog."""
    if key not in WHISPER_MODEL_MAP:
        allowed = ", ".join(WHISPER_MODEL_MAP)
        raise ValueError(f"Unknown local Whisper model {key!r}; expected one of: {allowed}")
    return key


def validate_language_key(key: str) -> str:
    """Validate a language preset key."""
    if key not in WHISPER_LANGUAGE_MAP:
        allowed = ", ".join(WHISPER_LANGUAGE_MAP)
        raise ValueError(f"Unknown language key {key!r}; expected one of: {allowed}")
    return key


def get_model(key: str | None) -> WhisperModelSpec:
    """Return the WhisperModelSpec for `key`, defaulting safely to `DEFAULT_MODEL_KEY`."""
    if key and key in WHISPER_MODEL_MAP:
        return WHISPER_MODEL_MAP[key]
    return WHISPER_MODEL_MAP[DEFAULT_MODEL_KEY]


def get_language(key: str | None) -> WhisperLanguageSpec:
    """Return the WhisperLanguageSpec for `key`, defaulting safely to `DEFAULT_LANGUAGE`."""
    if key and key in WHISPER_LANGUAGE_MAP:
        return WHISPER_LANGUAGE_MAP[key]
    return WHISPER_LANGUAGE_MAP[DEFAULT_LANGUAGE]


def sanitize_transcript(text: str | None, *, max_len: int = 400) -> str:
    """Clean raw Whisper speech output into a safe single-line user question.

    Strips control characters and non-speech Whisper markers (e.g. `[BLANK_AUDIO]`),
    collapses whitespace, and caps length without altering legitimate FX or central-bank wording.
    """
    if not text:
        return ""
    cleaned = _CTRL_CHARS_RE.sub(" ", str(text))
    cleaned = _NON_SPEECH_ARTIFACT_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def client_config(
    *,
    default_model: str = DEFAULT_MODEL_KEY,
    default_lang: str = DEFAULT_LANGUAGE,
) -> dict:
    """Build the JSON configuration passed to browser-local Whisper widgets."""
    model = get_model(default_model)
    lang = get_language(default_lang)
    return {
        "cdn_url": TRANSFORMERS_JS_CDN,
        "version": TRANSFORMERS_JS_VERSION,
        "sample_rate": WHISPER_SAMPLE_RATE,
        "default_model": model.key,
        "default_lang": lang.key,
        "local_only": True,
        "cloud_upload": False,
        "models": [m.to_client_dict() for m in WHISPER_MODELS],
        "languages": [item.to_client_dict() for item in WHISPER_LANGUAGES],
    }


def safe_json_for_script(obj: object) -> str:
    """Serialize `obj` to JSON that cannot prematurely close an inline `<script>` tag."""
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
