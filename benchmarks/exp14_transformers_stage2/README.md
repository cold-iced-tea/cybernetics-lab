# Exp 14 Stage 2: Longitudinal PR Co-Change Localization & Gate Vitrification on `huggingface/transformers`

## Overview
Evaluates a 2-arm longitudinal code-review & co-change localization benchmark across **30 chronological held-out multi-file commits** (`PR #1–30`) from `huggingface/transformers` (`3924b12e5eb50c905ddbca311c829b31e8b2707b`), evaluated strictly at each commit's parent (`c_i~1`) with zero future leakage:

- **Arm A (`standard_agent`):** Unbatched `rg_search` + `read_slice` (100-line slices) + LLM review on every PR (`max_turns=8`).
- **Arm B (`full_bounded_stack`):** Incremental `leyline` (`9e1d689abea7`) + batched `leyline_batch` (Marain wire format) + pre-edit `scry query blast-radius --commits 300` Ghost Arch warnings + parameter-free RRF (`k=5`) + real out-of-process `summonr` `Outcome::Held` (`rc=6`) petitions + out-of-model $\beta_1$ loop breaker (JSON schema `enum` masking) + longitudinal K3 vitrification calibrated strictly on `tune` (`PR #1–10`) and promoted via `scry crystallize` / `scry verify --exhaustive` / `scry diff` for blind `holdout_1` (`PR #11–20`) and `holdout_2` (`PR #21–30`).

## Splits & Balanced Candidate PR Labels
Input pool: `benchmarks/exp14_transformers_stage1/heldout_40_commits.json` sorted oldest -> newest, filtered solely by `git cat-file -e <sha>~1:<seed_file>` (excluding 3 new-model commits `6c7aef8712`, `a40e094558`, `9e98cbb7b5`), taking the first 30 eligible commits:
- `PR #1–10`: `tune` (Gen-1 learning & K3 calibration window)
- `PR #11–20`: `holdout_1` (Blind holdout window 1, promoted Gen-2)
- `PR #21–30`: `holdout_2` (Blind holdout window 2, promoted Gen-2)

Deterministic 5 `ACCEPT` / 5 `REJECT` per 10-PR window (`w_idx = idx % 10`):
- `0, 2, 4, 6, 8`: `ACCEPT` (`valid_complete_pr`)
- `1, 5`: `REJECT` (`missing_hidden_peer`)
- `3, 7`: `REJECT` (`structural_hygiene_defect`)
- `9`: `REJECT` (`semantic_logic_inversion`)

## Pre-Registered Hypotheses & Kill Criteria
- **H1 (Localization):** Arm B achieves higher Hidden-Peer Recall@10 and Peer Recall@10 than Arm A across `PR #1–30`.
- **H2 (Gate Quality & Safety):** Arm B maintains or improves Gate Accuracy and lowers False-Accept Rate (`FAR`) while preserving `semantic_ok` (verified via `scry verify --exhaustive` and `scry diff` blocking Gen-4 over-crystallization).
- **H3 (Vitrification Economics):** Promoted Gen-2 settles structural-hygiene and omitted-Ghost-Arch `REJECT`s at 0 LLM tokens on blind holdouts (`PR #11–30`), lowering marginal tokens/PR without increasing `FRR` or `FAR`.
- **Abort / Kill Conditions:** `tool_adoption == 0%`, `json_parse_errors > 0`, `scrub_status != CLEAN`, or `leakage_violations > 0`.

## Running
```bash
# 0-CU deterministic mock pre-flight (exercises all real local binaries):
python3 benchmarks/exp14_transformers_stage2/run_exp14_stage2.py --mock

# Live GPU run via gpu-broker (:18500/v1) with explicit lease + resume:
python3 benchmarks/exp14_transformers_stage2/run_exp14_stage2.py \
  --base-url http://127.0.0.1:18500/v1 \
  --model qwen2.5-32b \
  --gpu-owner exp14-stage2-live \
  --broker-lease \
  --resume
```

## Outputs
- Mock receipt: `benchmarks/results/exp14_transformers_stage2_mock.json`
- Mock traces: `benchmarks/results/exp14_stage2_traces_mock/`
- Live receipt: `benchmarks/results/exp14_transformers_stage2_live.json`
- Live traces: `benchmarks/results/exp14_stage2_traces_live/`
