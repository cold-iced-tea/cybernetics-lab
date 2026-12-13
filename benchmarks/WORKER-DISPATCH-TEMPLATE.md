# COLAB WORKER DISPATCH CARD — [EXP-ID / CELL-NAME]

You are an Assistant Researcher executing a single, pre-registered experiment cell in Colab (or locally for 0-CU pre-flight cells). Follow this spec literally. Do not improvise scope, change splits, or smooth over failures.

## 1. Pinned Environment & Repos
- **Target Repo(s) & SHAs:**
  - `summonr`: `<commit-sha>`
  - `scry`: `<commit-sha>`
  - `leyline`: `<commit-sha>`
  - `marain`: `<commit-sha>`
  - `summonr-lab-data`: `<commit-sha>`
  - **Subject Repo (if external):** `<e.g., huggingface/transformers @ sha>`
- **Model & Decoding:** `<model-id>`, `temp=<0.0>`, `max_turns=<N>`, `max_tool_calls=<N>`
- **Compute / Endpoint:** `<Colab GPU / endpoint URL, e.g. http://127.0.0.1:18500/v1 via gpu-broker>`
  - **Do NOT touch:** `<e.g., 127.0.0.1:18510/v1 or other occupied ports>`
- **Output Directory:** `<e.g., benchmarks/results/exp_name/>` (write only here; append metadata to `MANIFEST.jsonl`)

## 2. Dataset & Split Rules
- **Input Dataset:** `<path/to/dataset.jsonl>` (`n = <count>`)
- **Split:** `<tune | blind holdout>` (no tuning or prompt iteration on holdout)
- **Redactions / Sanitization:** `<e.g., target symbol redacted; verify scrub_status=CLEAN>`

## 3. Arm(s) & Exact Commands to Run
- **Arm A:** `<exact CLI / script command>`
- **Arm B:** `<exact CLI / script command>`
- **Stop / Abort Conditions:**
  - Halt immediately and escalate if: `tool_adoption == 0%`, `JSON_parse_failures > 0`, `scrub_status != CLEAN`, or endpoint collision occurs.

## 4. Negative Constraints (DO NOT)
- Do NOT edit the benchmark harness, oracle, or dataset splits mid-run.
- Do NOT retry failed cells silently or drop timeouts / `@not_found` misses from denominators.
- Do NOT extrapolate claims beyond the executed `n` and measured metrics.

---

## 5. Required Return Receipt (Fill Out Verbatim)

### Metadata
- **Status:** `<COMPLETE | HALTED | FAILED>`
- **Pinned SHAs Verified:** `<yes/no>`
- **Sanitization:** `scrub_status=<CLEAN | DIRTY>`
- **Tool Failures / Parse Errors:** `<count>`

### Core Scorecard
| Arm | n | Primary Outcome (95% Wilson CI) | Secondary Metric (95% CI) | Tool Adoption | @not_found Rate | Visible / Input / Cache-Read / Output Tokens | Mean Turns / Calls | Wall-Clock |
| :--- | :-: | :--- | :--- | :-: | :-: | :--- | :-: | :-: |
| Arm A | | | | | | | | |
| Arm B | | | | | | | | |

### Paired Statistics (if multi-arm on same n)
- **Two-Sided Exact McNemar:** `n01=<>, n10=<>, p=<>`

### Honest Misses & Anomalies
- List every timeout, `@not_found` bottleneck, outlier cell, or unexpected behavior observed—never omit misses.

### Artifact Paths
- Raw traces / logs: `<path>`
- `MANIFEST.jsonl` entry ID: `<id>`
