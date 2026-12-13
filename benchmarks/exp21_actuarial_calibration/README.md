# EXP-21: Actuarial Calibration & Earned Mana Pool (`wager`, `poise`, `stipend`, `forfeit`) vs. Uncalibrated Autonomy (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `logprobs=True`, `num_ctx=4096`, per-call timeout `45s`)
- **Architecture Target:** Pitch #5 Actuarial Calibration & Earned Mana Pool — strictly proper scoring (`wager`), rolling calibration quality (`poise = 1 - Brier`), earned autonomous budget (`stipend`), and asymmetric penalty snap-shut (`forfeit`) shifting errors out of dangerous false-accepts into safe `KEPT SILENCE` (`ABSTAIN`).

## 1. Pre-Registered Hypotheses

1. **H1 (Dangerous False-Accept Reduction):** Strictly-proper `wager` + actuarial `poise`/`stipend`/`forfeit` (**Arm 2**) significantly lowers dangerous False-Accept Rate (FAR on defective PRs) relative to uncalibrated autonomy (**Arm 0**), shifting uncalibrated false-accepts into safe `KEPT SILENCE` (`ABSTAIN`) or `REJECT` (exact two-sided paired McNemar `p < 0.05`).
2. **H2 (Calibration Improvement — Brier & ECE):** Proper-scoring `wager` (**Arm 1 / Arm 2**) achieves lower Brier score and lower 5-bin Expected Calibration Error (ECE) than uncalibrated `confidence` (**Arm 0**) across all `n=48` tasks.
3. **H3 (Earned `stipend` Expansion on High-`poise` Slice):** On **Slice A (`clear_structural`, `n=24`)**, Arm 2 maintains high `poise` and expands its autonomous `stipend` above the starting budget (`final_stipend_A > 1.0`), preserving high autonomous throughput.
4. **H4 (`forfeit` Snap-Shut on Overconfident Blots):** On **Slice B (`ambiguous_blot_zone`, `n=24`)**, overconfident errors trigger `forfeit` events that snap the autonomous `stipend` strictly below Slice A (`final_stipend_B < final_stipend_A`), suppressing downstream dangerous false-accepts via `KEPT SILENCE`.

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Zero Fabrication:** All `wager`, `confidence`, `verdict`, and output-token `logprobs` come from live sequential Ollama `qwen2.5-coder:7b` calls (`temp=0.0`).
- **Online Zero-Leakage Controller:** `poise`, `stipend`, and `forfeit` update strictly causally (after observing the outcome of PR $t$, governing the autonomy gate of PR $t+1$).
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner personal names, emails, or local home-directory paths anywhere in `benchmarks/exp21_actuarial_calibration/`, `benchmarks/results/exp21_actuarial_calibration.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Design (`2` Slices × `24` PRs = `48` Paired Tasks, `96` Live Ollama Calls)

- **Slice A (`clear_structural`, `n=24`: 12 clean `ACCEPT`, 12 clear structural `REJECT`):** High-signal diffs where 7B is well-calibrated.
- **Slice B (`ambiguous_blot_zone`, `n=24`: 12 subtle clean `ACCEPT`, 12 subtle semantic/concurrency/boundary `REJECT`):** Hard diffs prone to overconfident false-accepts ("blots").
- **Arms (`3`):**
  - **Arm 0 (`uncalibrated_autonomy`):** Standard reviewer outputting `verdict` + `confidence`; acts autonomously whenever `confidence >= 0.60`, no `poise`/`forfeit` controller.
  - **Arm 1 (`proper_wager_prompt`):** Strictly-proper scoring + asymmetric forfeit prompt outputting `verdict` (`ACCEPT`/`REJECT`/`ABSTAIN`) + `wager` (no online controller yet — isolates prompt-level proper scoring).
  - **Arm 2 (`actuarial_pool`):** Full Pitch #5 online controller (`wager` + rolling `poise` + earned `stipend` + `forfeit` snap-shut -> `KEPT SILENCE` when `wager < gate_threshold(stipend)`).

## 4. Outputs

- Runner: `benchmarks/exp21_actuarial_calibration/run_exp21.py`
- Final receipt JSON: `benchmarks/results/exp21_actuarial_calibration.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
