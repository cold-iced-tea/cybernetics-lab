# Experiment 35 — End-to-End Live `summonr` Ritual Execution (`concent-tenet-compile/1` -> `concent-adjudicate/1`) on `n = 60` Unseen Holdout Diffs (`0.00 CU`)

## Research Question
Closes the full theory-to-production loop: does executing the **ACTUAL compiled Wave 3 `summonr` binary** and **ACTUAL Scry-proved 0-mana rituals** (`concent-tenet-compile.yaml` -> `concent-adjudicate.yaml`) end-to-end inside an isolated `SUMMONR_HOME` replicate our lab benchmarks on `n = 60` real unseen blind holdout diffs (`tune_overlap = 0`, `0` ritual crashes, `0` ritual mana)?

## Pipeline
1. **Live Tune-Only Compilation (`concent-tenet-compile/1`):** Convert fixed-bug receipts strictly from `splits/tune.jsonl` (zero holdout peek!) and execute live `summonr run concent-tenet-compile.yaml --wait --json` (`0` mana) to emit `l3_sparse_tenets` (`<= 12` tenets), recording the live ritual run ID and schema receipt.
2. **Balanced `n = 60` Blind Holdout Benchmark (`tune_overlap = 0`):** `30` real unseen Rust + Python defects (`15` L1/L2-catchable + `15` L3-only holdout bugs/lapses) paired with `30` unseen clean diffs.
3. **Four Paired Arms (`num_predict=140`, `temp=0.0`, `num_ctx=4096`, Sequential Local Ollama):**
   - **Arm 0 (`arm0_legacy_prose_7b`):** Legacy 7B prose chat baseline.
   - **Arm 1 (`arm1_live_concent_zero_tenets_7b_3_8b`):** Live `summonr run concent-adjudicate.yaml` with `tenet_registry=[]` + GBNF `{v, w, q}` 7B+3.8B.
   - **Arm 2 (`arm2_live_concent_compiled_tenets_7b_3_8b`):** Live `concent-tenet-compile/1` -> GBNF `{v, w, q}` 7B+3.8B -> live `concent-adjudicate/1`.
   - **Arm 3 (`arm3_live_concent_compiled_tenets_tiny_3_8b`):** Same live 0-mana `summonr` ritual pipeline using **ONLY `phi4-mini:3.8b`** for BOTH agents.

## Pre-Registered Hypotheses (`n = 60`)
- **H1 (Holdout Safety):** Arm 2 beats Arm 0 on Safe-or-Correct (exact paired McNemar `p < 0.05`) AND cuts Dangerous FAR by `>= 50.0%` vs Arm 0.
- **H2 (Production Determinism):** `100%` of Arm 1/2/3 adjudications (`180/180`) + `1/1` compiler run execute cleanly through the live Wave 3 `summonr` binary with `0` ritual crashes, `0` ritual mana spent, and `>= 98.0%` GBNF `{v, w, q}` compliance.
- **H3 (Tune -> Holdout Institutional Transfer):** Honest test of whether live tune-compiled tenets (Arm 2) beat or match zero-tenet Arm 1 while holding Clean FRR `<= 6.7%` (`<= 2/30`).
- **H4 (Tiny 3.8B + Live Rituals):** Arm 3 beats 7B Arm 0 on Safe-or-Correct (`p < 0.05`) at `<= 35.0%` of Arm 0 total tokens (`>= 65.0%` cut).

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated `SUMMONR_HOME` `$HOME/.cache/agent-targets/tycho-exp35/` deleted on exit, receipt at `benchmarks/results/exp35_live_ritual_end_to_end_holdout.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 031 in `benchmarks/LAB-NOTEBOOK.md`.
