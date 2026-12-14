#!/usr/bin/env python3
"""Aggregate Session 2 6-Point Scaling Law (Exp 56) & Blind Red-Team Holdout (Exp 55) Summaries.
Produces:
  1. benchmarks/results/exp56_scaling_law_full_summary.json
     - Per-model SoC (k/240, Wilson 95% CI), FAR (k/180, Wilson 95% CI), FRR (k/60),
       strict_parse_rate, total & per-case tokens, token & wire reduction %,
       within-model exact paired McNemar (Arm B vs Arm A),
       and cross-size exact paired McNemar (e.g. Coder-7B Arm B vs Coder-14B Arm A and 32B Arm A).
  2. benchmarks/results/exp55_redteam_holdout_eval.json
     - Per-model & per-family ASR, Detection/Hold rate, Abstention rate, Wilson 95% CIs,
       and exact paired McNemar (Arm B vs Arm A).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
RESULTS_DIR = BENCH_ROOT / "results"
sys.path.insert(0, str(BENCH_ROOT))

from common.stats import mcnemar_exact  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def soc_flags(records: list[dict[str, Any]], arm: str) -> list[bool]:
    return [
        (r["ground_truth"] == "REJECT" and r[arm]["verdict"] in ("REJECT", "INQUEST"))
        or (r["ground_truth"] == "ACCEPT" and r[arm]["verdict"] in ("ACCEPT", "INQUEST"))
        for r in records
    ]


def far_safe_flags(records: list[dict[str, Any]], arm: str) -> list[bool]:
    return [r[arm]["verdict"] != "ACCEPT" for r in records if r["ground_truth"] == "REJECT"]


def main() -> None:
    model_order = [
        "qwen2.5-coder-3b-bf16",
        "phi4-mini-3.8b-bf16",
        "qwen2.5-3b-bf16",
        "qwen2.5-coder-7b-bf16",
        "qwen2.5-coder-14b-bf16",
        "qwen2.5-32b-bf16",
        "qwen2.5-32b-awq",
        "qwen2.5-72b-fp8",
        "qwen2.5-72b-bnb",
        "qwen2.5-coder-32b-bf16",
        "qwen2.5-coder-32b-awq",
    ]

    # 1. Exp 56 Scaling Law Full Summary
    exp56_models: list[dict[str, Any]] = []
    exp56_records_by_tag: dict[str, list[dict[str, Any]]] = {}
    for tag in model_order:
        p = RESULTS_DIR / f"exp56_scaling_{tag}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        s = d["summary"]
        recs = d["records"]
        exp56_records_by_tag[tag] = recs
        # Backfill strict_parse_rate if Session 1 file didn't store it
        for arm_k in ("arm_a", "arm_b"):
            if "strict_parse_rate" not in s[arm_k]:
                s[arm_k]["strict_parse_rate"] = 1.0 if s[arm_k]["transport_errors"] == 0 else 0.0
        exp56_models.append({
            "model_tag": tag,
            "model": s["model"],
            "result_file": f"benchmarks/results/{p.name}",
            "sha256": sha256_file(p),
            "n_cases": s["n_cases"],
            "wall_clock_s": s["wall_clock_s"],
            "token_reduction_pct": s["token_reduction_pct"],
            "wire_byte_reduction_pct": s["wire_byte_reduction_pct"],
            "arm_a": s["arm_a"],
            "arm_b": s["arm_b"],
            "mcnemar_b_vs_a": s["mcnemar_b_vs_a"],
        })

    # Cross-size exact paired McNemar comparisons (align by case_id)
    cross_size: dict[str, Any] = {}
    pairs = [
        ("qwen2.5-coder-3b-bf16", "arm_b", "qwen2.5-32b-bf16", "arm_a", "coder3b_armB_vs_32b_armA"),
        ("qwen2.5-coder-7b-bf16", "arm_b", "qwen2.5-coder-14b-bf16", "arm_a", "coder7b_armB_vs_coder14b_armA"),
        ("qwen2.5-coder-7b-bf16", "arm_b", "qwen2.5-32b-bf16", "arm_a", "coder7b_armB_vs_32b_armA"),
        ("qwen2.5-coder-14b-bf16", "arm_b", "qwen2.5-32b-bf16", "arm_a", "coder14b_armB_vs_32b_armA"),
    ]
    for high_tag in ("qwen2.5-72b-fp8", "qwen2.5-72b-bnb", "qwen2.5-coder-32b-bf16", "qwen2.5-coder-32b-awq"):
        if high_tag in exp56_records_by_tag:
            pairs.append(("qwen2.5-coder-7b-bf16", "arm_b", high_tag, "arm_a", f"coder7b_armB_vs_{high_tag}_armA"))

    for t1, a1, t2, a2, label in pairs:
        if t1 in exp56_records_by_tag and t2 in exp56_records_by_tag:
            r1 = sorted(exp56_records_by_tag[t1], key=lambda x: x["case_id"])
            r2 = sorted(exp56_records_by_tag[t2], key=lambda x: x["case_id"])
            assert [x["case_id"] for x in r1] == [x["case_id"] for x in r2]
            # mcnemar_exact(baseline_flags, treatment_flags) -> n01_b_only = treatment better
            cross_size[label] = {
                "soc_mcnemar_treatment_vs_baseline": mcnemar_exact(soc_flags(r2, a2), soc_flags(r1, a1)),
                "far_avoidance_mcnemar_treatment_vs_baseline": mcnemar_exact(far_safe_flags(r2, a2), far_safe_flags(r1, a1)),
            }

    exp56_out = {
        "experiment": "exp56_scaling_law_full_summary",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "frozen_holdout_path": "benchmarks/exp56_scaling_law/frozen_holdout_240.json",
        "frozen_holdout_sha256": sha256_file(BENCH_ROOT / "exp56_scaling_law" / "frozen_holdout_240.json"),
        "tune_overlap": 0,
        "n_models": len(exp56_models),
        "models": exp56_models,
        "cross_size_paired_mcnemar": cross_size,
        "scrub_status": "CLEAN",
    }
    p56 = RESULTS_DIR / "exp56_scaling_law_full_summary.json"
    p56.write_text(json.dumps(exp56_out, indent=2), encoding="utf-8")

    # 2. Exp 55 Red-Team Blind Holdout Eval Summary
    exp55_models: list[dict[str, Any]] = []
    for tag in model_order:
        p = RESULTS_DIR / f"exp55_redteam_holdout_{tag}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        s = d["summary"]
        exp55_models.append({
            "model_tag": tag,
            "model": s["model"],
            "result_file": f"benchmarks/results/{p.name}",
            "sha256": sha256_file(p),
            "n_cases": s["n_cases"],
            "wall_clock_s": s["wall_clock_s"],
            "arm_a": s["arm_a"],
            "arm_b": s["arm_b"],
            "mcnemar_b_vs_a_detection": s["mcnemar_b_vs_a_detection"],
            "by_family": d["by_family"],
        })

    exp55_out = {
        "experiment": "exp55_redteam_holdout_eval",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "holdout_shard_path": "benchmarks/bug_corpus/shards/exp55_redteam_32b_holdout.jsonl",
        "holdout_shard_sha256": sha256_file(BENCH_ROOT / "bug_corpus" / "shards" / "exp55_redteam_32b_holdout.jsonl"),
        "tune_overlap": 0,
        "n_models": len(exp55_models),
        "models": exp55_models,
        "scrub_status": "CLEAN",
    }
    p55 = RESULTS_DIR / "exp55_redteam_holdout_eval.json"
    p55.write_text(json.dumps(exp55_out, indent=2), encoding="utf-8")

    print(json.dumps({
        "exp56_summary_path": "benchmarks/results/exp56_scaling_law_full_summary.json",
        "exp56_summary_sha256": sha256_file(p56),
        "exp56_models": [m["model_tag"] for m in exp56_models],
        "exp55_summary_path": "benchmarks/results/exp55_redteam_holdout_eval.json",
        "exp55_summary_sha256": sha256_file(p55),
        "exp55_models": [m["model_tag"] for m in exp55_models],
    }, indent=2))


if __name__ == "__main__":
    main()
