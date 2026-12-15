# Experiment 32b — Grammar-Constrained Ultra-Compact 3-Key Marain-JSON Wire `{v, w, q}` (`0.00 CU`)

## Research Question
Exp 32 proved that unconstrained plain-text Marain-Orth Wire (`@crux <wager> | <witness>`) failed strict parsing on `53.6%` of 7B frames and `100.0%` of 3.8B frames (while fail-closed `INQUEST` preserved `100.0%` Safe-or-Correct and `0%` FAR/FRR).
Exp 32b tests the **Grammar-Constrained Decoding Law** on the exact same `n = 60` Exp 32 blind holdout benchmark (`tune_overlap = 0`): does replacing unconstrained plain text with Ollama's native **JSON-Schema GBNF grammar constraint** over a minified 3-key wire (`{"v": "A"|"R"|"S", "w": number, "q": string}`) + **Foveated Shutter (`±6` lines)** + **3-Layer Oracle** + **selective top-1 `@tenet`** achieve BOTH `>= 95%` strict schema compliance AND `-70%+` token compression AND restored L3 Exact Acc (`>= 80%`) on BOTH 7B+3.8B (`Arm 4`) and tiny-only 3.8B (`Arm 5`)?

## Paired Arms (`n = 60`, Sequential Local Ollama, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_chat_7b`):** 7B prose -> 3.8B verdict baseline.
- **Arm 1 (`arm1_3layer_verbose_json_7b_3_8b`):** Exp 31b Arm 3c / Exp 32 Arm 1 verbose JSON wire baseline.
- **Arm 4 (`arm4_constrained_3key_wire_7b_3_8b`):** 3-Layer Oracle + Foveated Shutter (`±6` lines) + top-1 `@tenet` + Ollama JSON-Schema GBNF-constrained 3-key wire `{v, w, q}` (7B Agent A -> 3.8B Agent B).
- **Arm 5 (`arm5_constrained_3key_wire_tiny_3_8b`):** Identical grammar-constrained 4-pillar stack using **ONLY `phi4-mini:3.8b`** for BOTH Agent A and Agent B.

## Pre-Registered Hypotheses (`n = 60`)
- **H1 (Grammar-Constrained Decoding Law):** Arm 4 AND Arm 5 BOTH achieve `>= 95.0%` strict schema parse compliance (smashing Exp 32's unconstrained `46.4%` / `0.0%`).
- **H2 (Restored L3 Accuracy & Safety):** Arm 4 Exact Acc `>= 80.0%` AND Safe-or-Correct `>= 96.7%` (McNemar `p < 0.05` vs Arm 0) with `<= 3.3%` FAR AND `0.0%` Clean FRR.
- **H3 (Token Compression):** Arm 4 total tokens `<= 30.0%` of Arm 0 (`>= 70%` cut) AND `<= 75.0%` of Arm 1 verbose JSON.
- **H4 (Tiny-Only 3.8B Dominance):** Arm 5 (tiny-only 3.8B) hits `>= 95.0%` Safe-or-Correct (McNemar `p < 0.05` vs 7B Arm 0) at `<= 30.0%` of Arm 0 tokens with `>= 95.0%` strict schema parse compliance.

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated scratch `$HOME/.cache/agent-targets/tycho-exp32b/` deleted on exit, receipt at `benchmarks/results/exp32b_grammar_constrained_wire.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 027 in `benchmarks/LAB-NOTEBOOK.md`.
