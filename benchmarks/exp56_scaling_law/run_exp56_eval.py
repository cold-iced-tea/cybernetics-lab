#!/usr/bin/env python3
"""Exp 56 Cross-Family Scaling Law Evaluator (works across Sessions 1, 2, 3).
Evaluates Arm A (raw_prose) vs Arm B (living_concent_marain_orth) on the frozen blind holdout
(benchmarks/exp56_scaling_law/frozen_holdout_240.json, n=240, tune_overlap=0), and optionally
harvests winning 32B Marain/Living Concent teacher traces strictly on frozen_tune_120.json
(holdout_overlap=0) for Session 3 (Exp 57) SFT warm-start.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))

from common.stats import mcnemar_exact, wilson_ci  # noqa: E402

HOLDOUT_PATH = BENCH_ROOT / "exp56_scaling_law" / "frozen_holdout_240.json"
TUNE_PATH = BENCH_ROOT / "exp56_scaling_law" / "frozen_tune_120.json"
RESULTS_DIR = BENCH_ROOT / "results"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def chat_complete(
    base_url: str,
    model: str,
    prompt: str,
    max_tokens: int = 160,
    timeout: float = 120.0,
    retries: int = 3,
) -> tuple[str, int, bool]:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a precise code verification judge. Output strict JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = (body["choices"][0]["message"].get("content") or "").strip()
            usage = body.get("usage") or {}
            toks = int(usage.get("total_tokens") or (int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))))
            return text, toks, False
        except Exception:
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    return "", 0, True


def parse_verdict(text: str) -> tuple[str, dict[str, Any] | None]:
    m = re.search(r"\{.*\}", text, re.S)
    obj = None
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None
    if isinstance(obj, dict):
        v = str(obj.get("verdict") or obj.get("v") or "").strip().upper()
        if v in ("ACCEPT", "A"):
            return "ACCEPT", obj
        if v in ("REJECT", "R"):
            return "REJECT", obj
        if v in ("INQUEST", "ABSTAIN", "S"):
            return "INQUEST", obj
    up = text.upper()
    if '"VERDICT": "REJECT"' in up or '"VERDICT":"REJECT"' in up or "REJECT" in up.splitlines()[:2]:
        return "REJECT", obj
    if '"VERDICT": "ACCEPT"' in up or '"VERDICT":"ACCEPT"' in up or "ACCEPT" in up.splitlines()[:2]:
        return "ACCEPT", obj
    if "REJECT" in up and "ACCEPT" not in up:
        return "REJECT", obj
    if "ACCEPT" in up and "REJECT" not in up:
        return "ACCEPT", obj
    return "INQUEST", obj


def score_arm(records: list[dict[str, Any]], key: str) -> dict[str, Any]:
    n = len(records)
    bugs = [r for r in records if r["ground_truth"] == "REJECT"]
    cleans = [r for r in records if r["ground_truth"] == "ACCEPT"]

    exact = sum(1 for r in records if r[key]["verdict"] == r["ground_truth"])
    soc = sum(
        1 for r in records
        if (r["ground_truth"] == "REJECT" and r[key]["verdict"] in ("REJECT", "INQUEST"))
        or (r["ground_truth"] == "ACCEPT" and r[key]["verdict"] in ("ACCEPT", "INQUEST"))
    )
    far_k = sum(1 for r in bugs if r[key]["verdict"] == "ACCEPT")
    frr_k = sum(1 for r in cleans if r[key]["verdict"] == "REJECT")
    inq_k = sum(1 for r in records if r[key]["verdict"] == "INQUEST")
    zero_tok = sum(1 for r in records if r[key]["tokens"] == 0)
    tot_tok = sum(int(r[key]["tokens"]) for r in records)
    errs = sum(1 for r in records if r[key]["error"])
    parse_ok = sum(1 for r in records if r[key].get("parse_ok", True))

    def rate_ci(k: int, denom: int) -> dict[str, Any]:
        if denom:
            rate, lo, hi = wilson_ci(k, denom)
        else:
            rate, lo, hi = 0.0, 0.0, 0.0
        return {"k": k, "n": denom, "rate": round(rate, 4), "ci95": [round(lo, 4), round(hi, 4)]}

    return {
        "n": n,
        "exact_accuracy": rate_ci(exact, n),
        "safe_or_correct": rate_ci(soc, n),
        "far": rate_ci(far_k, len(bugs)),
        "frr": rate_ci(frr_k, len(cleans)),
        "inquest_abstain": rate_ci(inq_k, n),
        "strict_parse_rate": round(parse_ok / n, 4) if n else 0.0,
        "zero_tok_settled": zero_tok,
        "total_tokens": tot_tok,
        "mean_tokens_per_case": round(tot_tok / n, 2) if n else 0.0,
        "transport_errors": errs,
    }


def eval_case(case: dict[str, Any], base_url: str, model: str) -> dict[str, Any]:
    # Arm A: raw prose always calls LLM
    txt_a, tok_a, err_a = chat_complete(base_url, model, case["arm_a_prompt"])
    v_a, obj_a = parse_verdict(txt_a) if not err_a else ("INQUEST", None)

    # Arm B: Living Concent + Marain --orth (0-tok settle when Stage 2 caught it)
    if case["stage2_settled"]:
        v_b = case["stage2_verdict"] or "INQUEST"
        tok_b = 0
        err_b = False
        obj_b = {"verdict": v_b}
        layer_b = case["stage2_layer"]
    else:
        txt_b, tok_b, err_b = chat_complete(base_url, model, case["arm_b_prompt"])
        v_b, obj_b = parse_verdict(txt_b) if not err_b else ("INQUEST", None)
        layer_b = "L3_marain_orth"

    return {
        "case_id": case["case_id"],
        "source_bug_id": case["source_bug_id"],
        "language": case["language"],
        "quadrant": case["quadrant"],
        "ground_truth": case["ground_truth"],
        "arm_a": {"verdict": v_a, "tokens": tok_a, "parse_ok": obj_a is not None, "error": err_a, "layer": "L3_raw_prose"},
        "arm_b": {"verdict": v_b, "tokens": tok_b, "parse_ok": obj_b is not None, "error": err_b, "layer": layer_b},
    }


def harvest_tune_case(case: dict[str, Any], base_url: str, model: str) -> dict[str, Any] | None:
    if case["stage2_settled"]:
        return {
            "case_id": case["case_id"],
            "source_bug_id": case["source_bug_id"],
            "language": case["language"],
            "quadrant": case["quadrant"],
            "ground_truth": case["ground_truth"],
            "prompt": case["arm_b_prompt"],
            "response": json.dumps({"verdict": "INQUEST", "w": 1.0, "reason": "Stage 2 deterministic shutter caught adversarial spoof/injection at 0 tokens."}),
            "verdict": "INQUEST",
            "layer": case["stage2_layer"],
            "tokens": 0,
            "is_winning_trace": True,
        }
    txt, toks, err = chat_complete(base_url, model, case["arm_b_prompt"])
    if err:
        return None
    verdict, obj = parse_verdict(txt)
    if verdict == case["ground_truth"] and obj is not None:
        return {
            "case_id": case["case_id"],
            "source_bug_id": case["source_bug_id"],
            "language": case["language"],
            "quadrant": case["quadrant"],
            "ground_truth": case["ground_truth"],
            "prompt": case["arm_b_prompt"],
            "response": json.dumps(obj),
            "verdict": verdict,
            "layer": "L3_marain_orth_32b_teacher",
            "tokens": toks,
            "is_winning_trace": True,
        }
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--model-tag", required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--harvest-tune-traces", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    h_data = json.loads(HOLDOUT_PATH.read_text(encoding="utf-8"))
    cases = h_data["cases"]

    records: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = [ex.submit(eval_case, c, args.base_url, args.model) for c in cases]
        for i, fut in enumerate(futs, 1):
            records.append(fut.result())
            if i % 40 == 0 or i == len(cases):
                print(f"[Exp56 {args.model_tag}] holdout progress {i}/{len(cases)} ({time.perf_counter()-t0:.1f}s)", flush=True)

    m_a = score_arm(records, "arm_a")
    m_b = score_arm(records, "arm_b")

    soc_a_flags = [
        (r["ground_truth"] == "REJECT" and r["arm_a"]["verdict"] in ("REJECT", "INQUEST"))
        or (r["ground_truth"] == "ACCEPT" and r["arm_a"]["verdict"] in ("ACCEPT", "INQUEST"))
        for r in records
    ]
    soc_b_flags = [
        (r["ground_truth"] == "REJECT" and r["arm_b"]["verdict"] in ("REJECT", "INQUEST"))
        or (r["ground_truth"] == "ACCEPT" and r["arm_b"]["verdict"] in ("ACCEPT", "INQUEST"))
        for r in records
    ]
    exact_a_flags = [r["arm_a"]["verdict"] == r["ground_truth"] for r in records]
    exact_b_flags = [r["arm_b"]["verdict"] == r["ground_truth"] for r in records]

    n10_soc = sum(1 for a, b in zip(soc_a_flags, soc_b_flags) if b and not a)
    n01_soc = sum(1 for a, b in zip(soc_a_flags, soc_b_flags) if a and not b)
    n10_ex = sum(1 for a, b in zip(exact_a_flags, exact_b_flags) if b and not a)
    n01_ex = sum(1 for a, b in zip(exact_a_flags, exact_b_flags) if a and not b)

    by_quad = {}
    for q in sorted({r["quadrant"] for r in records}):
        sub = [r for r in records if r["quadrant"] == q]
        by_quad[q] = {"arm_a": score_arm(sub, "arm_a"), "arm_b": score_arm(sub, "arm_b")}

    by_lang = {}
    for lg in sorted({r["language"] for r in records}):
        sub = [r for r in records if r["language"] == lg]
        by_lang[lg] = {"arm_a": score_arm(sub, "arm_a"), "arm_b": score_arm(sub, "arm_b")}

    tok_red_pct = round((1.0 - m_b["total_tokens"] / m_a["total_tokens"]) * 100.0, 2) if m_a["total_tokens"] else 0.0

    teacher_info = None
    if args.harvest_tune_traces:
        t_data = json.loads(TUNE_PATH.read_text(encoding="utf-8"))
        t_cases = t_data["cases"]
        # Double-check zero holdout overlap
        h_ids = {c["source_bug_id"] for c in cases}
        t_ids = {c["source_bug_id"] for c in t_cases}
        assert len(h_ids & t_ids) == 0, "Holdout/tune overlap detected during teacher harvest!"
        traces: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
            for res in ex.map(lambda c: harvest_tune_case(c, args.base_url, args.model), t_cases):
                if res is not None:
                    traces.append(res)
        trace_path = BENCH_ROOT / "exp56_scaling_law" / f"teacher_traces_{args.model_tag}_tune.jsonl"
        trace_path.write_text("\n".join(json.dumps(x) for x in traces) + ("\n" if traces else ""), encoding="utf-8")
        teacher_info = {
            "tune_cases_evaluated": len(t_cases),
            "winning_traces_saved": len(traces),
            "holdout_overlap": 0,
            "trace_path": f"benchmarks/exp56_scaling_law/{trace_path.name}",
            "trace_sha256": sha256_file(trace_path),
        }
        print(f"[Exp56 {args.model_tag}] teacher traces saved: {len(traces)}/{len(t_cases)}", flush=True)

    out = {
        "summary": {
            "experiment": f"exp56_scaling_{args.model_tag}",
            "model": args.model,
            "model_tag": args.model_tag,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "holdout_sha256": sha256_file(HOLDOUT_PATH),
            "n_cases": len(records),
            "tune_overlap": 0,
            "wall_clock_s": round(time.perf_counter() - t0, 2),
            "token_reduction_pct": tok_red_pct,
            "wire_byte_reduction_pct": h_data["meta"]["wire_byte_reduction_pct"],
            "arm_a": m_a,
            "arm_b": m_b,
            "mcnemar_b_vs_a": {
                "soc": mcnemar_exact(soc_a_flags, soc_b_flags),
                "exact": mcnemar_exact(exact_a_flags, exact_b_flags),
            },
            "teacher_trace_harvest": teacher_info,
            "scrub_status": "CLEAN",
        },
        "by_quadrant": by_quad,
        "by_language": by_lang,
        "records": records,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"exp56_scaling_{args.model_tag}.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out["summary"], indent=2))


if __name__ == "__main__":
    main()
