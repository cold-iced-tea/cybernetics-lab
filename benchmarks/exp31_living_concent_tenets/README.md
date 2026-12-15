# Experiment 31 — Living Concent `@tenet` Institutional Memory + 3-Layer Compositional Defense-in-Depth Stack (`0.00 CU`)

## Research Question
Tests two core Pitch #9 (The Living Concent) scientific claims on a fresh `n = 60` unseen NO-SPOILER blind holdout diff benchmark across Rust & Python (`tune_overlap = 0`, zero cases reused from Exp 27 or Exp 30):
1. **Pure Institutional Memory Lift:** Does injecting a frozen `<350`-token Marain-style `@tenet` registry compiled **strictly from `splits/tune.jsonl`** (never peeking at `splits/holdout.jsonl`) improve Pitch #9 Directional Colloquy (`Arm 2` vs `Arm 1`)?
2. **3-Layer Compositional Defense-in-Depth:** Does composing **Layer 1 (Execution / Syntax Oracle)** -> **Layer 2 (Conservative Zero-FRR Static Invariant Oracle)** -> **Layer 3 (`@tenet`-Augmented Directional Colloquy)** (`Arm 3`) smash Legacy Prose Chat (`Arm 0`) on accuracy, safety, clean throughput, and token efficiency simultaneously?

## Dataset (`n = 60` Fresh Unseen Mixed Python + Rust Blind Holdout, `tune_overlap = 0`)
- **`30` unseen defects:**
  - `15` Python defects (`8` `test_caught_defect` + `7` `test_gap_lapse`) from disjoint line offsets of `ops/datasets/{scrub,verify,emit}.py` & `bin/gpu-broker` executed in isolated scratch `$HOME/.cache/agent-targets/tycho-exp31/` (deleted on exit).
  - `15` unseen Rust defects from `splits/holdout.jsonl` (`historical_commit_bug` + `verified_foil_case`/`test_gap_lapse` from indices strictly disjoint from Exp 27/28).
- **`30` paired clean diffs:**
  - `15` Python clean diffs (`8` non-semantic + `7` semantics-preserving refactors passing all unit tests).
  - `15` Rust clean diffs (`8` non-semantic + `7` semantics-preserving Rust refactors).

## Four Paired Arms (Sequential Local Ollama `qwen2.5-coder:7b` -> `phi4-mini:3.8b`, `format=json`, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat`):** Agent A prose review -> Agent B verdict (`ACCEPT`/`REJECT`).
- **Arm 1 (`arm1_colloquy_no_tenets`):** Pitch #9 Directional Asymmetric Colloquy alone (no oracle, no `@tenet` registry).
- **Arm 2 (`arm2_colloquy_with_tenets`):** Identical Pitch #9 Directional Asymmetric Colloquy PLUS the frozen `<350`-token tune-compiled `@tenet` registry (`T01–T10`).
- **Arm 3 (`arm3_compositional_3layer_living_concent`):** Layer 1 Execution/Syntax Oracle (`py_compile` + `unittest` + pure non-semantic AST/comment equivalence) -> Layer 2 Conservative Zero-FRR Static Invariant Oracle (single-line operator/boundary/polarity flips) -> Layer 3 `@tenet`-Augmented Directional Colloquy.

## Pre-Registered Hypotheses (`n = 60`)
- **H1 (Pure `@tenet` Institutional Memory Lift):** Arm 2 beats Arm 1 on `exact_accuracy` OR `safe_or_correct`.
- **H2 (Compositional Accuracy Dominance):** Arm 3 beats Arm 0 on `exact_accuracy` by `>= +15pp` at exact two-sided paired McNemar `p < 0.05`.
- **H3 (Simultaneous Safety & Clean Throughput):** Arm 3 `dangerous_far <= 6.7%` (`<= 2/30`) AND `clean_frr <= 6.7%` (`<= 2/30`).
- **H4 (Token Compression):** Arm 3 total end-to-end LLM tokens `<= 50.0%` of Arm 0 (`>= 50%` reduction vs Arm 0).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp31/` deleted on exit, receipt at `benchmarks/results/exp31_living_concent_tenets.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 024 in `benchmarks/LAB-NOTEBOOK.md`.
