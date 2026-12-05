# Loom Engine Experiment — Phase B Report

STOPPED: `loom-serve` cannot execute inference on this host under the current `RLIMIT_MEMLOCK=8192` KiB limit (`amdgpu` fails with IREE `io_uring` `RESOURCE_EXHAUSTED; buffer pin preparation failed (12)` / `ENOMEM` for both Qwen3-4B-Instruct-2507 and Qwen3-1.7B; `vulkan` fails model compilation on RADV NAVI31 wave64). Raising `RLIMIT_MEMLOCK` requires owner/root action.

## What Happened

1. **GPU & VRAM check:** `card1` (RX 7900 XTX, 24.0 GiB total) had ~20.74 GiB used by Gemma (`127.0.0.1:18482`), leaving ~3.24 GiB free. Acquired `~/.local/state/summonr-lab/gpu.lock` before starting GPU work.
2. **Loom (`--device=amdgpu`) compilation succeeded, inference failed (`RLIMIT_MEMLOCK`):**
   - `loom-serve` started, compiled, and registered `Qwen/Qwen3-4B-Instruct-2507` (`model-4k.json`, preset `chat-4k`, `context_capacity: 4096`) cleanly (`registration: ready`, `/readyz` -> `{"status":"ready"}`, VRAM ~21.65 GiB / 24.0 GiB).
   - On the first request that triggered parameter activation, `loom-serve` repeatedly logged:
     ```text
     IREE HAL device event: type=driver_failure severity=error sequence=0
       driver_failure: status=RESOURCE_EXHAUSTED(8) backend_result=0x0000000000000000
       message="runtime/src/iree/async/platform/io_uring/proactor_registration.c:358: RESOURCE_EXHAUSTED; buffer pin preparation failed (12)"
       device: driver=amd
     ```
   - Errno `12` (`ENOMEM`) in `io_uring` `IORING_REGISTER_BUFFERS` is caused by the shell's `RLIMIT_MEMLOCK` (`ulimit -Sl` = `8192` KiB, `ulimit -Hl` = `8192` KiB — 8 MiB).
   - Verified this is **not** a VRAM ceiling:
     - Retested `Qwen3-4B-Instruct-2507` with `--pool_backing=fixed`: identical `proactor_registration.c:358` `ENOMEM` failure.
     - Retested the smaller fallback `Qwen/Qwen3-1.7B` (`1.19 GiB` GGUF, `model-4k.json`, `chat-4k`) with both default slabs and `--weight_slab_bytes=4mib --state_slab_bytes=4mib`: identical `proactor_registration.c:358` `ENOMEM` failure.
3. **Loom (`--device=vulkan`) compilation failed (wave64):**
   - Tested `loom-serve --device=vulkan` on RX 7900 XTX (`RADV NAVI31`). Model registration failed during compilation with:
     `TARGET/058: target 'spirv-vulkan1.3-bda-profile' export 'g_mv_q4_k_k2560_q8_r1' ... rejected 'index.assume': subgroup.lane.id lane has selected topology range [0, 63] but the range assume requires [0, 31]`.
4. **Additional finding — Summonr `max_tokens` vs Loom strict context check:**
   - Before reaching parameter activation, running `tatqa-summonr` (`essence.tokens: 12000`) through `generators/engine_tatqa_run.py` sent `max_tokens=12000` to Loom, which returned HTTP 400 `OUT_OF_RANGE`:
     `request exceeds the available context size of 4096 tokens: 1084 input tokens and max_tokens=12000 require 13083 stored tokens; compact history or lower max_tokens`.
   - Unlike `llama-server` (which clamps `max_tokens` to remaining context), Loom validates `input_tokens + max_tokens <= context_capacity`. Passing `--set max_tokens=512` (or `1024`) passes Loom's validation (and then reaches the `io_uring` `ENOMEM` failure above). When Phase B is resumed, `generators/engine_tatqa_run.py` should pass an explicit `--set max_tokens=512` (or `1024`) to both engines for parity.
5. **llama.cpp skipped:** Per the stop-early rule, stopped before running the `llama.cpp` arm since Loom cannot run inference until `RLIMIT_MEMLOCK` is raised.

## What Needs Owner Action to Unblock

- Raise `RLIMIT_MEMLOCK` (e.g. `memlock unlimited` or a multi-GiB limit in `/etc/security/limits.conf` or the user's systemd/PAM limits, requiring root/owner approval) so IREE's `io_uring` proactor can pin transfer buffers on `--device=amdgpu`.
- Once unblocked, add `--set max_tokens=512` (or `1024`) to `generators/engine_tatqa_run.py` (for both engines) and re-run Phase B.

## Post-Run State

- **Gemma (`127.0.0.1:18482`):** Untouched and running (`GET /health` returned `{"status":"ok"}`; PID 24300, `local-worker`).
- **VRAM (`card1`):** `20,463,726,592 / 25,753,026,560` bytes (~19.06 GiB / 24.0 GiB).
- **Cleanup:** All `loom-serve` processes terminated, `loom-home` Summonr core stopped, `~/.local/state/summonr-lab/gpu.lock` removed, aborted `runs/loom/repeat-loom.jsonl` removed.
