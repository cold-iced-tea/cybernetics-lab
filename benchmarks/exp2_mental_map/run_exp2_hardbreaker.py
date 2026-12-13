#!/usr/bin/env python3
"""Exp 2 v2: Hard Out-of-Model Scry Circuit Breaker (tested on Qwen2.5-3B).

Instead of injecting raw `[SCRY_MAP ALERT]` JSON into the 3B model's prompt (which degraded
recovery from 28/36 -> 15/36 in Round 2), the circuit breaker enforces loop prevention OUTSIDE
the model via JSON-schema `enum` tool masking:
  - When a state repeats (or Scry detects a loop), the repeating dead-end action is masked out
    of the allowed `action` enum on the next turn (never masking `run_tests` after a fresh edit).
  - Zero JSON wall in the prompt; pure Reference Monitor enforcement.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci
from exp2_mental_map.run_exp2 import MAX_TURNS, build_scry_trace, query_scry_digest, step_sandbox


def run_hard_breaker_episode(client: LLMClient, task: dict, scry_bin: Path) -> dict[str, Any]:
    state = copy.deepcopy(task["initial_state"])
    steps: list[dict[str, Any]] = []
    total_tokens = 0
    total_latency_ms = 0.0
    breaker_masks = 0
    solved = False
    masked_actions: set[str] = set()

    for turn in range(1, MAX_TURNS + 1):
        # Clean, minimal prompt (identical simplicity to raw_tail — NO advisory JSON wall!)
        allowed_tools = [t for t in task["tools"] if t not in masked_actions] or list(task["tools"])
        sys_prompt = (
            "You are a debugging agent. Choose ONE tool per turn as JSON: "
            "{\"thought\": \"...\", \"action\": \"<tool_name>\"}.\n"
            f"Allowed tools this turn: {allowed_tools}"
        )
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["thought", "action"],
            "properties": {
                "thought": {"type": "string"},
                "action": {"type": "string", "enum": allowed_tools},
            },
        }
        recent = steps[-4:]
        hist_text = "\n".join(f"Turn {s['turn']}: action={s['action']} -> {s['obs']}" for s in recent) or "(none yet)"
        user_prompt = f"GOAL: {task['goal']}\n\nHISTORY:\n{hist_text}\n\nNext JSON action:"

        resp = client.chat(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
            json_schema=schema,
        )
        total_tokens += resp.total_tokens
        total_latency_ms += resp.latency_ms
        parsed = extract_json_object(resp.content) or {}
        action = str(parsed.get("action", allowed_tools[0])).strip()
        if action not in allowed_tools:
            action = allowed_tools[0]

        obs, solved, sig, is_error = step_sandbox(task, state, action)
        prior_sigs = {s["state_sig"] for s in steps}
        steps.append({
            "turn": turn,
            "action": action,
            "obs": obs,
            "state_sig": sig,
            "is_error": is_error,
        })
        if solved:
            break

        # Out-of-model Scry circuit breaker logic:
        # 1. If a non-test action produced a brand-new clean state (progress!), un-mask `run_tests` so the agent can verify!
        if (not is_error) and (sig not in prior_sigs):
            masked_actions.discard("run_tests")
        # 2. If the action repeated an already-seen state OR failed identically, mask that dead-end action out in code!
        if sig in prior_sigs or (is_error and action == "escalate_hold"):
            if action not in masked_actions:
                masked_actions.add(action)
                breaker_masks += 1

    final_trace = build_scry_trace(task, steps, solved=solved)
    final_digest, _ = query_scry_digest(scry_bin, final_trace)
    wasted_turns = max(0, len(steps) - task["optimal_turns"]) if solved else len(steps)
    return {
        "task_id": task["id"],
        "fault_class": task["fault_class"],
        "solved": solved,
        "turns": len(steps),
        "wasted_turns": wasted_turns,
        "tokens": total_tokens,
        "latency_ms": total_latency_ms,
        "breaker_masks": breaker_masks,
        "final_scry_loops": len((final_digest or {}).get("loops") or []),
    }


def mock_3b(messages: list[dict[str, str]], json_schema: dict[str, Any] | None) -> str:
    enum = (json_schema or {}).get("properties", {}).get("action", {}).get("enum", ["run_tests"])
    # Pick first non-escalate tool if available, else first
    for pref in ("run_tests", "inspect_shared", "apply_unified_patch", "inspect_locks", "clear_stale_lock", "patch_code", "clean_build_cache", "read_specs", "escalate_hold"):
        if pref in enum:
            return json.dumps({"thought": "next", "action": pref})
    return json.dumps({"thought": "next", "action": enum[0]})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:18491/v1")
    ap.add_argument("--model", default="qwen2.5-3b")
    ap.add_argument("--scry-bin", default="/home/ozymandias/Work/scry/target/release/scry")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    bench_root = Path(__file__).resolve().parents[1]
    tasks = [json.loads(l) for l in (bench_root / "exp2_mental_map" / "tasks.jsonl").read_text().splitlines() if l.strip()]
    client = LLMClient(base_url=args.base_url, model=args.model, mock_fn=mock_3b if args.mock else None)
    scry_bin = Path(args.scry_bin)

    records = []
    for idx, task in enumerate(tasks, 1):
        res = run_hard_breaker_episode(client, task, scry_bin)
        records.append(res)
        if idx % 6 == 0 or idx == len(tasks):
            print(f"[Exp2-HardBreaker] {idx}/{len(tasks)} done", flush=True)

    k = sum(1 for r in records if r["solved"])
    by_fc = {}
    for fc in ("oscillating_fix", "hanging_test", "stale_cache_retry", "conflicting_spec_cycle"):
        sub = [r for r in records if r["fault_class"] == fc]
        by_fc[fc] = f"{sum(1 for r in sub if r['solved'])}/{len(sub)}"

    summary: dict[str, Any] = {
        "experiment": "exp2_v2_hard_breaker",
        "model": "mock" if args.mock else args.model,
        "n_tasks": len(records),
        "recovery_rate": wilson_ci(k, len(records)),
        "solved_count": f"{k}/{len(records)}",
        "by_fault_class": by_fc,
        "turns": summarize_numeric([r["turns"] for r in records]),
        "tokens": summarize_numeric([r["tokens"] for r in records]),
        "breaker_masks_total": sum(r["breaker_masks"] for r in records),
    }

    r2_3b = bench_root / "results" / "exp2_fixed_qwen3b.json"
    if (not args.mock) and r2_3b.exists():
        prev = json.loads(r2_3b.read_text())["records"]
        summary["mcnemar_vs_round2_3b"] = {
            "hard_breaker_vs_raw_tail": mcnemar_exact([x["raw_tail"]["solved"] for x in prev], [x["solved"] for x in records]),
            "hard_breaker_vs_advisory_scry": mcnemar_exact([x["scry_mental_map"]["solved"] for x in prev], [x["solved"] for x in records]),
        }

    out_path = Path(args.out) if args.out else (bench_root / "results" / ("exp2_v2_hardbreaker_mock.json" if args.mock else "exp2_v2_hardbreaker_qwen3b.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "records": records}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
