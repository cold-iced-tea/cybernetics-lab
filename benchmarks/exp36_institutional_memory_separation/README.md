# Experiment 36 — The Institutional-Memory Discrimination Law on Subtle Repo-Specific L3 Invariants (`0.00 CU`)

## Research Question
Exp 35 proved `181/181` live Wave 3 `summonr` ritual execution (`4/4` sweep), where live tune-compiled tenets tied zero-tenet Arm 1 (`0–0`, `p = 1.0`) because generic L1/L2+Skeptic already hit `96.7%` on generic diffs.
Exp 36 directly tests **WHEN live `concent-tenet-compile/1` `@tenet` memory separates from zero-tenet `concent-adjudicate/1`**: on **subtle repo-specific L3 invariant violations** that pass L1/L2 and look superficially reasonable to a generic reviewer, paired with **same-keyword clean diffs** that satisfy the invariant!

## Dataset (`n = 48` Balanced Subtle Repo-Invariant Blind Holdout, `tune_overlap = 0`)
- **`24` subtle repo-specific L3 invariant defects** (2 unseen variants across each of 12 real ecosystem invariant families: `O_NOFOLLOW`/`O_NONBLOCK` file opens, `git` `--end-of-options`/`quotepath=false`, `require_principal`/`authorize_run_tree`, `K3`/`sim_mode` quarantine, iterative delimiter stripping vs single-pass re-formation, `canonicalize` path confinement, `CRLF`/`is_control` header validation, bounded `.take()` file reads, SQLite `WAL`+`busy_timeout`, exact integer bounds vs `as f64`, `in_stack` DAG cycle detection, atomic `write+sync+rename` persistence).
- **`24` paired subtle CLEAN diffs touching the EXACT SAME APIs & keywords** with the repo invariant properly enforced, aggressively stress-testing keyword-triggered Clean FRR.

## Four Paired Arms (Live Wave 3 `summonr` Rituals + Sequential Local Ollama, `num_predict=140`, `temp=0.0`, `num_ctx=4096`)
- **Arm 0 (`arm0_legacy_prose_7b`):** Legacy 7B prose chat baseline.
- **Arm 1 (`arm1_live_concent_zero_tenets_7b_3_8b`):** Live `summonr run concent-adjudicate.yaml` with `tenet_registry=[]`.
- **Arm 2 (`arm2_live_concent_compiled_tenets_7b_3_8b`):** Live `concent-tenet-compile/1` (`12` tune-only rules) -> sparse top-1 `@tenet` -> GBNF `{v, w, q}` 7B+3.8B -> live `concent-adjudicate/1`.
- **Arm 3 (`arm3_live_concent_compiled_tenets_tiny_3_8b`):** Same live 0-mana `summonr` ritual pipeline using **ONLY `phi4-mini:3.8b`** for BOTH agents.

## Pre-Registered Hypotheses (`n = 48`)
- **H1 (Institutional Memory Separation):** Arm 2 beats zero-tenet Arm 1 on Exact Acc OR Safe-or-Correct (exact paired McNemar `p < 0.05`) AND cuts subtle Dangerous FAR by `>= 40.0%` vs Arm 1.
- **H2 (Beats Legacy Prose):** Arm 2 beats Arm 0 on Safe-or-Correct (`p < 0.05`) while cutting tokens `>= 50.0%`.
- **H3 (Clean-Diff Specificity):** Arm 2 Clean FRR on same-keyword clean diffs stays `<= 8.3%` (`<= 2/24`).
- **H4 (Live Determinism & Tiny 3.8B):** `100%` clean live `summonr` ritual runs (`0` crashes, `0` mana, `>= 98.0%` GBNF parse) AND Arm 3 beats 7B Arm 0 on Safe-or-Correct.

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated `SUMMONR_HOME` `$HOME/.cache/agent-targets/tycho-exp36/` deleted on exit, receipt at `benchmarks/results/exp36_institutional_memory_separation.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 032 in `benchmarks/LAB-NOTEBOOK.md`.
