# EXP-26: North Star Pitch #9 — The Living Concent (`tenet`, `crux`, `colloquy`, `schism`) on No-Spoiler Raw Diffs (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, cross-family `qwen2.5-coder:7b` + `phi4-mini:3.8b`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **No-Spoiler Discipline:** All written root-cause, repro, and symptom prose hints are stripped. Models inspect **ONLY** `file_path` + raw unified `DIFF` (eliminating Exp 25b's Arm 0 prose-hint ceiling).

## 1. Pre-Registered Hypotheses

1. **H1 (Dangerous FAR & Safe-or-Correct vs. Legacy Prose Chat):** **Arm 2 (`living_concent_colloquy`: Agent A `@crux` -> 0-token deterministic `witness_line` grounding check -> Agent B adversarial refutation / `@schism` -> unresolved schism abstains to `inquest`)** lowers dangerous False-Accept Rate (FAR) and significantly improves `safe_or_correct` over **Arm 0 (`legacy_prose_chat`)** (exact two-sided paired McNemar `p < 0.05`).
2. **H2 (Clean FRR & Verbatim Witness Grounding):** **Arm 2** lowers clean-PR False-Reject Rate (FRR) vs **Arm 0** and enforces 0-token verbatim `witness_line` grounding (measuring exact grounded vs hallucinated witness rate).
3. **H3 (Inter-Agent Handoff Compression >= 30%):** Arm 2's compact machine-typed `@crux` handoff from Agent A (`qwen2.5-coder:7b`) to Agent B (`phi4-mini:3.8b`) reduces inter-agent handoff payload tokens by `>= 30%` relative to Arm 0's English prose review.

## 2. Three Paired Arms (`n = 48` No-Spoiler Raw Diffs: `24` Subtle Defects + `24` Paired Clean Diffs)

- **Arm 0 (`legacy_prose_chat`):** Agent A (`qwen2.5-coder:7b`) writes an English prose review of the raw diff -> Agent B (`phi4-mini:3.8b`) reads prose + diff and decides `ACCEPT | REJECT`.
- **Arm 1 (`wave3_single_agent_055`):** Single agent (`qwen2.5-coder:7b`) with structured `@aspect` + calibrated `0.55` wager floor (`ACCEPT | REJECT | ABSTAIN`).
- **Arm 2 (`living_concent_colloquy`):** Agent A emits machine-typed `@crux` (`verdict`, `tenet`, verbatim `witness_line`, `counterexample`, `wager`) -> 0-token deterministic grounding checker verifies `witness_line` exists verbatim in the diff -> Agent B (`phi4-mini:3.8b`) runs adversarial refutation (`CONFIRM | SCHISM`) -> unresolved `@schism`, ungrounded witness, or `wager < 0.55` abstains cleanly to `inquest` (`ABSTAIN`).

## 3. Outputs

- Runner: `benchmarks/exp26_living_concent_colloquy/run_exp26.py`
- Final receipt JSON: `benchmarks/results/exp26_living_concent_colloquy.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
- Lab Notebook: `benchmarks/LAB-NOTEBOOK.md` Entry 017
