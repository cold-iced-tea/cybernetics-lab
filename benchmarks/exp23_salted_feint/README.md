# EXP-23: Salted Adversarial Inoculation (`foil`, `feint`, `lapse`, `whet`) vs. Static Test Suites (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Architecture Target:** Pitch #7 Salted Adversarial Inoculation — pre-`apert` `feint` running salted AST-forged `foil` mutants (`sim=true`) to expose `lapse` blind spots and drive `whet` hardening before the `apert` opens, while strictly isolating `sim=true` foils from live `repute` and live `commits`.

## 1. Pre-Registered Hypotheses

1. **H1 (Blind-Holdout False-Accept Reduction):** Pre-`apert` `feint` + `whet` hardening (**Arm 1**) significantly reduces blind-holdout False-Accept Rate (FAR on `n=18` novel regressions across unseen files/symbols) compared to static test suites + unhardened review (**Arm 0**, exact two-sided paired McNemar `p < 0.05`).
2. **H2 (Overall Blind-Holdout Accuracy Gain with Bounded FRR):** **Arm 1 (`feint_whet_hardened`)** improves overall blind-holdout accuracy (`n=36`) relative to **Arm 0 (`static_suite_only`)** while keeping clean-PR False-Reject Rate bounded (`FRR <= 20%`).
3. **H3 (Zero `sim=true` Leakage Invariant):** Across all `12` salted `sim=true` `foil` executions during `feint`, **`0%` (`0/12`)** leak into the live `repute` ledger or live `commits` (`live_repute_before == live_repute_after_feint`, `sim_foil_commits == 0`, `sim_foil_repute_writes == 0`).

## 2. Pre-Registered Kill Criteria & Discipline

- **Zero Holdout Leakage:** `whet` hardening uses ONLY `lapse` classes discovered on the `12` salted `sim=true` `foil` mutants (never inspecting any blind holdout PR). All `36` holdout PRs use distinct unseen files, symbols, and surface implementations.
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home-directory paths anywhere in `benchmarks/exp23_salted_feint/`, `benchmarks/results/exp23_salted_feint.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Design (`12` Salted `foil`s + `36` Blind Holdout PRs = `84` Live Ollama Calls)

- **Phase 1 — Pre-`apert` `feint` (`12` salted `sim=true` `foil` mutants across 6 AST mutation operators):**
  - Operators: `boundary_off_by_one`, `inverted_polarity`, `auth_empty_bypass`, `toctou_size_not_hash`, `consume_after_side_effect`, `short_circuit_or_for_and`.
  - Every `foil` carries a unique cryptographic salt (`sha256`) and `sim=true` isolation tag; live `repute` and `commits` are asserted unchanged before and after `feint`.
  - Each missed `foil` (`lapse`) triggers `whet` to emit a targeted pre-`apert` guard rule for that operator class.
- **Phase 2 — Blind Holdout (`n=36`: `18` novel regressions + `18` clean PRs):**
  - **Arm 0 (`static_suite_only`):** Static checks + baseline `qwen2.5-coder:7b` (`format=json`) review.
  - **Arm 1 (`feint_whet_hardened`):** Static checks + `whet`-hardened `qwen2.5-coder:7b` (`format=json`) review armed with the `lapse`-derived guards from Phase 1.

## 4. Outputs

- Runner: `benchmarks/exp23_salted_feint/run_exp23.py`
- Final receipt JSON: `benchmarks/results/exp23_salted_feint.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
