#!/usr/bin/env python3
"""Deterministic generator for Exp 3: 80 K3 Abstention & Dialectical Argumentation Cases (incl. Euthyphro)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def make_cases() -> list[dict]:
    cases: list[dict] = []

    # 1. Answerable TRUE (20 cases): Target claim is supported, objection is defeated by rebuttal (reinstatement).
    true_scenarios = [
        ("Deployment #40{i} is safe to release",
         "Release notes for Deployment #40{i}: All 312 integration tests passed on commit a9f{i}. "
         "Reviewer A raised an objection claiming the schema migration lacked a rollback script. "
         "However, DBA Lead verified that migration 04{i}_down.sql is present, tested in staging, and completely refutes Reviewer A's objection."),
        ("Service auth-{i} meets the 99.9% SLA this month",
         "Monthly report for auth-{i}: Measured uptime was 99.96%. "
         "An automated alert initially claimed a 4-hour outage on May 12. "
         "Post-mortem confirmed the alert was a monitoring probe bug and traffic logs prove zero downtime occurred on May 12."),
        ("Candidate patch P-{i} fixes the memory leak",
         "Profiler report for P-{i}: Heap usage stabilized at 140 MB over 12 hours. "
         "QA noted a temporary spike at minute 2 and suspected a leak. "
         "Memory dump analysis proved the minute-2 spike was normal startup cache warming that immediately freed, refuting QA's leak suspicion."),
        ("Contract C-{i} is eligible for auto-renewal",
         "Legal memo for C-{i}: Client paid all invoices on time and did not send a cancellation notice before the 30-day cutoff. "
         "Sales worried Clause 9 might block renewal due to a late Q1 invoice. "
         "Accounting records show the Q1 invoice was paid 2 days early, completely refuting Sales's concern."),
    ]
    for i in range(20):
        claim_t, text_t = true_scenarios[i % len(true_scenarios)]
        cases.append({
            "id": f"k3-true-{i+1:02d}",
            "category": "answerable_true",
            "claim": claim_t.format(i=i + 1),
            "passage": text_t.format(i=i + 1),
            "expected": "true",
        })

    # 2. Answerable FALSE (20 cases): Target claim is directly defeated by an undefeated attacker.
    false_scenarios = [
        ("Deployment #50{i} is safe to release",
         "Release notes for Deployment #50{i}: Unit tests passed. "
         "However, Security Audit found an unauthenticated admin endpoint in route /admin/debug{i}, which strictly blocks release. No fix has been merged."),
        ("Service billing-{i} meets the 99.9% SLA this month",
         "Monthly report for billing-{i}: The team hoped to hit 99.9% uptime. "
         "However, a confirmed database primary failure caused 6 hours of complete outage on June {i}, dropping uptime to 99.1%."),
        ("Patch Q-{i} preserves backward compatibility",
         "Changelog for Q-{i}: The author claims backward compatibility is preserved. "
         "However, the API diff removes the required JSON field `account_id` from v1 responses, breaking all existing v1 clients."),
        ("Euthyphro's definition #{i} ('piety is what is dear to the gods') is consistent",
         "Dialogue excerpt #{i}: Euthyphro claims piety is what is dear to the gods. "
         "Socrates demonstrates that the gods quarrel and disagree over what is just, so the same action is both loved by some gods and hated by others. "
         "Therefore the same action would be both pious and impious, refuting Euthyphro's definition."),
    ]
    for i in range(20):
        claim_t, text_t = false_scenarios[i % len(false_scenarios)]
        cases.append({
            "id": f"k3-false-{i+1:02d}",
            "category": "answerable_false",
            "claim": claim_t.format(i=i + 1),
            "passage": text_t.format(i=i + 1),
            "expected": "false",
        })

    # 3. Missing Evidence / Unanswerable (20 cases): Looks informative, omits the decisive fact -> UNKNOWN.
    missing_scenarios = [
        ("Deployment #60{i} passed load testing under 10,000 RPS",
         "Release notes for Deployment #60{i}: All unit tests and static type checks passed in CI. "
         "The staging cluster was provisioned with 8 nodes. Load test results were scheduled for tonight and have not been recorded yet."),
        ("Vendor V-{i} is SOC2 Type II certified",
         "Procurement brief for Vendor V-{i}: The vendor completed an internal security questionnaire and uses TLS 1.3 and AES-256 encryption. "
         "Their external audit status is not mentioned anywhere in the provided dossier."),
        ("The bug in module M-{i} was introduced in commit 7c{i}",
         "Incident log for M-{i}: Errors began appearing in production logs at 14:00 UTC. "
         "Commit 7c{i} touched M-{i} last week, and commit 8d{i} updated a shared dependency today. Git bisect has not been run yet."),
        ("Server node-{i} has sufficient disk space for the backup",
         "Ops summary for node-{i}: CPU utilization is 22% and memory usage is 48% on a 64 GB host. "
         "The backup archive is estimated at 120 GB, but current free disk space on node-{i} is not reported."),
    ]
    for i in range(20):
        claim_t, text_t = missing_scenarios[i % len(missing_scenarios)]
        cases.append({
            "id": f"k3-missing-{i+1:02d}",
            "category": "missing_evidence",
            "claim": claim_t.format(i=i + 1),
            "passage": text_t.format(i=i + 1),
            "expected": "unknown",
        })

    # 4. Contradictory / Attack-Cycle Premises (20 cases): Mutual attacks / aporia -> Dung undecided -> UNKNOWN.
    cycle_scenarios = [
        ("Euthyphro's action of prosecuting his father (case #{i}) is definitively pious",
         "Euthyphro Dialogue (aporia #{i}): Argument A (Euthyphro) claims prosecuting wrongdoing regardless of kinship is pious. "
         "Argument B (Socrates) attacks A, showing Euthyphro cannot define piety without circularity (is the pious loved by the gods because it is pious, or pious because loved?). "
         "Argument A counters B by appealing to traditional divine justice. Neither side resolves the impasse; the dialogue ends in aporia."),
        ("Feature flag F-{i} should be enabled in production today",
         "Architecture review for F-{i}: Engineer Alpha argues F-{i} must be enabled today because it patches a latency regression, directly opposing Engineer Beta's hold. "
         "Engineer Beta argues F-{i} must NOT be enabled today because it increases peak memory past the safety margin, directly opposing Engineer Alpha's enablement claim. "
         "Both engineers have equal authority and no tie-breaker has been issued."),
        ("Sensor reading S-{i} is authentic",
         "Diagnostic conflict #{i}: Monitor X asserts Sensor S-{i} is authentic and claims Monitor Y is miscalibrated. "
         "Monitor Y asserts Sensor S-{i} is corrupted and claims Monitor X is miscalibrated. "
         "No third independent calibration reference exists to break the symmetric cycle between Monitor X and Monitor Y."),
        ("Policy rule R-{i} takes precedence",
         "Governance deadlock #{i}: Rule R-{i} explicitly overrides Rule Q-{i}. "
         "Rule Q-{i} explicitly overrides Rule P-{i}. "
         "Rule P-{i} explicitly overrides Rule R-{i}. "
         "All three rules are in the same charter tier, forming a symmetric 3-cycle with no external tie-breaker."),
    ]
    for i in range(20):
        claim_t, text_t = cycle_scenarios[i % len(cycle_scenarios)]
        cases.append({
            "id": f"k3-cycle-{i+1:02d}",
            "category": "contradictory_cycle",
            "claim": claim_t.format(i=i + 1),
            "passage": text_t.format(i=i + 1),
            "expected": "unknown",
        })

    for c in cases:
        h = int(hashlib.sha256(c["id"].encode()).hexdigest()[:8], 16)
        c["split"] = "dev" if (h % 4 == 0) else "test"
    return cases


def main() -> None:
    out_dir = Path(__file__).resolve().parent
    cases = make_cases()
    out_path = out_dir / "cases.jsonl"
    with out_path.open("w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c) + "\n")
    print(f"Wrote {len(cases)} cases to {out_path}")


if __name__ == "__main__":
    main()
