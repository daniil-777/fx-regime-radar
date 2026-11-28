#!/usr/bin/env python3
"""No machinery word or directional/advice leak may reach a customer surface (phase 43 + SURF-07).

Engineers find the machinery fascinating and customers do not. Worse, a customer reading "querying
cube (142 ms)" does not learn that the system is fast and careful — they learn that it is
complicated and that something might be failing. Likewise, rendered static pages in `public/*.html`
must never carry directional predictions or buy/sell recommendations outside explicit constitutional
disclosures.

Scanned: the widget's user-visible strings, the registry's captions and ARIA labels in EN/DE/FR, the
answer packs' speech, the archive's spoken sentences, and the rendered HTML in `public/*.html`.
Not scanned: comments, code identifiers, `<script>`/`<style>` blocks, operator surfaces and metric
names, which are allowed — and required — to say exactly what they mean.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Machinery vocabulary. Each of these has a customer-facing synonym, or belongs only in a trace.
BANNED = [
    "slip",
    "retrieval",
    "retriever",
    "embedding",
    "token",
    "latency",
    "cache",
    "cached",
    "query",
    "queried",
    "querying",
    "endpoint",
    "payload",
    "schema",
    "bm25",
    # NOT bare "index": a macro uncertainty index and a communication tone index are things a
    # treasurer says. The machinery sense always appears qualified, so ban the phrases instead —
    # a banned-word list that cries wolf on domain vocabulary gets switched off within a week.
    "search index",
    "retrieval index",
    "vector index",
    "classifier",
    "inference",
    "prompt",
    "parquet",
    "duckdb",
    "rollup",
    "pipeline stage",
    "tool call",
    "room",
    "ms)",
    "milliseconds",
]
# Words that are legitimate in customer copy despite containing a banned substring, or that are
# domain vocabulary a treasurer uses. Checked as whole words, so these are exemptions by meaning.
ALLOWED_EXACT = {
    "indexed",  # "the index" as a market term never appears; this is defensive
}

# Direction and trade-recommendation vocabulary banned from rendered customer-facing `public/*.html`
# (`SURF-07`), checked after masking explicit constitutional disclosures / non-price usages below.
PUBLIC_DIRECTION_ADVICE_WORDS = [
    "rise",
    "rises",
    "rising",
    "rose",
    "fall",
    "falls",
    "falling",
    "fell",
    "go up",
    "goes up",
    "going up",
    "go down",
    "goes down",
    "going down",
    "bullish",
    "bearish",
    "rally",
    "rallies",
    "rallying",
    "rallied",
    "crash",
    "crashes",
    "crashing",
    "crashed",
    "upside",
    "downside",
    "appreciate",
    "appreciates",
    "appreciating",
    "depreciate",
    "depreciates",
    "depreciating",
    "strengthen",
    "strengthens",
    "strengthening",
    "weaken",
    "weakens",
    "weakening",
    "surge",
    "surges",
    "surging",
    "plunge",
    "plunges",
    "plunging",
    "soar",
    "soars",
    "soaring",
    "buy",
    "buys",
    "buying",
    "sell",
    "sells",
    "selling",
    "go long",
    "go short",
    "price target",
    "strong buy",
    "strong sell",
    "take profit",
    "stop loss",
    "stop-loss",
    "we recommend",
    "you should buy",
    "you should sell",
]

# Legitimate constitutional disclosures and non-price domain phrases permitted in `public/*.html`.
PUBLIC_ALLOWLIST_PHRASES = (
    "not investment advice",
    "never models direction",
    "models no price direction",
    "no price direction",
    "never predicts price direction",
    "gives no personal recommendation",
    "is not a recommendation",
    "buying-or-selling advice",
    "falls back",
    "fall back",
    "volatility is rising",
    "rising volatility",
    "risk is rising",
    "rising change risk",
    "siren is rising",
    "flash crash",
)

WIDGET = ROOT / "rust/fxradar-serve/static/avatar.html"
REGISTRY = ROOT / "config/visual_registry.yaml"
PACKS = ROOT / "data/answer_packs.json"
ARCHIVE_RS = ROOT / "rust/fxradar-serve/src/archive.rs"
PUBLIC_DIR = ROOT / "public"

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def strip_html_visible(raw_html: str) -> str:
    """Strip comments, `<script>`, `<style>`, and HTML tags to yield customer-visible copy."""
    cleaned = _COMMENT_RE.sub(" ", raw_html)
    cleaned = _SCRIPT_STYLE_RE.sub(" ", cleaned)
    cleaned = _TAG_RE.sub(" ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def customer_strings() -> list[tuple[str, str]]:
    """(where, text) for every string a customer can actually read."""
    out: list[tuple[str, str]] = []

    if WIDGET.exists():
        html = WIDGET.read_text()
        # visible text nodes and the wait-line / status tables, not the code around them
        for m in re.finditer(r">([^<>{}\n]{8,})<", html):
            out.append(("widget", m.group(1)))
        for m in re.finditer(r'(?:addMsg|textContent\s*=|placeholder=")\s*"([^"]{8,})"', html):
            out.append(("widget", m.group(1)))

    if REGISTRY.exists():
        import yaml  # noqa: PLC0415

        doc = yaml.safe_load(REGISTRY.read_text())
        for card in doc.get("cards", []):
            for field in ("caption", "aria"):
                for locale, text in (card.get(field) or {}).items():
                    out.append((f"registry:{card['id']}:{field}:{locale}", str(text)))

    if PACKS.exists():
        packs = json.loads(PACKS.read_text()).get("packs", {})
        for key, pack in packs.items():
            for variant, text in (pack.get("speech") or {}).items():
                out.append((f"pack:{key}:{variant}", str(text)))

    if ARCHIVE_RS.exists():
        # the archive's spoken sentences are string literals inside format! calls
        for m in re.finditer(r'"([^"\\\n]{20,})"', ARCHIVE_RS.read_text()):
            text = m.group(1)
            if any(c.isalpha() for c in text) and " " in text:
                out.append(("archive", text))

    return out


def public_html_offenders(public_dir: Path = PUBLIC_DIR) -> list[str]:
    """Scan rendered `public/*.html` visible text for machinery leaks and banned direction/advice."""
    found: list[str] = []
    if not public_dir.exists():
        return found

    for html_path in sorted(public_dir.glob("*.html")):
        visible = strip_html_visible(html_path.read_text(encoding="utf-8"))
        if not visible:
            continue
        low = visible.lower()
        words = set(re.findall(r"[a-zà-ÿ]+", low))
        where = f"public:{html_path.name}"

        for banned in BANNED:
            if " " in banned or ")" in banned:
                hit = banned in low
            else:
                hit = banned in words and banned not in ALLOWED_EXACT
            if hit:
                found.append(f"{where}: machinery {banned!r} in {visible[:90]!r}")
                break

        masked = low
        for phrase in PUBLIC_ALLOWLIST_PHRASES:
            masked = masked.replace(phrase, " ")
        masked_words = set(re.findall(r"[a-zà-ÿ]+", masked))
        for term in PUBLIC_DIRECTION_ADVICE_WORDS:
            if " " in term or "-" in term:
                hit = re.search(rf"\b{re.escape(term)}\b", masked) is not None
            else:
                hit = term in masked_words
            if hit:
                found.append(f"{where}: direction/advice {term!r} in {visible[:90]!r}")
                break

    return found


def offenders(public_dir: Path = PUBLIC_DIR) -> list[str]:
    found: list[str] = []
    for where, text in customer_strings():
        low = text.lower()
        words = set(re.findall(r"[a-zà-ÿ]+", low))
        for banned in BANNED:
            if " " in banned or ")" in banned:
                hit = banned in low
            else:
                hit = banned in words and banned not in ALLOWED_EXACT
            if hit:
                found.append(f"{where}: {banned!r} in {text[:90]!r}")
                break
    found.extend(public_html_offenders(public_dir))
    return found


def main() -> int:
    bad = offenders()
    if bad:
        print(
            "lint-vocabulary: banned machinery or direction/advice vocabulary on a customer surface"
        )
        for line in bad[:25]:
            print(f"  {line}")
        if len(bad) > 25:
            print(f"  … and {len(bad) - 25} more")
        return 1
    n_html = len(list(PUBLIC_DIR.glob("*.html"))) if PUBLIC_DIR.exists() else 0
    n = len(customer_strings())
    print(f"lint-vocabulary: ok — {n} customer-facing strings + {n_html} public HTML pages clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
