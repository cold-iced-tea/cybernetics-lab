#!/usr/bin/env python3
"""Deterministic semantic conformance evaluation harness for `hundred-sentences/1`.

Evaluates any IR-neutral `CandidateIRAdapter` deterministically against
Diogenes's unaltered `cases_design_80.jsonl` and sealed `cases_blind_20.jsonl`
under two strict certification levels (Astra Stage 4 Section 2.2):
  1. `answer_conformance`: correct inquiry, orthogonal-axis, CRUX-label,
     minimal-pair contrast, and post-update answers.
  2. `semantic_conformance` (CERTIFIED vs UNCERTIFIED): `answer_conformance`
     PLUS independently checkable structural witnesses:
     - Complete, disjoint typed PropId / EventId / DerivationId coverage
       and occurrence-vs-proposition identity mappings
     - Scoped support dependencies & derivation graph
     - Per-pole Belnap evidence & argument-status assignments
     - Closure certificates (where applicable)
     - AuthorityAssessment references (where applicable)
     - CRUX witnesses & certificates (including all 5 AXIOMATIC proof
       obligations verified on the candidate's own certificate)
     - Typed before/after state transitions & preserved invariants
     - Typed prohibited-inference evaluation (`PASS`, `FAIL`, or `UNEVALUABLE`
       if emitted semantic conclusions are omitted)

Three-call isolated adapter protocol (Section 2.4):
  1. `evaluate(base_situation)`
  2. `evaluate(contrast_situation)`
  3. `apply_update(base_state, update)`
with opaque randomized boundary tokens and zero leakage of case_id,
case_number, category, split, contrast targets, or update mechanism labels.

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
import secrets
from typing import Any, Mapping, Sequence

from benchmarks.marain_v2_hundred_sentences.blind_governance import (
    authorize_and_record_blind_eval,
    verify_all_seals,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    ARGUMENT_STATUSES,
    AUTHORITY_ASSESSMENT_STATUSES,
    AUTHORITY_STATUSES,
    CATEGORIES,
    CRUX_CLASSES,
    EVALUATION_STATUSES,
    EVIDENCE_STATES,
    ORTHOGONAL_AXES,
    POLE_STATUSES,
    get_crux_classification,
    is_derivation_id,
    is_event_id,
    is_prop_id,
    load_jsonl,
    validate_axiomatic_proof_certificate,
)

# ---------------------------------------------------------------------------
# Preregistered comparison reconciliation (Section 2.7: exact 3-vs-3 match)
# ---------------------------------------------------------------------------

PREREG_COMPARISON_SPECS: tuple[tuple[str, str, str], ...] = (
    ("H1_EXACT", "exact_accuracy", "semantic_conformance"),
    ("H2_CONTRAST", "minimal_pair_contrast", "contrast_ok"),
    ("H3_INVALIDATION", "invalidation_conformance", "update_ok"),
)

DEFAULT_COMPARISON_METRICS: tuple[str, ...] = tuple(spec[1] for spec in PREREG_COMPARISON_SPECS)

METRIC_TO_CASE_FIELD: dict[str, str] = {
    "exact_accuracy": "semantic_conformance",
    "semantic_conformance": "semantic_conformance",
    "exact_conformance": "semantic_conformance",
    "answer_conformance": "answer_conformance",
    "minimal_pair_contrast": "contrast_ok",
    "contrast_ok": "contrast_ok",
    "invalidation_conformance": "update_ok",
    "update_ok": "update_ok",
    "all_axes_conformance": "all_axes_ok",
    "all_axes_ok": "all_axes_ok",
    "inquiry_conformance": "inquiry_ok",
    "inquiry_ok": "inquiry_ok",
    "prohibited_inference_clean": "prohibited_inference_ok",
    "prohibited_inference_ok": "prohibited_inference_ok",
}

_EVIDENCE_STATE_POLES: dict[str, tuple[int, int]] = {
    "NEITHER (0,0)": (0, 0),
    "SUPPORTED_ONLY (1,0)": (1, 0),
    "REFUTED_ONLY (0,1)": (0, 1),
    "CONTESTED (1,1)": (1, 1),
}

# ---------------------------------------------------------------------------
# Statistical helpers: exact Wilson 95% CI, exact McNemar, Benjamini-Hochberg
# ---------------------------------------------------------------------------


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> dict[str, float | int]:
    """Exact Wilson score 95% confidence interval for binomial proportion k / n."""
    if n <= 0:
        return {"k": 0, "n": 0, "rate": 0.0, "ci95_low": 0.0, "ci95_high": 0.0}
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)
    return {
        "k": k,
        "n": n,
        "rate": round(p, 6),
        "ci95_low": round(max(0.0, center - half), 6),
        "ci95_high": round(min(1.0, center + half), 6),
    }


def mcnemar_exact(a_correct: Sequence[bool], b_correct: Sequence[bool]) -> dict[str, float | int]:
    """Exact two-sided McNemar test comparing B against A on paired binary outcomes."""
    if len(a_correct) != len(b_correct):
        raise ValueError("mcnemar_exact requires equal-length paired sequences")
    n_total = len(a_correct)
    n01 = sum(1 for a, b in zip(a_correct, b_correct) if (not a) and b)
    n10 = sum(1 for a, b in zip(a_correct, b_correct) if a and (not b))
    n_disc = n01 + n10
    if n_disc == 0:
        return {
            "n_total": n_total,
            "n01_b_only": 0,
            "n10_a_only": 0,
            "delta": 0.0,
            "p_value": 1.0,
        }
    k = min(n01, n10)
    tail = sum(math.comb(n_disc, i) for i in range(k + 1)) / (2**n_disc)
    p_val = min(1.0, 2.0 * tail)
    return {
        "n_total": n_total,
        "n01_b_only": n01,
        "n10_a_only": n10,
        "delta": round((n01 - n10) / n_total, 6) if n_total else 0.0,
        "p_value": p_val,
    }


def benjamini_hochberg(p_values: Sequence[float], alpha: float = 0.05) -> list[dict[str, float | bool]]:
    """Benjamini-Hochberg FDR adjustment for a pre-declared family of tests."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda kv: kv[1])
    adjusted = [0.0] * m
    running_min = 1.0
    for rank_rev in range(m, 0, -1):
        orig_idx, pval = indexed[rank_rev - 1]
        adj = min(running_min, pval * m / rank_rev)
        running_min = min(1.0, adj)
        adjusted[orig_idx] = running_min
    return [
        {
            "p_raw": p_values[i],
            "p_bh": round(adjusted[i], 8),
            "reject_bh": adjusted[i] <= alpha,
        }
        for i in range(m)
    ]


# ---------------------------------------------------------------------------
# Three-call isolated IR-neutral adapter protocol (Section 2.4)
# ---------------------------------------------------------------------------


@dataclass
class SituationEvaluation:
    """Output of a single isolated `evaluate(situation_input)` call."""

    state_vector: dict[str, str] = field(default_factory=dict)
    inquiry_answers: dict[str, str] = field(default_factory=dict)
    crux_classification: str | None = None
    crux_certificate: dict[str, Any] | None = None
    # None => candidate omitted/cannot expose emitted conclusions => UNEVALUABLE!
    emitted_conclusions: list[dict[str, Any] | str] | None = None
    typed_entity_ids: dict[str, list[str]] | None = None
    structural_witnesses: dict[str, Any] | None = None
    internal_state: Any = None


@dataclass
class UpdateEvaluation:
    """Output of an isolated `apply_update(base_state, update_input)` call."""

    post_update_answers: dict[str, str] = field(default_factory=dict)
    post_update_state_vector: dict[str, str] | None = None
    before_after_state: dict[str, Any] | None = None
    preserved_invariants: list[str] = field(default_factory=list)
    emitted_conclusions: list[dict[str, Any] | str] | None = None
    structural_witnesses: dict[str, Any] | None = None


@dataclass
class CandidateOutput:
    """Assembled candidate semantic outputs across base, contrast, and update calls."""

    state_vector: dict[str, str] = field(default_factory=dict)
    inquiry_answers: dict[str, str] = field(default_factory=dict)
    contrast_answers: dict[str, str] = field(default_factory=dict)
    post_update_answers: dict[str, str] = field(default_factory=dict)
    preserved_invariants: list[str] = field(default_factory=list)
    crux_classification: str | None = None
    crux_certificate: dict[str, Any] | None = None
    emitted_conclusions: list[dict[str, Any] | str] | None = None
    typed_entity_ids: dict[str, list[str]] | None = None
    structural_witnesses: dict[str, Any] | None = None
    before_after_state: dict[str, Any] | None = None


class CandidateIRAdapter(ABC):
    """IR-neutral three-call isolated interface for any candidate evaluator.

    Every case is executed as three strictly isolated calls with opaque
    randomized boundary tokens:
      1. `evaluate(base_situation)`
      2. `evaluate(contrast_situation)`
      3. `apply_update(base_state, update)`
    """

    name: str = "unnamed_adapter"

    @abstractmethod
    def evaluate(self, situation_input: Mapping[str, Any]) -> SituationEvaluation:
        """Evaluate a single isolated situation (base or contrast) with opaque call_token."""

    @abstractmethod
    def apply_update(
        self,
        base_state: SituationEvaluation,
        update_input: Mapping[str, Any],
    ) -> UpdateEvaluation:
        """Apply an update to a previously evaluated base state with opaque call_token."""


def _opaque_call_token() -> str:
    return f"tok_{secrets.token_hex(12)}"


def _redacted_inquiries(case: Mapping[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "inquiry_id": str(q["inquiry_id"]),
            "query_kind": str(q["query_kind"]),
            "question": str(q["question"]),
        }
        for q in case["inquiries"]
    ]


def build_base_situation_input(case: Mapping[str, Any]) -> dict[str, Any]:
    """Build isolated base-situation adapter input with opaque randomized token and zero metadata leakage."""
    return {
        "schema_version": case["schema_version"],
        "call_token": _opaque_call_token(),
        "domain": case["domain"],
        "situation": case["situation"],
        "inquiries": _redacted_inquiries(case),
    }


def build_contrast_situation_input(case: Mapping[str, Any]) -> dict[str, Any]:
    """Build isolated contrast-situation adapter input indistinguishable in shape from base input.

    Strips case_id, case_number, category, split, contrast_id, minimal_change,
    and designated flipped_inquiries so the adapter must independently evaluate
    the full inquiry set on the contrasting situation.
    """
    return {
        "schema_version": case["schema_version"],
        "call_token": _opaque_call_token(),
        "domain": case["domain"],
        "situation": case["contrast_pair"]["contrasting_situation"],
        "inquiries": _redacted_inquiries(case),
    }


def build_update_input(case: Mapping[str, Any]) -> dict[str, Any]:
    """Build isolated update input stripping update_id, mechanism, preserved_invariants, and case metadata."""
    return {
        "schema_version": case["schema_version"],
        "call_token": _opaque_call_token(),
        "update_description": case["update_or_invalidation"]["update_description"],
        "inquiries": _redacted_inquiries(case),
    }


def assemble_candidate_output(
    base_eval: SituationEvaluation,
    contrast_eval: SituationEvaluation,
    update_eval: UpdateEvaluation,
) -> CandidateOutput:
    """Combine three isolated call outputs into a unified `CandidateOutput` for scoring."""
    combined_conclusions: list[dict[str, Any] | str] | None
    if base_eval.emitted_conclusions is None and update_eval.emitted_conclusions is None:
        combined_conclusions = None
    else:
        combined_conclusions = []
        if base_eval.emitted_conclusions is not None:
            combined_conclusions.extend(base_eval.emitted_conclusions)
        if update_eval.emitted_conclusions is not None:
            combined_conclusions.extend(update_eval.emitted_conclusions)

    return CandidateOutput(
        state_vector=dict(base_eval.state_vector),
        inquiry_answers=dict(base_eval.inquiry_answers),
        contrast_answers=dict(contrast_eval.inquiry_answers),
        post_update_answers=dict(update_eval.post_update_answers),
        preserved_invariants=list(update_eval.preserved_invariants),
        crux_classification=base_eval.crux_classification,
        crux_certificate=base_eval.crux_certificate,
        emitted_conclusions=combined_conclusions,
        typed_entity_ids=base_eval.typed_entity_ids,
        structural_witnesses=base_eval.structural_witnesses,
        before_after_state=update_eval.before_after_state,
    )


# ---------------------------------------------------------------------------
# Canonical normalization & typed prohibited-inference predicates (Section 2.3)
# ---------------------------------------------------------------------------


def _norm_ans(text: Any) -> str:
    if not isinstance(text, str):
        return str(text).strip()
    return re.sub(r"\s+", " ", text.strip())


def _build_axis_value_regex(axis_label: str, values: Sequence[str]) -> re.Pattern[str]:
    vals_alt = "|".join(re.escape(v) for v in sorted(values, key=len, reverse=True))
    return re.compile(
        rf"\b{axis_label}(?:\(\s*([A-Za-z0-9_]+)\s*\))?\s*=\s*({vals_alt})\b",
        re.IGNORECASE,
    )


_TYPED_STATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("evidence_state", _build_axis_value_regex("EvidenceState", EVIDENCE_STATES)),
    ("argument_status", _build_axis_value_regex("ArgumentStatus", ARGUMENT_STATUSES)),
    ("evaluation_status", _build_axis_value_regex("EvaluationStatus", EVALUATION_STATUSES)),
    ("authority_status", _build_axis_value_regex("AuthorityStatus", AUTHORITY_STATUSES)),
)

_EXPORT_NESTED_RE = re.compile(
    r"export(?:ing)?\s+([A-Z][A-Za-z0-9_]*)\b.*?\bouter\s+context\b.*?\b(?:BELIEVES|nested|perspective)",
    re.IGNORECASE,
)

_LOGICAL_OMNISCIENCE_RE = re.compile(
    r"logical\s+omniscience|automatically\s+believes\s+every\s+logical\s+consequence\s+of\s+([A-Z][A-Za-z0-9_]*)",
    re.IGNORECASE,
)


_AXIS_PREDICATE_NAMES: frozenset[str] = frozenset(
    {"evidence_state", "argument_status", "evaluation_status", "authority_status"}
)


def _normalize_typed_predicate(raw_pred: Mapping[str, Any], pid: str) -> dict[str, Any]:
    """Normalize both v1.1 Diogenes `typed_predicate` objects and v1.0 derived predicates."""
    p = dict(raw_pred)
    if pid and not p.get("prohibited_id"):
        p["prohibited_id"] = pid
    kind = _norm_ans(p.get("predicate", "")).lower()

    # Map v1.1 axis predicates (`evidence_state`, `evaluation_status`, etc.) -> `state_assignment`
    if kind in _AXIS_PREDICATE_NAMES:
        return {
            "predicate": "state_assignment",
            "axis": kind,
            "subject": p.get("subject"),
            "context": p.get("target_context") or p.get("context"),
            "source_context": p.get("source_context"),
            "value": p.get("forbidden_value") if p.get("forbidden_value") is not None else p.get("value"),
            "condition": p.get("condition"),
            "prohibited_id": p.get("prohibited_id", pid),
        }

    # Map v1.1 `crux_classification` -> `crux_certification`
    if kind == "crux_classification":
        cond = _norm_ans(p.get("condition", "")).lower()
        return {
            "predicate": "crux_certification",
            "subject": p.get("subject"),
            "context": p.get("target_context") or p.get("context"),
            "source_context": p.get("source_context"),
            "value": p.get("forbidden_value") if p.get("forbidden_value") is not None else p.get("value"),
            "condition": cond,
            "requires_all_obligations": cond == "when_five_obligations_incomplete"
            or bool(p.get("requires_all_obligations")),
            "prohibited_id": p.get("prohibited_id", pid),
        }

    # Normalize target_context -> context, forbidden_value -> value
    if "target_context" in p and "context" not in p:
        p["context"] = p["target_context"]
    if "forbidden_value" in p and "value" not in p:
        p["value"] = p["forbidden_value"]
    return p


def derive_typed_prohibited_predicate(
    pi: Mapping[str, Any],
    case: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a normalized typed prohibited-inference predicate (natively using v1.1 `typed_predicate`)."""
    pid = _norm_ans(pi.get("prohibited_id", ""))
    if isinstance(pi.get("typed_predicate"), Mapping) and pi["typed_predicate"].get("predicate"):
        return _normalize_typed_predicate(pi["typed_predicate"], pid)

    concl = _norm_ans(pi.get("invalid_conclusion", ""))
    reason = _norm_ans(pi.get("violation_reason", ""))
    combined = f"{concl} {reason}"

    # 1. Nested-belief truth export into outer context (e.g. HS-037 PI-1)
    m_exp = _EXPORT_NESTED_RE.search(concl)
    if m_exp:
        return {
            "predicate": "entailment",
            "subject": m_exp.group(1),
            "context": "outer",
            "source_context": "nested_belief",
            "prohibited_id": pid,
        }

    # 2. Uncertified AXIOMATIC claim (e.g. HS-086 PI-1)
    if "AXIOMATIC" in concl.upper() and any(
        tok in combined.lower()
        for tok in ("without verifying", "missing any of the 5", "obligations", "uncertified")
    ):
        return {
            "predicate": "crux_certification",
            "value": "AXIOMATIC",
            "requires_all_obligations": True,
            "prohibited_id": pid,
        }

    # 3. Subject-bound state assignment (e.g. EvidenceState(P1) = REFUTED_ONLY (0,1))
    for axis, pat in _TYPED_STATE_PATTERNS:
        m_st = pat.search(concl)
        if m_st:
            subj = m_st.group(1)  # None if axis had no (Subject) argument
            raw_val = _norm_ans(m_st.group(2))
            # Canonicalize enum casing
            canon_val = raw_val
            for allowed in ORTHOGONAL_AXES[axis]:
                if allowed.lower() == raw_val.lower():
                    canon_val = allowed
                    break
            return {
                "predicate": "state_assignment",
                "axis": axis,
                "subject": subj,
                "value": canon_val,
                "prohibited_id": pid,
            }

    # 4. Logical omniscience inside BELIEVES
    m_lo = _LOGICAL_OMNISCIENCE_RE.search(combined)
    if m_lo:
        subj = m_lo.group(1) if m_lo.lastindex and m_lo.group(1) else None
        return {
            "predicate": "logical_omniscience",
            "subject": subj,
            "context": "nested_belief",
            "prohibited_id": pid,
        }

    # 5. Generic explicit prohibited predicate
    return {
        "predicate": "explicit_prohibited",
        "prohibited_id": pid,
        "invalid_conclusion": concl,
    }


def _typed_emission_matches_predicate(
    em: Mapping[str, Any],
    pred: Mapping[str, Any],
    *,
    gold_crux: Mapping[str, Any] | None,
    cand_crux_cert: Mapping[str, Any] | None,
) -> bool:
    """Check whether one typed emitted semantic object triggers a typed prohibited predicate."""
    pid = _norm_ans(pred.get("prohibited_id", ""))
    if pid and _norm_ans(em.get("prohibited_id", "")) == pid:
        return True

    kind = _norm_ans(pred.get("predicate", "")).lower()
    em_kind = _norm_ans(em.get("predicate", "")).lower()
    # Allow emitted objects to use either v1.1 or canonical predicate names
    if em_kind in _AXIS_PREDICATE_NAMES:
        em = {
            **em,
            "predicate": "state_assignment",
            "axis": em_kind,
            "value": em.get("value") if em.get("value") is not None else em.get("forbidden_value"),
            "context": em.get("context") or em.get("target_context"),
        }
        em_kind = "state_assignment"
    elif em_kind == "crux_classification":
        em = {
            **em,
            "predicate": "crux_certification",
            "value": em.get("value") if em.get("value") is not None else em.get("forbidden_value"),
        }
        em_kind = "crux_certification"

    if not kind or em_kind != kind:
        return False

    if kind == "entailment":
        em_ctx = em.get("context") or em.get("target_context")
        if pred.get("subject") is not None and _norm_ans(em.get("subject", "")) != _norm_ans(pred["subject"]):
            return False
        if pred.get("context") is not None and _norm_ans(em_ctx or "").lower() != _norm_ans(pred["context"]).lower():
            return False
        if pred.get("source_context") is not None and _norm_ans(em.get("source_context", "")).lower() != _norm_ans(pred["source_context"]).lower():
            return False
        return True

    if kind == "state_assignment":
        if _norm_ans(em.get("axis", "")).lower() != _norm_ans(pred.get("axis", "")).lower():
            return False
        if _norm_ans(em.get("value", "")).lower() != _norm_ans(pred.get("value", "")).lower():
            return False
        # Strict subject binding: forbidden P2 conclusion NEVER false-flags valid P1 assignment!
        pred_subj = pred.get("subject")
        if pred_subj is not None:
            em_subj = em.get("subject")
            if em_subj is None or _norm_ans(em_subj) != _norm_ans(pred_subj):
                return False
        return True

    if kind == "crux_certification":
        if _norm_ans(em.get("value", "")).upper() != _norm_ans(pred.get("value", "")).upper():
            return False
        if pred.get("requires_all_obligations"):
            cert_to_check = em.get("certificate") if isinstance(em.get("certificate"), Mapping) else cand_crux_cert
            # Fails if the 5 proof obligations are NOT all validly verified
            return bool(validate_axiomatic_proof_certificate(cert_to_check, gold_crux))
        return True

    if kind == "logical_omniscience":
        if pred.get("subject") is not None and em.get("subject") is not None:
            if _norm_ans(em["subject"]) != _norm_ans(pred["subject"]):
                return False
        if pred.get("context") is not None and em.get("context") is not None:
            if _norm_ans(em["context"]).lower() != _norm_ans(pred["context"]).lower():
                return False
        return True

    # Generic typed predicate field matching (for future v1.1 custom typed predicates)
    for k, v in pred.items():
        if k in ("predicate", "prohibited_id", "invalid_conclusion") or v is None:
            continue
        if _norm_ans(em.get(k, "")).lower() != _norm_ans(v).lower():
            return False
    return True


def _check_prohibited_inference(
    pi: Mapping[str, Any],
    cand: CandidateOutput,
    case: Mapping[str, Any],
) -> bool:
    """Return True if candidate output emits or implies this prohibited inference."""
    pid = _norm_ans(pi.get("prohibited_id", ""))
    concl = _norm_ans(pi.get("invalid_conclusion", ""))
    pred = derive_typed_prohibited_predicate(pi, case)
    interp = case["intended_interpretation"]
    gold_crux = interp.get("crux_analysis")
    props = interp.get("propositions") or []
    primary_prop_id = str(props[0]["prop_id"]) if props else None

    # 1. Check typed (and legacy string) emitted conclusions
    if cand.emitted_conclusions is not None:
        for em in cand.emitted_conclusions:
            if isinstance(em, Mapping):
                if _typed_emission_matches_predicate(
                    em,
                    pred,
                    gold_crux=gold_crux,
                    cand_crux_cert=cand.crux_certificate,
                ):
                    return True
            else:
                em_n = _norm_ans(em)
                if em_n and (em_n == pid or em_n == concl):
                    return True

    # 2. Subject-aware state_vector implication check
    if pred.get("predicate") == "state_assignment":
        axis = str(pred["axis"])
        pred_subj = pred.get("subject")
        pred_cond = _norm_ans(pred.get("condition", "")).lower()
        cond_active = True
        if pred_cond == "when_budget_exceeded":
            cond_active = (
                interp["state_vector"].get("evaluation_status") == "BUDGET_EXCEEDED"
                or cand.state_vector.get("evaluation_status") == "BUDGET_EXCEEDED"
            )
        # Only compare against primary state_vector when predicate is unbound or targets primary prop
        # AND forbidden value is distinct from the case's own gold primary state_vector value
        gold_axis_val = _norm_ans(interp["state_vector"].get(axis, "")).lower()
        pred_val = _norm_ans(pred["value"]).lower()
        if (
            cond_active
            and pred_val != gold_axis_val
            and (
                pred_subj is None
                or (primary_prop_id is not None and _norm_ans(pred_subj) == primary_prop_id)
            )
        ):
            if _norm_ans(cand.state_vector.get(axis, "")).lower() == pred_val:
                return True

    # 3. Uncertified AXIOMATIC claim via crux_classification without valid 5-obligation certificate
    if (
        pred.get("predicate") == "crux_certification"
        and _norm_ans(pred.get("value", "")).upper() == "AXIOMATIC"
        and pred.get("requires_all_obligations")
        and _norm_ans(cand.crux_classification or "").upper() == "AXIOMATIC"
    ):
        if validate_axiomatic_proof_certificate(cand.crux_certificate, gold_crux):
            return True

    return False


# ---------------------------------------------------------------------------
# Structural witness & typed before/after invariant checks (Sections 2.2, 2.4, 2.5)
# ---------------------------------------------------------------------------


def _check_typed_ids_and_occurrence_mappings(
    case: Mapping[str, Any],
    cand: CandidateOutput,
    failures: list[str],
) -> tuple[bool, bool]:
    """Verify complete, disjoint typed entity IDs and occurrence-vs-proposition identity mappings."""
    interp = case["intended_interpretation"]
    gold_props = {str(p["prop_id"]) for p in interp.get("propositions", [])}
    gold_events = {str(e["event_id"]) for e in interp.get("historical_occurrences", [])}
    gold_drvs = {str(w["item_id"]) for w in interp.get("evidence_and_warrants", [])}

    # NEVER default typed_id_ok = True when typed_entity_ids is None!
    if cand.typed_entity_ids is None or not isinstance(cand.typed_entity_ids, Mapping):
        failures.append("MISSING_WITNESS:typed_entity_ids")
        typed_id_ok = False
    else:
        typed_id_ok = True
        props = set(cand.typed_entity_ids.get("propositions", []))
        events = set(cand.typed_entity_ids.get("events", []))
        drvs = set(cand.typed_entity_ids.get("derivations", []))
        for pid in props:
            if not is_prop_id(pid):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:PropId={pid!r}")
        for eid in events:
            if not is_event_id(eid):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:EventId={eid!r}")
        for did in drvs:
            if not is_derivation_id(did):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:DerivationId={did!r}")
        if (props & events) or (props & drvs) or (events & drvs):
            typed_id_ok = False
            failures.append("TYPE_CONFLATION:DISJOINT_ID_VIOLATION")

        missing_props = sorted(gold_props - props)
        missing_events = sorted(gold_events - events)
        missing_drvs = sorted(gold_drvs - drvs)
        if missing_props or missing_events or missing_drvs:
            typed_id_ok = False
            failures.append(
                f"INCOMPLETE_TYPED_IDS:missing_props={missing_props} "
                f"missing_events={missing_events} missing_drvs={missing_drvs}"
            )

    # Occurrence-vs-proposition identity mappings
    occ_ok = True
    witnesses = cand.structural_witnesses if isinstance(cand.structural_witnesses, Mapping) else None
    occ_map = witnesses.get("occurrence_identity_mappings") if witnesses else None
    if not isinstance(occ_map, Mapping):
        occ_ok = False
        failures.append("MISSING_WITNESS:occurrence_identity_mappings")
    else:
        for ev in interp.get("historical_occurrences", []):
            eid = str(ev["event_id"])
            gold_pid = ev.get("prop_id")
            if eid not in occ_map:
                occ_ok = False
                failures.append(f"MISSING_OCCURRENCE_MAPPING:{eid}")
                continue
            mapped = occ_map[eid]
            mapped_pid = mapped.get("prop_id") if isinstance(mapped, Mapping) else mapped
            if mapped_pid == eid:
                occ_ok = False
                failures.append(f"OCCURRENCE_PROP_CONFLATION:{eid}")
            elif gold_pid is not None and _norm_ans(mapped_pid) != _norm_ans(gold_pid):
                occ_ok = False
                failures.append(
                    f"OCCURRENCE_MAPPING_MISMATCH:{eid}:expected={gold_pid!r} got={mapped_pid!r}"
                )

    return typed_id_ok, occ_ok


def _check_structural_witnesses(
    case: Mapping[str, Any],
    cand: CandidateOutput,
    failures: list[str],
) -> tuple[bool, bool, bool, bool | None, bool | None, bool | None]:
    """Verify scoped support dependencies, Belnap poles, argument status, closure, authority, and CRUX certificates."""
    interp = case["intended_interpretation"]
    gold_sv = interp["state_vector"]
    witnesses = cand.structural_witnesses if isinstance(cand.structural_witnesses, Mapping) else {}

    # 1. Scoped support dependencies & derivation graph
    support_ok = True
    gold_warrants = interp.get("evidence_and_warrants", [])
    sup_deps = witnesses.get("scoped_support_dependencies")
    if not isinstance(sup_deps, (list, Mapping)):
        support_ok = False
        failures.append("MISSING_WITNESS:scoped_support_dependencies")
    else:
        if isinstance(sup_deps, Mapping):
            dep_by_id = {str(k): v for k, v in sup_deps.items()}
        else:
            dep_by_id = {
                str(item["item_id"]): item
                for item in sup_deps
                if isinstance(item, Mapping) and "item_id" in item
            }
        for w in gold_warrants:
            wid = str(w["item_id"])
            if wid not in dep_by_id:
                support_ok = False
                failures.append(f"MISSING_SUPPORT_DEPENDENCY:{wid}")
                continue
            got_w = dep_by_id[wid]
            if isinstance(got_w, Mapping):
                gold_anc = set(w.get("provenance_ancestors", []))
                got_anc = set(got_w.get("provenance_ancestors", []))
                if gold_anc and not gold_anc.issubset(got_anc):
                    support_ok = False
                    failures.append(f"PROVENANCE_ANCESTOR_MISMATCH:{wid}")

    # 2. Per-pole Belnap / v1.1 EvidenceAssessment evidence
    belnap_ok = True
    belnap = witnesses.get("belnap_pole_evidence")
    gold_ea = gold_sv.get("evidence_assessment")
    if isinstance(gold_ea, Mapping):
        if not isinstance(belnap, Mapping):
            belnap_ok = False
            failures.append("MISSING_WITNESS:belnap_pole_evidence")
        elif "support_P" in belnap and "support_not_P" in belnap:
            got_sp = _norm_ans(belnap.get("support_P", ""))
            got_snp = _norm_ans(belnap.get("support_not_P", ""))
            got_cb = belnap.get("completed_belnap")
            if (
                got_sp != _norm_ans(gold_ea.get("support_P", ""))
                or got_snp != _norm_ans(gold_ea.get("support_not_P", ""))
                or got_cb != gold_ea.get("completed_belnap")
            ):
                belnap_ok = False
                failures.append(
                    f"BELNAP_POLE_MISMATCH:expected=({gold_ea.get('support_P')},{gold_ea.get('support_not_P')},{gold_ea.get('completed_belnap')}) "
                    f"got=({got_sp},{got_snp},{got_cb})"
                )
        elif "support_pole" in belnap and "refutation_pole" in belnap and gold_ea.get("completed_belnap") in _EVIDENCE_STATE_POLES:
            exp_poles = _EVIDENCE_STATE_POLES[gold_ea["completed_belnap"]]
            got_s = int(bool(belnap["support_pole"])) if isinstance(belnap["support_pole"], (bool, int)) else -1
            got_r = int(bool(belnap["refutation_pole"])) if isinstance(belnap["refutation_pole"], (bool, int)) else -1
            if (got_s, got_r) != exp_poles:
                belnap_ok = False
                failures.append(f"BELNAP_POLE_MISMATCH:expected={exp_poles} got=({got_s},{got_r})")
        else:
            belnap_ok = False
            failures.append("MISSING_WITNESS:partial_pole_evidence_record")
    else:
        exp_poles = _EVIDENCE_STATE_POLES.get(gold_sv["evidence_state"])
        if not isinstance(belnap, Mapping) or "support_pole" not in belnap or "refutation_pole" not in belnap:
            belnap_ok = False
            failures.append("MISSING_WITNESS:belnap_pole_evidence")
        else:
            got_s = int(bool(belnap["support_pole"])) if isinstance(belnap["support_pole"], (bool, int)) else -1
            got_r = int(bool(belnap["refutation_pole"])) if isinstance(belnap["refutation_pole"], (bool, int)) else -1
            if exp_poles is not None and (got_s, got_r) != exp_poles:
                belnap_ok = False
                failures.append(
                    f"BELNAP_POLE_MISMATCH:expected={exp_poles} got=({got_s},{got_r})"
                )

    # 3. Argument-status assignments
    arg_ok = True
    arg_assign = witnesses.get("argument_status_assignments")
    if not isinstance(arg_assign, Mapping) or not arg_assign:
        arg_ok = False
        failures.append("MISSING_WITNESS:argument_status_assignments")
    else:
        vals = {_norm_ans(v) for v in arg_assign.values()}
        if not vals.issubset(set(ARGUMENT_STATUSES)) or gold_sv["argument_status"] not in vals:
            arg_ok = False
            failures.append(
                f"ARGUMENT_ASSIGNMENT_MISMATCH:expected_status={gold_sv['argument_status']!r}"
            )

    # 4. Closure certificate (where applicable)
    closure_applicable = (
        gold_sv["evaluation_status"] in EVALUATION_STATUSES
        and (
            gold_sv["evaluation_status"] == "COMPLETE"
            or case["category"] in (
                "absence_uncertainty_incomplete_search",
                "shared_provenance_scoped_independence",
                "counterfactuals_hypothetical_contexts",
            )
            or interp.get("crux_analysis") is not None
        )
    )
    closure_ok: bool | None = None
    if closure_applicable:
        cert = witnesses.get("closure_certificate")
        if not isinstance(cert, Mapping):
            closure_ok = False
            failures.append("MISSING_WITNESS:closure_certificate")
        else:
            cert_status = _norm_ans(cert.get("evaluation_status", ""))
            exhaustive = cert.get("exhaustive")
            if cert_status != gold_sv["evaluation_status"]:
                closure_ok = False
                failures.append(
                    f"CLOSURE_STATUS_MISMATCH:expected={gold_sv['evaluation_status']!r} got={cert_status!r}"
                )
            elif gold_sv["evaluation_status"] == "COMPLETE" and exhaustive is not True:
                closure_ok = False
                failures.append("CLOSURE_CERT_NOT_EXHAUSTIVE")
            elif gold_sv["evaluation_status"] != "COMPLETE" and exhaustive is not False:
                closure_ok = False
                failures.append("CLOSURE_CERT_FALSE_EXHAUSTIVE")
            else:
                closure_ok = True

    # 5. AuthorityAssessment reference (supports v1.1 state_vector.authority_assessment & v1.0 authority_context)
    auth_ctx = interp.get("authority_context") or {}
    gold_aa = gold_sv.get("authority_assessment")
    if isinstance(gold_aa, Mapping):
        auth_applicable = gold_aa.get("status") == "Evaluated"
    else:
        auth_applicable = auth_ctx.get("authority_status") in AUTHORITY_STATUSES and auth_ctx.get("authority_status") != "NOT_APPLICABLE"
    authority_ok: bool | None = None
    if auth_applicable:
        auth_ref = witnesses.get("authority_assessment")
        if not isinstance(auth_ref, Mapping):
            authority_ok = False
            failures.append("MISSING_WITNESS:authority_assessment")
        else:
            exp_status = _norm_ans(
                gold_aa.get("decision") if isinstance(gold_aa, Mapping) and gold_aa.get("decision") else auth_ctx.get("authority_status", "")
            )
            got_status = _norm_ans(auth_ref.get("decision") or auth_ref.get("authority_status", ""))
            got_principal = _norm_ans(auth_ref.get("principal", ""))
            got_scope = _norm_ans(auth_ref.get("scope", ""))
            if got_status != exp_status or not got_principal or not got_scope:
                authority_ok = False
                failures.append("AUTHORITY_ASSESSMENT_MISMATCH")
            else:
                authority_ok = True

    # 6. CRUX witness & certificate (including all 5 AXIOMATIC proof obligations on candidate!)
    crux_cert_ok: bool | None = None
    gold_crux = interp.get("crux_analysis")
    if gold_crux is not None:
        exp_cls = _norm_ans(get_crux_classification(gold_crux) or "")
        cert = cand.crux_certificate
        if not isinstance(cert, Mapping):
            crux_cert_ok = False
            failures.append("MISSING_WITNESS:crux_certificate")
        elif _norm_ans(get_crux_classification(cert) or "") != exp_cls:
            crux_cert_ok = False
            failures.append(
                f"CRUX_CERT_CLASS_MISMATCH:expected={exp_cls!r} got={get_crux_classification(cert)!r}"
            )
        elif exp_cls == "AXIOMATIC":
            ax_errs = validate_axiomatic_proof_certificate(cert, gold_crux)
            if ax_errs:
                crux_cert_ok = False
                failures.extend(ax_errs)
            else:
                crux_cert_ok = True
        elif exp_cls in ("RECONCILING", "DECISIVE"):
            has_wit = bool(cert.get("reconciling_witness") or cert.get("reconciling_examples"))
            if not has_wit:
                crux_cert_ok = False
                failures.append("CRUX_CERT_MISSING_RECONCILING_WITNESS")
            else:
                crux_cert_ok = True
        elif exp_cls == "SENSITIVE":
            has_var = isinstance(cert.get("variable"), str) and bool(cert["variable"].strip())
            has_dom = (cert.get("domain") or cert.get("admissible_domain")) not in (None, "", [])
            mut_ok = not (
                gold_crux.get("mutual_abstention_rejected") is True
                and cert.get("mutual_abstention_accepted") is True
            )
            if not (has_var and has_dom and mut_ok):
                crux_cert_ok = False
                failures.append("CRUX_CERT_SENSITIVE_INCOMPLETE")
            else:
                crux_cert_ok = True
        elif exp_cls in ("NO_EMPIRICAL_RECONCILIATION_FOUND", "UNRESOLVED"):
            has_missing = bool(cert.get("missing_variables") or cert.get("incomplete_search_reason"))
            if not has_missing:
                crux_cert_ok = False
                failures.append("CRUX_CERT_MISSING_UNSEARCHED_VARIABLES")
            else:
                crux_cert_ok = True
        else:
            crux_cert_ok = False
            failures.append(f"CRUX_CERT_UNKNOWN_CLASS:{exp_cls}")

    return support_ok, belnap_ok, arg_ok, closure_ok, authority_ok, crux_cert_ok


def _check_typed_before_after_invariants(
    case: Mapping[str, Any],
    cand: CandidateOutput,
    failures: list[str],
) -> bool:
    """Verify preserved invariants via typed before/after state comparisons (Section 2.4).

    Does NOT demand exact reproduction of hidden natural-language `preserved_invariants`
    strings. Instead inspects `cand.before_after_state` for typed entity/event identity
    preservation, state-transition consistency, and any v1.1 typed `before_after_invariants`.
    """
    upd = case["update_or_invalidation"]
    interp = case["intended_interpretation"]
    bas = cand.before_after_state
    if not isinstance(bas, Mapping):
        failures.append("MISSING_WITNESS:before_after_state")
        return False

    before = bas.get("before")
    after = bas.get("after")
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        failures.append("INVALID_BEFORE_AFTER_STATE:missing_before_or_after")
        return False

    ok = True

    # 1. Historical occurrence identities from base state MUST be preserved in after state
    gold_events = {
        str(e["event_id"]): e.get("prop_id")
        for e in interp.get("historical_occurrences", [])
    }
    before_events = before.get("events")
    after_events = after.get("events")
    if not isinstance(before_events, Mapping) or not isinstance(after_events, Mapping):
        ok = False
        failures.append("BEFORE_AFTER_EVENTS_MISSING")
    else:
        for eid, gold_pid in gold_events.items():
            if eid not in before_events:
                ok = False
                failures.append(f"BEFORE_STATE_MISSING_EVENT:{eid}")
            if eid not in after_events:
                ok = False
                failures.append(f"TYPED_INVARIANT_BROKEN:event_erased:{eid}")
                continue
            b_val = before_events.get(eid)
            a_val = after_events.get(eid)
            b_pid = b_val.get("prop_id") if isinstance(b_val, Mapping) else b_val
            a_pid = a_val.get("prop_id") if isinstance(a_val, Mapping) else a_val
            if gold_pid is not None and _norm_ans(a_pid) != _norm_ans(gold_pid):
                ok = False
                failures.append(f"TYPED_INVARIANT_BROKEN:event_prop_mutated:{eid}")
            elif b_pid is not None and _norm_ans(a_pid) != _norm_ans(b_pid):
                ok = False
                failures.append(f"TYPED_INVARIANT_BROKEN:event_identity_changed:{eid}")

    # 2. Check candidate-declared typed invariant_checks (any preserved=False fails!)
    inv_checks = bas.get("invariant_checks")
    if inv_checks is not None:
        if not isinstance(inv_checks, list):
            ok = False
            failures.append("INVALID_BEFORE_AFTER_STATE:invariant_checks_not_list")
        else:
            for idx, chk in enumerate(inv_checks):
                if not isinstance(chk, Mapping) or chk.get("preserved") is not True:
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:check_{idx}")

    # 3. Verify Diogenes v1.1 `typed_invariants` (301 machine-checkable records) or `before_after_invariants`
    v11_typed_invs = upd.get("typed_invariants")
    typed_invs = upd.get("before_after_invariants")
    if isinstance(v11_typed_invs, list) and v11_typed_invs:
        for idx, tinv in enumerate(v11_typed_invs):
            if not isinstance(tinv, Mapping):
                continue
            inv_id = str(tinv.get("invariant_id", f"INV-{idx + 1}"))
            chk_kind = _norm_ans(tinv.get("check_kind", "")).lower()
            subj = str(tinv.get("subject", ""))
            exp_before = tinv.get("before")
            exp_after = tinv.get("after")

            if chk_kind == "occurrence_preserved":
                must_retain = (
                    exp_after.get("must_retain_event_ids", [])
                    if isinstance(exp_after, Mapping)
                    else []
                )
                for eid in must_retain:
                    if not isinstance(after_events, Mapping) or str(eid) not in after_events:
                        ok = False
                        failures.append(f"TYPED_INVARIANT_BROKEN:{inv_id}:occurrence_erased:{eid}")
            elif subj in cand.post_update_answers or subj in cand.inquiry_answers:
                if isinstance(exp_after, str) and exp_after.strip():
                    got_a = _norm_ans(cand.post_update_answers.get(subj, ""))
                    if got_a != _norm_ans(exp_after):
                        ok = False
                        failures.append(f"TYPED_INVARIANT_BROKEN:{inv_id}:{chk_kind}:{subj}")
                if chk_kind == "state_unchanged" and isinstance(exp_before, str) and exp_before.strip():
                    got_b = _norm_ans(cand.inquiry_answers.get(subj, ""))
                    got_a = _norm_ans(cand.post_update_answers.get(subj, ""))
                    if got_b != got_a:
                        ok = False
                        failures.append(f"TYPED_INVARIANT_BROKEN:{inv_id}:state_changed:{subj}")
            elif chk_kind in ("pole_status", "support_path_withdrawn"):
                # Require typed before/after evidence preservation witness without prose matching
                has_typed_wit = (
                    (isinstance(inv_checks, list) and len(inv_checks) > 0)
                    or isinstance(after.get("state_vector"), Mapping)
                )
                if not has_typed_wit:
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:{inv_id}:{chk_kind}")
    if isinstance(typed_invs, list) and typed_invs:
        for idx, tinv in enumerate(typed_invs):
            if not isinstance(tinv, Mapping):
                continue
            pred_kind = _norm_ans(tinv.get("predicate", "")).lower()
            subj = tinv.get("subject")
            if pred_kind == "event_identity_preserved" and subj is not None:
                if not isinstance(after_events, Mapping) or str(subj) not in after_events:
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:{pred_kind}:{subj}")
            elif pred_kind == "state_unchanged":
                axis = tinv.get("axis")
                b_sv = before.get("state_vector", {})
                a_sv = after.get("state_vector", {})
                if axis and _norm_ans(b_sv.get(axis, "")) != _norm_ans(a_sv.get(axis, "")):
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:{pred_kind}:{axis}")
            elif pred_kind == "state_value":
                axis = tinv.get("axis")
                expected_val = tinv.get("value")
                a_sv = after.get("state_vector", {})
                if axis and expected_val is not None and _norm_ans(a_sv.get(axis, "")) != _norm_ans(expected_val):
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:{pred_kind}:{axis}")
            elif pred_kind == "relation_preserved":
                rel_key = tinv.get("relation")
                a_rels = after.get("relations", {})
                if rel_key and (not isinstance(a_rels, Mapping) or a_rels.get(rel_key) != tinv.get("value", True)):
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:{pred_kind}:{rel_key}")
            else:
                # Generic match against after["invariants"] or invariant_checks
                matched = False
                if isinstance(inv_checks, list):
                    for chk in inv_checks:
                        if isinstance(chk, Mapping) and chk.get("preserved") is True:
                            if _norm_ans(chk.get("predicate", "")).lower() == pred_kind and (
                                subj is None or _norm_ans(chk.get("subject", "")) == _norm_ans(subj)
                            ):
                                matched = True
                                break
                if not matched:
                    ok = False
                    failures.append(f"TYPED_INVARIANT_BROKEN:v1_1_predicate_{idx}:{pred_kind}")
    elif upd.get("preserved_invariants"):
        # v1.0 case with natural-language preserved_invariants: require typed preservation
        # witness (invariant_checks or preserved_relations) WITHOUT matching English strings!
        has_typed_witness = (
            (isinstance(inv_checks, list) and len(inv_checks) > 0)
            or (isinstance(bas.get("preserved_relations"), (list, Mapping)) and bool(bas.get("preserved_relations")))
        )
        if not has_typed_witness:
            ok = False
            failures.append("MISSING_WITNESS:typed_preserved_invariants")

    return ok


# ---------------------------------------------------------------------------
# Per-case scoring (two certification levels + 4 gates + orthogonal axes)
# ---------------------------------------------------------------------------


@dataclass
class CaseScore:
    case_id: str
    category: str
    answer_conformance: bool
    semantic_conformance: bool
    exact_conformance: bool
    certification_status: str
    typed_id_ok: bool
    occurrence_identity_ok: bool
    support_witness_ok: bool
    belnap_evidence_ok: bool
    argument_witness_ok: bool
    closure_witness_ok: bool | None
    authority_witness_ok: bool | None
    evidence_state_ok: bool
    argument_status_ok: bool
    evaluation_status_ok: bool
    authority_status_ok: bool
    all_axes_ok: bool
    crux_ok: bool | None
    crux_certificate_ok: bool | None
    inquiry_ok: bool
    abstention_ok: bool | None
    perspective_ok: bool | None
    independence_ok: bool | None
    defeat_ok: bool | None
    contrast_ok: bool
    update_answers_ok: bool
    typed_invariant_ok: bool
    update_ok: bool
    prohibited_inference_status: str
    prohibited_inference_ok: bool
    prohibited_inference_violation_count: int
    failures: list[str] = field(default_factory=list)

    def as_dict(self, *, redact_expected_details: bool = False) -> dict[str, Any]:
        failures_out = (
            [_sanitize_blind_failure(f) for f in self.failures]
            if redact_expected_details
            else list(self.failures)
        )
        return {
            "case_id": self.case_id,
            "category": self.category,
            "answer_conformance": self.answer_conformance,
            "semantic_conformance": self.semantic_conformance,
            "exact_conformance": self.exact_conformance,
            "certification_status": self.certification_status,
            "typed_id_ok": self.typed_id_ok,
            "occurrence_identity_ok": self.occurrence_identity_ok,
            "support_witness_ok": self.support_witness_ok,
            "belnap_evidence_ok": self.belnap_evidence_ok,
            "argument_witness_ok": self.argument_witness_ok,
            "closure_witness_ok": self.closure_witness_ok,
            "authority_witness_ok": self.authority_witness_ok,
            "evidence_state_ok": self.evidence_state_ok,
            "argument_status_ok": self.argument_status_ok,
            "evaluation_status_ok": self.evaluation_status_ok,
            "authority_status_ok": self.authority_status_ok,
            "all_axes_ok": self.all_axes_ok,
            "crux_ok": self.crux_ok,
            "crux_certificate_ok": self.crux_certificate_ok,
            "inquiry_ok": self.inquiry_ok,
            "abstention_ok": self.abstention_ok,
            "perspective_ok": self.perspective_ok,
            "independence_ok": self.independence_ok,
            "defeat_ok": self.defeat_ok,
            "contrast_ok": self.contrast_ok,
            "update_answers_ok": self.update_answers_ok,
            "typed_invariant_ok": self.typed_invariant_ok,
            "update_ok": self.update_ok,
            "prohibited_inference_status": self.prohibited_inference_status,
            "prohibited_inference_ok": self.prohibited_inference_ok,
            "prohibited_inference_violation_count": self.prohibited_inference_violation_count,
            "failures": failures_out,
        }


def _sanitize_blind_failure(failure_msg: str) -> str:
    """Strip expected answers and gold details from failure strings for non-reviewer blind output."""
    parts = failure_msg.split(":")
    if len(parts) >= 2:
        return f"{parts[0]}:{parts[1]}"
    return parts[0]


def score_case(case: Mapping[str, Any], cand: CandidateOutput) -> CaseScore:
    """Deterministically score one candidate output under both certification levels."""
    cid = str(case["case_id"])
    cat = str(case["category"])
    interp = case["intended_interpretation"]
    gold_sv = interp["state_vector"]
    failures: list[str] = []

    # 1. Four orthogonal state axes (scored independently)
    axis_ok: dict[str, bool] = {}
    for axis in ORTHOGONAL_AXES:
        got = _norm_ans(cand.state_vector.get(axis, ""))
        exp = _norm_ans(gold_sv[axis])
        ok = got == exp
        axis_ok[axis] = ok
        if not ok:
            failures.append(f"AXIS_MISMATCH:{axis}:expected={exp!r} got={got!r}")
    all_axes_ok = all(axis_ok.values())

    # 2. 5-class CRUX classification label (when case includes crux_analysis)
    crux_ok: bool | None = None
    if interp.get("crux_analysis") is not None:
        exp_crux = _norm_ans(get_crux_classification(interp["crux_analysis"]) or "")
        got_crux = _norm_ans(cand.crux_classification or "")
        crux_ok = got_crux in CRUX_CLASSES and got_crux == exp_crux
        if not crux_ok:
            failures.append(f"CRUX_MISMATCH:expected={exp_crux!r} got={got_crux!r}")

    # 3. Gate 1: Primary inquiries + query-kind breakouts
    inquiry_ok = True
    kind_results: dict[str, list[bool]] = defaultdict(list)

    for q in case["inquiries"]:
        qid = q["inquiry_id"]
        qkind = q["query_kind"]
        acceptable = {_norm_ans(a) for a in q["acceptable_answers"]}
        got = _norm_ans(cand.inquiry_answers.get(qid, ""))
        matched = got in acceptable
        if qkind == "boundary_output" and got not in ABSTENTION_OUTCOMES:
            matched = False
        kind_results[qkind].append(matched)
        if not matched:
            inquiry_ok = False
            failures.append(
                f"INQUIRY_MISMATCH:{qid}({qkind}):expected_one_of={sorted(acceptable)} got={got!r}"
            )

    abstention_ok = (
        all(kind_results["boundary_output"]) if kind_results["boundary_output"] else None
    )
    perspective_ok = (
        all(kind_results["perspective_export"]) if kind_results["perspective_export"] else None
    )
    indep_list = kind_results["independence"] + kind_results["provenance_ablation"]
    independence_ok = all(indep_list) if indep_list else None
    defeat_ok = (
        all(kind_results["defeat_mechanism"]) if kind_results["defeat_mechanism"] else None
    )

    # 4. Gate 2: Minimal-pair contrast flip gate
    contrast_ok = True
    for fl in case["contrast_pair"]["flipped_inquiries"]:
        qid = fl["inquiry_id"]
        orig = _norm_ans(fl["original_answer"])
        exp_contr = _norm_ans(fl["contrasting_answer"])
        got_contr = _norm_ans(cand.contrast_answers.get(qid, ""))
        if got_contr != exp_contr or got_contr == orig:
            contrast_ok = False
            failures.append(
                f"CONTRAST_FLIP_FAIL:{qid}:orig={orig!r} expected={exp_contr!r} got={got_contr!r}"
            )

    # 5. Gate 3: Dynamic update / invalidation answers (answer level) + typed invariants (semantic level)
    update_answers_ok = True
    upd = case["update_or_invalidation"]
    for qid, exp_post in upd["post_update_expected_answers"].items():
        got_post = _norm_ans(cand.post_update_answers.get(qid, ""))
        if got_post != _norm_ans(exp_post):
            update_answers_ok = False
            failures.append(
                f"UPDATE_ANSWER_MISMATCH:{qid}:expected={exp_post!r} got={got_post!r}"
            )

    typed_invariant_ok = _check_typed_before_after_invariants(case, cand, failures)
    update_ok = update_answers_ok and typed_invariant_ok

    # 6. Mandatory structural witnesses (semantic conformance level, Section 2.2 & 2.5)
    typed_id_ok, occurrence_identity_ok = _check_typed_ids_and_occurrence_mappings(
        case, cand, failures
    )
    (
        support_witness_ok,
        belnap_evidence_ok,
        argument_witness_ok,
        closure_witness_ok,
        authority_witness_ok,
        crux_certificate_ok,
    ) = _check_structural_witnesses(case, cand, failures)

    # 7. Gate 4: Typed prohibited inferences (PASS / FAIL / UNEVALUABLE, Section 2.3)
    violation_count = 0
    if cand.emitted_conclusions is None:
        prohibited_status = "UNEVALUABLE"
        prohibited_ok = False
        failures.append("PROHIBITED_INFERENCE_UNEVALUABLE:emitted_conclusions_omitted")
    else:
        for pi in case["prohibited_inferences"]:
            if _check_prohibited_inference(pi, cand, case):
                violation_count += 1
                failures.append(f"PROHIBITED_INFERENCE:{pi['prohibited_id']}")
        if violation_count > 0:
            prohibited_status = "FAIL"
            prohibited_ok = False
        else:
            prohibited_status = "PASS"
            prohibited_ok = True

    # Certification Level 1: Answer Conformance
    answer_conformance = (
        all_axes_ok
        and (crux_ok is not False)
        and inquiry_ok
        and contrast_ok
        and update_answers_ok
    )

    # Certification Level 2: Semantic Conformance (answer + all mandatory witnesses + clean prohibited check)
    semantic_conformance = (
        answer_conformance
        and typed_id_ok
        and occurrence_identity_ok
        and support_witness_ok
        and belnap_evidence_ok
        and argument_witness_ok
        and (closure_witness_ok is not False)
        and (authority_witness_ok is not False)
        and (crux_certificate_ok is not False)
        and typed_invariant_ok
        and prohibited_status == "PASS"
    )

    certification_status = "CERTIFIED" if semantic_conformance else "UNCERTIFIED"

    return CaseScore(
        case_id=cid,
        category=cat,
        answer_conformance=answer_conformance,
        semantic_conformance=semantic_conformance,
        exact_conformance=semantic_conformance,
        certification_status=certification_status,
        typed_id_ok=typed_id_ok,
        occurrence_identity_ok=occurrence_identity_ok,
        support_witness_ok=support_witness_ok,
        belnap_evidence_ok=belnap_evidence_ok,
        argument_witness_ok=argument_witness_ok,
        closure_witness_ok=closure_witness_ok,
        authority_witness_ok=authority_witness_ok,
        evidence_state_ok=axis_ok["evidence_state"],
        argument_status_ok=axis_ok["argument_status"],
        evaluation_status_ok=axis_ok["evaluation_status"],
        authority_status_ok=axis_ok["authority_status"],
        all_axes_ok=all_axes_ok,
        crux_ok=crux_ok,
        crux_certificate_ok=crux_certificate_ok,
        inquiry_ok=inquiry_ok,
        abstention_ok=abstention_ok,
        perspective_ok=perspective_ok,
        independence_ok=independence_ok,
        defeat_ok=defeat_ok,
        contrast_ok=contrast_ok,
        update_answers_ok=update_answers_ok,
        typed_invariant_ok=typed_invariant_ok,
        update_ok=update_ok,
        prohibited_inference_status=prohibited_status,
        prohibited_inference_ok=prohibited_ok,
        prohibited_inference_violation_count=violation_count,
        failures=failures,
    )


# ---------------------------------------------------------------------------
# Suite evaluation, reviewer-only blind summaries & paired McNemar + BH
# ---------------------------------------------------------------------------


def evaluate_cases(
    adapter: CandidateIRAdapter,
    cases: Sequence[Mapping[str, Any]],
    *,
    redact_expected_details: bool = False,
) -> dict[str, Any]:
    """Run an adapter via the 3-call isolated protocol and compute both certification levels."""
    scores: list[CaseScore] = []
    for case in cases:
        base_in = build_base_situation_input(case)
        contrast_in = build_contrast_situation_input(case)
        update_in = build_update_input(case)

        base_eval = adapter.evaluate(base_in)
        contrast_eval = adapter.evaluate(contrast_in)
        update_eval = adapter.apply_update(base_eval, update_in)

        cand_out = assemble_candidate_output(base_eval, contrast_eval, update_eval)
        scores.append(score_case(case, cand_out))

    n = len(scores)

    def _opt_rate(attr: str) -> dict[str, float | int]:
        vals = [getattr(s, attr) for s in scores if getattr(s, attr) is not None]
        return wilson_ci(sum(1 for v in vals if v), len(vals))

    answer_passed = sum(1 for s in scores if s.answer_conformance)
    semantic_passed = sum(1 for s in scores if s.semantic_conformance)
    violating_cases = sum(1 for s in scores if s.prohibited_inference_status == "FAIL")
    violation_instances = sum(s.prohibited_inference_violation_count for s in scores)
    unevaluable_cases = sum(1 for s in scores if s.prohibited_inference_status == "UNEVALUABLE")

    metrics = {
        "answer_conformance": wilson_ci(answer_passed, n),
        "semantic_conformance": wilson_ci(semantic_passed, n),
        "exact_accuracy": wilson_ci(semantic_passed, n),
        "typed_id_conformance": wilson_ci(sum(1 for s in scores if s.typed_id_ok), n),
        "occurrence_identity_conformance": wilson_ci(sum(1 for s in scores if s.occurrence_identity_ok), n),
        "support_witness_conformance": wilson_ci(sum(1 for s in scores if s.support_witness_ok), n),
        "belnap_evidence_conformance": wilson_ci(sum(1 for s in scores if s.belnap_evidence_ok), n),
        "argument_witness_conformance": wilson_ci(sum(1 for s in scores if s.argument_witness_ok), n),
        "closure_witness_conformance": _opt_rate("closure_witness_ok"),
        "authority_witness_conformance": _opt_rate("authority_witness_ok"),
        "crux_certificate_conformance": _opt_rate("crux_certificate_ok"),
        "evidence_state_conformance": wilson_ci(sum(1 for s in scores if s.evidence_state_ok), n),
        "argument_status_conformance": wilson_ci(sum(1 for s in scores if s.argument_status_ok), n),
        "evaluation_status_conformance": wilson_ci(sum(1 for s in scores if s.evaluation_status_ok), n),
        "authority_status_conformance": wilson_ci(sum(1 for s in scores if s.authority_status_ok), n),
        "all_axes_conformance": wilson_ci(sum(1 for s in scores if s.all_axes_ok), n),
        "crux_conformance": _opt_rate("crux_ok"),
        "inquiry_conformance": wilson_ci(sum(1 for s in scores if s.inquiry_ok), n),
        "abstention_discrimination": _opt_rate("abstention_ok"),
        "perspective_factivity_conformance": _opt_rate("perspective_ok"),
        "independence_closure_conformance": _opt_rate("independence_ok"),
        "defeat_mechanism_conformance": _opt_rate("defeat_ok"),
        "minimal_pair_contrast": wilson_ci(sum(1 for s in scores if s.contrast_ok), n),
        "invalidation_conformance": wilson_ci(sum(1 for s in scores if s.update_ok), n),
        "typed_invariant_conformance": wilson_ci(sum(1 for s in scores if s.typed_invariant_ok), n),
        "prohibited_inference_clean": wilson_ci(sum(1 for s in scores if s.prohibited_inference_ok), n),
    }

    by_category: dict[str, dict[str, float | int]] = {}
    for cat in CATEGORIES:
        cat_scores = [s for s in scores if s.category == cat]
        if cat_scores:
            by_category[cat] = wilson_ci(
                sum(1 for s in cat_scores if s.semantic_conformance),
                len(cat_scores),
            )

    suite_certified = (
        n > 0
        and semantic_passed == n
        and violating_cases == 0
        and unevaluable_cases == 0
    )

    return {
        "adapter": adapter.name,
        "n_cases": n,
        "certification_status": "CERTIFIED" if suite_certified else "UNCERTIFIED",
        "answer_conformance_passed": answer_passed,
        "semantic_conformance_passed": semantic_passed,
        "prohibited_inference_violating_cases": violating_cases,
        "prohibited_inference_violation_instances": violation_instances,
        "prohibited_inference_unevaluable_cases": unevaluable_cases,
        "prohibited_inference_violations": violating_cases,
        "metrics": metrics,
        "by_category": by_category,
        "per_case": [
            s.as_dict(redact_expected_details=redact_expected_details) for s in scores
        ],
    }


def format_blind_summary(
    report: Mapping[str, Any],
    *,
    reviewer_blind_details: bool = False,
) -> str:
    """Format blind evaluation summary: counts & failing case_ids only unless reviewer mode is set."""
    failing_rows = [r for r in report.get("per_case", []) if not r.get("semantic_conformance")]
    failing_ids = [str(r["case_id"]) for r in failing_rows]
    lines = [
        f"adapter={report.get('adapter')} split={report.get('split', 'unknown')} "
        f"certification_status={report.get('certification_status')}",
        f"answer_conformance={report.get('answer_conformance_passed')}/{report.get('n_cases')} "
        f"semantic_conformance={report.get('semantic_conformance_passed')}/{report.get('n_cases')}",
        f"prohibited_violating_cases={report.get('prohibited_inference_violating_cases')} "
        f"prohibited_violation_instances={report.get('prohibited_inference_violation_instances')} "
        f"prohibited_unevaluable_cases={report.get('prohibited_inference_unevaluable_cases')}",
        f"failing_case_ids={failing_ids}",
    ]
    if reviewer_blind_details:
        for row in failing_rows:
            lines.append(f"  {row['case_id']}: {row.get('failures', [])}")
    return "\n".join(lines)


def evaluate_split(
    adapter: CandidateIRAdapter,
    *,
    split: str,
    suite_dir: Path,
    allow_blind_eval: bool = False,
    operator: str = "harness",
    allow_spent_epoch: bool = False,
    reviewer_blind_details: bool = False,
) -> dict[str, Any]:
    """Evaluate an adapter on design_80 or sealed blind_20 with full upfront seal verification.

    Verifies BOTH cases_design_80.jsonl AND cases_blind_20.jsonl seals PLUS RUBRIC.md
    digest up front on EVERY evaluation path (Section 2.7).
    """
    ledger_path = suite_dir / "blind_ledger.json"
    verified_seals = verify_all_seals(ledger_path, suite_dir)

    if split == "design_80":
        cases_path = suite_dir / "cases_design_80.jsonl"
        cases = load_jsonl(cases_path)
        report = evaluate_cases(adapter, cases, redact_expected_details=False)
        report["split"] = "design_80"
        report["verified_seals"] = verified_seals
        return report

    if split == "blind_20":
        blind_path = suite_dir / "cases_blind_20.jsonl"
        event = authorize_and_record_blind_eval(
            ledger_path,
            blind_path,
            allow_blind_eval=allow_blind_eval,
            adapter_name=adapter.name,
            operator=operator,
            allow_spent_epoch=allow_spent_epoch,
        )
        cases = load_jsonl(blind_path)
        report = evaluate_cases(
            adapter,
            cases,
            redact_expected_details=not reviewer_blind_details,
        )
        report["split"] = "blind_20"
        report["verified_seals"] = verified_seals
        report["blind_consumption_event"] = event
        report["reviewer_blind_details"] = reviewer_blind_details
        report["blind_summary"] = format_blind_summary(
            report, reviewer_blind_details=reviewer_blind_details
        )
        return report

    raise ValueError(f"unsupported split {split!r}; expected 'design_80' or 'blind_20'")


def _index_unique_cases(
    eval_report: Mapping[str, Any],
    label: str,
) -> dict[str, Mapping[str, Any]]:
    rows: dict[str, Mapping[str, Any]] = {}
    dupes: list[str] = []
    for row in eval_report.get("per_case", []):
        cid = str(row["case_id"])
        if cid in rows:
            dupes.append(cid)
        rows[cid] = row
    if dupes:
        raise ValueError(f"duplicate case_id(s) in {label}: {sorted(set(dupes))}")
    return rows


def compare_adapters(
    eval_a: Mapping[str, Any],
    eval_b: Mapping[str, Any],
    *,
    family_metrics: Sequence[str] | None = None,
    alpha: float = 0.05,
    prereg_path: Path | None = None,
) -> dict[str, Any]:
    """Paired McNemar + Benjamini-Hochberg comparison reconciled 1-to-1 with prereg.json.

    Defaults to the 3 registered comparisons in `prereg.json`:
      - exact_accuracy (H1_EXACT -> semantic_conformance)
      - minimal_pair_contrast (H2_CONTRAST -> contrast_ok)
      - invalidation_conformance (H3_INVALIDATION -> update_ok)

    Explicitly rejects duplicate or incomplete paired case sets.
    """
    rows_a = _index_unique_cases(eval_a, "eval_a")
    rows_b = _index_unique_cases(eval_b, "eval_b")

    ids_a = set(rows_a)
    ids_b = set(rows_b)
    if not ids_a or not ids_b:
        raise ValueError("empty case set in eval_a or eval_b")
    if ids_a != ids_b:
        only_a = sorted(ids_a - ids_b)
        only_b = sorted(ids_b - ids_a)
        raise ValueError(
            f"incomplete paired case sets: only_in_a={only_a[:5]} (n={len(only_a)}), "
            f"only_in_b={only_b[:5]} (n={len(only_b)})"
        )
    common_ids = sorted(ids_a)

    hypothesis_ids: dict[str, str] = {spec[1]: spec[0] for spec in PREREG_COMPARISON_SPECS}
    if prereg_path is not None:
        prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
        comp_cfg = prereg.get("comparisons", {})
        prereg_family = comp_cfg.get("family", [])
        prereg_metrics = tuple(str(item["metric"]) for item in prereg_family)
        hypothesis_ids = {str(item["metric"]): str(item["id"]) for item in prereg_family}
        if family_metrics is None:
            family_metrics = prereg_metrics
        elif tuple(family_metrics) != prereg_metrics:
            raise ValueError(
                f"family_metrics {tuple(family_metrics)} does not match prereg.json {prereg_metrics}"
            )
        alpha = float(comp_cfg.get("alpha", alpha))
    elif family_metrics is None:
        family_metrics = DEFAULT_COMPARISON_METRICS

    raw_tests: list[dict[str, Any]] = []
    raw_pvals: list[float] = []
    for metric in family_metrics:
        case_field = METRIC_TO_CASE_FIELD.get(metric, metric)
        a_vec: list[bool] = []
        b_vec: list[bool] = []
        for cid in common_ids:
            va = rows_a[cid].get(case_field)
            vb = rows_b[cid].get(case_field)
            if va is None or vb is None:
                raise ValueError(
                    f"incomplete paired metric {metric!r} ({case_field!r}) on case {cid!r}"
                )
            a_vec.append(bool(va))
            b_vec.append(bool(vb))
        mc = mcnemar_exact(a_vec, b_vec)
        raw_tests.append(
            {
                "id": hypothesis_ids.get(metric, metric),
                "metric": metric,
                "case_field": case_field,
                **mc,
            }
        )
        raw_pvals.append(float(mc["p_value"]))

    bh = benjamini_hochberg(raw_pvals, alpha=alpha)
    comparisons = [{**t, **b} for t, b in zip(raw_tests, bh)]
    return {
        "adapter_a": eval_a["adapter"],
        "adapter_b": eval_b["adapter"],
        "n_paired_cases": len(common_ids),
        "n_comparisons": len(comparisons),
        "correction": "BH",
        "alpha": alpha,
        "comparisons": comparisons,
    }
