# EXP-26c: Pitch #9 Cybernetic Law of Directional Asymmetry (`@vouch` vs. `@crux` Burden of Proof) (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, cross-family `qwen2.5-coder:7b` Agent A + `phi4-mini:3.8b` Agent B, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Dataset:** Exact same `n = 48` NO-SPOILER raw diffs from Exp 26 & Exp 26b (`24` subtle defects + `24` paired clean diffs, zero written prose hints).

## 1. Locked Primary Rule (`Arm 3: directional_asymmetric_colloquy`)

- **On Agent A `@vouch` (`ACCEPT`):** Strict fail-closed approval — requires `wager >= 0.85` AND **zero** Agent B safety warning (ANY Agent B `@schism` objecting to an `@vouch` routes immediately to `inquest` / `ABSTAIN` — low bar to warn against silent bug approval).
- **On Agent A `@crux` (`REJECT`):** Requires 0-token verbatim diff-line `witness_line` + `wager >= 0.55`; Agent B can **ONLY** overturn a grounded `@crux` to `inquest` if Agent B passes a 0-token verbatim grounded `counter_witness_line` + concrete `counterexample` check (high bar to dismiss a grounded bug claim).

## 2. Pre-Registered Simultaneous Pareto Gates (Primary Locked `vouch_floor = 0.85`)

1. **H1 (Safety / FAR):** `dangerous_far <= 8.3%` (`<= 2/24`) AND `safe_or_correct >= 91.7%` beating **Arm 0 (`legacy_prose_chat`, `68.8%`)** at exact paired McNemar `p < 0.01`.
2. **H2 (Low Friction / Clean FRR):** `clean_frr <= 12.5%` (`<= 3/24`) beating **Arm 0 (`58.3%`)** at exact paired McNemar `p < 0.01`.
3. **H3 (Autonomous Exact Accuracy):** `exact_accuracy >= 45.8%` (`>= 22/48`) smashing **Exp 26 Arm 1 (`2.1%`)** at exact paired McNemar `p < 1e-5`.
4. **H4 (Inter-Agent Handoff Compression):** `>= 50%` inter-agent handoff token reduction relative to **Arm 0** prose.

*Exploratory Post-Hoc Sensitivity:* Clearly labeled exploratory sensitivity table across `vouch_floor in {0.70, 0.80, 0.85, 0.90}` reported alongside the locked `0.85` primary test.

## 3. Outputs

- Runner: `benchmarks/exp26c_directional_asymmetry/run_exp26c.py`
- Final receipt JSON: `benchmarks/results/exp26c_directional_asymmetry.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 019
