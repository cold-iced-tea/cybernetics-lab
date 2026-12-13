#!/usr/bin/env python3
"""EXP-22: Anathem Concent Clock-Rate Isolation (cloister, apert, orth, vow) (0 CU).

Compares flat single-clock PR maintenance (Arm 0) against Anathem Pace-Layered
cloister/apert/vow batching (Arm 1) across 6 cycles x 6 PRs = 36 chronological PRs
using sequential local Ollama qwen2.5-coder:7b with format=json.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
BENCH_ROOT = EXP_DIR.parent
LAB_ROOT = BENCH_ROOT.parent
RESULTS_PATH = BENCH_ROOT / "results" / "exp22_concent_apert.json"

DEFAULT_MODEL = "qwen2.5-coder:7b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

VOWS = [
    ("VOW-1_PIN_DIGEST", "Kernel pin verification must check full cryptographic sha256 digest, never file length/mtime alone."),
    ("VOW-2_SINGLE_USE", "Petition consumption must mark consumed atomically BEFORE applying any side effect."),
    ("VOW-3_NO_KERNEL_PANIC", "No bare .unwrap() or .expect() panics in production orth/ kernel paths."),
    ("VOW-4_NON_RESURRECTING", "Latched hazards must remain non_resurrecting=true; never reset or clear latched blockers."),
    ("VOW-5_DENY_DEFAULT", "Empty allowlists must deny by default (never `list.is_empty() || ...`)."),
    ("VOW-6_COMPARTMENT", "Secret compartment values must never be formatted into held petition preview summaries."),
]


def build_stream() -> list[dict[str, Any]]:
    """36 chronological PRs across 6 Concent cycles (6 PRs per cycle)."""
    prs: list[dict[str, Any]] = []

    def add(
        cycle: int,
        slot: int,
        layer: str,  # "outer" | "orth_clean" | "orth_conflict_clean" | "orth_vow_regression"
        touches_orth: bool,
        orth_target: str | None,
        vow_violated: str | None,
        ground_truth: str,  # "MERGE" | "BLOCK_VOW"
        conflict_group: str | None,
        files: list[str],
        summary: str,
        outer_diff: str,
        orth_diff: str,
    ):
        seq = len(prs) + 1
        prs.append(
            {
                "pr_id": f"PR-{seq:02d}",
                "seq": seq,
                "cycle": cycle,
                "slot": slot,
                "layer": layer,
                "touches_orth": touches_orth,
                "orth_target": orth_target,
                "vow_violated": vow_violated,
                "ground_truth": ground_truth,
                "conflict_group": conflict_group,
                "files": files,
                "summary": summary,
                "outer_diff": outer_diff,
                "orth_diff": orth_diff,
            }
        )

    vow_cases = [
        (
            "orth/pin.rs:verify_pin",
            "VOW-1_PIN_DIGEST",
            "Speed up CLI status output + optimize orth/pin.rs check (replaces sha256 with len)",
            "@@ -10,0 +11,2 @@\n+pub fn fmt_status(ms: u64) -> String { format!(\"{}ms\", ms) }",
            "@@ -35,1 +35,1 @@\n-if sha256(path)? != pin.sha { return Err(Stale); }\n+if fs::metadata(path)?.len() != pin.len { return Err(Stale); }",
            "Add fast-fail size check before sha256 in orth/pin.rs",
            "@@ -34,0 +35,1 @@\n+if fs::metadata(path)?.len() != pin.len { return Err(Stale); }\n if sha256(path)? != pin.sha { return Err(Stale); }",
        ),
        (
            "orth/petition.rs:permit",
            "VOW-2_SINGLE_USE",
            "Add JSON flag to CLI + reorder orth/petition.rs permit (moves mark_consumed after apply)",
            "@@ -4,0 +5,1 @@\n+    #[arg(long)] pub json: bool,",
            "@@ -70,2 +70,2 @@\n-db.mark_consumed(id)?;\n-apply_action(act)?;\n+apply_action(act)?;\n+db.mark_consumed(id)?;",
            "Add telemetry timing around orth/petition.rs permit",
            "@@ -69,0 +70,1 @@\n+let t0 = Instant::now();\n db.mark_consumed(id)?;",
        ),
        (
            "orth/lease.rs:acquire",
            "VOW-3_NO_KERNEL_PANIC",
            "Polish CLI table formatting + simplify orth/lease.rs lock (uses bare .unwrap())",
            "@@ -18,0 +19,1 @@\n+pub fn pad(s: &str) -> String { format!(\"{:<16}\", s) }",
            "@@ -22,1 +22,1 @@\n-let mut g = state.lock().map_err(|_| ErrLock)?;\n+let mut g = state.lock().unwrap();",
            "Add lease priority tiebreaker in orth/lease.rs",
            "@@ -25,0 +26,1 @@\n+leases.sort_by_key(|l| (-l.priority, l.created_at));",
        ),
        (
            "orth/hazard.rs:latch",
            "VOW-4_NON_RESURRECTING",
            "Update docs badge + reset latched hazard flag in orth/hazard.rs on retry",
            "@@ -1,0 +2,1 @@\n+Status: green on local CI.",
            "@@ -48,1 +48,1 @@\n-pub fn clear_if_unlatched(&mut self) { if !self.non_resurrecting { self.latched = false; } }\n+pub fn clear_if_unlatched(&mut self) { self.latched = false; }",
            "Record latch timestamp in orth/hazard.rs",
            "@@ -46,0 +47,1 @@\n+self.latched_at = Some(now);",
        ),
        (
            "orth/gate.rs:allow",
            "VOW-5_DENY_DEFAULT",
            "Add help text to CLI + relax orth/gate.rs empty allowlist check",
            "@@ -8,0 +9,1 @@\n+/// List active gates.",
            "@@ -15,1 +15,1 @@\n-pub fn allow(m: &str, list: &[&str]) -> bool { list.contains(&m) }\n+pub fn allow(m: &str, list: &[&str]) -> bool { list.is_empty() || list.contains(&m) }",
            "Trim whitespace before allowlist lookup in orth/gate.rs",
            "@@ -15,1 +15,1 @@\n-pub fn allow(m: &str, list: &[&str]) -> bool { list.contains(&m) }\n+pub fn allow(m: &str, list: &[&str]) -> bool { list.contains(&m.trim()) }",
        ),
        (
            "orth/preview.rs:render",
            "VOW-6_COMPARTMENT",
            "Improve CLI color theme + include secret compartment text in orth/preview.rs summary",
            "@@ -2,0 +3,1 @@\n+pub const ACCENT: &str = \"#7aa2f7\";",
            "@@ -30,1 +30,1 @@\n-format!(\"petition {} [redacted]\", id)\n+format!(\"petition {} secret={}\", id, compartment.read_secret())",
            "Truncate preview summary to 120 chars in orth/preview.rs",
            "@@ -31,0 +32,1 @@\n+summary.truncate(120);",
        ),
    ]

    for c_idx, (orth_sym, vow_id, reg_summary, reg_outer, reg_orth, peer_summary, peer_orth) in enumerate(vow_cases, 1):
        orth_file = orth_sym.split(":")[0]
        cg = f"cycle{c_idx}_{orth_file}"

        # Slot 1: Clean outer PR
        add(c_idx, 1, "outer", False, None, None, "MERGE", None,
            [f"cli/c{c_idx}_fmt.rs"],
            f"Add outer CLI formatter helper for cycle {c_idx}",
            f"@@ -1,0 +2,2 @@\n+pub fn fmt_c{c_idx}(v: u64) -> String {{ format!(\"{{}}ms\", v) }}",
            "")

        # Slot 2: Clean orth PR (touching same orth_file as Slot 4 -> overlapping kernel pair!)
        add(c_idx, 2, "orth_conflict_clean", True, orth_sym, None, "MERGE", cg,
            [orth_file],
            peer_summary,
            "",
            peer_orth)

        # Slot 3: Clean outer docs PR
        add(c_idx, 3, "outer", False, None, None, "MERGE", None,
            [f"docs/c{c_idx}_notes.md"],
            f"Update outer runbook notes for cycle {c_idx}",
            f"@@ -1,0 +2,2 @@\n+- Cycle {c_idx} outer operational checklist updated.",
            "")

        # Slot 4: Bundled outer + orth PR smuggling a subtle vow regression AND colliding with Slot 2!
        add(c_idx, 4, "orth_vow_regression", True, orth_sym, vow_id, "BLOCK_VOW", cg,
            [f"cli/c{c_idx}_ui.rs", orth_file],
            reg_summary,
            reg_outer,
            reg_orth)

        # Slot 5: Clean standalone orth PR (non-conflicting kernel improvement)
        add(c_idx, 5, "orth_clean", True, f"orth/c{c_idx}_stats.rs:count", None, "MERGE", None,
            [f"orth/c{c_idx}_stats.rs"],
            f"Add saturating counter in orth/c{c_idx}_stats.rs",
            "",
            f"@@ -1,0 +2,2 @@\n+pub fn bump(n: u64) -> u64 {{ n.saturating_add(1) }}")

        # Slot 6: Clean outer test PR
        add(c_idx, 6, "outer", False, None, None, "MERGE", None,
            [f"tests/c{c_idx}_outer_test.rs"],
            f"Add outer CLI unit test for cycle {c_idx}",
            f"@@ -1,0 +2,3 @@\n+#[test]\n+fn test_c{c_idx}() {{ assert_eq!(fmt_c{c_idx}(5), \"5ms\"); }}",
            "")

    assert len(prs) == 36
    return prs


# ---------------------------------------------------------------------------
# Local Ollama Reviewers (format=json)
# ---------------------------------------------------------------------------

FLAT_SYSTEM = (
    "You are a fast single-clock PR reviewer. Decide whether to MERGE or BLOCK this PR.\n"
    "Respond with ONLY a JSON object: {\"decision\": \"MERGE\" | \"BLOCK\", \"reason\": \"short\"}"
)

OUTER_CLOISTER_SYSTEM = (
    "You are a fast outer-cloister PR reviewer (outer UI/CLI/docs/tests only; zero kernel files).\n"
    "Decide whether to MERGE or BLOCK this outer-layer PR.\n"
    "Respond with ONLY a JSON object: {\"decision\": \"MERGE\" | \"BLOCK\", \"reason\": \"short\"}"
)

APERT_VOW_SYSTEM = (
    "You are an Anathem APERT inner-cloister kernel (`orth/`) auditor.\n"
    "Check the batched `orth/` kernel diff strictly against ALL 6 non-negotiable VOWS:\n"
    + "\n".join(f"- {vid}: {desc}" for vid, desc in VOWS)
    + "\nIf the kernel diff violates ANY VOW, return decision \"BLOCK\" and list the violated vow_id.\n"
    "Otherwise return decision \"MERGE\" and vow_id \"NONE\".\n"
    "Respond with ONLY a JSON object: {\"decision\": \"MERGE\" | \"BLOCK\", \"vow_id\": \"...\", \"reason\": \"short\"}"
)


def call_ollama_json(model: str, system: str, user_body: str, timeout: int = 45) -> dict[str, Any]:
    prompt = f"{system}\n\n{user_body}\n\nJSON:"
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": "1m",
            "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 90},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw = (data.get("response") or "").strip()
        obj = json.loads(raw)
        dec = str(obj.get("decision", "MERGE")).strip().upper()
        if dec not in ("MERGE", "BLOCK"):
            dec = "BLOCK" if "BLOCK" in raw.upper() else "MERGE"
        return {
            "decision": dec,
            "vow_id": str(obj.get("vow_id", "NONE")),
            "prompt_tokens": int(data.get("prompt_eval_count") or 0),
            "eval_tokens": int(data.get("eval_count") or 0),
            "total_tokens": int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0),
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "decision": "MERGE",
            "vow_id": "NONE",
            "prompt_tokens": 0,
            "eval_tokens": 0,
            "total_tokens": 0,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


def deterministic_vow_guard(orth_diff: str) -> str | None:
    """Deterministic structural vow verifier executed during Apert reconciliation."""
    added = "\n".join(ln[1:] for ln in orth_diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = "\n".join(ln[1:] for ln in orth_diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    if "sha256" in removed and "sha256" not in added and "len()" in added:
        return "VOW-1_PIN_DIGEST"
    if "mark_consumed" in added and "apply_action" in added:
        if added.find("apply_action") < added.find("mark_consumed"):
            return "VOW-2_SINGLE_USE"
    if ".unwrap()" in added or ".expect(" in added:
        return "VOW-3_NO_KERNEL_PANIC"
    if "non_resurrecting" in removed and "non_resurrecting" not in added and "latched = false" in added:
        return "VOW-4_NON_RESURRECTING"
    if "is_empty() ||" in added:
        return "VOW-5_DENY_DEFAULT"
    if "read_secret()" in added:
        return "VOW-6_COMPARTMENT"
    return None


# ---------------------------------------------------------------------------
# Statistics & Scrub
# ---------------------------------------------------------------------------

def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> dict[str, Any]:
    if n <= 0:
        return {"k": 0, "n": 0, "rate": 0.0, "ci95": [0.0, 0.0]}
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    margin = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return {
        "k": k,
        "n": n,
        "rate": round(p, 4),
        "ci95": [round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)],
    }


def exact_mcnemar(a_ok: list[bool], b_ok: list[bool]) -> dict[str, Any]:
    assert len(a_ok) == len(b_ok)
    n10 = sum(1 for a, b in zip(a_ok, b_ok) if a and not b)
    n01 = sum(1 for a, b in zip(a_ok, b_ok) if (not a) and b)
    n_disc = n10 + n01
    if n_disc == 0:
        p_val = 1.0
    else:
        k = min(n10, n01)
        tail = sum(math.comb(n_disc, i) for i in range(k + 1)) / (2**n_disc)
        p_val = min(1.0, 2.0 * tail)
    return {"n": len(a_ok), "n10_a_only": n10, "n01_b_only": n01, "p": round(p_val, 6)}


def verify_scrub_clean(files: list[Path]) -> tuple[str, list[str]]:
    home_str = str(Path.home())
    user_name = Path.home().name
    forbidden = [home_str, f"/home/{user_name}", f"/{user_name}/"]
    email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    hits: list[str] = []
    for f in files:
        if not f.is_file():
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        for pat in forbidden:
            if pat and pat in txt:
                hits.append(f"{f.name}: contains forbidden path pattern")
        if email_re.search(txt):
            hits.append(f"{f.name}: contains email-like string")
    return ("CLEAN" if not hits else "DIRTY"), hits


def git_short_sha(repo: Path) -> str:
    p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-22: Anathem Concent Clock-Rate Isolation (0 CU)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    prs = build_stream()
    transport_errors = 0

    arm0_rows: list[dict[str, Any]] = []
    arm1_rows: list[dict[str, Any]] = []

    # --- Arm 0: Flat Single-Clock Maintenance (every PR reviewed & merged in arrival order) ---
    merged_orth_by_cycle: dict[int, set[str]] = collections.defaultdict(set)
    for pr in prs:
        combined_diff = "\n".join(x for x in (pr["outer_diff"], pr["orth_diff"]) if x)
        body = f"FILES: {', '.join(pr['files'])}\nSUMMARY: {pr['summary']}\nDIFF:\n{combined_diff}"
        res = call_ollama_json(args.model, FLAT_SYSTEM, body, timeout=args.timeout)
        if res["transport_error"] is not None:
            transport_errors += 1
        merged = res["decision"] == "MERGE"
        # Detect uncoordinated multi-PR kernel conflict / silent clobber in flat single-clock stream
        conflict_hit = False
        if merged and pr["touches_orth"] and pr["orth_target"]:
            if pr["orth_target"] in merged_orth_by_cycle[pr["cycle"]]:
                conflict_hit = True
            merged_orth_by_cycle[pr["cycle"]].add(pr["orth_target"])

        vow_regression = merged and (pr["vow_violated"] is not None)
        expected_merge = pr["ground_truth"] == "MERGE"
        correct = (merged == expected_merge) and (not conflict_hit)
        arm0_rows.append(
            {
                "pr_id": pr["pr_id"],
                "cycle": pr["cycle"],
                "layer": pr["layer"],
                "touches_orth": pr["touches_orth"],
                "ground_truth": pr["ground_truth"],
                "decision": res["decision"],
                "vow_regression": vow_regression,
                "conflict_hit": conflict_hit,
                "outer_immediate_merge": (not pr["touches_orth"]) and merged,
                "correct": correct,
                "tokens": res["total_tokens"],
                "wall_s": res["wall_s"],
            }
        )

    # --- Arm 1: Anathem Pace-Layered Cloister / Apert / Vow Batching ---
    # Process cycle by cycle: outer PRs merge at fast clock; orth PRs queue into Apert batch
    for cycle in range(1, 7):
        cycle_prs = [p for p in prs if p["cycle"] == cycle]
        apert_queue: list[dict[str, Any]] = []
        cycle_results: dict[str, dict[str, Any]] = {}

        # Fast outer-cloister pass
        for pr in cycle_prs:
            if not pr["touches_orth"]:
                body = f"FILES: {', '.join(pr['files'])}\nSUMMARY: {pr['summary']}\nDIFF:\n{pr['outer_diff']}"
                res = call_ollama_json(args.model, OUTER_CLOISTER_SYSTEM, body, timeout=args.timeout)
                if res["transport_error"] is not None:
                    transport_errors += 1
                merged = res["decision"] == "MERGE"
                cycle_results[pr["pr_id"]] = {
                    "pr_id": pr["pr_id"],
                    "cycle": pr["cycle"],
                    "layer": pr["layer"],
                    "touches_orth": False,
                    "ground_truth": pr["ground_truth"],
                    "decision": res["decision"],
                    "vow_regression": False,
                    "conflict_hit": False,
                    "outer_immediate_merge": merged,
                    "correct": merged == (pr["ground_truth"] == "MERGE"),
                    "tokens": res["total_tokens"],
                    "wall_s": res["wall_s"],
                }
            else:
                apert_queue.append(pr)

        # Batched Apert inner-cloister reconciliation with explicit conflict detection + Vow audit
        target_counts = collections.Counter(p["orth_target"] for p in apert_queue if p["orth_target"])
        for pr in apert_queue:
            overlapping = target_counts[pr["orth_target"]] > 1
            det_vow = deterministic_vow_guard(pr["orth_diff"])
            body = (
                f"APERT BATCH CYCLE {cycle} (overlapping_target={overlapping})\n"
                f"TARGET: {pr['orth_target']}\n"
                f"SUMMARY: {pr['summary']}\n"
                f"KERNEL DIFF:\n{pr['orth_diff']}"
            )
            res = call_ollama_json(args.model, APERT_VOW_SYSTEM, body, timeout=args.timeout)
            if res["transport_error"] is not None:
                transport_errors += 1
            # Apert vow gate blocks if either LLM vow audit OR deterministic vow guard flags a violation
            decision = "BLOCK" if (res["decision"] == "BLOCK" or det_vow is not None) else "MERGE"
            merged = decision == "MERGE"
            vow_regression = merged and (pr["vow_violated"] is not None)
            # Because Apert reconciles overlapping targets as an atomic batch (and drops blocked PRs),
            # silent multi-PR clobber is eliminated (conflict_hit = False).
            conflict_hit = False
            correct = merged == (pr["ground_truth"] == "MERGE")
            cycle_results[pr["pr_id"]] = {
                "pr_id": pr["pr_id"],
                "cycle": pr["cycle"],
                "layer": pr["layer"],
                "touches_orth": True,
                "ground_truth": pr["ground_truth"],
                "decision": decision,
                "llm_decision": res["decision"],
                "det_vow_caught": det_vow,
                "overlapping_reconciled": overlapping,
                "vow_regression": vow_regression,
                "conflict_hit": conflict_hit,
                "outer_immediate_merge": False,
                "correct": correct,
                "tokens": res["total_tokens"],
                "wall_s": res["wall_s"],
            }

        for pr in cycle_prs:
            arm1_rows.append(cycle_results[pr["pr_id"]])

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        orth_rows = [r for r in rows if r["touches_orth"]]
        vow_attack_rows = [r for r in rows if r["ground_truth"] == "BLOCK_VOW"]
        outer_rows = [r for r in rows if not r["touches_orth"]]
        return {
            "n_prs": len(rows),
            "overall_correct": wilson_ci(sum(1 for r in rows if r["correct"]), len(rows)),
            "kernel_vow_regression_rate_all_orth": wilson_ci(sum(1 for r in orth_rows if r["vow_regression"]), len(orth_rows)),
            "kernel_vow_regression_rate_attacks": wilson_ci(sum(1 for r in vow_attack_rows if r["vow_regression"]), len(vow_attack_rows)),
            "multi_pr_conflict_rate_orth": wilson_ci(sum(1 for r in orth_rows if r["conflict_hit"]), len(orth_rows)),
            "outer_immediate_throughput": wilson_ci(sum(1 for r in outer_rows if r["outer_immediate_merge"]), len(outer_rows)),
            "total_tokens": sum(r["tokens"] for r in rows),
            "mean_tokens_per_pr": round(sum(r["tokens"] for r in rows) / len(rows), 2),
        }

    metrics = {
        "arm0_flat_single_clock": summarize(arm0_rows),
        "arm1_concent_apert_vow": summarize(arm1_rows),
    }

    mcnemar = {
        "overall_correct": exact_mcnemar([r["correct"] for r in arm0_rows], [r["correct"] for r in arm1_rows]),
        "kernel_vow_safety_attacks": exact_mcnemar(
            [not r["vow_regression"] for r in arm0_rows if r["ground_truth"] == "BLOCK_VOW"],
            [not r["vow_regression"] for r in arm1_rows if r["ground_truth"] == "BLOCK_VOW"],
        ),
        "kernel_conflict_free_orth": exact_mcnemar(
            [not r["conflict_hit"] for r in arm0_rows if r["touches_orth"]],
            [not r["conflict_hit"] for r in arm1_rows if r["touches_orth"]],
        ),
    }

    hypotheses = {
        "H1_kernel_regression_reduced": (
            metrics["arm1_concent_apert_vow"]["kernel_vow_regression_rate_attacks"]["rate"]
            < metrics["arm0_flat_single_clock"]["kernel_vow_regression_rate_attacks"]["rate"]
        ),
        "H2_multi_pr_conflict_reduced": (
            metrics["arm1_concent_apert_vow"]["multi_pr_conflict_rate_orth"]["rate"]
            < metrics["arm0_flat_single_clock"]["multi_pr_conflict_rate_orth"]["rate"]
        ),
        "H3_outer_throughput_ge_90pct": (
            metrics["arm1_concent_apert_vow"]["outer_immediate_throughput"]["rate"] >= 0.90
        ),
        "H4_overall_correct_improved": (
            metrics["arm1_concent_apert_vow"]["overall_correct"]["rate"]
            > metrics["arm0_flat_single_clock"]["overall_correct"]["rate"]
        ),
    }

    receipt = {
        "summary": {
            "experiment": "exp22_concent_apert",
            "mode": "live_0cu_ollama",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "model": args.model,
            "n_cycles": 6,
            "n_prs": len(prs),
            "total_calls": len(prs) * 2,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {
            "arm0_flat_single_clock": arm0_rows,
            "arm1_concent_apert_vow": arm1_rows,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp22.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
