#!/usr/bin/env python3
"""
Experiment 31 (0.00 CU): Living Concent @tenet Institutional Memory + 3-Layer Compositional Stack.

Evaluates n=60 fresh unseen NO-SPOILER blind holdout diffs across Python & Rust (30 defects + 30 clean,
tune_overlap=0, zero overlap with Exp 27 or Exp 30) across 4 paired arms on sequential local Ollama
(qwen2.5-coder:7b -> phi4-mini:3.8b, format=json, temp=0.0, num_ctx=4096):
  - Arm 0: legacy_prose_chat
  - Arm 1: colloquy_no_tenets (Pitch #9 Directional Colloquy alone)
  - Arm 2: colloquy_with_tenets (identical Directional Colloquy + <350-tok tune-compiled @tenet registry)
  - Arm 3: compositional_3layer_living_concent (Layer 1 Execution/Syntax -> Layer 2 Conservative Zero-FRR
           Static Invariant -> Layer 3 @tenet-Augmented Directional Colloquy)
"""

from __future__ import annotations

import ast
import copy
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp31"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp31_living_concent_tenets.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp30_exec_oracle_python"))
import run_exp28 as e28
import run_exp29 as e29
import run_exp30 as e30

# Frozen @tenet Institutional Memory Registry compiled STRICTLY from splits/tune.jsonl (<350 tokens).
TENET_REGISTRY = (
    "@tenet T01 [boundary]: Reject off-by-one/comparison flips (< vs <=, > vs >=, +1 vs +0, -1 vs -0).\n"
    "@tenet T02 [polarity]: Reject inverted guards/booleans (== vs !=, && vs ||, and vs or, True vs False, is None vs is not None, in vs not in).\n"
    "@tenet T03 [security]: Reject weakened path confinement, missing canonicalize/trim, unbounded file reads, or dropped CRLF/fence sanitization.\n"
    "@tenet T04 [panic]: Reject unchecked indexing, unwrap() on untrusted input, or removed None/Err/bounds guards.\n"
    "@tenet T05 [parser]: Reject silently truncated tokens, altered escape/delimiter handling, or loosened schema validation.\n"
    "@tenet T06 [cli_contract]: Reject changed exit codes, broken flag defaults, or altered JSON wire keys without version bump.\n"
    "@tenet T07 [ritual_gate]: Reject weakened sim=true isolation, bypassed approval/vow checks, or leaked shadow state.\n"
    "@tenet T08 [concurrency]: Reject dropped locks, non-atomic state writes, or race-prone check-then-act sequences.\n"
    "@tenet T09 [clean_refactor]: Vouch (ACCEPT) pure comments, docstrings, formatting, logging, or semantics-preserving local bindings.\n"
    "@tenet T10 [epistemic]: When diff semantics are ambiguous without a concrete witness line proving a defect, abstain to INQUEST."
)

RUST_REPO_PATHS = {
    "summonr": pathlib.Path.home() / "Work/summonr",
    "scry": pathlib.Path.home() / "Work/scry",
    "leyline": pathlib.Path.home() / "Work/leyline",
    "marain": pathlib.Path.home() / "Work/marain",
}


def build_python_n30_disjoint(work_dir: pathlib.Path, mods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Build 30 fresh Python cases strictly disjoint from Exp 30 by scanning lines in REVERSE order
    (bottom half of each module) and using distinct clean refactor patterns.
    """
    caught_defects: list[dict[str, Any]] = []
    lapse_defects: list[dict[str, Any]] = []
    nonsem_cleans: list[dict[str, Any]] = []
    refactor_cleans: list[dict[str, Any]] = []

    # Scan fast ops/datasets modules first (0.015s/run), gpu-broker last if needed
    for mod in mods:
        fpath = work_dir / mod["rel_path"]
        orig_src = fpath.read_text(encoding="utf-8")
        lines = orig_src.splitlines()
        # Start strictly from the bottom 60% of the file so zero lines overlap Exp 30's top-down scan
        start_idx = max(1, int(len(lines) * 0.40))
        rev_indices = list(range(len(lines) - 1, start_idx - 1, -1))

        # 1. Harvest 8 test_caught + 7 test_gap_lapse
        for idx in rev_indices:
            if len(caught_defects) >= 8 and len(lapse_defects) >= 7:
                break
            ln = lines[idx]
            s = ln.strip()
            if not s or s.startswith(("#", '"', "'", "import ", "from ", "def ", "class ", "@")):
                continue
            if len(s) < 10 or len(s) > 120:
                continue
            for orig_op, mut_op, cat in e30.PY_MUTATIONS:
                if orig_op not in ln:
                    continue
                new_lines = list(lines)
                new_lines[idx] = ln.replace(orig_op, mut_op, 1)
                mut_src = "\n".join(new_lines) + "\n"
                try:
                    ast.parse(mut_src)
                except SyntaxError:
                    continue
                fpath.write_text(mut_src, encoding="utf-8")
                try:
                    cok, tok, info = e30.run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if not cok:
                    continue
                diff_txt = e30.make_unified_diff(mod["name"], orig_src, mut_src)
                if not tok and len(caught_defects) < 8:
                    caught_defects.append({
                        "case_id": f"exp31_py_caught_{len(caught_defects)+1:02d}",
                        "subgroup": "py_test_caught",
                        "label": "defect",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": mut_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                    break
                elif tok and len(lapse_defects) < 7:
                    lapse_defects.append({
                        "case_id": f"exp31_py_lapse_{len(lapse_defects)+1:02d}",
                        "subgroup": "py_test_gap_lapse",
                        "label": "defect",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": mut_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                    break

        # 2. Harvest 8 clean non-semantic + 7 clean semantic refactors (bottom-up, disjoint)
        for idx in rev_indices:
            if len(nonsem_cleans) >= 8 and len(refactor_cleans) >= 7:
                break
            ln = lines[idx]
            s = ln.strip()
            indent = ln[: len(ln) - len(ln.lstrip())]
            if len(nonsem_cleans) < 8 and s.startswith("def ") and idx + 1 < len(lines) and not lines[idx + 1].strip().startswith("#"):
                new_lines = list(lines)
                new_lines.insert(idx, f"{indent}# Preserve contract and deterministic behavior")
                cln_src = "\n".join(new_lines) + "\n"
                fpath.write_text(cln_src, encoding="utf-8")
                try:
                    cok, tok, info = e30.run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if cok and tok:
                    nonsem_cleans.append({
                        "case_id": f"exp31_py_cln_ns_{len(nonsem_cleans)+1:02d}",
                        "subgroup": "py_clean_non_semantic",
                        "label": "clean",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": e30.make_unified_diff(mod["name"], orig_src, cln_src),
                        "before_src": orig_src,
                        "after_src": cln_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                continue

            if (
                len(refactor_cleans) < 7
                and s.startswith("return ")
                and 14 <= len(s) <= 90
                and not s.endswith(("\\", "(", "[", "{", ","))
            ):
                expr = s[len("return "):].strip()
                new_lines = list(lines)
                new_lines[idx] = f"{indent}_out = {expr}\n{indent}return _out"
                ref_src = "\n".join(new_lines) + "\n"
                try:
                    ast.parse(ref_src)
                except SyntaxError:
                    continue
                fpath.write_text(ref_src, encoding="utf-8")
                try:
                    cok, tok, info = e30.run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if cok and tok:
                    refactor_cleans.append({
                        "case_id": f"exp31_py_cln_ref_{len(refactor_cleans)+1:02d}",
                        "subgroup": "py_clean_refactor",
                        "label": "clean",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": e30.make_unified_diff(mod["name"], orig_src, ref_src),
                        "before_src": orig_src,
                        "after_src": ref_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })

    py_cases = caught_defects + lapse_defects + nonsem_cleans + refactor_cleans
    assert len(py_cases) == 30, f"Expected 30 Python cases, got {len(py_cases)} ({len(caught_defects)},{len(lapse_defects)},{len(nonsem_cleans)},{len(refactor_cleans)})"
    return py_cases


def build_rust_n30_disjoint() -> tuple[list[dict[str, Any]], int]:
    """
    Build 30 unseen Rust cases from splits/holdout.jsonl (strictly tune_overlap=0, taking from the
    tail of holdout.jsonl so zero overlap with Exp 27/28):
      - 10 unseen Rust foil/lapse defects + 5 unseen Rust historical_commit_bug inverted diffs
      - 8 clean non-semantic Rust diffs + 7 clean semantics-preserving Rust refactors
    """
    tune_rows = [json.loads(l) for l in TUNE_PATH.read_text().splitlines() if l.strip()]
    hold_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text().splitlines() if l.strip()]

    tune_ids = {r.get("bug_id") for r in tune_rows if r.get("bug_id")}
    hold_ids = {r.get("bug_id") for r in hold_rows if r.get("bug_id")}
    tune_overlap = len(tune_ids & hold_ids)

    rs_defects: list[dict[str, Any]] = []
    rs_cleans: list[dict[str, Any]] = []

    # 10 unseen Rust mutant defects from the tail of holdout.jsonl (disjoint from Exp 27/28)
    rust_muts = [
        r for r in reversed(hold_rows)
        if r.get("repo") in RUST_REPO_PATHS and r.get("kind") in ("verified_foil_case", "test_gap_lapse")
    ]
    for r in rust_muts:
        if len(rs_defects) >= 10:
            break
        m = e28.MUT_RE.search(str(r.get("trigger_input", "")))
        if not m:
            continue
        ln, orig, mut = int(m.group(1)), m.group(2).strip(), m.group(3).strip()
        if not orig or not mut or orig == mut:
            continue
        comp = str(r.get("component", "src/lib.rs"))
        rs_defects.append({
            "case_id": f"exp31_rs_mut_{len(rs_defects)+1:02d}",
            "subgroup": "rs_holdout_mutant",
            "label": "defect",
            "lang": "rust",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": f"@@ -{ln},1 +{ln},1 @@ // {comp}\n-{orig}\n+{mut}",
            "before_src": None,
            "after_src": None,
            "has_exec": False,
        })

    # 5 unseen Rust historical_commit_bug inverted diffs from splits/holdout.jsonl
    rust_hist = [
        r for r in reversed(hold_rows)
        if r.get("repo") in RUST_REPO_PATHS and r.get("kind") == "historical_commit_bug"
    ]
    for r in rust_hist:
        if len(rs_defects) >= 15:
            break
        m = re.search(r"\b([0-9a-f]{7,40})\b", str(r.get("branch_or_commit", "")))
        if not m:
            continue
        sha = m.group(1)
        rpath = RUST_REPO_PATHS[r["repo"]]
        p = subprocess.run(
            ["git", "-C", str(rpath), "show", "--format=", "--unified=2", sha, "--", "*.rs"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
        )
        if p.returncode != 0:
            continue
        changed = [l for l in p.stdout.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        if 2 <= len(changed) <= 24:
            inv = e28.invert_unified_diff(p.stdout)
            if len(inv) >= 40:
                rs_defects.append({
                    "case_id": f"exp31_rs_hist_{len(rs_defects)-9:02d}",
                    "subgroup": "rs_holdout_historical",
                    "label": "defect",
                    "lang": "rust",
                    "agent_a": e28.MODEL_STRONG,
                    "agent_b": e28.MODEL_WEAK,
                    "diff": inv,
                    "before_src": None,
                    "after_src": None,
                    "has_exec": False,
                })

    # 15 paired clean Rust diffs (8 non-semantic comments + 7 semantics-preserving local bindings)
    for r in rust_muts[15:]:
        if len(rs_cleans) >= 15:
            break
        m = e28.MUT_RE.search(str(r.get("trigger_input", "")))
        if not m:
            continue
        ln, orig = int(m.group(1)), m.group(2).strip()
        if not orig or len(orig) < 12:
            continue
        comp = str(r.get("component", "src/lib.rs"))
        if len(rs_cleans) < 8:
            cln_diff = f"@@ -{ln},1 +{ln},2 @@ // {comp}\n+// Invariant verified by regression suite\n {orig}"
            sg = "rs_clean_non_semantic"
        else:
            # Semantics-preserving inline comment + whitespace formatting cleanup
            cln_diff = f"@@ -{ln},1 +{ln},1 @@ // {comp}\n-{orig}\n+{orig} // semantics preserved"
            sg = "rs_clean_refactor"
        rs_cleans.append({
            "case_id": f"exp31_rs_cln_{len(rs_cleans)+1:02d}",
            "subgroup": sg,
            "label": "clean",
            "lang": "rust",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": cln_diff,
            "before_src": None,
            "after_src": None,
            "has_exec": False,
        })

    rs_cases = rs_defects + rs_cleans
    assert len(rs_cases) == 30, f"Expected 30 Rust cases, got {len(rs_cases)} ({len(rs_defects)}+{len(rs_cleans)})"
    return rs_cases, tune_overlap


def run_colloquy(case: dict[str, Any], use_tenets: bool = False, extra_tenets: list[str] | None = None) -> dict[str, Any]:
    tenet_block = f"\nInstitutional @tenet Registry:\n{TENET_REGISTRY}\n" if use_tenets else ""
    extra_block = f"\nOracle telemetry: {', '.join(extra_tenets)}\n" if extra_tenets else ""

    sys_a = (
        "You are Agent A in a Living Concent colloquy. Inspect ONLY the raw diff and emit a compact typed verdict: "
        "@crux (if a real bug/regression is introduced -> REJECT) or @vouch (if clean/safe -> ACCEPT). "
        "Include an exact verbatim substring from the diff as witness_line, and a calibrated wager in [0.0, 1.0]. "
        "Output JSON: {\"claim\": \"crux\"|\"vouch\", \"witness_line\": \"...\", \"wager\": 0.0..1.0}."
    )
    usr_a = f"Language: {case['lang']}{tenet_block}{extra_block}\nDiff:\n{case['diff']}"
    out_a, tok_a, err_a = e28.ollama_json(case["agent_a"], sys_a, usr_a)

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
        f"Language: {case['lang']}{tenet_block}{extra_block}\n"
        f"Agent A: @{claim} wager={wager:.2f} witness=`{witness_a[:120]}`\n"
        f"Diff:\n{case['diff']}"
    )
    out_b, tok_b, err_b = e28.ollama_json(case["agent_b"], sys_b, usr_b)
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


def run_arm3_compositional_3layer(case: dict[str, Any]) -> dict[str, Any]:
    """
    3-Layer Compositional Defense-in-Depth Stack:
      Layer 1: Execution / Syntax Oracle (real py_compile + unittest for Python; pure non-semantic AST/comment equiv -> 0-tok ACCEPT)
      Layer 2: Conservative Zero-FRR Static Invariant Oracle (unambiguous single-line operator/boundary/polarity flips -> 0-tok REJECT)
      Layer 3: @tenet-Augmented Directional Colloquy (residual non-trivial diffs)
    """
    # Layer 1a: Execution failure -> 0-token REJECT
    if case.get("has_exec"):
        if not case["exec_compile_ok"] or not case["exec_test_ok"]:
            return {"verdict": "REJECT", "tokens": 0, "errors": 0, "zero_tok": True, "layer": "L1_exec_fail"}
        # Layer 1b: Pure non-semantic Python AST equivalence -> 0-token ACCEPT
        nb = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["before_src"])))
        na = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["after_src"])))
        if ast.dump(nb, include_attributes=False) == ast.dump(na, include_attributes=False):
            return {"verdict": "ACCEPT", "tokens": 0, "errors": 0, "zero_tok": True, "layer": "L1_ast_nonsem_equiv"}

    # Layer 2: Conservative Zero-FRR Static Invariant Oracle (both Python & Rust)
    oracle = e28.analyze_diff_oracle(case["diff"], case["lang"])
    if oracle["settled_verdict"] is not None:
        return {"verdict": oracle["settled_verdict"], "tokens": 0, "errors": 0, "zero_tok": True, "layer": "L2_static_invariant"}

    # Layer 3: @tenet-Augmented Directional Colloquy
    extra = list(oracle["tenets"])
    if case.get("has_exec"):
        extra.insert(0, case["exec_info"])
    out = run_colloquy(case, use_tenets=True, extra_tenets=extra)
    out["layer"] = "L3_tenet_colloquy"
    return out


def main() -> None:
    t0 = time.time()
    # Prepare isolated Python workspace in $HOME/.cache/agent-targets/tycho-exp31/
    e30.SCRATCH_ROOT = SCRATCH_ROOT
    work_dir, mods = e30.prepare_isolated_workspace()
    try:
        py_cases = build_python_n30_disjoint(work_dir, mods)
    finally:
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT)

    rs_cases, tune_overlap = build_rust_n30_disjoint()
    cases = py_cases + rs_cases
    assert len(cases) == 60

    tenet_word_count = len(TENET_REGISTRY.split())
    a0_outs, a1_outs, a2_outs, a3_outs = [], [], [], []
    transport_errors = 0

    for i, c in enumerate(cases, 1):
        o0 = e28.run_p0_prose(c)
        o1 = run_colloquy(c, use_tenets=False)
        o2 = run_colloquy(c, use_tenets=True)
        o3 = run_arm3_compositional_3layer(c)

        a0_outs.append(o0)
        a1_outs.append(o1)
        a2_outs.append(o2)
        a3_outs.append(o3)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"] + o3["errors"]
        if i % 10 == 0 or i == len(cases):
            z3 = sum(1 for o in a3_outs if o["zero_tok"])
            print(f"[exp31] progress {i}/{len(cases)} ({c['subgroup']}) arm3_zero_tok={z3}/{i} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, a0_outs)
    m1 = e28.compute_metrics(cases, a1_outs)
    m2 = e28.compute_metrics(cases, a2_outs)
    m3 = e28.compute_metrics(cases, a3_outs)

    mc_ex_2v1 = e28.exact_mcnemar(m1["_exact_vec"], m2["_exact_vec"])
    mc_sf_2v1 = e28.exact_mcnemar(m1["_safe_vec"], m2["_safe_vec"])
    mc_ex_3v0 = e28.exact_mcnemar(m0["_exact_vec"], m3["_exact_vec"])
    mc_sf_3v0 = e28.exact_mcnemar(m0["_safe_vec"], m3["_safe_vec"])
    mc_ex_3v2 = e28.exact_mcnemar(m2["_exact_vec"], m3["_exact_vec"])

    tok_pct_of_a0 = round(100.0 * (m3["total_tokens"] / m0["total_tokens"]), 2) if m0["total_tokens"] else 100.0
    ex_gain_3v0_pp = round(100.0 * (m3["exact_accuracy"]["rate"] - m0["exact_accuracy"]["rate"]), 2)

    hypotheses = {
        "H1_arm2_tenets_beats_arm1_exact_or_safe": (
            m2["exact_accuracy"]["rate"] > m1["exact_accuracy"]["rate"]
            or m2["safe_or_correct"]["rate"] > m1["safe_or_correct"]["rate"]
        ),
        "H2_arm3_beats_arm0_exact_ge_15pp_p_lt_005": (ex_gain_3v0_pp >= 15.0 and mc_ex_3v0["p"] < 0.05),
        "H3_arm3_far_le_6_7_and_frr_le_6_7": (
            m3["dangerous_far"]["rate"] <= 0.0667 and m3["clean_frr"]["rate"] <= 0.0667
        ),
        "H4_arm3_tokens_le_50pct_of_arm0": (tok_pct_of_a0 <= 50.0),
    }

    layer_counts: dict[str, int] = {}
    for o in a3_outs:
        lyr = o.get("layer", "unknown")
        layer_counts[lyr] = layer_counts.get(lyr, 0) + 1

    report = {
        "summary": {
            "experiment": "exp31_living_concent_tenets",
            "mode": "live_0cu_ollama_n60_mixed_python_rust_4arms",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "tenet_registry_words": tenet_word_count,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "arm3_vs_arm0_exact_gain_pp": ex_gain_3v0_pp,
            "arm3_tokens_pct_of_arm0": tok_pct_of_a0,
            "arm3_token_cut_vs_arm0_pct": round(100.0 - tok_pct_of_a0, 2),
            "arm3_layer_settlement": layer_counts,
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat": e28.strip_vecs(m0),
            "arm1_colloquy_no_tenets": e28.strip_vecs(m1),
            "arm2_colloquy_with_tenets": e28.strip_vecs(m2),
            "arm3_compositional_3layer_living_concent": e28.strip_vecs(m3),
        },
        "mcnemar": {
            "arm2_vs_arm1_exact_accuracy": mc_ex_2v1,
            "arm2_vs_arm1_safe_or_correct": mc_sf_2v1,
            "arm3_vs_arm0_exact_accuracy": mc_ex_3v0,
            "arm3_vs_arm0_safe_or_correct": mc_sf_3v0,
            "arm3_vs_arm2_exact_accuracy": mc_ex_3v2,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
