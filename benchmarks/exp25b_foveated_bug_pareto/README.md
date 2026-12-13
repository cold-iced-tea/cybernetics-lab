# EXP-25b: Two-Stage Cognitive Optics Foveated `gaze` + Tuned `0.55` `wager` Pareto Frontier (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Dataset Source:** Exact same `n = 48` blind holdout cases from Exp 25 (`benchmarks/bug_corpus/splits/holdout.jsonl`, `tune_overlap = 0`).

## 1. Pre-Registered Hypotheses

1. **H1 (Breaking Over-Abstention Collapse):** **Arm 2 (`two_stage_foveated_gaze`: 0-tok deterministic pre-check + Stage 1 compact `@aspect` + Stage 2 selective `@gaze` zoom on focal evidence under tuned `0.55` wager floor)** cuts `KEPT SILENCE` abstention below `30%` (vs Exp 25 Arm 1's `83.3%`) and significantly improves `exact_accuracy` over Arm 1 (exact two-sided paired McNemar `p < 0.05`).
2. **H2 (High Safety & Low FAR/FRR Preserved):** **Arm 2** maintains `safe_or_correct >= 90%`, beats **Arm 0 (`raw_full_context`)** on `safe_or_correct` and `clean_frr` (exact paired McNemar `p < 0.05`), and keeps `defect_far <= Arm 0`.
3. **H3 (Calibration & Token Frontier):** **Arm 2** beats **Arm 0** on Brier score and 5-bin ECE while reporting honest net token comparison (including Stage 2 `@gaze` zoom tokens).

## 2. Three Paired Arms (`n = 48` Blind Holdout Cases)

- **Arm 0 (`raw_full_context`):** Full verbose JSON record + repro/root-cause context (unstructured LLM review, `ACCEPT|REJECT`, `confidence: 0..1`).
- **Arm 1 (`exp25_metadata_070`):** Exp 25 metadata-only `@aspect` digest + strict `0.70` wager floor (reproducing the `83.3%` over-abstention point).
- **Arm 2 (`two_stage_foveated_gaze`):**
  - *Stage 1:* 0-tok deterministic pre-check + compact `@aspect` digest (`0.55` wager floor).
  - *Stage 2 (`@gaze` Zoom):* Invoked ONLY when Stage 1 abstains or `wager < 0.55`, providing the minimal focal `@gaze` evidence block (`trigger`, `repro`, `expected` vs `observed` delta) with calibrated `0.55` wager floor.

## 3. Outputs

- Runner: `benchmarks/exp25b_foveated_bug_pareto/run_exp25b.py`
- Final receipt JSON: `benchmarks/results/exp25b_foveated_bug_pareto.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 016
