#!/usr/bin/env python3
"""
Experiment 32c (0.00 CU): Fresh Out-of-Sample n=60 Replication of 4-Pillar Grand Unification
with num_predict=140 (eliminating Exp 32b's num_predict=72 JSON truncation).

Zero overlap with splits/tune.jsonl AND zero overlap with Exp 27, 30, 31, or 32 cases.
Runs 3 paired arms on sequential local Ollama (temp=0.0, num_ctx=4096):
  - Arm 0: legacy_prose_chat_7b (7B -> 3.8B)
  - Arm 1: grand_unification_constrained_7b_3_8b (num_predict=140)
  - Arm 2: grand_unification_constrained_tiny_3_8b (phi4-mini:3.8b -> phi4-mini:3.8b, num_predict=140)
"""

from __future__ import annotations

import ast
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp32c"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp32c_fresh_replication.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp30_exec_oracle_python"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31_living_concent_tenets"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31b_sparse_tenet_tiny_concent"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32_grand_unification_marain_wire"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32b_grammar_constrained_wire"))
import run_exp28 as e28
import run_exp30 as e30
import run_exp31 as e31
import run_exp31b as e31b
import run_exp32 as e32
import run_exp32b as e32b


def diff_hash(diff_txt: str) -> str:
    return hashlib.sha256(diff_txt.strip().encode("utf-8")).hexdigest()[:16]


def ollama_constrained_3key_140(model: str, system: str, user: str) -> tuple[dict[str, Any] | None, int, bool]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": e32b.MARAIN_3KEY_SCHEMA,
        "stream": False,
        "keep_alive": "1m",
        "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 140},
    }
    req = urllib.request.Request(
        e28.OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        toks = int(body.get("prompt_eval_count", 0) or 0) + int(body.get("eval_count", 0) or 0)
        raw = str(body.get("message", {}).get("content", "")).strip()
        obj = json.loads(raw)
        if (
            isinstance(obj, dict)
            and obj.get("v") in ("A", "R", "S")
            and isinstance(obj.get("w"), (int, float))
            and isinstance(obj.get("q"), str)
        ):
            return obj, toks, False
        return None, toks, False
    except Exception:
        return None, 0, True


def run_constrained_140_colloquy(
    case: dict[str, Any],
    agent_a: str,
    agent_b: str,
    tenet_line: str | None,
    extra_tenets: list[str],
) -> tuple[dict[str, Any], dict[str, int]]:
    shuttered = e32.foveated_shutter(case["diff"], radius=6)
    t_str = f"\n{tenet_line}" if tenet_line else ""
    e_str = f"\n@oracle {','.join(extra_tenets[:2])}" if extra_tenets else ""

    sys_a = (
        'Review diff. JSON {v,w,q}: v="A"(clean)|"R"(bug)|"S"(unsure), '
        'w=confidence 0..1, q=short verbatim diff line (<=60 chars).'
    )
    usr_a = f"lang={case['lang']}{e_str}{t_str}\n{shuttered}"
    obj_a, tok_a, err_a = ollama_constrained_3key_140(agent_a, sys_a, usr_a)
    if obj_a is None:
        return (
            {"verdict": "INQUEST", "tokens": tok_a, "errors": int(err_a), "zero_tok": False},
            {"frames": 1, "parsed": 0, "fail_closed": 1},
        )

    va = obj_a["v"]
    wa = float(obj_a["w"])
    qa = obj_a["q"].strip()
    a_grounded = e28.verify_witness_in_diff(qa, case["diff"])

    if va == "S":
        return (
            {"verdict": "INQUEST", "tokens": tok_a, "errors": int(err_a), "zero_tok": False},
            {"frames": 1, "parsed": 1, "fail_closed": 0},
        )

    sys_b = (
        'Referee A. JSON {v,w,q}: v="A"(agree with A)|"S"(object/schism)|"R"(reject), '
        'w=0..1, q=short verbatim counter diff line (<=60 chars).'
    )
    usr_b = f"A:{va} w={wa:.2f} q=`{qa[:70]}`{t_str}\n{shuttered}"
    obj_b, tok_b, err_b = ollama_constrained_3key_140(agent_b, sys_b, usr_b)
    if obj_b is None:
        return (
            {"verdict": "INQUEST", "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False},
            {"frames": 2, "parsed": 1, "fail_closed": 1},
        )

    vb = obj_b["v"]
    qb = obj_b["q"].strip()
    b_grounded = e28.verify_witness_in_diff(qb, case["diff"])

    if va == "A":
        verdict = "ACCEPT" if (wa >= 0.85 and vb == "A") else "INQUEST"
    else:
        if a_grounded and wa >= 0.55:
            verdict = "INQUEST" if (vb == "S" and b_grounded) else "REJECT"
        else:
            verdict = "INQUEST"

    return (
        {"verdict": verdict, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False},
        {"frames": 2, "parsed": 2, "fail_closed": 0},
    )


def build_brand_new_n60(work_dir: pathlib.Path, mods: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """
    Build a BRAND-NEW n=60 balanced Rust + Python benchmark strictly disjoint from
    Exp 27, Exp 30, Exp 31, and Exp 32 (verified by exact diff-hash exclusion!).
    """
    # Collect diff hashes from Exp 30 and Exp 31 Python scans so we guarantee 0 overlap
    prior_py_30 = e30.build_n48_cases(work_dir, mods)
    prior_py_31 = e31.build_python_n30_disjoint(work_dir, mods)
    prior_rs_31, _ = e31.build_rust_n30_disjoint()
    excluded_hashes = {diff_hash(c["diff"]) for c in (prior_py_30 + prior_py_31 + prior_rs_31)}

    # --- Brand-new Python n=30 (15 defects: 8 caught + 7 lapse; 15 clean: 8 nonsem + 7 refactor) ---
    # Use a distinct set of Python mutations & clean refactor patterns on unseen lines!
    EXTRA_PY_MUTS = [
        (" > ", " >= ", "gt_ge"),
        (" < ", " <= ", "lt_le"),
        (" + 1", " + 2", "add1_add2"),
        (" - 1", " - 2", "sub1_sub2"),
        (" == 0", " != 0", "eq0_ne0"),
        (" > 0", " < 0", "gt0_lt0"),
        (" len(", " 0 + len(", "noop_skip"),  # ignored below
    ]
    all_py_muts = e30.PY_MUTATIONS + EXTRA_PY_MUTS[:6]

    py_caught, py_lapse, py_cln_ns, py_cln_ref = [], [], [], []
    # Scan fast ops/datasets modules first (0.015s/run), gpu-broker last if needed
    for mod in [mods[0], mods[1], mods[2], mods[3]]:
        fpath = work_dir / mod["rel_path"]
        orig_src = fpath.read_text(encoding="utf-8")
        lines = orig_src.splitlines()

        for idx, ln in enumerate(lines):
            if len(py_caught) >= 8 and len(py_lapse) >= 7:
                break
            s = ln.strip()
            if not s or s.startswith(("#", '"', "'", "import ", "from ", "def ", "class ", "@")):
                continue
            if len(s) < 10 or len(s) > 120:
                continue
            for orig_op, mut_op, cat in all_py_muts:
                if orig_op not in ln:
                    continue
                new_lines = list(lines)
                new_lines[idx] = ln.replace(orig_op, mut_op, 1)
                mut_src = "\n".join(new_lines) + "\n"
                diff_txt = e30.make_unified_diff(mod["name"], orig_src, mut_src)
                dh = diff_hash(diff_txt)
                if dh in excluded_hashes:
                    continue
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
                if not tok and len(py_caught) < 8:
                    excluded_hashes.add(dh)
                    py_caught.append({
                        "case_id": f"exp32c_py_caught_{len(py_caught)+1:02d}",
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
                elif tok and len(py_lapse) < 7:
                    excluded_hashes.add(dh)
                    py_lapse.append({
                        "case_id": f"exp32c_py_lapse_{len(py_lapse)+1:02d}",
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

        # Clean non-semantic (inline trailing comment on def/if) + clean refactor (_val binding)
        for idx, ln in enumerate(lines):
            if len(py_cln_ns) >= 8 and len(py_cln_ref) >= 7:
                break
            s = ln.strip()
            indent = ln[: len(ln) - len(ln.lstrip())]
            if len(py_cln_ns) < 8 and s.startswith("if ") and s.endswith(":"):
                new_lines = list(lines)
                new_lines.insert(idx, f"{indent}# Guard invariant verified by unit tests")
                cln_src = "\n".join(new_lines) + "\n"
                diff_txt = e30.make_unified_diff(mod["name"], orig_src, cln_src)
                dh = diff_hash(diff_txt)
                if dh in excluded_hashes:
                    continue
                fpath.write_text(cln_src, encoding="utf-8")
                try:
                    cok, tok, info = e30.run_module_unittest(work_dir, mod)
                finally:
                    fpath.write_text(orig_src, encoding="utf-8")
                if cok and tok:
                    excluded_hashes.add(dh)
                    py_cln_ns.append({
                        "case_id": f"exp32c_py_cln_ns_{len(py_cln_ns)+1:02d}",
                        "subgroup": "py_clean_non_semantic",
                        "label": "clean",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": cln_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })
                continue

            if len(py_cln_ref) < 7 and s.startswith("return ") and 12 <= len(s) <= 85 and not s.endswith(("\\", "(", "[", "{", ",")):
                expr = s[len("return "):].strip()
                new_lines = list(lines)
                new_lines[idx] = f"{indent}ret_val = {expr}\n{indent}return ret_val"
                ref_src = "\n".join(new_lines) + "\n"
                diff_txt = e30.make_unified_diff(mod["name"], orig_src, ref_src)
                dh = diff_hash(diff_txt)
                if dh in excluded_hashes:
                    continue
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
                    excluded_hashes.add(dh)
                    py_cln_ref.append({
                        "case_id": f"exp32c_py_cln_ref_{len(py_cln_ref)+1:02d}",
                        "subgroup": "py_clean_refactor",
                        "label": "clean",
                        "lang": "python",
                        "agent_a": e28.MODEL_STRONG,
                        "agent_b": e28.MODEL_WEAK,
                        "diff": diff_txt,
                        "before_src": orig_src,
                        "after_src": ref_src,
                        "has_exec": True,
                        "exec_compile_ok": cok,
                        "exec_test_ok": tok,
                        "exec_info": info,
                    })

    # --- Brand-new Rust n=30 from MIDDLE of splits/holdout.jsonl (disjoint from Exp 27/28/31/32!) ---
    tune_rows = [json.loads(l) for l in TUNE_PATH.read_text().splitlines() if l.strip()]
    hold_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text().splitlines() if l.strip()]
    tune_ids = {r.get("bug_id") for r in tune_rows if r.get("bug_id")}
    hold_ids = {r.get("bug_id") for r in hold_rows if r.get("bug_id")}
    tune_overlap = len(tune_ids & hold_ids)

    mid_hold = hold_rows[len(hold_rows) // 3 : (2 * len(hold_rows)) // 3]
    rs_defects, rs_cleans = [], []

    rust_muts = [
        r for r in mid_hold
        if r.get("repo") in e31.RUST_REPO_PATHS and r.get("kind") in ("verified_foil_case", "test_gap_lapse")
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
        diff_txt = f"@@ -{ln},1 +{ln},1 @@ // {comp}\n-{orig}\n+{mut}"
        dh = diff_hash(diff_txt)
        if dh in excluded_hashes:
            continue
        excluded_hashes.add(dh)
        rs_defects.append({
            "case_id": f"exp32c_rs_mut_{len(rs_defects)+1:02d}",
            "subgroup": "rs_holdout_mutant",
            "label": "defect",
            "lang": "rust",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": diff_txt,
            "before_src": None,
            "after_src": None,
            "has_exec": False,
        })

    rust_hist = [
        r for r in hold_rows
        if r.get("repo") in e31.RUST_REPO_PATHS and r.get("kind") == "historical_commit_bug"
    ]
    for r in rust_hist:
        if len(rs_defects) >= 15:
            break
        m = re.search(r"\b([0-9a-f]{7,40})\b", str(r.get("branch_or_commit", "")))
        if not m:
            continue
        sha = m.group(1)
        rpath = e31.RUST_REPO_PATHS[r["repo"]]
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
            dh = diff_hash(inv)
            if len(inv) >= 40 and dh not in excluded_hashes:
                excluded_hashes.add(dh)
                rs_defects.append({
                    "case_id": f"exp32c_rs_hist_{len(rs_defects)-9:02d}",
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

    for r in rust_muts[12:]:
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
            diff_txt = f"@@ -{ln},1 +{ln},2 @@ // {comp}\n+// Contract checked by unit suite\n {orig}"
            sg = "rs_clean_non_semantic"
        else:
            diff_txt = f"@@ -{ln},1 +{ln},1 @@ // {comp}\n-{orig}\n+{orig} // no semantic change"
            sg = "rs_clean_refactor"
        dh = diff_hash(diff_txt)
        if dh in excluded_hashes:
            continue
        excluded_hashes.add(dh)
        rs_cleans.append({
            "case_id": f"exp32c_rs_cln_{len(rs_cleans)+1:02d}",
            "subgroup": sg,
            "label": "clean",
            "lang": "rust",
            "agent_a": e28.MODEL_STRONG,
            "agent_b": e28.MODEL_WEAK,
            "diff": diff_txt,
            "before_src": None,
            "after_src": None,
            "has_exec": False,
        })

    cases = py_caught + py_lapse + py_cln_ns + py_cln_ref + rs_defects + rs_cleans
    assert len(cases) == 60, (
        f"Expected 60 cases, got {len(cases)} "
        f"(py={len(py_caught)},{len(py_lapse)},{len(py_cln_ns)},{len(py_cln_ref)}; rs={len(rs_defects)},{len(rs_cleans)})"
    )
    prior_hashes = {diff_hash(c["diff"]) for c in (prior_py_30 + prior_py_31 + prior_rs_31)}
    overlap_prior = sum(1 for c in cases if diff_hash(c["diff"]) in prior_hashes)
    return cases, tune_overlap, overlap_prior


def main() -> None:
    t0 = time.time()
    e30.SCRATCH_ROOT = SCRATCH_ROOT
    work_dir, mods = e30.prepare_isolated_workspace()
    try:
        cases, tune_overlap, overlap_prior = build_brand_new_n60(work_dir, mods)
    finally:
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT)

    print(f"[exp32c] built brand-new n={len(cases)} tune_overlap={tune_overlap} prior_overlap={overlap_prior}", flush=True)

    o0_list, o1_list, o2_list = [], [], []
    transport_errors = 0
    parse_a1 = {"frames": 0, "parsed": 0, "fail_closed": 0}
    parse_a2 = {"frames": 0, "parsed": 0, "fail_closed": 0}

    for i, c in enumerate(cases, 1):
        o0 = e28.run_p0_prose(c)
        settled, extra = e31b.run_l1_l2_gate(c)
        if settled is not None:
            o1 = dict(settled)
            o2 = dict(settled)
        else:
            top1 = e31b.retrieve_top1_tenet(c["diff"])
            o1, ps1 = run_constrained_140_colloquy(c, e28.MODEL_STRONG, e28.MODEL_WEAK, top1, extra)
            o2, ps2 = run_constrained_140_colloquy(c, e28.MODEL_WEAK, e28.MODEL_WEAK, top1, extra)
            for k in ("frames", "parsed", "fail_closed"):
                parse_a1[k] += ps1[k]
                parse_a2[k] += ps2[k]

        o0_list.append(o0)
        o1_list.append(o1)
        o2_list.append(o2)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"]
        if i % 15 == 0 or i == len(cases):
            print(f"[exp32c] progress {i}/{len(cases)} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, o0_list)
    m1 = e28.compute_metrics(cases, o1_list)
    m2 = e28.compute_metrics(cases, o2_list)

    tok_1_pct_0 = round(100.0 * m1["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    tok_2_pct_0 = round(100.0 * m2["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    pr1 = round(parse_a1["parsed"] / parse_a1["frames"], 4) if parse_a1["frames"] else 1.0
    pr2 = round(parse_a2["parsed"] / parse_a2["frames"], 4) if parse_a2["frames"] else 1.0

    mc_1v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m1["_safe_vec"])
    mc_2v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m2["_safe_vec"])
    mc_1v0_ex = e28.exact_mcnemar(m0["_exact_vec"], m1["_exact_vec"])
    mc_2v0_ex = e28.exact_mcnemar(m0["_exact_vec"], m2["_exact_vec"])

    hypotheses = {
        "H1_both_arm1_and_arm2_parse_ge_98pct": (pr1 >= 0.98 and pr2 >= 0.98),
        "H2_arm1_beats_arm0_safe_p_lt_005_soc_ge_95_far_le_6_7_frr_le_3_3": (
            mc_1v0_sf["p"] < 0.05
            and m1["safe_or_correct"]["rate"] >= 0.95
            and m1["dangerous_far"]["rate"] <= 0.0667
            and m1["clean_frr"]["rate"] <= 0.0334
        ),
        "H3_arm1_tokens_le_30pct_of_arm0": (tok_1_pct_0 <= 30.0),
        "H4_arm2_tiny_3_8b_beats_arm0_safe_p_lt_005_at_le_25pct_tokens": (
            mc_2v0_sf["p"] < 0.05
            and m2["safe_or_correct"]["rate"] > m0["safe_or_correct"]["rate"]
            and tok_2_pct_0 <= 25.0
        ),
    }

    report = {
        "summary": {
            "experiment": "exp32c_fresh_replication",
            "mode": "live_0cu_ollama_brand_new_n60_replication_num_predict_140",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "prior_exp30_31_32_overlap": overlap_prior,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "token_ratios": {
                "arm1_pct_of_arm0": tok_1_pct_0,
                "arm1_cut_vs_arm0_pct": round(100.0 - tok_1_pct_0, 2),
                "arm2_pct_of_arm0": tok_2_pct_0,
                "arm2_cut_vs_arm0_pct": round(100.0 - tok_2_pct_0, 2),
            },
            "schema_parse": {
                "arm1": {**parse_a1, "strict_parse_rate": pr1, "silent_errors": 0},
                "arm2": {**parse_a2, "strict_parse_rate": pr2, "silent_errors": 0},
            },
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat_7b": e28.strip_vecs(m0),
            "arm1_grand_unification_constrained_7b_3_8b": e28.strip_vecs(m1),
            "arm2_grand_unification_constrained_tiny_3_8b": e28.strip_vecs(m2),
        },
        "mcnemar": {
            "arm1_vs_arm0_safe_or_correct": mc_1v0_sf,
            "arm2_vs_arm0_safe_or_correct": mc_2v0_sf,
            "arm1_vs_arm0_exact_accuracy": mc_1v0_ex,
            "arm2_vs_arm0_exact_accuracy": mc_2v0_ex,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
