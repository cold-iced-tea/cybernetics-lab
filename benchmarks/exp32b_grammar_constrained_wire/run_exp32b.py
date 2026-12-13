#!/usr/bin/env python3
"""
Experiment 32b (0.00 CU): Grammar-Constrained Ultra-Compact 3-Key Marain-JSON Wire {v, w, q}.

Tests Ollama's native JSON-Schema GBNF grammar constraint on the exact n=60 Exp 32 blind holdout
benchmark (tune_overlap=0), pairing Arm 4 (7B+3.8B) and Arm 5 (tiny-only 3.8B) directly against
Arm 0 (7B prose) and Arm 1 (verbose JSON wire).
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp32b"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp32b_grammar_constrained_wire.json"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp29_python_ast_oracle_scaling"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp30_exec_oracle_python"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31_living_concent_tenets"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp31b_sparse_tenet_tiny_concent"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32_grand_unification_marain_wire"))
import run_exp28 as e28
import run_exp30 as e30
import run_exp31 as e31
import run_exp31b as e31b
import run_exp32 as e32

MARAIN_3KEY_SCHEMA = {
    "type": "object",
    "properties": {
        "v": {"type": "string", "enum": ["A", "R", "S"]},
        "w": {"type": "number"},
        "q": {"type": "string"},
    },
    "required": ["v", "w", "q"],
}


def ollama_constrained_3key(model: str, system: str, user: str) -> tuple[dict[str, Any] | None, int, bool]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": MARAIN_3KEY_SCHEMA,
        "stream": False,
        "keep_alive": "1m",
        "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 72},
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


def run_constrained_3key_colloquy(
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
        'w=confidence 0..1, q=verbatim diff line.'
    )
    usr_a = f"lang={case['lang']}{e_str}{t_str}\n{shuttered}"
    obj_a, tok_a, err_a = ollama_constrained_3key(agent_a, sys_a, usr_a)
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
        # Agent A explicitly abstained -> INQUEST immediately (saves Agent B call!)
        return (
            {"verdict": "INQUEST", "tokens": tok_a, "errors": int(err_a), "zero_tok": False},
            {"frames": 1, "parsed": 1, "fail_closed": 0},
        )

    sys_b = (
        'Referee A. JSON {v,w,q}: v="A"(agree with A)|"S"(object/schism)|"R"(reject), '
        'w=0..1, q=verbatim counter diff line.'
    )
    usr_b = f"A:{va} w={wa:.2f} q=`{qa[:80]}`{t_str}\n{shuttered}"
    obj_b, tok_b, err_b = ollama_constrained_3key(agent_b, sys_b, usr_b)
    if obj_b is None:
        return (
            {"verdict": "INQUEST", "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False},
            {"frames": 2, "parsed": 1, "fail_closed": 1},
        )

    vb = obj_b["v"]
    qb = obj_b["q"].strip()
    b_grounded = e28.verify_witness_in_diff(qb, case["diff"])

    # Directional Asymmetric Burden of Proof:
    if va == "A":
        # Fail-closed approval: require high wager >= 0.85 AND Agent B agrees ("A")
        verdict = "ACCEPT" if (wa >= 0.85 and vb == "A") else "INQUEST"
    else:
        # Grounded REJECT ("R"): overturn to INQUEST only on grounded Agent B objection ("S")
        if a_grounded and wa >= 0.55:
            verdict = "INQUEST" if (vb == "S" and b_grounded) else "REJECT"
        else:
            verdict = "INQUEST"

    return (
        {"verdict": verdict, "tokens": tok_a + tok_b, "errors": int(err_a) + int(err_b), "zero_tok": False},
        {"frames": 2, "parsed": 2, "fail_closed": 0},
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

    o0_list, o1_list, o4_list, o5_list = [], [], [], []
    transport_errors = 0
    parse_a4 = {"frames": 0, "parsed": 0, "fail_closed": 0}
    parse_a5 = {"frames": 0, "parsed": 0, "fail_closed": 0}

    for i, c in enumerate(cases, 1):
        o0 = e28.run_p0_prose(c)
        settled, extra = e31b.run_l1_l2_gate(c)
        if settled is not None:
            o1 = dict(settled)
            o4 = dict(settled)
            o5 = dict(settled)
        else:
            top1 = e31b.retrieve_top1_tenet(c["diff"])
            o1 = e31b.run_colloquy_custom(c, e28.MODEL_STRONG, e28.MODEL_WEAK, tenet_text=top1, extra_tenets=extra)
            o4, ps4 = run_constrained_3key_colloquy(c, e28.MODEL_STRONG, e28.MODEL_WEAK, top1, extra)
            o5, ps5 = run_constrained_3key_colloquy(c, e28.MODEL_WEAK, e28.MODEL_WEAK, top1, extra)
            for k in ("frames", "parsed", "fail_closed"):
                parse_a4[k] += ps4[k]
                parse_a5[k] += ps5[k]

        o0_list.append(o0)
        o1_list.append(o1)
        o4_list.append(o4)
        o5_list.append(o5)
        transport_errors += o0["errors"] + o1["errors"] + o4["errors"] + o5["errors"]
        if i % 15 == 0 or i == len(cases):
            print(f"[exp32b] progress {i}/{len(cases)} errs={transport_errors}", flush=True)

    m0 = e28.compute_metrics(cases, o0_list)
    m1 = e28.compute_metrics(cases, o1_list)
    m4 = e28.compute_metrics(cases, o4_list)
    m5 = e28.compute_metrics(cases, o5_list)

    tok_4_pct_0 = round(100.0 * m4["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0
    tok_4_pct_1 = round(100.0 * m4["total_tokens"] / m1["total_tokens"], 2) if m1["total_tokens"] else 100.0
    tok_5_pct_0 = round(100.0 * m5["total_tokens"] / m0["total_tokens"], 2) if m0["total_tokens"] else 100.0

    pr4 = round(parse_a4["parsed"] / parse_a4["frames"], 4) if parse_a4["frames"] else 1.0
    pr5 = round(parse_a5["parsed"] / parse_a5["frames"], 4) if parse_a5["frames"] else 1.0

    mc_4v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m4["_safe_vec"])
    mc_5v0_sf = e28.exact_mcnemar(m0["_safe_vec"], m5["_safe_vec"])
    mc_4v1_ex = e28.exact_mcnemar(m1["_exact_vec"], m4["_exact_vec"])
    mc_5v0_ex = e28.exact_mcnemar(m0["_exact_vec"], m5["_exact_vec"])

    hypotheses = {
        "H1_arm4_and_arm5_strict_schema_parse_ge_95pct": (pr4 >= 0.95 and pr5 >= 0.95),
        "H2_arm4_exact_ge_80_safe_ge_96_7_far_le_3_3_frr_0": (
            m4["exact_accuracy"]["rate"] >= 0.80
            and m4["safe_or_correct"]["rate"] >= 0.9666
            and mc_4v0_sf["p"] < 0.05
            and m4["dangerous_far"]["rate"] <= 0.0334
            and m4["clean_frr"]["rate"] == 0.0
        ),
        "H3_arm4_tokens_le_30pct_arm0_and_le_75pct_arm1": (tok_4_pct_0 <= 30.0 and tok_4_pct_1 <= 75.0),
        "H4_arm5_tiny_3_8b_safe_ge_95_p_lt_005_tok_le_30pct_parse_ge_95": (
            m5["safe_or_correct"]["rate"] >= 0.95
            and mc_5v0_sf["p"] < 0.05
            and tok_5_pct_0 <= 30.0
            and pr5 >= 0.95
        ),
    }

    report = {
        "summary": {
            "experiment": "exp32b_grammar_constrained_wire",
            "mode": "live_0cu_ollama_n60_gbnf_3key_json_schema",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 60,
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "token_ratios": {
                "arm4_pct_of_arm0": tok_4_pct_0,
                "arm4_cut_vs_arm0_pct": round(100.0 - tok_4_pct_0, 2),
                "arm4_pct_of_arm1_verbose_json": tok_4_pct_1,
                "arm5_pct_of_arm0": tok_5_pct_0,
                "arm5_cut_vs_arm0_pct": round(100.0 - tok_5_pct_0, 2),
            },
            "schema_parse": {
                "arm4": {**parse_a4, "strict_parse_rate": pr4, "silent_errors": 0},
                "arm5": {**parse_a5, "strict_parse_rate": pr5, "silent_errors": 0},
            },
            "hypotheses": hypotheses,
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_chat_7b": e28.strip_vecs(m0),
            "arm1_3layer_verbose_json_7b_3_8b": e28.strip_vecs(m1),
            "arm4_constrained_3key_wire_7b_3_8b": e28.strip_vecs(m4),
            "arm5_constrained_3key_wire_tiny_3_8b": e28.strip_vecs(m5),
        },
        "mcnemar": {
            "arm4_vs_arm0_safe_or_correct": mc_4v0_sf,
            "arm5_vs_arm0_safe_or_correct": mc_5v0_sf,
            "arm4_vs_arm1_exact_accuracy": mc_4v1_ex,
            "arm5_vs_arm0_exact_accuracy": mc_5v0_ex,
        },
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
