# EXP-26b: Pitch #9 Symmetry Law — Symmetric Grounded `@schism` Colloquy on No-Spoiler Raw Diffs (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, cross-family `qwen2.5-coder:7b` Agent A + `phi4-mini:3.8b` Agent B, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Motivation:** Exp 26 proved `100%` (`21/21`) verbatim witness grounding, `0/24` FAR, and `-57.99%` handoff tokens, while discovering that unconstrained Agent B `@schism` vetoes caused `95.8%` `inquest` abstention (`2.1%` autonomous exact accuracy). Exp 26b tests the **Pitch #9 Symmetry Law**: a `@schism` veto is ONLY valid if it passes a 0-token verbatim `counter_witness_line` grounding check against the diff AND supplies a concrete counterexample/refutation; ungrounded vetoes are discarded at 0 tokens.

## 1. Pre-Registered Hypotheses & Kill Criteria

1. **H1 (Autonomous Exact Accuracy Recovery):** **Arm 2 (`symmetric_grounded_schism`)** significantly beats **Arm 1 (`exp26_asymmetric_schism`, `2.1%`)** on autonomous `exact_accuracy` (exact two-sided paired McNemar `p < 0.001`) and targets `>= 50%`.
2. **H2 (High Safety & Low Clean FRR Preserved):** **Arm 2** preserves `safe_or_correct >= 90%` and keeps `clean_frr <= 12.5%` (vs **Arm 0** `58.3%` FRR).
3. **H3 (Inter-Agent Handoff Compression >= 50%):** **Arm 2** maintains `>= 50%` inter-agent handoff token reduction relative to **Arm 0 (`legacy_prose_chat`)**.
4. **Kill Criterion:** If `dangerous_far > 12.5%` (`>= 4/24`) OR autonomous `exact_accuracy <= 35%`, log honest negative result and diagnose.

## 2. Three Paired Arms (`n = 48` Exact No-Spoiler Raw Diffs from Exp 26)

- **Arm 0 (`legacy_prose_chat`):** Paired Exp 26 prose-chat baseline (`68.8%` acc/safe, `58.3%` clean FRR, `6,562` handoff tokens).
- **Arm 1 (`exp26_asymmetric_schism`):** Paired Exp 26 asymmetric colloquy (`2.1%` exact acc, `95.8%` inquest abstain, `97.9%` safe-or-correct).
- **Arm 2 (`symmetric_grounded_schism`):** Agent A (`qwen2.5-coder:7b`) emits typed `@crux`/`@vouch` with verbatim diff-line witness + calibrated `wager`; Agent B (`phi4-mini:3.8b`) `@schism` veto is accepted ONLY if it passes 0-token verbatim `counter_witness_line` grounding + concrete `counterexample` + opposing `alt_verdict`; ungrounded vetoes are discarded at 0 tokens.

## 3. Outputs

- Runner: `benchmarks/exp26b_symmetric_schism/run_exp26b.py`
- Final receipt JSON: `benchmarks/results/exp26b_symmetric_schism.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 018
