"""Reusable local-Whisper voice recognition component for Streamlit views.

Runs 100% client-side in the user's browser using `@huggingface/transformers` (ONNX Runtime Web:
WebGPU when available, WASM fallback everywhere). Weights download once from Hugging Face Hub
(`onnx-community/whisper-*`) into the browser Cache API; audio never leaves the browser and no
cloud Whisper API key is used.

All colours derive from `app/ui.py` / `fxradar.tokens` (`design/tokens.json` — zero hex literals).
"""

from __future__ import annotations

import html
import sys
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

_APP_DIR = Path(__file__).resolve().parent
_SRC_DIR = _APP_DIR.parent / "src"
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import ui  # noqa: E402
from fxradar import whisper_stt  # noqa: E402


@dataclass(frozen=True)
class WhisperTurn:
    """One validated, sanitized voice transcript submitted from the browser."""

    text: str
    model: str
    language: str
    backend: str
    duration_s: float = 0.0


def build_whisper_css() -> str:
    """Calm instrument stylesheet built exclusively from `app/ui.py` tokens (zero hex literals)."""
    accent_tint = ui.alpha(ui.ACCENT, 0.14)
    crisis_tint = ui.alpha(ui.REGIME_COLORS["crisis"], 0.16)
    calm_tint = ui.alpha(ui.REGIME_COLORS["calm"], 0.14)
    return f"""
:host {{
  display: block;
  font-family: {ui.FONT_UI};
  color: {ui.TEXT};
}}
* {{
  box-sizing: border-box;
}}
.w-card {{
  background: {ui.SURFACE};
  border: 1px solid {ui.LINE};
  border-radius: 12px;
  padding: 12px 14px;
}}
.w-top {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}}
.w-title {{
  font-size: 11.5px;
  font-family: {ui.FONT_MONO};
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: {ui.DIM};
}}
.w-badges {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}}
.w-badge {{
  font-family: {ui.FONT_MONO};
  font-size: 11px;
  color: {ui.MUTED};
  border: 1px solid {ui.LINE};
  border-radius: 999px;
  padding: 2px 8px;
  background: {ui.BG};
}}
.w-badge.gpu {{
  color: {ui.REGIME_COLORS["calm"]};
  border-color: {ui.REGIME_COLORS["calm"]};
  background: {calm_tint};
}}
.w-row {{
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}}
.w-btn {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-height: 40px;
  padding: 8px 14px;
  border-radius: 999px;
  border: 1px solid {ui.ACCENT};
  background: {accent_tint};
  color: {ui.TEXT};
  font-family: {ui.FONT_UI};
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: border-color 0.12s ease, background 0.12s ease;
}}
.w-btn:hover {{
  background: {ui.BG};
}}
.w-btn:focus-visible,
.w-btn-sec:focus-visible,
.w-select:focus-visible,
.w-review-input:focus-visible {{
  outline: 2px solid {ui.ACCENT};
  outline-offset: 2px;
}}
.w-btn[aria-pressed="true"] {{
  border-color: {ui.REGIME_COLORS["crisis"]};
  background: {crisis_tint};
  color: {ui.TEXT};
}}
.w-btn:disabled {{
  opacity: 0.55;
  cursor: not-allowed;
}}
.w-btn-sec {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 36px;
  padding: 6px 11px;
  border-radius: 999px;
  border: 1px solid {ui.LINE};
  background: {ui.BG};
  color: {ui.MUTED};
  font-family: {ui.FONT_UI};
  font-size: 12.5px;
  cursor: pointer;
  white-space: nowrap;
}}
.w-btn-sec:hover {{
  border-color: {ui.ACCENT};
  color: {ui.TEXT};
}}
.w-select {{
  min-height: 38px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid {ui.LINE};
  background: {ui.BG};
  color: {ui.TEXT};
  font-family: {ui.FONT_UI};
  font-size: 12.5px;
  max-width: 100%;
}}
.w-check {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: {ui.MUTED};
  cursor: pointer;
  user-select: none;
}}
.w-check input {{
  accent-color: {ui.ACCENT};
  width: 15px;
  height: 15px;
  cursor: pointer;
}}
.w-status-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 9px;
  flex-wrap: wrap;
}}
.w-status {{
  font-family: {ui.FONT_MONO};
  font-size: 11.5px;
  color: {ui.MUTED};
  line-height: 1.4;
}}
.w-timer {{
  font-family: {ui.FONT_MONO};
  font-size: 12px;
  color: {ui.REGIME_COLORS["crisis"]};
  font-variant-numeric: tabular-nums;
}}
.w-track {{
  width: 100%;
  height: 5px;
  border-radius: 999px;
  background: {ui.BG};
  border: 1px solid {ui.LINE};
  overflow: hidden;
  margin-top: 7px;
}}
.w-fill {{
  height: 100%;
  width: 0%;
  border-radius: 999px;
  background: {ui.ACCENT};
  transition: width 0.12s linear;
}}
.w-fill.meter {{
  background: {ui.REGIME_COLORS["calm"]};
}}
.w-review {{
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid {ui.LINE};
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}}
.w-review-input {{
  flex: 1;
  min-width: 180px;
  min-height: 38px;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid {ui.LINE};
  background: {ui.BG};
  color: {ui.TEXT};
  font-family: {ui.FONT_UI};
  font-size: 13.5px;
}}
.w-hint {{
  margin-top: 7px;
  font-size: 11.5px;
  color: {ui.DIM};
  line-height: 1.45;
}}
.w-last {{
  margin-top: 7px;
  font-size: 12px;
  color: {ui.MUTED};
  border-left: 2px solid {ui.ACCENT};
  padding-left: 9px;
}}
[hidden] {{
  display: none !important;
}}
@media (max-width: 640px) {{
  .w-btn, .w-btn-sec, .w-select {{
    min-height: 44px;
  }}
}}
@media (prefers-reduced-motion: reduce) {{
  .w-btn, .w-fill {{
    transition: none !important;
  }}
}}
""".strip()


def build_whisper_html() -> str:
    """Static trusted shell for the local Whisper voice widget (populated safely via JS)."""
    mic_svg = (
        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<rect x="9" y="2" width="6" height="12" rx="3"/>'
        '<path d="M5 10v2a7 7 0 0 0 14 0v-2"/>'
        '<line x1="12" y1="19" x2="12" y2="22"/>'
        "</svg>"
    )
    return (
        '<div class="w-card" data-whisper-root>'
        '<div class="w-top">'
        '<span class="w-title" data-w-heading>Local Whisper Voice · 100% in browser</span>'
        '<div class="w-badges">'
        '<span class="w-badge" data-w-device>Detecting device…</span>'
        '<span class="w-badge" data-w-model-badge>Balanced</span>'
        "</div>"
        "</div>"
        '<div class="w-row">'
        f'<button type="button" class="w-btn" data-w-mic aria-pressed="false">{mic_svg}'
        "<span data-w-mic-label>Speak</span></button>"
        '<select class="w-select" data-w-model aria-label="Local Whisper model"></select>'
        '<select class="w-select" data-w-lang aria-label="Spoken language"></select>'
        '<label class="w-check"><input type="checkbox" data-w-autosend checked>'
        "<span>Auto-send</span></label>"
        '<button type="button" class="w-btn-sec" data-w-stop-tts hidden>Stop audio</button>'
        "</div>"
        '<div class="w-status-row">'
        '<span class="w-status" data-w-status aria-live="polite">'
        "Ready · weights download once from Hugging Face and stay in your browser"
        "</span>"
        '<span class="w-timer" data-w-timer hidden>00:00</span>'
        "</div>"
        '<div class="w-track" data-w-prog hidden><div class="w-fill" data-w-prog-fill></div></div>'
        '<div class="w-track" data-w-meter hidden><div class="w-fill meter" data-w-meter-fill></div></div>'
        '<div class="w-review" data-w-review hidden>'
        '<input type="text" class="w-review-input" data-w-review-input aria-label="Review transcript">'
        '<button type="button" class="w-btn" data-w-send>Send</button>'
        '<button type="button" class="w-btn-sec" data-w-discard>Discard</button>'
        "</div>"
        '<div class="w-last" data-w-last hidden></div>'
        '<div class="w-hint" data-w-hint>Audio stays on your device — never uploaded to any server.</div>'
        "</div>"
    )


def build_whisper_js() -> str:
    """ES module JS for `st.components.v2.component` running Transformers.js Whisper locally."""
    return r"""
function getStore() {
  if (!window.__fxRadarWhisperStore) {
    window.__fxRadarWhisperStore = {
      tfModPromise: null,
      pipelines: {},
      gpuInfo: null,
      prefs: {},
      spokenNonces: {},
      lastTranscriptByKey: {},
    };
  }
  return window.__fxRadarWhisperStore;
}

async function detectDevice(store) {
  if (store.gpuInfo) return store.gpuInfo;
  let webgpu = false;
  let fp16 = false;
  try {
    if (typeof navigator !== "undefined" && navigator.gpu) {
      const adapter = await navigator.gpu.requestAdapter();
      if (adapter) {
        webgpu = true;
        fp16 = Boolean(adapter.features && adapter.features.has("shader-f16"));
      }
    }
  } catch (_err) {
    webgpu = false;
    fp16 = false;
  }
  store.gpuInfo = { webgpu, fp16 };
  return store.gpuInfo;
}

function cleanTranscript(raw) {
  return String(raw || "")
    .replace(/[\x00-\x1f\x7f]+/g, " ")
    .replace(/\[(?:blank_audio|silence|inaudible|music|applause|laughter|no speech)\]/gi, " ")
    .replace(/\((?:music|silence|applause|laughter|inaudible)\)/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function formatDuration(secs) {
  const s = Math.max(0, Math.floor(secs));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function linearResampleTo16k(input, sourceRate, targetRate) {
  if (!input || !input.length) return new Float32Array(0);
  if (sourceRate === targetRate) return input;
  const ratio = sourceRate / targetRate;
  const outLen = Math.max(1, Math.round(input.length / ratio));
  const out = new Float32Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const pos = i * ratio;
    const i0 = Math.floor(pos);
    const i1 = Math.min(input.length - 1, i0 + 1);
    const frac = pos - i0;
    out[i] = input[i0] * (1 - frac) + input[i1] * frac;
  }
  return out;
}

async function decodeBlobTo16kMono(blob, sampleRate) {
  const arrBuf = await blob.arrayBuffer();
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) throw new Error("Web Audio API unavailable");
  const ctx = new AudioCtx();
  try {
    const decoded = await ctx.decodeAudioData(arrBuf.slice(0));
    const channels = decoded.numberOfChannels || 1;
    const len = decoded.length;
    const mono = new Float32Array(len);
    for (let ch = 0; ch < channels; ch++) {
      const chData = decoded.getChannelData(ch);
      for (let i = 0; i < len; i++) {
        mono[i] += chData[i] / channels;
      }
    }
    if (decoded.sampleRate === sampleRate) {
      return mono;
    }
    const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (OfflineCtx) {
      try {
        const targetFrames = Math.max(1, Math.ceil(decoded.duration * sampleRate));
        const off = new OfflineCtx(1, targetFrames, sampleRate);
        const buf = off.createBuffer(1, len, decoded.sampleRate);
        buf.copyToChannel(mono, 0);
        const src = off.createBufferSource();
        src.buffer = buf;
        src.connect(off.destination);
        src.start(0);
        const rendered = await off.startRendering();
        return new Float32Array(rendered.getChannelData(0));
      } catch (_offErr) {
        return linearResampleTo16k(mono, decoded.sampleRate, sampleRate);
      }
    }
    return linearResampleTo16k(mono, decoded.sampleRate, sampleRate);
  } finally {
    try {
      await ctx.close();
    } catch (_e) {}
  }
}

function rmsLevel(samples) {
  if (!samples || !samples.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    sum += samples[i] * samples[i];
  }
  return Math.sqrt(sum / samples.length);
}

function pickMimeType() {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  for (const mime of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(mime)) return mime;
    } catch (_e) {}
  }
  return "";
}

export default function (component) {
  const { parentElement, data, setTriggerValue } = component;
  const cfg = (data && data.config) || {};
  const instanceKey = (data && data.instance_key) || "default";
  const models = Array.isArray(cfg.models) ? cfg.models : [];
  const languages = Array.isArray(cfg.languages) ? cfg.languages : [];
  const sampleRate = Number(cfg.sample_rate) || 16000;
  const cdnUrl = cfg.cdn_url || "";
  const store = getStore();

  const headingEl = parentElement.querySelector("[data-w-heading]");
  const deviceBadge = parentElement.querySelector("[data-w-device]");
  const modelBadge = parentElement.querySelector("[data-w-model-badge]");
  const micBtn = parentElement.querySelector("[data-w-mic]");
  const micLabel = parentElement.querySelector("[data-w-mic-label]");
  const modelSel = parentElement.querySelector("[data-w-model]");
  const langSel = parentElement.querySelector("[data-w-lang]");
  const autoSendEl = parentElement.querySelector("[data-w-autosend]");
  const stopTtsBtn = parentElement.querySelector("[data-w-stop-tts]");
  const statusEl = parentElement.querySelector("[data-w-status]");
  const timerEl = parentElement.querySelector("[data-w-timer]");
  const progWrap = parentElement.querySelector("[data-w-prog]");
  const progFill = parentElement.querySelector("[data-w-prog-fill]");
  const meterWrap = parentElement.querySelector("[data-w-meter]");
  const meterFill = parentElement.querySelector("[data-w-meter-fill]");
  const reviewWrap = parentElement.querySelector("[data-w-review]");
  const reviewInput = parentElement.querySelector("[data-w-review-input]");
  const sendBtn = parentElement.querySelector("[data-w-send]");
  const discardBtn = parentElement.querySelector("[data-w-discard]");
  const lastEl = parentElement.querySelector("[data-w-last]");
  const hintEl = parentElement.querySelector("[data-w-hint]");

  if (headingEl && data && data.heading) {
    headingEl.textContent = String(data.heading);
  }
  if (hintEl && data && data.hint) {
    hintEl.textContent = String(data.hint);
  }

  const savedPrefs = store.prefs[instanceKey] || {
    model: cfg.default_model || (models[0] && models[0].key) || "whisper-base",
    lang: cfg.default_lang || "auto",
    autoSend: data && typeof data.auto_send_default === "boolean" ? data.auto_send_default : true,
  };
  store.prefs[instanceKey] = savedPrefs;

  if (modelSel) {
    modelSel.textContent = "";
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.key;
      opt.textContent = m.label;
      if (m.key === savedPrefs.model) opt.selected = true;
      modelSel.appendChild(opt);
    });
  }

  if (langSel) {
    langSel.textContent = "";
    languages.forEach((l) => {
      const opt = document.createElement("option");
      opt.value = l.key;
      opt.textContent = l.label;
      if (l.key === savedPrefs.lang) opt.selected = true;
      langSel.appendChild(opt);
    });
  }

  if (autoSendEl) {
    autoSendEl.checked = Boolean(savedPrefs.autoSend);
  }

  function currentModelSpec() {
    const k = (modelSel && modelSel.value) || savedPrefs.model;
    return models.find((m) => m.key === k) || models[0] || null;
  }

  function currentLangSpec() {
    const k = (langSel && langSel.value) || savedPrefs.lang;
    return languages.find((l) => l.key === k) || languages[0] || { key: "auto", whisper_lang: null, speech_api_lang: "en-US" };
  }

  function updateModelBadge() {
    const spec = currentModelSpec();
    if (!spec || !modelBadge) return;
    modelBadge.textContent = spec.badge || spec.short_label || spec.key;
    modelBadge.classList.toggle("gpu", Boolean(spec.webgpu_recommended && store.gpuInfo && store.gpuInfo.webgpu));
  }

  function setStatus(msg) {
    if (statusEl) statusEl.textContent = String(msg || "");
  }

  function setProgress(pct) {
    if (!progWrap || !progFill) return;
    if (pct === null || pct === undefined) {
      progWrap.hidden = true;
      progFill.style.width = "0%";
      return;
    }
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    progWrap.hidden = false;
    progFill.style.width = `${clamped}%`;
  }

  function setMeter(pct) {
    if (!meterWrap || !meterFill) return;
    if (pct === null || pct === undefined) {
      meterWrap.hidden = true;
      meterFill.style.width = "0%";
      return;
    }
    const clamped = Math.max(2, Math.min(100, Math.round(pct)));
    meterWrap.hidden = false;
    meterFill.style.width = `${clamped}%`;
  }

  function showLastTranscript(info) {
    if (!lastEl) return;
    if (!info || !info.text) {
      lastEl.hidden = true;
      return;
    }
    lastEl.hidden = false;
    lastEl.textContent = `Heard (${info.backend}): "${info.text}"`;
  }

  if (store.lastTranscriptByKey[instanceKey]) {
    showLastTranscript(store.lastTranscriptByKey[instanceKey]);
  }

  let disposed = false;
  let isRecording = false;
  let isBusy = false;
  let mediaStream = null;
  let recorder = null;
  let audioChunks = [];
  let recordStartMs = 0;
  let timerInterval = null;
  let meterRaf = null;
  let meterCtx = null;
  let fallbackRecog = null;
  let pendingMeta = null;

  detectDevice(store).then((info) => {
    if (disposed) return;
    if (deviceBadge) {
      if (info.webgpu) {
        deviceBadge.textContent = info.fp16 ? "WebGPU · fp16" : "WebGPU";
        deviceBadge.classList.add("gpu");
      } else {
        deviceBadge.textContent = "CPU · WASM";
        deviceBadge.classList.remove("gpu");
      }
    }
    updateModelBadge();
  });

  const FEMALE_VOICES = {
    en: [
      /\bava\b.*(premium|enhanced|natural|neural)/i,
      /\bzoe\b.*(premium|enhanced|natural|neural)/i,
      /\bserena\b.*(premium|enhanced|natural|neural)/i,
      /\bsamantha\b.*(premium|enhanced|natural|neural)/i,
      /microsoft\s+(aria|jenny|sonia|libby|emma|ava|natasha|clara)\b/i,
      /google\s+uk\s+english\s+female/i,
      /google\s+us\s+english/i,
      /\b(ava|zoe|serena|samantha|karen|allison|moira|tessa|fiona|martha|victoria|catherine|stephanie|aria|jenny|sonia|libby|joanna|amy|emma|salli|susan|zira|hazel)\b/i,
      /\bfemale\b/i,
    ],
    de: [
      /\banna\b.*(premium|enhanced|natural|neural)/i,
      /\bpetra\b.*(premium|enhanced|natural|neural)/i,
      /microsoft\s+(katja|amala|tanja|elke|hedda)\b/i,
      /google\s+deutsch/i,
      /\b(anna|petra|helena|vicki|katja|amala|tanja|ingrid|marlene|hedda)\b/i,
      /\bfemale\b/i,
    ],
    fr: [
      /\bam[eé]lie\b.*(premium|enhanced|natural|neural)/i,
      /\baudrey\b.*(premium|enhanced|natural|neural)/i,
      /microsoft\s+(denise|eloise|brigitte|celeste|julie|hortense)\b/i,
      /google\s+fran[cç]ais/i,
      /\b(am[eé]lie|audrey|aur[eé]lie|marie|denise|brigitte|c[eé]leste|celeste|julie|hortense|virginie)\b/i,
      /\bfemale\b/i,
    ],
  };
  const MALE_VOICE_RE =
    /\b(daniel|alex|fred|aaron|albert|arthur|gordon|oliver|ralph|rishi|guy|christopher|eric|roger|steffan|ryan|thomas|george|mark|david|james|richard|markus|martin|yannick|conrad|killian|nicolas|henri|r[eé]my|alain|paul|male)\b/i;

  function detectTtsLang(text) {
    const sel = (langSel && langSel.value) || savedPrefs.lang || "auto";
    if (sel === "german") return "de";
    if (sel === "french") return "fr";
    if (sel === "english") return "en";
    const low = String(text || "").toLowerCase();
    if (/[äöüß]|\b(und|nicht|heute|zusammenfassung|schweizer|markt)\b/.test(low)) return "de";
    if (/[éèêçàù]|\b(aujourd|march[eé]|r[eé]gime|banque|taux|résumé)\b/.test(low)) return "fr";
    return "en";
  }

  function pickFemaleVoice(langCode) {
    if (!("speechSynthesis" in window) || typeof window.speechSynthesis.getVoices !== "function") {
      return null;
    }
    const voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
    const code = langCode === "de" || langCode === "fr" ? langCode : "en";
    const langRx = new RegExp(`^${code}(?:[-_]|$)`, "i");
    let pool = voices.filter((v) => langRx.test(String(v.lang || "")));
    if (!pool.length) pool = voices;
    const prefs = FEMALE_VOICES[code] || FEMALE_VOICES.en;
    let best = null;
    let bestScore = -999;
    for (const v of pool) {
      const name = String(v.name || "");
      let score = 0;
      if (MALE_VOICE_RE.test(name)) score -= 80;
      for (let i = 0; i < prefs.length; i++) {
        if (prefs[i].test(name)) {
          score += 120 - i * 8;
          break;
        }
      }
      if (/premium|enhanced|natural|neural|online/i.test(name) && !MALE_VOICE_RE.test(name)) {
        score += 18;
      }
      if (v.localService) score += 4;
      if (code === "en" && /^en[-_](US|GB)$/i.test(String(v.lang || ""))) score += 6;
      if (score > bestScore) {
        bestScore = score;
        best = v;
      }
    }
    return best;
  }

  // Optional browser speech synthesis (for Briefing grounded avatar replies)
  if (data && data.speak_enabled && data.speak_text && data.speak_nonce) {
    const nKey = `${instanceKey}:${data.speak_nonce}`;
    if (!store.spokenNonces[nKey] && "speechSynthesis" in window) {
      store.spokenNonces[nKey] = true;
      try {
        window.speechSynthesis.cancel();
        const text = String(data.speak_text).replace(/[—·]/g, ", ");
        const langCode = detectTtsLang(text);
        const utter = new SpeechSynthesisUtterance(text);
        const chosen = pickFemaleVoice(langCode);
        if (chosen) {
          utter.voice = chosen;
          if (chosen.lang) utter.lang = chosen.lang;
        } else {
          utter.lang = langCode === "de" ? "de-DE" : langCode === "fr" ? "fr-FR" : "en-US";
        }
        utter.rate = 1.01;
        utter.pitch = 1.02;
        utter.onstart = () => {
          if (!disposed && stopTtsBtn) stopTtsBtn.hidden = false;
        };
        utter.onend = () => {
          if (!disposed && stopTtsBtn) stopTtsBtn.hidden = true;
        };
        utter.onerror = () => {
          if (!disposed && stopTtsBtn) stopTtsBtn.hidden = true;
        };
        window.speechSynthesis.speak(utter);
      } catch (_e) {}
    }
  } else if (data && data.speak_enabled === false && "speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
    } catch (_e) {}
    if (stopTtsBtn) stopTtsBtn.hidden = true;
  }

  if (stopTtsBtn) {
    stopTtsBtn.onclick = () => {
      try {
        if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      } catch (_e) {}
      stopTtsBtn.hidden = true;
    };
  }

  async function loadTransformersModule() {
    if (!store.tfModPromise) {
      store.tfModPromise = import(cdnUrl).catch((err) => {
        store.tfModPromise = null;
        throw err;
      });
    }
    return store.tfModPromise;
  }

  async function ensurePipeline(spec) {
    const devInfo = await detectDevice(store);
    const preferredDevice = devInfo.webgpu ? "webgpu" : "wasm";
    const cacheKey = `${spec.key}::${preferredDevice}`;
    const wasmKey = `${spec.key}::wasm`;
    if (store.pipelines[cacheKey]) {
      return { pipe: store.pipelines[cacheKey], backend: `${spec.short_label} · ${preferredDevice.toUpperCase()}` };
    }
    if (preferredDevice === "webgpu" && store.pipelines[wasmKey]) {
      return { pipe: store.pipelines[wasmKey], backend: `${spec.short_label} · WASM` };
    }

    setStatus(`Loading Transformers.js & ${spec.short_label}…`);
    setProgress(2);
    const tf = await loadTransformersModule();
    if (tf.env) {
      tf.env.allowLocalModels = false;
      tf.env.useBrowserCache = true;
    }

    const fileProgress = {};
    function onProgress(ev) {
      if (disposed || !ev) return;
      if (ev.status === "progress" && ev.file) {
        fileProgress[ev.file] = {
          loaded: Number(ev.loaded) || 0,
          total: Number(ev.total) || 0,
        };
        let loaded = 0;
        let total = 0;
        Object.keys(fileProgress).forEach((k) => {
          loaded += fileProgress[k].loaded;
          total += fileProgress[k].total;
        });
        if (total > 0) {
          const pct = Math.min(99, (loaded / total) * 100);
          const mbDone = (loaded / 1048576).toFixed(1);
          const mbAll = (total / 1048576).toFixed(0);
          setProgress(pct);
          setStatus(`Downloading ${spec.short_label}… ${Math.round(pct)}% (${mbDone} / ${mbAll} MB)`);
        }
      } else if (ev.status === "initiate") {
        setStatus(`Preparing ${spec.short_label} (${preferredDevice.toUpperCase()})…`);
      } else if (ev.status === "ready") {
        setProgress(100);
      }
    }

    if (preferredDevice === "webgpu") {
      const gpuDtype = devInfo.fp16 ? spec.dtype_webgpu_fp16 : spec.dtype_webgpu;
      try {
        const pipe = await tf.pipeline("automatic-speech-recognition", spec.repo_id, {
          device: "webgpu",
          dtype: gpuDtype,
          progress_callback: onProgress,
        });
        store.pipelines[cacheKey] = pipe;
        setProgress(null);
        return { pipe, backend: `${spec.short_label} · WebGPU` };
      } catch (_gpuErr) {
        setStatus(`WebGPU unavailable for ${spec.short_label} — switching to WASM…`);
      }
    }

    const pipe = await tf.pipeline("automatic-speech-recognition", spec.repo_id, {
      device: "wasm",
      dtype: spec.dtype_wasm,
      progress_callback: onProgress,
    });
    store.pipelines[wasmKey] = pipe;
    setProgress(null);
    return { pipe, backend: `${spec.short_label} · WASM` };
  }

  function submitTranscript(text, meta) {
    const clean = cleanTranscript(text);
    if (!clean) {
      setStatus("No speech recognized — try speaking clearly closer to the microphone.");
      return;
    }
    const info = {
      text: clean,
      model: (meta && meta.model) || savedPrefs.model,
      lang: (meta && meta.lang) || savedPrefs.lang,
      backend: (meta && meta.backend) || "Local Whisper",
      duration_s: (meta && meta.duration_s) || 0,
      nonce: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    };
    store.lastTranscriptByKey[instanceKey] = info;
    showLastTranscript(info);
    if (reviewWrap) reviewWrap.hidden = true;
    setStatus(`Submitted via ${info.backend}.`);
    setTriggerValue("submit", info);
  }

  function deliverTranscript(rawText, meta) {
    const clean = cleanTranscript(rawText);
    if (!clean) {
      setStatus("No speech detected — try again.");
      return;
    }
    if (autoSendEl && !autoSendEl.checked && reviewWrap && reviewInput) {
      pendingMeta = meta;
      reviewInput.value = clean;
      reviewWrap.hidden = false;
      reviewInput.focus();
      setStatus(`Transcribed locally (${meta.backend}) — review and press Send.`);
      return;
    }
    submitTranscript(clean, meta);
  }

  function stopRecordingHardware() {
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    if (meterRaf) {
      cancelAnimationFrame(meterRaf);
      meterRaf = null;
    }
    if (meterCtx) {
      try {
        meterCtx.close();
      } catch (_e) {}
      meterCtx = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch (_e) {}
      });
      mediaStream = null;
    }
    if (timerEl) timerEl.hidden = true;
    setMeter(null);
  }

  function setMicUi(recording, busy) {
    if (!micBtn || !micLabel) return;
    micBtn.setAttribute("aria-pressed", recording ? "true" : "false");
    micBtn.disabled = Boolean(busy && !recording);
    micLabel.textContent = recording ? "Stop" : busy ? "Working…" : "Speak";
  }

  function startWebSpeechFallback(langSpec, reason) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      setStatus(`Local Whisper unavailable (${reason}) and browser Web Speech API is unsupported.`);
      setMicUi(false, false);
      return;
    }
    try {
      const recog = new SR();
      fallbackRecog = recog;
      recog.lang = langSpec.speech_api_lang || "en-US";
      recog.interimResults = false;
      recog.maxAlternatives = 1;
      isRecording = true;
      setMicUi(true, false);
      setStatus(`Offline fallback · Browser Speech (${recog.lang}) listening…`);
      recog.onresult = (ev) => {
        const text = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : "";
        deliverTranscript(text, {
          model: "web-speech-fallback",
          lang: langSpec.key,
          backend: "Web Speech fallback",
          duration_s: 0,
        });
      };
      recog.onerror = (ev) => {
        setStatus(`Voice fallback error: ${(ev && ev.error) || "cancelled"}.`);
      };
      recog.onend = () => {
        fallbackRecog = null;
        isRecording = false;
        setMicUi(false, false);
      };
      recog.start();
    } catch (err) {
      fallbackRecog = null;
      isRecording = false;
      setMicUi(false, false);
      setStatus(`Unable to start voice fallback: ${err && err.message ? err.message : "blocked"}`);
    }
  }

  async function startRecording() {
    if (isBusy || isRecording) return;
    const spec = currentModelSpec();
    const langSpec = currentLangSpec();
    if (!spec) return;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      startWebSpeechFallback(langSpec, "microphone capture unavailable");
      return;
    }

    if (store.cdnOffline && !store.pipelines[`${spec.key}::webgpu`] && !store.pipelines[`${spec.key}::wasm`]) {
      startWebSpeechFallback(langSpec, "local Whisper CDN unreachable");
      return;
    }

    // Request microphone synchronously within the user gesture (required by Safari),
    // and kick off local Whisper loading in parallel while the user speaks.
    isBusy = true;
    setMicUi(false, true);
    let stream;
    try {
      setStatus("Requesting microphone access…");
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (micErr) {
      isBusy = false;
      setMicUi(false, false);
      setStatus(`Microphone permission denied or unavailable (${micErr && micErr.name ? micErr.name : "error"}).`);
      return;
    }

    if (disposed) {
      stream.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch (_e) {}
      });
      return;
    }

    const pipelinePromise = ensurePipeline(spec)
      .then((loaded) => {
        store.cdnOffline = false;
        if (!disposed && isRecording) {
          setStatus(`Listening (${loaded.backend}) — click Stop when finished.`);
        }
        return { ok: true, loaded };
      })
      .catch((err) => {
        store.cdnOffline = true;
        return { ok: false, error: err };
      });

    mediaStream = stream;
    audioChunks = [];
    recordStartMs = Date.now();
    isBusy = false;
    isRecording = true;
    setMicUi(true, false);
    const alreadyReady = Boolean(
      store.pipelines[`${spec.key}::webgpu`] || store.pipelines[`${spec.key}::wasm`]
    );
    if (alreadyReady) {
      setStatus(`Listening (${spec.short_label}) — click Stop when finished.`);
    } else {
      setStatus(`Listening — loading ${spec.short_label} locally in background…`);
    }

    // Live audio level meter
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        meterCtx = new AudioCtx();
        const src = meterCtx.createMediaStreamSource(stream);
        const analyser = meterCtx.createAnalyser();
        analyser.fftSize = 256;
        src.connect(analyser);
        const bins = new Uint8Array(analyser.frequencyBinCount);
        const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        let lastDraw = 0;
        const tickMeter = (now) => {
          if (!isRecording || disposed) return;
          if (!reduced || now - lastDraw > 160) {
            lastDraw = now;
            analyser.getByteTimeDomainData(bins);
            let peak = 0;
            for (let i = 0; i < bins.length; i++) {
              const v = Math.abs(bins[i] - 128) / 128;
              if (v > peak) peak = v;
            }
            setMeter(Math.min(100, peak * 240));
          }
          meterRaf = requestAnimationFrame(tickMeter);
        };
        meterRaf = requestAnimationFrame(tickMeter);
      }
    } catch (_meterErr) {}

    // Live timer (auto-stop safety cap at 45s)
    if (timerEl) {
      timerEl.hidden = false;
      timerEl.textContent = "00:00";
    }
    timerInterval = setInterval(() => {
      const elapsed = (Date.now() - recordStartMs) / 1000;
      if (timerEl) timerEl.textContent = formatDuration(elapsed);
      if (elapsed >= 45 && recorder && recorder.state === "recording") {
        stopRecording();
      }
    }, 250);

    const mimeType = pickMimeType();
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch (_recErr) {
      stopRecordingHardware();
      isRecording = false;
      startWebSpeechFallback(langSpec, "MediaRecorder unsupported");
      return;
    }

    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) audioChunks.push(ev.data);
    };

    recorder.onstop = async () => {
      const durationS = Math.max(0.1, (Date.now() - recordStartMs) / 1000);
      const blob = new Blob(audioChunks, { type: mimeType || "audio/webm" });
      stopRecordingHardware();
      isRecording = false;
      isBusy = true;
      setMicUi(false, true);
      setStatus(`Preparing local Whisper for ${durationS.toFixed(1)}s recording…`);

      const pipeOutcome = await pipelinePromise;
      setProgress(null);
      if (!pipeOutcome.ok) {
        isBusy = false;
        setMicUi(false, false);
        const reason = (pipeOutcome.error && pipeOutcome.error.message) || "CDN unreachable";
        const hasSR = Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
        setStatus(
          hasSR
            ? `Local Whisper could not load (${reason}). Click Speak again to use browser Web Speech fallback.`
            : `Local Whisper could not load (${reason}) and browser Web Speech API is unavailable.`
        );
        return;
      }

      const loaded = pipeOutcome.loaded;
      setStatus(`Transcribing ${durationS.toFixed(1)}s locally (${loaded.backend})…`);
      try {
        const pcm16k = await decodeBlobTo16kMono(blob, sampleRate);
        if (pcm16k.length < sampleRate * 0.2 || rmsLevel(pcm16k) < 0.0004) {
          isBusy = false;
          setMicUi(false, false);
          setStatus("No speech detected — try speaking a little closer to your microphone.");
          return;
        }
        const opts = {
          task: "transcribe",
          chunk_length_s: 30,
          stride_length_s: 5,
        };
        if (langSpec.whisper_lang) {
          opts.language = langSpec.whisper_lang;
        }
        const out = await loaded.pipe(pcm16k, opts);
        const text = (out && typeof out.text === "string" ? out.text : "").trim();
        isBusy = false;
        setMicUi(false, false);
        deliverTranscript(text, {
          model: spec.key,
          lang: langSpec.key,
          backend: loaded.backend,
          duration_s: Number(durationS.toFixed(1)),
        });
      } catch (txErr) {
        isBusy = false;
        setMicUi(false, false);
        setStatus(`Local transcription error: ${(txErr && txErr.message) || "audio decode failed"}`);
      }
    };

    recorder.start(250);
  }

  function stopRecording() {
    if (fallbackRecog) {
      try {
        fallbackRecog.stop();
      } catch (_e) {}
      return;
    }
    if (recorder && recorder.state === "recording") {
      try {
        recorder.stop();
      } catch (_e) {}
    }
  }

  if (micBtn) {
    micBtn.onclick = () => {
      if (isRecording) {
        stopRecording();
      } else {
        startRecording();
      }
    };
  }

  if (modelSel) {
    modelSel.onchange = () => {
      savedPrefs.model = modelSel.value;
      store.cdnOffline = false;
      updateModelBadge();
      const spec = currentModelSpec();
      if (spec) {
        setStatus(`Selected ${spec.short_label} — ${spec.notes}`);
      }
    };
  }

  if (langSel) {
    langSel.onchange = () => {
      savedPrefs.lang = langSel.value;
    };
  }

  if (autoSendEl) {
    autoSendEl.onchange = () => {
      savedPrefs.autoSend = Boolean(autoSendEl.checked);
    };
  }

  if (sendBtn && reviewInput) {
    sendBtn.onclick = () => {
      submitTranscript(reviewInput.value, pendingMeta || { model: savedPrefs.model, lang: savedPrefs.lang, backend: "Local Whisper" });
      pendingMeta = null;
    };
    reviewInput.onkeydown = (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        sendBtn.click();
      }
    };
  }

  if (discardBtn && reviewWrap && reviewInput) {
    discardBtn.onclick = () => {
      reviewInput.value = "";
      reviewWrap.hidden = true;
      pendingMeta = null;
      setStatus("Draft discarded. Ready.");
    };
  }

  return () => {
    disposed = true;
    stopRecordingHardware();
    if (fallbackRecog) {
      try {
        fallbackRecog.abort();
      } catch (_e) {}
      fallbackRecog = null;
    }
  };
}
""".strip()


_V2_COMPONENT = None


def _get_v2_component():
    """Register the Streamlit v2 component once per process to avoid duplicate-name warnings."""
    global _V2_COMPONENT
    if _V2_COMPONENT is not None:
        return _V2_COMPONENT
    if hasattr(st.components, "v2") and hasattr(st.components.v2, "component"):
        _V2_COMPONENT = st.components.v2.component(
            "fxradar_whisper_voice_v1",
            html=build_whisper_html(),
            css=build_whisper_css(),
            js=build_whisper_js(),
            isolate_styles=True,
        )
    return _V2_COMPONENT


def render_fallback_html(
    *,
    heading: str = "Local Whisper Voice",
    default_model: str = whisper_stt.DEFAULT_MODEL_KEY,
    default_lang: str = whisper_stt.DEFAULT_LANGUAGE,
) -> str:
    """Standalone HTML fallback if an older Streamlit version lacks `st.components.v2`."""
    cfg_json = whisper_stt.safe_json_for_script(
        whisper_stt.client_config(default_model=default_model, default_lang=default_lang)
    )
    safe_heading = html.escape(heading)
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>body{{margin:0;background:{ui.BG};color:{ui.TEXT};}}{build_whisper_css()}</style>"
        f"</head><body>{build_whisper_html()}"
        f"<script type='module'>"
        f"const CFG={cfg_json};"
        f"const el=document.querySelector('[data-w-heading]');if(el)el.textContent={whisper_stt.safe_json_for_script(safe_heading)};"
        f"</script></body></html>"
    )


def render_whisper_input(
    *,
    key: str,
    heading: str = "Local Whisper Voice · 100% in browser",
    hint: str = "Speak in English, German, or French. Weights download once from Hugging Face and stay on your device — audio is never sent to any server.",
    default_model: str = whisper_stt.DEFAULT_MODEL_KEY,
    default_lang: str = whisper_stt.DEFAULT_LANGUAGE,
    auto_send_default: bool = True,
    speak_text: str = "",
    speak_enabled: bool = False,
    speak_nonce: int = 0,
) -> WhisperTurn | None:
    """Render the local Whisper voice widget and return a new `WhisperTurn` when submitted.

    Deduplicates submissions by nonce in `st.session_state` so unrelated Streamlit reruns never
    re-submit an already-handled spoken question.
    """
    comp = _get_v2_component()
    payload = {
        "instance_key": key,
        "heading": heading,
        "hint": hint,
        "auto_send_default": bool(auto_send_default),
        "config": whisper_stt.client_config(
            default_model=default_model,
            default_lang=default_lang,
        ),
        "speak_text": str(speak_text or ""),
        "speak_enabled": bool(speak_enabled),
        "speak_nonce": int(speak_nonce),
    }

    if comp is None:
        st.components.v1.html(
            render_fallback_html(
                heading=heading, default_model=default_model, default_lang=default_lang
            ),
            height=175,
        )
        return None

    result = comp(
        key=key,
        data=payload,
        on_submit_change=lambda: None,
    )
    raw_submit = None
    if result is not None:
        raw_submit = (
            result.get("submit") if isinstance(result, dict) else getattr(result, "submit", None)
        )
    if not isinstance(raw_submit, dict):
        return None

    nonce = str(raw_submit.get("nonce") or "")
    nonce_key = f"_whisper_last_nonce_{key}"
    if nonce and st.session_state.get(nonce_key) == nonce:
        return None

    clean = whisper_stt.sanitize_transcript(raw_submit.get("text"))
    if not clean:
        return None

    if nonce:
        st.session_state[nonce_key] = nonce

    return WhisperTurn(
        text=clean,
        model=str(raw_submit.get("model") or default_model),
        language=str(raw_submit.get("lang") or default_lang),
        backend=str(raw_submit.get("backend") or "Local Whisper"),
        duration_s=float(raw_submit.get("duration_s") or 0.0),
    )
