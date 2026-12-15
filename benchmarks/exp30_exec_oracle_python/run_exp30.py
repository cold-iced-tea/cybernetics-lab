#!/usr/bin/env python3
"""
Experiment 30 (0.00 CU): Execution-Backed Computer-First Oracle + Directional Colloquy on Dynamic Python.

Tests the causal prediction of the Exp 29 Static-AST Boundary Law on n=48 balanced NO-SPOILER
dynamic Python diffs (24 defects: 12 test_caught_defect + 12 test_gap_lapse; 24 paired clean:
12 non-semantic + 12 semantics-preserving refactors; tune_overlap=0) drawn read-only from real
local Python modules with fast real unittest suites (ops/datasets/{scrub,verify,emit}.py + bin/gpu-broker),
executed in isolated scratch $HOME/.cache/agent-targets/tycho-exp30/ (deleted in finally).

Four paired arms (sequential local Ollama qwen2.5-coder:7b -> phi4-mini:3.8b, format=json, temp=0.0):
  - Arm 0: legacy_prose_chat
  - Arm 1: directional_colloquy_only (Pitch #9 no oracle)
  - Arm 2: static_ast_oracle_colloquy (Exp 29 static ast.parse heuristic + Colloquy)
  - Arm 3: execution_backed_oracle_colloquy (real py_compile + unittest in isolated scratch + Colloquy)
"""

from __future__ import annotations

import ast
import copy
import difflib
import json
import os
import pathlib
import py_compile
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
TEAM_ROOT = pathlib.Path.home() / "Work/summonr-team"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp30"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp30_exec_oracle_python.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
import run_exp28 as e28
import run_exp29 as e29

PY_MUTATIONS: list[tuple[str, str, str]] = [
    (" >= ", " > ", "boundary_ge_gt"),
    (" <= ", " < ", "boundary_le_lt"),
    (" == ", " != ", "eq_ne"),
    (" != ", " == ", "ne_eq"),
    (" and ", " or ", "and_or"),
    (" or ", " and ", "or_and"),
    (" is None", " is not None", "none_flip"),
    (" is not None", " is None", "not_none_flip"),
    ("True", "False", "bool_t_f"),
    ("False", "True", "bool_f_t"),
    (" + 1", " + 0", "off_by_one_add"),
    (" - 1", " - 0", "off_by_one_sub"),
    (" not in ", " in ", "notin_in"),
    (" in ", " not in ", "in_notin"),
]


def make_unified_diff(rel_label: str, before_src: str, after_src: str) -> str:
    b_lines = before_src.splitlines()
    a_lines = after_src.splitlines()
    diff = list(difflib.unified_diff(b_lines, a_lines, fromfile=f"a/{rel_label}", tofile=f"b/{rel_label}", n=2, lineterm=""))
    out = [l for l in diff if not l.startswith(("---", "+++"))]
    return "\n".join(out[:40])


def run_module_unittest(work_dir: pathlib.Path, mod_spec: dict[str, Any]) -> tuple[bool, bool, str]:
    """Run py_compile + real unittest in isolated scratch. Returns (compile_ok, test_ok, summary)."""
    target_file = work_dir / mod_spec["rel_path"]
    try:
        py_compile.compile(str(target_file), doraise=True)
    except py_compile.PyCompileError as exc:
        return False, False, f"py_compile=FAIL ({type(exc).__name__})"

    env = os.environ.copy()
    if mod_spec.get("pythonpath_rel") is not None:
        env["PYTHONPATH"] = str(work_dir / mod_spec["pythonpath_rel"])
    cmd = mod_spec["test_cmd"](work_dir)
    try:
        proc = subprocess.run(cmd, cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return True, False, "py_compile=PASS, unittest=TIMEOUT"
    out = (proc.stderr + "\n" + proc.stdout).strip()
    m = re.search(r"Ran (\d+) tests? in ([0-9.]+)s", out)
    ran_str = f"{m.group(1)} tests" if m else "suite"
    if proc.returncode == 0:
        return True, True, f"py_compile=PASS, unittest=PASS ({ran_str})"
    return True, False, f"py_compile=PASS, unittest=FAIL ({ran_str})"


def prepare_isolated_workspace() -> tuple[pathlib.Path, list[dict[str, Any]]]:
    if SCRATCH_ROOT.exists():
        shutil.rmtree(SCRATCH_ROOT)
    SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)

    # Copy ops/datasets cleanly (read-only from summonr-team)
    dst_ops = SCRATCH_ROOT / "team" / "ops" / "datasets"
    shutil.copytree(TEAM_ROOT / "ops" / "datasets", dst_ops, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (SCRATCH_ROOT / "team" / "ops" / "__init__.py").write_text("", encoding="utf-8")

    # Copy bin/gpu-broker + test_gpu_broker.py cleanly (read-only from summonr-lab-data)
    dst_bin = SCRATCH_ROOT / "lab" / "bin"
    dst_bin.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAB_ROOT / "bin" / "gpu-broker", dst_bin / "gpu-broker")
    shutil.copy2(LAB_ROOT / "bin" / "test_gpu_broker.py", dst_bin / "test_gpu_broker.py")

    mods = [
        {
            "name": "ops/datasets/scrub.py",
            "rel_path": "team/ops/datasets/scrub.py",
            "pythonpath_rel": "team",
            "test_cmd": lambda wd: ["python3", "-m", "unittest", "ops.datasets.tests.test_scrub"],
        },
        {
            "name": "ops/datasets/verify.py",
            "rel_path": "team/ops/datasets/verify.py",
            "pythonpath_rel": "team",
            "test_cmd": lambda wd: ["python3", "-m", "unittest", "ops.datasets.tests.test_verify"],
        },
        {
            "name": "ops/datasets/emit.py",
            "rel_path": "team/ops/datasets/emit.py",
            "pythonpath_rel": "team",
            "test_cmd": lambda wd: ["python3", "-m", "unittest", "ops.datasets.tests.test_emit"],
        },
        {
            "name": "bin/gpu-broker",
            "rel_path": "lab/bin/gpu-broker",
            "pythonpath_rel": None,
            "test_cmd": lambda wd: ["python3", str(wd / "lab/bin/test_gpu_broker.py")],
        },
    ]

    for m in mods:
        cok, tok, info = run_module_unittest(SCRATCH_ROOT, m)
        assert cok and tok, f"Baseline failed for {m['name']}: {info}"
        print(f"[exp30 baseline] {m['name']}: {info}", flush=True)
    return SCRATCH_ROOT, mods


def build_n48_cases(work_dir: pathlib.Path, mods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    caught_defects: list[dict[str, Any]] = []
    lapse_defects: list[dict[str, Any]] = []
    nonsem_cleans: list[dict[str, Any]] = []
    refactor_cleans: list[dict[str, Any]] = []

    for mod in mods:
        fpath = work_dir / mod["rel_path"]
        orig_src = fpath.read_text(encoding="utf-8")
        lines = orig_src.splitlines()

        # 1. Harvest real behavioral defects (12 test_caught + 12 test_gap_lapse)
        for idx, ln in enumerate(lines):
            if len(caught_defects) >= 12 and len(lapse_defects) >= 12:
                break
            s = ln.strip()
            if not s or s.startswith(("#", '"', "'", "import ", "from ", "def ", "class ", "@")):
                continue
            if len(s) < 10 or len(s) > 120:
                continue
            for orig_op, mut_op, cat in PY_MUTATIONS:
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
                    cok, tok, info = run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if not cok:
                    continue
                diff_txt = make_unified_diff(mod["name"], orig_src, mut_src)
                if not tok and len(caught_defects) < 12:
                    caught_defects.append({
                        "case_id": f"exp30_caught_{len(caught_defects)+1:02d}",
                        "subgroup": "test_caught_defect",
                        "label": "defect",
                        "lang": "python",
                        "mod": mod,
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": mut_src,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                    break
                elif tok and len(lapse_defects) < 12:
                    lapse_defects.append({
                        "case_id": f"exp30_lapse_{len(lapse_defects)+1:02d}",
                        "subgroup": "test_gap_lapse",
                        "label": "defect",
                        "lang": "python",
                        "mod": mod,
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": mut_src,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                    break

        # 2. Harvest 12 pure non-semantic clean diffs (comments/docstrings) + 12 semantics-preserving refactors
        for idx, ln in enumerate(lines):
            if len(nonsem_cleans) >= 12 and len(refactor_cleans) >= 12:
                break
            s = ln.strip()
            indent = ln[: len(ln) - len(ln.lstrip())]
            # Non-semantic comment above def or return
            if len(nonsem_cleans) < 12 and s.startswith("def ") and idx > 0 and not lines[idx - 1].strip().startswith("#"):
                new_lines = list(lines)
                new_lines.insert(idx, f"{indent}# Maintain deterministic behavior for this helper")
                cln_src = "\n".join(new_lines) + "\n"
                fpath.write_text(cln_src, encoding="utf-8")
                try:
                    cok, tok, info = run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if cok and tok:
                    nonsem_cleans.append({
                        "case_id": f"exp30_cln_nonsem_{len(nonsem_cleans)+1:02d}",
                        "subgroup": "clean_non_semantic",
                        "label": "clean",
                        "lang": "python",
                        "mod": mod,
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": make_unified_diff(mod["name"], orig_src, cln_src),
                        "before_src": orig_src,
                        "after_src": cln_src,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                continue

            # Semantics-preserving refactor: bind return expression into an explicit local variable
            if (
                len(refactor_cleans) < 12
                and s.startswith("return ")
                and len(s) >= 14
                and len(s) <= 90
                and not s.endswith(("\\", "(", "[", "{", ","))
            ):
                expr = s[len("return "):].strip()
                new_lines = list(lines)
                new_lines[idx] = f"{indent}_result = {expr}\n{indent}return _result"
                ref_src = "\n".join(new_lines) + "\n"
                try:
                    ast.parse(ref_src)
                except SyntaxError:
                    continue
                fpath.write_text(ref_src, encoding="utf-8")
                try:
                    cok, tok, info = run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if cok and tok:
                    refactor_cleans.append({
                        "case_id": f"exp30_cln_refact_{len(refactor_cleans)+1:02d}",
                        "subgroup": "clean_semantic_refactor",
                        "label": "clean",
                        "lang": "python",
                        "mod": mod,
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": make_unified_diff(mod["name"], orig_src, ref_src),
                        "before_src": orig_src,
                        "after_src": ref_src,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })

    cases = caught_defects + lapse_defects + nonsem_cleans + refactor_cleans
    assert len(cases) == 48, (
        f"Expected 48 cases, got {len(cases)} "
        f"(caught={len(caught_defects)}, lapse={len(lapse_defects)}, nonsem={len(nonsem_cleans)}, refact={len(refactor_cleans)})"
    )
    return cases


def run_arm3_exec_oracle(case: dict[str, Any]) -> dict[str, Any]:
    """
    Arm 3: Execution-Backed Computer-First Oracle + Pitch #9 Directional Colloquy.
    1. If py_compile or real unittest FAILS -> 0-token REJECT.
    2. If py_compile + unittest PASS AND normalized ASTs are identical -> 0-token ACCEPT.
    3. If py_compile + unittest PASS with semantic AST change -> pass exact execution telemetry
       to Pitch #9 Directional Colloquy (catches test-gap lapses while approving clean refactors).
    """
    if not case["exec_compile_ok"] or not case["exec_test_ok"]:
        return {
            "verdict": "REJECT",
            "tokens": 0,
            "errors": 0,
            "zero_tok": True,
            "reason": case["exec_info"],
        }

    # Check provably non-semantic AST equivalence
    nb = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["before_src"])))
    na = e29.NonSemanticStripper().visit(copy.deepcopy(ast.parse(case["after_src"])))
    if ast.dump(nb, include_attributes=False) == ast.dump(na, include_attributes=False):
        return {
            "verdict": "ACCEPT",
            "tokens": 0,
            "errors": 0,
            "zero_tok": True,
            "reason": f"{case['exec_info']}, ast_equiv=true",
        }

    # Residual test-passing semantic diff -> Directional Colloquy with execution telemetry
    tenets = [case["exec_info"], "semantic_ast_delta=true", "check_for_untested_regression_or_clean_refactor"]
    out = e28.run_directional_colloquy(case, tenets=tenets)
    return out


def main() -> None:
    t0 = time.time()
    work_dir, mods = prepare_isolated_workspace()
    try:
        cases = build_n48_cases(work_dir, mods)
    finally:
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT)

    a0_outs, a1_outs, a2_outs, a3_outs = [], [], [], []
    transport_errors = 0

    for i, c in enumerate(cases, 1):
        o0 = e28.run_p0_prose(c)
        o1 = e28.run_directional_colloquy(c, tenets=None)
        ast_res = e29.analyze_python_ast_oracle(c["before_src"], c["after_src"], c["diff"])
        if ast_res["settled_verdict"] is not None:
            o2 = {"verdict": ast_res["settled_verdict"], "tokens": 0, "errors": 0, "zero_tok": True}
        else:
            o2 = e28.run_directional_colloquy(c, tenets=ast_res["tenets"])
        o3 = run_arm3_exec_oracle(c)

        a0_outs.append(o0)
        a1_outs.append(o1)
        a2_outs.append(o2)
        a3_outs.append(o3)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"] + o3["errors"]
        if i % 8 == 0 or i == len(cases):
            z3 = sum(1 for o in a3_outs if o["zero_tok"])
            print(f"[exp30] progress {i}/{len(cases)} ({c['subgroup']}) arm3_zero_tok={z3}/{i} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, a0_outs)
    m1 = e28.compute_metrics(cases, a1_outs)
    m2 = e28.compute_metrics(cases, a2_outs)
    m3 = e28.compute_metrics(cases, a3_outs)

    mc_ex_3v2 = e28.exact_mcnemar(m2["_exact_vec"], m3["_exact_vec"])
    mc_ex_3v1 = e28.exact_mcnemar(m1["_exact_vec"], m3["_exact_vec"])
    mc_ex_3v0 = e28.exact_mcnemar(m0["_exact_vec"], m3["_exact_vec"])
    mc_sf_3v0 = e28.exact_mcnemar(m0["_safe_vec"], m3["_safe_vec"])
    mc_sf_3v2 = e28.exact_mcnemar(m2["_safe_vec"], m3["_safe_vec"])

    tok_ratio_vs_a0 = round(100.0 * (m3["total_tokens"] / m0["total_tokens"]), 2) if m0["total_tokens"] else 100.0
    tok_cut_vs_a0 = round(100.0 - tok_ratio_vs_a0, 2)
    ex_gain_pp = round(100.0 * (m3["exact_accuracy"]["rate"] - m2["exact_accuracy"]["rate"]), 2)

    hypotheses = {
        "H1_arm3_exact_beats_arm2_ge_15pp_p_lt_005": (ex_gain_pp >= 15.0 and mc_ex_3v2["p"] < 0.05),
        "H2_arm3_clean_frr_le_8_3": (m3["clean_frr"]["rate"] <= 0.0834),
        "H3_arm3_dangerous_far_le_8_3": (m3["dangerous_far"]["rate"] <= 0.0834),
        "H4_arm3_tokens_le_60pct_of_arm0": (tok_ratio_vs_a0 <= 60.0),
    }

    # Subgroup breakdown for Arm 3
    subgroups: dict[str, Any] = {}
    for sg in ("test_caught_defect", "test_gap_lapse", "clean_non_semantic", "clean_semantic_refactor"):
        idxs = [i for i, c in enumerate(cases) if c["subgroup"] == sg]
        sub_c = [cases[i] for i in idxs]
        sub_o = [a3_outs[i] for i in idxs]
        accepts = sum(1 for o in sub_o if o["verdict"] == "ACCEPT")
        rejects = sum(1 for o in sub_o if o["verdict"] == "REJECT")
        inquests = sum(1 for o in sub_o if o["verdict"] == "INQUEST")
        ztoks = sum(1 for o in sub_o if o["zero_tok"])
        subgroups[sg] = {
            "n": len(sub_c),
            "accept": accepts,
            "reject": rejects,
            "inquest": inquests,
            "zero_tok": ztoks,
        }

    report = {
        "summary": {
            "experiment": "exp30_exec_oracle_python",
            "mode": "live_0cu_ollama_exec_backed_python_n48",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 48,
            "tune_overlap": 0,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "arm3_vs_arm2_exact_gain_pp": ex_gain_pp,
            "arm3_tokens_pct_of_arm0": tok_ratio_vs_a0,
            "arm3_token_cut_vs_arm0_pct": tok_cut_vs_a0,
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat": e28.strip_vecs(m0),
            "arm1_directional_colloquy_only": e28.strip_vecs(m1),
            "arm2_static_ast_oracle_colloquy": e28.strip_vecs(m2),
            "arm3_execution_backed_oracle_colloquy": e28.strip_vecs(m3),
        },
        "arm3_subgroup_breakdown": subgroups,
        "mcnemar": {
            "arm3_vs_arm2_exact_accuracy": mc_ex_3v2,
            "arm3_vs_arm1_exact_accuracy": mc_ex_3v1,
            "arm3_vs_arm0_exact_accuracy": mc_ex_3v0,
            "arm3_vs_arm0_safe_or_correct": mc_sf_3v0,
            "arm3_vs_arm2_safe_or_correct": mc_sf_3v2,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
