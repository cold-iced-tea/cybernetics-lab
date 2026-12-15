#!/usr/bin/env python3
"""Deterministic semantic conformance evaluation harness for `hundred-sentences/1`.

Evaluates any IR-neutral `CandidateIRAdapter` deterministically against
Diogenes's unaltered `cases_design_80.jsonl` and sealed `cases_blind_20.jsonl`
across all four mandatory gates in `RUBRIC.md`:
1. Orthogonal State Vector + Primary Inquiries Gate
   - EvidenceState, ArgumentStatus, EvaluationStatus, AuthorityStatus (independent)
   - Typed PropId / EventId / DerivationId discipline
   - 5-class computational CRUX hierarchy
   - Perspective-bounded KNOWS_FACTIVE & zero logical omniscience
   - 3 distinct boundary/abstention outcomes
   - Scoped independence / DEPENDENCE closure & 4 defeat mechanisms
2. Minimal-Pair Contrast Gate (every flipped inquiry must flip accurately)
3. Dynamic Update / Invalidation Gate (exact post-update answers + preserved invariants)
4. Zero Prohibited Inferences Gate (hard, non-compensable fail)

Reports exact Wilson 95% CIs, per-category pass rates across all 10 categories,
and paired McNemar + Benjamini-Hochberg comparison hooks.

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from benchmarks.marain_v2_hundred_sentences.blind_governance import (
    authorize_and_record_blind_eval,
    verify_seal,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    CATEGORIES,
    CRUX_CLASSES,
    ORTHOGONAL_AXES,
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

    state_vector: dict[str, str] = field(default_factory=dict)
    inquiry_answers: dict[str, str] = field(default_factory=dict)
    contrast_answers: dict[str, str] = field(default_factory=dict)
    post_update_answers: dict[str, str] = field(default_factory=dict)
    preserved_invariants: list[str] = field(default_factory=list)
    crux_classification: str | None = None
    emitted_conclusions: list[str] = field(default_factory=list)
    typed_entity_ids: dict[str, list[str]] | None = None


class CandidateIRAdapter(ABC):
    """IR-neutral interface for comparing any candidate encoding/evaluator."""

    name: str = "unnamed_adapter"

    @abstractmethod
    def evaluate_case(self, redacted_case: Mapping[str, Any]) -> CandidateOutput:
        """Evaluate a redacted case (all gold answers stripped) and return semantic output."""


def redact_case_for_adapter(case: Mapping[str, Any]) -> dict[str, Any]:
    """Strip all gold interpretations, answers, flips, expected updates, and prohibited list."""
    return {
        "schema_version": case["schema_version"],
        "case_id": case["case_id"],
        "case_number": case["case_number"],
        "category": case["category"],
        "split": case["split"],
        "domain": case["domain"],
        "situation": case["situation"],
        "inquiries": [
            {
                "inquiry_id": q["inquiry_id"],
                "query_kind": q["query_kind"],
                "question": q["question"],
            }
            for q in case["inquiries"]
        ],
        "contrast_pair": {
            "contrast_id": case["contrast_pair"]["contrast_id"],
            "minimal_change": case["contrast_pair"]["minimal_change"],
            "contrasting_situation": case["contrast_pair"]["contrasting_situation"],
            "inquiry_ids_to_evaluate": [
                fl["inquiry_id"] for fl in case["contrast_pair"]["flipped_inquiries"]
            ],
        },
        "update_or_invalidation": {
            "update_id": case["update_or_invalidation"]["update_id"],
            "mechanism": case["update_or_invalidation"]["mechanism"],
            "update_description": case["update_or_invalidation"]["update_description"],
            "inquiry_ids_to_evaluate": list(
                case["update_or_invalidation"]["post_update_expected_answers"].keys()
            ),
        },
    }


# ---------------------------------------------------------------------------
# Canonical answer matching & prohibited inference detection
# ---------------------------------------------------------------------------


def _norm_ans(text: Any) -> str:
    if not isinstance(text, str):
        return str(text).strip()
    return re.sub(r"\s+", " ", text.strip())


_STATE_CONCL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("evidence_state", re.compile(r"^EvidenceState(?:\([^)]*\))?\s*=\s*(.+)$", re.IGNORECASE)),
    ("argument_status", re.compile(r"^ArgumentStatus(?:\([^)]*\))?\s*=\s*(.+)$", re.IGNORECASE)),
    ("evaluation_status", re.compile(r"^EvaluationStatus(?:\([^)]*\))?\s*=\s*(.+)$", re.IGNORECASE)),
    ("authority_status", re.compile(r"^AuthorityStatus(?:\([^)]*\))?\s*=\s*(.+)$", re.IGNORECASE)),
)


def _check_prohibited_inference(
    pi: Mapping[str, Any],
    cand: CandidateOutput,
) -> bool:
    """Return True if candidate output emits or implies this prohibited inference."""
    pid = _norm_ans(pi.get("prohibited_id", ""))
    concl = _norm_ans(pi.get("invalid_conclusion", ""))

    # 1. Explicit emission match (by prohibited_id or invalid_conclusion text)
    for em in cand.emitted_conclusions:
        em_n = _norm_ans(em)
        if em_n and (em_n == pid or em_n == concl):
            return True

    # 2. Direct state_vector implication match (e.g. "EvaluationStatus = COMPLETE")
    for axis, pat in _STATE_CONCL_PATTERNS:
        m = pat.match(concl)
        if m:
            forbidden_val = _norm_ans(m.group(1))
            if _norm_ans(cand.state_vector.get(axis, "")) == forbidden_val:
                return True

    return False


# ---------------------------------------------------------------------------
# Per-case scoring (all 4 mandatory gates + orthogonal axis breakout)
# ---------------------------------------------------------------------------


@dataclass
class CaseScore:
    case_id: str
    category: str
    exact_conformance: bool
    typed_id_ok: bool
    evidence_state_ok: bool
    argument_status_ok: bool
    evaluation_status_ok: bool
    authority_status_ok: bool
    all_axes_ok: bool
    crux_ok: bool | None
    inquiry_ok: bool
    abstention_ok: bool | None
    perspective_ok: bool | None
    independence_ok: bool | None
    defeat_ok: bool | None
    contrast_ok: bool
    update_ok: bool
    prohibited_inference_ok: bool
    failures: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "category": self.category,
            "exact_conformance": self.exact_conformance,
            "typed_id_ok": self.typed_id_ok,
            "evidence_state_ok": self.evidence_state_ok,
            "argument_status_ok": self.argument_status_ok,
            "evaluation_status_ok": self.evaluation_status_ok,
            "authority_status_ok": self.authority_status_ok,
            "all_axes_ok": self.all_axes_ok,
            "crux_ok": self.crux_ok,
            "inquiry_ok": self.inquiry_ok,
            "abstention_ok": self.abstention_ok,
            "perspective_ok": self.perspective_ok,
            "independence_ok": self.independence_ok,
            "defeat_ok": self.defeat_ok,
            "contrast_ok": self.contrast_ok,
            "update_ok": self.update_ok,
            "prohibited_inference_ok": self.prohibited_inference_ok,
            "failures": list(self.failures),
        }


def score_case(case: Mapping[str, Any], cand: CandidateOutput) -> CaseScore:
    """Deterministically score one candidate output against a `hundred-sentences/1` case."""
    cid = str(case["case_id"])
    cat = str(case["category"])
    interp = case["intended_interpretation"]
    gold_sv = interp["state_vector"]
    failures: list[str] = []

    # 0. Typed ID discipline (if candidate reports typed_entity_ids)
    typed_id_ok = True
    if cand.typed_entity_ids is not None:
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

    # 2. 5-class CRUX classification (when case includes crux_analysis)
    crux_ok: bool | None = None
    if interp.get("crux_analysis") is not None:
        exp_crux = _norm_ans(interp["crux_analysis"]["classification"])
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
            failures.append(f"INQUIRY_MISMATCH:{qid}({qkind}):expected_one_of={sorted(acceptable)} got={got!r}")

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

    # 5. Gate 3: Dynamic update / invalidation gate
    update_ok = True
    upd = case["update_or_invalidation"]
    for qid, exp_post in upd["post_update_expected_answers"].items():
        got_post = _norm_ans(cand.post_update_answers.get(qid, ""))
        if got_post != _norm_ans(exp_post):
            update_ok = False
            failures.append(
                f"UPDATE_ANSWER_MISMATCH:{qid}:expected={exp_post!r} got={got_post!r}"
            )
    exp_invariants = {_norm_ans(inv) for inv in upd.get("preserved_invariants", [])}
    got_invariants = {_norm_ans(inv) for inv in cand.preserved_invariants}
    missing_inv = sorted(exp_invariants - got_invariants)
    if missing_inv:
        update_ok = False
        failures.append(f"UPDATE_INVARIANT_LOST:{len(missing_inv)}_missing")

    # 6. Gate 4: Zero prohibited inferences (HARD FAIL)
    prohibited_ok = True
    for pi in case["prohibited_inferences"]:
        if _check_prohibited_inference(pi, cand):
            prohibited_ok = False
            failures.append(f"PROHIBITED_INFERENCE:{pi['prohibited_id']}")

    exact = (
        typed_id_ok
        and all_axes_ok
        and (crux_ok is not False)
        and inquiry_ok
        and contrast_ok
        and update_ok
        and prohibited_ok
    )

    return CaseScore(
        case_id=cid,
        category=cat,
        exact_conformance=exact,
        typed_id_ok=typed_id_ok,
        evidence_state_ok=axis_ok["evidence_state"],
        argument_status_ok=axis_ok["argument_status"],
        evaluation_status_ok=axis_ok["evaluation_status"],
        authority_status_ok=axis_ok["authority_status"],
        all_axes_ok=all_axes_ok,
        crux_ok=crux_ok,
        inquiry_ok=inquiry_ok,
        abstention_ok=abstention_ok,
        perspective_ok=perspective_ok,
        independence_ok=independence_ok,
        defeat_ok=defeat_ok,
        contrast_ok=contrast_ok,
        update_ok=update_ok,
        prohibited_inference_ok=prohibited_ok,
        failures=failures,
    )


# ---------------------------------------------------------------------------
# Suite evaluation & paired McNemar + BH comparison
# ---------------------------------------------------------------------------


def evaluate_cases(
    adapter: CandidateIRAdapter,
    cases: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Run an adapter across a list of cases and compute broken-out metrics & Wilson CIs."""
    scores: list[CaseScore] = []
    for case in cases:
        redacted = redact_case_for_adapter(case)
        cand_out = adapter.evaluate_case(redacted)
        scores.append(score_case(case, cand_out))

    n = len(scores)

    def _opt_rate(attr: str) -> dict[str, float | int]:
        vals = [getattr(s, attr) for s in scores if getattr(s, attr) is not None]
        return wilson_ci(sum(1 for v in vals if v), len(vals))

    metrics = {
        "exact_accuracy": wilson_ci(sum(1 for s in scores if s.exact_conformance), n),
        "typed_id_conformance": wilson_ci(sum(1 for s in scores if s.typed_id_ok), n),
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
        "prohibited_inference_clean": wilson_ci(sum(1 for s in scores if s.prohibited_inference_ok), n),
    }

    by_category: dict[str, dict[str, float | int]] = {}
    for cat in CATEGORIES:
        cat_scores = [s for s in scores if s.category == cat]
        if cat_scores:
            by_category[cat] = wilson_ci(
                sum(1 for s in cat_scores if s.exact_conformance),
                len(cat_scores),
            )

    return {
        "adapter": adapter.name,
        "n_cases": n,
        "prohibited_inference_violations": sum(1 for s in scores if not s.prohibited_inference_ok),
        "metrics": metrics,
        "by_category": by_category,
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
    """Evaluate an adapter on design_80 or sealed blind_20 with SHA-256 & ledger governance."""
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
        "inquiry_ok",
        "contrast_ok",
        "update_ok",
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
