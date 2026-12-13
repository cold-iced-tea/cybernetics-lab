# Exp 12: External 6-Crate Rust Generalization Shootout

- **Created:** 2026-12-13
- **Track:** Track 1 — Out-of-Distribution External Rust Generalization
- **Corpus:** 22 real-world ground-truth bug commits (36 gold hunks) across 6 unseen Rust crates (`http`, `httparse`, `rust-url`, `semver`, `tar-rs`, `toml`) from `<HOME>/bughunt-bench/external-gold/ext-*.json` and `<HOME>/bughunt-bench/external-repos/`.
- **Zero Summonr/Scry Tuning Bias:** None of these crates were used during Leyline or Marain development or Exp 9 tuning.

## Hypothesis
Leyline + Marain with body-FTS5 (`cb44400`, Arm E) generalizes out-of-distribution to unseen real-world Rust crates, achieving:
1. Higher or statistically equivalent Exact Symbol and File-Only localization accuracy vs `rg_slice` (Arm A) and baseline Leyline v0.1 Marain (Arm C) within a 5-call exploration budget (`temp=0.0`, `qwen2.5-14b`).
2. Lower `@not_found` / empty-search rates than baseline Leyline v0.1 Marain (Arm C) due to body-FTS5 indexing of literals, identifiers, and error strings.
3. Substantial zero-GPU token compression from Marain compact format vs JSON across all 6 external crates' `find`/`deps`/`read` payloads.

## Kill Criteria
- **Harness integrity:** Mock smoke test must complete all 22 cases × 3 arms = 66 episodes with 0 harness/index errors before any live GPU spend.
- **Generalization kill:** If Arm E (`leyline_body_fts_marain`) underperforms Arm A (`rg_slice`) on Exact Symbol accuracy by >10 percentage points or fails to reduce `@not_found` rate vs Arm C (`leyline_marain_v1`), body-FTS5 does not generalize cleanly to external Rust crates.

## Experimental Design
- **Arms (3):**
  - **Arm A (`rg_slice`)**: `rg_search` + 100-line `read_slice`
  - **Arm C (`leyline_marain_v1`)**: baseline `v0.1` `leyline` (`find`, `deps`, `read` in Marain) using `leyline_v1.sqlite`
  - **Arm E (`leyline_body_fts_marain`)**: `cb44400` `leyline` (`find` with body-FTS5, `deps`, `read` in Marain) using `leyline_v3.sqlite`
- **Model & Budget:** `qwen2.5-14b` via `gpu-broker` (`http://127.0.0.1:18500/v1`), `temperature=0.0`, max 5 exploration tool calls + `submit`.
- **Redaction:** Symptom prompt built from `summary` + `category` + `tags` with exact file paths and target symbol names deterministically masked (`<target>`), matching Exp 9's rigor.
- **Ground Truth:** Target files (`by_file.keys()`) and target symbols resolved from each gold hunk's line range in the buggy `target` commit via the Leyline SQLite `nodes` table (with fallback to enclosing Rust item / file-level const when outside a `fn`/`method`).
- **Zero-GPU Compression Benchmark:** Measures JSON vs Marain character and estimated token counts for `find`, `deps`, and `read` across all 6 external crates.

## Results Destination
- Mock smoke test: `../results/exp12_external_rust_mock.json`
- Live run: `../results/exp12_external_rust_qwen14b.json`
- Manifest receipt: `../MANIFEST.jsonl` via `lab_ctl.py record`
