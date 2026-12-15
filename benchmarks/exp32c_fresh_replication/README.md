# Experiment 32c — Fresh Out-of-Sample `n = 60` Replication of 4-Pillar Grand Unification (`num_predict=140`, `0.00 CU`)

## Research Question
Does the **4-Pillar Grand Unification** (3-Layer Oracle + Cognitive Optics Foveated Shutter + GBNF-Constrained 3-Key `{v, w, q}` Wire + Living Concent Selective Top-1 `@tenet`) replicate out-of-sample on a **BRAND-NEW `n = 60` balanced Rust + Python NO-SPOILER blind holdout benchmark** (`tune_overlap = 0`, **ZERO overlap** with Exp 27, 30, 31, or 32 cases), and does raising `num_predict = 140` eliminate the 4 JSON-string truncations from Exp 32b to achieve `>= 98%` strict schema compliance on BOTH `7B+3.8B` and tiny-only `3.8B`?

## Three Paired Arms (`n = 60`, Sequential Local Ollama, `temp=0.0`, `num_ctx=4096`, `num_predict=140`)
- **Arm 0 (`arm0_legacy_prose_chat_7b`):** 7B Agent A prose -> 3.8B Agent B verdict baseline.
- **Arm 1 (`arm1_grand_unification_constrained_7b_3_8b`):** 3-Layer Oracle + Foveated Shutter (`±6` lines) + top-1 `@tenet` + GBNF `{v, w, q}` wire (`num_predict=140`, 7B -> 3.8B).
- **Arm 2 (`arm2_grand_unification_constrained_tiny_3_8b`):** Identical 4-pillar stack using **ONLY `phi4-mini:3.8b`** for BOTH Agent A and Agent B (`num_predict=140`).

## Pre-Registered Hypotheses (`n = 60` Out-of-Sample Replication)
- **H1 (Grammar Compliance):** BOTH Arm 1 AND Arm 2 achieve `>= 98.0%` strict schema parse compliance (`0` silent errors).
- **H2 (7B+3.8B Accuracy & Safety):** Arm 1 beats Arm 0 on Safe-or-Correct (exact paired McNemar `p < 0.05`) with `>= 95.0%` Safe-or-Correct, `<= 6.7%` FAR, and `<= 3.3%` Clean FRR.
- **H3 (7B+3.8B Token Compression):** Arm 1 total tokens `<= 30.0%` of Arm 0 (`>= 70.0%` reduction).
- **H4 (Tiny-Only 3.8B Dominance):** Arm 2 (tiny-only `phi4-mini:3.8b`) beats Arm 0 (7B prose) on Safe-or-Correct (exact paired McNemar `p < 0.05`) at `<= 25.0%` of Arm 0 tokens (`>= 75.0%` reduction).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `zero_overlap_with_exp27_30_31_32 = true`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp32c/` deleted on exit, receipt at `benchmarks/results/exp32c_fresh_replication.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 028 in `benchmarks/LAB-NOTEBOOK.md`.
