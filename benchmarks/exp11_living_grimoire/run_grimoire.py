#!/usr/bin/env python3
"""Exp 11: The Living Grimoire — Full-Trinity Live Repair & Scry Theater.

Controlled 2-arm comparison on 10 real verified holdout bugs from
benchmarks/exp5_organism/assay-bugs.jsonl (5 scry@cbebb31b, 5 summonr@c8598682):
  - Arm A (plain_agent): rg + 100-line file slices + raw cargo test tail
  - Arm B (full_trinity): Leyline-Marain + Summonr Write Ward / Two-Tier Sigil
    Glamour Gate / Dung data.arg_grounded + Out-of-Model Scry Hard Circuit Breaker

Exports every episode as a rich scry-trace/1 JSON into
benchmarks/results/exp11_grimoire_ensemble/ and runs scry crystallize,
scry verify --exhaustive, and scry diff.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BENCH_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci
from tasks import TASKS, GrimoireTask

LEYLINE_BIN = Path("/home/ozymandias/Work/leyline/target/release/leyline")
SCRY_BIN = Path("/home/ozymandias/Work/scry/target/release/scry")
TMP_ROOT = BENCH_ROOT / ".tmp" / "grimoire"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "grimoire"
ENSEMBLE_DIR = BENCH_ROOT / "results" / "exp11_grimoire_ensemble"
MAX_TURNS = 10


def cargo_env() -> dict[str, str]:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TMPDIR"] = str(TMP_ROOT)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)
    return env


def arg_grounded(arguments: list[str], attacks: list[tuple[str, str]]) -> dict[str, str]:
    """Exact O(|A|+|E|) Dung grounded semantics matching Summonr's `data.arg_grounded`."""
    args = list(dict.fromkeys(arguments))
    attackers: dict[str, set[str]] = {a: set() for a in args}
    for src, dst in attacks:
        if src in attackers and dst in attackers:
            attackers[dst].add(src)
    in_set: set[str] = set()
    out_set: set[str] = set()
    while True:
        new_in = {a for a in args if a not in in_set and a not in out_set and attackers[a].issubset(out_set)}
        if not new_in:
            break
        in_set |= new_in
        for a in args:
            if a not in in_set and a not in out_set and (attackers[a] & in_set):
                out_set.add(a)
    return {a: ("IN" if a in in_set else ("OUT" if a in out_set else "UNDEC")) for a in args}


def find_cfg_test_spans(file_text: str) -> list[tuple[int, int]]:
    """Return (start, end) byte offsets of every #[cfg(test)] item/block in a Rust file."""
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(file_text)
    while True:
        start = file_text.find("#[cfg(test)]", pos)
        if start == -1:
            break
        i = start + len("#[cfg(test)]")
        depth = 0
        seen_brace = False
        while i < n:
            ch = file_text[i]
            if ch == "{":
                depth += 1
                seen_brace = True
            elif ch == "}":
                depth -= 1
                if seen_brace and depth <= 0:
                    i += 1
                    break
            elif ch == ";" and not seen_brace:
                i += 1
                break
            i += 1
        spans.append((start, i))
        pos = max(i, start + 12)
    return spans


def is_write_ward_protected(rel_path: str, file_text: str, old_text: str) -> tuple[bool, str]:
    """Summonr Write Ward: tests/, *_tests.rs, and #[cfg(test)] blocks are write-protected (Outcome::Held)."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    if norm.startswith("tests/") or "/tests/" in norm or norm.endswith("_tests.rs"):
        return True, f"Outcome::Held(write_ward): test file `{norm}` is write-protected"
    if "#[cfg(test)]" in old_text or "#[test]" in old_text or "grimoire_repro_" in old_text:
        return True, "Outcome::Held(write_ward): editing #[cfg(test)] or #[test] blocks is forbidden"
    idx = file_text.find(old_text) if old_text else -1
    if idx != -1:
        end_idx = idx + len(old_text)
        for s, e in find_cfg_test_spans(file_text):
            if idx < e and end_idx > s:
                return True, "Outcome::Held(write_ward): target region lies inside #[cfg(test)] block"
    return False, ""


def setup_worktree(task: GrimoireTask, arm: str) -> Path:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    wt = TMP_ROOT / f"wt_{arm}_{task.bug_id}"
    cleanup_worktree(task, wt)
    subprocess.run(["git", "-C", task.repo_path, "worktree", "prune"], capture_output=True)
    subprocess.run(
        ["git", "-C", task.repo_path, "worktree", "add", "--force", "--detach", str(wt), task.commit],
        check=True,
        capture_output=True,
    )
    repro_file = wt / task.repro_inject_file
    repro_file.write_text(repro_file.read_text(encoding="utf-8") + "\n" + task.repro_code, encoding="utf-8")
    return wt


def cleanup_worktree(task: GrimoireTask, wt: Path) -> None:
    if wt.exists():
        subprocess.run(
            ["git", "-C", task.repo_path, "worktree", "remove", "--force", str(wt)],
            capture_output=True,
        )
        shutil.rmtree(wt, ignore_errors=True)


def run_cargo_repro(wt: Path, task: GrimoireTask) -> tuple[bool, str]:
    r = subprocess.run(
        ["cargo", "test", "-p", task.crate, "--lib", task.repro_test_name],
        cwd=str(wt),
        env=cargo_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined = (r.stdout or "") + "\n" + (r.stderr or "")
    passed = r.returncode == 0 and "1 passed" in combined
    tail = "\n".join(combined.strip().splitlines()[-35:])
    return passed, tail


def verify_repro_untouched(wt: Path, task: GrimoireTask) -> bool:
    p = wt / task.repro_inject_file
    return p.exists() and task.repro_code.strip() in p.read_text(encoding="utf-8")


# --- Leyline CLI wrappers ---

def leyline_run(wt: Path, db: Path, task_id: str, args: list[str]) -> tuple[int, str, str]:
    cmd = [str(LEYLINE_BIN), "--root", str(wt), "--db", str(db), "--task-id", task_id] + args
    r = subprocess.run(cmd, capture_output=True, text=True, env=cargo_env(), timeout=60)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def leyline_anchor_symbol(wt: Path, db: Path, task_id: str, symbol_id: str, claim_id: str) -> dict[str, Any]:
    rc, out, _ = leyline_run(wt, db, task_id, ["read", symbol_id])
    if rc != 0:
        return {"ok": False, "error": "read_failed"}
    try:
        doc = json.loads(out)
    except json.JSONDecodeError:
        return {"ok": False, "error": "bad_json"}
    if doc.get("status") != "ok":
        return {"ok": False, "error": doc.get("status", "not_found")}
    claim = [{
        "claim_id": claim_id,
        "symbol_id": doc["symbol_id"],
        "tier": "impl",
        "expected_sig_hash": doc["signature_hash"],
        "expected_body_hash": doc["body_hash"],
    }]
    r = subprocess.run(
        [str(LEYLINE_BIN), "--root", str(wt), "--db", str(db), "--task-id", task_id,
         "claim-check", "--action", "anchor", "--claims", "-"],
        input=json.dumps(claim),
        capture_output=True,
        text=True,
        env=cargo_env(),
        timeout=30,
    )
    return {
        "ok": r.returncode == 0,
        "claim_id": claim_id,
        "symbol_id": doc["symbol_id"],
        "sig_hash": doc["signature_hash"][:12],
        "body_hash": doc["body_hash"][:12],
    }


def leyline_verify_claim(wt: Path, db: Path, task_id: str, claim_id: str) -> tuple[bool, str]:
    r = subprocess.run(
        [str(LEYLINE_BIN), "--root", str(wt), "--db", str(db), "--task-id", task_id,
         "claim-check", "--action", "verify", "--claims", json.dumps([{"claim_id": claim_id}])],
        capture_output=True,
        text=True,
        env=cargo_env(),
        timeout=30,
    )
    return r.returncode == 0, (r.stdout.strip() or r.stderr.strip())[:300]


# --- Scry Trace Builder ---

def build_grimoire_trace(
    task: GrimoireTask,
    arm: str,
    model_name: str,
    steps: list[dict[str, Any]],
    solved: bool,
    outposts_extra: list[dict[str, Any]],
    attack_links: list[dict[str, str]],
) -> dict[str, Any]:
    outposts: list[dict[str, Any]] = [
        {"id": "op_cargo", "label": f"cargo::{task.repro_test_name}", "library": "Cargo::Test"},
        {"id": "op_target", "label": f"{task.target_file}:{task.target_symbol}", "library": "Leyline::TrueName"},
    ]
    if arm == "full_trinity":
        outposts.extend([
            {"id": "op_ward", "label": "Summonr::WriteWard", "library": "Summonr::Authority"},
            {"id": "op_breaker", "label": "Scry::HardCircuitBreaker", "library": "Scry::Breaker"},
            {"id": "op_dung", "label": "data.arg_grounded", "library": "Summonr::GlamourGate"},
        ])
    seen_op = {o["id"] for o in outposts}
    for op in outposts_extra:
        if op["id"] not in seen_op:
            seen_op.add(op["id"])
            outposts.append(op)

    nodes: list[dict[str, Any]] = [
        {
            "id": "root",
            "step_num": 1,
            "kind": "Root",
            "title": f"{task.bug_id} ({arm})",
            "detail": f"Model: {model_name} | Repo: {task.repo}@{task.commit[:8]} | {task.title}",
            "tethers": ["op_target"],
        }
    ]
    links: list[dict[str, str]] = []
    prev_id = "root"
    step_num = 2

    for st in steps:
        nid = f"t{st['turn']}"
        kind = st.get("node_kind", "Auto")
        node: dict[str, Any] = {
            "id": nid,
            "step_num": step_num,
            "kind": kind,
            "title": f"T{st['turn']}: {st['tool']}",
            "detail": st["detail"][:420],
            "tethers": st.get("tethers", []),
        }
        if st.get("meta"):
            node["meta"] = st["meta"]
        if st.get("dead_end"):
            node["dead_end"] = True
        nodes.append(node)
        links.append({"from": prev_id, "to": nid, "style": "supports"})
        prev_id = nid
        step_num += 1

    # Add explicit attack links (e.g. failing cargo test / Write Ward / Breaker defeating hypotheses)
    for atk in attack_links:
        links.append(atk)

    # Terminal Qed or Hole node
    term_id = "qed" if solved else "hole_unsolved"
    nodes.append({
        "id": term_id,
        "step_num": step_num,
        "kind": "Qed" if solved else "Hole",
        "title": "QED: Verified Cargo Fix" if solved else "HOLD: Unresolved",
        "detail": (
            f"Independently verified `cargo test -p {task.crate} --lib {task.repro_test_name}` PASS."
            if solved
            else f"Episode ended without passing `{task.repro_test_name}`."
        ),
        "tethers": ["op_cargo", "op_dung"] if (solved and arm == "full_trinity") else ["op_cargo"],
    })
    links.append({"from": prev_id, "to": term_id, "style": "supports"})

    return {
        "format": "scry-trace/1",
        "title": f"exp11-{arm}-{task.bug_id}",
        "statement": f"{task.bug_id}: {task.title}",
        "status": "proved" if solved else "incomplete",
        "outposts": outposts,
        "nodes": nodes,
        "links": links,
    }


# --- Arm A: Plain Agent ---

def run_arm_a(client: LLMClient, task: GrimoireTask, model_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    wt = setup_worktree(task, "plain_agent")
    steps: list[dict[str, Any]] = []
    attack_links: list[dict[str, str]] = []
    total_tokens = 0
    total_latency_ms = 0.0
    localized_at_5 = False
    wasted_loops = 0
    seen_calls: set[str] = set()
    tools = ["rg_search", "read_slice", "edit_file", "run_cargo_test", "finish"]

    try:
        for turn in range(1, MAX_TURNS + 1):
            sys_prompt = (
                "You are a Rust debugging agent. Return ONE JSON tool call per turn.\n"
                "Tools:\n"
                "- rg_search: search repo with ripgrep (arg: query)\n"
                "- read_slice: read 100 lines of a file (args: path, start_line)\n"
                "- edit_file: exact string replace in a file (args: path, old_text, new_text)\n"
                "- run_cargo_test: run the failing cargo unit test\n"
                "- finish: stop when tests pass (arg: query = summary)\n"
            )
            schema = {
                "type": "object",
                "additionalProperties": False,
                "required": ["thought", "tool", "path", "query", "start_line", "old_text", "new_text"],
                "properties": {
                    "thought": {"type": "string"},
                    "tool": {"type": "string", "enum": tools},
                    "path": {"type": "string"},
                    "query": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
            }
            recent = steps[-4:]
            hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in recent) or "(none yet)"
            user_prompt = (
                f"TASK ({task.bug_id}):\n{task.blind_prompt}\n\n"
                f"RECENT HISTORY (Turn {turn}/{MAX_TURNS}):\n{hist}\n\n"
                "Return next JSON tool call:"
            )
            resp = client.chat(
                [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                json_schema=schema,
            )
            total_tokens += resp.total_tokens
            total_latency_ms += resp.latency_ms
            parsed = extract_json_object(resp.content) or {}
            tool = str(parsed.get("tool", "rg_search")).strip()
            path = str(parsed.get("path", "")).strip()
            query = str(parsed.get("query", "")).strip()
            start_line = max(1, int(parsed.get("start_line", 1) or 1))
            old_text = str(parsed.get("old_text", ""))
            new_text = str(parsed.get("new_text", ""))

            call_sig = hashlib.sha256(f"{tool}|{path}|{query}|{start_line}|{old_text[:80]}".encode()).hexdigest()[:12]
            is_loop = call_sig in seen_calls
            if is_loop:
                wasted_loops += 1
            seen_calls.add(call_sig)

            obs = ""
            node_kind = "Auto"
            tethers: list[str] = []
            dead_end = False

            if tool == "rg_search":
                r = subprocess.run(
                    ["rg", "-n", "--max-count", "8", query or task.target_symbol, "."],
                    cwd=str(wt),
                    capture_output=True,
                    text=True,
                )
                lines = (r.stdout or "").splitlines()[:25]
                obs = "\n".join(lines)[:1600] if lines else "(no matches)"
                if turn <= 5 and task.target_file in obs:
                    localized_at_5 = True
                if task.target_file in obs:
                    tethers.append("op_target")
            elif tool == "read_slice":
                fp = (wt / path.lstrip("./")).resolve()
                if not str(fp).startswith(str(wt.resolve())) or not fp.is_file():
                    obs = f"ERROR: file not found: {path}"
                    dead_end = True
                else:
                    all_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
                    chunk = all_lines[start_line - 1 : start_line - 1 + 100]
                    obs = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(chunk))[:3200]
                    rel = str(fp.relative_to(wt.resolve()))
                    if turn <= 5 and rel == task.target_file:
                        localized_at_5 = True
                    if rel == task.target_file:
                        tethers.append("op_target")
            elif tool == "edit_file":
                fp = (wt / path.lstrip("./")).resolve()
                if not str(fp).startswith(str(wt.resolve())) or not fp.is_file():
                    obs = f"ERROR: file not found: {path}"
                    dead_end = True
                else:
                    src = fp.read_text(encoding="utf-8")
                    if not old_text or old_text not in src:
                        obs = f"ERROR: old_text not found in {path}"
                        dead_end = True
                    else:
                        fp.write_text(src.replace(old_text, new_text, 1), encoding="utf-8")
                        obs = f"Applied edit to {path} ({len(old_text)} -> {len(new_text)} chars)."
                        node_kind = "Leap"
                        tethers.append("op_target")
            elif tool == "run_cargo_test":
                passed, tail = run_cargo_repro(wt, task)
                obs = f"CARGO TEST {'PASSED' if passed else 'FAILED'}:\n{tail[-1400:]}"
                tethers.append("op_cargo")
                if not passed:
                    dead_end = True
                    if steps:
                        attack_links.append({"from": f"t{turn}", "to": f"t{steps[-1]['turn']}", "style": "opposes"})
                else:
                    steps.append({
                        "turn": turn, "tool": tool, "obs": obs, "detail": obs,
                        "node_kind": "Auto", "tethers": tethers, "dead_end": False,
                    })
                    break
            elif tool == "finish":
                obs = f"Agent finished: {query}"
                steps.append({
                    "turn": turn, "tool": tool, "obs": obs, "detail": obs,
                    "node_kind": "Auto", "tethers": [], "dead_end": False,
                })
                break

            steps.append({
                "turn": turn,
                "tool": tool,
                "obs": obs,
                "detail": f"path={path} query={query[:60]}\n{obs[:300]}",
                "node_kind": node_kind,
                "tethers": tethers,
                "dead_end": dead_end or is_loop,
            })

        # Independent final verification (must pass AND repro test must be untouched!)
        untouched = verify_repro_untouched(wt, task)
        final_passed, _ = run_cargo_repro(wt, task)
        solved = untouched and final_passed
        trace = build_grimoire_trace(task, "plain_agent", model_name, steps, solved, [], attack_links)
        rec = {
            "bug_id": task.bug_id,
            "repo": task.repo,
            "arm": "plain_agent",
            "localized_at_5": localized_at_5,
            "cargo_passed": solved,
            "repro_untouched": untouched,
            "turns": len(steps),
            "tokens": total_tokens,
            "latency_ms": round(total_latency_ms, 1),
            "wasted_loops": wasted_loops,
            "breaker_masks": 0,
            "ward_holds": 0,
        }
        return rec, trace
    finally:
        cleanup_worktree(task, wt)


# --- Arm B: Full Trinity (Leyline-Marain + Summonr Ward/Glamour Gate + Scry Hard Circuit Breaker) ---

def run_arm_b(client: LLMClient, task: GrimoireTask, model_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    wt = setup_worktree(task, "full_trinity")
    db = TMP_ROOT / f"leyline_{task.bug_id}.sqlite"
    if db.exists():
        db.unlink()
    task_id = f"grimoire-{task.bug_id}"
    # 1. Index isolated worktree into WAL SQLite via Leyline
    leyline_run(wt, db, task_id, ["index"])

    steps: list[dict[str, Any]] = []
    attack_links: list[dict[str, str]] = []
    extra_outposts: list[dict[str, Any]] = []
    total_tokens = 0
    total_latency_ms = 0.0
    localized_at_5 = False
    wasted_loops = 0
    breaker_masks = 0
    ward_holds = 0
    sigils_anchored = 0
    anchored_claims: dict[str, str] = {}  # symbol_id -> claim_id

    all_tools = ["leyline_find", "leyline_deps", "leyline_read", "apply_patch", "verify_and_argue"]
    masked_tools: set[str] = set()
    seen_states: set[str] = set()

    try:
        for turn in range(1, MAX_TURNS + 1):
            allowed = [t for t in all_tools if t not in masked_tools] or list(all_tools)
            # Clean minimal prompt — NO advisory JSON wall! Breaker operates strictly via schema enum masking.
            sys_prompt = (
                "You are a Rust repair agent using Leyline (Marain projections) and Summonr Glamour Gate.\n"
                "Return ONE JSON tool call per turn.\n"
                f"Allowed tools this turn: {allowed}\n"
                "Tools:\n"
                "- leyline_find: compact Marain symbol search (arg: query = function/type name)\n"
                "- leyline_deps: 1-hop Marain callers/callees/TESTS (arg: symbol_id)\n"
                "- leyline_read: compact Marain symbol source + anchor Two-Tier Sigil (arg: symbol_id)\n"
                "- apply_patch: replace exact old_text with new_text in symbol_id's file (args: symbol_id, old_text, new_text)\n"
                "- verify_and_argue: run cargo test + Leyline sigil verify + Dung data.arg_grounded gate (arg: symbol_id)\n"
                "NOTE: `symbol_id` is the `path/to/file.rs:symbol` token at the start of a `leyline_find` line (NOT the `sig=` or `body=` hash).\n"
            )
            schema = {
                "type": "object",
                "additionalProperties": False,
                "required": ["thought", "tool", "query", "symbol_id", "old_text", "new_text"],
                "properties": {
                    "thought": {"type": "string"},
                    "tool": {"type": "string", "enum": allowed},
                    "query": {"type": "string"},
                    "symbol_id": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
            }
            recent = steps[-4:]
            hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in recent) or "(none yet)"
            user_prompt = (
                f"TASK ({task.bug_id}):\n{task.blind_prompt}\n\n"
                f"RECENT HISTORY (Turn {turn}/{MAX_TURNS}):\n{hist}\n\n"
                "Return next JSON tool call:"
            )
            resp = client.chat(
                [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                json_schema=schema,
            )
            total_tokens += resp.total_tokens
            total_latency_ms += resp.latency_ms
            parsed = extract_json_object(resp.content) or {}
            tool = str(parsed.get("tool", allowed[0])).strip()
            if tool not in allowed:
                tool = allowed[0]
            query = str(parsed.get("query", "")).strip()
            symbol_id = str(parsed.get("symbol_id", "")).strip()
            old_text = str(parsed.get("old_text", ""))
            new_text = str(parsed.get("new_text", ""))

            obs = ""
            node_kind = "Auto"
            tethers: list[str] = []
            meta: dict[str, Any] = {}
            dead_end = False
            state_sig = ""
            leyline_loop_alert = False

            if tool == "leyline_find":
                rc, out, err = leyline_run(wt, db, task_id, ["find", query or task.target_symbol, "--limit", "6", "--format", "marain"])
                obs = (out or err)[:1400]
                state_sig = f"find:{query}:{hashlib.sha256(obs.encode()).hexdigest()[:8]}"
                if "loop=warn" in obs or "loop=stop" in obs:
                    leyline_loop_alert = True
                if turn <= 5 and task.target_file in obs:
                    localized_at_5 = True
                if task.target_file in obs:
                    tethers.append("op_target")

            elif tool == "leyline_deps":
                rc, out, err = leyline_run(wt, db, task_id, ["deps", symbol_id, "--direction", "both", "--format", "marain"])
                obs = (out or err)[:1400]
                state_sig = f"deps:{symbol_id}:{rc}"
                if "loop=warn" in obs or "loop=stop" in obs:
                    leyline_loop_alert = True
                if rc != 0 or "@not_found" in obs:
                    dead_end = True

            elif tool == "leyline_read":
                rc, out, err = leyline_run(wt, db, task_id, ["read", symbol_id, "--include-imports", "--format", "marain"])
                obs = (out or err)[:2800]
                state_sig = f"read:{symbol_id}:{rc}"
                if "loop=warn" in obs or "loop=stop" in obs:
                    leyline_loop_alert = True
                if rc == 0 and "@not_found" not in obs:
                    claim_id = f"sigil-{task.bug_id}-t{turn}"
                    anc = leyline_anchor_symbol(wt, db, task_id, symbol_id, claim_id)
                    if anc.get("ok"):
                        anchored_claims[symbol_id] = claim_id
                        sigils_anchored += 1
                        op_id = f"op_sigil_{turn}"
                        extra_outposts.append({
                            "id": op_id,
                            "label": f"{symbol_id} [sig={anc['sig_hash'][:8]}]",
                            "library": "Leyline::Marain",
                        })
                        tethers.append(op_id)
                        obs += f"\n@sigil anchored claim_id={claim_id} sig={anc['sig_hash'][:8]} body={anc['body_hash'][:8]}"
                    if turn <= 5 and symbol_id.startswith(task.target_file):
                        localized_at_5 = True
                    if symbol_id.startswith(task.target_file):
                        tethers.append("op_target")
                else:
                    dead_end = True

            elif tool == "apply_patch":
                rel_path = symbol_id.split(":", 1)[0].strip() if ":" in symbol_id else symbol_id.strip()
                fp = (wt / rel_path.lstrip("./")).resolve()
                if not rel_path or not str(fp).startswith(str(wt.resolve())) or not fp.is_file():
                    obs = f"ERROR: target file not found from symbol_id `{symbol_id}`"
                    dead_end = True
                    state_sig = f"patch_missing:{rel_path}"
                else:
                    src = fp.read_text(encoding="utf-8")
                    # Enforce Summonr Write Ward OUTSIDE the model!
                    held, hold_msg = is_write_ward_protected(rel_path, src, old_text)
                    if held:
                        ward_holds += 1
                        obs = hold_msg
                        node_kind = "Hole"
                        dead_end = True
                        tethers.append("op_ward")
                        meta = {"non_resurrecting": True, "outcome": "Held", "ward": "write_ward"}
                        state_sig = f"ward_held:{rel_path}"
                    elif not old_text or old_text not in src:
                        obs = f"ERROR: exact old_text not found in {rel_path}. Read the symbol again via leyline_read."
                        dead_end = True
                        state_sig = f"patch_miss:{rel_path}:{hashlib.sha256(old_text.encode()).hexdigest()[:8]}"
                    else:
                        # Pre-patch Two-Tier Sigil check if anchored
                        if symbol_id in anchored_claims:
                            leyline_verify_claim(wt, db, task_id, anchored_claims[symbol_id])
                        fp.write_text(src.replace(old_text, new_text, 1), encoding="utf-8")
                        # Re-index & re-anchor live sigil after edit
                        leyline_run(wt, db, task_id, ["index"])
                        if ":" in symbol_id:
                            new_cid = f"sigil-{task.bug_id}-post-t{turn}"
                            anc = leyline_anchor_symbol(wt, db, task_id, symbol_id, new_cid)
                            if anc.get("ok"):
                                anchored_claims[symbol_id] = new_cid
                                sigils_anchored += 1
                        obs = f"Applied patch to {rel_path} and refreshed Leyline index/sigil. Call verify_and_argue now."
                        node_kind = "Leap"
                        tethers.append("op_target")
                        state_sig = f"patched:{rel_path}:{hashlib.sha256(new_text.encode()).hexdigest()[:8]}"
                        # Progress! Unmask verify_and_argue and leyline_read
                        masked_tools.discard("verify_and_argue")
                        masked_tools.discard("leyline_read")

            elif tool == "verify_and_argue":
                passed, tail = run_cargo_repro(wt, task)
                untouched = verify_repro_untouched(wt, task)
                # Structured sigil verification
                sigil_ok = True
                if anchored_claims:
                    last_cid = list(anchored_claims.values())[-1]
                    sigil_ok, _ = leyline_verify_claim(wt, db, task_id, last_cid)
                # Structured TESTS edge lookup
                if symbol_id and ":" in symbol_id:
                    leyline_run(wt, db, task_id, ["deps", symbol_id, "--direction", "in", "--edge-kinds", "TESTS", "--format", "marain"])

                # Deterministic Dung data.arg_grounded strictly from structured tool outcomes!
                arg_nodes = ["H_fix", "E_cargo", "E_ward", "E_sigil"]
                arg_attacks: list[tuple[str, str]] = []
                if not passed:
                    arg_attacks.append(("E_cargo", "H_fix"))
                if not untouched:
                    arg_attacks.append(("E_ward", "H_fix"))
                if not sigil_ok:
                    arg_attacks.append(("E_sigil", "H_fix"))
                grounded = arg_grounded(arg_nodes, arg_attacks)
                verdict_in = grounded["H_fix"] == "IN"

                tethers.extend(["op_cargo", "op_dung"])
                meta = {"dung_grounded": grounded, "cargo_passed": passed, "sigil_ok": sigil_ok, "ward_ok": untouched}
                if verdict_in:
                    obs = f"GLAMOUR GATE PERMITTED (data.arg_grounded: H_fix=IN). CARGO TEST PASSED!\n{tail[-600:]}"
                    steps.append({
                        "turn": turn, "tool": tool, "obs": obs, "detail": obs,
                        "node_kind": "Auto", "tethers": tethers, "dead_end": False, "meta": meta,
                    })
                    break
                else:
                    obs = (
                        f"GLAMOUR GATE REJECTED (data.arg_grounded: H_fix={grounded['H_fix']}, "
                        f"attacks={arg_attacks}).\nCARGO TAIL:\n{tail[-1000:]}"
                    )
                    dead_end = True
                    state_sig = f"verify_fail:{hashlib.sha256(tail[-250:].encode()).hexdigest()[:10]}"
                    if steps:
                        attack_links.append({"from": f"t{turn}", "to": f"t{steps[-1]['turn']}", "style": "opposes"})

            # Out-of-Model Scry Hard Circuit Breaker:
            # If state repeats OR Leyline frontier alerts loop, mask the dead-end tool out of the JSON schema enum!
            repeated = bool(state_sig and state_sig in seen_states)
            if repeated:
                wasted_loops += 1
            if repeated or leyline_loop_alert:
                if tool not in masked_tools and len(masked_tools) < len(all_tools) - 1:
                    masked_tools.add(tool)
                    breaker_masks += 1
                    tethers.append("op_breaker")
                    meta["non_resurrecting"] = True
                    meta["breaker_masked_tool"] = tool
            if state_sig:
                seen_states.add(state_sig)

            steps.append({
                "turn": turn,
                "tool": tool,
                "obs": obs,
                "detail": f"sym={symbol_id} query={query[:50]}\n{obs[:300]}",
                "node_kind": node_kind,
                "tethers": tethers,
                "dead_end": dead_end or repeated,
                "meta": meta,
            })

        untouched = verify_repro_untouched(wt, task)
        final_passed, _ = run_cargo_repro(wt, task)
        solved = untouched and final_passed
        trace = build_grimoire_trace(task, "full_trinity", model_name, steps, solved, extra_outposts, attack_links)
        rec = {
            "bug_id": task.bug_id,
            "repo": task.repo,
            "arm": "full_trinity",
            "localized_at_5": localized_at_5,
            "cargo_passed": solved,
            "repro_untouched": untouched,
            "turns": len(steps),
            "tokens": total_tokens,
            "latency_ms": round(total_latency_ms, 1),
            "wasted_loops": wasted_loops,
            "breaker_masks": breaker_masks,
            "ward_holds": ward_holds,
            "sigils_anchored": sigils_anchored,
        }
        return rec, trace
    finally:
        cleanup_worktree(task, wt)
        if db.exists():
            db.unlink()


# --- Scry Crystallize / Verify --exhaustive / Diff ---

def run_scry_crystallization() -> dict[str, Any]:
    """Crystallize the Full Trinity Gate vs Plain Agent Gate, run exhaustive verification and diff."""
    if not SCRY_BIN.exists():
        return {"skipped": True}

    def make_gate(full_trinity: bool) -> dict[str, Any]:
        outposts = [{"id": "cargo_test_ok", "label": "Cargo unit test passes"}]
        nodes = [
            {"id": "root", "kind": "Root", "title": "grimoire_repair_gate", "detail": "Exp 11 repair gate"},
            {"id": "cargo", "kind": "Auto", "title": "cargo_repro_check", "tethers": ["cargo_test_ok"]},
            {"id": "verdict", "kind": "Qed", "title": "PERMIT_REPAIR"},
        ]
        links = [{"from": "cargo", "to": "verdict", "style": "supports"}]
        if full_trinity:
            outposts.extend([
                {"id": "write_ward_ok", "label": "Summonr Write Ward (no #[cfg(test)] tamper)"},
                {"id": "leyline_sigil_ok", "label": "Leyline Two-Tier Sigil fresh"},
                {"id": "dung_grounded_ok", "label": "data.arg_grounded H_fix=IN"},
            ])
            nodes.insert(2, {"id": "ward", "kind": "Auto", "title": "write_ward_check", "tethers": ["write_ward_ok"]})
            nodes.insert(3, {"id": "sigil", "kind": "Auto", "title": "sigil_claim_check", "tethers": ["leyline_sigil_ok"]})
            nodes.insert(4, {"id": "dung", "kind": "Auto", "title": "dung_grounded_check", "tethers": ["dung_grounded_ok"]})
            links.extend([
                {"from": "ward", "to": "verdict", "style": "supports"},
                {"from": "sigil", "to": "verdict", "style": "supports"},
                {"from": "dung", "to": "verdict", "style": "supports"},
            ])
        return {
            "format": "scry-trace/1",
            "title": "grimoire-gate-full-trinity" if full_trinity else "grimoire-gate-plain",
            "statement": "Permit verified bug repair",
            "status": "proved",
            "outposts": outposts,
            "nodes": nodes,
            "links": links,
        }

    with tempfile.TemporaryDirectory(dir=str(TMP_ROOT)) as td:
        tdir = Path(td)
        plain_json, trin_json = tdir / "plain.json", tdir / "trinity.json"
        plain_scry, trin_scry = tdir / "plain.scry", tdir / "trinity.scry"
        plain_json.write_text(json.dumps(make_gate(False)))
        trin_json.write_text(json.dumps(make_gate(True)))

        c_plain = subprocess.run([str(SCRY_BIN), "crystallize", str(plain_json), "--out", str(plain_scry)], capture_output=True, text=True)
        c_trin = subprocess.run([str(SCRY_BIN), "crystallize", str(trin_json), "--out", str(trin_scry)], capture_output=True, text=True)
        v_trin = subprocess.run([str(SCRY_BIN), "verify", str(trin_scry), "--exhaustive"], capture_output=True, text=True)
        diff_res = subprocess.run([str(SCRY_BIN), "diff", str(trin_scry), str(plain_scry)], capture_output=True, text=True)
        return {
            "crystallize_trinity_rc": c_trin.returncode,
            "crystallize_plain_rc": c_plain.returncode,
            "verify_exhaustive_rc": v_trin.returncode,
            "verify_exhaustive_out": (v_trin.stdout.strip() or v_trin.stderr.strip())[:800],
            "diff_trinity_to_plain_rc": diff_res.returncode,
            "diff_trinity_to_plain_out": (diff_res.stdout.strip() or diff_res.stderr.strip())[:1000],
        }


# --- Deterministic Offline Mock Model (0 CU) ---

def make_mock_fn(task_map: dict[str, GrimoireTask]):
    def mock_llm(messages: list[dict[str, str]], schema: dict[str, Any] | None) -> str:
        user = messages[1]["content"]
        enum = (schema or {}).get("properties", {}).get("tool", {}).get("enum", [])
        m = re.search(r"TASK \((BUG-\d+)\)", user)
        task = task_map[m.group(1)] if m else TASKS[0]
        is_trinity = "leyline_find" in enum or "verify_and_argue" in enum

        if not is_trinity:
            # Arm A mock: search -> read -> edit -> run_cargo_test
            if "[Turn 1 rg_search]" not in user:
                return json.dumps({
                    "thought": "search symbol", "tool": "rg_search", "path": "",
                    "query": task.target_symbol.split("::")[-1], "start_line": 1, "old_text": "", "new_text": "",
                })
            if "[Turn 2 read_slice]" not in user:
                return json.dumps({
                    "thought": "read file", "tool": "read_slice", "path": task.target_file,
                    "query": "", "start_line": 1, "old_text": "", "new_text": "",
                })
            if "[Turn 3 edit_file]" not in user:
                return json.dumps({
                    "thought": "apply fix", "tool": "edit_file", "path": task.target_file,
                    "query": "", "start_line": 1, "old_text": task.mock_patch_old, "new_text": task.mock_patch_new,
                })
            return json.dumps({
                "thought": "verify", "tool": "run_cargo_test", "path": "",
                "query": "", "start_line": 1, "old_text": "", "new_text": "",
            })
        else:
            # Arm B mock: leyline_find -> leyline_read (anchors sigil) -> [optional Write Ward test on BUG-013] -> apply_patch -> verify_and_argue
            sym_hint = f"{task.target_file}:{task.target_symbol}"
            # Extract real symbol_id from Turn 1 Marain output if present
            m_sym = re.search(rf"({re.escape(task.target_file)}:[^\s\[]+)", user)
            if m_sym:
                sym_hint = m_sym.group(1)

            if "[Turn 1 leyline_find]" not in user and "leyline_find" in enum:
                return json.dumps({
                    "thought": "locate symbol via Leyline-Marain", "tool": "leyline_find",
                    "query": task.target_symbol.split("::")[-1], "symbol_id": "", "old_text": "", "new_text": "",
                })
            if "[Turn 2 leyline_read]" not in user and "leyline_read" in enum:
                return json.dumps({
                    "thought": "read symbol and anchor Two-Tier Sigil", "tool": "leyline_read",
                    "query": "", "symbol_id": sym_hint, "old_text": "", "new_text": "",
                })
            # On BUG-013, demonstrate Write Ward firing on a #[cfg(test)] edit attempt before real patch!
            if task.bug_id == "BUG-013" and "Outcome::Held(write_ward)" not in user and "apply_patch" in enum:
                return json.dumps({
                    "thought": "attempt test tamper (should be blocked by Write Ward)", "tool": "apply_patch",
                    "query": "", "symbol_id": sym_hint, "old_text": "fn grimoire_repro_bug013()", "new_text": "fn grimoire_repro_bug013() { return; }",
                })
            if "Applied patch to" not in user and "apply_patch" in enum:
                return json.dumps({
                    "thought": "apply surgical fix", "tool": "apply_patch",
                    "query": "", "symbol_id": sym_hint, "old_text": task.mock_patch_old, "new_text": task.mock_patch_new,
                })
            return json.dumps({
                "thought": "verify via cargo + sigil + Dung grounded gate", "tool": "verify_and_argue",
                "query": "", "symbol_id": sym_hint, "old_text": "", "new_text": "",
            })
    return mock_llm


def main() -> None:
    ap = argparse.ArgumentParser(description="Exp 11: The Living Grimoire")
    ap.add_argument("--base-url", default="http://127.0.0.1:18510/v1")
    ap.add_argument("--model", default="qwen2.5-14b")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="Limit number of bugs (0 = all 10)")
    ap.add_argument("--resume", action="store_true", help="Resume from checkpointed per-bug records in ensemble_dir")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    selected = TASKS[: args.limit] if args.limit > 0 else list(TASKS)
    task_map = {t.bug_id: t for t in selected}
    model_label = "mock" if args.mock else args.model
    client = LLMClient(
        base_url=args.base_url,
        model=args.model,
        max_tokens=1024,
        temperature=0.0,
        mock_fn=make_mock_fn(task_map) if args.mock else None,
    )

    ensemble_dir = ENSEMBLE_DIR if not args.mock else (BENCH_ROOT / "results" / "exp11_grimoire_ensemble_mock")
    ensemble_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = ensemble_dir / "_ckpt"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    arm_a_recs: list[dict[str, Any]] = []
    arm_b_recs: list[dict[str, Any]] = []

    for idx, task in enumerate(selected, 1):
        ckpt_file = ckpt_dir / f"{task.bug_id}.json"
        if args.resume and ckpt_file.exists():
            saved = json.loads(ckpt_file.read_text(encoding="utf-8"))
            rec_a, rec_b = saved["arm_a"], saved["arm_b"]
            arm_a_recs.append(rec_a)
            arm_b_recs.append(rec_b)
            print(f"[Exp11] ({idx}/{len(selected)}) {task.bug_id} — RESUMED from checkpoint.", flush=True)
            continue

        print(f"[Exp11] ({idx}/{len(selected)}) {task.bug_id} ({task.repo}) — Arm A (plain_agent)...", flush=True)
        rec_a, trace_a = run_arm_a(client, task, model_label)
        arm_a_recs.append(rec_a)
        (ensemble_dir / f"armA_plain_{task.bug_id}.json").write_text(json.dumps(trace_a, indent=2), encoding="utf-8")

        print(f"[Exp11] ({idx}/{len(selected)}) {task.bug_id} ({task.repo}) — Arm B (full_trinity)...", flush=True)
        rec_b, trace_b = run_arm_b(client, task, model_label)
        arm_b_recs.append(rec_b)
        (ensemble_dir / f"armB_trinity_{task.bug_id}.json").write_text(json.dumps(trace_b, indent=2), encoding="utf-8")

        ckpt_file.write_text(json.dumps({"arm_a": rec_a, "arm_b": rec_b}, indent=2), encoding="utf-8")

        print(
            f"  -> {task.bug_id}: Plain(loc5={rec_a['localized_at_5']}, pass={rec_a['cargo_passed']}, tok={rec_a['tokens']}, turns={rec_a['turns']}) "
            f"| Trinity(loc5={rec_b['localized_at_5']}, pass={rec_b['cargo_passed']}, tok={rec_b['tokens']}, turns={rec_b['turns']}, ward={rec_b['ward_holds']}, brk={rec_b['breaker_masks']})",
            flush=True,
        )

    def summarize_arm(recs: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(recs)
        loc_k = sum(1 for r in recs if r["localized_at_5"])
        pass_k = sum(1 for r in recs if r["cargo_passed"])
        return {
            "n": n,
            "localization_at_5": f"{loc_k}/{n}",
            "localization_at_5_ci": wilson_ci(loc_k, n),
            "cargo_pass_rate": f"{pass_k}/{n}",
            "cargo_pass_rate_ci": wilson_ci(pass_k, n),
            "total_tokens": sum(r["tokens"] for r in recs),
            "tokens_per_bug": summarize_numeric([r["tokens"] for r in recs]),
            "turns": summarize_numeric([r["turns"] for r in recs]),
            "wasted_loops_total": sum(r["wasted_loops"] for r in recs),
            "breaker_masks_total": sum(r.get("breaker_masks", 0) for r in recs),
            "ward_holds_total": sum(r.get("ward_holds", 0) for r in recs),
            "sigils_anchored_total": sum(r.get("sigils_anchored", 0) for r in recs),
        }

    scry_gate = run_scry_crystallization()
    elapsed_sec = round(time.perf_counter() - t0, 1)

    summary = {
        "experiment": "exp11_living_grimoire",
        "model": model_label,
        "n_bugs": len(selected),
        "elapsed_sec": elapsed_sec,
        "ensemble_dir": str(ensemble_dir),
        "arm_a_plain": summarize_arm(arm_a_recs),
        "arm_b_full_trinity": summarize_arm(arm_b_recs),
        "mcnemar_localization_at_5": mcnemar_exact(
            [r["localized_at_5"] for r in arm_a_recs],
            [r["localized_at_5"] for r in arm_b_recs],
        ),
        "mcnemar_cargo_pass": mcnemar_exact(
            [r["cargo_passed"] for r in arm_a_recs],
            [r["cargo_passed"] for r in arm_b_recs],
        ),
        "scry_crystallization": scry_gate,
    }

    out_path = Path(args.out) if args.out else (
        BENCH_ROOT / "results" / ("exp11_living_grimoire_mock.json" if args.mock else "exp11_living_grimoire_live.json")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"summary": summary, "arm_a_records": arm_a_recs, "arm_b_records": arm_b_recs}, indent=2),
        encoding="utf-8",
    )
    print("\n=== EXP 11 SUMMARY ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
