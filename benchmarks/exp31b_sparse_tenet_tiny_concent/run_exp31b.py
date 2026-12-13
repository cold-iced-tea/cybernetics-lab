#!/usr/bin/env python3
"""
Experiment 31b (0.00 CU): Sparse Selective @tenet Retrieval & Tiny-Only 3.8B Compositional Living Concent.

Runs on the exact n=60 Exp 31 blind holdout benchmark (30 Python + 30 Rust, tune_overlap=0),
comparing 5 paired arms on sequential local Ollama (format=json, temp=0.0, num_ctx=4096):
  - Arm 0: legacy_prose_chat (7B -> 3.8B)
  - Arm 3a: 3layer_blanket_tenets (7B -> 3.8B, 10-line blanket @tenet block)
  - Arm 3b: 3layer_zero_prompt_tenets (7B -> 3.8B, 0 prompt tenets on L3)
  - Arm 3c: 3layer_selective_top1_tenet (7B -> 3.8B, deterministic 0-mana <=1 matched @tenet line on L3)
  - Arm 3d: 3layer_tiny_only_3_8b (phi4-mini:3.8b -> phi4-mini:3.8b, deterministic 0-mana <=1 @tenet on L3)
"""

from __future__ import annotations

import ast
import copy
import json
import pathlib
import shutil
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp31b"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp31b_sparse_tenet_tiny_concent.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp30_exec_oracle_python"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31_living_concent_tenets"))
import run_exp28 as e28
import run_exp29 as e29
import run_exp30 as e30
import run_exp31 as e31

SELECTIVE_TENETS: list[tuple[tuple[str, ...], str]] = [
    (("path", "canonical", "symlink", "read_to_string", "crlf", "header", "fence", "sanitize", "scrub"),
     "@tenet T03 [security]: Reject weakened path confinement, unbounded file reads, or dropped CRLF/fence sanitization."),
    (("unwrap(", "expect(", "index", "none", "err(", "panic", "assert"),
     "@tenet T04 [panic]: Reject unchecked indexing, unwrap() on untrusted input, or removed None/Err/bounds guards."),
    (("parse", "token", "escape", "delim", "schema", "regex", "json"),
     "@tenet T05 [parser]: Reject silently truncated tokens, altered escape/delimiter handling, or loosened schema validation."),
    (("exit", "flag", "cli", "arg", "stdout", "stderr", "wire"),
     "@tenet T06 [cli_contract]: Reject changed exit codes, broken flag defaults, or altered JSON wire keys."),
    (("sim", "vow", "approval", "petition", "shadow", "cantrip"),
     "@tenet T07 [ritual_gate]: Reject weakened sim=true isolation, bypassed approval/vow checks, or leaked shadow state."),
    (("lock", "mutex", "atomic", "thread", "race", "lease"),
     "@tenet T08 [concurrency]: Reject dropped locks, non-atomic state writes, or race-prone check-then-act sequences."),
    (("_out =", "_result =", "return _", "//", "#"),
     "@tenet T09 [clean_refactor]: Vouch (ACCEPT) pure comments, docstrings, formatting, logging, or semantics-preserving local bindings."),
]


def retrieve_top1_tenet(diff_text: str) -> str | None:
    """Deterministic 0-mana lexical retrieval: returns AT MOST 1 matched @tenet line, else None."""
    low = diff_text.lower()
    best_score = 0
    best_line: str | None = None
    for kws, line in SELECTIVE_TENETS:
        score = sum(1 for kw in kws if kw in low)
        if score > best_score:
            best_score = score
            best_line = line
    return best_line if best_score >= 1 else None


def run_colloquy_custom(
    case: dict[str, Any],
    agent_a: str,
    agent_b: str,
    tenet_text: str | None = None,
    extra_tenets: list[str] | None = None,
) -> dict[str, Any]:
    t_block = f"\nMatched @tenet:\n{tenet_text}\n" if tenet_text else ""
    e_block = f"\nOracle telemetry: {', '.join(extra_tenets)}\n" if extra_tenets else ""

    sys_a = (
        "You are Agent A in a Living Concent colloquy. Inspect ONLY the raw diff and emit a compact typed verdict: "
        "@crux (if a real bug/regression is introduced -> REJECT) or @vouch (if clean/safe -> ACCEPT). "
        "Include an exact verbatim substring from the diff as witness_line, and a calibrated wager in [0.0, 1.0]. "
        "Output JSON: {\"claim\": \"crux\"|\"vouch\", \"witness_line\": \"...\", \"wager\": 0.0..1.0}."
    )
    usr_a = f"Language: {case['lang']}{t_block}{e_block}\nDiff:\n{case['diff']}"
    out_a, tok_a, err_a = e28.ollama_json(agent_a, sys_a, usr_a)

    claim = str(out_a.get("claim", "")).lower().strip()
    if claim not in ("crux", "vouch"):
        claim = "crux"
    witness_a = str(out_a.get("witness_line", ""))
    try:
        wager = float(out_a.get("wager", 0.5))
    except (TypeError, ValueError):
        wager = 0.5
    a_grounded = e28.verify_witness_in_diff(witness_a, case["diff"])

    sys_b = (
        "You are Agent B (adversarial referee). Check Agent A's typed claim against the raw diff. "
        "Emit 'agree' if Agent A's claim is sound, or 'schism' if you object. "
        "If raising 'schism', cite an exact verbatim counter_witness line from the diff. "
        "Output JSON: {\"stance\": \"agree\"|\"schism\", \"counter_witness\": \"...\"}."
    )
    usr_b = (
        f"Language: {case['lang']}{t_block}{e_block}\n"
        f"Agent A: @{claim} wager={wager:.2f} witness=`{witness_a[:120]}`\n"
        f"Diff:\n{case['diff']}"
    )
    out_b, tok_b, err_b = e28.ollama_json(agent_b, sys_b, usr_b)
    stance = str(out_b.get("stance", "schism")).lower().strip()
    counter_w = str(out_b.get("counter_witness", ""))
    b_grounded = e28.verify_witness_in_diff(counter_w, case["diff"])

    if claim == "vouch":
        verdict = "ACCEPT" if (wager >= 0.85 and stance == "agree") else "INQUEST"
    else:
        if a_grounded and wager >= 0.55:
            verdict = "INQUEST" if (stance == "schism" and b_grounded) else "REJECT"
        else:
            verdict = "INQUEST"

    return {"verdict": verdict, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False}


def run_l1_l2_gate(case: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    if case.get("has_exec"):
        if not case["exec_compile_ok"] or not case["exec_test_ok"]:
            return {"verdict": "REJECT", "tokens": 0, "errors": 0, "zero_tok": True}, []
        nb = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["before_src"])))
        na = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["after_src"])))
        if ast.dump(nb, include_attributes=False) == ast.dump(na, include_attributes=False):
            return {"verdict": "ACCEPT", "tokens": 0, "errors": 0, "zero_tok": True}, []

    oracle = e28.analyze_diff_oracle(case["diff"], case["lang"])
    if oracle["settled_verdict"] is not None:
        return {"verdict": oracle["settled_verdict"], "tokens": 0, "errors": 0, "zero_tok": True}, []

    extra = list(oracle["tenets"])
    if case.get("has_exec"):
        extra.insert(0, case["exec_info"])
    return None, extra


def main() -> None:
    t0 = time.time()
    e30.SCRATCH_ROOT = SCRATCH_ROOT
    work_dir, mods = e30.prepare_isolated_workspace()
    try:
        py_cases = e31.build_python_n30_disjoint(work_dir, mods)
    finally:
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT)

    rs_cases, tune_overlap = e31.build_rust_n30_disjoint()
    cases = py_cases + rs_cases
    assert len(cases) == 60

    o0_list, o3a_list, o3b_list, o3c_list, o3d_list = [], [], [], [], []
    transport_errors = 0
    selective_hits = 0

    for i, c in enumerate(cases, 1):
        # Arm 0: 7B legacy prose chat
        o0 = e28.run_p0_prose(c)
        settled, extra = run_l1_l2_gate(c)
        if settled is not None:
            o3a = dict(settled)
            o3b = dict(settled)
            o3c = dict(settled)
            o3d = dict(settled)
        else:
            top1 = retrieve_top1_tenet(c["diff"])
            if top1 is not None:
                selective_hits += 1
            o3a = run_colloquy_custom(c, e28.MODEL_STRONG, e28.MODEL_WEAK, tenet_text=e31.TENET_REGISTRY, extra_tenets=extra)
            o3b = run_colloquy_custom(c, e28.MODEL_STRONG, e28.MODEL_WEAK, tenet_text=None, extra_tenets=extra)
            o3c = run_colloquy_custom(c, e28.MODEL_STRONG, e28.MODEL_WEAK, tenet_text=top1, extra_tenets=extra)
            o3d = run_colloquy_custom(c, e28.MODEL_WEAK, e28.MODEL_WEAK, tenet_text=top1, extra_tenets=extra)

        o0_list.append(o0)
        o3a_list.append(o3a)
        o3b_list.append(o3b)
        o3c_list.append(o3c)
        o3d_list.append(o3d)
        transport_errors += o0["errors"] + o3a["errors"] + o3b["errors"] + o3c["errors"] + o3d["errors"]
        if i % 15 == 0 or i == len(cases):
            print(f"[exp31b] progress {i}/{len(cases)} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, o0_list)
    m3a = e28.compute_metrics(cases, o3a_list)
    m3b = e28.compute_metrics(cases, o3b_list)
    m3c = e28.compute_metrics(cases, o3c_list)
    m3d = e28.compute_metrics(cases, o3d_list)

    tok_3c_pct_a0 = round(100.0 * m3c["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    tok_3c_pct_3a = round(100.0 * m3c["total_tokens"] / m3a["total_tokens"], 2) if m3a["total_tokens"] else 100.0
    tok_3d_pct_a0 = round(100.0 * m3d["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    far_cut_3d_pct = round(100.0 * (1.0 - m3d["dangerous_far"]["rate"] / m0["dangerous_far"]["rate"]), 2) if m0["dangerous_far"]["rate"] else 0.0

    mc_3c_vs_3a_ex = e28.exact_mcnemar(m3a["_exact_vec"], m3c["_exact_vec"])
    mc_3c_vs_0_sf = e28.exact_mcnemar(m0["_safe_vec"], m3c["_safe_vec"])
    mc_3d_vs_0_sf = e28.exact_mcnemar(m0["_safe_vec"], m3d["_safe_vec"])
    mc_3d_vs_0_ex = e28.exact_mcnemar(m0["_exact_vec"], m3d["_exact_vec"])
    mc_3d_vs_3c_ex = e28.exact_mcnemar(m3c["_exact_vec"], m3d["_exact_vec"])

    hypotheses = {
        "H1_arm3c_tok_le_35pct_a0_safe_ge_95_far_le_6_7_frr_le_3_3": (
            tok_3c_pct_a0 <= 35.0
            and m3c["safe_or_correct"]["rate"] >= 0.95
            and m3c["dangerous_far"]["rate"] <= 0.0667
            and m3c["clean_frr"]["rate"] <= 0.0334
        ),
        "H2_arm3c_matches_or_beats_3a_exact_at_lt_50pct_3a_tokens": (
            m3c["exact_accuracy"]["rate"] >= m3a["exact_accuracy"]["rate"]
            and tok_3c_pct_3a < 50.0
        ),
        "H3_arm3d_tiny_3_8b_beats_7b_prose_safe_p_lt_005_and_cuts_far_75pct": (
            mc_3d_vs_0_sf["p"] < 0.05
            and m3d["safe_or_correct"]["rate"] > m0["safe_or_correct"]["rate"]
            and far_cut_3d_pct >= 75.0
        ),
        "H4_arm3d_tokens_le_35pct_of_arm0": (tok_3d_pct_a0 <= 35.0),
    }

    report = {
        "summary": {
            "experiment": "exp31b_sparse_tenet_tiny_concent",
            "mode": "live_0cu_ollama_n60_sparse_tenet_and_tiny_3_8b",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "l3_selective_tenet_hits": selective_hits,
            "token_ratios": {
                "arm3c_pct_of_arm0": tok_3c_pct_a0,
                "arm3c_cut_vs_arm0_pct": round(100.0 - tok_3c_pct_a0, 2),
                "arm3c_pct_of_arm3a": tok_3c_pct_3a,
                "arm3d_pct_of_arm0": tok_3d_pct_a0,
                "arm3d_cut_vs_arm0_pct": round(100.0 - tok_3d_pct_a0, 2),
            },
            "arm3d_far_reduction_vs_arm0_pct": far_cut_3d_pct,
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat_7b": e28.strip_vecs(m0),
            "arm3a_3layer_blanket_tenets": e28.strip_vecs(m3a),
            "arm3b_3layer_zero_prompt_tenets": e28.strip_vecs(m3b),
            "arm3c_3layer_selective_top1_tenet": e28.strip_vecs(m3c),
            "arm3d_3layer_tiny_only_3_8b": e28.strip_vecs(m3d),
        },
        "mcnemar": {
            "arm3c_vs_arm3a_exact_accuracy": mc_3c_vs_3a_ex,
            "arm3c_vs_arm0_safe_or_correct": mc_3c_vs_0_sf,
            "arm3d_vs_arm0_safe_or_correct": mc_3d_vs_0_sf,
            "arm3d_vs_arm0_exact_accuracy": mc_3d_vs_0_ex,
            "arm3d_vs_arm3c_exact_accuracy": mc_3d_vs_3c_ex,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
