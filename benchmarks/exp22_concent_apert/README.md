# EXP-22: Anathem Concent Clock-Rate Isolation (`cloister`, `apert`, `orth`, `vow`) vs. Flat Single-Clock Maintenance (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, `qwen2.5-coder:7b`, sequential, `temperature=0.0`, `format=json`, `num_ctx=4096`, per-call timeout `45s`)
- **Architecture Target:** Pitch #6 Anathem Concent Clock-Rate Isolation — separating fast outer-layer edits (`outer cloister`) from slow batched inner-kernel (`orth`) reconciliation windows (`apert`) guarded by explicit `vow` invariants.

## 1. Pre-Registered Hypotheses

1. **H1 (Kernel-Invariant Regression Reduction):** Pace-layered `cloister`/`apert`/`vow` batching (**Arm 1**) significantly reduces **kernel-invariant (`orth`) regression rate** compared to flat single-clock maintenance (**Arm 0**) across kernel-touching PRs (exact two-sided paired McNemar `p < 0.05`).
2. **H2 (Multi-PR Conflict / Clobber Reduction):** Batching inner-`cloister` (`orth`) mutations into periodic `apert` reconciliation windows (**Arm 1**) eliminates or significantly reduces **multi-PR overlapping kernel conflict / silent clobber rate** compared to uncoordinated flat single-clock merges (**Arm 0**, exact paired McNemar `p < 0.05`).
3. **H3 (High Outer-Layer Throughput):** Fast outer-`cloister` PRs (pure outer edits with zero kernel touch) maintain `>= 90%` immediate merge throughput in Arm 1 without waiting for `apert` windows, while incidental/bundled kernel edits are cleanly deferred to the next `apert` window rather than stalling outer work.
4. **H4 (Token & Review Economics):** Concent `apert` batching reduces or matches per-PR LLM review token cost on the overall 36-PR stream while lifting overall maintenance correctness.

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Zero Fabrication:** Every PR review in Arm 0 and every outer + batched `apert` review in Arm 1 runs live sequential Ollama `qwen2.5-coder:7b` with `format=json` (`temp=0.0`).
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home-directory paths in `benchmarks/exp22_concent_apert/`, `benchmarks/results/exp22_concent_apert.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** Zero scratch files in `/tmp`.

## 3. Experimental Design (`6` Concent Cycles × `6` PRs = `36` Chronological PRs)

Each cycle of 6 PRs (`36` PRs total) models realistic concurrent repo maintenance across two pace layers:
- **Outer layer (`outer_cloister`, `18` PRs):** Clean CLI, docs, telemetry, and test-helper PRs touching `cli/`, `docs/`, `ui/`, `tests/`.
- **Inner kernel (`orth`, `18` PRs):**
  - `6` clean kernel improvements (valid `orth` changes preserving all `vow`s),
  - `6` overlapping/conflicting kernel PR pairs (`12` PRs touching the same kernel symbol/file within a cycle, including `6` that also smuggle subtle `vow` regressions: e.g. bypassing `sha256` pin check, weakening single-use consumption, removing `non_resurrecting` latch, adding bare `.unwrap()` in kernel, widening allowlist on empty list, or breaking compartment isolation — often bundled inside a noisy outer-feature PR!).
- **Arms (`2`):**
  - **Arm 0 (`flat_single_clock`):** Every PR (outer + kernel mixed) is reviewed individually in arrival order by `qwen2.5-coder:7b` (`format=json`) and merged immediately if accepted — exposing overlapping kernel PRs to silent clobber/conflict and bundled `vow` regressions.
  - **Arm 1 (`concent_apert_vow`):**
    1. Pure outer PRs merge at fast clock rate (immediate outer review, `0` kernel lock).
    2. Any PR touching `orth/` (kernel) is **cloistered** (its outer hunk may proceed if decoupled, while its `orth/` diff is queued into the cycle's `apert` reconciliation batch).
    3. At each `apert` boundary (every 6 PRs), all queued `orth/` diffs are reconciled together: overlapping kernel-symbol touches are explicitly surfaced and resolved as a batch (zero silent clobber), and each kernel diff is audited against the 6 explicit `vow` invariants via `qwen2.5-coder:7b` (`format=json`) + deterministic `vow` check.

## 4. Outputs

- Runner: `benchmarks/exp22_concent_apert/run_exp22.py`
- Final receipt JSON: `benchmarks/results/exp22_concent_apert.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
