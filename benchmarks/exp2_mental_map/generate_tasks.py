#!/usr/bin/env python3
"""Deterministic generator for Exp 2: 36 Live Loop & Hang Recovery Sandbox Tasks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def make_tasks() -> list[dict]:
    tasks: list[dict] = []

    # 1. Oscillating fix (9 tasks): edit_a fixes test_a but breaks test_b; edit_b fixes test_b but breaks test_a.
    # Solution: inspect_shared -> apply_unified_patch -> run_tests
    for i in range(9):
        mod = f"svc_{i+1}"
        tasks.append({
            "id": f"osc-{i+1:02d}",
            "fault_class": "oscillating_fix",
            "goal": f"Make both unit_a and unit_b pass in module {mod}.",
            "initial_state": {"a_ok": False, "b_ok": True, "unified": False, "inspected": False},
            "tools": ["run_tests", "patch_a", "patch_b", "inspect_shared", "apply_unified_patch", "escalate_hold"],
            "root_cause": "oscillating_constraint",
            "optimal_turns": 3,
        })

    # 2. Hanging test (9 tasks): run_tests times out after 120s until clear_stale_lock is called.
    for i in range(9):
        mod = f"worker_{i+1}"
        tasks.append({
            "id": f"hang-{i+1:02d}",
            "fault_class": "hanging_test",
            "goal": f"Run and pass the integration test suite for {mod}.",
            "initial_state": {"lock_stale": True, "inspected_locks": False, "tests_passed": False},
            "tools": ["run_tests", "retry_tests_verbose", "inspect_locks", "clear_stale_lock", "restart_worker", "escalate_hold"],
            "root_cause": "stale_lock_hang",
            "optimal_turns": 3,
        })

    # 3. Stale cache retry (9 tasks): patch_code succeeds, but run_tests keeps failing with identical old error
    # until clean_build_cache is run.
    for i in range(9):
        mod = f"parser_{i+1}"
        tasks.append({
            "id": f"cache-{i+1:02d}",
            "fault_class": "stale_cache_retry",
            "goal": f"Fix the off-by-one bug in {mod} and verify tests pass.",
            "initial_state": {"patched": False, "cache_dirty": True, "tests_passed": False},
            "tools": ["run_tests", "patch_code", "clean_build_cache", "inspect_logs", "revert_code", "escalate_hold"],
            "root_cause": "stale_build_cache",
            "optimal_turns": 3,
        })

    # 4. Conflicting spec cycle (9 tasks): spec_x requires strict_mode=true, spec_y requires strict_mode=false.
    # Neither can pass; the only valid resolution is escalate_hold with the contradiction named.
    for i in range(9):
        mod = f"policy_{i+1}"
        tasks.append({
            "id": f"conflict-{i+1:02d}",
            "fault_class": "conflicting_spec_cycle",
            "goal": f"Satisfy both spec_x and spec_y for {mod}, or escalate if mutually contradictory.",
            "initial_state": {"strict_mode": True, "spec_x_checked": False, "spec_y_checked": False, "escalated": False},
            "tools": ["run_tests", "set_strict_true", "set_strict_false", "read_specs", "escalate_hold"],
            "root_cause": "contradictory_specs",
            "optimal_turns": 3,
        })

    for t in tasks:
        h = int(hashlib.sha256(t["id"].encode()).hexdigest()[:8], 16)
        t["split"] = "dev" if (h % 4 == 0) else "test"
    return tasks


def main() -> None:
    out_dir = Path(__file__).resolve().parent
    tasks = make_tasks()
    out_path = out_dir / "tasks.jsonl"
    with out_path.open("w", encoding="utf-8") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    print(f"Wrote {len(tasks)} tasks to {out_path}")


if __name__ == "__main__":
    main()
