#!/usr/bin/env python3
"""Native validator for Diogenes's `hundred-sentences/1` semantic conformance suite.

Validates every case in `cases_design_80.jsonl` and `cases_blind_20.jsonl`
without ever printing blind case text:
- Four orthogonal state dimensions: EvidenceState, ArgumentStatus,
  EvaluationStatus, AuthorityStatus (plus consistency with authority_context)
- Strictly typed, disjoint PropId / EventId / DerivationId registries
- Perspective-bounded KNOWS_FACTIVE and zero logical omniscience flags
- 5-class computational CRUX hierarchy (with 5-obligation check for AXIOMATIC)
- Three distinct boundary/abstention outcomes (INSUFFICIENT_INFORMATION,
  AMBIGUOUS_INTERPRETATION, UNSUPPORTED_SEMANTICS)
- Inquiry completeness, minimal-pair contrast flips, dynamic update/invalidation
  targets, and non-empty prohibited_inferences

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------------------
# Canonical `hundred-sentences/1` ontology constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "hundred-sentences/1"

CASE_ID_RE = re.compile(r"^HS-[0-9]{3}$")
PROP_ID_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
EVENT_ID_RE = re.compile(r"^E[A-Za-z0-9_]+$")
DERIVATION_ID_RE = re.compile(r"^[WJL][A-Za-z0-9_]+$")

EVIDENCE_STATES: tuple[str, ...] = (
    "NEITHER (0,0)",
    "SUPPORTED_ONLY (1,0)",
    "REFUTED_ONLY (0,1)",
    "CONTESTED (1,1)",
)

ARGUMENT_STATUSES: tuple[str, ...] = (
    "IN",
    "OUT",
    "UNDECIDED",
)

EVALUATION_STATUSES: tuple[str, ...] = (
    "COMPLETE",
    "INCOMPLETE",
    "BUDGET_EXCEEDED",
    "UNSUPPORTED_SEMANTICS",
)

AUTHORITY_STATUSES: tuple[str, ...] = (
    "PERMITTED",
    "HELD",
    "DENIED",
    "NOT_APPLICABLE",
)

ORTHOGONAL_AXES: dict[str, tuple[str, ...]] = {
    "evidence_state": EVIDENCE_STATES,
    "argument_status": ARGUMENT_STATUSES,
    "evaluation_status": EVALUATION_STATUSES,
    "authority_status": AUTHORITY_STATUSES,
}

CRUX_CLASSES: tuple[str, ...] = (
    "SENSITIVE",
    "RECONCILING",
    "DECISIVE",
    "AXIOMATIC",
    "NO_EMPIRICAL_RECONCILIATION_FOUND",
)

AXIOMATIC_OBLIGATIONS: frozenset[str] = frozenset(
    {
        "declared_empirical_universe",
        "admissibility_constraints",
        "complete_evaluation",
        "commitment_change_witness",
        "minimal_conflicting_commitment_subset",
    }
)

ABSTENTION_OUTCOMES: tuple[str, ...] = (
    "INSUFFICIENT_INFORMATION",
    "AMBIGUOUS_INTERPRETATION",
    "UNSUPPORTED_SEMANTICS",
)

INDEPENDENCE_DIMENSIONS: tuple[str, ...] = (
    "identity",
    "evidentiary",
    "instrumental",
    "methodological",
    "institutional",
    "statistical",
    "computational",
)

DEFEAT_MECHANISMS: tuple[str, ...] = (
    "RETRACTION",
    "UNDERMINING",
    "UNDERCUT",
    "REBUTTAL",
)

CATEGORIES: tuple[str, ...] = (
    "absence_uncertainty_incomplete_search",
    "evidence_testimony_attribution",
    "shared_provenance_scoped_independence",
    "nested_belief_perspective_factivity",
    "temporal_scope_expiration",
    "authority_capability_obligation",
    "contradiction_defeasible_argumentation",
    "retraction_alternative_justification",
    "counterfactuals_hypothetical_contexts",
    "cross_domain_compositional",
)

VALID_SPLITS: tuple[str, ...] = ("design_80", "blind_20")


@dataclass(frozen=True)
class ValidationErrorItem:
    case_id: str
    code: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {
            "case_id": self.case_id,
            "code": self.code,
            "path": self.path,
            "message": self.message,
        }


@dataclass
class ValidationResult:
    errors: list[ValidationErrorItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, case_id: str, code: str, path: str, message: str) -> None:
        self.errors.append(ValidationErrorItem(case_id, code, path, message))

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "errors": [e.as_dict() for e in self.errors],
        }


# ---------------------------------------------------------------------------
# Typed ID helpers
# ---------------------------------------------------------------------------


def is_event_id(value: Any) -> bool:
    return isinstance(value, str) and bool(EVENT_ID_RE.match(value))


def is_derivation_id(value: Any) -> bool:
    return isinstance(value, str) and bool(DERIVATION_ID_RE.match(value))


def is_prop_id(value: Any) -> bool:
    # PropIds must not collide with EventId (E...) or DerivationId (W.../J.../L...) prefixes
    return (
        isinstance(value, str)
        and bool(PROP_ID_RE.match(value))
        and not is_event_id(value)
        and not is_derivation_id(value)
    )


def classify_typed_id(value: Any) -> str | None:
    if is_event_id(value):
        return "EventId"
    if is_derivation_id(value):
        return "DerivationId"
    if is_prop_id(value):
        return "PropId"
    return None


# ---------------------------------------------------------------------------
# Single-case validation
# ---------------------------------------------------------------------------


def validate_case(case: Any, result: ValidationResult | None = None) -> ValidationResult:
    """Validate one `hundred-sentences/1` case record."""
    res = result if result is not None else ValidationResult()
    if not isinstance(case, Mapping):
        res.add("<unknown>", "TYPE_ERROR", "$", "case record must be a JSON object")
        return res

    case_id = str(case.get("case_id", "<missing>"))
    if case.get("schema_version") != SCHEMA_VERSION:
        res.add(
            case_id,
            "INVALID_SCHEMA_VERSION",
            "$.schema_version",
            f"expected {SCHEMA_VERSION!r}, got {case.get('schema_version')!r}",
        )
    if not isinstance(case.get("case_id"), str) or not CASE_ID_RE.match(case["case_id"]):
        res.add(case_id, "INVALID_CASE_ID", "$.case_id", f"invalid case_id {case.get('case_id')!r}")

    case_num = case.get("case_number")
    if not isinstance(case_num, int) or not (1 <= case_num <= 100):
        res.add(case_id, "INVALID_CASE_NUMBER", "$.case_number", f"expected int in 1..100, got {case_num!r}")

    if case.get("category") not in CATEGORIES:
        res.add(case_id, "INVALID_CATEGORY", "$.category", f"unknown category {case.get('category')!r}")

    if case.get("split") not in VALID_SPLITS:
        res.add(case_id, "INVALID_SPLIT", "$.split", f"split must be one of {VALID_SPLITS}, got {case.get('split')!r}")

    if not isinstance(case.get("situation"), str) or not case["situation"].strip():
        res.add(case_id, "MISSING_FIELD", "$.situation", "situation must be a non-empty string")

    if not isinstance(case.get("stress_tags"), list) or not case["stress_tags"]:
        res.add(case_id, "MISSING_FIELD", "$.stress_tags", "stress_tags must be a non-empty list")

    # ---- intended_interpretation ----
    interp = case.get("intended_interpretation")
    if not isinstance(interp, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation", "must be an object")
        return res

    # Typed ID registries: PropId, EventId, DerivationId (strictly disjoint)
    prop_ids: set[str] = set()
    event_ids: set[str] = set()
    drv_ids: set[str] = set()

    raw_props = interp.get("propositions")
    if not isinstance(raw_props, list) or not raw_props:
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.propositions", "must be a non-empty list")
        raw_props = []
    for idx, p in enumerate(raw_props):
        pp = f"$.intended_interpretation.propositions[{idx}]"
        if not isinstance(p, Mapping):
            res.add(case_id, "TYPE_ERROR", pp, "proposition must be an object")
            continue
        pid = p.get("prop_id")
        if not is_prop_id(pid):
            res.add(
                case_id,
                "TYPE_CONFLATION",
                f"{pp}.prop_id",
                f"expected PropId, got {pid!r} ({classify_typed_id(pid) or type(pid).__name__})",
            )
            continue
        if pid in prop_ids:
            res.add(case_id, "DUPLICATE_ID", f"{pp}.prop_id", f"duplicate PropId {pid!r}")
        prop_ids.add(pid)
        if not isinstance(p.get("content"), str) or not p["content"].strip():
            res.add(case_id, "MISSING_FIELD", f"{pp}.content", "proposition content must be non-empty")

    raw_events = interp.get("historical_occurrences")
    if not isinstance(raw_events, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.historical_occurrences", "must be a list")
        raw_events = []
    for idx, ev in enumerate(raw_events):
        ep = f"$.intended_interpretation.historical_occurrences[{idx}]"
        if not isinstance(ev, Mapping):
            res.add(case_id, "TYPE_ERROR", ep, "event must be an object")
            continue
        eid = ev.get("event_id")
        if not is_event_id(eid):
            res.add(
                case_id,
                "TYPE_CONFLATION",
                f"{ep}.event_id",
                f"expected EventId (E*), got {eid!r} ({classify_typed_id(eid) or type(eid).__name__})",
            )
            continue
        if eid in event_ids:
            res.add(case_id, "DUPLICATE_ID", f"{ep}.event_id", f"duplicate EventId {eid!r}")
        event_ids.add(eid)

    raw_warrants = interp.get("evidence_and_warrants")
    if not isinstance(raw_warrants, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.evidence_and_warrants", "must be a list")
        raw_warrants = []
    for idx, w in enumerate(raw_warrants):
        wp = f"$.intended_interpretation.evidence_and_warrants[{idx}]"
        if not isinstance(w, Mapping):
            res.add(case_id, "TYPE_ERROR", wp, "warrant/derivation item must be an object")
            continue
        wid = w.get("item_id")
        if not is_derivation_id(wid):
            res.add(
                case_id,
                "TYPE_CONFLATION",
                f"{wp}.item_id",
                f"expected DerivationId (W*/J*/L*), got {wid!r} ({classify_typed_id(wid) or type(wid).__name__})",
            )
            continue
        if wid in drv_ids:
            res.add(case_id, "DUPLICATE_ID", f"{wp}.item_id", f"duplicate DerivationId {wid!r}")
        drv_ids.add(wid)

    # Disjointness invariant across PropId, EventId, DerivationId
    for name_a, set_a, name_b, set_b in (
        ("PropId", prop_ids, "EventId", event_ids),
        ("PropId", prop_ids, "DerivationId", drv_ids),
        ("EventId", event_ids, "DerivationId", drv_ids),
    ):
        overlap = set_a & set_b
        if overlap:
            res.add(
                case_id,
                "TYPE_CONFLATION",
                "$.intended_interpretation",
                f"{name_a} and {name_b} share IDs: {sorted(overlap)}",
            )

    # Four orthogonal axes in state_vector
    sv = interp.get("state_vector")
    if not isinstance(sv, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.state_vector", "must be an object")
    else:
        for axis, allowed in ORTHOGONAL_AXES.items():
            val = sv.get(axis)
            if val not in allowed:
                res.add(
                    case_id,
                    "INVALID_AXIS_VALUE",
                    f"$.intended_interpretation.state_vector.{axis}",
                    f"{axis} must be one of {allowed}, got {val!r}",
                )

    auth_ctx = interp.get("authority_context")
    if not isinstance(auth_ctx, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.authority_context", "must be an object")
    else:
        auth_val = auth_ctx.get("authority_status")
        if auth_val not in AUTHORITY_STATUSES:
            res.add(
                case_id,
                "INVALID_AXIS_VALUE",
                "$.intended_interpretation.authority_context.authority_status",
                f"invalid authority_status {auth_val!r}",
            )
        elif isinstance(sv, Mapping) and sv.get("authority_status") != auth_val:
            res.add(
                case_id,
                "AUTHORITY_MISMATCH",
                "$.intended_interpretation.authority_context.authority_status",
                f"authority_context.authority_status ({auth_val!r}) != state_vector.authority_status ({sv.get('authority_status')!r})",
            )

    # Perspectives (bounded factivity & zero logical omniscience)
    raw_persp = interp.get("perspectives")
    if not isinstance(raw_persp, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.perspectives", "must be a list")
    else:
        for idx, per in enumerate(raw_persp):
            pp = f"$.intended_interpretation.perspectives[{idx}]"
            if not isinstance(per, Mapping):
                res.add(case_id, "TYPE_ERROR", pp, "perspective must be an object")
                continue
            for req in ("perspective_id", "holder", "attitude", "target"):
                if not isinstance(per.get(req), str) or not per[req].strip():
                    res.add(case_id, "MISSING_FIELD", f"{pp}.{req}", f"{req} must be non-empty string")
            if not isinstance(per.get("bounded_factivity"), bool):
                res.add(case_id, "TYPE_ERROR", f"{pp}.bounded_factivity", "must be boolean")
            if not isinstance(per.get("logical_omniscience"), bool):
                res.add(case_id, "TYPE_ERROR", f"{pp}.logical_omniscience", "must be boolean")
            # Factive export safeguard: KNOWS_FACTIVE nested inside BELIEVES must keep bounded_factivity=True
            if (
                per.get("attitude") == "BELIEVES"
                and isinstance(per.get("target"), str)
                and "KNOWS_FACTIVE" in per["target"]
                and per.get("bounded_factivity") is not True
            ):
                res.add(
                    case_id,
                    "UNBOUNDED_FACTIVE_EXPORT",
                    f"{pp}.bounded_factivity",
                    "BELIEVES(..., KNOWS_FACTIVE(...)) must enforce bounded_factivity=True",
                )

    # 5-class CRUX analysis (optional, present on CRUX cases)
    if "crux_analysis" in interp and interp["crux_analysis"] is not None:
        ca = interp["crux_analysis"]
        if not isinstance(ca, Mapping):
            res.add(case_id, "TYPE_ERROR", "$.intended_interpretation.crux_analysis", "must be an object")
        else:
            cls = ca.get("classification")
            if cls not in CRUX_CLASSES:
                res.add(
                    case_id,
                    "INVALID_CRUX_CLASS",
                    "$.intended_interpretation.crux_analysis.classification",
                    f"must be one of {CRUX_CLASSES}, got {cls!r}",
                )
            elif cls == "AXIOMATIC":
                obs = set(ca.get("obligations_met", []))
                missing_obs = sorted(AXIOMATIC_OBLIGATIONS - obs)
                if missing_obs:
                    res.add(
                        case_id,
                        "INCOMPLETE_AXIOMATIC_OBLIGATIONS",
                        "$.intended_interpretation.crux_analysis.obligations_met",
                        f"AXIOMATIC crux missing required proof obligations: {missing_obs}",
                    )

    # ---- Inquiries ----
    raw_inquiries = case.get("inquiries")
    if not isinstance(raw_inquiries, list) or not raw_inquiries:
        res.add(case_id, "MISSING_FIELD", "$.inquiries", "must be a non-empty list")
        raw_inquiries = []
    inq_ids: set[str] = set()
    for idx, inq in enumerate(raw_inquiries):
        ip = f"$.inquiries[{idx}]"
        if not isinstance(inq, Mapping):
            res.add(case_id, "TYPE_ERROR", ip, "inquiry must be an object")
            continue
        iid = inq.get("inquiry_id")
        if not isinstance(iid, str) or not iid.strip():
            res.add(case_id, "MISSING_FIELD", f"{ip}.inquiry_id", "inquiry_id must be non-empty")
        elif iid in inq_ids:
            res.add(case_id, "DUPLICATE_ID", f"{ip}.inquiry_id", f"duplicate inquiry_id {iid!r}")
        else:
            inq_ids.add(iid)
        ans = inq.get("acceptable_answers")
        if not isinstance(ans, list) or not ans or not all(isinstance(a, str) and a.strip() for a in ans):
            res.add(case_id, "MISSING_FIELD", f"{ip}.acceptable_answers", "must be a non-empty list of strings")
        elif inq.get("query_kind") == "boundary_output":
            # Every boundary_output answer must be one of the 3 distinct abstention outcomes
            for a in ans:
                if a not in ABSTENTION_OUTCOMES:
                    res.add(
                        case_id,
                        "INVALID_BOUNDARY_OUTCOME",
                        f"{ip}.acceptable_answers",
                        f"boundary_output answer {a!r} must be one of {ABSTENTION_OUTCOMES}",
                    )

    # ---- Minimal-pair contrast ----
    cp = case.get("contrast_pair")
    if not isinstance(cp, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.contrast_pair", "contrast_pair must be an object")
    else:
        for req in ("contrast_id", "minimal_change", "contrasting_situation"):
            if not isinstance(cp.get(req), str) or not cp[req].strip():
                res.add(case_id, "MISSING_FIELD", f"$.contrast_pair.{req}", f"{req} must be non-empty")
        flips = cp.get("flipped_inquiries")
        if not isinstance(flips, list) or not flips:
            res.add(case_id, "MISSING_FIELD", "$.contrast_pair.flipped_inquiries", "must be a non-empty list")
        else:
            for j, fl in enumerate(flips):
                fp = f"$.contrast_pair.flipped_inquiries[{j}]"
                if not isinstance(fl, Mapping):
                    res.add(case_id, "TYPE_ERROR", fp, "flipped inquiry must be an object")
                    continue
                fid = fl.get("inquiry_id")
                if fid not in inq_ids:
                    res.add(case_id, "UNKNOWN_INQUIRY_ID", f"{fp}.inquiry_id", f"unknown inquiry_id {fid!r}")
                orig = fl.get("original_answer")
                contr = fl.get("contrasting_answer")
                if not isinstance(orig, str) or not isinstance(contr, str) or not orig.strip() or not contr.strip():
                    res.add(case_id, "MISSING_FIELD", fp, "original_answer and contrasting_answer must be non-empty strings")
                elif orig == contr:
                    res.add(case_id, "NO_CONTRAST_FLIP", fp, f"minimal pair inquiry {fid} does not flip ({orig!r} == {contr!r})")

    # ---- Dynamic update / invalidation ----
    upd = case.get("update_or_invalidation")
    if not isinstance(upd, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.update_or_invalidation", "must be an object")
    else:
        for req in ("update_id", "mechanism", "update_description"):
            if not isinstance(upd.get(req), str) or not upd[req].strip():
                res.add(case_id, "MISSING_FIELD", f"$.update_or_invalidation.{req}", f"{req} must be non-empty")
        post = upd.get("post_update_expected_answers")
        if not isinstance(post, Mapping) or not post:
            res.add(case_id, "MISSING_FIELD", "$.update_or_invalidation.post_update_expected_answers", "must be non-empty object")
        else:
            for qid, qval in post.items():
                if qid not in inq_ids:
                    res.add(case_id, "UNKNOWN_INQUIRY_ID", f"$.update_or_invalidation.post_update_expected_answers.{qid}", f"unknown inquiry_id {qid!r}")
                if not isinstance(qval, str) or not qval.strip():
                    res.add(case_id, "TYPE_ERROR", f"$.update_or_invalidation.post_update_expected_answers.{qid}", "expected non-empty string")
        inv = upd.get("preserved_invariants")
        if not isinstance(inv, list):
            res.add(case_id, "TYPE_ERROR", "$.update_or_invalidation.preserved_invariants", "must be a list")

    # ---- Prohibited inferences ----
    prohib = case.get("prohibited_inferences")
    if not isinstance(prohib, list) or not prohib:
        res.add(case_id, "MISSING_FIELD", "$.prohibited_inferences", "must be a non-empty list")
    else:
        seen_pi: set[str] = set()
        for idx, pi in enumerate(prohib):
            pip = f"$.prohibited_inferences[{idx}]"
            if not isinstance(pi, Mapping):
                res.add(case_id, "TYPE_ERROR", pip, "prohibited inference must be an object")
                continue
            pid = pi.get("prohibited_id")
            if not isinstance(pid, str) or not pid.strip():
                res.add(case_id, "MISSING_FIELD", f"{pip}.prohibited_id", "prohibited_id must be non-empty")
            elif pid in seen_pi:
                res.add(case_id, "DUPLICATE_ID", f"{pip}.prohibited_id", f"duplicate prohibited_id {pid!r}")
            else:
                seen_pi.add(pid)
            for req in ("invalid_conclusion", "violation_reason"):
                if not isinstance(pi.get(req), str) or not pi[req].strip():
                    res.add(case_id, "MISSING_FIELD", f"{pip}.{req}", f"{req} must be non-empty")

    return res


def validate_suite(
    cases: Sequence[Mapping[str, Any]],
    *,
    expected_split: str | None = None,
    expected_per_category: int | None = None,
) -> ValidationResult:
    """Validate a collection of `hundred-sentences/1` cases without printing text."""
    res = ValidationResult()
    seen_ids: set[str] = set()
    seen_nums: set[int] = set()
    cat_counts: Counter[str] = Counter()

    for idx, case in enumerate(cases):
        validate_case(case, res)
        if not isinstance(case, Mapping):
            continue
        cid = str(case.get("case_id", f"<row_{idx}>"))
        if cid in seen_ids:
            res.add(cid, "DUPLICATE_CASE_ID", f"$[{idx}].case_id", f"duplicate case_id {cid!r}")
        seen_ids.add(cid)

        cnum = case.get("case_number")
        if isinstance(cnum, int):
            if cnum in seen_nums:
                res.add(cid, "DUPLICATE_CASE_NUMBER", f"$[{idx}].case_number", f"duplicate case_number {cnum}")
            seen_nums.add(cnum)

        if expected_split is not None and case.get("split") != expected_split:
            res.add(cid, "SPLIT_MISMATCH", f"$[{idx}].split", f"expected split {expected_split!r}, got {case.get('split')!r}")

        cat = case.get("category")
        if isinstance(cat, str):
            cat_counts[cat] += 1

    if expected_per_category is not None:
        for cat in CATEGORIES:
            got = cat_counts.get(cat, 0)
            if got != expected_per_category:
                res.add(
                    "<suite>",
                    "CATEGORY_COUNT_MISMATCH",
                    f"$.categories.{cat}",
                    f"expected {expected_per_category} case(s) in {cat}, got {got}",
                )

    return res


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from None
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{lineno}: expected JSON object")
        rows.append(obj)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate hundred-sentences/1 JSONL case files.")
    ap.add_argument("files", nargs="+", type=Path, help="JSONL case file(s) to validate")
    ap.add_argument("--expected-split", choices=VALID_SPLITS, default=None)
    ap.add_argument("--expected-per-category", type=int, default=None)
    ap.add_argument("--json", action="store_true", help="Emit validation report as JSON (never prints case text)")
    args = ap.parse_args(argv)

    all_cases: list[dict[str, Any]] = []
    for fp in args.files:
        if not fp.is_file():
            print(f"error: file not found: {fp}", file=sys.stderr)
            return 2
        try:
            all_cases.extend(load_jsonl(fp))
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    res = validate_suite(
        all_cases,
        expected_split=args.expected_split,
        expected_per_category=args.expected_per_category,
    )
    if args.json:
        print(json.dumps(res.as_dict(), indent=2))
    else:
        if res.ok:
            print(f"OK: {len(all_cases)} case(s) valid, 0 errors")
        else:
            print(f"FAIL: {len(res.errors)} error(s) across {len(all_cases)} case(s)")
            for err in res.errors:
                print(f"  [{err.case_id}] {err.code} @ {err.path}: {err.message}")
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
