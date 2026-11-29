"""Deterministic scenario and exposure pricing engine (Audit AE-05 fix).

Pure table arithmetic over `data/treasury_risk.json` and `data/decision_table.json`:
* Regime-conditional 95% / 99% VaR and Expected Shortfall converted to `home_ccy`;
* Crisis-regime stress comparison (uplift and multiple vs current regime);
* Square-root-of-time (`sqrt(w)`) cost-of-waiting schedule across horizons;
* Deterministic tranche schedule and cross-tolerance comparison (`conservative`, `balanced`,
  `aggressive`);
* Optional user-stated hypothetical move impact (arithmetic on the user's premise, never a
  directional forecast);
* Schema-valid `scenario_output` provenance receipt (`answer_packs.validate_provenance`) and
  direction-linted plain-English summary (`narrate.check_narration`).
"""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fxradar import answer_packs, config, decision, narrate, treasury

SUPPORTED_CURRENCIES: tuple[str, ...] = tuple(treasury.CURRENCIES)
SCHEDULE_HORIZONS: tuple[int, ...] = (1, 2, 4, 8, 12)


class ScenarioPricing(dict):
    """JSON-serializable dict that also supports attribute access (`res.var_99_home`)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _normalize_pair_and_ccy(
    pair_or_ccy: str, available_pairs: set[str], exposure_ccy: str | None
) -> tuple[str, str]:
    raw = re.sub(r"[^A-Za-z]", "", (pair_or_ccy or "")).upper()
    if len(raw) == 3 and raw in treasury.SUGGESTED_PAIR:
        pair = treasury.SUGGESTED_PAIR[raw]
        exp_ccy = exposure_ccy.upper() if exposure_ccy else raw
    else:
        pair = raw
        exp_ccy = exposure_ccy.upper() if exposure_ccy else (pair[:3] if len(pair) == 6 else "EUR")
    if pair not in available_pairs:
        # Check reverse quote if user wrote CHFUSD instead of USDCHF
        rev = f"{pair[3:]}{pair[:3]}" if len(pair) == 6 else ""
        if rev in available_pairs:
            pair = rev
        else:
            raise ValueError(
                f"unsupported scenario pair {pair_or_ccy!r}; available: {sorted(available_pairs)}"
            )
    if exp_ccy not in SUPPORTED_CURRENCIES:
        raise ValueError(
            f"unsupported exposure_ccy {exp_ccy!r}; choose from {SUPPORTED_CURRENCIES}"
        )
    return pair, exp_ccy


def _load_artifacts(
    treasury_doc: dict | None,
    decision_doc: dict | None,
    data_dir: Path | str | None,
) -> tuple[dict, dict]:
    base = Path(data_dir) if data_dir is not None else config.DATA_DIR
    if treasury_doc is None:
        tre_path = base / "treasury_risk.json"
        if not tre_path.exists():
            raise FileNotFoundError(f"missing treasury artifact: {tre_path}")
        treasury_doc = json.loads(tre_path.read_text(encoding="utf-8"))
    if decision_doc is None:
        dec_path = base / "decision_table.json"
        decision_doc = json.loads(dec_path.read_text(encoding="utf-8")) if dec_path.exists() else {}
    return treasury_doc, decision_doc


def _money_exact(
    amount: float, ccy: str, quantile: float, weeks: int, home: str, fx: dict
) -> float:
    scaled = float(amount) * treasury.scale_to_horizon(quantile, weeks)
    return round(treasury.convert(scaled, ccy, home, fx), 2)


def build_provenance(
    *,
    pair: str,
    amount: float,
    exposure_ccy: str,
    home_ccy: str,
    horizon_weeks: int,
    tolerance: str,
    as_of: str,
    retrieved_at: str | None = None,
    hypothetical_move_pct: float | None = None,
) -> dict[str, Any]:
    """Construct a `scenario_output` provenance record passing `answer_packs.validate_provenance`."""
    now_str = retrieved_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    locator: dict[str, Any] = {
        "calculation": "regime_conditional_var_es_sqrt_horizon",
        "artifacts": ["data/treasury_risk.json", "data/decision_table.json"],
        "pair": pair,
        "amount": float(amount),
        "exposure_ccy": exposure_ccy,
        "home_ccy": home_ccy,
        "horizon_weeks": int(horizon_weeks),
        "tolerance": tolerance,
    }
    if hypothetical_move_pct is not None:
        locator["hypothetical_move_pct"] = float(abs(hypothetical_move_pct))
    record = {
        "provenance_version": answer_packs.PROVENANCE_VERSION,
        "kind": "scenario_output",
        "locator": locator,
        "as_of": str(as_of or "unknown"),
        "retrieved_at": now_str,
        "source_tier": "deterministic_calculation",
        "display_label": "the regime-conditional exposure calculator",
        "versions": {
            "context": str(as_of or "unknown"),
            "registry": "scenario-v1",
            "prompt": answer_packs.PROMPT_VERSION,
            "gate_rules": answer_packs.GATE_RULES_VERSION,
            "model": "table-arithmetic@1.0",
            "voice": answer_packs.VOICE_ID,
            "provenance": answer_packs.PROVENANCE_VERSION,
        },
    }
    problems = answer_packs.validate_provenance(record)
    if problems:
        raise ValueError(f"invalid scenario provenance record: {problems}")
    return record


def price_exposure(
    pair: str,
    amount: float,
    home_ccy: str = "CHF",
    horizon_weeks: int = 1,
    tolerance: str = "balanced",
    *,
    exposure_ccy: str | None = None,
    hypothetical_move_pct: float | None = None,
    treasury_doc: dict | None = None,
    decision_doc: dict | None = None,
    data_dir: Path | str | None = None,
) -> ScenarioPricing:
    """Price an FX exposure deterministically from `treasury_risk.json` and `decision_table.json`."""
    if (
        not isinstance(amount, (int, float))
        or isinstance(amount, bool)
        or not math.isfinite(amount)
    ):
        raise ValueError("amount must be a finite positive number")
    if float(amount) <= 0:
        raise ValueError("amount must be > 0")
    home = (home_ccy or "").upper().strip()
    if home not in SUPPORTED_CURRENCIES:
        raise ValueError(f"unsupported home_ccy {home_ccy!r}; choose from {SUPPORTED_CURRENCIES}")
    tol = (tolerance or "").lower().strip()
    if tol not in decision.TOLERANCES:
        raise ValueError(f"unsupported tolerance {tolerance!r}; choose from {decision.TOLERANCES}")
    weeks = int(horizon_weeks)
    if weeks < 1 or weeks > 52:
        raise ValueError("horizon_weeks must be between 1 and 52")

    tre_doc, dec_doc = _load_artifacts(treasury_doc, decision_doc, data_dir)
    tre_pairs = tre_doc.get("pairs") or {}
    norm_pair, exp_ccy = _normalize_pair_and_ccy(pair, set(tre_pairs), exposure_ccy)
    fx = tre_doc.get("fx") or dec_doc.get("fx") or {}
    if not fx:
        raise ValueError("missing fx conversion rates in treasury_risk.json")

    tre_entry = tre_pairs[norm_pair]
    regime = str(tre_entry["current_regime"])
    light = str(tre_entry.get("light") or "ladder")
    light_reason = str(tre_entry.get("light_reason") or "")
    cell = tre_entry["table"][regime]
    crisis_cell = tre_entry["table"]["crisis"]
    as_of = str(tre_doc.get("as_of") or dec_doc.get("data_through") or "")

    dec_pair = (dec_doc.get("pairs") or {}).get(norm_pair) or {}
    agreement = (tre_entry.get("inputs") or {}).get("agreement")

    def _ratio_for(t_name: str) -> float:
        if t_name in dec_pair and dec_pair[t_name].get("hedge_ratio") is not None:
            return float(dec_pair[t_name]["hedge_ratio"])
        return decision.hedge_ratio(light, t_name, agreement)

    def _tranches_for(t_name: str, r_val: float) -> list[dict[str, Any]]:
        sched_map = (dec_pair.get(t_name) or {}).get("schedule_by_horizon") or {}
        raw_sched = sched_map.get(str(weeks)) or decision.tranche_schedule(light, r_val, weeks)
        amt_home_total = treasury.convert(float(amount), exp_ccy, home, fx)
        return [
            {
                "week": int(item["week"]),
                "fraction": float(item["fraction"]),
                "amount": round(float(amount) * float(item["fraction"]), 2),
                "amount_home": round(amt_home_total * float(item["fraction"]), 2),
            }
            for item in raw_sched
        ]

    ratio = _ratio_for(tol)
    uncovered_ratio = round(max(0.0, 1.0 - ratio), 4)
    amount_f = float(amount)
    amount_home = round(treasury.convert(amount_f, exp_ccy, home, fx), 2)
    covered_home = round(amount_home * ratio, 2)
    uncovered_home = round(amount_home * uncovered_ratio, 2)

    scale = math.sqrt(weeks)
    var_95_pct = round(float(cell["var_95"]) * scale * 100.0, 3)
    es_95_pct = round(float(cell["es_95"]) * scale * 100.0, 3)
    var_99_pct = round(float(cell["var_99"]) * scale * 100.0, 3)
    es_99_pct = round(float(cell["es_99"]) * scale * 100.0, 3)

    var_95_home = _money_exact(amount_f, exp_ccy, float(cell["var_95"]), weeks, home, fx)
    es_95_home = _money_exact(amount_f, exp_ccy, float(cell["es_95"]), weeks, home, fx)
    var_99_home = _money_exact(amount_f, exp_ccy, float(cell["var_99"]), weeks, home, fx)
    es_99_home = _money_exact(amount_f, exp_ccy, float(cell["es_99"]), weeks, home, fx)

    uncovered_var_99_home = round(var_99_home * uncovered_ratio, 2)
    uncovered_es_99_home = round(es_99_home * uncovered_ratio, 2)
    uncovered_es_95_home = round(es_95_home * uncovered_ratio, 2)

    crisis_var_95 = _money_exact(amount_f, exp_ccy, float(crisis_cell["var_95"]), weeks, home, fx)
    crisis_es_95 = _money_exact(amount_f, exp_ccy, float(crisis_cell["es_95"]), weeks, home, fx)
    crisis_var_99 = _money_exact(amount_f, exp_ccy, float(crisis_cell["var_99"]), weeks, home, fx)
    crisis_es_99 = _money_exact(amount_f, exp_ccy, float(crisis_cell["es_99"]), weeks, home, fx)

    crisis_stress = {
        "regime": "crisis",
        "fallback": bool(crisis_cell.get("fallback", False)),
        "var_95_home": crisis_var_95,
        "es_95_home": crisis_es_95,
        "var_99_home": crisis_var_99,
        "es_99_home": crisis_es_99,
        "uncovered_es_99_home": round(crisis_es_99 * uncovered_ratio, 2),
        "es_99_uplift_home": round(crisis_es_99 - es_99_home, 2),
        "es_99_multiple": round(crisis_es_99 / es_99_home, 3) if es_99_home > 0 else None,
    }

    horizon_grid = sorted({*SCHEDULE_HORIZONS, weeks})
    cost_of_waiting = []
    for w in horizon_grid:
        w_es99 = _money_exact(amount_f, exp_ccy, float(cell["es_99"]), w, home, fx)
        w_var99 = _money_exact(amount_f, exp_ccy, float(cell["var_99"]), w, home, fx)
        w_es95 = _money_exact(amount_f, exp_ccy, float(cell["es_95"]), w, home, fx)
        w_var95 = _money_exact(amount_f, exp_ccy, float(cell["var_95"]), w, home, fx)
        cost_of_waiting.append(
            {
                "weeks": w,
                "sqrt_scale": round(math.sqrt(w), 4),
                "var_95_home": w_var95,
                "es_95_home": w_es95,
                "var_99_home": w_var99,
                "es_99_home": w_es99,
                "uncovered_es_99_home": round(w_es99 * uncovered_ratio, 2),
                "es_99_sig_home": treasury.money_at_risk(
                    amount_f, exp_ccy, float(cell["es_99"]), w, home, fx
                ),
            }
        )

    tranches = _tranches_for(tol, ratio)
    tranche_options = {}
    for t_opt in decision.TOLERANCES:
        r_opt = _ratio_for(t_opt)
        tranche_options[t_opt] = {
            "hedge_ratio": r_opt,
            "uncovered_ratio": round(max(0.0, 1.0 - r_opt), 4),
            "uncovered_es_99_home": round(es_99_home * max(0.0, 1.0 - r_opt), 2),
            "tranches": _tranches_for(t_opt, r_opt),
        }

    hypothetical: dict[str, Any] | None = None
    hypo_sentence = ""
    if hypothetical_move_pct is not None:
        pct_abs = abs(float(hypothetical_move_pct))
        unhedged_impact = round(amount_home * (pct_abs / 100.0), 2)
        uncovered_impact = round(unhedged_impact * uncovered_ratio, 2)
        hypothetical = {
            "move_pct": round(pct_abs, 4),
            "unhedged_impact_home": unhedged_impact,
            "uncovered_impact_home": uncovered_impact,
            "hedged_mitigated_home": round(unhedged_impact - uncovered_impact, 2),
        }
        hypo_sentence = (
            f" Under your stated {pct_abs:g}% move premise, the unhedged swing equals "
            f"{home} {unhedged_impact:,.2f} ({home} {uncovered_impact:,.2f} on the uncovered remainder)."
        )

    pretty = f"{norm_pair[:3]}/{norm_pair[3:]}"
    horizon_label = "1 week" if weeks == 1 else f"{weeks} weeks"
    text = (
        f"For {exp_ccy} {amount_f:,.0f} on {pretty} over {horizon_label} ({regime} regime as of "
        f"{as_of}), regime-conditional 95% VaR is {home} {var_95_home:,.2f} (ES {home} {es_95_home:,.2f}) "
        f"and 99% VaR is {home} {var_99_home:,.2f} (ES {home} {es_99_home:,.2f}); in a crisis state "
        f"99% ES scales to {home} {crisis_es_99:,.2f}. "
        f"The published rule table reads {light.upper()} ({tol} tolerance: {ratio * 100:.0f}% hedge "
        f"ratio across {len(tranches)} tranche{'s' if len(tranches) != 1 else ''}, leaving {home} "
        f"{uncovered_es_99_home:,.2f} 99% ES on the uncovered share).{hypo_sentence} "
        f"All figures are unsigned historical magnitudes, never a view on price path."
    )
    narrate.check_narration(text)

    provenance = build_provenance(
        pair=norm_pair,
        amount=amount_f,
        exposure_ccy=exp_ccy,
        home_ccy=home,
        horizon_weeks=weeks,
        tolerance=tol,
        as_of=as_of,
        hypothetical_move_pct=hypothetical_move_pct,
    )

    disclosure = str(dec_doc.get("disclosure") or decision.ADVICE_DISCLOSURE)
    review_trigger = str(
        (dec_pair.get(tol) or {}).get("review_trigger")
        or "revisit immediately if the regime flips, the consensus reaches 2 of 3, or the change risk leaves its band; otherwise review weekly"
    )

    return ScenarioPricing(
        pair=norm_pair,
        label=pretty,
        as_of=as_of,
        amount=amount_f,
        exposure_ccy=exp_ccy,
        home_ccy=home,
        amount_home=amount_home,
        horizon_weeks=weeks,
        scale_factor=round(scale, 6),
        tolerance=tol,
        regime=regime,
        light=light,
        light_reason=light_reason,
        hedge_ratio=ratio,
        uncovered_ratio=uncovered_ratio,
        covered_amount_home=covered_home,
        uncovered_amount_home=uncovered_home,
        var_95_pct=var_95_pct,
        es_95_pct=es_95_pct,
        var_99_pct=var_99_pct,
        es_99_pct=es_99_pct,
        var_95_home=var_95_home,
        es_95_home=es_95_home,
        var_99_home=var_99_home,
        es_99_home=es_99_home,
        uncovered_var_99_home=uncovered_var_99_home,
        uncovered_es_95_home=uncovered_es_95_home,
        uncovered_es_99_home=uncovered_es_99_home,
        crisis_stress=crisis_stress,
        cost_of_waiting=cost_of_waiting,
        tranches=tranches,
        tranche_options=tranche_options,
        hypothetical=hypothetical,
        provenance=provenance,
        review_trigger=review_trigger,
        disclosure=disclosure,
        disclaimer=config.DISCLAIMER,
        text=text,
    )


_AMOUNT_CCY_RE = re.compile(
    r"(?:(?P<sym>[€$£])\s*(?P<s1>[-+]?)\s*(?P<a1>\d(?:[\d,_]*\d)?(?:\.\d+)?)\s*(?P<u1>[km]|million|thousand)?)"
    r"|(?:\b(?<!\.)(?P<s2>[-+]?)(?P<a2>\d(?:[\d,_]*\d)?(?:\.\d+)?)(?!\.\d)\s*(?P<u2>[km]|million|thousand)?\s*"
    r"(?P<ccy>eur|usd|gbp|chf|euros?|dollars?|pounds?|sterling|francs?)\b)",
    re.IGNORECASE,
)
_NEG_PREFIX_SYM_RE = re.compile(r"(?:^|[\s(])-\s*[€$£]\s*\d")
_MALFORMED_CCY_NUM_RE = re.compile(
    r"(?:[€$£]\s*[-+]?\s*(?:\d+[.,_]*\.\.+[\d.,_]*|\d+(?:\.\d+){2,}|nan|inf\w*))"
    r"|(?:[-+]?(?:\d+[.,_]*\.\.+[\d.,_]*|\d+(?:\.\d+){2,}|nan|inf\w*)\s*(?:[km]|million|thousand)?\s*"
    r"(?:eur|usd|gbp|chf|euros?|dollars?|pounds?|sterling|francs?)\b)",
    re.IGNORECASE,
)
_NONPOS_CCY_NUM_RE = re.compile(
    r"(?:-\s*[€$£]\s*\d)"
    r"|(?:[€$£]\s*-\s*\d)"
    r"|(?:[€$£]\s*0+(?:\.0+)?\b)"
    r"|(?:(?:^|[\s(])-\s*\d(?:[\d,_]*\d)?(?:\.\d+)?\s*(?:[km]|million|thousand)?\s*"
    r"(?:eur|usd|gbp|chf|euros?|dollars?|pounds?|sterling|francs?)\b)"
    r"|(?:\b0+(?:\.0+)?\s*(?:[km]|million|thousand)?\s*"
    r"(?:eur|usd|gbp|chf|euros?|dollars?|pounds?|sterling|francs?)\b)",
    re.IGNORECASE,
)
_HORIZON_RE = re.compile(r"\b(\d{1,2})\s*(?:-|\s)?\s*(week|weeks|wk|wks|month|months)\b", re.I)
_HYPO_MOVE_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(%|percent|pct|bp|bps|basis points?)\b",
    re.IGNORECASE,
)
_HOME_IN_RE = re.compile(r"\bin\s+(chf|eur|usd|gbp|francs?|euros?|dollars?|pounds?)\b", re.I)

_WORD_TO_CCY = {
    "€": "EUR",
    "$": "USD",
    "£": "GBP",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "gbp": "GBP",
    "pound": "GBP",
    "pounds": "GBP",
    "sterling": "GBP",
    "chf": "CHF",
    "franc": "CHF",
    "francs": "CHF",
}

_SCENARIO_CUES: tuple[str, ...] = (
    "exposure",
    "receivable",
    "payable",
    "invoice",
    "var",
    "expected shortfall",
    "shortfall",
    "cost of waiting",
    "tranche",
    "price exposure",
    "price ",
    "hedge ratio",
    "what would a",
    "how much would a",
)


def detect_invalid_scenario_query(question: str) -> str | None:
    """Return `'malformed_amount'` or `'non_positive_amount'` when an exposure question carries an
    unparseable (`1..2 EUR`) or non-positive (`0 EUR`, `-500 EUR`) notional; `None` otherwise."""
    q = (question or "").strip()
    if not q:
        return None
    if _MALFORMED_CCY_NUM_RE.search(q):
        return "malformed_amount"
    if _NONPOS_CCY_NUM_RE.search(q) or _NEG_PREFIX_SYM_RE.search(q):
        return "non_positive_amount"
    return None


def parse_scenario_query(question: str, default_pair: str | None = None) -> dict[str, Any] | None:
    """Extract deterministic scenario inputs from an exposure/cost-of-waiting question, or None."""
    q = (question or "").strip()
    if not q:
        return None
    if detect_invalid_scenario_query(q) is not None:
        return None
    low = q.lower()
    m_amt = _AMOUNT_CCY_RE.search(q)
    if m_amt is None and not (any(c in low for c in _SCENARIO_CUES) and _HYPO_MOVE_RE.search(q)):
        return None
    if not any(c in low for c in _SCENARIO_CUES) and m_amt is None:
        return None

    amount = 1_000_000.0
    exp_ccy: str | None = None
    if m_amt is not None:
        if m_amt.group("sym"):
            exp_ccy = _WORD_TO_CCY[m_amt.group("sym")]
            sign_str = m_amt.group("s1") or ""
            raw_num = m_amt.group("a1")
            mult_word = (m_amt.group("u1") or "").lower()
        else:
            exp_ccy = _WORD_TO_CCY[m_amt.group("ccy").lower()]
            sign_str = m_amt.group("s2") or ""
            raw_num = m_amt.group("a2")
            mult_word = (m_amt.group("u2") or "").lower()
        cleaned = f"{sign_str}{raw_num}".replace(",", "").replace("_", "")
        try:
            amount = float(cleaned)
        except ValueError:
            return None
        if not math.isfinite(amount) or amount <= 0.0:
            return None
        if mult_word in {"m", "million"}:
            amount *= 1_000_000.0
        elif mult_word in {"k", "thousand"}:
            amount *= 1_000.0

    # Pair detection: explicit 6-letter code first, then currency mapping, then default_pair
    compact = re.sub(r"[^a-z]", "", low)
    pair = None
    for candidate in ("eurusd", "usdchf", "gbpusd"):
        if candidate in compact:
            pair = candidate.upper()
            break
    if pair is None and exp_ccy in treasury.SUGGESTED_PAIR:
        pair = treasury.SUGGESTED_PAIR[exp_ccy]
    if pair is None:
        pair = default_pair or "EURUSD"

    home_ccy = "CHF"
    m_home = _HOME_IN_RE.search(low)
    if m_home:
        home_ccy = _WORD_TO_CCY.get(m_home.group(1).lower(), "CHF")

    horizon_weeks = 1
    m_hor = _HORIZON_RE.search(low)
    if m_hor:
        val = int(m_hor.group(1))
        unit = m_hor.group(2).lower()
        horizon_weeks = min(52, max(1, val * 4 if unit.startswith("month") else val))

    tolerance = "balanced"
    for tol_opt in decision.TOLERANCES:
        if tol_opt in low:
            tolerance = tol_opt
            break

    hypo_pct: float | None = None
    m_hypo = _HYPO_MOVE_RE.search(low)
    if m_hypo and any(w in low for w in ("what would", "how much would", "if ", "move", "swing")):
        val_f = float(m_hypo.group(1))
        unit = m_hypo.group(2).lower()
        hypo_pct = val_f / 100.0 if unit.startswith(("bp", "basis")) else val_f

    return {
        "pair": pair,
        "amount": amount,
        "exposure_ccy": exp_ccy or pair[:3],
        "home_ccy": home_ccy,
        "horizon_weeks": horizon_weeks,
        "tolerance": tolerance,
        "hypothetical_move_pct": hypo_pct,
    }
