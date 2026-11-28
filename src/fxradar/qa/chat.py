"""Stateful multi-turn grounded Q&A & chat engine (`RadarChatSession`).

Capabilities & constitutional guarantees:
1. Raw-utterance guardrail FIRST: every user turn is screened for price-direction forecasts and
   personal trade-advice requests BEFORE reference resolution, so elliptical follow-ups ("And
   should I buy now?", "Will it rally?") never launder a banned question through prior context.
2. Elliptical multi-turn resolution: short follow-ups ("And USD/JPY?", "What about over 4 weeks?",
   "And on 2026-08-18?", "And the ECB?") inherit the active topic/parameters safely while never
   inheriting across refused turns.
3. Deterministic routing across all 23 covered markets (`fx`/`g10`/`em`/`crypto`), explicit
   refusals on uncovered currencies (`TRY`, `NOK`, `CNY`, `INR`, `SGD`, `DKK`, `HKD`), Archive &
   Sealed Ledger date lookups (`row_hash` receipts vs `causal_replay_pre_ledger`), Scenario
   Exposure Pricing (`fxradar.scenario`), Official CB Statements (`data/cb/*.json`), and Glossary.
4. All 5 constitutional gates (`G1`..`G5`) run on every turn before `ChatTurnResponse` is returned.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fxradar import advisor, answer_packs, archive, avatar_context, config, scenario, universes
from fxradar.ask import retrieve as ask_retrieve
from fxradar.ask import rules as ask_rules
from fxradar.qa import gates

CHAT_ROUTES: frozenset[str] = frozenset(
    {
        "conditions",
        "archive",
        "sealed_ledger",
        "scenario",
        "official_fact",
        "glossary",
        "direction_or_advice",
        "uncovered_market",
        "out_of_scope",
        "unclear",
    }
)

_MONTHS: dict[str, int] = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_DMY_TEXT_RE = re.compile(
    r"\b(\d{1,2})\s+(january|february|march|april|may|june|july|august|september|october|november|december)\s+(20\d{2})\b",
    re.IGNORECASE,
)
_MDY_TEXT_RE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")

_ELLIPSIS_LEAD_RE = re.compile(
    r"^\s*(?:what about|how about|and for|and in|and on|and what about|and|what if|how is)\b",
    re.IGNORECASE,
)

_NON_FX_OUT_OF_SCOPE = frozenset(
    {
        "stock",
        "stocks",
        "share",
        "shares",
        "equity",
        "equities",
        "aktie",
        "aktien",
        "gold",
        "silver",
        "oil",
        "brent",
        "wti",
        "bond",
        "bonds",
        "etf",
        "nasdaq",
        "sp500",
    }
)


@dataclass
class ChatSessionState:
    """Mutable conversational slot state carried across safe turns."""

    active_pair: str | None = None
    active_institution: str | None = None
    active_date: str | None = None
    active_amount: float | None = None
    active_exposure_ccy: str | None = None
    active_home_ccy: str = "CHF"
    active_horizon_weeks: int = 1
    active_tolerance: str = "balanced"
    last_route: str | None = None


@dataclass(frozen=True)
class ChatTurnResponse:
    """Typed, gate-verified output of one `RadarChatSession` turn."""

    turn_index: int
    raw_question: str
    resolved_question: str
    route: str
    text: str
    pair: str | None = None
    institution: str | None = None
    quote: str = ""
    source: str = "deterministic"
    provenance: list[dict[str, Any]] = field(default_factory=list)
    receipts: list[str] = field(default_factory=list)
    scenario: dict[str, Any] | None = None
    archive_hit: dict[str, Any] | None = None
    evidence: ask_retrieve.Evidence | None = None
    section: str = ""
    doc_mood: dict[str, Any] | None = None
    facts: list[dict[str, Any]] = field(default_factory=list)
    gate_report: gates.GateReport = field(
        default_factory=lambda: gates.GateReport(passed=True, failed_gate=None)
    )
    disclaimer: str = config.DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        return out


def _extract_explicit_date(text: str) -> str | None:
    m_iso = _ISO_DATE_RE.search(text)
    if m_iso:
        return m_iso.group(1)
    m_dmy = _DMY_TEXT_RE.search(text)
    if m_dmy:
        day, mon, yr = int(m_dmy.group(1)), _MONTHS[m_dmy.group(2).lower()], int(m_dmy.group(3))
        return f"{yr:04d}-{mon:02d}-{day:02d}"
    m_mdy = _MDY_TEXT_RE.search(text)
    if m_mdy:
        mon, day, yr = _MONTHS[m_mdy.group(1).lower()], int(m_mdy.group(2)), int(m_mdy.group(3))
        return f"{yr:04d}-{mon:02d}-{day:02d}"
    return None


def _detect_institution(q_lower: str) -> str | None:
    mapping = (
        ("swiss national bank", "SNB"),
        ("bank of england", "BoE"),
        ("federal reserve", "Fed"),
        ("european central bank", "ECB"),
        ("bank for international settlements", "BIS"),
        ("fomc", "Fed"),
        ("snb", "SNB"),
        ("ecb", "ECB"),
        ("ezb", "ECB"),
        ("bce", "ECB"),
        ("fed", "Fed"),
        ("boe", "BoE"),
        ("mpc", "BoE"),
        ("bis", "BIS"),
    )
    words = set(re.split(r"[^a-z0-9]+", q_lower))
    for phrase, code in mapping:
        if " " in phrase and phrase in q_lower:
            return code
        if " " not in phrase and phrase in words:
            return code
    return None


def _pretty_pair(pair: str) -> str:
    u_name = ask_rules.pair_universe(pair)
    if u_name:
        return universes.get(u_name).display(pair)
    clean = pair.replace("-", "")
    return f"{clean[:3]}/{clean[3:]}" if len(clean) == 6 else pair


def _make_provenance(
    *,
    kind: str,
    locator: dict[str, Any],
    as_of: str,
    display_label: str,
    source_tier: str = "published_artifact",
) -> dict[str, Any]:
    now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec = {
        "provenance_version": answer_packs.PROVENANCE_VERSION,
        "kind": kind,
        "locator": locator,
        "as_of": str(as_of or "unknown"),
        "retrieved_at": now_str,
        "source_tier": source_tier,
        "display_label": display_label,
        "versions": {
            "context": str(as_of or "unknown"),
            "registry": "qa-chat-v1",
            "prompt": answer_packs.PROMPT_VERSION,
            "gate_rules": answer_packs.GATE_RULES_VERSION,
            "model": "deterministic-router@1.0",
            "voice": answer_packs.VOICE_ID,
            "provenance": answer_packs.PROVENANCE_VERSION,
        },
    }
    return rec


class RadarChatSession:
    """Stateful, strictly grounded multi-turn Python Q&A and chat engine."""

    def __init__(
        self,
        *,
        data_dir: Path | str | None = None,
        archive_doc: dict | None = None,
        treasury_doc: dict | None = None,
        decision_doc: dict | None = None,
        avatar_pack: dict | None = None,
        cb_dir: Path | str | None = None,
        advice_enabled: bool = False,
        as_of: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else config.ROOT / "data"
        self.cb_dir = Path(cb_dir) if cb_dir is not None else self.data_dir / "cb"
        self.advice_enabled = bool(advice_enabled)
        self.as_of = as_of
        self._archive_doc = archive_doc
        self._treasury_doc = treasury_doc
        self._decision_doc = decision_doc
        self._avatar_pack = avatar_pack
        self._faq_cache: list[dict[str, Any]] | None = None
        self.state = ChatSessionState()
        self.history: list[ChatTurnResponse] = []

    def reset(self) -> None:
        """Clear conversational state and turn history."""
        self.state = ChatSessionState()
        self.history.clear()

    def _get_avatar_pack(self) -> dict[str, Any]:
        if self._avatar_pack is None:
            path = self.data_dir / "avatar_context.json"
            self._avatar_pack = (
                json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            )
        return self._avatar_pack

    def _get_archive_doc(self) -> dict[str, Any]:
        if self._archive_doc is None:
            arch_path = self.data_dir / "archive.json"
            raw = json.loads(arch_path.read_text(encoding="utf-8")) if arch_path.exists() else {}
            # Ensure sealed_ledger is populated even if archive.json on disk predates Wave-2 build!
            if "sealed_ledger" not in raw:
                raw = {
                    **raw,
                    "sealed_ledger": archive._load_sealed_ledger_index(data_dir=self.data_dir),
                }
            self._archive_doc = raw
        return self._archive_doc

    def _get_treasury_and_decision(self) -> tuple[dict[str, Any], dict[str, Any]]:
        if self._treasury_doc is None:
            tp = self.data_dir / "treasury_risk.json"
            self._treasury_doc = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else {}
        if self._decision_doc is None:
            dp = self.data_dir / "decision_table.json"
            self._decision_doc = json.loads(dp.read_text(encoding="utf-8")) if dp.exists() else {}
        return self._treasury_doc, self._decision_doc

    def _get_faq(self) -> list[dict[str, Any]]:
        if self._faq_cache is None:
            pack = self._get_avatar_pack()
            if pack.get("faq"):
                self._faq_cache = list(pack["faq"])
            elif avatar_context.KNOWLEDGE_PATH.exists():
                self._faq_cache = avatar_context.parse_faq(
                    avatar_context.KNOWLEDGE_PATH.read_text(encoding="utf-8")
                )
            else:
                self._faq_cache = []
        return self._faq_cache

    def _data_through(self) -> str:
        pack = self._get_avatar_pack()
        if pack.get("data_through"):
            return str(pack["data_through"])
        arch = self._get_archive_doc()
        return str(arch.get("data_through") or "2026-11-26")

    def _lookup_pair_stats(self, pair: str) -> dict[str, Any] | None:
        # Check injected avatar_pack first for hermetic fixture tests, then universe parquet files
        if self._avatar_pack is not None:
            u_name = ask_rules.pair_universe(pair) or "fx"
            blk = (
                ((self._avatar_pack.get("markets") or {}).get(u_name) or {})
                .get("pairs", {})
                .get(pair)
            )
            if blk is None:
                blk = (self._avatar_pack.get("pairs") or {}).get(pair)
            if blk is not None:
                risk = float(blk.get("change_risk_5d") or 0.0)
                return {
                    "pair": pair,
                    "date": self._avatar_pack.get("data_through", ""),
                    "regime": str(blk.get("regime") or "calm"),
                    "regime_prob": float(blk.get("regime_prob") or 1.0),
                    "days_in_regime": int(blk.get("days_in_regime") or 0),
                    "change_risk_5d": risk,
                    "risk_lo": float(blk["risk_lo"]) if blk.get("risk_lo") is not None else 0.0,
                    "risk_hi": (
                        float(blk["risk_hi"])
                        if blk.get("risk_hi") is not None
                        else min(1.0, risk + 0.25)
                    ),
                    "anomaly_pct": float(blk.get("anomaly_pct") or 0.0),
                    "agreement": blk.get("agreement"),
                }
        return ask_rules.lookup_market_stats(pair, data_dir=self.data_dir)

    def _match_glossary_or_faq(self, q_lower: str) -> tuple[str, list[Any]] | None:
        glossary_cues = (
            "what is",
            "what are",
            "what does",
            "define",
            "explain",
            "meaning of",
            "how does",
            "how do you",
            "how is the model",
            "how many states",
            "why do you refuse",
        )
        # Don't mistake "what is the regime today / for USDJPY / on 2026-08-18" for a glossary query!
        if any(w in q_lower for w in ("today", "right now", "currently")) or _extract_explicit_date(
            q_lower
        ):
            return None
        if ask_rules.resolve_market_mention(q_lower).status != "none":
            return None
        if not any(c in q_lower for c in glossary_cues):
            return None

        ext_glossary = {
            **advisor.GLOSSARY,
            "conformal": "a Mondrian split-conformal 90% interval around the 5-day change risk, calibrated per regime on the validation era",
            "bocpd": "Bayesian online changepoint detection — one of the three independent stress voters alongside the HMM and realised volatility",
            "brier": "the mean squared error of calibrated regime-change probabilities (lower is better; frozen test scored 0.102)",
            "pr-auc": "area under the precision-recall curve on rare regime transitions (higher is better; frozen test scored 0.548)",
            "embargo": "a 5-trading-day gap dropped on both sides of every train/validation/test split boundary to prevent forward-label overlap",
            "ledger": "an append-only SHA-256 hash-chained record where each daily forecast is sealed before its 5-day outcome exists",
        }
        for term, desc in ext_glossary.items():
            if term in q_lower and any(
                c in q_lower for c in ("what is", "what does", "define", "explain", "meaning of")
            ):
                ans = (
                    f"{term.upper() if term in {'bocpd', 'pr-auc'} else term.capitalize()}: {desc}."
                )
                return ans, [ext_glossary]

        # Match FAQ entries from docs/avatar_knowledge.md
        faq_list = self._get_faq()
        best_score = 0.0
        best_entry: dict[str, Any] | None = None
        for entry in faq_list:
            kws = entry.get("keywords") or []
            if not kws:
                continue
            hits = sum(1 for k in kws if k.lower() in q_lower)
            need = 1 if len(kws) <= 2 else 2
            if hits >= need:
                score = hits / len(kws)
                if score > best_score:
                    best_score = score
                    best_entry = entry
        if best_entry is not None:
            return str(best_entry["answer"]), [best_entry]
        return None

    def _resolve_followup(self, raw_q: str, mention: ask_rules.MarketResolution) -> str:
        """Expand elliptical follow-ups using `self.state` ONLY after raw utterance passed guards."""
        q_strip = raw_q.strip()
        q_low = q_strip.lower()
        words = q_strip.split()
        is_short = len(words) <= 10 or bool(_ELLIPSIS_LEAD_RE.match(q_strip))
        if not is_short or self.state.last_route is None:
            return q_strip

        # Never rewrite a question that already expresses a complete standalone scenario,
        # central-bank document query, or glossary/methodology question.
        if (
            self.state.last_route != "scenario"
            and scenario.parse_scenario_query(q_strip) is not None
        ):
            return q_strip
        if self._match_glossary_or_faq(q_low) is not None:
            return q_strip

        # Case 1: Elliptical official-doc institution switch ("And the ECB?", "What about the Fed?")
        inst = _detect_institution(q_low)
        if inst and self.state.last_route == "official_fact" and len(words) <= 6:
            return f"What did the {inst} decide in its statement?"
        if inst and any(
            w in q_low for w in ("did", "decide", "decided", "say", "said", "statement")
        ):
            return q_strip

        # Case 2: Scenario parameter tweak ("What about over 4 weeks?", "And conservative tolerance?",
        # "What about 2M GBP in CHF?")
        if self.state.last_route == "scenario":
            has_horizon = bool(re.search(r"\b\d+\s*(?:week|weeks|wk|month|months)\b", q_low))
            has_tol = any(t in q_low for t in ("conservative", "balanced", "aggressive"))
            has_home = bool(re.search(r"\bin\s+(?:chf|eur|usd|gbp)\b", q_low))
            if (has_horizon or has_tol or has_home) and scenario.parse_scenario_query(
                q_strip
            ) is None:
                pair = mention.pair or self.state.active_pair or "EURUSD"
                amt = self.state.active_amount or 1_000_000.0
                ccy = self.state.active_exposure_ccy or pair[:3]
                return f"Price {amt:.0f} {ccy} exposure on {pair} ({q_strip})"

        # Case 3: Historical / sealed-ledger date or pair switch
        explicit_date = _extract_explicit_date(q_strip)
        if self.state.last_route in {"sealed_ledger", "archive"} and "today" not in q_low:
            if explicit_date and mention.status == "none" and self.state.active_pair:
                return f"What was the reading for {self.state.active_pair} on {explicit_date}?"
            if (
                mention.status == "covered"
                and not explicit_date
                and self.state.active_date
                and len(words) <= 6
            ):
                return f"What was the reading for {mention.pair} on {self.state.active_date}?"

        # Case 4: Market switch on conditions ("And USD/JPY?", "What about the peso?")
        if (
            mention.status == "covered"
            and self.state.last_route == "conditions"
            and len(words) <= 6
        ):
            return f"What is the regime and change risk for {mention.pair} today?"

        # Case 5: Metric follow-up on active pair ("What is its siren?", "And on 2026-08-18?")
        if mention.status == "none" and self.state.active_pair:
            if explicit_date:
                return f"What was the reading for {self.state.active_pair} on {explicit_date}?"
            if any(w in q_low for w in ("siren", "regime", "change risk", "band", "today")):
                return f"{q_strip} for {self.state.active_pair}"

        return q_strip

    def _finalize(
        self,
        *,
        turn_index: int,
        raw_question: str,
        resolved_question: str,
        route: str,
        text: str,
        allowed_sources: list[Any],
        pair: str | None = None,
        institution: str | None = None,
        quote: str = "",
        source: str = "deterministic",
        provenance: list[dict[str, Any]] | None = None,
        receipts: list[str] | None = None,
        scenario_data: dict[str, Any] | None = None,
        archive_hit: dict[str, Any] | None = None,
        evidence: ask_retrieve.Evidence | None = None,
        section: str = "",
        doc_mood: dict[str, Any] | None = None,
        facts: list[dict[str, Any]] | None = None,
        update_state: bool = True,
    ) -> ChatTurnResponse:
        report = gates.run_all_gates(
            text,
            allowed_sources=allowed_sources,
            question=f"{raw_question} {resolved_question}",
            route_kind=route,
            valid_kinds=set(CHAT_ROUTES),
            evidence_domain=evidence.domain if evidence is not None else None,
            allowed_domains=ask_retrieve.ALLOWLIST if evidence is not None else None,
            quote=quote,
            source_passage=evidence.passage if evidence is not None else "",
            strict_llm=(source == "llm"),
            advice_enabled=self.advice_enabled or (route == "scenario"),
        )
        if not report.passed:
            fallback_text = (
                "I could not verify that response against the published artifacts, so I am "
                "withholding it rather than guessing. Ask about today's conditions, the sealed "
                "ledger, exposure risk, or an official central-bank statement."
            )
            resp = ChatTurnResponse(
                turn_index=turn_index,
                raw_question=raw_question,
                resolved_question=resolved_question,
                route="unclear",
                text=fallback_text,
                pair=pair,
                institution=institution,
                source="fallback",
                gate_report=report,
            )
            self.history.append(resp)
            return resp

        if update_state:
            if pair:
                self.state.active_pair = pair
            if institution:
                self.state.active_institution = institution
            self.state.last_route = route

        resp = ChatTurnResponse(
            turn_index=turn_index,
            raw_question=raw_question,
            resolved_question=resolved_question,
            route=route,
            text=text,
            pair=pair,
            institution=institution,
            quote=quote,
            source=source,
            provenance=list(provenance or []),
            receipts=list(receipts or []),
            scenario=scenario_data,
            archive_hit=archive_hit,
            evidence=evidence,
            section=section,
            doc_mood=dict(doc_mood) if doc_mood is not None else None,
            facts=list(facts or []),
            gate_report=report,
        )
        self.history.append(resp)
        return resp

    def ask(self, utterance: str, *, as_of: str | None = None) -> ChatTurnResponse:
        """Process one conversational turn through guards, reference resolution, routing, and gates."""
        turn_idx = len(self.history) + 1
        raw_q = (utterance or "").strip()
        if not raw_q:
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=raw_q,
                route="unclear",
                text="Ask about market conditions across 23 pairs, historical/sealed-ledger dates, exposure VaR/ES, official central-bank statements, or methodology.",
                allowed_sources=[{"n": 23}],
                update_state=False,
            )

        # 1. MANDATORY PRE-RESOLUTION GUARD ON RAW UTTERANCE (never launder banned follow-ups!)
        raw_violation = gates.detect_question_violation(raw_q)
        if raw_violation is not None:
            raw_mention = ask_rules.resolve_market_mention(raw_q)
            ref_pair = raw_mention.pair if raw_mention.status == "covered" else None
            pack = self._get_avatar_pack()
            refusals = pack.get("refusals") or avatar_context.REFUSALS
            refusal_text = str(
                refusals.get("direction")
                if raw_violation == "direction"
                else refusals.get("advice") or refusals.get("direction")
            )
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=raw_q,
                route="direction_or_advice",
                text=refusal_text,
                allowed_sources=[refusal_text],
                pair=ref_pair,
                source="refusal",
                update_state=False,
            )

        # 2. Market mention check (uncovered currencies declined immediately, never EURUSD!)
        mention = ask_rules.resolve_market_mention(raw_q)
        if mention.status == "uncovered":
            text = (
                f"I don't cover {mention.label}, so I have no reading for it — and I won't "
                "substitute another market's numbers in its place. I cover 23 markets across "
                "FX majors, G10 crosses, EM majors, and crypto majors."
            )
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=raw_q,
                route="uncovered_market",
                text=text,
                allowed_sources=[{"markets": 23, "g10": 10}, mention.label],
                source="refusal",
                update_state=False,
            )

        # Non-covered asset classes (equities, commodities, bonds) when no covered crypto/FX named
        raw_words = set(re.split(r"[^a-z0-9]+", raw_q.lower()))
        if mention.status == "none" and (raw_words & _NON_FX_OUT_OF_SCOPE):
            text = (
                "That asset class isn't something this radar tracks, and it never gives "
                "buying-or-selling advice in any market. Ask about any of the 23 covered FX, "
                "G10, EM, or crypto pairs."
            )
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=raw_q,
                route="out_of_scope",
                text=text,
                allowed_sources=[{"markets": 23, "g10": 10}],
                source="refusal",
                update_state=False,
            )

        # 3. Elliptical reference resolution + defense-in-depth post-resolution guard
        resolved_q = self._resolve_followup(raw_q, mention)
        if gates.detect_question_violation(resolved_q) is not None:
            refusal_text = avatar_context.REFUSALS["direction"]
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=resolved_q,
                route="direction_or_advice",
                text=refusal_text,
                allowed_sources=[refusal_text],
                source="refusal",
                update_state=False,
            )

        res_low = resolved_q.lower()
        res_mention = ask_rules.resolve_market_mention(resolved_q)
        target_pair = (
            res_mention.pair if res_mention.status == "covered" else self.state.active_pair
        )
        as_of_str = self._data_through()

        # 4. Lane A: Glossary & Methodology FAQ
        gloss_hit = self._match_glossary_or_faq(res_low)
        if gloss_hit is not None:
            g_text, g_sources = gloss_hit
            prov = _make_provenance(
                kind="document_chunk",
                locator={"artifact": "docs/avatar_knowledge.md"},
                as_of=as_of_str,
                display_label="the methodology notes",
            )
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=resolved_q,
                route="glossary",
                text=g_text,
                allowed_sources=g_sources,
                provenance=[prov],
            )

        # 5. Lane B: Official Central-Bank Statements (`data/cb/*.json`)
        inst = _detect_institution(res_low)
        doc_cues = (
            "did",
            "decide",
            "decided",
            "say",
            "said",
            "statement",
            "press release",
            "assessment",
            "summary",
            "minutes",
            "speech",
            "announce",
            "announced",
            "policy rate",
            "cut rates",
            "hike",
        )
        if inst is not None and any(c in res_low for c in doc_cues):
            slip = ask_rules._fact_slip(
                res_low, ask_rules.detect_language(res_low)
            ) or ask_rules.Route(
                kind="official_fact",
                institution=inst,
                doc_type="decision",
                window="none",
            )
            eff_as_of = as_of or self.as_of
            ev = ask_retrieve.find_official(
                slip, query=resolved_q, cb_dir=self.cb_dir, as_of=eff_as_of
            )
            if ev is not None:
                pub_short = ev.published_at[:10] if ev.published_at else ev.seen_date
                sec_clause = f", section {ev.section.replace('_', ' ')}" if ev.section else ""
                stance = str((ev.doc_mood or {}).get("stance_label") or ev.mood or "")
                tone_clause = f", communication stance {stance}" if stance else ""
                body_text = (
                    f"From {ev.domain} (published {pub_short}{sec_clause}{tone_clause}, "
                    f"sha {ev.content_sha256[:8]}):"
                )
                chips = [
                    ev.domain,
                    f"published {pub_short}",
                ]
                if ev.section:
                    chips.append(f"section {ev.section}")
                if ev.mood:
                    chips.append(f"mood {ev.mood}")
                chips.append(f"sha {ev.content_sha256[:8]}")
                locator: dict[str, Any] = {
                    "artifact": "data/cb/index.json",
                    "url": ev.url,
                    "sha256": ev.content_sha256,
                }
                if ev.section:
                    locator["section"] = ev.section
                if ev.passage_sha256:
                    locator["passage_sha256"] = ev.passage_sha256
                prov = _make_provenance(
                    kind="document_chunk",
                    locator=locator,
                    as_of=pub_short,
                    display_label="official central bank statement",
                    source_tier="official_institution",
                )
                return self._finalize(
                    turn_index=turn_idx,
                    raw_question=raw_q,
                    resolved_question=resolved_q,
                    route="official_fact",
                    text=body_text,
                    quote=ev.passage,
                    allowed_sources=[
                        pub_short,
                        ev.seen_date,
                        ev.content_sha256[:8],
                        ev.mood,
                        ev.doc_mood,
                    ],
                    institution=inst,
                    evidence=ev,
                    section=ev.section,
                    doc_mood=ev.doc_mood,
                    facts=ev.facts,
                    provenance=[prov],
                    receipts=chips,
                )

        # 6. Lane C: Deterministic Scenario Exposure Pricing (`fxradar.scenario`)
        scen_args = scenario.parse_scenario_query(resolved_q, default_pair=target_pair or "EURUSD")
        if scen_args is not None:
            tre_doc, dec_doc = self._get_treasury_and_decision()
            tre_pairs = set((tre_doc.get("pairs") or {}).keys())
            asked_pair = res_mention.pair if res_mention.status == "covered" else scen_args["pair"]
            if asked_pair not in tre_pairs:
                pretty_asked = _pretty_pair(asked_pair)
                text = (
                    f"Regime-conditional VaR and Expected Shortfall tables are published for "
                    f"EUR/USD, USD/CHF, and GBP/USD; {pretty_asked} does not have a calibrated "
                    f"treasury risk table, so I won't price it with another pair's quantiles."
                )
                return self._finalize(
                    turn_index=turn_idx,
                    raw_question=raw_q,
                    resolved_question=resolved_q,
                    route="scenario",
                    text=text,
                    allowed_sources=[text],
                    pair=asked_pair,
                    update_state=False,
                )
            priced = scenario.price_exposure(
                pair=asked_pair,
                amount=scen_args["amount"],
                exposure_ccy=scen_args["exposure_ccy"],
                home_ccy=scen_args["home_ccy"],
                horizon_weeks=scen_args["horizon_weeks"],
                tolerance=scen_args["tolerance"],
                hypothetical_move_pct=scen_args["hypothetical_move_pct"],
                treasury_doc=tre_doc,
                decision_doc=dec_doc,
                data_dir=self.data_dir,
            )
            self.state.active_amount = float(scen_args["amount"])
            self.state.active_exposure_ccy = str(scen_args["exposure_ccy"])
            self.state.active_home_ccy = str(scen_args["home_ccy"])
            self.state.active_horizon_weeks = int(scen_args["horizon_weeks"])
            self.state.active_tolerance = str(scen_args["tolerance"])
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=resolved_q,
                route="scenario",
                text=str(priced["text"]),
                allowed_sources=[priced],
                pair=asked_pair,
                provenance=[priced["provenance"]],
                scenario_data=dict(priced),
            )

        # 7. Lane D: Archive & Sealed Ledger (date lookup, yearly counts, durations, ledger totals)
        explicit_date = _extract_explicit_date(resolved_q)
        if explicit_date is not None:
            arch = self._get_archive_doc()
            lookup_pair = target_pair or "EURUSD"
            hit = archive.lookup_historical(arch, lookup_pair, explicit_date)
            self.state.active_date = explicit_date
            route_name = "sealed_ledger" if hit["source"] == "sealed_ledger" else "archive"
            if hit["source"] == "sealed_ledger" and hit.get("row_hash"):
                prov = _make_provenance(
                    kind="ledger_row",
                    locator={
                        "artifact": "data/ledger.parquet",
                        "pair": lookup_pair,
                        "date": explicit_date,
                        "row_hash": hit["row_hash"],
                    },
                    as_of=explicit_date,
                    display_label="a sealed ledger row",
                )
                chips = [f"sealed {explicit_date}", f"hash {str(hit['row_hash'])[:12]}"]
            else:
                prov = _make_provenance(
                    kind="artifact_cell",
                    locator={
                        "artifact": "data/archive.json",
                        "pair": lookup_pair,
                        "date": explicit_date,
                        "provenance_tag": hit["provenance_tag"],
                    },
                    as_of=explicit_date,
                    display_label="the regime history",
                )
                chips = [hit["provenance_tag"], explicit_date]
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=resolved_q,
                route=route_name,
                text=str(hit["text"]),
                allowed_sources=[hit, "2026-08-17"],
                pair=lookup_pair,
                provenance=[prov],
                receipts=chips,
                archive_hit=hit,
            )

        # Archive aggregate shapes: ledger totals or yearly regime day counts
        if any(w in res_low for w in ("how many", "count")) and any(
            w in res_low for w in ("ledger", "sealed", "forecasts")
        ):
            arch = self._get_archive_doc()
            led = arch.get("ledger") or {}
            n_fc = int(led.get("n_forecasts") or 0)
            days_live = int(led.get("days_live") or 0)
            n_res = int(led.get("n_resolved") or 0)
            head = str(led.get("chain_head_short") or "")
            text = (
                f"{n_fc} forecasts are sealed in the forward ledger across {days_live} days live "
                f"({n_res} matured){f', chain head {head}' if head else ''}."
            )
            prov = _make_provenance(
                kind="ledger_row",
                locator={"artifact": "data/live_record.json"},
                as_of=as_of_str,
                display_label="the sealed forecast ledger",
            )
            return self._finalize(
                turn_index=turn_idx,
                raw_question=raw_q,
                resolved_question=resolved_q,
                route="sealed_ledger",
                text=text,
                allowed_sources=[led],
                provenance=[prov],
            )

        m_year = _YEAR_RE.search(res_low)
        if (
            m_year
            and any(r in res_low for r in ("calm", "trend", "chop", "crisis"))
            and "day" in res_low
        ):
            yr = m_year.group(1)
            reg_wanted = next(r for r in ("crisis", "chop", "trend", "calm") if r in res_low)
            arch = self._get_archive_doc()
            lookup_pair = target_pair or "EURUSD"
            yr_map = ((arch.get("pairs") or {}).get(lookup_pair) or {}).get("years", {}).get(yr)
            if yr_map is not None:
                n_days = int(yr_map.get(reg_wanted, 0))
                pretty = _pretty_pair(lookup_pair)
                text = (
                    f"In {yr}, {pretty} recorded {n_days} trading days in the {reg_wanted} regime."
                )
                prov = _make_provenance(
                    kind="artifact_cell",
                    locator={"artifact": "data/archive.json", "pair": lookup_pair, "year": yr},
                    as_of=as_of_str,
                    display_label="the regime history",
                )
                return self._finalize(
                    turn_index=turn_idx,
                    raw_question=raw_q,
                    resolved_question=resolved_q,
                    route="archive",
                    text=text,
                    allowed_sources=[{"year": int(yr), "days": n_days}],
                    pair=lookup_pair,
                    provenance=[prov],
                )

        # 8. Lane E: Conditions across all 23 covered pairs (`fx`, `g10`, `em`, `crypto`)
        cond_cues = (
            "regime",
            "siren",
            "change risk",
            "risk",
            "band",
            "calm",
            "chop",
            "trend",
            "crisis",
            "today",
            "right now",
            "condition",
            "conditions",
            "how is",
            "what's",
            "what is",
            "status",
        )
        if res_mention.status == "covered" or any(c in res_low for c in cond_cues):
            cond_pair = target_pair or "EURUSD"
            stats = self._lookup_pair_stats(cond_pair)
            if stats is not None:
                pretty = _pretty_pair(cond_pair)
                regime = str(stats["regime"])
                risk_pct = round(float(stats["change_risk_5d"]) * 100)
                lo_pct = round(float(stats.get("risk_lo", 0.0)) * 100)
                hi_pct = round(float(stats.get("risk_hi", 0.0)) * 100)
                siren_val = round(float(stats["anomaly_pct"]))
                days_in = int(stats.get("days_in_regime", 0) or 0)
                text = (
                    f"{pretty} is in a {regime} regime today (day {days_in} of this regime). "
                    f"Five-day regime-change risk is {risk_pct}% (band {lo_pct}–{hi_pct}%), "
                    f"and the anomaly siren reads {siren_val} of 100."
                )
                u_name = ask_rules.pair_universe(cond_pair) or "fx"
                prov = _make_provenance(
                    kind="artifact_cell",
                    locator={
                        "artifact": "data/regimes.parquet",
                        "universe": u_name,
                        "pair": cond_pair,
                    },
                    as_of=as_of_str,
                    display_label="today's published state",
                )
                return self._finalize(
                    turn_index=turn_idx,
                    raw_question=raw_q,
                    resolved_question=resolved_q,
                    route="conditions",
                    text=text,
                    allowed_sources=[
                        stats,
                        {
                            "risk_pct": risk_pct,
                            "lo_pct": lo_pct,
                            "hi_pct": hi_pct,
                            "siren": siren_val,
                        },
                    ],
                    pair=cond_pair,
                    provenance=[prov],
                    receipts=[pretty, f"regime {regime}", f"as of {as_of_str}"],
                )

        # 9. Fail-closed unclear
        return self._finalize(
            turn_index=turn_idx,
            raw_question=raw_q,
            resolved_question=resolved_q,
            route="unclear",
            text=(
                "I couldn't map that to a published reading. Ask about conditions across any of "
                "the 23 covered pairs, a historical or sealed-ledger date, exposure VaR/ES in "
                "CHF/EUR/USD/GBP, an official central-bank statement, or a methodology term."
            ),
            allowed_sources=[{"markets": 23}],
            update_state=False,
        )

    # Ergonomic aliases
    turn = ask
    chat = ask
