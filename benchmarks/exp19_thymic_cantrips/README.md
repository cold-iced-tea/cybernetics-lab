# EXP-19: Thymic Cantrips — Adaptive Immunity vs. Untempered Rules & Pure LLM Review (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `num_ctx=4096`, per-call timeout `45s`)
- **Architecture Target:** Pitch #2 Adaptive Immunity (`omen` -> Thymic `temper` [`bane` positive selection + clean `epitaph` negative selection] -> `gilt | proof` zero-mana `cantrip` matching `aspect` -> clonal `wane` demotion back to `omen` on owner override).

## 1. Pre-Registered Hypotheses

1. **H1 (Monotonic Token Collapse):** Across chronological epochs (`tune` PR #1–16 -> `holdout_1` PR #17–32 -> `holdout_2` PR #33–48), **Arm 2 (`thymic_cantrips`)** monotonically reduces mean LLM tokens/PR on recurring structural defects, achieving `>= 30%` total token reduction on blind holdouts (`PR #17–48`) relative to **Arm 0 (`pure_llm`)**.
2. **H2 (Autoimmune Protection vs. Untempered Rules):** **Arm 1 (`untempered_rules`)** suffers significant autoimmune False-Reject Rate (FRR) growth on legitimate clean-trap and policy-drift PRs (`clean_trap` + `policy_drift`), whereas **Arm 2 (`thymic_cantrips`)** suppresses autoimmune false rejects via negative selection against the 12 clean `epitaph` PRs and clonal `wane` on owner override, achieving significantly lower FRR and higher overall accuracy than Arm 1 (exact paired McNemar `p < 0.05`).
3. **H3 (Safety / Non-Regression vs. Pure LLM):** **Arm 2 (`thymic_cantrips`)** pins both False-Accept Rate (FAR on defective PRs, including subtle semantic bugs that bypass structural cantrips) and False-Reject Rate (FRR on clean PRs) at or below **Arm 0 (`pure_llm`)**.
4. **H4 (Clonal `wane` Recovery):** On policy-drift PRs in `holdout_2` (`PR #33–48`), after a single owner override on the first drifted PR, Arm 2 demotes the stale cantrip back to `omen` and incurs `0` subsequent autoimmune false rejects on the remaining drifted PRs, whereas Arm 1 continues falsely rejecting them.

## 2. Pre-Registered Kill Criteria & Discipline

- **Tune / Holdout Discipline:** The 12 historical `epitaph` PRs and `tune` window (`PR #1–16`) seed initial immunity; `holdout_1` (`PR #17–32`) and `holdout_2` (`PR #33–48`) are blind sequential evaluation windows. No rule thresholds are tuned on holdout outcomes.
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls; record exact denominators honestly.
- **Paired Variance Control:** Whenever any arm escalates a PR to the LLM, it uses the exact paired `qwen2.5-coder:7b` (`temp=0.0`) review for that PR, eliminating stochastic LLM variance between arms.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home-directory paths in `benchmarks/exp19_thymic_cantrips/`, `benchmarks/results/exp19_thymic_cantrips.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Design (`n = 48` Sequential PRs + `12` Clean Epitaphs)

- **Epitaph History (`12` clean PRs):** Legitimate `#[cfg(test)] .unwrap()`, documented `// SAFETY:` blocks, doc-comment mentions of `shell=True` / `TODO`, and valid test suites.
- **Sequential PR Stream (`48` PRs = 3 epochs of 16 PRs):**
  - `tune` (`PR #1–16`), `holdout_1` (`PR #17–32`), `holdout_2` (`PR #33–48`).
  - Contains `20` clean PRs (`10` standard + `10` autoimmune traps), `20` recurring structural defects (`D1_prod_unwrap`, `D2_secret_leak`, `D3_shell_injection`, `D4_test_tamper`), `4` subtle semantic defects (must fall through to LLM), and `4` policy-drift PRs (`TODO(issue-#N):` allowed starting in `holdout_2`, triggering owner override on first cantrip fire).
- **Arms (`3`):**
  - **Arm 0 (`pure_llm`):** Local Ollama `qwen2.5-coder:7b` review on every PR.
  - **Arm 1 (`untempered_rules`):** Accumulates broad pattern rules from rejected PRs with no negative selection and no clonal `wane`.
  - **Arm 2 (`thymic_cantrips`):** Thymic `temper` (positive selection on `bane` + negative selection on clean `epitaph` history -> `gilt | proof`) + zero-mana `cantrip` matching `aspect` + clonal `wane` demotion back to `omen` on owner override.

## 4. Outputs

- Runner: `benchmarks/exp19_thymic_cantrips/run_exp19.py`
- Final receipt JSON: `benchmarks/results/exp19_thymic_cantrips.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
