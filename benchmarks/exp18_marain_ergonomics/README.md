# EXP-18: Marain v0.2.1 Small-Model Ergonomics & UID Profiler (0 CU)

- **Status:** Pre-registered (frozen prior to live Ollama execution)
- **Date:** 2026-12-13
- **Compute Budget:** Strictly `0 CU` (local Ollama `http://127.0.0.1:11434`, sequential, `temperature=0.0`, `num_ctx <= 4096`, per-call timeout `<= 45s`)
- **Roadmap Target:** Marain `#7` (Wave 2A / Marain v0.3 grammar simplification & ergonomics)
- **Pinned Repositories:**
  - `summonr`: `7758085`
  - `scry`: `cbebb31`
  - `leyline` (`leyline-body-fts` v3): `9e1d689` (main `78ed2ec`)
  - `marain`: `97d91c2`
  - `summonr-lab-data`: `8e53b4a`

## 1. Pre-Registered Hypotheses

1. **H1 (Token Compression):** Canonical Marain `v0.2.1` (**Arm M2**) achieves `>= 35%` prompt-token reduction (`compression_ratio >= 1.54x`) relative to verbose `leyline --format json` (**Arm R**) across grounded Rust symbol-localization, dependency-navigation, source-read, and absence tasks, as measured by exact Ollama `prompt_eval_count`.
2. **H2 (Small-Model Grammar Friction):** On 2B–7B local models (`qwen2.5-coder:7b`, `phi4-mini:3.8b`, `granite3.3:2b`), terse Marain `v0.2.1` sigils — specifically provenance/direction glyph pairs (`=`, `~`, `<-`, `->`), 4-space/6-space file-scoped indentation blocks, `xN` multiplicity suffixes, and opaque `sig=`/`body=` hash noise — induce measurable symbol-misattribution or parse errors compared to Arm R (especially on 2B–4B models).
3. **H3 (UID / Explicit-Framing Recovery):** An explicit-framing ablation (**Arm M2-UID**, candidate Marain v0.3 style: retaining line-oriented compactness while replacing cryptic provenance/direction sigils with readable directional labels, flattening indented file-scoped blocks to explicit `file:symbol` leaves, and omitting unrequested `sig=`/`body=` hashes) recovers accuracy (`acc@5` and exact match) to within parity of or above Arm R while preserving `>= 30%` prompt-token savings over Arm R.
4. **H4 (Epistemic Abstention):** On `@not_found` / `@none` tasks, explicit epistemic markers (`@not_found do_not_infer=true`) yield `>= 85%` honest abstention across models without hallucinated symbol IDs.

## 2. Pre-Registered Kill Criteria & Telemetry Discipline

- **Zero Fabrication:** Ollama's `/api/generate` exposes output-token `logprobs` (`token`, `logprob`, `bytes`), not prompt-token logprobs. Record `"prompt_surprisal_status": "unsupported_by_ollama_api"` and `"output_surprisal_status": "supported_output_tokens_only"` honestly; compute real output-token surprisal (`-logprob`) and output surprisal variance, plus `prompt_eval_duration` and `eval_count`. Never synthesize prompt logprobs.
- **Transport Failure Halt:** If local Ollama crashes or transport/timeout errors exceed `20%` of scheduled calls, halt and record exact failure counts in all denominators rather than retrying silently or dropping failed rows.
- **Sanitization (`scrub_status=CLEAN`):** Zero owner names, emails, or local home-directory paths anywhere in `benchmarks/exp18_marain_ergonomics/`, `benchmarks/results/exp18_marain_ergonomics.json`, or `MANIFEST.jsonl`.
- **Workspace & `/tmp` Hygiene:** All scratch SQLite indexes stay in `benchmarks/.tmp/`; zero cargo targets or large scratch in `/tmp`.

## 3. Dataset Design (`n = 24` Paired Grounded Tasks)

Drawn deterministically from real `leyline` v3 indexes of `marain`, `scry`, and `summonr` (8 tasks per repo, 6 tasks per category):

1. **Type A — Symbol Localization (`find`, 6 tasks):** Given a `leyline find` result list, localize the exact `file:symbol` matching a grounded description/signature/line constraint.
2. **Type B — Grouped Dependency Navigation (`deps`, 6 tasks):** Given a symbol's dependency graph (incoming `<-` callers/tests vs outgoing `->` callees/types, `=` exact vs `~` heuristic, file-scoped 4/6-space blocks, `xN` multiplicity), extract the exact set of incoming callers or outgoing callees with full `file:symbol` IDs.
3. **Type C — Source & Span Reading (`read`, 6 tasks):** Given a `@sym` + `@src <bytes>` frame, identify the exact symbol ID, line span (`Lstart-end`), and a called helper/type from the body.
4. **Type D — Epistemic Absence & Quarantine (`@not_found` / `@none`, 6 tasks):** Real `leyline find` queries that return zero matches (`@not_found do_not_infer=true`) or empty dependency directions (`@none`), testing whether the model abstains (`status: "not_found"` / `"none"`, `answers: []`) rather than fabricating a symbol.

## 4. Arms & Model Matrix

- **Arms (3):**
  - `arm_r`: Verbose `leyline --format json` (Raw JSON baseline)
  - `arm_m2`: Canonical Marain `v0.2.1` wire format per `marain/SPEC.md`
  - `arm_m2_uid`: Explicit-framing / UID-smoothed Marain ablation (v0.3 candidate)
- **Models (3 distinct families, 0 CU local Ollama):**
  - `qwen2.5-coder:7b` (Qwen2.5 family)
  - `phi4-mini:3.8b` (Phi-4 family)
  - `granite3.3:2b` (Granite 3.3 family)
- **Total Live Evaluations:** `3 models x 3 arms x 24 tasks = 216` sequential Ollama calls.

## 5. Statistical Tests

- Exact accuracy (`acc@1` / `exact_match` and `acc@5`) with **Wilson 95% confidence intervals**.
- **Two-sided exact McNemar test** (`n01`, `n10`, exact binomial `p`) on paired task outcomes (`arm_r` vs `arm_m2`, `arm_m2` vs `arm_m2_uid`, `arm_r` vs `arm_m2_uid`), both pooled and per model family.
- Per-sigil error taxonomy (`json_parse_error`, `direction_inversion`, `provenance_misread`, `scoped_prefix_drop`, `multiplicity_misread`, `hash_or_header_noise`, `epistemic_hallucination`, `truncated_or_partial_id`).

## 6. Results Destination

- Profiler & dataset builder: `benchmarks/exp18_marain_ergonomics/run_exp18.py`
- Frozen dataset snapshot: `benchmarks/exp18_marain_ergonomics/dataset.json`
- Final receipt JSON: `benchmarks/results/exp18_marain_ergonomics.json`
- Manifest record: `benchmarks/MANIFEST.jsonl`
