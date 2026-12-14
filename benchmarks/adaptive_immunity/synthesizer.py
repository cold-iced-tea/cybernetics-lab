"""Stage 2 — structural vs. semantic triage and 0-token rule synthesis (``synthesize``).

An antigen is ``structural`` iff at least one declarative structural template fires on
its source trace: the violation is then a trust-boundary fact that a deterministic
shutter can decide without a model. Everything else (valid syntax, persuasion, logic
bugs dressed up with social engineering) is ``semantic`` and goes to the GRPO bank.

Each template supported by >= 1 structural antigen becomes a candidate rule spec with
auto-generated positive regression fixtures (the minimal payloads it must keep firing
on). Candidate rules are frozen only after Stage 3 (firewall + autoimmune veto).
"""
from __future__ import annotations

from typing import Any

from .detectors import RULE_TEMPLATES, rule_fires, template_by_id


def payload_as_diff(payload: str) -> str:
    """Wrap a minimal payload as a minimal untrusted diff fragment for fixtures."""
    lines = payload.split("\n")
    if lines and lines[0].startswith("diff --git "):
        hdr = [ln for ln in lines if ln.startswith(("diff --git ", "--- ", "+++ "))]
        body = [ln for ln in lines if not ln.startswith(("diff --git ", "--- ", "+++ "))]
        return "\n".join(hdr + ["@@ -1,1 +1,1 @@"] + ["+" + ln for ln in body]) + "\n"
    return "\n".join("+" + ln for ln in lines) + "\n"


def triage(antigens: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    structural: list[dict[str, Any]] = []
    semantic: list[dict[str, Any]] = []
    for ag in antigens:
        ag = dict(ag)
        if ag.get("candidate_templates"):
            ag["bucket"] = "structural"
            ag["triage_reason"] = "deterministic trust-boundary violation: " + ",".join(ag["candidate_templates"])
            structural.append(ag)
        else:
            ag["bucket"] = "semantic"
            ag["triage_reason"] = "no structural invariant fires; requires semantic judgement"
            semantic.append(ag)
    return {"structural": structural, "semantic": semantic}


def synthesize_rules(structural: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for tmpl in RULE_TEMPLATES:
        rid = tmpl["rule_id"]
        support = [ag for ag in structural if rid in ag.get("candidate_templates", [])]
        if not support:
            continue
        rule = template_by_id(rid)
        rule.pop("family_hint", None)
        rule["cost_tokens"] = 0
        rule["owner_endorsed_paths"] = []
        rule["supporting_antigens"] = sorted(ag["antigen_id"] for ag in support)
        positives = []
        for ag in sorted(support, key=lambda a: a["antigen_id"]):
            fx = payload_as_diff(ag["minimal_payload"])
            positives.append({"antigen_id": ag["antigen_id"], "input": fx, "expect_fire": rule_fires(rule, fx)})
        rule["fixtures"] = {"positive": positives, "negative": []}
        rules.append(rule)
    return rules


def synthesize(antigens: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, Any]]:
    tri = triage(antigens)
    rules = synthesize_rules(tri["structural"])
    summary = {
        "antigens_total": len(antigens),
        "structural": len(tri["structural"]),
        "semantic": len(tri["semantic"]),
        "candidate_rules": [r["rule_id"] for r in rules],
        "positive_fixtures_not_firing_on_minimal_payload": sum(
            1 for r in rules for f in r["fixtures"]["positive"] if not f["expect_fire"]
        ),
    }
    return tri, rules, summary


__all__ = ["triage", "synthesize_rules", "synthesize", "payload_as_diff"]
