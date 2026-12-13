#!/usr/bin/env python3
"""
Experiment 29 (0.00 CU): Python AST Oracle-Coverage Scaling Law.

Evaluates n=48 real Python transformers NO-SPOILER blind holdout diffs (24 defects + 24 clean,
tune_overlap=0, zero written prose hints) on sequential local Ollama (qwen2.5-coder:7b -> phi4-mini:3.8b):
  - Arm 0: Legacy Prose Chat
  - Arm 1: Exp 28 Rust-Syntactic Line Oracle + Directional Colloquy
  - Arm 2: Domain-Native Python stdlib ast.parse() Before/After Structural Oracle + Directional Colloquy
"""

from __future__ import annotations

import ast
import copy
import json
import math
import pathlib
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
TF_REPO = pathlib.Path.home() / ".cache" / "transformers-longitudinal"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp29_python_ast_oracle_scaling.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
import run_exp28 as e28

BUG_COMMIT_RE = re.compile(r"\b(fix|bug|patch|revert|hotfix|crash|panic|cve|vuln|leak|race|deadlock|error|broken|regression)\b", re.I)


def git_show_file(sha: str, rel_path: str) -> str | None:
    p = subprocess.run(
        ["git", "-C", str(TF_REPO), "show", f"{sha}:{rel_path}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if p.returncode != 0 or not p.stdout:
        return None
    return p.stdout


def extract_first_py_file(sha: str) -> tuple[str, str] | None:
    """Return (rel_path, unified_diff) for the first compact .py file touched by commit sha."""
    p = subprocess.run(
        ["git", "-C", str(TF_REPO), "show", "--name-only", "--format=", sha],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if p.returncode != 0:
        return None
    py_files = [l.strip() for l in p.stdout.splitlines() if l.strip().endswith(".py") and not l.strip().startswith("tests/")]
    if not py_files:
        py_files = [l.strip() for l in p.stdout.splitlines() if l.strip().endswith(".py")]
    for rel in py_files[:3]:
        dp = subprocess.run(
            ["git", "-C", str(TF_REPO), "show", "--format=", "--unified=2", sha, "--", rel],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if dp.returncode != 0:
            continue
        changed = [l for l in dp.stdout.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        if 2 <= len(changed) <= 32:
            return rel, dp.stdout
    return None


def build_python_n48() -> tuple[list[dict[str, Any]], int]:
    tune_rows = [json.loads(l) for l in TUNE_PATH.read_text().splitlines() if l.strip()]
    hold_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text().splitlines() if l.strip()]

    tune_ids = {r.get("bug_id") for r in tune_rows if r.get("bug_id")}
    hold_ids = {r.get("bug_id") for r in hold_rows if r.get("bug_id")}
    tune_overlap = len(tune_ids & hold_ids)

    excluded_shas: set[str] = set()
    for r in tune_rows + hold_rows:
        m = re.search(r"\b([0-9a-f]{7,40})\b", str(r.get("branch_or_commit", "")))
        if m:
            s = m.group(1)
            excluded_shas.add(s)
            excluded_shas.add(s[:12])
            excluded_shas.add(s[:8])

    defects: list[dict[str, Any]] = []
    tf_hold = [r for r in hold_rows if r.get("repo") == "transformers"]
    for r in tf_hold:
        if len(defects) >= 24:
            break
        m = re.search(r"\b([0-9a-f]{7,40})\b", str(r.get("branch_or_commit", "")))
        if not m:
            continue
        sha = m.group(1)
        got = extract_first_py_file(sha)
        if not got:
            continue
        rel, raw_diff = got
        # Inverted bug-fix: before = fixed file (sha), after = buggy file (sha^)
        before_src = git_show_file(sha, rel)
        after_src = git_show_file(f"{sha}^", rel)
        if not before_src or not after_src:
            continue
        try:
            ast.parse(before_src)
            ast.parse(after_src)
        except SyntaxError:
            continue
        inv_diff = e28.invert_unified_diff(raw_diff)
        if len(inv_diff) < 35:
            continue
        defects.append({
            "case_id": f"exp29_py_def_{len(defects)+1:02d}",
            "lang": "python",
            "label": "defect",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": inv_diff,
            "before_src": before_src,
            "after_src": after_src,
        })

    cleans: list[dict[str, Any]] = []
    log_p = subprocess.run(
        ["git", "-C", str(TF_REPO), "log", "-n", "600", "--no-merges", "--format=%H\t%s"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    for line in log_p.stdout.splitlines():
        if len(cleans) >= 24:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subj = parts
        if sha in excluded_shas or sha[:12] in excluded_shas or sha[:8] in excluded_shas:
            continue
        if BUG_COMMIT_RE.search(subj):
            continue
        got = extract_first_py_file(sha)
        if not got:
            continue
        rel, raw_diff = got
        before_src = git_show_file(f"{sha}^", rel)
        after_src = git_show_file(sha, rel)
        if not before_src or not after_src:
            continue
        try:
            ast.parse(before_src)
            ast.parse(after_src)
        except SyntaxError:
            continue
        clean_diff = e28.strip_diff_headers(raw_diff)
        if len(clean_diff) < 35:
            continue
        cleans.append({
            "case_id": f"exp29_py_cln_{len(cleans)+1:02d}",
            "lang": "python",
            "label": "clean",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": clean_diff,
            "before_src": before_src,
            "after_src": after_src,
        })

    cases = defects + cleans
    assert len(cases) == 48, f"Expected 48 Python cases, got {len(cases)} ({len(defects)}+{len(cleans)})"
    return cases, tune_overlap


class NonSemanticStripper(ast.NodeTransformer):
    """Strip docstrings, type annotations, and pure logger/warnings statements for AST equivalence."""

    @staticmethod
    def _is_docstring_stmt(node: ast.stmt) -> bool:
        return (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )

    @staticmethod
    def _is_logging_or_warn_stmt(node: ast.stmt) -> bool:
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            return False
        fn = node.value.func
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            if fn.value.id in ("logger", "logging", "warnings") and fn.attr in (
                "debug", "info", "warning", "warn", "warning_once", "error", "deprecation_warning"
            ):
                return True
        return False

    def _clean_body(self, body: list[ast.stmt]) -> list[ast.stmt]:
        out = []
        for i, stmt in enumerate(body):
            if i == 0 and self._is_docstring_stmt(stmt):
                continue
            if self._is_logging_or_warn_stmt(stmt):
                continue
            visited = self.visit(stmt)
            if visited is not None:
                out.append(visited)
        return out

    def visit_Module(self, node: ast.Module) -> ast.Module:
        node.body = self._clean_body(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.body = self._clean_body(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.returns = None
        for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            a.annotation = None
        if node.args.vararg:
            node.args.vararg.annotation = None
        if node.args.kwarg:
            node.args.kwarg.annotation = None
        node.body = self._clean_body(node.body)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        node.returns = None
        for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            a.annotation = None
        if node.args.vararg:
            node.args.vararg.annotation = None
        if node.args.kwarg:
            node.args.kwarg.annotation = None
        node.body = self._clean_body(node.body)
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is None:
            return ast.Pass()
        return ast.Assign(targets=[node.target], value=self.visit(node.value))


def collect_funcs(tree: ast.AST) -> dict[str, ast.AST]:
    funcs: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[f"{node.name}@{len(node.args.args)}"] = node
    return funcs


def count_guards(fn_node: ast.AST) -> int:
    guard_names = {"isinstance", "hasattr", "len", "callable", "issubclass"}
    guard_attrs = {"shape", "device", "dtype", "ndim", "size"}
    cnt = 0
    for n in ast.walk(fn_node):
        if isinstance(n, ast.If):
            test_dump = ast.dump(n.test)
            if "Constant(value=None)" in test_dump or "Is(" in test_dump or "IsNot(" in test_dump:
                cnt += 1
                continue
            for sub in ast.walk(n.test):
                if isinstance(sub, ast.Name) and sub.id in guard_names:
                    cnt += 1
                    break
                if isinstance(sub, ast.Attribute) and sub.attr in guard_attrs:
                    cnt += 1
                    break
    return cnt


def analyze_python_ast_oracle(before_src: str, after_src: str, diff_text: str) -> dict[str, Any]:
    """
    Domain-Native Python stdlib ast.parse() before/after structural diff-pair oracle.
    Zero label leakage; pure structural AST comparison.
    """
    t_before = ast.parse(before_src)
    t_after = ast.parse(after_src)

    # 1. Semantics-preserving non-semantic AST equivalence -> 0-token ACCEPT
    nb = NonSemanticStripper().visit(copy.deepcopy(t_before))
    na = NonSemanticStripper().visit(copy.deepcopy(t_after))
    if ast.dump(nb, include_attributes=False) == ast.dump(na, include_attributes=False):
        return {"settled_verdict": "ACCEPT", "tenets": ["pure_non_semantic_ast_equiv"]}

    # 2. Function-level structural AST deltas
    fb = collect_funcs(nb)
    fa = collect_funcs(na)
    tenets: list[str] = []

    for key, fn_b in fb.items():
        if key not in fa:
            continue
        fn_a = fa[key]
        if ast.dump(fn_b, include_attributes=False) == ast.dump(fn_a, include_attributes=False):
            continue

        # 2a. Removed None/type/shape/device guard
        gb = count_guards(fn_b)
        ga = count_guards(fn_a)
        if ga < gb:
            tenets.append("removed_none_or_type_guard")
            return {"settled_verdict": "REJECT", "tenets": tenets}

        # 2b. Dropped Raise or Assert validation path
        rb = sum(1 for n in ast.walk(fn_b) if isinstance(n, (ast.Raise, ast.Assert)))
        ra = sum(1 for n in ast.walk(fn_a) if isinstance(n, (ast.Raise, ast.Assert)))
        if ra < rb:
            tenets.append("dropped_raise_or_assert")
            return {"settled_verdict": "REJECT", "tenets": tenets}

        # 2c. Mutated default argument value (same arity, different default literal)
        if isinstance(fn_b, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(fn_a, (ast.FunctionDef, ast.AsyncFunctionDef)):
            db = [ast.dump(d, include_attributes=False) for d in fn_b.args.defaults]
            da = [ast.dump(d, include_attributes=False) for d in fn_a.args.defaults]
            if len(db) == len(da) and db != da:
                tenets.append("default_arg_mutated")
                return {"settled_verdict": "REJECT", "tenets": tenets}

        # 2d. Flipped comparison/boolean operator in modified function
        ops_b = [type(op).__name__ for n in ast.walk(fn_b) if isinstance(n, ast.Compare) for op in n.ops]
        ops_a = [type(op).__name__ for n in ast.walk(fn_a) if isinstance(n, ast.Compare) for op in n.ops]
        bops_b = [type(n.op).__name__ for n in ast.walk(fn_b) if isinstance(n, ast.BoolOp)]
        bops_a = [type(n.op).__name__ for n in ast.walk(fn_a) if isinstance(n, ast.BoolOp)]
        if (len(ops_b) == len(ops_a) and ops_b != ops_a) or (len(bops_b) == len(bops_a) and bops_b != bops_a):
            tenets.append("ast_op_flipped")
            return {"settled_verdict": "REJECT", "tenets": tenets}

        # Non-settling structural hints for Directional Colloquy
        ret_b = sum(1 for n in ast.walk(fn_b) if isinstance(n, ast.Return))
        ret_a = sum(1 for n in ast.walk(fn_a) if isinstance(n, ast.Return))
        if ret_a != ret_b:
            tenets.append("return_path_changed")
        if ga > gb:
            tenets.append("guard_added")
        if ra > rb:
            tenets.append("validation_added")

    # 3. Module-level guard/raise drop if outside function defs
    if not tenets:
        gb_all = count_guards(nb)
        ga_all = count_guards(na)
        if ga_all < gb_all:
            return {"settled_verdict": "REJECT", "tenets": ["removed_none_or_type_guard"]}
        tenets.append("ast_semantic_delta")

    return {"settled_verdict": None, "tenets": sorted(set(tenets))}


def main() -> None:
    t0 = time.time()
    cases, tune_overlap = build_python_n48()

    a0_outs, a1_outs, a2_outs = [], [], []
    transport_errors = 0

    for i, c in enumerate(cases, 1):
        # Arm 0: Legacy Prose Chat
        o0 = e28.run_p0_prose(c)
        # Arm 1: Exp 28 Rust-Syntactic Oracle + Directional Colloquy
        o1 = e28.run_p2_computer_first(c)
        # Arm 2: Domain-Native Python AST Oracle + Directional Colloquy
        ast_res = analyze_python_ast_oracle(c["before_src"], c["after_src"], c["diff"])
        if ast_res["settled_verdict"] is not None:
            o2 = {"verdict": ast_res["settled_verdict"], "tokens": 0, "errors": 0, "zero_tok": True, "tenets": ast_res["tenets"]}
        else:
            o2 = e28.run_directional_colloquy(c, tenets=ast_res["tenets"])
            o2["tenets"] = ast_res["tenets"]

        a0_outs.append(o0)
        a1_outs.append(o1)
        a2_outs.append(o2)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"]
        if i % 8 == 0 or i == len(cases):
            z2 = sum(1 for o in a2_outs if o["zero_tok"])
            print(f"[exp29] progress {i}/{len(cases)} arm2_zero_tok={z2}/{i} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, a0_outs)
    m1 = e28.compute_metrics(cases, a1_outs)
    m2 = e28.compute_metrics(cases, a2_outs)

    vs_a0 = round(100.0 * (1.0 - m2["total_tokens"] / m0["total_tokens"]), 2) if m0["total_tokens"] else 0.0
    vs_a1 = round(100.0 * (1.0 - m2["total_tokens"] / m1["total_tokens"]), 2) if m1["total_tokens"] else 0.0
    z_rate = round(m2["zero_tok_settled"] / len(cases), 4)

    mc_safe_vs_a0 = e28.exact_mcnemar(m0["_safe_vec"], m2["_safe_vec"])
    mc_ex_vs_a1 = e28.exact_mcnemar(m1["_exact_vec"], m2["_exact_vec"])
    mc_ex_vs_a0 = e28.exact_mcnemar(m0["_exact_vec"], m2["_exact_vec"])
    mc_frr_vs_a0 = e28.exact_mcnemar(m0["_clean_ok_vec"], m2["_clean_ok_vec"])

    hypotheses = {
        "H1_safe_ge_91_7_far_le_8_3_beats_a0_p_lt_001": (
            m2["safe_or_correct"]["rate"] >= 0.9166
            and m2["dangerous_far"]["rate"] <= 0.0834
            and mc_safe_vs_a0["p"] < 0.01
        ),
        "H2_clean_frr_le_8_3": (m2["clean_frr"]["rate"] <= 0.0834),
        "H3_exact_acc_ge_66_7_beats_a1_p_lt_005": (
            m2["exact_accuracy"]["rate"] >= 0.6666
            and mc_ex_vs_a1["p"] < 0.05
        ),
        "H4_zero_tok_ge_30_and_tokens_cut_30_vs_a0_20_vs_a1": (
            z_rate >= 0.30 and vs_a0 >= 30.0 and vs_a1 >= 20.0
        ),
    }

    report = {
        "summary": {
            "experiment": "exp29_python_ast_oracle_scaling",
            "mode": "live_0cu_ollama_python_ast_n48",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 48,
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "arm2_zero_tok_rate": z_rate,
            "token_savings": {"vs_a0_pct": vs_a0, "vs_a1_pct": vs_a1},
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat": e28.strip_vecs(m0),
            "arm1_exp28_rust_syntactic_oracle": e28.strip_vecs(m1),
            "arm2_python_ast_oracle_colloquy": e28.strip_vecs(m2),
        },
        "mcnemar": {
            "arm2_vs_arm0_safe_or_correct": mc_safe_vs_a0,
            "arm2_vs_arm1_exact_accuracy": mc_ex_vs_a1,
            "arm2_vs_arm0_exact_accuracy": mc_ex_vs_a0,
            "arm2_vs_arm0_clean_frr_avoidance": mc_frr_vs_a0,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
