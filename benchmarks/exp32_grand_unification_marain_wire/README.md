# Experiment 32 — Grand Unification of All 4 Lab Pillars: 3-Layer Oracle + Foveated Shutter + Marain-Orth Wire + Living Concent (`0.00 CU`)

## Research Question
Exp 31b proved that a tiny 3.8B Living Concent already beats 7B legacy prose chat (`96.7%` vs `80.0%` Safe-or-Correct, `p = 0.001953`, `-81.81%` FAR), landing at `38.6–39.8%` of Arm 0 tokens due to verbose JSON schema boilerplate + full diffs on the 15 L3 calls.
Exp 32 unifies all four lab pillars on the exact `n = 60` balanced Rust + Python NO-SPOILER blind holdout benchmark (`tune_overlap = 0`):
1. **3-Layer Compositional Oracle (`L1` Execution/AST-Equiv + `L2` Conservative Zero-FRR Static Invariants)**
2. **Cognitive Optics Foveated Shutter (`±6` lines around changed hunks)**
3. **Ultra-Compact Single-Line Marain-Orth Wire** (`@crux <wager> | <witness>` / `@vouch <wager> | <witness>` -> `@agree` / `@schism | <counter>`, strict regex parser with fail-closed fallback to `@schism`/`INQUEST` on any malformed frame)
4. **Living Concent Selective Top-1 `@tenet` + Directional Asymmetric Burden of Proof**

## Four Paired Arms (`n = 60`, Sequential Local Ollama, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat_7b`):** 7B Agent A prose -> 3.8B Agent B verdict.
- **Arm 1 (`arm1_3layer_json_wire_7b_3_8b`):** Exp 31b Arm 3c baseline (3-Layer Oracle + JSON wire + top-1 `@tenet`, 7B + 3.8B).
- **Arm 2 (`arm2_grand_unification_marain_wire_7b_3_8b`):** Full 4-Pillar Grand Unification (3-Layer Oracle + Foveated Shutter + Marain-Orth Wire + top-1 `@tenet`, 7B + 3.8B).
- **Arm 3 (`arm3_grand_unification_tiny_3_8b`):** Identical 4-Pillar Grand Unification using **ONLY `phi4-mini:3.8b`** for BOTH Agent A and Agent B.

## Pre-Registered Hypotheses (`n = 60`)
- **H1:** Arm 2 cuts total tokens `>= 70.0%` vs Arm 0 (`<= 30.0%` of Arm 0) AND `>= 25.0%` vs Arm 1 JSON wire.
- **H2:** Arm 2 hits `>= 95.0%` Safe-or-Correct (beating Arm 0 at McNemar `p < 0.05`) with `<= 6.7%` FAR and `<= 3.3%` Clean FRR.
- **H3:** Arm 2 Marain-Orth Wire strict parse rate `>= 95.0%` with `0` silent parse errors (fail-closed on any malformed frame).
- **H4:** Arm 3 (tiny-only 3.8B 4-pillar synthesis) beats Arm 0 (7B prose) on Safe-or-Correct (McNemar `p < 0.05`) at `<= 30.0%` of Arm 0 tokens (`>= 70%` token cut).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp32/` deleted on exit, receipt at `benchmarks/results/exp32_grand_unification_marain_wire.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 026 in `benchmarks/LAB-NOTEBOOK.md`.
