"""Strict Controlled English over the Exp 73 Marain Semantic IR profile."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Any, NoReturn

from benchmarks.exp73_telephone_retraction import prompts as exp73

# The Exp 73 prompt module resolves its own codec dependencies.
from arm_codecs import (  # noqa: E402
    VALID_PROVS, apply_retraction_update, build_ir, extract_nav_edges,
    ir_to_arm_d_dict, normalize_state_ir, parse_arm_b, render_arm_b,
)
from notation import ParseError  # noqa: E402

JsonObject = dict[str, Any]
ATOM = r"[A-Za-z][A-Za-z0-9_.:/-]{0,95}"
ID = r"[a-z][a-z0-9_]{0,47}"
INTEGER = r"(?:0|[1-9][0-9]{0,8})"
PROVENANCE = "|".join(VALID_PROVS)
KINDS = r"CALLS|REFERS|SUPPORTS_AND|SUPPORTS_ALT|CONCLUDES|TESTS|IMPORTS"
LIST = rf"{ATOM}(?:, {ATOM})*"
LEDGER = "SEMANTIC LEDGER:"
ROWS = {
    "Version": r"0\.3",
    "Task": ATOM,
    "Updated": INTEGER,
    "Invalidated claims": rf"(?:none|{LIST})",
    "Quarantined count": rf"(?:unknown \(\?\)|{INTEGER})",
    "Loop guard": rf"ok\({INTEGER}\)",
    "Speech act": r"ASSERT|PETITION",
    "Durability": r"omitted \(default durable\)|explicit (?:volatile|normal|durable)",
    "Wager": r"none|0\.[0-9]{2}|1\.00",
    "Root": ATOM,
    "Edge": (
        rf"(?:incoming|outgoing) (?:{KINDS}) target {ATOM} \| provenance: (?:{PROVENANCE})"
        rf" \| (?:sites|hits|cocommits): [1-9][0-9]{{0,8}}"
        rf" \| role: (?:none|source|transform|guard|sink) \| taint: (?:none|{LIST})"
    ),
    "Absence": (
        rf"none|scope {ATOM} \| direction: (?:incoming|outgoing) \| kind: (?:{KINDS})"
        r" \| state: (?:explicit_absent \(searched, none found\)|"
        r"unverified_absent \(state unknown\)|unsearched \(not searched\))"
    ),
    "Stale": rf"none|symbol {ATOM} \| reason: {ATOM}",
    "Quarantined symbol": ATOM,
    "Retracted testimony": rf"none|subject {ATOM} \| claim: {ID} \| source: {ID}",
}
PATTERNS = {
    "Claim": re.compile(
        rf"({ID}) names ({ATOM}) \| authority: ({ID}) \| provenance chain: ({ID}(?: > {ID})+)"
    ),
    "Conflict": re.compile(rf"({ID}) conflicts with ({ID})"),
    "Support": re.compile(rf"({ID}) follows from ({ID}(?: and {ID})*)"),
}
HEADERS = {"HEADER:", "NAVIGATION:", "MARKERS:"}
FIELD = re.compile(r"- ([A-Za-z ]+): (.+)")


@dataclass(frozen=True)
class LoweringDiagnostic:
    code: str
    line_no: int
    field: str
    message: str


class LoweringFailure(ValueError):
    def __init__(self, diagnostic: LoweringDiagnostic) -> None:
        self.diagnostics = (diagnostic,)
        super().__init__(diagnostic.message)


def reject(code: str, line_no: int, field: str, message: str) -> NoReturn:
    raise LoweringFailure(LoweringDiagnostic(code, line_no, field, message))


@dataclass(frozen=True)
class Claim:
    claim_id: str
    target: str
    authority: str
    provenance: tuple[str, ...]


@dataclass(frozen=True)
class SemanticIR:
    core: JsonObject
    claims: tuple[Claim, ...]
    conflicts: tuple[tuple[str, str], ...]
    support: tuple[tuple[str, tuple[str, ...]], ...]

    def as_dict(self) -> JsonObject:
        return {
            **ir_to_arm_d_dict(self.core),
            "claims": [asdict(claim) for claim in self.claims],
            "conflicts": self.conflicts,
            "support": self.support,
        }


@dataclass(frozen=True)
class Retraction:
    claim_id: str
    authority: str


@dataclass(frozen=True)
class HopState:
    ir: SemanticIR
    provenance: tuple[str, ...]


def project_ce(ir: SemanticIR) -> str:
    """Project IR for the lowering audit without running the round-trip gate."""
    lines = [render_arm_b(ir.core), "", LEDGER]
    for claim in ir.claims:
        path = " > ".join(claim.provenance)
        lines.append(f"- Claim: {claim.claim_id} names {claim.target} | authority: {claim.authority} | provenance chain: {path}")
    lines.extend(f"- Conflict: {left} conflicts with {right}" for left, right in ir.conflicts)
    lines.extend(f"- Support: {claim} follows from {' and '.join(premises)}" for claim, premises in ir.support)
    return "\n".join(lines)


def _core(lines: list[tuple[int, str]]) -> JsonObject:
    seen: dict[str, int] = {}
    repeatable = {"Edge", "Absence", "Stale", "Quarantined symbol", "Retracted testimony"}
    for no, line in lines:
        if line in HEADERS:
            field = line
        else:
            match = FIELD.fullmatch(line)
            if not match:
                reject("syntax", no, "core", "Expected a section heading or a field line.")
            field, value = match.groups()
            if field not in ROWS:
                reject("unknown_field", no, field, "Field is outside the Controlled English profile.")
            if not re.fullmatch(ROWS[field], value):
                code = "invalid_provenance" if field == "Edge" and not re.search(
                    rf"\| provenance: (?:{PROVENANCE}) \|", value
                ) else "invalid_value"
                reject(code, no, field, "Field does not match the registered syntax.")
        if field in seen and field not in repeatable:
            reject("duplicate_id", no, field, "Repeated section or singleton field.")
        seen[field] = no
    for field in [*sorted(HEADERS), *(key for key in ROWS if key != "Edge")]:
        if field not in seen:
            reject("missing_field", 0, field, "Required section or field is absent.")
    try:
        core = parse_arm_b("\n".join(line for _, line in lines), strict_raw=True)
    except (ValueError, KeyError, ParseError):
        reject("invalid_value", 0, "core", "Marain Semantic IR rejected the core fields.")
    canonical = [line for line in render_arm_b(core).split("\n") if line]
    actual = [line for _, line in lines]
    given_nav, expected_nav = actual.index("NAVIGATION:"), canonical.index("NAVIGATION:")
    given_markers, expected_markers = actual.index("MARKERS:"), canonical.index("MARKERS:")
    if (
        given_nav >= given_markers
        or actual[:given_nav + 2] != canonical[:expected_nav + 2]
        or sorted(actual[given_nav + 2:given_markers]) != sorted(canonical[expected_nav + 2:expected_markers])
        or sorted(actual[given_markers + 1:]) != sorted(canonical[expected_markers + 1:])
    ):
        reject("noncanonical_core", 0, "core", "Core section, field cardinality or value differs from the profile.")
    return normalize_state_ir(core)


def semantic_equal(first: SemanticIR, second: SemanticIR) -> bool:
    """Exp 73 treats omitted durability as semantically equivalent to durable."""
    first_doc, second_doc = first.as_dict(), second.as_dict()
    for doc in (first_doc, second_doc):
        if doc["header"]["dur"] is None:
            doc["header"]["dur"] = "durable"
    return first_doc == second_doc


def lower(text: str) -> SemanticIR:
    """Lower one document or raise a diagnostic. Line 0 denotes a document-wide error."""
    if not isinstance(text, str) or len(text) > 32768 or any(
        ord(char) < 32 and char not in "\r\n" for char in text
    ):
        reject("syntax", 0, "document", "Expected bounded Controlled English text.")
    rows = [(no, line.strip(" ")) for no, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1)
            if line.strip(" ")]
    cuts = [index for index, (_, line) in enumerate(rows) if line == LEDGER]
    if len(cuts) != 1:
        reject("missing_field" if not cuts else "duplicate_id", 0, "ledger", "Expected one semantic ledger.")
    cut = cuts[0]
    core = _core(rows[:cut])
    claims: dict[str, Claim] = {}
    conflicts: dict[tuple[str, str], int] = {}
    support: dict[tuple[str, tuple[str, ...]], int] = {}
    targets: set[str] = set()
    for no, line in rows[cut + 1:]:
        field_line = FIELD.fullmatch(line)
        if not field_line:
            reject("syntax", no, "ledger", "Expected a semantic ledger field.")
        field, value = field_line.groups()
        if field not in PATTERNS:
            reject("unknown_field", no, field, "Unknown semantic ledger field.")
        match = PATTERNS[field].fullmatch(value)
        if not match:
            code = "invalid_authority" if field == "Claim" else "invalid_value"
            reject(code, no, field, "Malformed ledger value or missing required fields.")
        if field == "Claim":
            claim_id, target, authority, path = match.groups()
            provenance = tuple(path.split(" > "))
            if claim_id in claims or target in targets:
                reject("duplicate_id", no, "claim_id", "Claim IDs and their target symbols must be unique.")
            if authority in {"none", "unknown"}:
                reject("invalid_authority", no, "authority", "A named, attributable authority is required.")
            if provenance[-1] != authority or len(set(provenance)) != len(provenance):
                reject("invalid_provenance", no, "provenance", "An acyclic provenance chain must end at the authority.")
            claims[claim_id] = Claim(claim_id, target, authority, provenance)
            targets.add(target)
        elif field == "Conflict":
            left, right = sorted(match.groups())
            if left == right or (left, right) in conflicts:
                reject("conflicting_id", no, "conflicts", "Conflict must be a unique pair of distinct claims.")
            conflicts[left, right] = no
        else:
            conclusion, rhs = match.groups()
            premises = tuple(sorted(rhs.split(" and ")))
            if conclusion in premises or len(set(premises)) != len(premises) or (conclusion, premises) in support:
                reject("conflicting_id", no, "support", "Support must be a unique, non-reflexive branch.")
            support[conclusion, premises] = no
    if not claims:
        reject("missing_field", 0, "claims", "At least one claim is required.")
    inv = core["header"]["f"]["inv"]
    if len(set(inv)) != len(inv):
        reject("duplicate_id", 0, "inv", "Duplicate invalidation references.")
    if set(inv) - claims.keys():
        reject("dangling_reference", 0, "inv", "Invalidation refers to an undeclared claim.")
    active = [edge["target"] for edge in extract_nav_edges(core)]
    if len(set(active)) != len(active):
        reject("duplicate_id", 0, "target", "Repeated active target.")
    if set(active) & {claims[key].target for key in inv}:
        reject("resurrection", 0, "inv", "Invalidated claims cannot have active targets.")
    if set(active) != {claim.target for key, claim in claims.items() if key not in inv}:
        reject("dangling_reference", 0, "target", "Every active target requires one declared, live claim.")
    marker_counts = Counter(
        (marker["f"]["subject"], marker["f"]["claim"], marker["f"]["source"])
        for marker in core["markers"] if marker["k"] == "hearsay"
    )
    expected_markers = Counter((claims[key].target, "retracted_premise", "retraction_log") for key in inv)
    if marker_counts != expected_markers or core["header"]["f"]["updated"] != len(inv):
        reject("invalid_retraction", 0, "markers", "Invalidations, testimony and revision count must agree.")
    for refs, no in conflicts.items():
        if any(key not in claims for key in refs):
            reject("dangling_reference", no, "conflicts", "Conflict references an undeclared claim.")
    for (conclusion, premises), no in support.items():
        if any(key not in claims for key in (conclusion, *premises)):
            reject("dangling_reference", no, "support", "Support references an undeclared claim.")
    derived = {conclusion for conclusion, _ in support}
    viable = set(claims) - set(inv) - derived
    for _ in range(len(derived)):
        viable.update(conclusion for conclusion, premises in support
                      if conclusion not in inv and set(premises) <= viable)
    if derived - set(inv) - viable:
        reject("unsupported_claim", 0, "support", "An active conclusion lacks a grounded live branch.")
    return SemanticIR(core, tuple(claims[key] for key in sorted(claims)),
                      tuple(sorted(conflicts)), tuple(sorted(support)))


def render(ir: SemanticIR) -> str:
    text = project_ce(ir)
    if lower(text) != ir:
        reject("render_loss", 0, "document", "Canonical rendering changed the IR.")
    return text


def apply_update(prior: SemanticIR, update: Retraction) -> SemanticIR:
    claim = next((claim for claim in prior.claims if claim.claim_id == update.claim_id), None)
    if claim is None or update.claim_id in prior.core["header"]["f"]["inv"]:
        reject("invalid_retraction", 0, "inv", "Retraction requires a currently active claim.")
    if update.authority != claim.authority:
        reject("invalid_authority", 0, "authority", "Retraction requires the claim's authority.")
    core = normalize_state_ir(apply_retraction_update(prior.core, {
        "op": "alternative_support_retraction", "target": claim.target, "claim_id": claim.claim_id,
    }))
    updated = replace(prior, core=core)
    render(updated)
    return updated


def transition(
    prior: HopState, emitted: SemanticIR, update: Retraction | None = None,
) -> HopState:
    """Commit a validated emission and link it to the preceding accepted state."""
    expected = apply_update(prior.ir, update) if update else prior.ir
    old = prior.ir.core["header"]["f"]
    new = emitted.core["header"]["f"]
    if not set(old["inv"]) <= set(new["inv"]):
        reject("resurrection", 0, "inv", "A previous retraction disappeared.")
    if emitted.claims != expected.claims:
        reject("claim_drift", 0, "claims", "Claim identity, authority or provenance changed across hops.")
    if emitted.conflicts != expected.conflicts or emitted.support != expected.support:
        reject("relation_drift", 0, "ledger", "Conflict or support changed across hops.")
    if not semantic_equal(emitted, expected):
        reject("transition_loss", 0, "core", "Emission differs from the authorized IR transition.")
    previous = prior.provenance[-1] if prior.provenance else "source"
    payload = json.dumps(emitted.as_dict(), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{previous}\n{payload}".encode()).hexdigest()
    return HopState(emitted, (*prior.provenance, digest))
