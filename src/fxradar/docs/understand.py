"""Discourse segmentation, contextual chunking, and deterministic fact extraction (`understand.py`).

Design guarantees:
1. Every `SemanticSection` and `ContextualChunk` maps to exact `[char_start, char_end]` offsets in
   `doc.text` so `doc.text[chunk.char_start:chunk.char_end] == chunk.passage` holds universally.
2. Contextual chunk headers follow `[INSTITUTION | DOC_TYPE | DATE | SECTION]`, enriching BM25F
   and character n-gram indexing without mutating the verbatim `passage` or its SHA-256 receipt.
3. Fact extraction is 100% deterministic (stdlib regex + arithmetic): policy rate levels (including
   mixed fractions like `1-1/2 to 1-3/4 percent` and Unicode minus `−0.25%`), basis-point moves,
   MPC/FOMC vote splits (both numeric `8-1` and FOMC roll-call tallies), currency & 23-pair
   mentions across all `fxradar.universes`, and policy horizons.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from fxradar import cb_lexicon, universes
from fxradar.docs.schema import (
    FACT_TYPES,
    SECTION_TYPES,
    ContextualChunk,
    DocumentRecord,
    ExtractedFact,
    SemanticSection,
    sha256_text,
)

# --------------------------------------------------------------------------------------
# 1. Discourse Section Classifier
# --------------------------------------------------------------------------------------
# Weighted lexical & structural cues per discourse category.
_SECTION_CUES: dict[str, tuple[tuple[str, float], ...]] = {
    "boilerplate": (
        ("press conference starting at", 6.0),
        ("for media inquiries", 6.0),
        ("separate press release to be published", 5.0),
        ("introductory remarks, available from", 5.0),
        ("more detailed information on the monetary policy decision can be found", 5.0),
        ("media contact", 5.0),
        ("all rights reserved", 5.0),
        ("related topics", 4.5),
        ("last update", 4.0),
    ),
    "dissent_vote": (
        ("voting for the monetary policy action were", 7.0),
        ("voting against this action", 7.0),
        ("voted as an alternate member", 5.0),
        ("one member preferred", 4.5),
        ("two members preferred", 4.5),
        ("three members preferred", 4.5),
        ("four members preferred", 4.5),
        ("dissenting", 4.0),
        ("preferred to maintain", 3.5),
        ("preferred to reduce", 3.5),
        ("preferred to increase", 3.5),
    ),
    "decision": (
        ("decided to raise", 5.0),
        ("decided to lower", 5.0),
        ("decided to maintain", 5.0),
        ("decided to keep", 5.0),
        ("decided to leave", 4.5),
        ("target range for the federal funds rate", 4.5),
        ("three key ecb interest rates", 4.5),
        ("raises snb policy rate", 5.0),
        ("raising the snb policy rate", 5.0),
        ("lowers snb policy rate", 5.0),
        ("lowering the snb policy rate", 5.0),
        ("leaves the snb policy rate", 5.0),
        ("keeping the snb policy rate", 5.0),
        ("voted by a majority of", 4.2),
        ("voted unanimously to", 4.5),
        ("increase bank rate", 4.5),
        ("reduce bank rate", 4.5),
        ("maintain bank rate", 4.5),
        ("basis points", 2.5),
        ("deposit facility", 2.5),
        ("main refinancing operations", 2.5),
    ),
    "forward_guidance": (
        ("upcoming meetings", 3.8),
        ("future policy rate", 4.0),
        ("not on a pre-set path", 4.5),
        ("not on a preset path", 4.5),
        ("meeting-by-meeting approach", 4.0),
        ("data-dependent", 3.5),
        ("data dependent", 3.5),
        ("stands ready to adjust", 4.2),
        ("prepared to adjust the stance", 4.5),
        ("in assessing the appropriate stance of monetary policy", 4.5),
        ("scale, pace and timing of any further", 4.5),
        ("ongoing increases in the target range will be appropriate", 4.0),
        ("additional policy firming may be appropriate", 4.0),
        ("for as long as necessary", 3.5),
        ("foreseeable future", 2.8),
        ("further normalisation of interest rates", 3.8),
        ("further normalization", 3.5),
    ),
    "financial_stability": (
        ("financial stability", 4.5),
        ("transmission protection instrument", 4.8),
        ("disorderly market dynamics", 4.5),
        ("smooth transmission", 3.5),
        ("bank funding conditions", 4.0),
        ("banking system", 4.0),
        ("banking sector", 4.0),
        ("mortgage lending", 4.0),
        ("residential property", 3.8),
        ("real estate markets", 3.8),
        ("gilt sales", 3.8),
        ("asset purchase facility", 3.0),
        ("pandemic emergency purchase programme", 3.2),
        ("pepp portfolio", 3.2),
        ("tltro", 3.2),
        ("liquidity conditions", 3.2),
        ("credit conditions", 3.0),
        ("sight deposits", 2.8),
    ),
    "inflation": (
        ("cpi inflation", 4.0),
        ("pce inflation", 4.0),
        ("conditional inflation forecast", 4.5),
        ("inflation remains elevated", 4.0),
        ("inflationary pressures", 3.8),
        ("inflationary pressure", 3.8),
        ("price pressures", 3.4),
        ("inflation expectations", 3.5),
        ("headline inflation", 3.6),
        ("core inflation", 3.6),
        ("energy prices", 2.6),
        ("wholesale gas prices", 2.8),
        ("commodity prices", 2.4),
        ("inflation", 1.8),
        ("disinflation", 3.2),
        ("2% target", 2.0),
        ("2 percent objective", 2.0),
    ),
    "growth_labor": (
        ("gdp growth", 4.0),
        ("gdp increased", 3.8),
        ("economic activity", 3.5),
        ("labour market", 3.8),
        ("labor market", 3.8),
        ("unemployment rate", 4.0),
        ("unemployment", 3.0),
        ("job gains", 4.0),
        ("vacancies", 3.2),
        ("household", 2.5),
        ("consumption growth", 3.5),
        ("economic slack", 3.4),
        ("recession", 3.5),
        ("global economic growth", 3.6),
        ("employment", 2.2),
        ("output", 2.0),
    ),
}

_PARA_SPLIT_RE = re.compile(r"\n\s*\n")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def _iter_paragraph_spans(text: str) -> list[tuple[int, int]]:
    """Yield `(char_start, char_end)` spans of non-empty paragraphs, splitting giant blocks cleanly."""
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    for match in _PARA_SPLIT_RE.finditer(text):
        raw_start, raw_end = pos, match.start()
        spans.extend(_trim_and_subsplit(text, raw_start, raw_end))
        pos = match.end()
    if pos < n:
        spans.extend(_trim_and_subsplit(text, pos, n))
    return spans


def _trim_and_subsplit(
    text: str, start: int, end: int, *, long_para_threshold: int = 1100
) -> list[tuple[int, int]]:
    """Trim outer whitespace while keeping exact offsets; split multi-topic PDF blocks by sentence."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start >= end:
        return []
    sub = text[start:end]
    if len(sub) <= long_para_threshold:
        return [(start, end)]

    # Split very long PDF-joined blocks into ~550-char sentence groups at exact offsets.
    sentence_starts = [0] + [m.end() for m in _SENTENCE_BOUNDARY_RE.finditer(sub)]
    if len(sentence_starts) <= 2:
        return [(start, end)]

    groups: list[tuple[int, int]] = []
    grp_start = 0
    for idx in range(1, len(sentence_starts)):
        cand_end = sentence_starts[idx]
        # Trim trailing whitespace before `cand_end`
        seg_end = cand_end
        while seg_end > grp_start and sub[seg_end - 1].isspace():
            seg_end -= 1
        if seg_end - grp_start >= 450:
            groups.append((start + grp_start, start + seg_end))
            grp_start = cand_end
    if grp_start < len(sub):
        tail_end = len(sub)
        while tail_end > grp_start and sub[tail_end - 1].isspace():
            tail_end -= 1
        if tail_end > grp_start:
            groups.append((start + grp_start, start + tail_end))
    return groups or [(start, end)]


def classify_passage(text: str, *, position_ratio: float = 0.5) -> tuple[str, float]:
    """Classify a paragraph into one of the 7 `SECTION_TYPES` with a confidence in `(0, 1]`."""
    low = text.lower()
    scores: dict[str, float] = {sec: 0.0 for sec in SECTION_TYPES}

    for sec, cues in _SECTION_CUES.items():
        for phrase, weight in cues:
            if phrase in low:
                scores[sec] += weight

    # Short closing administrative notes strongly favor boilerplate.
    if position_ratio >= 0.85 and len(text) < 260 and scores["boilerplate"] >= 4.0:
        scores["boilerplate"] += 3.0

    # Pure roll-call paragraphs at the end of FOMC statements belong to `dissent_vote`.
    if low.startswith("voting for the monetary policy action") or low.startswith(
        "voting against this action"
    ):
        scores["dissent_vote"] += 8.0

    # If both `decision` (majority rate action) and `one member preferred` appear in an opening
    # summary paragraph, keep `decision` unless the paragraph is primarily about the dissent.
    if (
        scores["decision"] >= 4.0
        and scores["dissent_vote"] > 0
        and not low.startswith(("voting ", "one member", "two members"))
    ):
        scores["decision"] += 1.5

    best_sec = max(SECTION_TYPES, key=lambda s: scores[s])
    best_val = scores[best_sec]
    if best_val <= 0.0:
        # Fallback discourse default: opening paragraphs lean decision/growth, closing lean guidance.
        if position_ratio < 0.2:
            return "decision", 0.35
        if position_ratio > 0.75:
            return "forward_guidance", 0.35
        return "growth_labor", 0.35

    total = sum(v for v in scores.values() if v > 0.0)
    confidence = round(min(1.0, max(0.4, best_val / total)), 4)
    return best_sec, confidence


def segment_document(doc: DocumentRecord | Mapping[str, object]) -> list[SemanticSection]:
    """Segment a document into `SemanticSection` spans with exact `[char_start, char_end]` slices."""
    record = doc if isinstance(doc, DocumentRecord) else DocumentRecord.from_dict(doc)
    spans = _iter_paragraph_spans(record.text)
    n_spans = max(1, len(spans))
    sections: list[SemanticSection] = []
    for idx, (c_start, c_end) in enumerate(spans):
        seg_text = record.text[c_start:c_end]
        pos_ratio = idx / max(1, n_spans - 1) if n_spans > 1 else 0.0
        sec_type, conf = classify_passage(seg_text, position_ratio=pos_ratio)
        tok_count = len(cb_lexicon.tokenize(seg_text))
        sections.append(
            SemanticSection(
                section_id=f"{record.doc_id}:s{idx:02d}",
                doc_id=record.doc_id,
                section_type=sec_type,
                index=idx,
                text=seg_text,
                char_start=c_start,
                char_end=c_end,
                token_count=tok_count,
                confidence=conf,
            )
        )
    return sections


# --------------------------------------------------------------------------------------
# 2. Contextual Chunker (verbatim passages + structured retrieval header)
# --------------------------------------------------------------------------------------
def make_context_header(
    institution: str,
    doc_type: str,
    pub_date_iso: str,
    section_type: str,
) -> str:
    """Format the canonical `[INSTITUTION | DOC_TYPE | DATE | SECTION]` header."""
    return f"[{institution.upper()} | {doc_type.upper()} | {pub_date_iso} | {section_type.upper()}]"


def _split_span_verbatim(text: str, start: int, end: int, max_chars: int) -> list[tuple[int, int]]:
    """Split `[start, end]` into verbatim sub-spans `<= max_chars` on sentence or space boundaries."""
    if end - start <= max_chars:
        return [(start, end)]
    sub = text[start:end]
    pieces: list[tuple[int, int]] = []
    cur = 0
    n = len(sub)
    while cur < n:
        while cur < n and sub[cur].isspace():
            cur += 1
        if cur >= n:
            break
        if n - cur <= max_chars:
            tail = n
            while tail > cur and sub[tail - 1].isspace():
                tail -= 1
            pieces.append((start + cur, start + tail))
            break
        window = sub[cur : cur + max_chars]
        cut = max(window.rfind(". "), window.rfind("; "), window.rfind("! "), window.rfind("? "))
        if cut > max_chars // 3:
            split_at = cur + cut + 1
        else:
            ws = window.rfind(" ")
            split_at = cur + (ws if ws > 0 else max_chars)
        seg_end = split_at
        while seg_end > cur and sub[seg_end - 1].isspace():
            seg_end -= 1
        pieces.append((start + cur, start + seg_end))
        cur = split_at
    return pieces


def chunk_document(
    doc: DocumentRecord | Mapping[str, object],
    *,
    sections: list[SemanticSection] | None = None,
    max_chars: int = 900,
    include_boilerplate: bool = False,
) -> list[ContextualChunk]:
    """Produce `ContextualChunk` units whose `.passage` is an exact verbatim slice of `doc.text`."""
    record = doc if isinstance(doc, DocumentRecord) else DocumentRecord.from_dict(doc)
    secs = sections if sections is not None else segment_document(record)
    pub_date_iso = record.pub_date.isoformat()

    chunks: list[ContextualChunk] = []
    chunk_idx = 0
    for sec in secs:
        if sec.section_type == "boilerplate" and not include_boilerplate:
            continue
        for sub_start, sub_end in _split_span_verbatim(
            record.text, sec.char_start, sec.char_end, max_chars
        ):
            passage = record.text[sub_start:sub_end]
            if not passage:
                continue
            header = make_context_header(
                record.institution, record.doc_type, pub_date_iso, sec.section_type
            )
            chunks.append(
                ContextualChunk(
                    chunk_id=f"{record.doc_id}:c{chunk_idx:03d}",
                    doc_id=record.doc_id,
                    institution=record.institution,
                    doc_type=record.doc_type,
                    published_at=record.published_at,
                    effective_date=record.effective_date_str,
                    section_type=sec.section_type,
                    chunk_index=chunk_idx,
                    context_header=header,
                    passage=passage,
                    contextualized_text=f"{header}\n{passage}",
                    passage_sha256=sha256_text(passage),
                    doc_sha256=record.sha256,
                    char_start=sub_start,
                    char_end=sub_end,
                    url=record.url,
                    domain=record.domain,
                    artifact_path=record.artifact_path,
                    retrieved_at=record.fetched_at,
                    source_tier=record.source_tier,
                )
            )
            chunk_idx += 1
    return chunks


# --------------------------------------------------------------------------------------
# 3. Deterministic Fact Extractor (rates, bps moves, votes, 23 pairs/currencies, horizons)
# --------------------------------------------------------------------------------------
_DASH_CHARS = "\u2010\u2011\u2012\u2013\u2014\u2212"

# Rate token supporting decimals (`1.75`, `-0.25`, `−0.25`) and FOMC mixed fractions (`1-1/2`, `5‑1/4`)
_NUM_OR_FRAC = r"(?:[-−]?\d+(?:\s*[-‑–]\s*[13]/4|\s*[-‑–]\s*1/2|\.\d+)?)"

_RATE_RANGE_RE = re.compile(
    rf"(?:target range for the federal funds rate[^.;]{{0,50}}?\bto\s+|"
    rf"maintain the target range for the federal funds rate at\s+|"
    rf"federal funds rate at\s+)"
    rf"({_NUM_OR_FRAC})\s*(?:%|percent)?\s+to\s+({_NUM_OR_FRAC})\s*(?:%|percent)",
    re.IGNORECASE,
)

_SINGLE_POLICY_RATE_RE = re.compile(
    rf"(?:(?:snb\s+)?policy rate|bank rate|deposit facility(?:\s+rate)?|"
    rf"main refinancing operations|marginal lending facility)"
    rf"(?:\d+\.\d+|[^.;\n]){{0,85}}?\b(?:to|at|is|stands at)\s+({_NUM_OR_FRAC})\s*(%|percent\b)",
    re.IGNORECASE,
)

_ECB_TRIPLE_RATE_RE = re.compile(
    rf"(?:main refinancing operations[^.;\n]{{0,120}}?(?:increased|decreased|lowered|raised|unchanged)\s+"
    rf"(?:to|at)\s+)({_NUM_OR_FRAC})\s*%\s*,\s*({_NUM_OR_FRAC})\s*%\s+and\s+({_NUM_OR_FRAC})\s*%",
    re.IGNORECASE,
)

_BPS_MOVE_RE = re.compile(
    r"\b(?P<verb>raise|raised|raising|increase|increased|increasing|hike|hiked|"
    r"lower|lowered|lowering|reduce|reduced|reducing|cut|cutting)\b"
    r"[^.;\n]{0,85}?\bby\s+"
    r"(?:(?P<bps>\d{1,3})\s*(?:basis points?|bps)\b|"
    r"(?P<pp>\d+(?:\.\d+)?)\s*percentage points?\b|"
    r"(?P<word_frac>half a|a quarter of a|one-quarter|three-quarters of a|three quarters of a)\s*"
    r"percentage point\b)",
    re.IGNORECASE,
)

_NUMERIC_VOTE_RE = re.compile(
    r"\bvoted\s+(?:by a majority of\s+(?P<maj>\d+)\s*[-–—]\s*(?P<min>\d+)|(?P<unan>unanimously))\b",
    re.IGNORECASE,
)

_FOMC_FOR_RE = re.compile(
    r"Voting for the monetary policy action were\s+(?P<for_list>(?:(?-i:[A-Z])\.|[^.])+)\.",
    re.IGNORECASE,
)
_FOMC_AGAINST_RE = re.compile(
    r"Voting against (?:this|the) action (?:was|were)\s+"
    r"(?P<against_list>(?:(?-i:[A-Z])\.|[^.,;])+)(?:,\s*who\b|;|\.)",
    re.IGNORECASE,
)

_HORIZON_RE = re.compile(
    r"\b(?:"
    r"over the medium term|in the medium term|medium-term|over the longer run|longer-run|"
    r"in the near term|near-term|foreseeable future|upcoming meetings|meeting-by-meeting|"
    r"two years ahead|three years ahead|next (?:two|three) years|"
    r"until at least (?:the end of )?\d{4}|202\d\s*Q[1-4]|"
    r"(?:first|second) half of (?:202\d|the forecast period)"
    r")\b",
    re.IGNORECASE,
)

# Macro statistical indicator print (`CPI inflation stood at 2.4%`, `unemployment rate at 3.8%`,
# `manufacturing PMI came in at 51.4`, `nonfarm payrolls increased by 216,000`)
_MACRO_INDICATOR_RE = re.compile(
    r"\b(?P<ind>"
    r"core\s+cpi(?:\s+inflation)?|cpi(?:\s+inflation)?|"
    r"core\s+hicp(?:\s+inflation)?|hicp(?:\s+inflation)?|"
    r"core\s+pce(?:\s+inflation)?|pce(?:\s+inflation)?|"
    r"headline\s+inflation|annual\s+inflation|inflation|"
    r"real\s+gdp(?:\s+growth)?|gdp(?:\s+growth)?|"
    r"unemployment\s+rate|jobless\s+rate|"
    r"nonfarm\s+payrolls|"
    r"(?:manufacturing|services|composite)\s+pmi|pmi"
    r")"
    r"(?:\s+(?:in\s+[A-Za-z]+|for\s+\d{4}|in\s+the\s+[a-z\s]{3,25}))?"
    r"\s+(?:stood\s+at|reached|came\s+in\s+at|printed\s+at|was|at|is|increased\s+by|grew\s+by|added|rose\s+to|eased\s+to)"
    r"\s+(?:around\s+|just\s+under\s+|just\s+over\s+)?"
    r"(?P<val>[-−]?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|percent\b|k\b|thousand\b)?",
    re.IGNORECASE,
)

# Official FX intervention & exchange-rate floor/corridor commitments
_FX_INTERVENTION_RE = re.compile(
    r"\b(?:"
    r"willing\s+to\s+be\s+active\s+in\s+the\s+foreign\s+exchange\s+market|"
    r"willing\s+to\s+intervene\s+in\s+the\s+foreign\s+exchange\s+market|"
    r"intervene(?:d|s|ing)?\s+in\s+the\s+foreign\s+exchange\s+market|"
    r"foreign\s+exchange\s+(?:market\s+)?interventions?|"
    r"currency\s+interventions?|"
    r"fx\s+interventions?|"
    r"stealth\s+interventions?|"
    r"(?:discontinuing\s+the\s+)?minimum\s+exchange\s+rate"
    r")\b",
    re.IGNORECASE,
)

# Titled policy officials & central-bank speakers
_SPEAKER_RE = re.compile(
    r"\b(?:"
    r"(?P<prefix_role>"
    r"(?:Fed|FOMC|ECB|SNB|BoE|BOE|BoJ|BOJ|BoC|BOC|RBA|RBNZ|Riksbank)\s+"
    r"(?:Chair(?:man|person)?|Vice\s+Chair|President|Vice[- ]President|Governor|Deputy\s+Governor|Chief\s+Economist)|"
    r"Chair(?:man|person)?|Vice\s+Chair|President|Vice[- ]President|Governor|Deputy\s+Governor|"
    r"Chief\s+Economist|Finance\s+Minister|Treasury\s+Secretary"
    r")\s+"
    r"(?P<name1>[A-Z][a-zÀ-ÿ]+(?:\s+[A-Z]\.)?(?:\s+(?:de\s+)?[A-Z][a-zÀ-ÿ]+)?)"
    r"|"
    r"(?P<name2>[A-Z][a-zÀ-ÿ]+(?:\s+[A-Z]\.)?\s+[A-Z][a-zÀ-ÿ]+),\s+"
    r"(?P<suffix_role>Chair(?:man|person)?|Vice\s+Chair|President|Governor)"
    r")",
)

_SPEAKER_INSTITUTION_MAP: dict[str, str] = {
    "powell": "FOMC",
    "williams": "FOMC",
    "jefferson": "FOMC",
    "waller": "FOMC",
    "bowman": "FOMC",
    "yellen": "FOMC",
    "lagarde": "ECB",
    "guindos": "ECB",
    "lane": "ECB",
    "schnabel": "ECB",
    "schlegel": "SNB",
    "jordan": "SNB",
    "maechler": "SNB",
    "zurbrügg": "SNB",
    "bailey": "BOE",
    "pill": "BOE",
    "ramsden": "BOE",
    "ueda": "BOJ",
    "kuroda": "BOJ",
    "suzuki": "BOJ",
    "macklem": "BOC",
    "bullock": "RBA",
    "lowe": "RBA",
    "orr": "RBNZ",
    "thedéen": "RIKSBANK",
    "thedeen": "RIKSBANK",
}

# Build complete 23-pair & currency lookup tables from `fxradar.universes`.
ALL_COVERED_PAIRS: tuple[str, ...] = tuple(
    dict.fromkeys(pair for u in universes.UNIVERSES.values() for pair in u.pairs)
)

_PAIR_PATTERNS: list[tuple[str, re.Pattern[str]]] = []
for _pair in ALL_COVERED_PAIRS:
    _clean = _pair.replace("-", "")
    if len(_clean) == 6 and "-" not in _pair:
        _b, _q = _clean[:3], _clean[3:]
        _pat = re.compile(rf"\b{_b}\s*[/\-]?\s*{_q}\b", re.IGNORECASE)
    else:
        _asset, _quote = _pair.split("-", 1)
        _pat = re.compile(rf"\b{_asset}\s*[/\-]\s*{_quote}\b", re.IGNORECASE)
    _PAIR_PATTERNS.append((_pair, _pat))

_CURRENCY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "USD": ("u.s. dollar", "us dollar", "federal funds", "dollar"),
    "EUR": ("euro area", "eurozone", "euro"),
    "CHF": ("swiss franc", "franc"),
    "GBP": ("pound sterling", "sterling", "bank rate"),
    "JPY": ("japanese yen", "yen"),
    "CAD": ("canadian dollar", "loonie"),
    "AUD": ("australian dollar",),
    "NZD": ("new zealand dollar",),
    "SEK": ("swedish krona", "krona"),
    "MXN": ("mexican peso",),
    "BRL": ("brazilian real",),
    "ZAR": ("south african rand",),
    "PLN": ("polish zloty", "zloty"),
    "RUB": ("russian ruble", "ruble"),
    "BTC": ("bitcoin",),
    "ETH": ("ether", "ethereum"),
}

_CURRENCY_TO_PAIRS: dict[str, tuple[str, ...]] = {}
for _ccy in _CURRENCY_SYNONYMS:
    _CURRENCY_TO_PAIRS[_ccy] = tuple(p for p in ALL_COVERED_PAIRS if _ccy in p)


def _parse_rate_token(raw: str) -> float:
    """Parse `'1.75'`, `'−0.25'`, or `'1‑3/4'` into a float (`1.75`, `-0.25`, `1.75`)."""
    norm = raw.strip()
    for ch in _DASH_CHARS:
        norm = norm.replace(ch, "-")
    norm = re.sub(r"\s+", "", norm)
    sign = -1.0 if norm.startswith("-") else 1.0
    body = norm[1:] if norm.startswith("-") else norm
    if "/" in body and "-" in body:
        whole_str, frac_str = body.split("-", 1)
        num_s, den_s = frac_str.split("/", 1)
        return sign * (float(whole_str) + float(num_s) / float(den_s))
    return sign * float(body)


def _count_fomc_names(clause: str) -> int:
    """Count semicolon- or 'and'-separated voter names in an FOMC roll-call sentence."""
    if ";" in clause:
        parts = [p.strip() for p in clause.split(";") if p.strip()]
        return len(parts)
    # Single or two-person dissent clause (`Esther L. George, who preferred...` or `A and B, who...`)
    head = re.split(r",\s*who\b", clause, maxsplit=1, flags=re.IGNORECASE)[0]
    parts = [p.strip() for p in re.split(r"\band\b|,", head) if p.strip()]
    # Filter out role titles like `Chair` or `Vice Chair`
    roles = {"chair", "vice chair", "president"}
    names = [p for p in parts if p.lower() not in roles]
    return max(1, len(names)) if clause.strip() else 0


def extract_facts(
    doc: DocumentRecord | Mapping[str, object],
    *,
    sections: list[SemanticSection] | None = None,
) -> list[ExtractedFact]:
    """Extract deterministic policy facts (`FACT_TYPES`) with exact character offsets."""
    record = doc if isinstance(doc, DocumentRecord) else DocumentRecord.from_dict(doc)
    secs = sections if sections is not None else segment_document(record)

    def _section_at(offset: int) -> str:
        for sec in secs:
            if sec.char_start <= offset < sec.char_end:
                return sec.section_type
        return secs[-1].section_type if secs else "decision"

    facts: list[ExtractedFact] = []
    text = record.text

    # 1. Policy rate target ranges (FOMC `1-1/2 to 1-3/4 percent`)
    for m in _RATE_RANGE_RE.finditer(text):
        lo = _parse_rate_token(m.group(1))
        hi = _parse_rate_token(m.group(2))
        mid = round((lo + hi) / 2.0, 4)
        facts.append(
            ExtractedFact(
                fact_type="rate_level",
                value=mid,
                unit="percent",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=(("range_low", lo), ("range_high", hi)),
            )
        )

    # 2. ECB triple facility rates (`0.50%, 0.75% and 0.00%`)
    for m in _ECB_TRIPLE_RATE_RE.finditer(text):
        mro = _parse_rate_token(m.group(1))
        mlf = _parse_rate_token(m.group(2))
        dfr = _parse_rate_token(m.group(3))
        facts.append(
            ExtractedFact(
                fact_type="rate_level",
                value=dfr,
                unit="percent",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=(("mro", mro), ("mlf", mlf), ("deposit_facility", dfr)),
            )
        )

    # 3. Single policy rate mentions (`to -0.25%`, `to 1.75%`, `at 5.25%`)
    for m in _SINGLE_POLICY_RATE_RE.finditer(text):
        val = _parse_rate_token(m.group(1))
        facts.append(
            ExtractedFact(
                fact_type="rate_level",
                value=val,
                unit="percent",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
            )
        )

    # 4. Signed basis-point moves (`by 50 basis points`, `by 0.5 percentage points`, `by half a pp`)
    _word_bps = {
        "half a": 50,
        "a quarter of a": 25,
        "one-quarter": 25,
        "three-quarters of a": 75,
        "three quarters of a": 75,
    }
    for m in _BPS_MOVE_RE.finditer(text):
        verb = m.group("verb").lower()
        sign = -1 if verb.startswith(("lower", "reduc", "cut")) else 1
        if m.group("bps"):
            mag = int(m.group("bps"))
        elif m.group("pp"):
            mag = int(round(float(m.group("pp")) * 100))
        else:
            wf = re.sub(r"\s+", " ", m.group("word_frac").lower())
            mag = _word_bps.get(wf, 25)
        signed_bps = sign * mag
        facts.append(
            ExtractedFact(
                fact_type="rate_move_bps",
                value=signed_bps,
                unit="bps",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=(("direction_verb", verb), ("magnitude_bps", mag)),
            )
        )

    # 5. Vote splits: explicit `8-1` / `unanimously` + FOMC roll-call tallies
    for m in _NUMERIC_VOTE_RE.finditer(text):
        if m.group("unan"):
            split_str = "unanimous"
            attrs: tuple[tuple[str, str | float | int], ...] = (("unanimous", 1),)
        else:
            n_for = int(m.group("maj"))
            n_against = int(m.group("min"))
            split_str = f"{n_for}-{n_against}"
            attrs = (("votes_for", n_for), ("votes_against", n_against))
        facts.append(
            ExtractedFact(
                fact_type="vote_split",
                value=split_str,
                unit="votes",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=attrs,
            )
        )

    m_for = _FOMC_FOR_RE.search(text)
    if m_for:
        n_for = _count_fomc_names(m_for.group("for_list"))
        m_against = _FOMC_AGAINST_RE.search(text[m_for.end() :])
        if m_against:
            n_against = _count_fomc_names(m_against.group("against_list"))
            end_pos = m_for.end() + m_against.end()
        else:
            n_against = 0
            end_pos = m_for.end()
        facts.append(
            ExtractedFact(
                fact_type="vote_split",
                value=f"{n_for}-{n_against}",
                unit="votes",
                raw_span=text[m_for.start() : end_pos],
                section_type=_section_at(m_for.start()),
                char_start=m_for.start(),
                char_end=end_pos,
                attributes=(("votes_for", n_for), ("votes_against", n_against)),
            )
        )

    # 6. Explicit 23-pair mentions & currency mentions
    seen_pairs: set[str] = set()
    for pair_code, pat in _PAIR_PATTERNS:
        m = pat.search(text)
        if m and pair_code not in seen_pairs:
            seen_pairs.add(pair_code)
            facts.append(
                ExtractedFact(
                    fact_type="pair_mention",
                    value=pair_code,
                    unit="pair",
                    raw_span=text[m.start() : m.end()],
                    section_type=_section_at(m.start()),
                    char_start=m.start(),
                    char_end=m.end(),
                )
            )

    seen_ccy: set[str] = set()
    for ccy, terms in _CURRENCY_SYNONYMS.items():
        # Match ISO code case-sensitively (`CHF`, `EUR`, `USD`) or lowercase phrase synonyms.
        iso_m = re.search(rf"\b{ccy}\b", text)
        syn_m = None
        if iso_m is None:
            for term in terms:
                syn_m = re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE)
                if syn_m is not None:
                    break
        hit = iso_m or syn_m
        if hit is not None and ccy not in seen_ccy:
            seen_ccy.add(ccy)
            related = ",".join(_CURRENCY_TO_PAIRS.get(ccy, ()))
            facts.append(
                ExtractedFact(
                    fact_type="currency_mention",
                    value=ccy,
                    unit="currency",
                    raw_span=text[hit.start() : hit.end()],
                    section_type=_section_at(hit.start()),
                    char_start=hit.start(),
                    char_end=hit.end(),
                    attributes=(("related_pairs", related),),
                )
            )

    # 7. Policy & forecast horizons (`over the medium term`, `2022 Q4`, `upcoming meetings`)
    seen_horizons: set[str] = set()
    for m in _HORIZON_RE.finditer(text):
        span = text[m.start() : m.end()]
        norm_h = span.lower()
        if norm_h in seen_horizons:
            continue
        seen_horizons.add(norm_h)
        facts.append(
            ExtractedFact(
                fact_type="policy_horizon",
                value=norm_h,
                unit="horizon",
                raw_span=span,
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
            )
        )

    # 8. Macro statistical indicator prints (`CPI`, `HICP`, `PCE`, `GDP`, `unemployment`, `PMI`)
    for m in _MACRO_INDICATOR_RE.finditer(text):
        ind_raw = re.sub(r"\s+", " ", m.group("ind").strip().lower())
        val_raw = m.group("val").replace(",", "").replace("−", "-")
        unit_raw = (m.group("unit") or "").strip().lower()
        is_pmi_or_payroll = "pmi" in ind_raw or "payroll" in ind_raw
        # Require explicit `%`/`percent` unless the indicator is an index (`PMI`) or `payrolls`
        if not unit_raw and not is_pmi_or_payroll:
            continue
        num_val = float(val_raw)
        if unit_raw in {"k", "thousand"}:
            unit_norm = "thousands"
        elif "pmi" in ind_raw and not unit_raw:
            unit_norm = "index"
        elif "payroll" in ind_raw and not unit_raw:
            unit_norm = "count"
        else:
            unit_norm = "percent"

        if "hicp" in ind_raw:
            canon_ind = "hicp"
        elif "cpi" in ind_raw:
            canon_ind = "cpi"
        elif "pce" in ind_raw:
            canon_ind = "pce"
        elif "gdp" in ind_raw:
            canon_ind = "gdp"
        elif "unemployment" in ind_raw or "jobless" in ind_raw:
            canon_ind = "unemployment"
        elif "pmi" in ind_raw:
            canon_ind = "pmi"
        elif "payroll" in ind_raw:
            canon_ind = "payrolls"
        else:
            canon_ind = "inflation"

        facts.append(
            ExtractedFact(
                fact_type="macro_indicator",
                value=num_val,
                unit=unit_norm,
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=(("indicator", canon_ind), ("label", ind_raw)),
            )
        )

    # 9. Foreign-exchange market intervention & minimum exchange rate commitments
    for m in _FX_INTERVENTION_RE.finditer(text):
        span = text[m.start() : m.end()]
        low_span = span.lower()
        if "willing" in low_span:
            mode = "preparedness"
        elif "minimum exchange rate" in low_span:
            mode = "exchange_rate_floor"
        else:
            mode = "active_or_explicit"
        facts.append(
            ExtractedFact(
                fact_type="fx_intervention",
                value=mode,
                unit="fx_policy",
                raw_span=span,
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
            )
        )

    # 10. Speaker attributions (`Chair Powell`, `President Lagarde`, `Governor Ueda`, etc.)
    seen_speakers: set[str] = set()
    _non_name_tokens = {
        "the",
        "of",
        "in",
        "at",
        "for",
        "and",
        "on",
        "to",
        "ecb",
        "snb",
        "boe",
        "fed",
    }
    for m in _SPEAKER_RE.finditer(text):
        raw_name = (m.group("name1") or m.group("name2") or "").strip()
        raw_role = (m.group("prefix_role") or m.group("suffix_role") or "").strip()
        if not raw_name or raw_name.split()[0].lower() in _non_name_tokens:
            continue
        norm_speaker = re.sub(r"\s+", " ", raw_name)
        surname = norm_speaker.split()[-1].lower().rstrip(".")
        if surname in _non_name_tokens:
            continue
        dedup_k = surname
        if dedup_k in seen_speakers:
            continue
        seen_speakers.add(dedup_k)

        role_parts = raw_role.split()
        role_prefix_inst = role_parts[0].upper() if role_parts else ""
        mapped_inst = _SPEAKER_INSTITUTION_MAP.get(surname, "")
        if not mapped_inst and role_prefix_inst in {
            "FED",
            "FOMC",
            "ECB",
            "SNB",
            "BOE",
            "BOJ",
            "BOC",
            "RBA",
            "RBNZ",
            "RIKSBANK",
        }:
            mapped_inst = "FOMC" if role_prefix_inst == "FED" else role_prefix_inst
        if not mapped_inst:
            mapped_inst = record.institution

        facts.append(
            ExtractedFact(
                fact_type="speaker_attribution",
                value=norm_speaker,
                unit="speaker",
                raw_span=text[m.start() : m.end()],
                section_type=_section_at(m.start()),
                char_start=m.start(),
                char_end=m.end(),
                attributes=(
                    ("role", re.sub(r"\s+", " ", raw_role)),
                    ("institution", mapped_inst),
                ),
            )
        )

    assert all(f.fact_type in FACT_TYPES for f in facts)
    facts.sort(key=lambda f: (f.char_start, f.fact_type))
    return facts
