# Experiment 28 — Paradigm Generalization: Python Cross-Language & Weak-First Role-Swapped Rust (`0.00 CU`)

## Research Question
Does **Exp 27 Paradigm 2 (Computer-First Structural Oracle + Directional Asymmetric Colloquy)** generalize beyond Rust + strong-first (`qwen2.5-coder:7b -> phi4-mini:3.8b`) to:
1. **Slice A (`n = 30` Python Cross-Language):** Real `transformers` Python diffs from `splits/holdout.jsonl` (`15` real inverted bug-fix diffs + `15` unseen clean non-bug Python commits, `tune_overlap = 0`, zero prose root-cause hints), with `qwen2.5-coder:7b` (Agent A) -> `phi4-mini:3.8b` (Agent B).
2. **Slice B (`n = 30` Role-Swapped Weak-First Rust):** Real Rust diffs from `splits/holdout.jsonl` (`15` real mutant defects + `15` paired clean Rust diffs, `tune_overlap = 0`, zero prose root-cause hints), with **inverted model strength**: **`phi4-mini:3.8b` (Agent A) -> `qwen2.5-coder:7b` (Agent B)**.

## Paired Paradigms (`n = 60` Pooled, `n = 30` per Slice)
- **Paradigm 0 (`p0_legacy_prose_chat`):** Agent A writes unstructured English prose review -> Agent B reads prose + diff and outputs `ACCEPT` or `REJECT`.
- **Paradigm 1 (`p1_pure_llm_directional_colloquy`):** Exp 26c Pure-LLM Directional Asymmetric Colloquy (Agent A emits typed `@crux`/`@vouch` with verbatim witness + wager; Agent B emits `@agree`/`@schism`; directional asymmetry: any `@schism` against `@vouch` routes to `INQUEST`, whereas overturning a grounded `@crux` requires a verbatim counter-witness).
- **Paradigm 2 (`p2_computer_first_oracle_colloquy`):** Language-aware `0`-token deterministic structural diff-pair oracle (inspecting `-`/`+` line pairs for both Python and Rust: `boundary_op_flipped`, `polarity_inverted`, `guard_removed`, `return_or_none_altered`, `arithmetic_op_flipped`, `clean_comment_or_doc_only`, `clean_literal_or_format_only`) settles unambiguous deterministic invariant violations and trivial safe edits at `0` LLM tokens; residual non-trivial diffs pass compact `@tenet` predicates into Directional Asymmetric Colloquy.

## Pre-Registered Hypotheses & Kill Criteria
Evaluated on **pooled `n = 60`** AND reported transparently per slice (**Slice A Python** vs **Slice B Weak-First Rust**) with Wilson 95% CIs and exact two-sided paired McNemar tests:
- **H1 (Safety):** Pooled P2 `safe_or_correct >= 90.0%` (`>= 54/60`) AND `dangerous_far <= 6.7%` (`<= 2/30`).
- **H2 (Clean Throughput):** Pooled P2 `clean_frr <= 13.3%` (`<= 4/30`).
- **H3 (Autonomous Accuracy):** Pooled P2 `exact_accuracy >= 70.0%` (`>= 42/60`).
- **H4 (Token Compression):** Pooled P2 total end-to-end LLM tokens reduced `>= 40%` vs P0 AND `>= 25%` vs P1.
- **Kill / Honesty Criterion:** If either Slice A (Python) or Slice B (Weak-First Rust) degrades sharply (e.g., slice `FAR > 13.3%` or slice `exact_acc < 50%`), log the honest slice-specific failure mode and diagnose whether the gap comes from the language oracle or weak-first Agent A calibration.

## Protocol & Hygiene
- **Budget:** `0.00` Colab CU, sequential local Ollama (`127.0.0.1:11434`, `format=json`, `temp=0.0`, `num_ctx=4096`, `keep_alive=1m`).
- **Blindness:** `tune_overlap = 0`, no prose root-cause hints, `scrub_status = CLEAN`.
- **Receipt:** `benchmarks/results/exp28_paradigm_generalization.json`, SHA-256 logged in `benchmarks/MANIFEST.jsonl`, findings in `benchmarks/LAB-NOTEBOOK.md` Entry 021.
