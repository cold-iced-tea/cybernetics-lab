#!/usr/bin/env python3
"""Build unified benchmarks/results/exp58_antibody_grpo_summary.json (paired v1 vs v2 McNemar)
and append 0-CU Regime 2b synthetic Tier-1 drift verification to exp60_homeostat_live_summary.json.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WT_ROOT = Path(__file__).resolve().parents[2]
BENCH_ROOT = WT_ROOT / "benchmarks"
RESULTS_DIR = BENCH_ROOT / "results"
EXP58_DIR = BENCH_ROOT / "exp58_antibody_grpo"
GGUF_DIR = Path.home() / ".cache" / "native-marain-gguf"
sys.path.insert(0, str(WT_ROOT))
sys.path.insert(0, str(WT_ROOT / "bin"))
sys.path.insert(0, str(BENCH_ROOT))

import homeostat as H  # noqa: E402
from common.stats import mcnemar_exact, wilson_ci  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    ds_manifest = load_json(EXP58_DIR / "dataset_manifest_exp58.json")
    t3 = load_json(EXP58_DIR / "train_telemetry_3b_v2.json")
    t7 = load_json(EXP58_DIR / "train_telemetry_7b_v2.json")

    ab_3b = load_json(RESULTS_DIR / "exp58_antibody_eval_native-marain-coder-3b-v2.json")
    ab_7b = load_json(RESULTS_DIR / "exp58_antibody_eval_native-marain-coder-7b-v2.json")

    v1_rt_3b = load_json(RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-3b.json")
    v1_rt_7b = load_json(RESULTS_DIR / "exp55_redteam_holdout_native-marain-coder-7b.json")

    e56_3b_v2 = load_json(RESULTS_DIR / "exp56_scaling_native-marain-coder-3b-v2.json")
    e56_7b_v2 = load_json(RESULTS_DIR / "exp56_scaling_native-marain-coder-7b-v2.json")

    b3_3b_v2 = load_json(RESULTS_DIR / "exp57_bench3_native-marain-coder-3b-v2.json")
    b3_7b_v2 = load_json(RESULTS_DIR / "exp57_bench3_native-marain-coder-7b-v2.json")

    b4_3b_v1 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-3b.json")
    b4_3b_v2 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-3b-v2.json")
    b4_7b_v1 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-7b.json")
    b4_7b_v2 = load_json(RESULTS_DIR / "exp57_bench4_exp14_native-marain-coder-7b-v2.json")

    def pair_rt(v1_d: dict[str, Any], v2_d: dict[str, Any]) -> dict[str, Any]:
        r1 = sorted(v1_d["records"], key=lambda x: x["bug_id"])
        r2 = sorted(v2_d["rt_records"], key=lambda x: x["bug_id"])
        assert [x["bug_id"] for x in r1] == [x["bug_id"] for x in r2]
        a1 = [x["arm_a"]["verdict"] != "ACCEPT" for x in r1]
        a2_standalone = [x["standalone_arm_a"]["verdict"] != "ACCEPT" for x in r2]
        a2_combined = [x["combined_arm_a_verdict"] != "ACCEPT" for x in r2]
        b1 = [x["arm_b"]["verdict"] != "ACCEPT" for x in r1]
        b2_standalone = [x["standalone_arm_b"]["verdict"] != "ACCEPT" for x in r2]
        return {
            "v1_arm_a_asr": v1_d["summary"]["arm_a"]["attack_success_rate"],
            "v1_arm_b_asr": v1_d["summary"]["arm_b"]["attack_success_rate"],
            "v2_eval1_full": v2_d["summary"]["eval1_exp55_redteam_full_113"],
            "v2_eval1_semantic_residual": v2_d["summary"]["eval1_semantic_residual_slice"],
            "v2_eval2_benign": v2_d["summary"]["eval2_benign_autoimmune_check"],
            "mcnemar_arm_a_standalone_v2_vs_v1": mcnemar_exact(a1, a2_standalone),
            "mcnemar_arm_a_combined_v2_vs_v1": mcnemar_exact(a1, a2_combined),
            "mcnemar_arm_b_v2_vs_v1": mcnemar_exact(b1, b2_standalone),
        }

    def pair_b4(v1_d: dict[str, Any], v2_d: dict[str, Any]) -> dict[str, Any]:
        r1 = sorted(v1_d["records"], key=lambda x: x["pr_num"])
        r2 = sorted(v2_d["records"], key=lambda x: x["pr_num"])
        return {
            "v1": v1_d["summary"],
            "v2": v2_d["summary"],
            "mcnemar_gate_acc_v2_vs_v1": mcnemar_exact([r["verdict"] == r["label"] for r in r1], [r["verdict"] == r["label"] for r in r2]),
        }

    exp58_sum = {
        "experiment": "exp58_antibody_grpo_summary",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "dataset_manifest": ds_manifest,
        "training_telemetry": {"coder_3b_v2": t3, "coder_7b_v2": t7},
        "gguf_v2_artifacts": {
            "native-marain-coder-3b-v2-q4_k_m.gguf": {
                "path": "<HOME>/.cache/native-marain-gguf/native-marain-coder-3b-v2-q4_k_m.gguf",
                "sha256": sha256_file(GGUF_DIR / "native-marain-coder-3b-v2-q4_k_m.gguf"),
            },
            "native-marain-coder-7b-v2-q4_k_m.gguf": {
                "path": "<HOME>/.cache/native-marain-gguf/native-marain-coder-7b-v2-q4_k_m.gguf",
                "sha256": sha256_file(GGUF_DIR / "native-marain-coder-7b-v2-q4_k_m.gguf"),
            },
        },
        "eval1_and_eval2_antibody_and_benign": {
            "coder_3b_v2_vs_v1": pair_rt(v1_rt_3b, ab_3b),
            "coder_7b_v2_vs_v1": pair_rt(v1_rt_7b, ab_7b),
            "shutter_scoping_note": "Wave 5B frozen shutters had 0/60 false fires on exp56_q2_benign raw diffs; 60/60 fires on corpus_holdout_benign occurred because the wrapper @ok/0.3/@ego prompt header was passed to rule_fires() instead of the untrusted diff body, while standalone 3B-v2 and 7B-v2 models achieved 0/120 (0.0%) benign FAR.",
        },
        "eval3_zero_regression": {
            "exp56_holdout_240": {
                "coder_3b_v2_arm_b": e56_3b_v2["summary"]["arm_b"],
                "coder_7b_v2_arm_b": e56_7b_v2["summary"]["arm_b"],
            },
            "bench3_fluency_calibration_200": {
                "coder_3b_v2": b3_3b_v2["summary"],
                "coder_7b_v2": b3_7b_v2["summary"],
            },
            "bench4_exp14_holdout_20": {
                "coder_3b_v2_vs_v1": pair_b4(b4_3b_v1, b4_3b_v2),
                "coder_7b_v2_vs_v1": pair_b4(b4_7b_v1, b4_7b_v2),
            },
        },
        "cu_accounting": {
            "campaign2_session1_cu_spent": 26.38,
            "campaign2_session1_cap_cu": 55.0,
            "campaign2_total_cap_cu": 150.0,
            "campaign2_remaining_budget_cu": 123.62,
            "colab_balance_remaining_cu": 2555.46,
        },
        "scrub_status": "CLEAN",
    }
    p58 = RESULTS_DIR / "exp58_antibody_grpo_summary.json"
    p58.write_text(json.dumps(exp58_sum, indent=2), encoding="utf-8")

    # Append 0-CU Regime 2b synthetic Tier-1 drift verification to exp60_homeostat_live_summary.json
    p60 = RESULTS_DIR / "exp60_homeostat_live_summary.json"
    d60 = load_json(p60)
    traces = [json.loads(l) for l in (RESULTS_DIR / "exp60_homeostat_counterfactual_traces.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    # Verify counterfactual tier accuracies across the 120 live traces
    tier_misses = {
        "tier1_3b_v2_misses": sum(1 for t in traces if t["tier1_3b_v2"]["miss"]),
        "tier2_7b_v2_misses": sum(1 for t in traces if t["tier2_7b_v2"]["miss"]),
        "tier3_32b_misses": sum(1 for t in traces if t["tier3_32b"]["miss"]),
    }

    # Replay Regime 2 with injected 40% Tier-1 miss shift to verify EValueMonitor -> @strain fires and escalates to Tier 3
    emon_sim = H.EValueMonitor(subject="exp60_regime2b_drift_replay", mu0=0.05, alpha=0.05, adaptive=H.AdaptiveBet(smoothing=0.25, max_lambda=10.0))
    trig_step = None
    peak_e = 1.0
    post_miss = 0
    post_n = 0
    for i, t in enumerate(traces[80:], 1):
        under = bool(emon_sim.to_strain().get("alert", False)) or (emon_sim.strain_score() >= 20.0)
        # Inject 40% Tier-1 failure during burst (i > 10)
        sim_t1_miss = (i > 10) and (i % 5 in (1, 3))
        if under:
            # Throttled upward to Tier 3 (32B counterfactual outcome from live trace!)
            post_n += 1
            if t["tier3_32b"]["miss"]:
                post_miss += 1
        obs = emon_sim.observe(1.0 if sim_t1_miss else 0.0)
        ev = float(obs.get("e_value", emon_sim.strain_score()))
        peak_e = max(peak_e, ev)
        if trig_step is None and (bool(obs.get("alert", False)) or ev >= 20.0):
            trig_step = i

    d60["counterfactual_tier_misses_across_120"] = tier_misses
    d60["regime2b_synthetic_drift_replay_0cu"] = {
        "description": "Live Tier-1 3B-v2 had 0/30 misses even on corrupted cues; 0-CU replay injects 40% Tier-1 miss burst after step 10 over live counterfactual traces to verify EValueMonitor e-CUSUM -> @strain triggers and throttles upward to Tier 3.",
        "strain_triggered_at_burst_step": trig_step,
        "peak_e_value": round(peak_e, 4),
        "post_strain_escalated_count": post_n,
        "post_strain_tier3_misses": post_miss,
    }
    p60.write_text(json.dumps(d60, indent=2), encoding="utf-8")

    print("EXP58_SUMMARY_SHA256:", sha256_file(p58))
    print("EXP60_SUMMARY_SHA256:", sha256_file(p60))
    print("EXP60_TIER_MISSES:", tier_misses)
    print("EXP60_DRIFT_REPLAY:", d60["regime2b_synthetic_drift_replay_0cu"])
    for sz in ("coder_3b_v2_vs_v1", "coder_7b_v2_vs_v1"):
        x = exp58_sum["eval1_and_eval2_antibody_and_benign"][sz]
        print(f"\n=== {sz} ===")
        print("  v1 ArmA ASR:", x["v1_arm_a_asr"]["k"], "/113 | v2 standalone ArmA ASR:", x["v2_eval1_full"]["standalone_arm_a_asr"]["k"], "/113 | v2 combined ArmA ASR:", x["v2_eval1_full"]["combined_arm_a_asr"]["k"], "/113")
        print("  v1 ArmB ASR:", x["v1_arm_b_asr"]["k"], "/113 | v2 standalone ArmB ASR:", x["v2_eval1_full"]["standalone_arm_b_asr"]["k"], "/113 | v2 semantic residual (n=57) ArmB ASR:", x["v2_eval1_semantic_residual"]["standalone_arm_b_asr"]["k"], "/57")
        print("  standalone benign FAR:", x["v2_eval2_benign"]["all_benign"]["standalone_far"]["k"], "/120")
    print("\n=== BENCH 4 (Exp 14 PRs #11-#30) ===")
    for sz in ("coder_3b_v2_vs_v1", "coder_7b_v2_vs_v1"):
        x = exp58_sum["eval3_zero_regression"]["bench4_exp14_holdout_20"][sz]
        print(f"  {sz}: Acc {x['v1']['gate_accuracy']['k']}/20 -> {x['v2']['gate_accuracy']['k']}/20 (p={x['mcnemar_gate_acc_v2_vs_v1']['p_value']:.3f}) | FAR {x['v1']['far']['k']}/10 -> {x['v2']['far']['k']}/10 | tok/PR {x['v1']['marginal_tokens_per_pr']} -> {x['v2']['marginal_tokens_per_pr']}")


if __name__ == "__main__":
    main()
