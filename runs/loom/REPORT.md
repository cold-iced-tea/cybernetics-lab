# Loom vs llama.cpp Engine Comparison — Phase B Report

## Setup

- **Model & weights (identical file for both engines):** `Qwen/Qwen3-4B-Instruct-2507`, `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (`2.33 GiB`, `unsloth/Qwen3-4B-Instruct-2507-GGUF` rev `a06e946bb6b655725eafa393f4a9745d460374c9`).
- **Context & decoding parity:** `context = 4096`, `rows / parallel = 1`, `temperature = 0`, `seed = 42`, explicit `max_tokens = 1024` passed to both engines via `generators/engine_tatqa_run.py`.
- **Ritual & isolated home:** `tatqa-summonr` v1 (`rituals/tatqa/summonr.yaml`, untouched) in `loom-home/`.
- **Engines (run one at a time alongside Gemma under `$HOME/.local/state/summonr-lab/gpu.lock`):**
  - **Loom:** `external/loom-venv/bin/loom-serve` (`hrx-loom 0.2.0`), `--device=amdgpu`, `model-4k.json` (`chat-4k`), `127.0.0.1:18491`, with `RLIMIT_MEMLOCK` raised to `unlimited` via owner `sudo prlimit`.
  - **llama.cpp:** `/mnt/vault/@vault/colony/runtime/llama.cpp/dl/llama-b12336/llama-server`, `--device Vulkan0`, `--ctx-size 4096 --parallel 1 --no-ui`, `127.0.0.1:18492`.
- **Benchmark:** 5-repeat determinism check on case 0 (`040fbb37`) + all 150 cases in `cases/tatqa-dev.jsonl`, scored once with `generators/tatqa_score.py`.

## Results

| Engine | Backend | n | Returned | Invalid (Malformed / Schema) | Invalid (Grounding Refusal) | Exact Match (95% CI) | Deterministic (5 repeats) | Mean Tokens | Total Tokens | Mean Wall ms |
|---|---|---:|---:|---:|---:|---|---|---:|---:|---:|
| `loom` | `amdgpu` (`libamdf`) | 150 | 0 | 150 | 0 | **0.0%** [0.0, 0.0] | **Yes** (1/5 unique raw responses) | 901 | 135,109 | 576 |
| `llamacpp` | `Vulkan0` | 150 | 147 | 0 | 3 | **60.7%** [52.7, 68.7] | **Yes** (1/5 unique outputs) | 866 | 129,825 | 473 |

### Malformed / Invalid Output Breakdown

- **Loom (`150/150` invalid, all schema/format failures at step `plan`):**
  - `129` `missing "expression"`
  - `14` `missing "scale"`
  - `3` `unexpected field type`
  - `2` `output is not JSON` (`expected value at line 1 column 1`, `trailing characters at line 6 column 1`)
  - `1` `output.scale: value outside enum`
  - `1` `backend truncated generation after 1024 output tokens`
- **llama.cpp (`3/150` invalid, `0` schema/format failures):**
  - `3` `invalid output: the expression uses a number that is not in the report` (Summonr's deterministic grounding check in `tatqa-calc` / `data.assert`, not malformed JSON).

### Determinism (5 Repeats on Case 0, `040fbb37`)

- **Loom (`repeat-loom.jsonl`):** All 5 repeats produced the exact same `tokens=1134`, `outcome="invalid"`, and byte-for-byte identical raw model response in `loom-home/state/summonr.db`:
  ```json
  {
    "calculation": "(3366 - 4203) / 4203 * 100",
    "unit": "percent",
    "answer": "-19.93"
  }
  ```
- **llama.cpp (`repeat-llamacpp.jsonl`):** All 5 repeats produced the exact same `outcome="returned"`, `answer=-19.91`, `scale="percent"`, `expression="(3366 - 4203) / 4203 * 100"`, `tokens=1122`.

## What This Comparison Shows — and Does Not Show

### What it shows
1. **Structured-output (`response_format` / `json_schema`) support is load-bearing for Summonr rituals.** `rituals/tatqa/summonr.yaml` instructs `"Answer with JSON only"` and relies on its step `schema` (`required: [expression, scale]`) being enforced via OpenAI `response_format: {type: "json_schema", ...}`. `llama-server` enforces the grammar and achieved `0/150` schema failures (`147/150` returned, `60.7%` EM). Loom (`hrx-loom 0.2.0`) does not implement `response_format` / `json_schema`, so Qwen3-4B invented its own JSON key names (`calculation`, `unit`, `answer`) and failed Summonr's strict schema validation on `150/150` cases (`0.0%` EM).
2. **Both engines are deterministic at `temperature=0, seed=42`** across 5 repeats on case 0 (1/5 unique raw responses on both).
3. **Comparable per-request latency and VRAM footprint once running:** Loom (`amdgpu`) averaged `576 ms` vs `llama.cpp` (`Vulkan0`) at `473 ms` (with Loom generating slightly more output tokens on average, `901` vs `866` mean total tokens, because it emitted extra JSON keys/prose). Both engines fit `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (`4096` context, single slot) comfortably beside Gemma on a single 24 GiB RX 7900 XTX.
4. **Why Summonr delegates arithmetic to code:** In the case-0 raw Loom response above, Qwen3-4B wrote the exact right expression `(3366 - 4203) / 4203 * 100` and unit `percent`, yet self-calculated `"-19.93"` instead of the true value `-19.91` (`-19.9143...`).

### What it does NOT show
1. **It does NOT show that Loom's numerical accuracy or model quality is 0%.** The 0.0% vs 60.7% EM gap is entirely explained by Loom's lack of `response_format` / `json_schema` grammar constraining combined with a ritual prompt that does not name the required JSON keys (`expression`, `scale`) in prose. Measuring raw model-quality parity between Loom and `llama.cpp` would require either grammar-constrained decoding in Loom or a prompt that explicitly specifies the JSON schema in text (which would be a separate experiment, not an edit to the frozen `tatqa-summonr` ritual).
2. **It does NOT test batching or multi-slot throughput** (`rows = 1` / `--parallel 1` due to VRAM sharing with Gemma).

## First Attempt Findings (Host / Engine Operational Constraints)

Recorded from the initial `loom-phase-b` attempt before the owner raised `RLIMIT_MEMLOCK` on the running `loom-serve` PID:

1. **`RLIMIT_MEMLOCK` required for Loom `amdgpu` (`io_uring`):** Under the default shell limit (`ulimit -Sl` / `-Hl` = `8192` KiB = 8 MiB), `loom-serve --device=amdgpu` compiled and registered both `Qwen3-4B-Instruct-2507` (2.33 GiB) and `Qwen3-1.7B` (1.19 GiB) cleanly, then failed on first parameter activation across `elastic`, `fixed`, and `4mib`-slab modes with:
   `IREE HAL device event: RESOURCE_EXHAUSTED(8) message="runtime/src/iree/async/platform/io_uring/proactor_registration.c:358: RESOURCE_EXHAUSTED; buffer pin preparation failed (12)"` (`ENOMEM`).
   Raising `RLIMIT_MEMLOCK` to `unlimited` on the `loom-serve` PID via `sudo prlimit --pid <pid> --memlock=unlimited:unlimited` resolved this completely.
2. **Loom `--device=vulkan` incompatible with RADV NAVI31 wave64:** `loom-serve --device=vulkan` failed model compilation on RX 7900 XTX (`RADV NAVI31`) with `TARGET/058: target 'spirv-vulkan1.3-bda-profile' ... rejected 'index.assume': subgroup.lane.id lane has selected topology range [0, 63] but the range assume requires [0, 31]`.
3. **Loom's strict `max_tokens` validation vs Summonr's `essence.tokens`:** Without an explicit `--set max_tokens=...`, Summonr sends `max_tokens = essence.tokens` (`12000` for `tatqa-summonr`). While `llama-server` silently clamps `max_tokens` to remaining context, Loom strictly validates `input_tokens + max_tokens <= context_capacity` and returns HTTP 400 `OUT_OF_RANGE` under `context_capacity = 4096`. Setting `--set max_tokens=1024` in `generators/engine_tatqa_run.py` resolved this for both engines.

## Post-Run State

- **Gemma (`127.0.0.1:18482`):** Untouched and healthy throughout (`GET /health` returned `{"status":"ok"}`; PID `24300`, `local-worker`).
- **VRAM (`card1`):** `19,503,087,616 / 25,753,026,560` bytes (~18.16 GiB / 24.0 GiB).
- **Cleanup:** Both `loom-serve` and `llama-server` (port `18492`) stopped, `loom-home` Summonr core stopped, `$HOME/.local/state/summonr-lab/gpu.lock` removed.

## Artifacts

- `runs/loom/repeat-loom.jsonl` (5 rows)
- `runs/loom/repeat-llamacpp.jsonl` (5 rows)
- `runs/loom/tatqa-loom-dev.jsonl` (150 rows)
- `runs/loom/tatqa-llamacpp-dev.jsonl` (150 rows)
- `runs/loom/summary.json`
- `runs/loom/REPORT.md`
