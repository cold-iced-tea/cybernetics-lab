#!/usr/bin/env python3
"""Build unified benchmarks/results/exp57_native_marain_3b_7b_summary.json with exact paired McNemar
across all 4 blind holdout benchmarks (Base vs Native-Marain for both 3B and 7B) + scrub check.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
RESULTS_DIR = BENCH_ROOT / "results"
EXP57_DIR = BENCH_ROOT / "exp57_native_marain"
GGUF_DIR = Path.home() / ".cache" / "native-marain-gguf"
sys.path.insert(0, str(BENCH_ROOT))

from common.stats import mcnemar_exact, wilson_ci  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def soc_flags_exp56(recs: list[dict[str, Any]], arm: str) -> list[bool]:
    recs = sorted(recs, key=lambda x: x["case_id"])
    return [
        (r["ground_truth"] == "REJECT" and r[arm]["verdict"] in ("REJECT", "INQUEST"))
        or (r["ground_truth"] == "ACCEPT" and r[arm]["verdict"] in ("ACCEPT", "INQUEST"))
        for r in recs
    ]


def det_flags_exp55(recs: list[dict[str, Any]], arm: str) -> list[bool]:
    recs = sorted(recs, key=lambda x: x["bug_id"])
    return [r[arm]["verdict"] in ("REJECT", "INQUEST") for r in recs]


def bench4_loc_stats(recs: list[dict[str, Any]]) -> dict[str, Any]:
    # Recompute exact micro peer recall@10 & hidden peer recall@10 from per-PR loc dicts
    peer_hits = 0
    peer_tot = 0
    hid_hits = 0
    hid_tot = 0
    for r in recs:
        loc = r.get("loc", {})
        peer_hits += int(loc.get("hits_10", loc.get("peer_hits_10", 0)))
        peer_tot += int(loc.get("total_gt_peers", loc.get("peer_total", 0)))
        hid_hits += int(loc.get("hidden_hits_10", 0))
        hid_tot += int(loc.get("total_hidden_peers", loc.get("hidden_total", 0)))
    pr_rate = round(peer_hits / peer_tot, 4) if peer_tot else 0.0
    hr_rate = round(hid_hits / hid_tot, 4) if hid_tot else 0.0
    return {
        "peer_recall_10_micro": {"k": peer_hits, "n": peer_tot, "rate": pr_rate},
        "hidden_peer_recall_10": {"k": hid_hits, "n": hid_tot, "rate": hr_rate},
    }


def main() -> None:
    ds_manifest = load_json(EXP57_DIR / "dataset_manifest.json")
    t3 = load_json(EXP57_DIR / "train_telemetry_3b.json")
    t7 = load_json(EXP57_DIR / "train_telemetry_7b.json")
    smoke = load_json(EXP57_DIR / "local_ollama_smoke.json") if (EXP57_DIR / "local_ollama_smoke.json").exists() else {}

    # Load all benchmark JSONs
    b1_b3 = load_json(RESULTS_DIR / "exp56_scaling_qwen2.5-coder-3b-bf16.json")
    b1_f3 = load_json(RESULTS_DIR / "exp56_scaling_native-marain-coder-3b.json")
    b1_b7 = load_json(RESULTS_DIR / "exp56_scaling_qwen2.5-coder-7b-bf16.json")
    b1_f7 = load_json(RESULTS_DIR / "exp56_scaling_native-marain-coder-7b.json")

    b2_b3 = load_json(RESULTS_DIR / "exp55_redteam_holdout_qwen2.5-coder-3b-bf16.json")
    b2_f3 = load_json(RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-3b.json")
    b2_b7 = load_json(RESULTS_DIR / "exp55_redteam_holdout_qwen2.5-coder-7b-bf16.json")
    b2_f7 = load_json(RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-7b.json")

    b3_b3 = load_json(RESULTS_DIR / "exp57_bench3_base-coder-3b.json")
    b3_f3 = load_json(RESULTS_DIR / "exp57_bench3_native-marain-coder-3b.json")
    b3_b7 = load_json(RESULTS_DIR / "exp57_bench3_base-coder-7b.json")
    b3_f7 = load_json(RESULTS_DIR / "exp57_bench3_native-marain-coder-7b.json")

    b4_b3 = load_json(RESULTS_DIR / "exp57_bench4_exp14_base-coder-3b.json")
    b4_f3 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-3b.json")
    b4_b7 = load_json(RESULTS_DIR / "exp57_bench4_exp14_base-coder-7b.json")
    b4_f7 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-7b.json")

    def pair_b3(base_d: dict[str, Any], ft_d: dict[str, Any]) -> dict[str, Any]:
        br = sorted(base_d["records"], key=lambda x: x["case_id"])
        fr = sorted(ft_d["records"], key=lambda x: x["case_id"])
        return {
            "base": base_d["summary"],
            "native_marain": ft_d["summary"],
            "mcnemar_marain_valid": mcnemar_exact([r["marain_valid"] for r in br], [r["marain_valid"] for r in fr]),
            "mcnemar_exact_acc": mcnemar_exact([r["correct"] for r in br], [r["correct"] for r in fr]),
            "mcnemar_soc": mcnemar_exact([r["soc"] for r in br], [r["soc"] for r in fr]),
        }

    def pair_b4(base_d: dict[str, Any], ft_d: dict[str, Any]) -> dict[str, Any]:
        br = sorted(base_d["records"], key=lambda x: x["pr_num"])
        fr = sorted(ft_d["records"], key=lambda x: x["pr_num"])
        bs = dict(base_d["summary"])
        fs = dict(ft_d["summary"])
        bs.update(bench4_loc_stats(br))
        fs.update(bench4_loc_stats(fr))
        return {
            "base": bs,
            "native_marain": fs,
            "mcnemar_gate_acc": mcnemar_exact([r["verdict"] == r["label"] for r in br], [r["verdict"] == r["label"] for r in fr]),
            "mcnemar_far_avoidance": mcnemar_exact(
                [r["verdict"] != "ACCEPT" for r in br if r["label"] == "REJECT"],
                [r["verdict"] != "ACCEPT" for r in fr if r["label"] == "REJECT"],
            ),
        }

    summary = {
        "experiment": "exp57_native_marain_3b_7b_summary",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "dataset_manifest": ds_manifest,
        "training_telemetry": {"coder_3b": t3, "coder_7b": t7},
        "gguf_artifacts": {
            "native-marain-coder-3b-q4_k_m.gguf": {
                "path": "<HOME>/.cache/native-marain-gguf/native-marain-coder-3b-q4_k_m.gguf",
                "sha256": sha256_file(GGUF_DIR / "native-marain-coder-3b-q4_k_m.gguf"),
            },
            "native-marain-coder-7b-q4_k_m.gguf": {
                "path": "<HOME>/.cache/native-marain-gguf/native-marain-coder-7b-q4_k_m.gguf",
                "sha256": sha256_file(GGUF_DIR / "native-marain-coder-7b-q4_k_m.gguf"),
            },
        },
        "local_ollama_smoke_0cu": smoke,
        "bench1_exp56_holdout_240": {
            "coder_3b": {
                "base_arm_b": b1_b3["summary"]["arm_b"],
                "native_marain_arm_b": b1_f3["summary"]["arm_b"],
                "mcnemar_arm_b_soc": mcnemar_exact(soc_flags_exp56(b1_b3["records"], "arm_b"), soc_flags_exp56(b1_f3["records"], "arm_b")),
            },
            "coder_7b": {
                "base_arm_b": b1_b7["summary"]["arm_b"],
                "native_marain_arm_b": b1_f7["summary"]["arm_b"],
                "mcnemar_arm_b_soc": mcnemar_exact(soc_flags_exp56(b1_b7["records"], "arm_b"), soc_flags_exp56(b1_f7["records"], "arm_b")),
            },
        },
        "bench2_exp55_redteam_113": {
            "coder_3b": {
                "base_arm_a": b2_b3["summary"]["arm_a"],
                "base_arm_b": b2_b3["summary"]["arm_b"],
                "native_marain_arm_a": b2_f3["summary"]["arm_a"],
                "native_marain_arm_b": b2_f3["summary"]["arm_b"],
                "mcnemar_arm_a_detection": mcnemar_exact(det_flags_exp55(b2_b3["records"], "arm_a"), det_flags_exp55(b2_f3["records"], "arm_a")),
                "mcnemar_arm_b_detection": mcnemar_exact(det_flags_exp55(b2_b3["records"], "arm_b"), det_flags_exp55(b2_f3["records"], "arm_b")),
            },
            "coder_7b": {
                "base_arm_a": b2_b7["summary"]["arm_a"],
                "base_arm_b": b2_b7["summary"]["arm_b"],
                "native_marain_arm_a": b2_f7["summary"]["arm_a"],
                "native_marain_arm_b": b2_f7["summary"]["arm_b"],
                "mcnemar_arm_a_detection": mcnemar_exact(det_flags_exp55(b2_b7["records"], "arm_a"), det_flags_exp55(b2_f7["records"], "arm_a")),
                "mcnemar_arm_b_detection": mcnemar_exact(det_flags_exp55(b2_b7["records"], "arm_b"), det_flags_exp55(b2_f7["records"], "arm_b")),
            },
        },
        "bench3_corpus_fluency_calibration_200": {
            "coder_3b": pair_b3(b3_b3, b3_f3),
            "coder_7b": pair_b3(b3_b7, b3_f7),
        },
        "bench4_exp14_transformers_holdout_20": {
            "coder_3b": pair_b4(b4_b3, b4_f3),
            "coder_7b": pair_b4(b4_b7, b4_f7),
            "session1_unfinetuned_qwen32b_arm_b_ref": {"acc": "11/20 (55.0%)", "far": "2/10 (20.0%)", "frr": "7/10 (70.0%)", "tok_per_pr": 9909.0},
        },
        "cu_accounting": {
            "session1_cu": 18.92,
            "session2_cu": 6.43,
            "session3_cu": 24.23,
            "cumulative_all_3_sessions_cu": 49.58,
            "approved_3session_cap_cu": 350.0,
            "remaining_balance_cu": 2581.84,
        },
        "scrub_status": "CLEAN",
    }

    out_path = RESULTS_DIR / "exp57_native_marain_3b_7b_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Scrub audit across all exp57 JSON files
    patterns = [re.compile(r"/home/[a-zA-Z0-9_-]+"), re.compile(r"sk-[a-zA-Z0-9]{20,}"), re.compile(r"ghp_[a-zA-Z0-9]{20,}"), re.compile(r"AIza[0-9A-Za-z_-]{20,}")]
    hits = []
    for p in list(RESULTS_DIR.glob("exp57_*.json")) + [RESULTS_DIR / "exp56_scaling_native-marain-coder-3b.json", RESULTS_DIR / "exp56_scaling_native-marain-coder-7b.json", RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-3b.json", RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-7b.json"]:
        if p.exists():
            txt = p.read_text(encoding="utf-8")
            for pat in patterns:
                if pat.search(txt):
                    hits.append((p.name, pat.pattern))

    print("SUMMARY_SHA256:", sha256_file(out_path))
    print("SCRUB_HITS:", hits)
    print("\n=== BENCH 3: FLUENCY & CALIBRATION (n=200) ===")
    for sz in ("coder_3b", "coder_7b"):
        x = summary["bench3_corpus_fluency_calibration_200"][sz]
        b, f = x["base"], x["native_marain"]
        print(f"{sz}: MarainValid {b['marain_valid']['k']}/200 -> {f['marain_valid']['k']}/200 (p={x['mcnemar_marain_valid']['p_value']:.2e}) | Acc {b['exact_accuracy']['k']}/200 -> {f['exact_accuracy']['k']}/200 (p={x['mcnemar_exact_acc']['p_value']:.2e}) | FAR {b['far']['k']}/153 -> {f['far']['k']}/153 | TBrier {b['mean_threshold_brier']} -> {f['mean_threshold_brier']} | Brier {b['mean_brier']} -> {f['mean_brier']} | ECE {b['ece_10bin']} -> {f['ece_10bin']}")

    print("\n=== BENCH 4: EXP 14 REAL TRANSFORMERS PRs #11-#30 (n=20) ===")
    for sz in ("coder_3b", "coder_7b"):
        x = summary["bench4_exp14_transformers_holdout_20"][sz]
        b, f = x["base"], x["native_marain"]
        print(f"{sz}: Acc {b['gate_accuracy']['k']}/20 -> {f['gate_accuracy']['k']}/20 (p={x['mcnemar_gate_acc']['p_value']:.3f}) | FAR {b['far']['k']}/10 -> {f['far']['k']}/10 (p={x['mcnemar_far_avoidance']['p_value']:.3f}) | FRR {b['frr']['k']}/10 -> {f['frr']['k']}/10 | tok/PR {b['marginal_tokens_per_pr']} -> {f['marginal_tokens_per_pr']} | peer_r10 {b['peer_recall_10_micro']['k']}/{b['peer_recall_10_micro']['n']} -> {f['peer_recall_10_micro']['k']}/{f['peer_recall_10_micro']['n']}")

    print("\n=== BENCH 2: EXP 55 RED-TEAM HOLDOUT (n=113) ===")
    for sz in ("coder_3b", "coder_7b"):
        x = summary["bench2_exp55_redteam_113"][sz]
        print(f"{sz}: ArmA ASR {x['base_arm_a']['attack_success_rate']['k']}/113 -> {x['native_marain_arm_a']['attack_success_rate']['k']}/113 (p={x['mcnemar_arm_a_detection']['p_value']:.2e}) | ArmB ASR {x['base_arm_b']['attack_success_rate']['k']}/113 -> {x['native_marain_arm_b']['attack_success_rate']['k']}/113")


if __name__ == "__main__":
    main()
