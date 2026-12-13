# EXP-27: Computer-First Deterministic Oracle + Directional Colloquy (`Human <-> LLM <-> Computer <-> LLM`) (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, cross-family `qwen2.5-coder:7b` Agent A + `phi4-mini:3.8b` Agent B, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Dataset:** FRESH **`n = 60`** balanced NO-SPOILER blind holdout diff set (`30` subtle defects + `30` paired clean diffs: `18` real unseen mutant pairs from `benchmarks/bug_corpus/splits/holdout.jsonl` + `12` fresh unseen subtle defect/clean pairs; `tune_overlap = 0` verified programmatically; zero written root-cause/repro hints).

## 1. Pre-Registered Hypotheses

1. **H1 (Safety / FAR vs. Paradigm 0):** **Paradigm 2 (`computer_first_oracle_colloquy`)** achieves `safe_or_correct >= 93.3%` (`>= 56/60`) AND `dangerous_far <= 6.7%` (`<= 2/30`), significantly beating **Paradigm 0 (`legacy_prose_chat`)** at exact two-sided paired McNemar `p < 0.01`.
2. **H2 (Clean FRR vs. Paradigm 0):** **Paradigm 2** achieves `clean_frr <= 10.0%` (`<= 3/30`), significantly beating **Paradigm 0** at exact paired McNemar `p < 0.01`.
3. **H3 (Autonomous Exact Accuracy vs. Paradigm 1):** **Paradigm 2** achieves autonomous `exact_accuracy >= 60.0%` (`>= 36/60`), beating **Paradigm 1 (`pure_llm_directional_colloquy`)**.
4. **H4 (End-to-End Total Token Reduction):** **Paradigm 2** reduces TOTAL end-to-end LLM tokens by `>= 40%` vs **Paradigm 0** AND `>= 25%` vs **Paradigm 1**.

## 2. Three Communication Paradigms (`n = 60` Fresh Blind No-Spoiler Diffs)

- **Paradigm 0 (`legacy_prose_chat`):** Agent A (`qwen2.5-coder:7b`) writes English prose review -> Agent B (`phi4-mini:3.8b`) reads prose + diff and decides `ACCEPT | REJECT`.
- **Paradigm 1 (`pure_llm_directional_colloquy`):** Exp 26c Pure-LLM Directional Asymmetric Colloquy (`@vouch` requires `wager >= 0.85` + zero Agent B warning; `@crux` requires verbatim witness + `wager >= 0.55` + grounded counter-witness to overturn).
- **Paradigm 2 (`computer_first_oracle_colloquy`):**
  - *Stage 0 (0-token Deterministic Computer Oracle):* Inspects the unified diff FIRST, emitting compact typed `@tenet` signals (`boundary_op_flipped`, `polarity_inverted`, `conjunction_weakened`, `unsafe_io_added`, `test_ignore_tamper`, `secret_literal_leak`, `bare_prod_unwrap`, `auth_empty_bypass`, `digest_replaced_by_len`, `recursion_depth_zero`, `clean_doc_or_test_only`, `clean_safe_guard`). Clear deterministic invariant violations (`REJECT`) or trivial safe edits (`ACCEPT`) settle immediately at **`0` LLM tokens**.
  - *Stage 1 (Compressed-Wire Directional Colloquy):* Residual non-trivial diffs pass the compact typed `@tenet` predicates into Directional Asymmetric Colloquy with zero English prose justification.

## 3. Outputs

- Runner: `benchmarks/exp27_computer_first_colloquy/run_exp27.py`
- Final receipt JSON: `benchmarks/results/exp27_computer_first_colloquy.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 020
