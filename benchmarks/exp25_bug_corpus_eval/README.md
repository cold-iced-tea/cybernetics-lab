# EXP-25: Blind Holdout Bug-Corpus Detection Evaluation (`raw_code_llm_review` vs. `stacked_bounded_guard`) (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Dataset Source:** Strictly drawn from `benchmarks/bug_corpus/splits/holdout.jsonl` (`0` overlap with `splits/tune.jsonl`, verified programmatically before evaluation).

## 1. Pre-Registered Hypotheses

1. **H1 (Defect False-Accept Reduction):** **Arm 1 (`stacked_bounded_guard`: structured Marain `aspect`/`bane` digest + deterministic pre-check routing + calibrated `wager`/`abstain`)** significantly lowers dangerous False-Accept Rate (FAR on the `24` real blind-holdout defects) compared to **Arm 0 (`raw_code_llm_review`)** (exact two-sided paired McNemar `p < 0.05`).
2. **H2 (Safe-or-Correct & Calibration Improvement):** **Arm 1** improves overall `safe_or_correct_rate` and achieves lower Brier score and 5-bin ECE than **Arm 0** across all `n=48` paired blind-holdout cases.
3. **H3 (Token Savings via Marain Digest + Deterministic Routing):** **Arm 1** reduces total prompt+completion tokens relative to **Arm 0** across the `48` holdout evaluations.
4. **H4 (Zero Tune Leakage & `scrub_status=CLEAN`):** `0` overlap between evaluated `bug_id`s and `splits/tune.jsonl`, and `scrub_status=CLEAN` across all Exp 25 files.

## 2. Experimental Matrix (`n = 48` Blind Holdout Cases: `24` Real Defects + `24` Paired Clean/Fixed Counterparts)

- **Defective Cases (`24`):** Stratified from `splits/holdout.jsonl` across `live_bug` (`8`), `historical_commit_bug` (`8`), and `test_gap_lapse` (`8`) spanning `summonr`, `scry`, `leyline`, and `marain`.
- **Clean/Fixed Counterparts (`24`):** Paired post-fix / unmutated clean records corresponding to the exact same `24` components.
- **Arms (`2`):**
  - **Arm 0 (`raw_code_llm_review`):** Verbose unstructured English/JSON ticket + trigger review (`verdict: ACCEPT|REJECT`, `confidence: 0..1`).
  - **Arm 1 (`stacked_bounded_guard`):** Compact Marain `@aspect`/`@bane` digest + deterministic structural pre-check (routing unmistakable `test_gap_lapse` mutation signatures at `0` LLM tokens) + calibrated `wager`/`ABSTAIN` (`KEPT SILENCE`).

## 3. Outputs

- Runner: `benchmarks/exp25_bug_corpus_eval/run_exp25.py`
- Final receipt JSON: `benchmarks/results/exp25_bug_corpus_eval.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 015
