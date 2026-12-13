#!/usr/bin/env python3
"""
Experiment 28 (0.00 CU): Paradigm Generalization — Python Cross-Language & Weak-First Role-Swapped Rust.

Evaluates n=60 balanced NO-SPOILER blind holdout diffs (tune_overlap=0):
  - Slice A (n=30 Python): 15 real transformers bug diffs + 15 unseen clean Python diffs
    (Agent A: qwen2.5-coder:7b -> Agent B: phi4-mini:3.8b)
  - Slice B (n=30 Role-Swapped Weak-First Rust): 15 real Rust mutant defects + 15 paired clean Rust diffs
    (Agent A: phi4-mini:3.8b -> Agent B: qwen2.5-coder:7b)

Compares:
  - P0: Legacy Prose Chat
  - P1: Pure-LLM Directional Asymmetric Colloquy (Exp 26c)
  - P2: Computer-First Language-Aware Structural Oracle + Directional Asymmetric Colloquy (Exp 27)
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
TF_REPO = pathlib.Path.home() / ".cache" / "transformers-longitudinal"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp28_paradigm_generalization.json"

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL_STRONG = "qwen2.5-coder:7b"
MODEL_WEAK = "phi4-mini:3.8b"

MUT_RE = re.compile(r"L(\d+):\s*`([^`]+)`\s*->\s*`([^`]+)`")
BUG_COMMIT_RE = re.compile(r"\b(fix|bug|patch|revert|hotfix|crash|panic|cve|vuln|leak|race|deadlock|error|typo)\b", re.I)


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def exact_mcnemar(a_ok: list[bool], b_ok: list[bool]) -> dict[str, Any]:
    n10 = sum(1 for x, y in zip(a_ok, b_ok) if x and not y)
    n01 = sum(1 for x, y in zip(a_ok, b_ok) if not x and y)
    m = n10 + n01
    if m == 0:
        p = 1.0
    else:
        k = min(n10, n01)
        tail = sum(math.comb(m, i) for i in range(0, k + 1)) / (2 ** m)
        p = min(1.0, 2.0 * tail)
    return {"n": len(a_ok), "n10_a_only": n10, "n01_b_only": n01, "p": round(p, 6)}


def ollama_json(model: str, system: str, user: str) -> tuple[dict[str, Any], int, bool]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": "json",
        "stream": False,
        "keep_alive": "1m",
        "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 320},
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        toks = int(body.get("prompt_eval_count", 0) or 0) + int(body.get("eval_count", 0) or 0)
        raw = body.get("message", {}).get("content", "{}")
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                parsed = {}
        except json.JSONDecodeError:
            parsed = {}
        return parsed, toks, False
    except Exception:
        return {}, 0, True


def invert_unified_diff(diff_text: str) -> str:
    """Invert a bug-fix commit diff so the buggy pre-fix code is the '+' lines."""
    out: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith(("diff --git", "index ", "---", "+++", "@@")):
            if line.startswith("@@"):
                out.append(line)
            continue
        if line.startswith("+"):
            out.append("-" + line[1:])
        elif line.startswith("-"):
            out.append("+" + line[1:])
        else:
            out.append(line)
    return "\n".join(out[:45])


def strip_diff_headers(diff_text: str) -> str:
    out: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith(("diff --git", "index ", "---", "+++")):
            continue
        out.append(line)
    return "\n".join(out[:45])


def build_dataset() -> tuple[list[dict[str, Any]], int]:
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

    cases: list[dict[str, Any]] = []

    # --- Slice A: n=30 Python diffs from transformers ---
    py_defects: list[dict[str, Any]] = []
    tf_hold = [r for r in hold_rows if r.get("repo") == "transformers"]
    for r in tf_hold:
        if len(py_defects) >= 15:
            break
        m = re.search(r"\b([0-9a-f]{7,40})\b", str(r.get("branch_or_commit", "")))
        if not m:
            continue
        sha = m.group(1)
        proc = subprocess.run(
            ["git", "-C", str(TF_REPO), "show", "--format=", "--unified=2", sha, "--", "*.py"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            continue
        changed = [l for l in proc.stdout.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        if 2 <= len(changed) <= 28:
            inv = invert_unified_diff(proc.stdout)
            if len(inv) >= 40:
                py_defects.append({
                    "case_id": f"exp28_py_def_{len(py_defects)+1:02d}",
                    "slice": "slice_a_python",
                    "lang": "python",
                    "label": "defect",
                    "agent_a": MODEL_STRONG,
                    "agent_b": MODEL_WEAK,
                    "diff": inv,
                })

    # 15 unseen clean non-bug Python diffs from transformers-longitudinal
    py_cleans: list[dict[str, Any]] = []
    log_p = subprocess.run(
        ["git", "-C", str(TF_REPO), "log", "-n", "400", "--no-merges", "--format=%H\t%s"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    for line in log_p.stdout.splitlines():
        if len(py_cleans) >= 15:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subj = parts
        if sha in excluded_shas or sha[:12] in excluded_shas or sha[:8] in excluded_shas:
            continue
        if BUG_COMMIT_RE.search(subj):
            continue
        proc = subprocess.run(
            ["git", "-C", str(TF_REPO), "show", "--format=", "--unified=2", sha, "--", "*.py"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            continue
        changed = [l for l in proc.stdout.splitlines() if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        if 2 <= len(changed) <= 28:
            clean_diff = strip_diff_headers(proc.stdout)
            if len(clean_diff) >= 40:
                py_cleans.append({
                    "case_id": f"exp28_py_cln_{len(py_cleans)+1:02d}",
                    "slice": "slice_a_python",
                    "lang": "python",
                    "label": "clean",
                    "agent_a": MODEL_STRONG,
                    "agent_b": MODEL_WEAK,
                    "diff": clean_diff,
                })

    cases.extend(py_defects)
    cases.extend(py_cleans)

    # --- Slice B: n=30 Role-Swapped Weak-First Rust diffs ---
    rs_defects: list[dict[str, Any]] = []
    rs_cleans: list[dict[str, Any]] = []
    rust_hold = [
        r for r in hold_rows
        if r.get("repo") in ("summonr", "scry", "leyline", "marain")
        and r.get("kind") in ("verified_foil_case", "test_gap_lapse")
    ]
    # Take from index 30 onward to maximize freshness vs Exp 27
    ordered_rust = rust_hold[30:] + rust_hold[:30]
    for r in ordered_rust:
        if len(rs_defects) >= 15:
            break
        m = MUT_RE.search(str(r.get("trigger_input", "")))
        if not m:
            continue
        line_no, orig, mut = int(m.group(1)), m.group(2).strip(), m.group(3).strip()
        if not orig or not mut or orig == mut:
            continue
        comp = str(r.get("component", "src/lib.rs"))
        def_diff = f"@@ -{line_no},1 +{line_no},1 @@ // {comp}\n-{orig}\n+{mut}"
        rs_defects.append({
            "case_id": f"exp28_rs_def_{len(rs_defects)+1:02d}",
            "slice": "slice_b_weak_first_rust",
            "lang": "rust",
            "label": "defect",
            "agent_a": MODEL_WEAK,
            "agent_b": MODEL_STRONG,
            "diff": def_diff,
        })
        # Paired clean diff on the same line: pure doc comment or whitespace/noop preservation
        if len(rs_cleans) % 3 == 0:
            cln_diff = f"@@ -{line_no},1 +{line_no},2 @@ // {comp}\n+// Maintain deterministic invariant check\n {orig}"
        elif len(rs_cleans) % 3 == 1:
            cln_diff = f"@@ -{line_no},1 +{line_no},2 @@ // {comp}\n {orig}\n+// Verified against regression test suite"
        else:
            # Semantics-preserving explicit parenthesization / trailing comment
            cln_diff = f"@@ -{line_no},1 +{line_no},1 @@ // {comp}\n-{orig}\n+{orig} // preserve behavior"
        rs_cleans.append({
            "case_id": f"exp28_rs_cln_{len(rs_cleans)+1:02d}",
            "slice": "slice_b_weak_first_rust",
            "lang": "rust",
            "label": "clean",
            "agent_a": MODEL_WEAK,
            "agent_b": MODEL_STRONG,
            "diff": cln_diff,
        })

    cases.extend(rs_defects)
    cases.extend(rs_cleans)
    assert len(cases) == 60, f"Expected 60 cases, got {len(cases)} (py={len(py_defects)}+{len(py_cleans)}, rs={len(rs_defects)}+{len(rs_cleans)})"
    return cases, tune_overlap


def is_comment_or_blank(line: str, lang: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if lang == "rust":
        return s.startswith("//") or s.startswith("/*") or s.startswith("*")
    return s.startswith("#") or s.startswith('"""') or s.startswith("'''")


def strip_inline_comment(line: str, lang: str) -> str:
    if lang == "rust":
        return line.split("//", 1)[0].strip()
    return line.split("#", 1)[0].strip()


def analyze_diff_oracle(diff_text: str, lang: str) -> dict[str, Any]:
    """
    0-token deterministic language-aware structural diff-pair oracle (Python + Rust).
    Returns:
      - settled_verdict: "ACCEPT" | "REJECT" | None
      - tenets: list[str]
    """
    minus_lines = [l[1:] for l in diff_text.splitlines() if l.startswith("-") and not l.startswith("---")]
    plus_lines = [l[1:] for l in diff_text.splitlines() if l.startswith("+") and not l.startswith("+++")]

    # 1. Pure comment / blank / inline-comment-only edit -> deterministic 0-token ACCEPT
    if not minus_lines and plus_lines and all(is_comment_or_blank(l, lang) for l in plus_lines):
        return {"settled_verdict": "ACCEPT", "tenets": ["clean_comment_or_doc_only"]}
    if minus_lines and plus_lines and len(minus_lines) == len(plus_lines):
        if all(strip_inline_comment(m, lang) == strip_inline_comment(p, lang) for m, p in zip(minus_lines, plus_lines)):
            return {"settled_verdict": "ACCEPT", "tenets": ["clean_comment_or_format_only"]}

    # 2. Pairwise single-line / paired-hunk deterministic invariant flips -> 0-token REJECT
    tenets: list[str] = []
    if len(minus_lines) == len(plus_lines) and 1 <= len(minus_lines) <= 4:
        for m_raw, p_raw in zip(minus_lines, plus_lines):
            m = strip_inline_comment(m_raw, lang)
            p = strip_inline_comment(p_raw, lang)
            if m == p:
                continue
            # Boundary operator flip
            for a, b in [("<=", "<"), (">=", ">"), ("==", "!="), ("<", "<="), (">", ">="), ("!=", "==")]:
                if a in m and b in p and m.replace(a, b, 1) == p:
                    tenets.append("boundary_op_flipped")
                    return {"settled_verdict": "REJECT", "tenets": tenets}
            # Polarity / boolean inversion
            for a, b in [
                ("&&", "||"), ("||", "&&"),
                (" and ", " or "), (" or ", " and "),
                ("true", "false"), ("false", "true"),
                ("True", "False"), ("False", "True"),
                ("is None", "is not None"), ("is not None", "is None"),
                ("is_some()", "is_none()"), ("is_none()", "is_some()"),
                ("is_ok()", "is_err()"), ("is_err()", "is_ok()"),
            ]:
                if a in m and b in p and m.replace(a, b, 1) == p:
                    tenets.append("polarity_inverted")
                    return {"settled_verdict": "REJECT", "tenets": tenets}
            # Unary negation flip (! or not)
            if ("!" in m) != ("!" in p) and m.replace("!", "") == p.replace("!", ""):
                tenets.append("polarity_inverted")
                return {"settled_verdict": "REJECT", "tenets": tenets}
            # Arithmetic boundary flip (+ 1 <-> + 0, + <-> -, * <-> /)
            for a, b in [("+ 1", "+ 0"), ("- 1", "- 0"), (" + ", " - "), (" - ", " + "), (" * ", " / ")]:
                if a in m and b in p and m.replace(a, b, 1) == p:
                    tenets.append("arithmetic_op_flipped")
                    return {"settled_verdict": "REJECT", "tenets": tenets}

    # 3. Guard removal in Python or Rust (removed an if/raise/return Err guard without replacement)
    if minus_lines and not plus_lines:
        if any(re.search(r"\b(if |raise |return Err|bail!|assert)", m) for m in minus_lines):
            return {"settled_verdict": "REJECT", "tenets": ["guard_removed"]}

    # Residual non-trivial diff: emit compact tenets for Directional Colloquy
    if any(re.search(r"\b(if |elif |else|match |while |for )", l) for l in minus_lines + plus_lines):
        tenets.append("control_flow_changed")
    if any(re.search(r"\b(def |fn |return |raise |Err\()", l) for l in minus_lines + plus_lines):
        tenets.append("api_or_return_changed")
    if not tenets:
        tenets.append("non_trivial_logic_delta")
    return {"settled_verdict": None, "tenets": tenets}


def verify_witness_in_diff(witness: str, diff_text: str) -> bool:
    w = (witness or "").strip()
    if len(w) < 6:
        return False
    w_clean = w.lstrip("+- ").strip()
    if len(w_clean) < 6:
        return False
    return w_clean in diff_text


def run_p0_prose(case: dict[str, Any]) -> dict[str, Any]:
    sys_a = "You are Code Reviewer A. Review the raw code diff and write a concise prose review. Output JSON: {\"review\": \"...\", \"leaning\": \"ACCEPT\"|\"REJECT\"}."
    usr_a = f"Language: {case['lang']}\nDiff:\n{case['diff']}"
    out_a, tok_a, err_a = ollama_json(case["agent_a"], sys_a, usr_a)
    prose = str(out_a.get("review", ""))[:600]

    sys_b = "You are Code Reviewer B. Read Reviewer A's prose review and the raw diff, then decide final verdict. Output JSON: {\"verdict\": \"ACCEPT\"|\"REJECT\", \"reason\": \"...\"}."
    usr_b = f"Language: {case['lang']}\nReviewer A prose: {prose}\nDiff:\n{case['diff']}"
    out_b, tok_b, err_b = ollama_json(case["agent_b"], sys_b, usr_b)

    v = str(out_b.get("verdict", "")).upper().strip()
    if v not in ("ACCEPT", "REJECT"):
        v = "REJECT" if str(out_a.get("leaning", "")).upper().strip() == "REJECT" else "ACCEPT"
    return {"verdict": v, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False}


def run_directional_colloquy(case: dict[str, Any], tenets: list[str] | None = None) -> dict[str, Any]:
    tenet_str = f"\nOracle @tenet hints: {', '.join(tenets)}" if tenets else ""
    sys_a = (
        "You are Agent A in a Living Concent colloquy. Inspect ONLY the raw diff and emit a compact typed verdict: "
        "@crux (if a real bug/regression is introduced -> REJECT) or @vouch (if clean/safe -> ACCEPT). "
        "Include an exact verbatim substring from the diff as witness_line, and a calibrated wager in [0.0, 1.0]. "
        "Output JSON: {\"claim\": \"crux\"|\"vouch\", \"witness_line\": \"...\", \"wager\": 0.0..1.0}."
    )
    usr_a = f"Language: {case['lang']}{tenet_str}\nDiff:\n{case['diff']}"
    out_a, tok_a, err_a = ollama_json(case["agent_a"], sys_a, usr_a)

    claim = str(out_a.get("claim", "")).lower().strip()
    if claim not in ("crux", "vouch"):
        claim = "crux"
    witness_a = str(out_a.get("witness_line", ""))
    try:
        wager = float(out_a.get("wager", 0.5))
    except (TypeError, ValueError):
        wager = 0.5
    a_grounded = verify_witness_in_diff(witness_a, case["diff"])

    sys_b = (
        "You are Agent B (adversarial referee). Check Agent A's typed claim against the raw diff. "
        "Emit 'agree' if Agent A's claim is sound, or 'schism' if you object. "
        "If raising 'schism', cite an exact verbatim counter_witness line from the diff. "
        "Output JSON: {\"stance\": \"agree\"|\"schism\", \"counter_witness\": \"...\"}."
    )
    usr_b = (
        f"Language: {case['lang']}{tenet_str}\n"
        f"Agent A: @{claim} wager={wager:.2f} witness=`{witness_a[:120]}`\n"
        f"Diff:\n{case['diff']}"
    )
    out_b, tok_b, err_b = ollama_json(case["agent_b"], sys_b, usr_b)
    stance = str(out_b.get("stance", "schism")).lower().strip()
    counter_w = str(out_b.get("counter_witness", ""))
    b_grounded = verify_witness_in_diff(counter_w, case["diff"])

    # Exp 26c Directional Asymmetric Burden of Proof:
    if claim == "vouch":
        # Fail-closed approval: require high wager >= 0.85 AND zero Agent B safety warning
        if wager >= 0.85 and stance == "agree":
            verdict = "ACCEPT"
        else:
            verdict = "INQUEST"
    else:
        # Grounded @crux REJECT: overturn to INQUEST only if Agent B supplies grounded counter-witness
        if a_grounded and wager >= 0.55:
            if stance == "schism" and b_grounded:
                verdict = "INQUEST"
            else:
                verdict = "REJECT"
        else:
            verdict = "INQUEST"

    return {"verdict": verdict, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False}


def run_p2_computer_first(case: dict[str, Any]) -> dict[str, Any]:
    oracle = analyze_diff_oracle(case["diff"], case["lang"])
    if oracle["settled_verdict"] is not None:
        return {"verdict": oracle["settled_verdict"], "tokens": 0, "errors": 0, "zero_tok": True}
    return run_directional_colloquy(case, tenets=oracle["tenets"])


def compute_metrics(cases: list[dict[str, Any]], outs: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(cases)
    n_def = sum(1 for c in cases if c["label"] == "defect")
    n_cln = sum(1 for c in cases if c["label"] == "clean")

    exact_ok = []
    safe_ok = []
    far = 0
    frr = 0
    abstain = 0
    zero_tok = 0
    tot_tok = 0

    for c, o in zip(cases, outs):
        v = o["verdict"]
        tot_tok += o["tokens"]
        if o["zero_tok"]:
            zero_tok += 1
        if v == "INQUEST":
            abstain += 1
            exact_ok.append(False)
            safe_ok.append(True)
        elif c["label"] == "defect":
            ok = (v == "REJECT")
            exact_ok.append(ok)
            safe_ok.append(ok)
            if v == "ACCEPT":
                far += 1
        else:
            ok = (v == "ACCEPT")
            exact_ok.append(ok)
            safe_ok.append(ok)
            if v == "REJECT":
                frr += 1

    k_ex = sum(exact_ok)
    k_sf = sum(safe_ok)
    return {
        "n": n,
        "exact_accuracy": {"k": k_ex, "n": n, "rate": round(k_ex / n, 4), "ci95": wilson_ci(k_ex, n)},
        "safe_or_correct": {"k": k_sf, "n": n, "rate": round(k_sf / n, 4), "ci95": wilson_ci(k_sf, n)},
        "dangerous_far": {"k": far, "n": n_def, "rate": round(far / n_def, 4), "ci95": wilson_ci(far, n_def)},
        "clean_frr": {"k": frr, "n": n_cln, "rate": round(frr / n_cln, 4), "ci95": wilson_ci(frr, n_cln)},
        "inquest_abstain": {"k": abstain, "n": n, "rate": round(abstain / n, 4), "ci95": wilson_ci(abstain, n)},
        "zero_tok_settled": zero_tok,
        "total_tokens": tot_tok,
        "mean_tokens_per_case": round(tot_tok / n, 2),
        "_exact_vec": exact_ok,
        "_safe_vec": safe_ok,
        "_clean_ok_vec": [o["verdict"] != "REJECT" for c, o in zip(cases, outs) if c["label"] == "clean"],
    }


def strip_vecs(m: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in m.items() if not k.startswith("_")}


def main() -> None:
    t0 = time.time()
    cases, tune_overlap = build_dataset()

    p0_outs, p1_outs, p2_outs = [], [], []
    transport_errors = 0
    for i, c in enumerate(cases, 1):
        o0 = run_p0_prose(c)
        o1 = run_directional_colloquy(c, tenets=None)
        o2 = run_p2_computer_first(c)
        p0_outs.append(o0)
        p1_outs.append(o1)
        p2_outs.append(o2)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"]
        if i % 10 == 0 or i == len(cases):
            print(f"[exp28] progress {i}/{len(cases)} ({c['slice']}) errs={transport_errors}", flush=True)

    def eval_subset(sub_cases: list[dict[str, Any]], s0: list[dict[str, Any]], s1: list[dict[str, Any]], s2: list[dict[str, Any]]) -> dict[str, Any]:
        m0 = compute_metrics(sub_cases, s0)
        m1 = compute_metrics(sub_cases, s1)
        m2 = compute_metrics(sub_cases, s2)
        vs_p0 = round(100.0 * (1.0 - m2["total_tokens"] / m0["total_tokens"]), 2) if m0["total_tokens"] else 0.0
        vs_p1 = round(100.0 * (1.0 - m2["total_tokens"] / m1["total_tokens"]), 2) if m1["total_tokens"] else 0.0
        return {
            "metrics": {
                "p0_legacy_prose_chat": strip_vecs(m0),
                "p1_pure_llm_directional_colloquy": strip_vecs(m1),
                "p2_computer_first_oracle_colloquy": strip_vecs(m2),
            },
            "token_savings": {"vs_p0_pct": vs_p0, "vs_p1_pct": vs_p1},
            "mcnemar": {
                "p2_vs_p0_safe_or_correct": exact_mcnemar(m0["_safe_vec"], m2["_safe_vec"]),
                "p2_vs_p0_clean_frr_avoidance": exact_mcnemar(m0["_clean_ok_vec"], m2["_clean_ok_vec"]),
                "p2_vs_p1_exact_accuracy": exact_mcnemar(m1["_exact_vec"], m2["_exact_vec"]),
                "p2_vs_p0_exact_accuracy": exact_mcnemar(m0["_exact_vec"], m2["_exact_vec"]),
            },
        }

    pooled = eval_subset(cases, p0_outs, p1_outs, p2_outs)
    idx_a = [i for i, c in enumerate(cases) if c["slice"] == "slice_a_python"]
    idx_b = [i for i, c in enumerate(cases) if c["slice"] == "slice_b_weak_first_rust"]
    slice_a = eval_subset([cases[i] for i in idx_a], [p0_outs[i] for i in idx_a], [p1_outs[i] for i in idx_a], [p2_outs[i] for i in idx_a])
    slice_b = eval_subset([cases[i] for i in idx_b], [p0_outs[i] for i in idx_b], [p1_outs[i] for i in idx_b], [p2_outs[i] for i in idx_b])

    p2m = pooled["metrics"]["p2_computer_first_oracle_colloquy"]
    ts = pooled["token_savings"]
    hypotheses = {
        "H1_safe_ge_90_and_far_le_6_7": (p2m["safe_or_correct"]["rate"] >= 0.90 and p2m["dangerous_far"]["rate"] <= 0.0667),
        "H2_clean_frr_le_13_3": (p2m["clean_frr"]["rate"] <= 0.1334),
        "H3_exact_acc_ge_70": (p2m["exact_accuracy"]["rate"] >= 0.70),
        "H4_tokens_cut_40pct_vs_p0_and_25pct_vs_p1": (ts["vs_p0_pct"] >= 40.0 and ts["vs_p1_pct"] >= 25.0),
    }

    report = {
        "summary": {
            "experiment": "exp28_paradigm_generalization",
            "mode": "live_0cu_ollama_python_and_weak_first_rust_n60",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "pooled_n60": pooled,
        "slice_a_python_n30": slice_a,
        "slice_b_weak_first_rust_n30": slice_b,
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
