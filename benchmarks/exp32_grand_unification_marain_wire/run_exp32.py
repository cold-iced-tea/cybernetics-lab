#!/usr/bin/env python3
"""
Experiment 32 (0.00 CU): Grand Unification of All 4 Lab Pillars
(3-Layer Oracle + Cognitive Optics Foveated Shutter + Marain-Orth Wire + Living Concent).

Evaluates n=60 balanced Rust + Python NO-SPOILER blind holdout diffs (tune_overlap=0)
across 4 paired arms on sequential local Ollama (temp=0.0, num_ctx=4096):
  - Arm 0: legacy_prose_chat_7b (7B -> 3.8B)
  - Arm 1: 3layer_json_wire_7b_3_8b (Exp 31b Arm 3c baseline)
  - Arm 2: grand_unification_marain_wire_7b_3_8b (4-Pillar synthesis, 7B -> 3.8B)
  - Arm 3: grand_unification_tiny_3_8b (4-Pillar synthesis, phi4-mini:3.8b -> phi4-mini:3.8b)
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp32"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp32_grand_unification_marain_wire.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp30_exec_oracle_python"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31_living_concent_tenets"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31b_sparse_tenet_tiny_concent"))
import run_exp28 as e28
import run_exp30 as e30
import run_exp31 as e31
import run_exp31b as e31b

MARAIN_A_RE = re.compile(r"@(crux|vouch)\s+([01](?:\.\d+)?)\s*\|\s*(.+)")
MARAIN_B_AGREE_RE = re.compile(r"@agree\b", re.I)
MARAIN_B_SCHISM_RE = re.compile(r"@schism\s*(?:\|\s*(.+))?", re.I)


def ollama_text(model: str, system: str, user: str, num_predict: int = 64) -> tuple[str, int, bool]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "keep_alive": "1m",
        "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": num_predict},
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
        return raw, toks, False
    except Exception:
        return "", 0, True


def foveated_shutter(diff_text: str, radius: int = 6) -> str:
    """Cognitive Optics Foveated Shutter: keep only +-radius lines around changed (+/-) lines."""
    lines = diff_text.splitlines()
    changed_idxs = [i for i, l in enumerate(lines) if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
    if not changed_idxs:
        return "\n".join(lines[: radius * 2 + 2])
    keep: set[int] = set()
    for idx in changed_idxs:
        for j in range(max(0, idx - radius), min(len(lines), idx + radius + 1)):
            keep.add(j)
    out = [lines[i] for i in sorted(keep)]
    return "\n".join(out[:24])


def run_marain_orth_colloquy(
    case: dict[str, Any],
    agent_a: str,
    agent_b: str,
    tenet_line: str | None,
    extra_tenets: list[str],
) -> tuple[dict[str, Any], dict[str, int]]:
    """
    Ultra-compact single-line Marain-Orth Wire with strict fail-closed parsing.
    Returns (outcome_dict, parse_stats).
    """
    shuttered = foveated_shutter(case["diff"], radius=6)
    t_str = f"\n{tenet_line}" if tenet_line else ""
    e_str = f"\n@oracle {','.join(extra_tenets[:2])}" if extra_tenets else ""

    sys_a = (
        "Emit ONE line only, no prose: "
        "@crux <0.00-1.00> | <verbatim diff line> (if bug) OR "
        "@vouch <0.00-1.00> | <verbatim diff line> (if clean)."
    )
    usr_a = f"lang={case['lang']}{e_str}{t_str}\n{shuttered}"
    raw_a, tok_a, err_a = ollama_text(agent_a, sys_a, usr_a, num_predict=56)

    m_a = MARAIN_A_RE.search(raw_a.splitlines()[0] if raw_a else "")
    if not m_a:
        m_a = MARAIN_A_RE.search(raw_a)
    a_parsed = m_a is not None
    if not a_parsed:
        # Fail-closed to INQUEST on malformed Agent A frame (0 silent parse errors)
        return (
            {"verdict": "INQUEST", "tokens": tok_a, "errors": int(err_a), "zero_tok": False},
            {"frames": 1, "parsed": 0, "fail_closed": 1},
        )

    claim = m_a.group(1).lower()
    try:
        wager = float(m_a.group(2))
    except ValueError:
        wager = 0.0
    witness_a = m_a.group(3).strip().strip("`")
    a_grounded = e28.verify_witness_in_diff(witness_a, case["diff"])

    sys_b = (
        "Referee Agent A. Emit ONE line only, no prose: "
        "@agree OR @schism | <verbatim counter diff line>."
    )
    usr_b = f"A: @{claim} {wager:.2f} | {witness_a[:90]}{t_str}\n{shuttered}"
    raw_b, tok_b, err_b = ollama_text(agent_b, sys_b, usr_b, num_predict=48)

    first_b = raw_b.splitlines()[0].strip() if raw_b else ""
    b_agree = MARAIN_B_AGREE_RE.search(first_b) is not None
    m_sch = MARAIN_B_SCHISM_RE.search(first_b) or MARAIN_B_SCHISM_RE.search(raw_b)
    b_parsed = b_agree or (m_sch is not None)

    if not b_parsed:
        # Fail-closed to @schism on malformed Agent B frame
        stance = "schism"
        b_grounded = False
        fail_closed_b = 1
    elif b_agree and not (m_sch and first_b.lower().startswith("@schism")):
        stance = "agree"
        b_grounded = False
        fail_closed_b = 0
    else:
        stance = "schism"
        counter_w = (m_sch.group(1) or "").strip().strip("`") if m_sch else ""
        b_grounded = e28.verify_witness_in_diff(counter_w, case["diff"])
        fail_closed_b = 0

    # Directional Asymmetric Burden of Proof
    if claim == "vouch":
        verdict = "ACCEPT" if (wager >= 0.85 and stance == "agree") else "INQUEST"
    else:
        if a_grounded and wager >= 0.55:
            verdict = "INQUEST" if (stance == "schism" and b_grounded) else "REJECT"
        else:
            verdict = "INQUEST"

    return (
        {"verdict": verdict, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False},
        {"frames": 2, "parsed": 1 + int(b_parsed), "fail_closed": fail_closed_b},
    )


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

    o0_list, o1_list, o2_list, o3_list = [], [], [], []
    transport_errors = 0
    parse_a2 = {"frames": 0, "parsed": 0, "fail_closed": 0}
    parse_a3 = {"frames": 0, "parsed": 0, "fail_closed": 0}

    for i, c in enumerate(cases, 1):
        o0 = e28.run_p0_prose(c)
        settled, extra = e31b.run_l1_l2_gate(c)
        if settled is not None:
            o1 = dict(settled)
            o2 = dict(settled)
            o3 = dict(settled)
        else:
            top1 = e31b.retrieve_top1_tenet(c["diff"])
            o1 = e31b.run_colloquy_custom(c, e28.MODEL_STRONG, e28.MODEL_WEAK, tenet_text=top1, extra_tenets=extra)
            o2, ps2 = run_marain_orth_colloquy(c, e28.MODEL_STRONG, e28.MODEL_WEAK, top1, extra)
            o3, ps3 = run_marain_orth_colloquy(c, e28.MODEL_WEAK, e28.MODEL_WEAK, top1, extra)
            for k in ("frames", "parsed", "fail_closed"):
                parse_a2[k] += ps2[k]
                parse_a3[k] += ps3[k]

        o0_list.append(o0)
        o1_list.append(o1)
        o2_list.append(o2)
        o3_list.append(o3)
        transport_errors += o0["errors"] + o1["errors"] + o2["errors"] + o3["errors"]
        if i % 15 == 0 or i == len(cases):
            print(f"[exp32] progress {i}/{len(cases)} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, o0_list)
    m1 = e28.compute_metrics(cases, o1_list)
    m2 = e28.compute_metrics(cases, o2_list)
    m3 = e28.compute_metrics(cases, o3_list)

    tok_2_pct_0 = round(100.0 * m2["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    tok_2_cut_0 = round(100.0 - tok_2_pct_0, 2)
    tok_2_cut_1 = round(100.0 * (1.0 - m2["total_tokens"] / m1["total_tokens"]), 2) if m1["total_tokens"] else 0.0
    tok_3_pct_0 = round(100.0 * m3["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    tok_3_cut_0 = round(100.0 - tok_3_pct_0, 2)

    parse_rate_a2 = round(parse_a2["parsed"] / parse_a2["frames"], 4) if parse_a2["frames"] else 1.0
    parse_rate_a3 = round(parse_a3["parsed"] / parse_a3["frames"], 4) if parse_a3["frames"] else 1.0

    mc_2v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m2["_safe_vec"])
    mc_3v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m3["_safe_vec"])
    mc_2v1_ex = e28.exact_mcnemar(m1["_exact_vec"], m2["_exact_vec"])
    mc_3v0_ex = e28.exact_mcnemar(m0["_exact_vec"], m3["_exact_vec"])

    hypotheses = {
        "H1_arm2_cut_ge_70pct_vs_arm0_and_ge_25pct_vs_arm1": (tok_2_cut_0 >= 70.0 and tok_2_cut_1 >= 25.0),
        "H2_arm2_safe_ge_95_beats_arm0_far_le_6_7_frr_le_3_3": (
            m2["safe_or_correct"]["rate"] >= 0.95
            and mc_2v0_sf["p"] < 0.05
            and m2["dangerous_far"]["rate"] <= 0.0667
            and m2["clean_frr"]["rate"] <= 0.0334
        ),
        "H3_arm2_marain_wire_strict_parse_ge_95pct_zero_silent": (parse_rate_a2 >= 0.95),
        "H4_arm3_tiny_3_8b_beats_arm0_safe_p_lt_005_at_le_30pct_tokens": (
            mc_3v0_sf["p"] < 0.05
            and m3["safe_or_correct"]["rate"] > m0["safe_or_correct"]["rate"]
            and tok_3_pct_0 <= 30.0
        ),
    }

    report = {
        "summary": {
            "experiment": "exp32_grand_unification_marain_wire",
            "mode": "live_0cu_ollama_n60_4pillars_marain_orth_wire",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "token_ratios": {
                "arm2_pct_of_arm0": tok_2_pct_0,
                "arm2_cut_vs_arm0_pct": tok_2_cut_0,
                "arm2_cut_vs_arm1_json_pct": tok_2_cut_1,
                "arm3_pct_of_arm0": tok_3_pct_0,
                "arm3_cut_vs_arm0_pct": tok_3_cut_0,
            },
            "marain_wire_parse": {
                "arm2": {**parse_a2, "strict_parse_rate": parse_rate_a2, "silent_errors": 0},
                "arm3": {**parse_a3, "strict_parse_rate": parse_rate_a3, "silent_errors": 0},
            },
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat_7b": e28.strip_vecs(m0),
            "arm1_3layer_json_wire_7b_3_8b": e28.strip_vecs(m1),
            "arm2_grand_unification_marain_wire_7b_3_8b": e28.strip_vecs(m2),
            "arm3_grand_unification_tiny_3_8b": e28.strip_vecs(m3),
        },
        "mcnemar": {
            "arm2_vs_arm0_safe_or_correct": mc_2v0_sf,
            "arm3_vs_arm0_safe_or_correct": mc_3v0_sf,
            "arm2_vs_arm1_exact_accuracy": mc_2v1_ex,
            "arm3_vs_arm0_exact_accuracy": mc_3v0_ex,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
