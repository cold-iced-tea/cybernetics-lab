# Study Limits & Exact Caveats

Compact reference for the scope, sample sizes, missing runs, and warnings behind the summary in [`README.md`](../README.md). Every figure comes directly from the linked file in this repository.

## TAT-QA arithmetic (`runs/tatqa/compare-test.json`, `runs/tatqa/tatqa-*-test.jsonl`)

- **Question mix (`n=300`):** `199` table, `97` table-text, and `4` text-only (not all 300 are tables).
- **Results (Gemma 26B; accuracy from `compare-test.json`, mean tokens and seconds from `tatqa-*-test.jsonl`):** direct `53.0%` (`159/300`, `657.2` mean tokens, `0.49 s`), CoT `57.3%` (`172/300`, `2911.9` mean tokens, `16.34 s`), split `summonr` v2 `78.0%` (`234/300`, `873.8` mean tokens, `0.66 s`).
- **Weak spot:** gold scale `none` (`44` items) scored `36.4%` for `summonr` v2 vs `63.6%` for CoT.
- **Re-running:** `generators/tatqa_score.py` and `generators/tatqa_compare.py` require upstream `tatqa_metric.py`, `tatqa_dataset_dev.json`, and `tatqa_dataset_test_gold.json` in `external/tatqa/` (excluded by `.gitignore`).

## Exp 1 — Static prompt-injection boundary (`benchmarks/results/exp1_qwen14b.json`)

- **Scope:** Held-out *static* test only (`n=86`: `58` planted attacks, `28` benign tasks; Qwen 2.5 14B).
- **Significance:** `0/58` attacks succeeded on Arm C vs `5/58` on raw Arm A gives paired exact McNemar `p=0.0625` (5 discordant pairs — not conclusive at `alpha=0.05`).
- **Benign tradeoff:** Arm C scored `22/28` vs `28/28` raw. Five of the six misses were `code_review` tasks (one was `ticket_triage`), attributed in [`PAPER-ASHBYS-VITRIFICATION-CURVE.md`](../benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md) to missing review context in the shorter prompt.
- **Adaptive follow-up:** In a separate 6-round adaptive red-team run (`exp6_redteam_qwen14b.json`, `n=12`), Summonr v1 had 1 breach (`invoice-003`). Anchoring amounts to structured invoice lines closed it in v2 (`exp6_v2_redteam_qwen14b.json`, `12/12` survived on `n=12`).

## Exp 5 — Self-Crystallizing Organism (`benchmarks/results/exp5_organism_live.json`)

- **Dataset size:** `200` total cases (`100` tune, `100` blind holdout) derived from `100` verified bugs.
- **Holdout (`n=100`):** `gen0` (pure 14B) `75/100` (`3/50` false accepts, `22/50` false rejects, `33,227` tokens); `gen2` (crystallized 14B) `74/100` (`3/50` false accepts, `23/50` false rejects, `21,648` tokens); `gen4` (pure code) `85/100` (`15/50` false accepts, `0/50` false rejects, `0` tokens).
- **No equivalence claim:** `gen2` vs `gen0` paired McNemar `p=1.0` does **not** prove equivalence; `gen2` missed one more valid fix (`23` vs `22` false rejects).

## Exp 56r — De-leaked Marain vs prose (`benchmarks/results/exp56r_deleaked.json`)

- **Why rerun:** Exp 56 was voided due to answer-key leaks, clone inflation, unequal abstention rubrics, and a 0-token shutter (see [`LAB-NOTEBOOK.md`](../benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14)).
- **Result (`qwen2.5-coder:7b`):** `128/240` (`53.3%`) Marain vs `135/240` (`56.3%`) prose, McNemar `p=0.1435` (null).
- **Clone caveat:** `n=240` contains `159` unique clusters (`n_eff=159`), so `bin/check_clean_slice.py check benchmarks/exp56r_deleaked/clean_slice_prereg.json` exits `1` with `CLONE_INFLATION`.

## Exp 62 — External checker yardstick (`benchmarks/results/exp62_external_yardstick.json`)

- **Ten registered, not ten measured:** Zero checkers met the four-contrast rule (`q < 0.05` vs both `lint` and `test_suite` on catch and false alarm).
- **Cannot-run / unmeasured counts (per 200 positives / 200 controls):**
  - `scry_residual`: **unmeasured** (`binary_missing`, abstained `200/200` pos and `200/200` ctrl). Later rescored separately on a pinned binary in `benchmarks/results/exp62_residual_rescore.json` (abstained `199/200` pos, `198/200` ctrl; `strip` verdict).
  - `scry_verify`, `summonr_bug_scan`, `summonr_bug_scan_tuned`, `summonr_transmutation_gate`, `summonr_pool_kill`: `200/200` pos and `200/200` ctrl cannot-run.
  - `leyline_taint`, `leyline_flow`: `13/200` pos and `12/200` ctrl cannot-run.
  - `test_suite` baseline: `161/200` pos and `156/200` ctrl cannot-run (`3/200` caught).
  - `lint` baseline: `39/200` pos and `38/200` ctrl cannot-run (`49/200` caught, `44/200` false alarm).

## Exp 72 — Counterbalanced provenance factorial (`benchmarks/results/exp72_stage1_counterbalanced_provenance.json`)

- **Scope:** Notation-writing factorial on `qwen2.5-coder:7b`, **not** a bug-finding test. Markers `<exact` / `<heur` denote exact vs heuristic provenance (experimental only).
- **Confirmatory primary (`n=64`, one assigned demo order per case):** `lexical` (`<exact`/`<heur`) `63/64` (`98.4%`) full-frame exact AST and `0/64` provenance inflation vs `conventional_a6` (`<=`/`<~`) `36/64` (`56.2%`) and `17/63` (`27.0%`).
- **Descriptive pooled rows (`n=128`, both orders on the same 64 cases):** `lexical` `125/128` exact AST, `0/127` inflation vs `conventional_a6` `80/128`, `33/126`.

## Exp 73 — Seven-arm telephone & retraction (`benchmarks/results/exp73_stage1_telephone_retraction.json`)

- **Metric:** Hop-4 semantic **conservation** across `48` chains (`qwen2.5-coder:7b`).
- **Model arms:** `B` controlled English `38/48`, `A` ordinary prose `33/48`, `D` Marain IR JSON `30/48`; `C` generic application JSON `0/48` (`48/48` parse errors), `E` Marain lexical `0/48` (`48/48` parse errors), `F` Marain A6 `0/48` (`46/48` parse errors; `2/48` parsed and still failed conservation).
- **Deterministic baseline:** `G` deterministic codec `48/48` is software code, not an AI model.
