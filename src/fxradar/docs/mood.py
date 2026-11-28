"""Causal, negation-aware document mood scoring & point-in-time market mood panel (`mood.py`).

Constitutional guarantees:
1. Sacred lexicon files (`data/lexicon/*`) are READ-ONLY and SHA-256 verified on load via
   `cb_lexicon.load_lexicon(verify=True)`. Extended financial-stability stress and forward-guidance
   phrases live here in Python as explicit, memoryless causal tuples.
2. Negation-aware scoring inspects a 3-token window immediately preceding every hawkish or dovish
   match (`not`, `no`, `unlikely`, `without`, `refrain from`, `pause`, `hold`, etc.), flipping
   single-negated hits while preserving double-negated clauses (`cannot rule out`).
3. Daily panel generation (`build_market_mood_panel`) is strictly point-in-time under the
   17:00 America/New_York FX close rule (`effective_date <= t`) with zero sample-wide scaling,
   making every row bit-for-bit invariant under future truncation.
4. Evaluation (`evaluate_mood_vs_regimes`) measures strictly non-directional volatility and
   `chop`/`crisis` regime transitions — never price direction.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from fxradar import cb_lexicon
from fxradar.docs.schema import (
    DocMoodReading,
    DocumentRecord,
    MarketMoodComposite,
    effective_date,
)
from fxradar.docs.sources import CENTRAL_BANKS
from fxradar.docs.understand import segment_document

SCORER_VERSION = "doc_mood_v1"
EPS = 1e-9
K_SURPRISE_DEFAULT = 4
HALF_LIFE_DAYS_DEFAULT = 14.0
ACTIVE_BANK_MAX_AGE_DAYS = 185.0

# Discourse section weights: actual rate decisions and forward guidance dominate mood;
# minority dissents carry lower weight; administrative boilerplate carries zero weight.
SECTION_WEIGHTS: dict[str, float] = {
    "decision": 1.50,
    "forward_guidance": 1.35,
    "inflation": 1.15,
    "growth_labor": 1.00,
    "financial_stability": 1.00,
    "dissent_vote": 0.60,
    "boilerplate": 0.00,
}

# Negation triggers checked within 3 tokens before any hawkish/dovish phrase match.
SINGLE_TOKEN_NEGATIONS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "neither",
        "nor",
        "cannot",
        "unlikely",
        "without",
        "pause",
        "paused",
        "pausing",
        "hold",
        "holding",
        "held",
    }
)

_CONTRACTION_STEMS: frozenset[str] = frozenset(
    {
        "don",
        "doesn",
        "didn",
        "won",
        "wouldn",
        "shouldn",
        "couldn",
        "isn",
        "aren",
        "wasn",
        "weren",
        "hasn",
        "haven",
        "hadn",
        "can",
    }
)

MULTI_TOKEN_NEGATIONS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("refrain", "from"),
        ("refrained", "from"),
        ("refraining", "from"),
        ("rule", "out"),
        ("ruled", "out"),
        ("ruling", "out"),
    }
)

# Extended causal phrases in Python (never modifying `data/lexicon/*`; zero price-direction words).
STRESS_PHRASES: frozenset[tuple[str, ...]] = frozenset(
    tuple(cb_lexicon.tokenize(p))
    for p in (
        "disorderly market",
        "disorderly market dynamics",
        "market dysfunction",
        "liquidity strain",
        "liquidity strains",
        "liquidity stress",
        "funding strain",
        "funding stress",
        "bank funding",
        "credit crunch",
        "systemic risk",
        "systemic stress",
        "contagion",
        "fragmentation",
        "transmission protection",
        "emergency liquidity",
        "acute stress",
        "severe disruption",
        "financial stress",
        "market turmoil",
        "turmoil",
        "dislocation",
        "impairment",
    )
)

GUIDANCE_HAWK_PHRASES: frozenset[tuple[str, ...]] = frozenset(
    tuple(cb_lexicon.tokenize(p))
    for p in (
        "restrictive stance",
        "sufficiently restrictive",
        "tightening bias",
        "further firming",
        "additional policy firming",
        "keep policy restrictive",
        "sustained restrictive",
        "act forcefully",
        "premature to loosen",
        "vigilant to inflation",
        "further normalisation",
        "further normalization",
        "ongoing increases",
    )
)

GUIDANCE_DOVE_PHRASES: frozenset[tuple[str, ...]] = frozenset(
    tuple(cb_lexicon.tokenize(p))
    for p in (
        "accommodative stance",
        "easing bias",
        "ample accommodation",
        "ample liquidity",
        "policy patience",
        "prepared to ease",
        "stand ready to ease",
        "less restrictive",
        "dial back restraint",
        "recalibrate policy",
        "supportive stance",
    )
)

_SENTENCE_SPLIT_RE = re.compile(r"[.!?;]+|\n+")

PANEL_BANK_SUFFIXES: tuple[str, ...] = (
    "tone",
    "surprise",
    "uncertainty",
    "stress",
    "days_since",
)

PANEL_COLUMNS: list[str] = (
    ["date"]
    + [f"mood_{b.lower()}_{s}" for b in CENTRAL_BANKS for s in PANEL_BANK_SUFFIXES]
    + [
        "active_banks",
        "aggregate_tone",
        "mean_abs_surprise",
        "policy_dispersion",
        "uncertainty_pulse",
        "mood_index",
        "regime_shift_pressure",
    ]
)


def _max_phrase_len(phrases: frozenset[tuple[str, ...]]) -> int:
    return max((len(p) for p in phrases), default=1)


def _count_negations_in_window(tokens: list[str], hit_idx: int, window: int = 3) -> int:
    """Count distinct negation cues whose final token lands in `[hit_idx - window, hit_idx - 1]`."""
    if hit_idx <= 0:
        return 0
    win_start = max(0, hit_idx - window)
    consumed: set[int] = set()
    cues = 0

    # 1. Check 2-token negation cues (`refrain from`, `ruled out`) ending inside `[win_start, hit_idx)`.
    for end_pos in range(win_start, hit_idx):
        start_pos = end_pos - 1
        if start_pos >= 0 and (tokens[start_pos], tokens[end_pos]) in MULTI_TOKEN_NEGATIONS:
            cues += 1
            consumed.update({start_pos, end_pos})
            # Check auxiliary negator (`cannot be ruled out`, `not ruled out`) up to 3 tokens prior.
            aux_lo = max(0, start_pos - 3)
            for aux_pos in range(aux_lo, start_pos):
                if aux_pos in consumed:
                    continue
                atok = tokens[aux_pos]
                if atok == "t" and aux_pos > 0 and tokens[aux_pos - 1] in _CONTRACTION_STEMS:
                    cues += 1
                    consumed.update({aux_pos - 1, aux_pos})
                elif atok in {"not", "no", "never", "cannot"}:
                    cues += 1
                    consumed.add(aux_pos)

    # 2. Check contraction `...n't` (`don` + `t`) and single-token cues (`not`, `no`, `unlikely`, ...).
    for pos in range(win_start, hit_idx):
        if pos in consumed:
            continue
        tok = tokens[pos]
        if tok == "t" and pos > 0 and tokens[pos - 1] in _CONTRACTION_STEMS:
            cues += 1
            consumed.update({pos - 1, pos})
        elif tok in SINGLE_TOKEN_NEGATIONS:
            cues += 1
            consumed.add(pos)

    return cues


def _scan_polarity_with_negation(
    text: str,
    hawk_terms: frozenset[tuple[str, ...]],
    dove_terms: frozenset[tuple[str, ...]],
    *,
    negation_window: int = 3,
    flip_weight: float = 1.0,
) -> tuple[int, float, float, int, int]:
    """Scan sentences greedily for hawkish/dovish terms with 3-token negation polarity flipping.

    Returns `(n_tokens, eff_hawk, eff_dove, negated_hawk_hits, negated_dove_hits)`.
    """
    max_len = max(_max_phrase_len(hawk_terms), _max_phrase_len(dove_terms), 3)
    total_tokens = 0
    eff_hawk = 0.0
    eff_dove = 0.0
    neg_hawk = 0
    neg_dove = 0

    for sent in _SENTENCE_SPLIT_RE.split(text):
        tokens = cb_lexicon.tokenize(sent)
        n = len(tokens)
        if n == 0:
            continue
        total_tokens += n
        i = 0
        while i < n:
            matched_len = 0
            polarity = 0  # +1 hawk, -1 dove
            for k in range(min(max_len, n - i), 0, -1):
                cand = tuple(tokens[i : i + k])
                if cand in hawk_terms:
                    matched_len = k
                    polarity = 1
                    break
                if cand in dove_terms:
                    matched_len = k
                    polarity = -1
                    break
            if matched_len == 0:
                i += 1
                continue

            neg_count = _count_negations_in_window(tokens, i, window=negation_window)
            is_negated = (neg_count % 2) == 1
            if polarity == 1:
                if is_negated:
                    neg_hawk += 1
                    eff_dove += flip_weight
                else:
                    eff_hawk += 1.0
            else:
                if is_negated:
                    neg_dove += 1
                    eff_hawk += flip_weight
                else:
                    eff_dove += 1.0
            i += matched_len

    return total_tokens, eff_hawk, eff_dove, neg_hawk, neg_dove


def _count_phrase_hits(tokens: list[str], phrases: frozenset[tuple[str, ...]]) -> int:
    """Greedy longest-phrase match count on an already-tokenized sequence."""
    if not tokens or not phrases:
        return 0
    max_k = _max_phrase_len(phrases)
    n = len(tokens)
    i = 0
    hits = 0
    while i < n:
        matched = 0
        for k in range(min(max_k, n - i), 0, -1):
            if tuple(tokens[i : i + k]) in phrases:
                matched = k
                break
        if matched:
            hits += 1
            i += matched
        else:
            i += 1
    return hits


class DocMoodScorer:
    """Memoryless, negation-aware, section-weighted central-bank & macro communication scorer."""

    def __init__(
        self,
        *,
        lexicon: dict[str, frozenset[tuple[str, ...]]] | None = None,
        section_weights: Mapping[str, float] | None = None,
        negation_window: int = 3,
        negation_flip_weight: float = 1.0,
    ) -> None:
        self.lexicon = lexicon if lexicon is not None else cb_lexicon.load_lexicon(verify=True)
        self.section_weights = dict(SECTION_WEIGHTS)
        if section_weights:
            self.section_weights.update(section_weights)
        self.negation_window = negation_window
        self.negation_flip_weight = negation_flip_weight
        self._hawk_all = frozenset(self.lexicon["hawkish"] | GUIDANCE_HAWK_PHRASES)
        self._dove_all = frozenset(self.lexicon["dovish"] | GUIDANCE_DOVE_PHRASES)
        self._uncert = self.lexicon["uncertainty"]

    def score_text(self, text: str) -> dict[str, float | int]:
        """Score raw plain text without discourse metadata (single-section negation-aware scan)."""
        n_tok, eff_h, eff_d, neg_h, neg_d = _scan_polarity_with_negation(
            text,
            self._hawk_all,
            self._dove_all,
            negation_window=self.negation_window,
            flip_weight=self.negation_flip_weight,
        )
        all_tokens = cb_lexicon.tokenize(text)
        n_unc = cb_lexicon.count_hits(all_tokens, self._uncert)
        n_stress = _count_phrase_hits(all_tokens, STRESS_PHRASES)
        hawk_d = eff_h / n_tok if n_tok else 0.0
        dove_d = eff_d / n_tok if n_tok else 0.0
        tone = (hawk_d - dove_d) / (hawk_d + dove_d + EPS) if (eff_h + eff_d) > 0 else 0.0
        return {
            "n_tokens": n_tok,
            "eff_hawk": eff_h,
            "eff_dove": eff_d,
            "negated_hawk_count": neg_h,
            "negated_dove_count": neg_d,
            "hawk_density": hawk_d,
            "dove_density": dove_d,
            "tone": float(np.clip(tone, -1.0, 1.0)),
            "uncertainty": n_unc / n_tok if n_tok else 0.0,
            "stress_score": min(1.0, (n_stress / max(1, n_tok)) * 25.0),
        }

    def score_document(
        self,
        doc: DocumentRecord | Mapping[str, Any],
        *,
        sections: list[Any] | None = None,
    ) -> DocMoodReading:
        """Compute full section-weighted, negation-aware `DocMoodReading` for one document."""
        record = doc if isinstance(doc, DocumentRecord) else DocumentRecord.from_dict(doc)
        raw_lex = cb_lexicon.score_text(record.text, self.lexicon)
        secs = sections if sections is not None else segment_document(record)

        weighted_tokens = 0.0
        weighted_hawk = 0.0
        weighted_dove = 0.0
        weighted_uncert = 0.0
        weighted_stress = 0.0
        total_tokens = 0
        total_neg_hawk = 0
        total_neg_dove = 0

        sec_hawk_acc: dict[str, float] = {}
        sec_dove_acc: dict[str, float] = {}
        sec_tok_acc: dict[str, int] = {}

        guidance_hawk = 0.0
        guidance_dove = 0.0

        for sec in secs:
            w = self.section_weights.get(sec.section_type, 1.0)
            n_tok, eff_h, eff_d, neg_h, neg_d = _scan_polarity_with_negation(
                sec.text,
                self._hawk_all,
                self._dove_all,
                negation_window=self.negation_window,
                flip_weight=self.negation_flip_weight,
            )
            sec_tokens = cb_lexicon.tokenize(sec.text)
            n_unc = cb_lexicon.count_hits(sec_tokens, self._uncert)
            n_stress = _count_phrase_hits(sec_tokens, STRESS_PHRASES)

            if sec.section_type != "boilerplate":
                total_tokens += n_tok
                total_neg_hawk += neg_h
                total_neg_dove += neg_d

            if w > 0.0 and n_tok > 0:
                weighted_tokens += w * n_tok
                weighted_hawk += w * eff_h
                weighted_dove += w * eff_d
                weighted_uncert += w * n_unc
                weighted_stress += w * n_stress
                sec_hawk_acc[sec.section_type] = sec_hawk_acc.get(sec.section_type, 0.0) + eff_h
                sec_dove_acc[sec.section_type] = sec_dove_acc.get(sec.section_type, 0.0) + eff_d
                sec_tok_acc[sec.section_type] = sec_tok_acc.get(sec.section_type, 0) + n_tok

            if sec.section_type in {"forward_guidance", "decision"}:
                g_weight = 1.0 if sec.section_type == "forward_guidance" else 0.5
                guidance_hawk += g_weight * eff_h
                guidance_dove += g_weight * eff_d

        if weighted_tokens > 0.0:
            hawk_density = weighted_hawk / weighted_tokens
            dove_density = weighted_dove / weighted_tokens
            tone = (
                (hawk_density - dove_density) / (hawk_density + dove_density + EPS)
                if (weighted_hawk + weighted_dove) > 0.0
                else 0.0
            )
            uncertainty = weighted_uncert / weighted_tokens
            stress_raw = (weighted_stress / weighted_tokens) * 25.0
            stress_score = float(min(1.0, stress_raw))
        else:
            hawk_density = 0.0
            dove_density = 0.0
            tone = 0.0
            uncertainty = 0.0
            stress_score = 0.0

        guidance_tilt = (
            (guidance_hawk - guidance_dove) / (guidance_hawk + guidance_dove + EPS)
            if (guidance_hawk + guidance_dove) > 0.0
            else float(tone)
        )

        section_tones_list: list[tuple[str, float]] = []
        for s_type, s_toks in sorted(sec_tok_acc.items()):
            if s_toks <= 0:
                continue
            sh = sec_hawk_acc.get(s_type, 0.0)
            sd = sec_dove_acc.get(s_type, 0.0)
            st = (sh - sd) / (sh + sd + EPS) if (sh + sd) > 0.0 else 0.0
            section_tones_list.append((s_type, round(float(np.clip(st, -1.0, 1.0)), 6)))

        clipped_tone = float(np.clip(tone, -1.0, 1.0))
        if clipped_tone >= 0.10:
            stance = "hawkish"
        elif clipped_tone <= -0.10:
            stance = "dovish"
        else:
            stance = "neutral"

        return DocMoodReading(
            doc_id=record.doc_id,
            institution=record.institution,
            published_at=record.published_at,
            effective_date=record.effective_date_str,
            doc_sha256=record.sha256,
            tone=clipped_tone,
            raw_lexicon_tone=float(raw_lex["tone"]),
            uncertainty=float(uncertainty),
            stress_score=stress_score,
            guidance_tilt=float(np.clip(guidance_tilt, -1.0, 1.0)),
            hawk_density=float(hawk_density),
            dove_density=float(dove_density),
            n_tokens=int(total_tokens or raw_lex["n_tokens"]),
            n_hawk_effective=float(weighted_hawk),
            n_dove_effective=float(weighted_dove),
            negated_hawk_count=int(total_neg_hawk),
            negated_dove_count=int(total_neg_dove),
            section_tones=tuple(section_tones_list),
            stance_label=stance,
            scorer_version=SCORER_VERSION,
        )

    def score_documents(
        self, docs: Iterable[DocumentRecord | Mapping[str, Any]]
    ) -> list[DocMoodReading]:
        """Score a collection of documents deterministically sorted by `(published_at, institution)`."""
        records = [
            d if isinstance(d, DocumentRecord) else DocumentRecord.from_dict(d) for d in docs
        ]
        records.sort(key=lambda r: (r.published_at, r.institution, r.doc_id))
        return [self.score_document(r) for r in records]


# --------------------------------------------------------------------------------------
# Daily Point-in-Time Market Mood Panel (bit-for-bit truncation invariant)
# --------------------------------------------------------------------------------------
def build_market_mood_panel(
    docs: Iterable[DocumentRecord | Mapping[str, Any]],
    dates: Iterable[Any],
    *,
    k_surprise: int = K_SURPRISE_DEFAULT,
    half_life_days: float = HALF_LIFE_DAYS_DEFAULT,
    scorer: DocMoodScorer | None = None,
) -> pd.DataFrame:
    """Build daily point-in-time communication mood features aligned to `17:00 America/New_York`.

    Every output column at date `t` depends exclusively on documents with `effective_date <= t`
    and uses fixed memoryless formulas (no full-sample mean/std scaling), guaranteeing exact
    IEEE-754 bit-for-bit truncation invariance.
    """
    if k_surprise < 1:
        raise ValueError(f"k_surprise must be >= 1, got {k_surprise}")
    if half_life_days <= 0.0:
        raise ValueError(f"half_life_days must be > 0, got {half_life_days}")

    days = pd.DatetimeIndex(sorted(set(pd.to_datetime(list(dates)).normalize())))
    base = pd.DataFrame({"date": days})
    if len(days) == 0:
        empty = pd.DataFrame(columns=PANEL_COLUMNS)
        empty["date"] = pd.to_datetime(empty["date"])
        return empty

    records = [d if isinstance(d, DocumentRecord) else DocumentRecord.from_dict(d) for d in docs]
    if not records:
        for col in PANEL_COLUMNS[1:]:
            base[col] = 0 if col == "active_banks" else np.nan
        return base[PANEL_COLUMNS]

    engine = scorer or DocMoodScorer()
    readings = engine.score_documents(records)

    # Pair each reading with its exact effective_date Timestamp and local publication calendar date.
    events: list[tuple[pd.Timestamp, str, str, str, pd.Timestamp, DocMoodReading]] = []
    for rec, rdg in zip(
        sorted(records, key=lambda r: (r.published_at, r.institution, r.doc_id)),
        readings,
        strict=True,
    ):
        eff_ts = effective_date(rec.published_at)
        pub_cal_ts = pd.Timestamp(rec.pub_date)
        events.append((eff_ts, rec.published_at, rec.institution, rec.doc_id, pub_cal_ts, rdg))

    events.sort(key=lambda e: (e[0], e[1], e[2], e[3]))
    decay_lambda = math.log(2.0) / float(half_life_days)

    # 1. Per-central-bank point-in-time tone, causal K-statement surprise, uncertainty, stress, age
    for bank in CENTRAL_BANKS:
        prefix = f"mood_{bank.lower()}"
        bank_ev = [e for e in events if e[2] == bank]
        if not bank_ev:
            for suf in PANEL_BANK_SUFFIXES:
                base[f"{prefix}_{suf}"] = np.nan
            continue

        # Collapse same-effective-date releases keeping the latest timestamp, then compute
        # rolling K-statement causal surprise strictly from preceding statements.
        dedup_by_eff: list[tuple[pd.Timestamp, pd.Timestamp, DocMoodReading]] = []
        for eff_ts, _pub_iso, _inst, _did, pub_cal_ts, rdg in bank_ev:
            if dedup_by_eff and dedup_by_eff[-1][0] == eff_ts:
                dedup_by_eff[-1] = (eff_ts, pub_cal_ts, rdg)
            else:
                dedup_by_eff.append((eff_ts, pub_cal_ts, rdg))

        tones_seq = [item[2].tone for item in dedup_by_eff]
        surprises_seq: list[float] = []
        for idx, cur_tone in enumerate(tones_seq):
            if idx == 0:
                surprises_seq.append(float("nan"))
            else:
                prev_slice = tones_seq[max(0, idx - k_surprise) : idx]
                prev_mean = sum(prev_slice) / len(prev_slice)
                surprises_seq.append(float(cur_tone - prev_mean))

        right = pd.DataFrame(
            {
                "effective_date": [item[0] for item in dedup_by_eff],
                f"{prefix}_tone": [float(item[2].tone) for item in dedup_by_eff],
                f"{prefix}_surprise": surprises_seq,
                f"{prefix}_uncertainty": [float(item[2].uncertainty) for item in dedup_by_eff],
                f"{prefix}_stress": [float(item[2].stress_score) for item in dedup_by_eff],
                f"{prefix}_pub_date": [item[1] for item in dedup_by_eff],
            }
        )
        merged = pd.merge_asof(
            base[["date"]],
            right,
            left_on="date",
            right_on="effective_date",
            direction="backward",
        )
        merged[f"{prefix}_days_since"] = (
            merged["date"] - merged[f"{prefix}_pub_date"]
        ).dt.days.astype(float)
        for suf in PANEL_BANK_SUFFIXES:
            base[f"{prefix}_{suf}"] = merged[f"{prefix}_{suf}"].to_numpy(dtype=float)

    # 2. Cross-institution causal composites per trading date `t`
    n_days = len(days)
    active_counts = np.zeros(n_days, dtype=int)
    agg_tones = np.full(n_days, np.nan, dtype=float)
    mean_abs_surp = np.full(n_days, np.nan, dtype=float)
    dispersions = np.full(n_days, np.nan, dtype=float)
    pulses = np.full(n_days, np.nan, dtype=float)
    mood_indices = np.full(n_days, np.nan, dtype=float)
    pressures = np.full(n_days, np.nan, dtype=float)

    bank_tone_arrays = {
        b: base[f"mood_{b.lower()}_tone"].to_numpy(dtype=float) for b in CENTRAL_BANKS
    }
    bank_surp_arrays = {
        b: base[f"mood_{b.lower()}_surprise"].to_numpy(dtype=float) for b in CENTRAL_BANKS
    }
    bank_age_arrays = {
        b: base[f"mood_{b.lower()}_days_since"].to_numpy(dtype=float) for b in CENTRAL_BANKS
    }

    ev_eff_dates = [e[0] for e in events]
    ev_impulses = [float(e[5].uncertainty + 0.35 * e[5].stress_score) for e in events]
    ptr = 0
    n_events = len(events)

    for row_idx, day in enumerate(days):
        while ptr < n_events and ev_eff_dates[ptr] <= day:
            ptr += 1

        # Exponentially decayed Macro Uncertainty Pulse across all documents known by `day`
        if ptr > 0:
            pulse_acc = 0.0
            for j in range(ptr):
                age_days = float((day - ev_eff_dates[j]).days)
                pulse_acc += ev_impulses[j] * math.exp(-decay_lambda * age_days)
            pulses[row_idx] = pulse_acc

        active_tones: list[float] = []
        active_surp_abs: list[float] = []
        decayed_surprises: list[float] = []

        for bank in CENTRAL_BANKS:
            t_val = bank_tone_arrays[bank][row_idx]
            age_val = bank_age_arrays[bank][row_idx]
            if (
                not math.isnan(t_val)
                and not math.isnan(age_val)
                and age_val <= ACTIVE_BANK_MAX_AGE_DAYS
            ):
                active_tones.append(t_val)
                s_val = bank_surp_arrays[bank][row_idx]
                if not math.isnan(s_val):
                    abs_s = abs(s_val)
                    active_surp_abs.append(abs_s)
                    decayed_surprises.append(abs_s * math.exp(-decay_lambda * max(0.0, age_val)))

        n_act = len(active_tones)
        active_counts[row_idx] = n_act
        if n_act == 0 and ptr == 0:
            continue

        tone_mean = sum(active_tones) / n_act if n_act > 0 else 0.0
        if n_act >= 2:
            var = sum((x - tone_mean) ** 2 for x in active_tones) / n_act
            disp = math.sqrt(max(0.0, var))
        elif n_act == 1:
            disp = 0.0
        else:
            disp = 0.0

        surp_mean = sum(active_surp_abs) / len(active_surp_abs) if active_surp_abs else float("nan")
        surp_decayed = sum(decayed_surprises) / len(decayed_surprises) if decayed_surprises else 0.0
        pulse_val = 0.0 if math.isnan(pulses[row_idx]) else pulses[row_idx]

        # Document Mood Index in [0, 100]: 50 = neutral/calm communication baseline;
        # higher readings indicate firmer policy stance, modulated downward by acute uncertainty.
        raw_index = 50.0 + 38.0 * tone_mean - 12.0 * math.tanh(pulse_val / 0.06)
        mood_idx = min(100.0, max(0.0, raw_index))

        # Non-directional Regime-Shift Pressure in [0, 1]: purely symmetric in |surprise|,
        # cross-bank policy dispersion, and macro uncertainty pulse (never predicts price sign).
        pressure = (
            0.45 * math.tanh(surp_decayed / 0.35)
            + 0.30 * math.tanh(disp / 0.40)
            + 0.25 * math.tanh(pulse_val / 0.05)
        )
        pressure_clipped = min(1.0, max(0.0, pressure))

        agg_tones[row_idx] = tone_mean
        mean_abs_surp[row_idx] = surp_mean
        dispersions[row_idx] = disp
        mood_indices[row_idx] = mood_idx
        pressures[row_idx] = pressure_clipped

    base["active_banks"] = active_counts
    base["aggregate_tone"] = agg_tones
    base["mean_abs_surprise"] = mean_abs_surp
    base["policy_dispersion"] = dispersions
    base["uncertainty_pulse"] = pulses
    base["mood_index"] = mood_indices
    base["regime_shift_pressure"] = pressures
    return base[PANEL_COLUMNS]


def row_to_composite(row: Mapping[str, Any] | pd.Series) -> MarketMoodComposite:
    """Convert one row of `build_market_mood_panel` into a frozen `MarketMoodComposite`."""
    raw_date = row["date"]
    date_iso = (
        str(pd.Timestamp(raw_date).date()) if not isinstance(raw_date, str) else raw_date[:10]
    )
    tones: list[tuple[str, float]] = []
    surprises: list[tuple[str, float]] = []
    for bank in CENTRAL_BANKS:
        tv = float(row.get(f"mood_{bank.lower()}_tone", float("nan")))
        sv = float(row.get(f"mood_{bank.lower()}_surprise", float("nan")))
        if not math.isnan(tv):
            tones.append((bank, round(tv, 6)))
        if not math.isnan(sv):
            surprises.append((bank, round(sv, 6)))
    mas = float(row.get("mean_abs_surprise", 0.0))
    return MarketMoodComposite(
        date=date_iso,
        mood_index=float(row["mood_index"]),
        policy_dispersion=float(row["policy_dispersion"]),
        uncertainty_pulse=float(row["uncertainty_pulse"]),
        regime_shift_pressure=float(row["regime_shift_pressure"]),
        aggregate_tone=float(row["aggregate_tone"]),
        mean_abs_surprise=0.0 if math.isnan(mas) else mas,
        active_banks=int(row["active_banks"]),
        bank_tones=tuple(tones),
        bank_surprises=tuple(surprises),
    )


def latest_market_mood(panel: pd.DataFrame) -> MarketMoodComposite | None:
    """Extract the most recent populated `MarketMoodComposite` from a mood panel."""
    valid = panel.dropna(subset=["mood_index", "regime_shift_pressure"])
    if valid.empty:
        return None
    return row_to_composite(valid.sort_values("date").iloc[-1])


# --------------------------------------------------------------------------------------
# Strictly Non-Directional Causal Evaluation vs Regimes & Volatility
# --------------------------------------------------------------------------------------
def evaluate_mood_vs_regimes(
    panel: pd.DataFrame,
    regimes: pd.DataFrame,
    *,
    features: pd.DataFrame | None = None,
    horizon_days: int = 5,
) -> dict[str, Any]:
    """Evaluate day-`t` mood composites against forward `t+1..t+H` volatility & stress transitions.

    Strictly causal & non-directional:
    * Predictors at day `t`: `regime_shift_pressure`, `policy_dispersion`, `uncertainty_pulse`.
    * Targets over `t+1..t+horizon_days`:
      1. Transition into or occupancy of `chop` / `crisis` regimes (`forward_stress_transition`).
      2. Any regime flip `regime[t+h] != regime[t]` (`forward_regime_flip`).
      3. Forward realized return magnitude `mean(|ret_1d|)` or `vol_20` / stress probability
         (`forward_vol_metric`) — signed returns are NEVER used.
    """
    if horizon_days < 1:
        raise ValueError(f"horizon_days must be >= 1, got {horizon_days}")
    if panel.empty or regimes.empty:
        return {"horizon_days": horizon_days, "pairs": {}, "overall": {"n_obs": 0}}

    mood_df = panel.copy()
    mood_df["date"] = pd.to_datetime(mood_df["date"]).dt.normalize()
    mood_df = mood_df.dropna(subset=["regime_shift_pressure"]).sort_values("date")
    if mood_df.empty:
        return {"horizon_days": horizon_days, "pairs": {}, "overall": {"n_obs": 0}}

    reg_df = regimes.copy()
    reg_df["date"] = pd.to_datetime(reg_df["date"]).dt.normalize()
    if features is not None and not features.empty:
        feat_cols = [c for c in ("date", "pair", "ret_1d", "vol_20") if c in features.columns]
        if {"date", "pair"} <= set(feat_cols):
            f_sub = features[feat_cols].copy()
            f_sub["date"] = pd.to_datetime(f_sub["date"]).dt.normalize()
            overlap = [
                c for c in ("ret_1d", "vol_20") if c in f_sub.columns and c not in reg_df.columns
            ]
            if overlap:
                reg_df = reg_df.merge(
                    f_sub[["date", "pair", *overlap]], on=["date", "pair"], how="left"
                )

    per_pair: dict[str, dict[str, Any]] = {}
    pooled_rows: list[pd.DataFrame] = []

    for pair, grp in reg_df.groupby("pair"):
        g = grp.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
        n = len(g)
        if n <= horizon_days + 2:
            continue

        reg_arr = g["regime"].astype(str).to_numpy()
        has_ret = "ret_1d" in g.columns
        has_vol = "vol_20" in g.columns
        has_probs = {"p_chop", "p_crisis"} <= set(g.columns)

        abs_ret = g["ret_1d"].abs().to_numpy(dtype=float) if has_ret else None
        vol_arr = g["vol_20"].to_numpy(dtype=float) if has_vol else None
        stress_prob = (
            (g["p_chop"].to_numpy(dtype=float) + g["p_crisis"].to_numpy(dtype=float))
            if has_probs
            else None
        )

        fwd_stress_trans = np.full(n, np.nan, dtype=float)
        fwd_flip = np.full(n, np.nan, dtype=float)
        fwd_vol = np.full(n, np.nan, dtype=float)

        for i in range(n - horizon_days):
            future_regs = reg_arr[i + 1 : i + 1 + horizon_days]
            fwd_flip[i] = float(any(r != reg_arr[i] for r in future_regs))
            # Transition into chop/crisis or sustained chop/crisis stress state
            fwd_stress_trans[i] = float(any(r in {"chop", "crisis"} for r in future_regs))
            if abs_ret is not None:
                fwd_vol[i] = float(np.nanmean(abs_ret[i + 1 : i + 1 + horizon_days]))
            elif vol_arr is not None:
                fwd_vol[i] = float(np.nanmean(vol_arr[i + 1 : i + 1 + horizon_days]))
            elif stress_prob is not None:
                fwd_vol[i] = float(np.nanmean(stress_prob[i + 1 : i + 1 + horizon_days]))
            else:
                fwd_vol[i] = fwd_stress_trans[i]

        g_eval = pd.DataFrame(
            {
                "date": g["date"],
                "pair": str(pair),
                "fwd_stress_transition": fwd_stress_trans,
                "fwd_regime_flip": fwd_flip,
                "fwd_vol": fwd_vol,
            }
        ).dropna(subset=["fwd_stress_transition", "fwd_vol"])

        joined = g_eval.merge(
            mood_df[
                [
                    "date",
                    "regime_shift_pressure",
                    "policy_dispersion",
                    "uncertainty_pulse",
                    "mood_index",
                ]
            ],
            on="date",
            how="inner",
        )
        if len(joined) < 4:
            continue

        per_pair[str(pair)] = _summarize_alignment(joined)
        pooled_rows.append(joined)

    if not pooled_rows:
        return {"horizon_days": horizon_days, "pairs": per_pair, "overall": {"n_obs": 0}}

    pooled = pd.concat(pooled_rows, ignore_index=True)
    return {
        "horizon_days": horizon_days,
        "target_semantics": "non_directional_volatility_and_regime_transitions_only",
        "pairs": per_pair,
        "overall": _summarize_alignment(pooled),
    }


def _safe_spearman(x: pd.Series, y: pd.Series) -> float:
    """Pure NumPy/pandas Spearman rank correlation (avoids cold `scipy` import latency)."""
    if len(x) < 3:
        return 0.0
    rx = x.rank(method="average").to_numpy(dtype=float)
    ry = y.rank(method="average").to_numpy(dtype=float)
    sx = float(rx.std())
    sy = float(ry.std())
    if sx <= 1e-12 or sy <= 1e-12:
        return 0.0
    val = float(np.corrcoef(rx, ry)[0, 1])
    return 0.0 if math.isnan(val) else val


def _summarize_alignment(df: pd.DataFrame) -> dict[str, Any]:
    med = float(df["regime_shift_pressure"].median())
    hi = df[df["regime_shift_pressure"] > med]
    lo = df[df["regime_shift_pressure"] <= med]
    if hi.empty:
        hi = df.tail(max(1, len(df) // 2))
        lo = df.head(max(1, len(df) - len(hi)))

    stress_hi = float(hi["fwd_stress_transition"].mean())
    stress_lo = float(lo["fwd_stress_transition"].mean())
    flip_hi = float(hi["fwd_regime_flip"].mean())
    flip_lo = float(lo["fwd_regime_flip"].mean())
    vol_hi = float(hi["fwd_vol"].mean())
    vol_lo = float(lo["fwd_vol"].mean())

    return {
        "n_obs": int(len(df)),
        "median_pressure": round(med, 6),
        "stress_transition_rate_high": round(stress_hi, 6),
        "stress_transition_rate_low": round(stress_lo, 6),
        "stress_transition_lift": round(stress_hi / max(stress_lo, 1e-6), 6),
        "stress_transition_diff": round(stress_hi - stress_lo, 6),
        "regime_flip_rate_high": round(flip_hi, 6),
        "regime_flip_rate_low": round(flip_lo, 6),
        "forward_vol_high": round(vol_hi, 6),
        "forward_vol_low": round(vol_lo, 6),
        "forward_vol_lift": round(vol_hi / max(vol_lo, 1e-9), 6),
        "spearman_pressure_vs_vol": round(
            _safe_spearman(df["regime_shift_pressure"], df["fwd_vol"]), 6
        ),
        "spearman_pressure_vs_stress_transition": round(
            _safe_spearman(df["regime_shift_pressure"], df["fwd_stress_transition"]), 6
        ),
        "spearman_dispersion_vs_regime_flip": round(
            _safe_spearman(df["policy_dispersion"], df["fwd_regime_flip"]), 6
        ),
        "spearman_uncertainty_vs_vol": round(
            _safe_spearman(df["uncertainty_pulse"], df["fwd_vol"]), 6
        ),
    }
