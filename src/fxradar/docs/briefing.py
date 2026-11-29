"""Deterministic cross-institution communication mood briefing (`fxradar.docs.briefing`).

Produces an auditable, point-in-time executive briefing across central banks (`FOMC`, `ECB`, `SNB`,
`BOE`) and multilateral/macro publishers (`BIS`, `IMF`, `EUROSTAT`, `BLS`, `BEA`), combining:
1. Cross-institution policy stance comparison (`tone`, causal `surprise`, `stance_label`).
2. Cross-Bank Policy Dispersion alerts (`low` / `moderate` / `elevated` divergence).
3. Deterministically extracted policy rate levels, basis-point moves, and vote splits paired with
   exact verbatim passages and SHA-256 content receipts.
4. Constitutional speech & text verification: every generated summary sentence passes
   `fxradar.narrate.check_narration` (zero price-direction or trade-advice vocabulary).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd

from fxradar import config, narrate
from fxradar.docs.ingest import is_record_known_as_of, load_all_documents, parse_as_of_cutoff
from fxradar.docs.mood import DocMoodScorer, build_market_mood_panel, latest_market_mood
from fxradar.docs.schema import (
    DocumentRecord,
    MarketMoodComposite,
    build_provenance_record,
    effective_date,
    sha256_text,
)
from fxradar.docs.sources import CENTRAL_BANKS, INSTITUTIONS, normalize_institution
from fxradar.docs.understand import extract_facts, segment_document

DISPERSION_MODERATE_THRESHOLD = 0.20
DISPERSION_ELEVATED_THRESHOLD = 0.40


@dataclass(frozen=True)
class InstitutionBrief:
    """Latest causally known communication stance, extracted policy facts, and verbatim receipt."""

    institution: str
    institution_name: str
    doc_id: str
    doc_type: str
    published_at: str
    effective_date: str
    url: str
    domain: str
    sha256: str
    tone: float
    surprise: float | None
    uncertainty: float
    stress_score: float
    stance_label: str
    rate_level_pct: float | None
    rate_range_pct: tuple[float, float] | None
    rate_move_bps: int | None
    vote_split: str | None
    policy_horizons: tuple[str, ...]
    verbatim_quote: str
    quote_sha256: str
    summary_line: str
    artifact_path: str = "data/cb"
    retrieved_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "institution": self.institution,
            "institution_name": self.institution_name,
            "doc_id": self.doc_id,
            "doc_type": self.doc_type,
            "published_at": self.published_at,
            "effective_date": self.effective_date,
            "url": self.url,
            "domain": self.domain,
            "sha256": self.sha256,
            "tone": self.tone,
            "surprise": self.surprise,
            "uncertainty": self.uncertainty,
            "stress_score": self.stress_score,
            "stance_label": self.stance_label,
            "rate_level_pct": self.rate_level_pct,
            "rate_range_pct": list(self.rate_range_pct) if self.rate_range_pct else None,
            "rate_move_bps": self.rate_move_bps,
            "vote_split": self.vote_split,
            "policy_horizons": list(self.policy_horizons),
            "verbatim_quote": self.verbatim_quote,
            "quote_sha256": self.quote_sha256,
            "summary_line": self.summary_line,
            "artifact_path": self.artifact_path,
        }

    def to_provenance(self, *, as_of: str | None = None) -> dict[str, Any]:
        return build_provenance_record(
            kind="document_chunk",
            locator={
                "artifact": self.artifact_path,
                "doc_id": self.doc_id,
                "institution": self.institution,
                "url": self.url,
                "sha256": self.sha256,
                "passage_sha256": self.quote_sha256,
            },
            as_of=as_of or self.effective_date,
            retrieved_at=self.retrieved_at or self.published_at,
            source_tier="official_institution",
            display_label="official central bank statement",
        )


@dataclass(frozen=True)
class DispersionAlert:
    """Non-directional cross-bank policy divergence assessment."""

    level: str
    policy_dispersion: float
    tone_spread: float
    widest_pair: tuple[str, str] | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "policy_dispersion": self.policy_dispersion,
            "tone_spread": self.tone_spread,
            "widest_pair": list(self.widest_pair) if self.widest_pair else None,
            "message": self.message,
        }


@dataclass(frozen=True)
class MoodBriefing:
    """Point-in-time cross-institution communication mood briefing with verified narration."""

    as_of: str
    n_documents: int
    composite: MarketMoodComposite | None
    dispersion_alert: DispersionAlert
    institutions: tuple[InstitutionBrief, ...]
    summary_text: str
    disclaimer: str
    provenance: tuple[dict[str, Any], ...]

    def by_institution(self, code_or_alias: str) -> InstitutionBrief | None:
        norm = normalize_institution(code_or_alias)
        if norm is None:
            return None
        for item in self.institutions:
            if item.institution == norm:
                return item
        return None

    def compare_institutions(self, inst_a: str, inst_b: str) -> str:
        """Deterministic non-directional comparison between two institutions' latest communications."""
        ba = self.by_institution(inst_a)
        bb = self.by_institution(inst_b)
        if ba is None or bb is None:
            missing = [x for x, b in ((inst_a, ba), (inst_b, bb)) if b is None]
            msg = (
                f"No official communication record is available up to {self.as_of} for "
                f"{', '.join(missing)}."
            )
            return narrate.check_narration(msg)

        gap = abs(ba.tone - bb.tone)
        divergence_word = (
            "aligned"
            if gap < 0.20
            else ("moderately divergent" if gap < 0.45 else "sharply divergent")
        )
        msg = (
            f"As of {self.as_of}, {ba.institution} ({ba.effective_date}, {ba.stance_label} tone "
            f"{ba.tone:+.2f}) and {bb.institution} ({bb.effective_date}, {bb.stance_label} tone "
            f"{bb.tone:+.2f}) show {divergence_word} policy communication "
            f"(tone spread {gap:.2f})."
        )
        return narrate.check_narration(msg)

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "n_documents": self.n_documents,
            "composite": self.composite.to_dict() if self.composite is not None else None,
            "dispersion_alert": self.dispersion_alert.to_dict(),
            "institutions": [item.to_dict() for item in self.institutions],
            "summary_text": self.summary_text,
            "disclaimer": self.disclaimer,
            "provenance": list(self.provenance),
        }


def _select_verbatim_quote(doc: DocumentRecord, *, max_chars: int = 320) -> str:
    """Pick an exact verbatim substring from `doc.text` prioritizing `decision` / `forward_guidance`."""
    sections = segment_document(doc)
    priority = {
        "decision": 0,
        "forward_guidance": 1,
        "inflation": 2,
        "financial_stability": 3,
        "growth_labor": 4,
        "dissent_vote": 5,
        "boilerplate": 6,
    }
    ordered = sorted(sections, key=lambda s: (priority.get(s.section_type, 9), s.index))
    chosen_text = ordered[0].text if ordered else doc.text.strip()
    if len(chosen_text) <= max_chars:
        return chosen_text

    # Cut at a sentence boundary while keeping an exact slice of `chosen_text` (hence of `doc.text`).
    window = chosen_text[:max_chars]
    end = max(window.rfind(". "), window.rfind("."), window.rfind("; "))
    if end >= 60:
        return chosen_text[: end + 1]
    ws = window.rfind(" ")
    return chosen_text[: ws if ws > 40 else max_chars]


def _format_fact_clauses(
    rate_level: float | None,
    rate_range: tuple[float, float] | None,
    rate_move_bps: int | None,
    vote_split: str | None,
) -> str:
    """Format extracted facts using vocabulary free of banned direction words."""
    parts: list[str] = []
    if rate_move_bps is not None:
        if rate_move_bps > 0:
            parts.append(f"+{rate_move_bps} bps hike")
        elif rate_move_bps < 0:
            parts.append(f"{rate_move_bps} bps cut")
        else:
            parts.append("unchanged rate")
    if rate_range is not None:
        parts.append(f"policy band {rate_range[0]:.2f}% to {rate_range[1]:.2f}%")
    elif rate_level is not None:
        parts.append(f"policy rate {rate_level:.2f}%")
    if vote_split is not None:
        parts.append(f"vote {vote_split}")
    return ", ".join(parts)


def _build_dispersion_alert(
    composite: MarketMoodComposite | None,
    cb_briefs: Sequence[InstitutionBrief],
) -> DispersionAlert:
    if composite is None or len(cb_briefs) < 2:
        msg = "Cross-bank policy dispersion is low with limited active central bank readings."
        return DispersionAlert(
            level="low",
            policy_dispersion=0.0 if composite is None else composite.policy_dispersion,
            tone_spread=0.0,
            widest_pair=None,
            message=narrate.check_narration(msg),
        )

    disp = float(composite.policy_dispersion)
    hi_b = max(cb_briefs, key=lambda b: (b.tone, b.institution))
    lo_b = min(cb_briefs, key=lambda b: (b.tone, b.institution))
    spread = round(float(hi_b.tone - lo_b.tone), 6)
    widest = (hi_b.institution, lo_b.institution) if hi_b.institution != lo_b.institution else None

    if disp >= DISPERSION_ELEVATED_THRESHOLD:
        level = "elevated"
        desc = "elevated cross-bank policy divergence"
    elif disp >= DISPERSION_MODERATE_THRESHOLD:
        level = "moderate"
        desc = "moderate cross-bank policy divergence"
    else:
        level = "low"
        desc = "aligned cross-bank policy stances"

    pair_clause = (
        f" between {hi_b.institution} ({hi_b.tone:+.2f}) and {lo_b.institution} ({lo_b.tone:+.2f})"
        if widest
        else ""
    )
    msg = (
        f"Policy dispersion stands at {disp:.2f} ({desc}{pair_clause}), "
        f"with non-directional regime-shift pressure at {composite.regime_shift_pressure:.2f}."
    )
    return DispersionAlert(
        level=level,
        policy_dispersion=round(disp, 6),
        tone_spread=spread,
        widest_pair=widest,
        message=narrate.check_narration(msg),
    )


def summarize_mood_briefing(
    docs: Iterable[DocumentRecord | Mapping[str, Any]] | None = None,
    *,
    as_of: str | date | datetime | pd.Timestamp | None = None,
    institutions: Sequence[str] | None = None,
    scorer: DocMoodScorer | None = None,
) -> MoodBriefing:
    """Build a deterministic, point-in-time safe cross-institution mood briefing."""
    if as_of is None:
        if docs is None:
            loaded_records = load_all_documents()
        else:
            loaded_records = [
                d if isinstance(d, DocumentRecord) else DocumentRecord.from_dict(d) for d in docs
            ]
        if loaded_records:
            ref_day = max(r.effective_timestamp for r in loaded_records)
        else:
            ref_day = effective_date(datetime.now(UTC))
        as_of_label = str(ref_day.date())
    else:
        _, ref_day = parse_as_of_cutoff(as_of)
        as_of_label = str(ref_day.date())
        if docs is None:
            loaded_records = load_all_documents(as_of=as_of)
        else:
            raw_records = [
                d if isinstance(d, DocumentRecord) else DocumentRecord.from_dict(d) for d in docs
            ]
            loaded_records = [r for r in raw_records if is_record_known_as_of(r, as_of)]

    if institutions is not None:
        allowed = {normalize_institution(x) for x in institutions}
        allowed_codes = {x for x in allowed if x is not None}
        loaded_records = [r for r in loaded_records if r.institution in allowed_codes]

    loaded_records.sort(key=lambda r: (r.published_at, r.institution, r.doc_id))
    engine = scorer or DocMoodScorer()

    if not loaded_records:
        empty_alert = _build_dispersion_alert(None, ())
        empty_summary = narrate.check_narration(
            f"No official policy communications are recorded through {as_of_label}."
        )
        return MoodBriefing(
            as_of=as_of_label,
            n_documents=0,
            composite=None,
            dispersion_alert=empty_alert,
            institutions=(),
            summary_text=empty_summary,
            disclaimer=config.DISCLAIMER,
            provenance=(),
        )

    panel = build_market_mood_panel(loaded_records, [ref_day], scorer=engine)
    comp = latest_market_mood(panel)
    surprise_by_bank = dict(comp.bank_surprises) if comp is not None else {}

    # Latest causally eligible document per institution (central banks first, then macro/multilateral)
    latest_by_inst: dict[str, DocumentRecord] = {}
    for rec in loaded_records:
        latest_by_inst[rec.institution] = rec

    inst_order = list(CENTRAL_BANKS) + [
        code for code in sorted(latest_by_inst) if code not in CENTRAL_BANKS
    ]
    inst_briefs: list[InstitutionBrief] = []

    for code in inst_order:
        rec = latest_by_inst.get(code)
        if rec is None:
            continue
        reading = engine.score_document(rec)
        facts = extract_facts(rec)

        rate_level: float | None = None
        rate_range: tuple[float, float] | None = None
        rate_move: int | None = None
        vote_split: str | None = None
        horizons: list[str] = []

        for f in facts:
            if f.fact_type == "rate_level" and rate_level is None and rate_range is None:
                attrs = f.attrs_dict()
                if "range_low" in attrs and "range_high" in attrs:
                    rate_range = (float(attrs["range_low"]), float(attrs["range_high"]))
                    rate_level = float(f.value)
                else:
                    rate_level = float(f.value)
            elif f.fact_type == "rate_move_bps" and rate_move is None:
                rate_move = int(f.value)
            elif f.fact_type == "vote_split" and vote_split is None:
                vote_split = str(f.value)
            elif f.fact_type == "policy_horizon" and len(horizons) < 3:
                horizons.append(str(f.value))

        quote = _select_verbatim_quote(rec)
        spec_name = INSTITUTIONS[code].name if code in INSTITUTIONS else code
        surp_val = surprise_by_bank.get(code)
        fact_clause = _format_fact_clauses(rate_level, rate_range, rate_move, vote_split)
        surp_clause = f", surprise {surp_val:+.2f}" if surp_val is not None else ""
        detail_clause = f" ({fact_clause})" if fact_clause else ""
        line = narrate.check_narration(
            f"{code} ({rec.effective_date_str}): {reading.stance_label} stance "
            f"at {reading.tone:+.2f}{surp_clause}, uncertainty {reading.uncertainty:.3f}{detail_clause}."
        )

        inst_briefs.append(
            InstitutionBrief(
                institution=code,
                institution_name=spec_name,
                doc_id=rec.doc_id,
                doc_type=rec.doc_type,
                published_at=rec.published_at,
                effective_date=rec.effective_date_str,
                url=rec.url,
                domain=rec.domain,
                sha256=rec.sha256,
                tone=reading.tone,
                surprise=surp_val,
                uncertainty=reading.uncertainty,
                stress_score=reading.stress_score,
                stance_label=reading.stance_label,
                rate_level_pct=rate_level,
                rate_range_pct=rate_range,
                rate_move_bps=rate_move,
                vote_split=vote_split,
                policy_horizons=tuple(horizons),
                verbatim_quote=quote,
                quote_sha256=sha256_text(quote),
                summary_line=line,
                artifact_path=rec.artifact_path,
                retrieved_at=rec.fetched_at,
            )
        )

    cb_briefs = [b for b in inst_briefs if b.institution in CENTRAL_BANKS]
    alert = _build_dispersion_alert(comp, cb_briefs)

    if comp is not None:
        lead = (
            f"Through {as_of_label}, the institutional communication mood index is "
            f"{comp.mood_index:.1f} out of 100 across {comp.active_banks} active central banks "
            f"({len(loaded_records)} official documents)."
        )
    else:
        lead = (
            f"Through {as_of_label}, {len(loaded_records)} official documents were reviewed "
            f"with no active central bank composite."
        )

    stance_bits = "; ".join(
        f"{b.institution} {b.stance_label} ({b.tone:+.2f})" for b in inst_briefs[:5]
    )
    summary_text = narrate.check_narration(
        f"{lead} {alert.message}" + (f" Latest stances: {stance_bits}." if stance_bits else "")
    )

    prov_list: list[dict[str, Any]] = []
    if comp is not None:
        prov_list.append(comp.to_provenance())
    for b in inst_briefs:
        prov_list.append(b.to_provenance(as_of=as_of_label))

    return MoodBriefing(
        as_of=as_of_label,
        n_documents=len(loaded_records),
        composite=comp,
        dispersion_alert=alert,
        institutions=tuple(inst_briefs),
        summary_text=summary_text,
        disclaimer=config.DISCLAIMER,
        provenance=tuple(prov_list),
    )


def compare_institution_stances(
    inst_a: str,
    inst_b: str,
    *,
    docs: Iterable[DocumentRecord | Mapping[str, Any]] | None = None,
    as_of: str | date | datetime | pd.Timestamp | None = None,
) -> dict[str, Any]:
    """Convenience helper returning structured comparison + verified narrative sentence."""
    briefing = summarize_mood_briefing(docs, as_of=as_of)
    text = briefing.compare_institutions(inst_a, inst_b)
    ba = briefing.by_institution(inst_a)
    bb = briefing.by_institution(inst_b)
    return {
        "as_of": briefing.as_of,
        "text": text,
        "institution_a": ba.to_dict() if ba else None,
        "institution_b": bb.to_dict() if bb else None,
        "policy_dispersion": briefing.dispersion_alert.policy_dispersion,
        "provenance": [
            *([ba.to_provenance(as_of=briefing.as_of)] if ba is not None else []),
            *([bb.to_provenance(as_of=briefing.as_of)] if bb is not None else []),
        ],
    }
