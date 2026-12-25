# `bin/gpu-broker` — Colab & Multi-Backend GPU Timeshare Broker

`bin/gpu-broker` multiplexes local agents onto a Colab GPU tunnel (and optional local Ollama / OpenAI-compatible backends) over HTTP while enforcing pinned model blocks, explicit/implicit leases, retry/backoff, and **mandatory session budget, wall-time, and proxy-idle caps**.

## Mandatory Session Caps (`gpu-broker serve`)

`gpu-broker serve` **refuses to start** unless both `--max-minutes` and `--max-cu` are explicitly supplied and strictly positive (`> 0`). There is no default that silently allows unlimited GPU use.

```sh
bin/gpu-broker serve \
  --session exp61-qwen3-l4 \
  --gpu l4 \
  --max-minutes 90 \
  --max-cu 8.0 \
  --idle-minutes 15 \
  --state-file benchmarks/.tmp/gpu-broker-state.json
```

### Guard & Budget Flags

| Flag | Required | Default | Description |
| --- | --- | --- | --- |
| `--session NAME` | Yes | — | Colab session name passed to `colab stop -s <session>` on release. |
| `--max-minutes N` | **Yes** | *(none — refuses if omitted)* | Hard wall-time cap in minutes (`> 0`). |
| `--max-cu X` | **Yes** | *(none — refuses if omitted)* | Hard Colab compute-unit (CU) budget (`> 0`). |
| `--gpu TYPE` | No | Inferred from `--session`, else `g4` | Accelerator type for CU burn-rate lookup (`t4`, `l4`, `a100`, `g4`). |
| `--cu-per-hour R` | No | From `--gpu` rate table | Explicit CU/hr burn-rate override (`> 0`). |
| `--idle-minutes M` | No | `15` | Release the Colab session if no `/v1/*` request is proxied for `M` minutes (`> 0`). |
| `--idle-stop-secs S` | No | — | Deprecated alias for `--idle-minutes` (seconds, `> 0`). Cannot be combined with `--idle-minutes`. |
| `--stop-timeout S` | No | `30` | Timeout in seconds for `colab stop -s <session>` (`> 0`). |
| `--state-file PATH` | No | — | Atomic JSON state snapshot updated on lease events, reaper ticks, and shutdown. Resuming the same `--session` carries forward elapsed time, estimated CU, and idle time across restarts. |
| `--auth-token-env VAR` | If non-loopback | `GPU_BROKER_AUTH_TOKEN` (if set) | Environment variable holding a broker auth token. Required when `--host` is non-loopback (unless `--auth-token-file` is set). |
| `--auth-token-file PATH` | If non-loopback | — | Path to a file containing the broker auth token. Cannot be combined with `--auth-token-env`. |

## Network & Proxy Hardening

- **Loopback by default:** `gpu-broker serve` binds to `127.0.0.1` by default and refuses any non-loopback `--host` unless a broker auth token is configured via `GPU_BROKER_AUTH_TOKEN`, `--auth-token-env`, or `--auth-token-file`. When a token is configured, every endpoint requires `X-Gpu-Broker-Token: <token>` or `Authorization: Bearer <token>` (the broker token is stripped before forwarding to upstream), and the CLI client subcommands (`status`, `health`, `lease`, `heartbeat`, `release`, and `homeostat --broker`) send `X-Gpu-Broker-Token` automatically when `GPU_BROKER_AUTH_TOKEN` is set.
- **No embedded credentials in backend URLs:** `--upstream`, `--backend`, and `--ollama-url` reject URLs containing embedded userinfo (`user:pass@...`), preventing credentials from entering status payloads, state snapshots, or logs.
- **Normalized allowlisted proxy routes:** Proxy requests require normalized origin-form targets and are restricted to `GET /v1/models` and `POST /v1/{chat/completions,completions,embeddings,responses}`.
- **Same-origin redirects only:** Upstream redirects in proxy and health-probe calls are restricted to the configured backend origin and allowed paths; cross-origin or credential-bearing redirects are refused with HTTP `502` (`upstream_redirect_blocked`).

### Accelerator CU/hr Rate Table

Estimated session spend is computed as `(elapsed_secs / 3600) * cu_per_hour`.

| GPU | Rate (CU/hr) | Source |
| --- | --- | --- |
| `t4` | `1.76` | `benchmarks/exp61_reasoning_levels/backends.py` (`COLAB_GPUS`) |
| `l4` | `4.82` | `benchmarks/exp61_reasoning_levels/backends.py` (`COLAB_GPUS`) |
| `a100` | `11.77` | `benchmarks/exp61_reasoning_levels/backends.py` (`COLAB_GPUS`) |
| `g4` | `12.35` | `benchmarks/LAB-NOTEBOOK.md` (measured NVIDIA RTX PRO 6000 Blackwell) |

If neither `--gpu` nor `--cu-per-hour` is given, the broker infers the GPU from delimiter-bounded tokens in `--session` (e.g. `exp61-qwen3-l4` → `l4`). If no known GPU token appears in `--session`, it falls back conservatively to the **highest known rate (`g4`, `12.35 CU/hr`)** so an unlabeled high-tier session cannot silently burn past its budget. Pass `--gpu` or `--cu-per-hour` to set the exact rate.

Extra `--backend` entries with `kind=colab` are refused because only the primary `--session` is metered and stopped; run a separate `gpu-broker` instance for each Colab session. Embedded/library callers instantiating `BrokerState` directly must also pass positive `max_minutes` and `max_cu`.

## Enforcement Lifecycle

1. **Suspend-aware clock & restart carry-forward:** Elapsed time uses `CLOCK_BOOTTIME` (counting system suspend). If `--state-file` already contains a snapshot for the same `--session`, elapsed time, estimated CU, and proxy-idle time (plus any wall-clock restart gap) are carried forward on startup instead of resetting to zero.
2. **80% warning:** Once elapsed wall time reaches 80% of `--max-minutes` or estimated spend reaches 80% of `--max-cu`, the broker logs a one-time `WARNING` to stderr and records `time_80pct` / `budget_80pct` in `warnings_emitted`.
3. **Cap reached (`time_limit` / `budget_limit`):** Hard caps enforce immediately (rechecked on incoming requests, queued requests after semaphore wakeup, and every retry attempt — even if a prior stop attempt failed). The broker:
   - Stops accepting new leases, heartbeats, and `/v1/*` proxy requests (returns HTTP `503` with `error_kind: "limit_exceeded"` and `stop_reason`).
   - Releases the Colab session by running `colab stop -s <session>` with `--stop-timeout` (honoring `COLAB_BIN` if set), retrying with logging on failure.
   - Persists final telemetry to `--state-file` (reaper survives disk/write errors).
   - Shuts down the HTTP server and **exits non-zero (`1`)** with a stderr message stating which limit was hit.
4. **Proxy-idle cap (`idle_limit`):** If no `/v1/*` request is proxied for `--idle-minutes` (default `15`) and `in_flight == 0`, the broker stops accepting work, releases the Colab session the same way, and exits non-zero (`1`). Holding or heartbeating a lease without proxying inference requests does **not** reset the proxy-idle timer.
5. **Signal shutdown (`SIGTERM` / `SIGINT`):** Stops the Colab session before exiting (exits non-zero if releasing the session fails).

## State File & `/status` Telemetry

When `--state-file` is set (and in `GET /status`), the JSON snapshot includes:

- `gpu`, `cu_per_hour`, `gpu_rate_source`
- `elapsed_secs`, `elapsed_minutes`
- `estimated_cu`, `estimated_usd` (at `$9.99 / 100 CU`)
- `max_minutes`, `max_cu`, `time_remaining_minutes`, `cu_remaining`
- `idle_minutes`, `proxy_idle_secs`
- `stopped`, `stop_reason` (`null` | `"time_limit"` | `"budget_limit"` | `"idle_limit"`), `stop_message`, `warnings_emitted`

## Upgrading Existing Callers

Previously:
```sh
bin/gpu-broker serve --session grimoire-l4 --port 18500 --idle-stop-secs 600
```

Now:
```sh
bin/gpu-broker serve \
  --session grimoire-l4 \
  --gpu l4 \
  --port 18500 \
  --max-minutes 60 \
  --max-cu 5.0 \
  --idle-minutes 10
```

## Testing (0 CU)

```sh
python3 -I -B -W default bin/test_gpu_broker.py
python3 -I -B -W default bin/test_homeostat.py
```
