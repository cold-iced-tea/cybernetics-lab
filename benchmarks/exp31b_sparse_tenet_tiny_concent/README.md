# Experiment 31b — Sparse Selective `@tenet` Retrieval & Tiny-Only 3.8B Compositional Living Concent (`0.00 CU`)

## Research Question
Exp 31 uncovered the **Prompt-Bloat vs Executable-Oracle Law**: compiling `@tenet` rules into deterministic L1/L2 oracles lifted Exact Acc by `+30.0pp` (`p = 4e-5`) and settled `75.0%` (`45/60`) of diffs at `0` tokens, while unconditionally pasting the full 10-line `@tenet` registry into L3 prompts bloated tokens `2.35×`.
Exp 31b tests BOTH causal predictions on the exact same `n = 60` mixed Python + Rust blind holdout benchmark (`tune_overlap = 0`):
1. **Sparse Selective Retrieval (`Arm 3c`):** Does replacing blanket 10-line `@tenet` prompts with deterministic `0`-mana lexical retrieval injecting **AT MOST 1 matched `@tenet` line** (else `0` lines) slash total tokens to `<= 35%` of Arm 0 (`-65%+` cut) while matching or beating Arm 3a's `86.7%` Exact Acc and `96.7%` Safe-or-Correct?
2. **Tiny-Only 3.8B Living Concent (`Arm 3d`):** Does running the exact same 3-layer selective stack using **ONLY `phi4-mini:3.8b`** for BOTH Agent A and Agent B on the residual L3 calls beat **7B Legacy Prose Chat (`Arm 0`)** on Safe-or-Correct (`p < 0.05`) and slash Arm 0's Dangerous FAR by `>= 75%` at `<= 35%` of Arm 0 tokens?

## Paired Arms (`n = 60`, Sequential Local Ollama, `format=json`, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat`):** 7B Agent A prose -> 3.8B Agent B verdict.
- **Arm 3a (`arm3a_blanket_tenets`):** L1/L2 + blanket 10-line `@tenet` prompt on L3 (7B + 3.8B).
- **Arm 3b (`arm3b_zero_prompt_tenets`):** L1/L2 + zero prompt tenets on L3 (7B + 3.8B).
- **Arm 3c (`arm3c_selective_top1_tenet`):** L1/L2 + deterministic `0`-mana lexical retrieval injecting `<= 1` matched `@tenet` line on L3 (7B + 3.8B).
- **Arm 3d (`arm3d_tiny_only_3_8b`):** L1/L2 + deterministic `0`-mana selective `<= 1` `@tenet` line on L3 using **ONLY `phi4-mini:3.8b`** for BOTH Agent A and Agent B.

## Pre-Registered Hypotheses (`n = 60`)
- **H1:** Arm 3c total tokens `<= 35.0%` of Arm 0 (`-65%+` cut) AND `safe_or_correct >= 95.0%` AND `dangerous_far <= 6.7%` AND `clean_frr <= 3.3%`.
- **H2:** Arm 3c matches or beats Arm 3a Exact Acc (`>= 86.7%`) at `< 50.0%` of Arm 3a tokens.
- **H3:** Arm 3d (tiny-only 3.8B) beats Arm 0 (7B legacy prose chat) on `safe_or_correct` (exact paired McNemar `p < 0.05`) AND slashes Arm 0's Dangerous FAR by `>= 75.0%`.
- **H4:** Arm 3d total tokens `<= 35.0%` of Arm 0.

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp31b/` deleted on exit, receipt at `benchmarks/results/exp31b_sparse_tenet_tiny_concent.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 025 in `benchmarks/LAB-NOTEBOOK.md`.
