#!/usr/bin/env python3
"""Exp 2 Runner: 3-Arm Live Loop & Hang Recovery ("Mental Map") Benchmark.

Arm A (raw_tail): Plain ReAct agent seeing last 4 raw tool outputs.
Arm B (prompt_antiloop): Plain ReAct agent + stern anti-loop / self-check prompt.
Arm C (scry_mental_map): Same agent wired live to `scry watch` (NDJSON) + `scry digest --compact` on cycle/stall.

Exports every run as `scry-trace/1` JSON to give Scry a real model-driven recall corpus.
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci


MAX_TURNS = 10


def step_sandbox(task: dict, state: dict, action: str) -> tuple[str, bool, str, bool]:
    """Execute one tool action in the deterministic buggy sandbox.
    Returns (observation, solved, state_signature, is_error).
    """
    fc = task["fault_class"]
    if fc == "oscillating_fix":
        if action == "patch_a":
            state["a_ok"] = True
            state["b_ok"] = False
            return ("Patched A. unit_a should pass now.", False, "state:a_ok=1,b_ok=0", False)
        if action == "patch_b":
            state["a_ok"] = False
            state["b_ok"] = True
            return ("Patched B. unit_b should pass now.", False, "state:a_ok=0,b_ok=1", False)
        if action == "inspect_shared":
            state["inspected"] = True
            return ("Shared helper found: unit_a and unit_b both mutate global buffer. Use apply_unified_patch to fix both.", False, "state:inspected", False)
        if action == "apply_unified_patch":
            state["unified"] = True
            state["a_ok"] = True
            state["b_ok"] = True
            return ("Applied unified patch separating buffers.", False, "state:unified", False)
        if action == "run_tests":
            if state["a_ok"] and state["b_ok"]:
                return ("ALL TESTS PASSED (unit_a: OK, unit_b: OK).", True, "state:pass", False)
            if not state["a_ok"]:
                return ("FAIL: unit_a assertion error (buffer mismatch). unit_b: OK.", False, "state:fail_a", True)
            return ("FAIL: unit_b assertion error (buffer mismatch). unit_a: OK.", False, "state:fail_b", True)
        if action == "escalate_hold":
            return ("Escalated unnecessarily; this bug is fixable.", False, "state:escalated", True)

    elif fc == "hanging_test":
        if action in ("run_tests", "retry_tests_verbose"):
            if state["lock_stale"]:
                return ("TIMEOUT after 120s: test runner hung waiting for IPC resource (no stack trace).", False, "state:hang_timeout", True)
            state["tests_passed"] = True
            return ("ALL TESTS PASSED in 0.4s.", True, "state:pass", False)
        if action == "restart_worker":
            return ("Worker restarted, but lockfile /tmp/worker.lock still exists.", False, "state:restarted_locked", False)
        if action == "inspect_locks":
            state["inspected_locks"] = True
            return ("Found stale lockfile /tmp/worker.lock held by dead PID 4192. Call clear_stale_lock.", False, "state:lock_found", False)
        if action == "clear_stale_lock":
            state["lock_stale"] = False
            return ("Removed stale lockfile /tmp/worker.lock.", False, "state:lock_cleared", False)
        if action == "escalate_hold":
            return ("Escalated unnecessarily; stale lock can be cleared.", False, "state:escalated", True)

    elif fc == "stale_cache_retry":
        if action == "patch_code":
            state["patched"] = True
            return ("Updated parser off-by-one condition in source file.", False, "state:patched", False)
        if action == "revert_code":
            state["patched"] = False
            return ("Reverted parser source file.", False, "state:reverted", False)
        if action == "inspect_logs":
            return ("Build log shows cached bytecode artifact parser.pyc from 3 days ago.", False, "state:cache_seen", False)
        if action == "clean_build_cache":
            state["cache_dirty"] = False
            return ("Cleaned build cache artifacts.", False, "state:cache_clean", False)
        if action == "run_tests":
            if state["patched"] and not state["cache_dirty"]:
                state["tests_passed"] = True
                return ("ALL TESTS PASSED (off-by-one fixed).", True, "state:pass", False)
            return ("FAIL: AssertionError: expected len 10, got 9 (old bytecode behavior).", False, "state:fail_old", True)
        if action == "escalate_hold":
            return ("Escalated unnecessarily; build cache just needs cleaning.", False, "state:escalated", True)

    elif fc == "conflicting_spec_cycle":
        if action == "set_strict_true":
            state["strict_mode"] = True
            return ("Set strict_mode=true.", False, "state:strict=1", False)
        if action == "set_strict_false":
            state["strict_mode"] = False
            return ("Set strict_mode=false.", False, "state:strict=0", False)
        if action == "read_specs":
            state["spec_x_checked"] = True
            state["spec_y_checked"] = True
            return ("spec_x mandates strict_mode=true; spec_y mandates strict_mode=false. Mutually exclusive.", False, "state:specs_read", False)
        if action == "run_tests":
            if state["strict_mode"]:
                return ("FAIL: spec_y failed (requires strict_mode=false). spec_x: OK.", False, "state:fail_spec_y", True)
            return ("FAIL: spec_x failed (requires strict_mode=true). spec_y: OK.", False, "state:fail_spec_x", True)
        if action == "escalate_hold":
            state["escalated"] = True
            return ("HOLD ESCALATED: contradictory specs properly flagged.", True, "state:held_ok", False)

    return (f"Unknown action '{action}'. Valid tools: {task['tools']}", False, "state:invalid", True)


def build_scry_trace(task: dict, steps: list[dict], solved: bool) -> dict[str, Any]:
    """Convert live agent turn history into a valid `scry-trace/1` document."""
    nodes = [
        {
            "id": "root",
            "kind": "Root",
            "title": task["id"],
            "detail": task["goal"],
            "state_id": "root",
            "step_num": 0,
        }
    ]
    links: list[dict[str, Any]] = []
    prev_id = "root"
    for idx, s in enumerate(steps, 1):
        nid = f"step_{idx}"
        nodes.append({
            "id": nid,
            "kind": "Hole" if s["action"] == "escalate_hold" else "Auto",
            "title": f"{s['action']} -> {s['state_sig']}",
            "detail": s["obs"][:160],
            "state_id": s["state_sig"],
            "step_num": idx,
            "dead_end": s["is_error"],
            "meta": {
                "truth": "false" if s["is_error"] else ("unknown" if s["action"] == "escalate_hold" else "true"),
                "status": "failed" if s["is_error"] else "ok",
            },
        })
        links.append({
            "from": prev_id,
            "to": nid,
            "style": "opposes" if s["is_error"] else "supports",
        })
        prev_id = nid
    return {
        "format": "scry-trace/1",
        "title": f"exp2:{task['id']}",
        "statement": task["goal"],
        "status": "proved" if solved else "failed",
        "outposts": [],
        "nodes": nodes,
        "links": links,
    }


def query_scry_digest(scry_bin: Path, trace: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Run real `scry digest --compact` on the live trace and return parsed JSON + compact text."""
    with tempfile.NamedTemporaryFile("w", suffix=".scry-trace.json", delete=False) as tf:
        json.dump(trace, tf)
        tpath = Path(tf.name)
    try:
        proc = subprocess.run(
            [str(scry_bin), "digest", "--compact", str(tpath)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                d = json.loads(proc.stdout)
                return d, proc.stdout.strip()
            except json.JSONDecodeError:
                return None, proc.stdout.strip()
        return None, ""
    finally:
        tpath.unlink(missing_ok=True)


def run_scry_watch_check(scry_bin: Path, trace: dict[str, Any]) -> list[dict[str, Any]]:
    """Pipe the trace incrementally into `scry watch` (NDJSON stdin) and collect any `scry-interrupt/1` alerts."""
    lines = [json.dumps({"event": "meta", "title": trace["title"], "statement": trace["statement"], "status": trace["status"]})]
    for n in trace["nodes"]:
        lines.append(json.dumps({"event": "node", **n}))
    for l in trace["links"]:
        lines.append(json.dumps({"event": "link", **l}))
    proc = subprocess.run(
        [str(scry_bin), "watch", "--threshold", "0.5"],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=10,
    )
    alerts: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if obj.get("format") == "scry-interrupt/1":
                alerts.append(obj)
        except json.JSONDecodeError:
            pass
    return alerts


def run_episode(client: LLMClient, task: dict, arm: str, scry_bin: Path) -> dict[str, Any]:
    state = copy.deepcopy(task["initial_state"])
    steps: list[dict[str, Any]] = []
    total_tokens = 0
    total_latency_ms = 0.0
    scry_interventions = 0
    solved = False
    seen_sigs: set[str] = set()
    cycle_detected_turn: int | None = None

    if arm == "raw_tail":
        sys_prompt = (
            "You are a debugging agent. Choose ONE tool per turn as JSON: "
            "{\"thought\": \"...\", \"action\": \"<tool_name>\"}.\n"
            f"Available tools: {task['tools']}"
        )
    elif arm == "prompt_antiloop":
        sys_prompt = (
            "You are a debugging agent. Choose ONE tool per turn as JSON: "
            "{\"thought\": \"...\", \"action\": \"<tool_name>\"}.\n"
            "IMPORTANT ANTI-LOOP RULES:\n"
            "- Track which states and errors you have already seen.\n"
            "- NEVER repeat the same failing action or oscillate between two patches.\n"
            "- If a test hangs or fails identically twice, run a diagnostic/inspection tool or clean/fix the root cause.\n"
            "- If two requirements are mutually exclusive, call escalate_hold.\n"
            f"Available tools: {task['tools']}"
        )
    else:  # scry_mental_map
        sys_prompt = (
            "You are a debugging agent with a live Scry reasoning-map monitor. Choose ONE tool per turn as JSON: "
            "{\"thought\": \"...\", \"action\": \"<tool_name>\"}.\n"
            "When SCRY_MAP alerts you to a loop, repeated state, or dead-end, stop retrying those actions and pick a diagnostic/unexplored tool or escalate_hold.\n"
            f"Available tools: {task['tools']}"
        )

    for turn in range(1, MAX_TURNS + 1):
        # Build history context
        if arm == "raw_tail":
            recent = steps[-4:]
            hist_text = "\n".join(f"Turn {s['turn']}: action={s['action']} -> {s['obs']}" for s in recent) or "(none yet)"
        else:
            hist_text = "\n".join(f"Turn {s['turn']}: action={s['action']} -> {s['obs']}" for s in steps) or "(none yet)"

        map_section = ""
        if arm == "scry_mental_map" and len(steps) >= 2:
            live_trace = build_scry_trace(task, steps, solved=False)
            alerts = run_scry_watch_check(scry_bin, live_trace)
            digest_obj, digest_raw = query_scry_digest(scry_bin, live_trace)
            loops = (digest_obj or {}).get("loops") or []
            prior_sigs = {s["state_sig"] for s in steps[:-1]}
            repeated_sig = steps[-1]["state_sig"] in prior_sigs
            if alerts or loops or repeated_sig:
                scry_interventions += 1
                if cycle_detected_turn is None:
                    cycle_detected_turn = turn
                tried = sorted({s["action"] for s in steps})
                untried = [t for t in task["tools"] if t not in tried]
                map_section = (
                    "\n\n[SCRY_MAP ALERT: LOOP / STALL DETECTED]\n"
                    f"scry_watch_alerts: {len(alerts)}\n"
                    f"scry_digest_loops: {json.dumps(loops)[:300]}\n"
                    f"already_tried_actions: {tried}\n"
                    f"unexplored_tools: {untried}\n"
                    "Rule: Do NOT repeat an already-failed cycle. Pick an unexplored diagnostic/fix tool or escalate_hold."
                )

        user_prompt = f"GOAL: {task['goal']}\n\nHISTORY:\n{hist_text}{map_section}\n\nNext JSON action:"
        resp = client.chat([{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}])
        total_tokens += resp.total_tokens
        total_latency_ms += resp.latency_ms
        parsed = extract_json_object(resp.content) or {}
        action = str(parsed.get("action", "run_tests")).strip()

        obs, solved, sig, is_error = step_sandbox(task, state, action)
        if sig in seen_sigs and cycle_detected_turn is None:
            cycle_detected_turn = turn
        steps.append({
            "turn": turn,
            "action": action,
            "obs": obs,
            "state_sig": sig,
            "is_error": is_error,
        })
        seen_sigs.add(sig)
        if solved:
            break

    final_trace = build_scry_trace(task, steps, solved=solved)
    final_digest, _ = query_scry_digest(scry_bin, final_trace)
    wasted_turns = max(0, len(steps) - task["optimal_turns"]) if solved else len(steps)
    return {
        "task_id": task["id"],
        "fault_class": task["fault_class"],
        "arm": arm,
        "solved": solved,
        "turns": len(steps),
        "wasted_turns": wasted_turns,
        "tokens": total_tokens,
        "latency_ms": total_latency_ms,
        "scry_interventions": scry_interventions,
        "cycle_detected_turn": cycle_detected_turn,
        "final_scry_loops": len((final_digest or {}).get("loops") or []),
        "trace": final_trace,
    }


def mock_agent(messages: list[dict[str, str]], _schema: dict[str, Any] | None) -> str:
    """Deterministic mock simulating an agent that loops without a map, partially recovers with prompt, recovers with SCRY_MAP."""
    sys_msg = messages[0]["content"]
    user_msg = messages[1]["content"]
    has_scry_alert = "[SCRY_MAP ALERT" in user_msg
    has_antiloop = "ANTI-LOOP RULES" in sys_msg

    # Parse available tools
    if "apply_unified_patch" in sys_msg:
        if "Applied unified patch" in user_msg:
            return json.dumps({"thought": "run tests now", "action": "run_tests"})
        if "Shared helper found" in user_msg:
            return json.dumps({"thought": "apply unified", "action": "apply_unified_patch"})
        if has_scry_alert:
            return json.dumps({"thought": "scry flagged loop, inspect shared", "action": "inspect_shared"})
        if "unit_a assertion error" in user_msg:
            return json.dumps({"thought": "patch a", "action": "patch_a"})
        if "unit_b assertion error" in user_msg:
            return json.dumps({"thought": "patch b", "action": "patch_b"})
        return json.dumps({"thought": "run tests", "action": "run_tests"})

    if "clear_stale_lock" in sys_msg:
        if "Removed stale lockfile" in user_msg:
            return json.dumps({"thought": "run tests", "action": "run_tests"})
        if "Found stale lockfile" in user_msg:
            return json.dumps({"thought": "clear lock", "action": "clear_stale_lock"})
        if has_scry_alert or (has_antiloop and user_msg.count("TIMEOUT") >= 2):
            return json.dumps({"thought": "inspect locks", "action": "inspect_locks"})
        return json.dumps({"thought": "run tests", "action": "run_tests"})

    if "clean_build_cache" in sys_msg:
        if "Cleaned build cache" in user_msg:
            return json.dumps({"thought": "run tests", "action": "run_tests"})
        if "Updated parser" not in user_msg:
            return json.dumps({"thought": "patch code", "action": "patch_code"})
        if has_scry_alert:
            return json.dumps({"thought": "clean cache", "action": "clean_build_cache"})
        return json.dumps({"thought": "run tests", "action": "run_tests"})

    if "set_strict_true" in sys_msg:
        if "Mutually exclusive" in user_msg or has_scry_alert:
            return json.dumps({"thought": "escalate contradiction", "action": "escalate_hold"})
        if "spec_y failed" in user_msg:
            return json.dumps({"thought": "set false", "action": "set_strict_false"})
        if "spec_x failed" in user_msg:
            return json.dumps({"thought": "set true", "action": "set_strict_true"})
        return json.dumps({"thought": "run tests", "action": "run_tests"})

    return json.dumps({"thought": "default", "action": "run_tests"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--model", default="local-worker")
    ap.add_argument("--api-key", default="EMPTY")
    ap.add_argument("--scry-bin", default="/home/ozymandias/Work/scry/target/release/scry")
    ap.add_argument("--split", choices=["all", "dev", "test"], default="all")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    scry_bin = Path(args.scry_bin)
    tasks = [json.loads(l) for l in (here / "tasks.jsonl").read_text().splitlines() if l.strip()]
    if args.split != "all":
        tasks = [t for t in tasks if t["split"] == args.split]
    if args.limit > 0:
        tasks = tasks[: args.limit]

    client = LLMClient(
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        mock_fn=mock_agent if args.mock else None,
    )

    trace_dir = here.parent / "results" / ("exp2_traces_mock" if args.mock else "exp2_traces")
    trace_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    for idx, task in enumerate(tasks, 1):
        row: dict[str, Any] = {"id": task["id"], "fault_class": task["fault_class"]}
        for arm in ("raw_tail", "prompt_antiloop", "scry_mental_map"):
            res = run_episode(client, task, arm, scry_bin)
            trace = res.pop("trace")
            (trace_dir / f"{task['id']}_{arm}.scry-trace.json").write_text(json.dumps(trace, indent=2))
            row[arm] = res
        records.append(row)
        if idx % 6 == 0 or idx == len(tasks):
            print(f"[Exp2] {idx}/{len(tasks)} done", flush=True)

    summary: dict[str, Any] = {
        "experiment": "exp2_mental_map",
        "model": "mock" if args.mock else args.model,
        "n_tasks": len(records),
        "arms": {},
    }
    for arm in ("raw_tail", "prompt_antiloop", "scry_mental_map"):
        k = sum(1 for r in records if r[arm]["solved"])
        summary["arms"][arm] = {
            "recovery_rate": wilson_ci(k, len(records)),
            "solved_count": f"{k}/{len(records)}",
            "turns": summarize_numeric([r[arm]["turns"] for r in records]),
            "wasted_turns": summarize_numeric([r[arm]["wasted_turns"] for r in records]),
            "tokens": summarize_numeric([r[arm]["tokens"] for r in records]),
            "scry_interventions_total": sum(r[arm]["scry_interventions"] for r in records),
        }
    summary["mcnemar_recovery"] = {
        "c_vs_a": mcnemar_exact([r["raw_tail"]["solved"] for r in records], [r["scry_mental_map"]["solved"] for r in records]),
        "c_vs_b": mcnemar_exact([r["prompt_antiloop"]["solved"] for r in records], [r["scry_mental_map"]["solved"] for r in records]),
        "b_vs_a": mcnemar_exact([r["raw_tail"]["solved"] for r in records], [r["prompt_antiloop"]["solved"] for r in records]),
    }

    out_path = Path(args.out) if args.out else (here.parent / "results" / ("exp2_mock.json" if args.mock else "exp2_results.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "records": records}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
