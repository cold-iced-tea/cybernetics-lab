# EXP-18b: Real Shipped `leyline --format marain-v03` Small-Model Ergonomics Benchmark (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0.00 CU` (local Ollama `http://127.0.0.1:11434`, sequential, `temperature=0.0`, `num_ctx=4096`, per-call timeout `45s`)
- **Target Binary (Read-Only):** Alcuin's Wave 2A `leyline` v0.3 binary (`wave2a-leyline-v03`, `--format marain-v03`, post-Diogenes `@none` + `FromStr::Err` fixes), invoked strictly read-only with isolated `--db` inside `benchmarks/.tmp/exp18b/` (deleted on exit).
- **Reference Baseline:** Exp 18 (`exp18_marain_ergonomics.json`, `sha256=9223a9618567`) where synthetic `arm_m2_uid` achieved `87.5% acc@5`, `86.1% exact`, and `60.05%` (`2.50x`) prompt-token reduction over `arm_r`.

## 1. Pre-Registered Hypotheses

1. **H1 (Real `marain-v03` Compression):** Unedited `leyline --format marain-v03` (`arm_v03_real`) achieves `>= 35%` prompt-token reduction (`compression_ratio >= 1.54x`) relative to live `leyline --format json` (`arm_r_live`) across the 24 grounded tasks, as measured by exact Ollama `prompt_eval_count`.
2. **H2 (Real `marain-v03` Accuracy vs JSON):** `arm_v03_real` matches or exceeds `arm_r_live` on pooled `acc@5` and `exact_match` across the 3 local models (`qwen2.5-coder:7b`, `phi4-mini:3.8b`, `granite3.3:2b`, `n=72` paired calls), with fewer JSON parse errors.
3. **H3 (Parity with Exp 18 Synthetic `arm_m2_uid`):** Shipped `arm_v03_real` achieves `acc@5 >= 80%` and `exact_match >= 75%` (testing whether the real Rust encoder's extra metadata tokens such as `dur=durable conf=exact role=...` preserve or erode Exp 18's `87.5% acc@5` / `86.1% exact` synthetic `arm_m2_uid` win).
4. **H4 (Real `@not_found` & `@none` Abstention):** On the 6 live epistemic-absence tasks (4 `leyline find` `@not_found` + 2 `leyline deps --direction out --edge-kinds TESTS` `@none` frames emitted directly by `leyline --format marain-v03`), `arm_v03_real` achieves `>= 85%` honest abstention (`15/18+`).

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Zero Fabrication:** Ollama exposes output-token logprobs only; record `"prompt_surprisal_status": "unsupported_by_ollama_api"` and `"output_surprisal_status": "supported_output_tokens_only"`.
- **Transport Failure Halt:** Halt if Ollama transport/timeout errors exceed `20%` of scheduled calls; never silently drop failed rows from denominators.
- **Zero Synthetic Edits to `arm_v03_real`:** Feed stdout of `leyline --format marain-v03` verbatim into the prompt (document any payload exceeding `num_ctx=4096` honestly).
- **Sanitization (`scrub_status=CLEAN`):** Zero owner personal names, emails, or local home-directory paths anywhere in `benchmarks/exp18b_marain_v03_real/`, `benchmarks/results/exp18b_marain_v03_real.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** All SQLite databases live in `benchmarks/.tmp/exp18b/` and are deleted in `finally`; zero files written to `/tmp`.

## 3. Experimental Matrix

- **Tasks:** Exact `n = 24` Exp 18 task specifications across `marain`, `scry`, and `summonr` (`6 find`, `6 deps`, `6 read`, `6 epistemic_absence`).
- **Arms (`2` live arms):**
  - `arm_r_live`: Real `leyline --format json` from the same `wave2a-leyline-v03` binary.
  - `arm_v03_real`: Real `leyline --format marain-v03` verbatim stdout from the same `wave2a-leyline-v03` binary.
- **Models (`3` sequential local Ollama families):** `qwen2.5-coder:7b`, `phi4-mini:3.8b`, `granite3.3:2b` (`3 x 2 x 24 = 144` live calls).
- **Statistics:** Wilson 95% confidence intervals, exact two-sided paired McNemar (`arm_v03_real` vs `arm_r_live`, plus cross-run paired McNemar vs Exp 18 `arm_m2_uid` and `arm_m2` on identical `(model, task_id)` pairs), and per-sigil error taxonomy.

## 4. Outputs

- Runner: `benchmarks/exp18b_marain_v03_real/run_exp18b.py`
- Frozen live dataset snapshot: `benchmarks/exp18b_marain_v03_real/dataset.json`
- Final receipt JSON: `benchmarks/results/exp18b_marain_v03_real.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
