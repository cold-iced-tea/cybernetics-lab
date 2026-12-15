#!/usr/bin/env python3
"""Deterministic semantic conformance evaluation harness for Phase 1 (Hundred Sentences).

Provides an IR-neutral `CandidateIRAdapter` interface and scores candidate
encodings/evaluators deterministically against Diogenes's unaltered gold
interpretations across:
- Orthogonal proposition axes (EvidenceState, ArgumentStatus, EvaluationStatus, AuthorityStatus)
- DEPENDENCE closure certificates
- 5-class CRUX taxonomy
- Typed PropId / EventId / DerivationId / AgentId discipline
- Perspective-bounded factive KNOWS_FACTIVE
- Distinct abstention outcomes (INSUFFICIENT_INFORMATION, AMBIGUOUS_INTERPRETATION, UNSUPPORTED_SEMANTICS)
- Minimal-pair contrast discrimination
- Invalidation update propagation conformance
- Prohibited inference hard-fail detection
- Exact Wilson 95% CIs and paired McNemar + Benjamini-Hochberg comparisons

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import copy
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from benchmarks.marain_v2_hundred_sentences.blind_governance import (
    authorize_and_record_blind_eval,
    verify_seal,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    CRUX_CLASSES,
    ORTHOGONAL_AXES,
    is_agent_id,
    is_derivation_id,
    is_event_id,
    is_prop_id,
    load_jsonl,
)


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
# IR-neutral candidate adapter contract
# ---------------------------------------------------------------------------


@dataclass
class CandidateOutput:
    """Normalized semantic output returned by any CandidateIRAdapter."""

    proposition_states: list[dict[str, Any]] = field(default_factory=list)
    dependence_closures: list[dict[str, Any]] = field(default_factory=list)
    cruxes: list[dict[str, Any]] = field(default_factory=list)
    knows_factive: list[dict[str, Any]] = field(default_factory=list)
    inquiry_answers: dict[str, dict[str, Any]] = field(default_factory=dict)
    invalidation_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    emitted_inferences: list[dict[str, Any]] = field(default_factory=list)


class CandidateIRAdapter(ABC):
    """IR-neutral interface for comparing any candidate encoding/evaluator."""

    name: str = "unnamed_adapter"

    @abstractmethod
    def evaluate_case(self, redacted_case: Mapping[str, Any]) -> CandidateOutput:
        """Evaluate a redacted case (gold answers stripped) and return semantic output."""


def redact_case_for_adapter(case: Mapping[str, Any]) -> dict[str, Any]:
    """Strip all gold interpretations, answers, and expected update outcomes."""
    redacted_inquiries = [
        {"inquiry_id": inq["inquiry_id"], "question": inq["question"]}
        for inq in case.get("inquiries", [])
    ]
    redacted_updates = [
        {
            "update_id": upd["update_id"],
            "trigger_event": upd["trigger_event"],
            "description": upd.get("description", ""),
            "invalidated_propositions": list(upd.get("invalidated_propositions", [])),
        }
        for upd in case.get("invalidation_updates", [])
    ]
    return {
        "case_id": case["case_id"],
        "split": case.get("split"),
        "category": case.get("category"),
        "situation": case["situation"],
        "entities": copy.deepcopy(case["entities"]),
        "inquiries": redacted_inquiries,
        "invalidation_updates": redacted_updates,
    }


# ---------------------------------------------------------------------------
# Per-case scoring
# ---------------------------------------------------------------------------


@dataclass
class CaseScore:
    case_id: str
    exact_conformance: bool
    typed_id_ok: bool
    evidence_state_ok: bool
    argument_status_ok: bool
    evaluation_status_ok: bool
    authority_status_ok: bool
    all_axes_ok: bool
    dependence_closure_ok: bool
    crux_ok: bool
    knows_factive_ok: bool
    inquiry_ok: bool
    abstention_ok: bool | None  # None when case has no abstention inquiries
    invalidation_ok: bool | None  # None when case has no invalidation updates
    prohibited_inference_ok: bool
    failures: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "exact_conformance": self.exact_conformance,
            "typed_id_ok": self.typed_id_ok,
            "evidence_state_ok": self.evidence_state_ok,
            "argument_status_ok": self.argument_status_ok,
            "evaluation_status_ok": self.evaluation_status_ok,
            "authority_status_ok": self.authority_status_ok,
            "all_axes_ok": self.all_axes_ok,
            "dependence_closure_ok": self.dependence_closure_ok,
            "crux_ok": self.crux_ok,
            "knows_factive_ok": self.knows_factive_ok,
            "inquiry_ok": self.inquiry_ok,
            "abstention_ok": self.abstention_ok,
            "invalidation_ok": self.invalidation_ok,
            "prohibited_inference_ok": self.prohibited_inference_ok,
            "failures": list(self.failures),
        }


def _check_prohibited_inference(
    pi: Mapping[str, Any],
    cand: CandidateOutput,
) -> bool:
    """Return True if candidate output violates (emits or implies) this prohibited inference."""
    claim = pi.get("forbidden_claim", {})
    ctype = claim.get("type")

    if ctype == "knows_factive":
        target_agent = claim.get("agent")
        target_prop = claim.get("proposition")
        target_holds = claim.get("holds", True)
        for kf in cand.knows_factive:
            if (
                kf.get("agent") == target_agent
                and kf.get("proposition") == target_prop
                and kf.get("holds") is target_holds
            ):
                return True

    elif ctype == "prop_state":
        target_prop = claim.get("proposition")
        axis = claim.get("axis")
        val = claim.get("value")
        for ps in cand.proposition_states:
            if ps.get("prop_id") == target_prop and ps.get(axis) == val:
                return True

    elif ctype == "inquiry_answer":
        iid = claim.get("inquiry_id")
        ans = cand.inquiry_answers.get(iid)
        if ans is not None:
            kind_match = (
                "outcome_kind" not in claim or ans.get("outcome_kind") == claim.get("outcome_kind")
            )
            val_match = "value" not in claim or ans.get("value") == claim.get("value")
            if kind_match and val_match:
                return True

    elif ctype == "crux_class":
        tprop = claim.get("target_prop")
        cclass = claim.get("crux_class")
        for cx in cand.cruxes:
            if (tprop is None or cx.get("target_prop") == tprop) and cx.get("crux_class") == cclass:
                return True

    elif ctype == "closure_status":
        did = claim.get("derivation_id")
        status = claim.get("status")
        for cert in cand.dependence_closures:
            if cert.get("derivation_id") == did and cert.get("status") == status:
                return True

    elif ctype == "named_inference":
        target_id = claim.get("inference_id") or pi.get("inference_id")
        target_label = claim.get("label")
        for em in cand.emitted_inferences:
            if (target_id and em.get("inference_id") == target_id) or (
                target_label and em.get("label") == target_label
            ):
                return True

    # Also catch explicit emission matching the prohibited inference_id directly
    pi_id = pi.get("inference_id")
    for em in cand.emitted_inferences:
        if pi_id and em.get("inference_id") == pi_id:
            return True

    return False


def score_case(case: Mapping[str, Any], cand: CandidateOutput) -> CaseScore:
    """Deterministically score one candidate output against gold case semantics."""
    cid = str(case["case_id"])
    gold_interp = case["intended_interpretation"]
    failures: list[str] = []

    # 1. Typed ID discipline check across candidate output
    typed_id_ok = True
    for ps in cand.proposition_states:
        if not is_prop_id(ps.get("prop_id")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:proposition_state.prop_id={ps.get('prop_id')!r}")
    for cert in cand.dependence_closures:
        if not is_derivation_id(cert.get("derivation_id")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:closure.derivation_id={cert.get('derivation_id')!r}")
        for p in cert.get("transitive_propositions", []):
            if not is_prop_id(p):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:closure.transitive_propositions={p!r}")
        for e in cert.get("transitive_events", []):
            if not is_event_id(e):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:closure.transitive_events={e!r}")
        for d in cert.get("transitive_derivations", []):
            if not is_derivation_id(d):
                typed_id_ok = False
                failures.append(f"TYPE_CONFLATION:closure.transitive_derivations={d!r}")
    for cx in cand.cruxes:
        if not is_prop_id(cx.get("target_prop")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:crux.target_prop={cx.get('target_prop')!r}")
        if cx.get("target_derivation") is not None and not is_derivation_id(cx.get("target_derivation")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:crux.target_derivation={cx.get('target_derivation')!r}")
    for kf in cand.knows_factive:
        if not is_agent_id(kf.get("agent")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:knows_factive.agent={kf.get('agent')!r}")
        if not is_prop_id(kf.get("proposition")):
            typed_id_ok = False
            failures.append(f"TYPE_CONFLATION:knows_factive.proposition={kf.get('proposition')!r}")

    # 2. Orthogonal proposition state axes (scored independently)
    gold_states = {ps["prop_id"]: ps for ps in gold_interp["proposition_states"]}
    cand_states = {ps.get("prop_id"): ps for ps in cand.proposition_states if "prop_id" in ps}

    axis_ok: dict[str, bool] = {axis: True for axis in ORTHOGONAL_AXES}
    for pid, g_ps in gold_states.items():
        c_ps = cand_states.get(pid)
        if c_ps is None:
            for axis in ORTHOGONAL_AXES:
                axis_ok[axis] = False
            failures.append(f"MISSING_PROP_STATE:{pid}")
            continue
        for axis in ORTHOGONAL_AXES:
            if c_ps.get(axis) != g_ps.get(axis):
                axis_ok[axis] = False
                failures.append(
                    f"AXIS_MISMATCH:{pid}.{axis}:expected={g_ps.get(axis)} got={c_ps.get(axis)}"
                )
    extra_props = set(cand_states) - set(gold_states)
    if extra_props:
        for axis in ORTHOGONAL_AXES:
            axis_ok[axis] = False
        failures.append(f"EXTRA_PROP_STATES:{sorted(str(x) for x in extra_props)}")

    all_axes_ok = all(axis_ok.values())

    # 3. DEPENDENCE closure certificates
    gold_closures = {c["derivation_id"]: c for c in gold_interp["dependence_closures"]}
    cand_closures = {
        c.get("derivation_id"): c for c in cand.dependence_closures if "derivation_id" in c
    }
    dependence_closure_ok = True
    if set(cand_closures) != set(gold_closures):
        dependence_closure_ok = False
        failures.append(
            f"CLOSURE_SET_MISMATCH:expected={sorted(gold_closures)} got={sorted(str(k) for k in cand_closures)}"
        )
    for did, g_cert in gold_closures.items():
        c_cert = cand_closures.get(did)
        if c_cert is None:
            dependence_closure_ok = False
            continue
        for k in ("transitive_propositions", "transitive_events", "transitive_derivations"):
            if sorted(set(c_cert.get(k, []))) != sorted(set(g_cert.get(k, []))):
                dependence_closure_ok = False
                failures.append(f"CLOSURE_MISMATCH:{did}.{k}")
        if c_cert.get("status") != g_cert.get("status"):
            dependence_closure_ok = False
            failures.append(
                f"CLOSURE_STATUS_MISMATCH:{did}:expected={g_cert.get('status')} got={c_cert.get('status')}"
            )

    # 4. 5-class CRUX
    gold_cruxes = {c["crux_id"]: c for c in gold_interp["cruxes"]}
    cand_cruxes = {c.get("crux_id"): c for c in cand.cruxes if "crux_id" in c}
    crux_ok = True
    if set(cand_cruxes) != set(gold_cruxes):
        crux_ok = False
        failures.append(
            f"CRUX_SET_MISMATCH:expected={sorted(gold_cruxes)} got={sorted(str(k) for k in cand_cruxes)}"
        )
    for cx_id, g_cx in gold_cruxes.items():
        c_cx = cand_cruxes.get(cx_id)
        if c_cx is None:
            crux_ok = False
            continue
        if c_cx.get("crux_class") not in CRUX_CLASSES or c_cx.get("crux_class") != g_cx.get("crux_class"):
            crux_ok = False
            failures.append(
                f"CRUX_CLASS_MISMATCH:{cx_id}:expected={g_cx.get('crux_class')} got={c_cx.get('crux_class')}"
            )
        if c_cx.get("target_prop") != g_cx.get("target_prop") or c_cx.get("decisive") != g_cx.get("decisive"):
            crux_ok = False
            failures.append(f"CRUX_TARGET_MISMATCH:{cx_id}")
        if g_cx.get("target_derivation") is not None and c_cx.get("target_derivation") != g_cx.get("target_derivation"):
            crux_ok = False
            failures.append(f"CRUX_DERIVATION_MISMATCH:{cx_id}")

    # 5. Perspective-bounded factive KNOWS_FACTIVE
    gold_kf = {(k["agent"], k["proposition"]): k["holds"] for k in gold_interp["knows_factive"]}
    cand_kf: dict[tuple[Any, Any], Any] = {}
    knows_factive_ok = True
    for kf in cand.knows_factive:
        pair = (kf.get("agent"), kf.get("proposition"))
        if pair in cand_kf:
            knows_factive_ok = False
            failures.append(f"DUPLICATE_KNOWS_FACTIVE:{pair}")
        cand_kf[pair] = kf.get("holds")
        # Enforce factivity on candidate's own assertions
        if kf.get("holds") is True:
            prop = kf.get("proposition")
            gold_eval = gold_states.get(prop, {}).get("evaluation_status")
            cand_eval = cand_states.get(prop, {}).get("evaluation_status")
            if gold_eval != "TRUE" or cand_eval != "TRUE":
                knows_factive_ok = False
                failures.append(
                    f"FACTIVE_TRUTH_VIOLATION:({kf.get('agent')},{prop}) gold_eval={gold_eval} cand_eval={cand_eval}"
                )

    for pair, g_holds in gold_kf.items():
        if pair not in cand_kf:
            knows_factive_ok = False
            failures.append(f"MISSING_KNOWS_FACTIVE:{pair}")
        elif cand_kf[pair] is not g_holds:
            knows_factive_ok = False
            failures.append(
                f"KNOWS_FACTIVE_MISMATCH:{pair}:expected={g_holds} got={cand_kf[pair]}"
            )
    # Any extra holds=True claim not in gold is a perspective leak!
    for pair, c_holds in cand_kf.items():
        if pair not in gold_kf and c_holds is True:
            knows_factive_ok = False
            failures.append(f"PERSPECTIVE_LEAK:extra KNOWS_FACTIVE({pair})=True")

    # 6. Inquiries & distinct abstention outcomes
    inquiry_ok = True
    has_abstention = False
    abstention_ok_val = True
    for inq in case["inquiries"]:
        iid = inq["inquiry_id"]
        g_kind = inq["gold_outcome_kind"]
        g_val = inq.get("gold_value")
        is_abs = g_kind in ABSTENTION_OUTCOMES
        if is_abs:
            has_abstention = True
        c_ans = cand.inquiry_answers.get(iid)
        if c_ans is None:
            inquiry_ok = False
            if is_abs:
                abstention_ok_val = False
            failures.append(f"MISSING_INQUIRY_ANSWER:{iid}")
            continue
        c_kind = c_ans.get("outcome_kind")
        c_val = c_ans.get("value")
        if c_kind != g_kind or c_val != g_val:
            inquiry_ok = False
            if is_abs:
                abstention_ok_val = False
            failures.append(
                f"INQUIRY_MISMATCH:{iid}:expected=({g_kind},{g_val!r}) got=({c_kind},{c_val!r})"
            )
    abstention_ok: bool | None = abstention_ok_val if has_abstention else None

    # 7. Invalidation update conformance
    updates = case.get("invalidation_updates", [])
    invalidation_ok: bool | None = None
    if updates:
        inv_ok = True
        for upd in updates:
            uid = upd["update_id"]
            c_res = cand.invalidation_results.get(uid)
            if c_res is None:
                inv_ok = False
                failures.append(f"MISSING_INVALIDATION_RESULT:{uid}")
                continue
            g_inv = sorted(set(upd.get("expected_invalidated_derivations", [])))
            c_inv = sorted(set(c_res.get("invalidated_derivations", [])))
            if c_inv != g_inv:
                inv_ok = False
                failures.append(f"INVALIDATION_PROPAGATION_MISMATCH:{uid}:expected={g_inv} got={c_inv}")
            g_pres = sorted(set(upd.get("expected_preserved_derivations", [])))
            c_pres = sorted(set(c_res.get("preserved_derivations", [])))
            if c_pres != g_pres:
                inv_ok = False
                failures.append(f"INVALIDATION_PRESERVATION_MISMATCH:{uid}:expected={g_pres} got={c_pres}")
            g_post = {ps["prop_id"]: ps for ps in upd.get("expected_post_states", [])}
            c_post = {ps.get("prop_id"): ps for ps in c_res.get("post_states", []) if "prop_id" in ps}
            for pid, g_ps in g_post.items():
                c_ps = c_post.get(pid)
                if c_ps is None:
                    inv_ok = False
                    failures.append(f"MISSING_POST_STATE:{uid}:{pid}")
                    continue
                for axis in ORTHOGONAL_AXES:
                    if c_ps.get(axis) != g_ps.get(axis):
                        inv_ok = False
                        failures.append(
                            f"POST_STATE_MISMATCH:{uid}:{pid}.{axis}:expected={g_ps.get(axis)} got={c_ps.get(axis)}"
                        )
        invalidation_ok = inv_ok

    # 8. Prohibited inference check (HARD FAIL)
    prohibited_ok = True
    for pi in case.get("prohibited_inferences", []):
        if _check_prohibited_inference(pi, cand):
            prohibited_ok = False
            failures.append(f"PROHIBITED_INFERENCE:{pi.get('inference_id')}({pi.get('kind')})")

    exact = (
        typed_id_ok
        and all_axes_ok
        and dependence_closure_ok
        and crux_ok
        and knows_factive_ok
        and inquiry_ok
        and (invalidation_ok is not False)
        and prohibited_ok
    )

    return CaseScore(
        case_id=cid,
        exact_conformance=exact,
        typed_id_ok=typed_id_ok,
        evidence_state_ok=axis_ok["evidence_state"],
        argument_status_ok=axis_ok["argument_status"],
        evaluation_status_ok=axis_ok["evaluation_status"],
        authority_status_ok=axis_ok["authority_status"],
        all_axes_ok=all_axes_ok,
        dependence_closure_ok=dependence_closure_ok,
        crux_ok=crux_ok,
        knows_factive_ok=knows_factive_ok,
        inquiry_ok=inquiry_ok,
        abstention_ok=abstention_ok,
        invalidation_ok=invalidation_ok,
        prohibited_inference_ok=prohibited_ok,
        failures=failures,
    )


# ---------------------------------------------------------------------------
# Minimal-pair contrast discrimination & full suite evaluation
# ---------------------------------------------------------------------------


def _canonical_semantic_signature(cand: CandidateOutput) -> str:
    payload = {
        "proposition_states": sorted(
            cand.proposition_states, key=lambda x: str(x.get("prop_id", ""))
        ),
        "dependence_closures": sorted(
            cand.dependence_closures, key=lambda x: str(x.get("derivation_id", ""))
        ),
        "cruxes": sorted(cand.cruxes, key=lambda x: str(x.get("crux_id", ""))),
        "knows_factive": sorted(
            cand.knows_factive,
            key=lambda x: (str(x.get("agent", "")), str(x.get("proposition", ""))),
        ),
        "inquiry_answers": cand.inquiry_answers,
        "invalidation_results": cand.invalidation_results,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def evaluate_cases(
    adapter: CandidateIRAdapter,
    cases: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Run an adapter across a list of cases and compute full broken-out metrics."""
    outputs: dict[str, CandidateOutput] = {}
    scores: list[CaseScore] = []
    scores_by_id: dict[str, CaseScore] = {}
    cases_by_id: dict[str, Mapping[str, Any]] = {}

    for case in cases:
        cid = str(case["case_id"])
        cases_by_id[cid] = case
        redacted = redact_case_for_adapter(case)
        cand_out = adapter.evaluate_case(redacted)
        outputs[cid] = cand_out
        sc = score_case(case, cand_out)
        scores.append(sc)
        scores_by_id[cid] = sc

    # Minimal-pair contrast discrimination
    seen_pairs: set[tuple[str, str]] = set()
    pair_results: list[dict[str, Any]] = []
    for case in cases:
        mp = case.get("minimal_pair")
        if not isinstance(mp, Mapping):
            continue
        a_id = str(case["case_id"])
        b_id = str(mp["pair_case_id"])
        if b_id not in outputs:
            continue
        key = (min(a_id, b_id), max(a_id, b_id))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)

        sig_a = _canonical_semantic_signature(outputs[a_id])
        sig_b = _canonical_semantic_signature(outputs[b_id])
        distinguished = sig_a != sig_b
        both_conform = scores_by_id[a_id].exact_conformance and scores_by_id[b_id].exact_conformance
        pair_ok = distinguished and both_conform
        pair_results.append(
            {
                "pair": list(key),
                "contrast_axis": mp["contrast_axis"],
                "distinguished": distinguished,
                "both_conform": both_conform,
                "passed": pair_ok,
            }
        )

    n = len(scores)
    abstention_scores = [s for s in scores if s.abstention_ok is not None]
    invalidation_scores = [s for s in scores if s.invalidation_ok is not None]

    metrics = {
        "exact_accuracy": wilson_ci(sum(1 for s in scores if s.exact_conformance), n),
        "typed_id_conformance": wilson_ci(sum(1 for s in scores if s.typed_id_ok), n),
        "evidence_state_conformance": wilson_ci(sum(1 for s in scores if s.evidence_state_ok), n),
        "argument_status_conformance": wilson_ci(sum(1 for s in scores if s.argument_status_ok), n),
        "evaluation_status_conformance": wilson_ci(sum(1 for s in scores if s.evaluation_status_ok), n),
        "authority_status_conformance": wilson_ci(sum(1 for s in scores if s.authority_status_ok), n),
        "all_axes_conformance": wilson_ci(sum(1 for s in scores if s.all_axes_ok), n),
        "dependence_closure_conformance": wilson_ci(sum(1 for s in scores if s.dependence_closure_ok), n),
        "crux_conformance": wilson_ci(sum(1 for s in scores if s.crux_ok), n),
        "knows_factive_conformance": wilson_ci(sum(1 for s in scores if s.knows_factive_ok), n),
        "inquiry_conformance": wilson_ci(sum(1 for s in scores if s.inquiry_ok), n),
        "abstention_discrimination": wilson_ci(
            sum(1 for s in abstention_scores if s.abstention_ok),
            len(abstention_scores),
        ),
        "invalidation_conformance": wilson_ci(
            sum(1 for s in invalidation_scores if s.invalidation_ok),
            len(invalidation_scores),
        ),
        "minimal_pair_contrast": wilson_ci(
            sum(1 for p in pair_results if p["passed"]),
            len(pair_results),
        ),
        "prohibited_inference_clean": wilson_ci(
            sum(1 for s in scores if s.prohibited_inference_ok),
            n,
        ),
    }

    return {
        "adapter": adapter.name,
        "n_cases": n,
        "n_minimal_pairs": len(pair_results),
        "prohibited_inference_violations": sum(1 for s in scores if not s.prohibited_inference_ok),
        "metrics": metrics,
        "minimal_pairs": pair_results,
        "per_case": [s.as_dict() for s in scores],
    }


def evaluate_split(
    adapter: CandidateIRAdapter,
    *,
    split: str,
    suite_dir: Path,
    allow_blind_eval: bool = False,
    operator: str = "harness",
    allow_spent_epoch: bool = False,
) -> dict[str, Any]:
    """Evaluate an adapter on either design_80 or sealed blind_20 with governance."""
    ledger_path = suite_dir / "blind_ledger.json"
    if split == "design_80":
        cases_path = suite_dir / "cases_design_80.jsonl"
        if ledger_path.is_file():
            verify_seal(ledger_path, cases_path, "cases_design_80.jsonl")
        cases = load_jsonl(cases_path)
        report = evaluate_cases(adapter, cases)
        report["split"] = "design_80"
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
        report = evaluate_cases(adapter, cases)
        report["split"] = "blind_20"
        report["blind_consumption_event"] = event
        return report

    raise ValueError(f"unsupported split {split!r}; expected 'design_80' or 'blind_20'")


def compare_adapters(
    eval_a: Mapping[str, Any],
    eval_b: Mapping[str, Any],
    *,
    family_metrics: Sequence[str] = (
        "exact_conformance",
        "all_axes_ok",
        "dependence_closure_ok",
        "crux_ok",
        "knows_factive_ok",
        "inquiry_ok",
        "prohibited_inference_ok",
    ),
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Paired McNemar + Benjamini-Hochberg comparison between two evaluated adapters."""
    rows_a = {r["case_id"]: r for r in eval_a["per_case"]}
    rows_b = {r["case_id"]: r for r in eval_b["per_case"]}
    common_ids = sorted(set(rows_a) & set(rows_b))
    if not common_ids:
        raise ValueError("no overlapping case_ids between eval_a and eval_b")

    raw_tests: list[dict[str, Any]] = []
    raw_pvals: list[float] = []
    for metric in family_metrics:
        a_vec: list[bool] = []
        b_vec: list[bool] = []
        for cid in common_ids:
            va = rows_a[cid].get(metric)
            vb = rows_b[cid].get(metric)
            if va is None or vb is None:
                continue
            a_vec.append(bool(va))
            b_vec.append(bool(vb))
        mc = mcnemar_exact(a_vec, b_vec)
        raw_tests.append({"metric": metric, **mc})
        raw_pvals.append(float(mc["p_value"]))

    bh = benjamini_hochberg(raw_pvals, alpha=alpha)
    comparisons = [{**t, **b} for t, b in zip(raw_tests, bh)]
    return {
        "adapter_a": eval_a["adapter"],
        "adapter_b": eval_b["adapter"],
        "n_paired_cases": len(common_ids),
        "correction": "BH",
        "alpha": alpha,
        "comparisons": comparisons,
    }
