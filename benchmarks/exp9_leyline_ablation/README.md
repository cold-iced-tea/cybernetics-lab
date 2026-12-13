# Exp 9 — Leyline + Marain 3-Arm Localization Ablation (`exp9_leyline_ablation`)

- **Dataset:** 50 blind holdout bugs from `benchmarks/exp5_organism/assay-bugs.jsonl` (`split == "holdout"`, 29 `scry@cbebb31b`, 21 `summonr@c8598682`).
- **Confound fix (vs. `rep_0`):** Arms B & C receive an explicit Leyline-first tool interface (`leyline_find`, `leyline_deps`, `leyline_read`, `submit`) with no raw Bash / `rg` bias, guaranteeing genuine graph tool adoption.
- **Arms (same model `Qwen/Qwen2.5-14B-Instruct-AWQ`, `temp=0.0`, max 5 exploration tool calls):**
  - **Arm A (`rg_slice`):** `rg_search` + 100-line `read_slice` + `submit`
  - **Arm B (`leyline_json`):** `leyline` (`find`, `deps`, `read`) in JSON format + `submit`
  - **Arm C (`leyline_marain`):** `leyline` (`find`, `deps`, `read`) in Marain compact format + `submit`
- **Prompt hygiene:** Target symbol names are deterministically masked as `<target>` and test function prefixes are stripped from `repro_summary` so localization is genuinely non-trivial while retaining authentic symptom clues.
- **Primary metric:** Exact `file:symbol` localization accuracy within 5 tool calls (Wilson 95% CIs + exact paired McNemar tests: B vs A, C vs A, C vs B).
- **Secondary metrics:** File-only accuracy, total visible tokens (vLLM API `total_tokens` and tool observation tokens), turns, tool calls, tool adoption rate, and wall-clock time.
- **Results destination:** `../results/exp9_leyline_ablation_*.json`
