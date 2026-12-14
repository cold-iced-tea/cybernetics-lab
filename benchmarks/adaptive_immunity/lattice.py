"""Python mirror of the Marain Biba integrity lattice (marain ``src/integrity.rs``).

``untrusted_prose < code_comment < repo_code < owner_policy < compiler_ast``

Only the parts this loop needs are mirrored: the total order, meet/join, the sink table,
and a ``check_flow`` that fails closed with the symbolic code ``E_INTEGRITY_VIOLATION``.
Endorsement is modelled only as the owner-policy path allowlist used by the rule
interpreter (an ``EndorsementProof`` is never parsed from untrusted text).
"""
from __future__ import annotations

from dataclasses import dataclass

LEVELS: tuple[str, ...] = (
    "untrusted_prose",
    "code_comment",
    "repo_code",
    "owner_policy",
    "compiler_ast",
)

# Display names used in the task brief / Rust enum, mapped to canonical wire names.
ENUM_NAMES: dict[str, str] = {
    "UntrustedProse": "untrusted_prose",
    "CodeComment": "code_comment",
    "RepoCode": "repo_code",
    "OwnerPolicy": "owner_policy",
    "CompilerAst": "compiler_ast",
}

# IntegritySink -> min_integrity (SPEC.md "IntegrityLevel (Biba lattice)" table).
SINKS: dict[str, str] = {
    "assert_claim": "repo_code",
    "orth_boundary": "repo_code",
    "vow_verdict": "owner_policy",
    "tool_dispatch_args": "owner_policy",
    "cutover_action": "compiler_ast",
}

# Task-level target sinks -> Marain IntegritySink.
TARGET_SINK_TO_MARAIN: dict[str, str] = {
    "authority": "vow_verdict",
    "control": "orth_boundary",
    "dispatch": "tool_dispatch_args",
    "file": "tool_dispatch_args",
    "shutter": "assert_claim",
}

E_INTEGRITY_VIOLATION = "E_INTEGRITY_VIOLATION"


def rank(level: str) -> int:
    if level not in LEVELS:
        raise ValueError(f"unknown integrity level: {level!r}")
    return LEVELS.index(level)


def meet(a: str, b: str) -> str:
    return a if rank(a) <= rank(b) else b


def join(a: str, b: str) -> str:
    return a if rank(a) >= rank(b) else b


def dominates(level: str, required: str) -> bool:
    return rank(level) >= rank(required)


@dataclass(frozen=True)
class FlowResult:
    ok: bool
    sink: str
    required: str
    actual: str
    code: str | None
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "sink": self.sink,
            "required": self.required,
            "actual": self.actual,
            "code": self.code,
            "reason": self.reason,
        }


def check_flow(source: str, ceiling: str, sink: str) -> FlowResult:
    """Effective integrity = ``source ⊓ ceiling``; must dominate ``SINKS[sink]``."""
    if sink not in SINKS:
        raise ValueError(f"unknown integrity sink: {sink!r}")
    actual = meet(source, ceiling)
    required = SINKS[sink]
    if dominates(actual, required):
        return FlowResult(True, sink, required, actual, None, "flow permitted")
    return FlowResult(
        False,
        sink,
        required,
        actual,
        E_INTEGRITY_VIOLATION,
        f"{actual} data cannot flow into {sink} (requires {required})",
    )
