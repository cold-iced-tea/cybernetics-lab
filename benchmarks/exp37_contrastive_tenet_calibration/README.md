# Experiment 37 — Breaking the Exp 36 Abstention Cliff via Contrastive `@tenets` & L2 Predicate Compilation on the Complete Live 3-Stage 0-Mana Trilogy (`0.00 CU`)

## Research Question
Exp 36 proved that live `@tenet` rules smash zero-tenet `concent-adjudicate/1` (`15–0`, `p = 6.1e-5`, FAR `58.3% -> 0.0%`, Clean FRR `0.0%`), while exposing an **89.6% abstention cliff** (`Exact Acc = 10.4%`) caused by warning-only tenets making the Skeptic escalate even compliant diffs.
Exp 37 tests TWO principled fixes on the exact `n = 48` Exp 36 subtle repo-invariant benchmark (`24` subtle defects + `24` paired same-keyword clean diffs, `tune_overlap = 0`), executing **EVERY Arm 0/1/2/3 case through ALL THREE ACTUAL Wave 3 0-mana rituals** (`Stage 1 concent-tenet-compile/1` -> `Stage 2 concent-shutter-prep/1` -> `Stage 3 concent-adjudicate/1`) inside an isolated `SUMMONR_HOME`:
1. **Contrastive Presence/Absence `@tenets` (`Arm 1`):** Explicitly encode BOTH `SAFE_IF` (required guard) AND `VIOLATION_IF` (missing guard), instructing the Skeptic to agree (`v="A"`) whenever the required guard is visibly present in `foveated_diff_block`.
2. **L2 Deterministic Predicate Compilation + Contrastive L3 (`Arm 2` 7B+3.8B, `Arm 3` Tiny 3.8B):** Compile deterministic presence/absence invariants into `concent-tenet-compile/1`'s `l2_static_tenets` (`8` static L2 checks) while keeping semantic invariants (`4` rules) in Contrastive L3 `l3_sparse_tenets`.

## Pre-Registered Hypotheses (`n = 48`)
- **H1 (Contrastive Calibration Beats Warning-Only Abstention):** Arm 1 beats Arm 0 on Autonomous Exact Acc by `>= +20pp` (exact paired McNemar `p < 0.05`) and cuts INQUEST abstention while keeping Subtle FAR `<= 8.3%` (`<= 2/24`) and Clean FRR `<= 4.2%` (`<= 1/24`).
- **H2 (L2 Compilation Crushes Both Abstention & Tokens):** Arm 2 achieves `>= 75.0%` Exact Acc, `>= 95.0%` Safe-or-Correct, `<= 4.2%` Subtle FAR, `<= 4.2%` Clean FRR, and `>= 40.0%` token cut vs Arm 0.
- **H3 (Full 3-Stage Live Trilogy Determinism):** `100%` clean live executions across Stage 1 + Stage 2 + Stage 3 (`0` crashes, `0` ritual mana, `>= 98.0%` GBNF `{v, w, q}` parse).
- **H4 (Tiny 3.8B Calibration):** Arm 3 achieves `>= 70.0%` Exact Acc AND `>= 95.0%` Safe-or-Correct at `<= 55.0%` of Arm 0 tokens.

## Hygiene
- `0.00` Colab CU, `tune_overlap = 0`, `scrub_status = CLEAN`, isolated `SUMMONR_HOME` `$HOME/.cache/agent-targets/tycho-exp37/` deleted on exit, receipt at `benchmarks/results/exp37_contrastive_tenet_calibration.json`, SHA-256 in `benchmarks/MANIFEST.jsonl`, Entry 033 in `benchmarks/LAB-NOTEBOOK.md`.
