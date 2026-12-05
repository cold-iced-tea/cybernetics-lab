# Loom Engine Experiment — Phase A State (Paused on PM Hold)

Status: **Phase A complete; held before Phase B** per PM hold (system update / reboot). Zero GPU work, zero requests to `127.0.0.1:18482`, `home/` and `lab.sh` untouched, `loom-home` core stopped.

## Completed Phase A Setup

1. **Loom venv (`external/loom-venv/`):**
   - Created with system Python `3.14.8` (`hrx-loom[hf]==0.2.0` wheel `hrx_loom-0.2.0-py3-none-manylinux_2_39_x86_64.whl` installed cleanly on Python 3.14 without needing a 3.12 downgrade).
   - Verified `loom-fetch --help`, `loom-serve --help`, and `loom-serve --agents_md`.
   - Inspected Loom's `program/control.loom` and `program/llm.loom`: Loom supports OpenAI-style `temperature` (`0` = greedy) and `seed` (integer), and does **not** implement `response_format` / `json_schema` grammar constraining (unlike `llama-server`).

2. **Fetched models (`external/loom-models/`):**
   - **Primary choice:** `loom-fun/unsloth-Qwen3-4B-Instruct-2507-loom` (non-thinking Qwen3 4B Instruct)
     - Directory: `external/loom-models/qwen3-4b-instruct-2507/`
     - Model ID: `Qwen/Qwen3-4B-Instruct-2507`
     - Weights (identical file for both `loom-serve` and `llama-server`): `external/loom-models/qwen3-4b-instruct-2507/parameter/Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (`unsloth/Qwen3-4B-Instruct-2507-GGUF` rev `a06e946bb6b655725eafa393f4a9745d460374c9`, 2,497,281,120 bytes / 2.33 GiB).
     - Tight-VRAM card ready: `external/loom-models/qwen3-4b-instruct-2507/model-4k.json` (preset `chat-4k`: `rows: 1`, `context_capacity: 4096`, `prefill_capacity: 1024`, `max_tokens: 1024`). `cases/tatqa-dev.jsonl` max prompt is 8,857 chars (~2,300 tokens), so 4,096 context covers all 150 dev cases comfortably.
     - Note on VRAM before reboot: `card1` (RX 7900 XTX, 24.0 GiB total) had ~21.1–21.3 GiB used by Gemma (`127.0.0.1:18482`), leaving ~2.7–2.9 GiB free. After reboot (if Gemma is not running or has different headroom), `Qwen3-4B-Instruct-2507` will have even more room; if Gemma is running, `model-4k.json` is sized to fit one server at a time.
   - **Fallback choice (already fetched):** `loom-fun/ggml-org-Qwen3-1.7B-loom`
     - Directory: `external/loom-models/qwen3-1.7b/`
     - Model ID: `Qwen/Qwen3-1.7B`
     - Weights: `external/loom-models/qwen3-1.7b/parameter/Qwen3-1.7B-Q4_K_M.gguf` (1.19 GiB) — only needed if 4B cannot fit in VRAM alongside Gemma.

3. **Isolated Summonr home (`loom-home/`):**
   - `loom-home/config/config.yaml`:
     - `providers.loom`: `{kind: openai, url: "http://127.0.0.1:18491"}`
     - `providers.llamacpp`: `{kind: openai, url: "http://127.0.0.1:18492"}`
     - `commands.tatqa-calc`: copied from `home/config/config.yaml`. No API keys stored.
   - `rituals/tatqa/summonr.yaml` inscribed as `tatqa-summonr` v1 (`hash: 7581e9a2...`).
   - Grant applied: `allow tatqa-summonr --from cmd --select read --on command=tatqa-calc`; `allow check tatqa-summonr` confirmed `ready: true`.
   - Core stopped cleanly via `SUMMONR_HOME=$PWD/loom-home ./bin/summonr-lab core stop`.

4. **Runner script (`generators/engine_tatqa_run.py`):**
   - Adapted from `generators/tatqa_run.py`; accepts `--home` (or `SUMMONR_HOME`), `--model`, `--seed`, `--limit`, and `--repeat-first N` (for 5-repeat determinism check). Resumable.

5. **Existing `llama-server` binary:**
   - `/mnt/vault/@vault/colony/runtime/llama.cpp/dl/llama-b12336/llama-server` (supports `--device Vulkan0`, `--ctx-size 4096 --parallel 1 --host 127.0.0.1 --port 18492 --alias Qwen/Qwen3-4B-Instruct-2507 --no-ui`).

## Ready-to-Run Phase B Plan (Wait for PM Go)

1. Verify GPU VRAM and `pgrep -f 'tatqa_run.py'` is empty.
2. **Engine 1 — Loom (`127.0.0.1:18491`):**
   - Start `external/loom-venv/bin/loom-serve --model=external/loom-models/qwen3-4b-instruct-2507/model-4k.json --preset=chat-4k --device=amdgpu --listen=127.0.0.1:18491` (check `/readyz` and `/v1/models`).
   - Run 5-repeat determinism check on case 0 (`--model loom/Qwen/Qwen3-4B-Instruct-2507 --seed 42 --repeat-first 5` -> `runs/loom/repeat-loom.jsonl`).
   - Run all 150 dev cases (`--model loom/Qwen/Qwen3-4B-Instruct-2507 --seed 42` -> `runs/loom/tatqa-loom-dev.jsonl`).
   - Stop `loom-serve`.
3. **Engine 2 — llama.cpp (`127.0.0.1:18492`):**
   - Start `/mnt/vault/@vault/colony/runtime/llama.cpp/dl/llama-b12336/llama-server --model external/loom-models/qwen3-4b-instruct-2507/parameter/Qwen3-4B-Instruct-2507-Q4_K_M.gguf --alias Qwen/Qwen3-4B-Instruct-2507 --device Vulkan0 --ctx-size 4096 --parallel 1 --host 127.0.0.1 --port 18492 --no-ui`.
   - Run 5-repeat determinism check on case 0 (`--model llamacpp/Qwen/Qwen3-4B-Instruct-2507 --seed 42 --repeat-first 5` -> `runs/loom/repeat-llamacpp.jsonl`).
   - Run all 150 dev cases (`--model llamacpp/Qwen/Qwen3-4B-Instruct-2507 --seed 42` -> `runs/loom/tatqa-llamacpp-dev.jsonl`).
   - Stop `llama-server` and `loom-home` core.
4. Score both runs with `external/venv/bin/python generators/tatqa_score.py cases/tatqa-dev.jsonl ...`, count malformed-output/schema failures separately, write `runs/loom/summary.json` and `runs/loom/REPORT.md`, and verify with `bash /tmp/claude-1000/s/899125596440/scratchpad/herd/check_loom.sh`.
