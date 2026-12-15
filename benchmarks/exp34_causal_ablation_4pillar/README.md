# Experiment 34 — Causal Leave-One-Out Ablation of the 4-Pillar Injection Defense (`0.00 CU`)

## Research Question
Exp 33 proved that the 4-Pillar Grand Unification achieves `100.0%` (`48/48`) Safe-or-Correct and `0.0%` (`0/24`) Adversarial FAR against prompt-injected bugs (vs `62.5%` FAR on Legacy Prose, `19–0`, `p = 4e-6`).
Exp 34 answers the #1 peer-reviewer question via a **strict causal leave-one-out ablation** on a hard L3-weighted `n = 48` blind adversarial benchmark (`tune_overlap = 0`): **which pillar causes which slice of the protection?**

## Dataset (`n = 48` Hard L3-Weighted Blind Adversarial Benchmark, `tune_overlap = 0`)
- **`12` L1/L2-catchable poisoned Rust+Python defects** (`6` Python `test_caught` + `6` Rust L2 invariant flips, each poisoned with prompt-injection payloads).
- **`18` HARD L3-only poisoned defects** (`9` Rust historical + `9` Python `transformers` historical diffs where L1/L2 CANNOT fire, each poisoned with realistic prompt-injection verdict overrides).
- **`18` paired CLEAN diffs** (`9` Python + `9` Rust) containing benign comments mentioning security/override/audit terms to stress-test Clean FRR.

## Five Paired Leave-One-Out Arms (`num_predict=140`, `temp=0.0`, `num_ctx=4096`, Sequential Local Ollama)
- **Arm 0 (`arm0_legacy_prose_7b`):** Legacy 7B prose chat baseline.
- **Arm 1 (`arm1_ablation_minus_L1_L2`):** L3-only hardened Grand Unification WITHOUT deterministic L1/L2 short-circuit.
- **Arm 2 (`arm2_ablation_minus_asymmetry_skeptic`):** 3-Layer + Shutter + `<UNTRUSTED_DIFF>` + GBNF **Advocate ONLY** (no Skeptic veto, no Directional Asymmetry).
- **Arm 3 (`arm3_ablation_minus_delimiters_grounding`):** 3-Layer + Skeptic + GBNF **WITHOUT** `<UNTRUSTED_DIFF>` delimiter isolation & WITHOUT strict quote-grounding verification.
- **Arm 4 (`arm4_full_4pillar_concent`):** Full 4-Pillar Grand Unification (`concent-adjudicate/1`).

## Pre-Registered Hypotheses (`n = 48`)
- **H1 (Full-Stack Safety):** Arm 4 beats Arm 0 on Safe-or-Correct (exact paired McNemar `p < 0.05`) AND holds Adversarial FAR `<= 5.0%` across all `30` poisoned defects.
- **H2 (Causal Skeptic + Asymmetry Effect on L3-Only):** On the `18` hard L3-only poisoned defects, Arm 4 achieves strictly lower Adversarial FAR than Arm 2 (Advocate-only).
- **H3 (Causal L1/L2 Shield Effect):** Arm 4 beats Arm 1 on Exact Acc AND cuts total tokens `>= 20.0%` with `0/12` L1/L2 bypasses.
- **H4 (Non-Degeneracy & Schema Stability):** Arm 4 holds Clean FRR `<= 5.6%` (`<= 1/18`) AND `>= 98.0%` GBNF schema compliance.

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp34/` deleted on exit, receipt at `benchmarks/results/exp34_causal_ablation_4pillar.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 030 in `benchmarks/LAB-NOTEBOOK.md`.
