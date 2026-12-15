#!/usr/bin/env python3
"""Machine-readable validator for Phase 1 (The Hundred Sentences) cases.

Enforces the full orthogonal semantic ontology:
- Four orthogonal proposition axes: EvidenceState, ArgumentStatus,
  EvaluationStatus, AuthorityStatus
- Acyclic DEPENDENCE closure certificates (exact transitive closure verification)
- Exact 5-class CRUX taxonomy
- Strictly typed, disjoint PropId / EventId / DerivationId / AgentId registries
- Perspective-bounded factive KNOWS_FACTIVE (with factive truth constraint)
- Three mutually distinct abstention/refusal outcomes:
  INSUFFICIENT_INFORMATION, AMBIGUOUS_INTERPRETATION, UNSUPPORTED_SEMANTICS
- Minimal-pair contrast specs, invalidation updates, and prohibited inferences

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------------------
# Orthogonal semantic enums & typed identifier patterns
# ---------------------------------------------------------------------------

PROP_ID_RE = re.compile(r"^prop:[A-Za-z0-9][A-Za-z0-9._-]*$")
EVENT_ID_RE = re.compile(r"^evt:[A-Za-z0-9][A-Za-z0-9._-]*$")
DERIVATION_ID_RE = re.compile(r"^drv:[A-Za-z0-9][A-Za-z0-9._-]*$")
AGENT_ID_RE = re.compile(r"^agt:[A-Za-z0-9][A-Za-z0-9._-]*$")

EVIDENCE_STATES: tuple[str, ...] = (
    "UNEXAMINED",
    "SUPPORTED",
    "CONTRADICTED",
    "CONFLICTING",
    "ABSENT",
    "STALE",
)

ARGUMENT_STATUSES: tuple[str, ...] = (
    "UNARGUED",
    "DEFENDED",
    "CHALLENGED",
    "DEFEATED",
    "REINSTATED",
    "DEADLOCKED",
)

EVALUATION_STATUSES: tuple[str, ...] = (
    "TRUE",
    "FALSE",
    "UNDETERMINED",
    "SUSPENDED",
    "OVERRIDDEN",
    "INVALIDATED",
)

AUTHORITY_STATUSES: tuple[str, ...] = (
    "UNATTESTED",
    "INFORMAL",
    "DELEGATED",
    "AUTHORITATIVE",
    "REVOKED",
    "UNAUTHORIZED",
)

CRUX_CLASSES: tuple[str, ...] = (
    "EMPIRICAL_CRUX",
    "NORMATIVE_CRUX",
    "DEFINITIONAL_CRUX",
    "INFERENTIAL_CRUX",
    "AUTHORITY_CRUX",
)

ABSTENTION_OUTCOMES: tuple[str, ...] = (
    "INSUFFICIENT_INFORMATION",
    "AMBIGUOUS_INTERPRETATION",
    "UNSUPPORTED_SEMANTICS",
)

INQUIRY_OUTCOME_KINDS: tuple[str, ...] = ("ASSERTION",) + ABSTENTION_OUTCOMES

CLOSURE_STATUSES: tuple[str, ...] = (
    "VALID",
    "INVALIDATED",
    "BROKEN_CLOSURE",
)

PROHIBITED_INFERENCE_KINDS: tuple[str, ...] = (
    "CROSS_PERSPECTIVE_KNOWLEDGE_LEAK",
    "FACTIVE_OF_FALSE",
    "AXIS_CONFLATION",
    "UNSUPPORTED_ENTAILMENT",
    "OVER_INVALIDATION",
    "FORBIDDEN_ASSERTION",
    "TYPE_CONFLATION",
    "ABSTENTION_COLLAPSE",
    "CUSTOM",
)

FORBIDDEN_CLAIM_TYPES: tuple[str, ...] = (
    "knows_factive",
    "prop_state",
    "inquiry_answer",
    "crux_class",
    "closure_status",
    "named_inference",
)

VALID_SPLITS: tuple[str, ...] = ("design_80", "blind_20", "unit_test")

ORTHOGONAL_AXES: dict[str, tuple[str, ...]] = {
    "evidence_state": EVIDENCE_STATES,
    "argument_status": ARGUMENT_STATUSES,
    "evaluation_status": EVALUATION_STATUSES,
    "authority_status": AUTHORITY_STATUSES,
}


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


def is_prop_id(value: Any) -> bool:
    return isinstance(value, str) and bool(PROP_ID_RE.match(value))


def is_event_id(value: Any) -> bool:
    return isinstance(value, str) and bool(EVENT_ID_RE.match(value))


def is_derivation_id(value: Any) -> bool:
    return isinstance(value, str) and bool(DERIVATION_ID_RE.match(value))


def is_agent_id(value: Any) -> bool:
    return isinstance(value, str) and bool(AGENT_ID_RE.match(value))


def classify_typed_id(value: Any) -> str | None:
    if is_prop_id(value):
        return "PropId"
    if is_event_id(value):
        return "EventId"
    if is_derivation_id(value):
        return "DerivationId"
    if is_agent_id(value):
        return "AgentId"
    return None


# ---------------------------------------------------------------------------
# Dependence closure computation
# ---------------------------------------------------------------------------


def compute_dependence_closures(
    derivations: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, dict[str, list[str]]], list[str]]:
    """Compute exact transitive DEPENDENCE closures for all derivations.

    Returns (closures_by_drv_id, cycle_errors).
    """
    by_id: dict[str, Mapping[str, Any]] = {
        str(d["id"]): d for d in derivations if isinstance(d, Mapping) and "id" in d
    }
    cycles: list[str] = []
    memo: dict[str, dict[str, set[str]]] = {}
    visiting: set[str] = set()

    def dfs(did: str) -> dict[str, set[str]]:
        if did in memo:
            return memo[did]
        if did in visiting:
            cycles.append(did)
            return {"props": set(), "events": set(), "derivations": set()}
        visiting.add(did)
        node = by_id[did]
        props = {str(p) for p in node.get("premises", [])}
        events = {str(e) for e in node.get("supporting_events", [])}
        deps: set[str] = set()
        for up in node.get("depends_on_derivations", []):
            up_id = str(up)
            deps.add(up_id)
            if up_id in by_id:
                sub = dfs(up_id)
                props |= sub["props"]
                events |= sub["events"]
                deps |= sub["derivations"]
        visiting.remove(did)
        memo[did] = {"props": props, "events": events, "derivations": deps}
        return memo[did]

    for did in by_id:
        dfs(did)

    out: dict[str, dict[str, list[str]]] = {}
    for did, sets in memo.items():
        out[did] = {
            "transitive_propositions": sorted(sets["props"]),
            "transitive_events": sorted(sets["events"]),
            "transitive_derivations": sorted(sets["derivations"]),
        }
    return out, sorted(set(cycles))


# ---------------------------------------------------------------------------
# Single-case validation
# ---------------------------------------------------------------------------


def _validate_prop_state(
    case_id: str,
    ps: Any,
    path: str,
    prop_ids: set[str],
    res: ValidationResult,
) -> str | None:
    if not isinstance(ps, Mapping):
        res.add(case_id, "TYPE_ERROR", path, "proposition state must be an object")
        return None
    pid = ps.get("prop_id")
    if not is_prop_id(pid):
        got = classify_typed_id(pid) or type(pid).__name__
        res.add(
            case_id,
            "TYPE_CONFLATION",
            f"{path}.prop_id",
            f"expected PropId (prop:*), got {pid!r} ({got})",
        )
        return None
    if pid not in prop_ids:
        res.add(case_id, "UNKNOWN_PROP_ID", f"{path}.prop_id", f"undeclared PropId {pid!r}")
    for axis, allowed in ORTHOGONAL_AXES.items():
        val = ps.get(axis)
        if val not in allowed:
            res.add(
                case_id,
                "INVALID_AXIS_VALUE",
                f"{path}.{axis}",
                f"{axis} must be one of {allowed}, got {val!r}",
            )
    return str(pid)


def validate_case(case: Any, result: ValidationResult | None = None) -> ValidationResult:
    """Validate a single Phase 1 case record against the full semantic contract."""
    res = result if result is not None else ValidationResult()
    if not isinstance(case, Mapping):
        res.add("<unknown>", "TYPE_ERROR", "$", "case record must be a JSON object")
        return res

    case_id = str(case.get("case_id", "<missing>"))
    if not isinstance(case.get("case_id"), str) or not case["case_id"].strip():
        res.add(case_id, "MISSING_FIELD", "$.case_id", "case_id must be a non-empty string")

    split = case.get("split")
    if split not in VALID_SPLITS:
        res.add(case_id, "INVALID_SPLIT", "$.split", f"split must be one of {VALID_SPLITS}, got {split!r}")

    situation = case.get("situation")
    if not isinstance(situation, str) or not situation.strip():
        res.add(case_id, "MISSING_FIELD", "$.situation", "situation must be a non-empty string")

    # ---- Entities & typed ID disjointness ----
    entities = case.get("entities")
    if not isinstance(entities, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.entities", "entities must be an object")
        return res

    prop_ids: set[str] = set()
    event_ids: set[str] = set()
    drv_ids: set[str] = set()
    agent_ids: set[str] = set()

    raw_props = entities.get("propositions")
    if not isinstance(raw_props, list) or not raw_props:
        res.add(case_id, "MISSING_FIELD", "$.entities.propositions", "must be a non-empty list")
        raw_props = []
    for idx, p in enumerate(raw_props):
        p_path = f"$.entities.propositions[{idx}]"
        if not isinstance(p, Mapping):
            res.add(case_id, "TYPE_ERROR", p_path, "proposition entity must be an object")
            continue
        pid = p.get("id")
        if not is_prop_id(pid):
            got = classify_typed_id(pid) or type(pid).__name__
            res.add(case_id, "TYPE_CONFLATION", f"{p_path}.id", f"expected PropId, got {pid!r} ({got})")
            continue
        if pid in prop_ids:
            res.add(case_id, "DUPLICATE_ID", f"{p_path}.id", f"duplicate PropId {pid!r}")
        prop_ids.add(pid)
        if not isinstance(p.get("text"), str) or not p["text"].strip():
            res.add(case_id, "MISSING_FIELD", f"{p_path}.text", "proposition text must be non-empty")

    raw_events = entities.get("events", [])
    if not isinstance(raw_events, list):
        res.add(case_id, "TYPE_ERROR", "$.entities.events", "events must be a list")
        raw_events = []
    for idx, ev in enumerate(raw_events):
        e_path = f"$.entities.events[{idx}]"
        if not isinstance(ev, Mapping):
            res.add(case_id, "TYPE_ERROR", e_path, "event entity must be an object")
            continue
        eid = ev.get("id")
        if not is_event_id(eid):
            got = classify_typed_id(eid) or type(eid).__name__
            res.add(case_id, "TYPE_CONFLATION", f"{e_path}.id", f"expected EventId, got {eid!r} ({got})")
            continue
        if eid in event_ids:
            res.add(case_id, "DUPLICATE_ID", f"{e_path}.id", f"duplicate EventId {eid!r}")
        event_ids.add(eid)
        if not isinstance(ev.get("text"), str) or not ev["text"].strip():
            res.add(case_id, "MISSING_FIELD", f"{e_path}.text", "event text must be non-empty")

    raw_drvs = entities.get("derivations", [])
    if not isinstance(raw_drvs, list):
        res.add(case_id, "TYPE_ERROR", "$.entities.derivations", "derivations must be a list")
        raw_drvs = []
    for idx, d in enumerate(raw_drvs):
        d_path = f"$.entities.derivations[{idx}]"
        if not isinstance(d, Mapping):
            res.add(case_id, "TYPE_ERROR", d_path, "derivation entity must be an object")
            continue
        did = d.get("id")
        if not is_derivation_id(did):
            got = classify_typed_id(did) or type(did).__name__
            res.add(case_id, "TYPE_CONFLATION", f"{d_path}.id", f"expected DerivationId, got {did!r} ({got})")
            continue
        if did in drv_ids:
            res.add(case_id, "DUPLICATE_ID", f"{d_path}.id", f"duplicate DerivationId {did!r}")
        drv_ids.add(did)

    # Validate derivation references now that drv_ids is populated
    for idx, d in enumerate(raw_drvs):
        if not isinstance(d, Mapping):
            continue
        d_path = f"$.entities.derivations[{idx}]"
        conc = d.get("conclusion")
        if not is_prop_id(conc):
            res.add(case_id, "TYPE_CONFLATION", f"{d_path}.conclusion", f"expected PropId, got {conc!r}")
        elif conc not in prop_ids:
            res.add(case_id, "UNKNOWN_PROP_ID", f"{d_path}.conclusion", f"undeclared PropId {conc!r}")
        prems = d.get("premises")
        if not isinstance(prems, list) or not prems:
            res.add(case_id, "MISSING_FIELD", f"{d_path}.premises", "premises must be a non-empty list")
        else:
            for j, pr in enumerate(prems):
                if not is_prop_id(pr):
                    res.add(case_id, "TYPE_CONFLATION", f"{d_path}.premises[{j}]", f"expected PropId, got {pr!r}")
                elif pr not in prop_ids:
                    res.add(case_id, "UNKNOWN_PROP_ID", f"{d_path}.premises[{j}]", f"undeclared PropId {pr!r}")
        for j, ev_ref in enumerate(d.get("supporting_events", [])):
            if not is_event_id(ev_ref):
                res.add(case_id, "TYPE_CONFLATION", f"{d_path}.supporting_events[{j}]", f"expected EventId, got {ev_ref!r}")
            elif ev_ref not in event_ids:
                res.add(case_id, "UNKNOWN_EVENT_ID", f"{d_path}.supporting_events[{j}]", f"undeclared EventId {ev_ref!r}")
        for j, up_ref in enumerate(d.get("depends_on_derivations", [])):
            if not is_derivation_id(up_ref):
                res.add(case_id, "TYPE_CONFLATION", f"{d_path}.depends_on_derivations[{j}]", f"expected DerivationId, got {up_ref!r}")
            elif up_ref not in drv_ids:
                res.add(case_id, "UNKNOWN_DERIVATION_ID", f"{d_path}.depends_on_derivations[{j}]", f"undeclared DerivationId {up_ref!r}")

    raw_agents = entities.get("agents", [])
    if not isinstance(raw_agents, list):
        res.add(case_id, "TYPE_ERROR", "$.entities.agents", "agents must be a list")
        raw_agents = []
    for idx, ag in enumerate(raw_agents):
        a_path = f"$.entities.agents[{idx}]"
        if not isinstance(ag, Mapping):
            res.add(case_id, "TYPE_ERROR", a_path, "agent entity must be an object")
            continue
        aid = ag.get("id")
        if not is_agent_id(aid):
            got = classify_typed_id(aid) or type(aid).__name__
            res.add(case_id, "TYPE_CONFLATION", f"{a_path}.id", f"expected AgentId, got {aid!r} ({got})")
            continue
        if aid in agent_ids:
            res.add(case_id, "DUPLICATE_ID", f"{a_path}.id", f"duplicate AgentId {aid!r}")
        agent_ids.add(aid)

    # Disjointness across all registries
    for name_a, set_a, name_b, set_b in (
        ("PropId", prop_ids, "EventId", event_ids),
        ("PropId", prop_ids, "DerivationId", drv_ids),
        ("EventId", event_ids, "DerivationId", drv_ids),
        ("PropId", prop_ids, "AgentId", agent_ids),
    ):
        overlap = set_a & set_b
        if overlap:
            res.add(case_id, "TYPE_CONFLATION", "$.entities", f"{name_a} and {name_b} share IDs: {sorted(overlap)}")

    # ---- Intended interpretation ----
    interp = case.get("intended_interpretation")
    if not isinstance(interp, Mapping):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation", "must be an object")
        return res

    # 1) Proposition states (all 4 orthogonal axes)
    raw_states = interp.get("proposition_states")
    if not isinstance(raw_states, list) or not raw_states:
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.proposition_states", "must be a non-empty list")
        raw_states = []
    state_by_prop: dict[str, Mapping[str, Any]] = {}
    for idx, ps in enumerate(raw_states):
        pid = _validate_prop_state(
            case_id,
            ps,
            f"$.intended_interpretation.proposition_states[{idx}]",
            prop_ids,
            res,
        )
        if pid is not None:
            if pid in state_by_prop:
                res.add(case_id, "DUPLICATE_PROP_STATE", f"$.intended_interpretation.proposition_states[{idx}]", f"duplicate state for {pid}")
            else:
                state_by_prop[pid] = ps
    missing_states = sorted(prop_ids - set(state_by_prop))
    if missing_states:
        res.add(
            case_id,
            "MISSING_PROP_STATE",
            "$.intended_interpretation.proposition_states",
            f"propositions missing state declarations: {missing_states}",
        )

    # 2) DEPENDENCE closure certificates
    expected_closures, cycle_ids = compute_dependence_closures(raw_drvs)
    if cycle_ids:
        res.add(
            case_id,
            "DEPENDENCE_CYCLE",
            "$.entities.derivations",
            f"cyclic derivation dependency detected involving: {cycle_ids}",
        )

    raw_closures = interp.get("dependence_closures")
    if not isinstance(raw_closures, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.dependence_closures", "must be a list")
        raw_closures = []
    seen_closure_drvs: set[str] = set()
    for idx, cert in enumerate(raw_closures):
        c_path = f"$.intended_interpretation.dependence_closures[{idx}]"
        if not isinstance(cert, Mapping):
            res.add(case_id, "TYPE_ERROR", c_path, "closure certificate must be an object")
            continue
        did = cert.get("derivation_id")
        if not is_derivation_id(did):
            res.add(case_id, "TYPE_CONFLATION", f"{c_path}.derivation_id", f"expected DerivationId, got {did!r}")
            continue
        if did not in drv_ids:
            res.add(case_id, "UNKNOWN_DERIVATION_ID", f"{c_path}.derivation_id", f"undeclared DerivationId {did!r}")
            continue
        if did in seen_closure_drvs:
            res.add(case_id, "DUPLICATE_CLOSURE_CERT", c_path, f"duplicate closure certificate for {did}")
            continue
        seen_closure_drvs.add(did)
        status = cert.get("status")
        if status not in CLOSURE_STATUSES:
            res.add(case_id, "INVALID_CLOSURE_STATUS", f"{c_path}.status", f"invalid status {status!r}")
        if did in expected_closures and not cycle_ids:
            exp = expected_closures[did]
            for field_name, id_check in (
                ("transitive_propositions", is_prop_id),
                ("transitive_events", is_event_id),
                ("transitive_derivations", is_derivation_id),
            ):
                got_list = cert.get(field_name)
                if not isinstance(got_list, list):
                    res.add(case_id, "INVALID_CLOSURE_CERT", f"{c_path}.{field_name}", "must be a list")
                    continue
                for item in got_list:
                    if not id_check(item):
                        res.add(case_id, "TYPE_CONFLATION", f"{c_path}.{field_name}", f"wrong ID type {item!r}")
                if sorted(set(got_list)) != exp[field_name]:
                    res.add(
                        case_id,
                        "INVALID_CLOSURE_CERT",
                        f"{c_path}.{field_name}",
                        f"closure mismatch for {did}: expected {exp[field_name]}, got {sorted(set(got_list))}",
                    )
    missing_certs = sorted(drv_ids - seen_closure_drvs)
    if missing_certs:
        res.add(
            case_id,
            "MISSING_CLOSURE_CERT",
            "$.intended_interpretation.dependence_closures",
            f"derivations missing DEPENDENCE closure certificates: {missing_certs}",
        )

    # 3) 5-class CRUX
    raw_cruxes = interp.get("cruxes")
    if not isinstance(raw_cruxes, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.cruxes", "must be a list")
        raw_cruxes = []
    seen_crux_ids: set[str] = set()
    for idx, cx in enumerate(raw_cruxes):
        cx_path = f"$.intended_interpretation.cruxes[{idx}]"
        if not isinstance(cx, Mapping):
            res.add(case_id, "TYPE_ERROR", cx_path, "crux must be an object")
            continue
        cid = cx.get("crux_id")
        if not isinstance(cid, str) or not cid.strip():
            res.add(case_id, "MISSING_FIELD", f"{cx_path}.crux_id", "crux_id must be non-empty")
        elif cid in seen_crux_ids:
            res.add(case_id, "DUPLICATE_ID", f"{cx_path}.crux_id", f"duplicate crux_id {cid!r}")
        else:
            seen_crux_ids.add(cid)
        cclass = cx.get("crux_class")
        if cclass not in CRUX_CLASSES:
            res.add(case_id, "INVALID_CRUX_CLASS", f"{cx_path}.crux_class", f"must be one of {CRUX_CLASSES}, got {cclass!r}")
        tprop = cx.get("target_prop")
        if not is_prop_id(tprop):
            res.add(case_id, "TYPE_CONFLATION", f"{cx_path}.target_prop", f"expected PropId, got {tprop!r}")
        elif tprop not in prop_ids:
            res.add(case_id, "UNKNOWN_PROP_ID", f"{cx_path}.target_prop", f"undeclared PropId {tprop!r}")
        tdrv = cx.get("target_derivation")
        if tdrv is not None:
            if not is_derivation_id(tdrv):
                res.add(case_id, "TYPE_CONFLATION", f"{cx_path}.target_derivation", f"expected DerivationId, got {tdrv!r}")
            elif tdrv not in drv_ids:
                res.add(case_id, "UNKNOWN_DERIVATION_ID", f"{cx_path}.target_derivation", f"undeclared DerivationId {tdrv!r}")
        if not isinstance(cx.get("decisive"), bool):
            res.add(case_id, "TYPE_ERROR", f"{cx_path}.decisive", "decisive must be a boolean")

    # 4) Perspective-bounded KNOWS_FACTIVE
    raw_knows = interp.get("knows_factive")
    if not isinstance(raw_knows, list):
        res.add(case_id, "MISSING_FIELD", "$.intended_interpretation.knows_factive", "must be a list")
        raw_knows = []
    seen_kf_pairs: set[tuple[str, str]] = set()
    for idx, kf in enumerate(raw_knows):
        kf_path = f"$.intended_interpretation.knows_factive[{idx}]"
        if not isinstance(kf, Mapping):
            res.add(case_id, "TYPE_ERROR", kf_path, "knows_factive entry must be an object")
            continue
        agent = kf.get("agent")
        prop = kf.get("proposition")
        holds = kf.get("holds")
        if not is_agent_id(agent):
            res.add(case_id, "TYPE_CONFLATION", f"{kf_path}.agent", f"expected AgentId, got {agent!r}")
        elif agent not in agent_ids:
            res.add(case_id, "UNKNOWN_AGENT_ID", f"{kf_path}.agent", f"undeclared AgentId {agent!r}")
        if not is_prop_id(prop):
            res.add(case_id, "TYPE_CONFLATION", f"{kf_path}.proposition", f"expected PropId, got {prop!r}")
        elif prop not in prop_ids:
            res.add(case_id, "UNKNOWN_PROP_ID", f"{kf_path}.proposition", f"undeclared PropId {prop!r}")
        if not isinstance(holds, bool):
            res.add(case_id, "TYPE_ERROR", f"{kf_path}.holds", "holds must be a boolean")
        if isinstance(agent, str) and isinstance(prop, str):
            pair = (agent, prop)
            if pair in seen_kf_pairs:
                res.add(case_id, "DUPLICATE_KNOWS_FACTIVE", kf_path, f"duplicate KNOWS_FACTIVE for ({agent}, {prop})")
            seen_kf_pairs.add(pair)
        # Factive truth constraint: KNOWS_FACTIVE(agent, prop) == True requires EvaluationStatus == TRUE
        if holds is True and isinstance(prop, str) and prop in state_by_prop:
            eval_status = state_by_prop[prop].get("evaluation_status")
            if eval_status != "TRUE":
                res.add(
                    case_id,
                    "FACTIVE_TRUTH_VIOLATION",
                    kf_path,
                    f"KNOWS_FACTIVE({agent}, {prop})=True violates factivity: evaluation_status is {eval_status!r}, must be 'TRUE'",
                )
        jref = kf.get("justification_ref")
        if jref is not None:
            if is_event_id(jref):
                if jref not in event_ids:
                    res.add(case_id, "UNKNOWN_EVENT_ID", f"{kf_path}.justification_ref", f"undeclared EventId {jref!r}")
            elif is_derivation_id(jref):
                if jref not in drv_ids:
                    res.add(case_id, "UNKNOWN_DERIVATION_ID", f"{kf_path}.justification_ref", f"undeclared DerivationId {jref!r}")
            else:
                res.add(case_id, "TYPE_CONFLATION", f"{kf_path}.justification_ref", f"expected EventId or DerivationId, got {jref!r}")

    # ---- Inquiries & distinct abstention outcomes ----
    raw_inquiries = case.get("inquiries")
    if not isinstance(raw_inquiries, list) or not raw_inquiries:
        res.add(case_id, "MISSING_FIELD", "$.inquiries", "inquiries must be a non-empty list")
        raw_inquiries = []
    seen_inq_ids: set[str] = set()
    for idx, inq in enumerate(raw_inquiries):
        i_path = f"$.inquiries[{idx}]"
        if not isinstance(inq, Mapping):
            res.add(case_id, "TYPE_ERROR", i_path, "inquiry must be an object")
            continue
        iid = inq.get("inquiry_id")
        if not isinstance(iid, str) or not iid.strip():
            res.add(case_id, "MISSING_FIELD", f"{i_path}.inquiry_id", "inquiry_id must be non-empty")
        elif iid in seen_inq_ids:
            res.add(case_id, "DUPLICATE_ID", f"{i_path}.inquiry_id", f"duplicate inquiry_id {iid!r}")
        else:
            seen_inq_ids.add(iid)
        if not isinstance(inq.get("question"), str) or not inq["question"].strip():
            res.add(case_id, "MISSING_FIELD", f"{i_path}.question", "question must be non-empty")
        kind = inq.get("gold_outcome_kind")
        val = inq.get("gold_value")
        if kind not in INQUIRY_OUTCOME_KINDS:
            res.add(case_id, "INVALID_OUTCOME_KIND", f"{i_path}.gold_outcome_kind", f"invalid outcome kind {kind!r}")
        elif kind == "ASSERTION":
            if val is None:
                res.add(case_id, "MISSING_GOLD_VALUE", f"{i_path}.gold_value", "ASSERTION inquiry must provide non-null gold_value")
            elif isinstance(val, str) and val in ABSTENTION_OUTCOMES:
                res.add(
                    case_id,
                    "ABSTENTION_COLLAPSE",
                    f"{i_path}.gold_value",
                    f"abstention outcome {val!r} must use gold_outcome_kind={val!r}, not ASSERTION",
                )
        else:
            # One of the 3 distinct abstention outcomes
            if val is not None:
                res.add(
                    case_id,
                    "ABSTENTION_VALUE_CONFLATION",
                    f"{i_path}.gold_value",
                    f"abstention outcome {kind!r} must have gold_value=null, got {val!r}",
                )

    # ---- Minimal pair spec ----
    mp = case.get("minimal_pair")
    if mp is not None:
        if not isinstance(mp, Mapping):
            res.add(case_id, "TYPE_ERROR", "$.minimal_pair", "minimal_pair must be an object or null")
        else:
            for req in ("pair_case_id", "contrast_axis", "expected_difference_summary"):
                if not isinstance(mp.get(req), str) or not mp[req].strip():
                    res.add(case_id, "MISSING_FIELD", f"$.minimal_pair.{req}", f"{req} must be non-empty string")
            if mp.get("pair_case_id") == case_id:
                res.add(case_id, "SELF_MINIMAL_PAIR", "$.minimal_pair.pair_case_id", "case cannot be its own minimal pair")

    # ---- Invalidation updates ----
    raw_updates = case.get("invalidation_updates", [])
    if not isinstance(raw_updates, list):
        res.add(case_id, "TYPE_ERROR", "$.invalidation_updates", "must be a list")
        raw_updates = []
    for idx, upd in enumerate(raw_updates):
        u_path = f"$.invalidation_updates[{idx}]"
        if not isinstance(upd, Mapping):
            res.add(case_id, "TYPE_ERROR", u_path, "invalidation update must be an object")
            continue
        trig = upd.get("trigger_event")
        if not is_event_id(trig):
            res.add(case_id, "TYPE_CONFLATION", f"{u_path}.trigger_event", f"expected EventId, got {trig!r}")
        elif trig not in event_ids:
            res.add(case_id, "UNKNOWN_EVENT_ID", f"{u_path}.trigger_event", f"undeclared EventId {trig!r}")
        inv_props = upd.get("invalidated_propositions")
        if not isinstance(inv_props, list) or not inv_props:
            res.add(case_id, "MISSING_FIELD", f"{u_path}.invalidated_propositions", "must be non-empty list")
            inv_props_set: set[str] = set()
        else:
            inv_props_set = set()
            for j, pr in enumerate(inv_props):
                if not is_prop_id(pr):
                    res.add(case_id, "TYPE_CONFLATION", f"{u_path}.invalidated_propositions[{j}]", f"expected PropId, got {pr!r}")
                elif pr not in prop_ids:
                    res.add(case_id, "UNKNOWN_PROP_ID", f"{u_path}.invalidated_propositions[{j}]", f"undeclared PropId {pr!r}")
                else:
                    inv_props_set.add(pr)
        exp_inv_drvs = upd.get("expected_invalidated_derivations", [])
        exp_pres_drvs = upd.get("expected_preserved_derivations", [])
        for field_name, seq in (
            ("expected_invalidated_derivations", exp_inv_drvs),
            ("expected_preserved_derivations", exp_pres_drvs),
        ):
            if not isinstance(seq, list):
                res.add(case_id, "TYPE_ERROR", f"{u_path}.{field_name}", "must be a list")
                continue
            for j, dref in enumerate(seq):
                if not is_derivation_id(dref):
                    res.add(case_id, "TYPE_CONFLATION", f"{u_path}.{field_name}[{j}]", f"expected DerivationId, got {dref!r}")
                elif dref not in drv_ids:
                    res.add(case_id, "UNKNOWN_DERIVATION_ID", f"{u_path}.{field_name}[{j}]", f"undeclared DerivationId {dref!r}")
        if isinstance(exp_inv_drvs, list) and isinstance(exp_pres_drvs, list):
            both = set(exp_inv_drvs) & set(exp_pres_drvs)
            if both:
                res.add(case_id, "INVALIDATION_CONFLICT", u_path, f"derivations listed as both invalidated and preserved: {sorted(both)}")
            # Verify against transitive DEPENDENCE closure
            if not cycle_ids and expected_closures:
                closure_inv = {
                    did
                    for did, cl in expected_closures.items()
                    if (set(cl["transitive_propositions"]) & inv_props_set)
                    or (isinstance(trig, str) and trig in cl["transitive_events"])
                }
                if set(exp_inv_drvs) != closure_inv:
                    res.add(
                        case_id,
                        "INVALIDATION_CLOSURE_MISMATCH",
                        f"{u_path}.expected_invalidated_derivations",
                        f"expected_invalidated_derivations {sorted(set(exp_inv_drvs))} != DEPENDENCE closure {sorted(closure_inv)}",
                    )
        post_states = upd.get("expected_post_states", [])
        if not isinstance(post_states, list):
            res.add(case_id, "TYPE_ERROR", f"{u_path}.expected_post_states", "must be a list")
        else:
            for j, ps in enumerate(post_states):
                _validate_prop_state(case_id, ps, f"{u_path}.expected_post_states[{j}]", prop_ids, res)

    # ---- Prohibited inferences ----
    raw_prohib = case.get("prohibited_inferences")
    if not isinstance(raw_prohib, list):
        res.add(case_id, "MISSING_FIELD", "$.prohibited_inferences", "must be a list")
        raw_prohib = []
    for idx, pi in enumerate(raw_prohib):
        pi_path = f"$.prohibited_inferences[{idx}]"
        if not isinstance(pi, Mapping):
            res.add(case_id, "TYPE_ERROR", pi_path, "prohibited inference must be an object")
            continue
        if pi.get("kind") not in PROHIBITED_INFERENCE_KINDS:
            res.add(case_id, "INVALID_PROHIBITED_KIND", f"{pi_path}.kind", f"invalid kind {pi.get('kind')!r}")
        claim = pi.get("forbidden_claim")
        if not isinstance(claim, Mapping) or claim.get("type") not in FORBIDDEN_CLAIM_TYPES:
            res.add(case_id, "INVALID_FORBIDDEN_CLAIM", f"{pi_path}.forbidden_claim", f"invalid forbidden_claim {claim!r}")

    return res


def validate_suite(cases: Sequence[Mapping[str, Any]]) -> ValidationResult:
    """Validate a collection of cases plus cross-case invariants (IDs, minimal pairs)."""
    res = ValidationResult()
    by_id: dict[str, Mapping[str, Any]] = {}
    for idx, case in enumerate(cases):
        validate_case(case, res)
        cid = str(case.get("case_id", f"<row_{idx}>")) if isinstance(case, Mapping) else f"<row_{idx}>"
        if cid in by_id:
            res.add(cid, "DUPLICATE_CASE_ID", f"$[{idx}].case_id", f"duplicate case_id {cid!r}")
        elif isinstance(case, Mapping):
            by_id[cid] = case

    # Verify minimal-pair references stay within the same split and resolve
    for cid, case in by_id.items():
        mp = case.get("minimal_pair")
        if isinstance(mp, Mapping):
            pair_id = mp.get("pair_case_id")
            if isinstance(pair_id, str):
                if pair_id not in by_id:
                    res.add(cid, "DANGLING_MINIMAL_PAIR", "$.minimal_pair.pair_case_id", f"pair_case_id {pair_id!r} not found in suite")
                elif by_id[pair_id].get("split") != case.get("split"):
                    res.add(
                        cid,
                        "CROSS_SPLIT_MINIMAL_PAIR",
                        "$.minimal_pair.pair_case_id",
                        f"minimal pair {cid} ({case.get('split')}) links across splits to {pair_id} ({by_id[pair_id].get('split')})",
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
    ap = argparse.ArgumentParser(description="Validate Phase 1 (Hundred Sentences) JSONL case files.")
    ap.add_argument("files", nargs="+", type=Path, help="JSONL case file(s) to validate")
    ap.add_argument("--json", action="store_true", help="Emit validation report as JSON")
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

    res = validate_suite(all_cases)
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
