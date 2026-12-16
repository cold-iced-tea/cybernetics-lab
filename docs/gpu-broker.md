# `bin/gpu-broker` — Colab & Multi-Backend GPU Timeshare Broker

`bin/gpu-broker` multiplexes local agents onto a Colab GPU tunnel (and optional local Ollama / OpenAI-compatible backends) over HTTP while enforcing pinned model blocks, explicit/implicit leases, retry/backoff, and **mandatory session budget, wall-time, and proxy-idle caps**.

## Bounded Colab offload

Use `--bounded-approval` to serve the `bounded-v1` contract for OpenCode and Pi.
The owner supplies the approval JSON on the broker host and launches the broker
with explicit ceilings for that broker run. This example approves A100 for one
pinned model.

```json
{
  "owner": "approved owner label",
  "max_cu": 4,
  "max_minutes": 30,
  "models": {
    "qwen2.5-coder:32b": {
      "gpu": ["a100"],
      "vram_mib": 30000,
      "context_tokens": 16384,
      "output_tokens": 4096,
      "port": 8000,
      "argv": ["/path/on/vm/to/approved-pinned-model-launcher"]
    }
  }
}
```

Use the reviewed launch command and measured full VRAM footprint for the pinned
model revision, quantization, context, output and concurrency. The launcher must
keep its server in the foreground, bind to VM loopback, and return the exact
approved model ID from `/v1/models`. Run it under Colab CLI authentication with
an OpenSSH identity accepted by `colab ssh`. Keep the approval file and the
broker's loopback port under the owner's control. Install or expose the broker
with its sibling `gpu_broker_bounded.py`.

```sh
bin/gpu-broker serve --bounded-approval /path/to/approval.json --max-cu 4 --max-minutes 30
bin/gpu-broker lease --owner "approved owner label" --model qwen2.5-coder:32b \
  --gpu a100,l4 --max-cu 4 --max-minutes 30 [--require-hard-provider-cap]
```

The broker tries the requested tiers in order, admitting only a tier approved
for the pinned model with a known rate and sufficient budget. It checks the
actual assignment tier, VM free VRAM, billing rate, and the model listing before
returning `lease_id` and `session`. To approve a ceiling above 15 CU, set
`owner_override` in the approval and pass the matching `--owner-override` on
the broker lease command. If the installed preflight wrapper omits that flag
from its printed command, append the approved reference before running it.

The broker meters one dedicated assignment at a time on an initially idle Colab
account, with concurrent client requests sharing that assignment. Provisioning,
idle time, queued requests and teardown all accrue against the ceiling using the
greater of the rate-based estimate and observed provider balance change.
Successful leases and teardown carry forward consumed time and CU for the
current broker process. Use a fresh approval reflecting prior spend when
starting another broker process. The broker reserves time and CU for teardown,
so a small budget may be refused and the routing deadline may precede the
requested ceiling. The VM-side timeout also bounds the foreground server.
Colab exposes no provider-side hard CU cap. A broker crash, provider outage,
or delayed unassignment can keep the assignment billing beyond the broker's
cutoff, so check provider state after an interruption.

Use the returned lease ID as `X-Gpu-Lease` on `/v1/*`. The broker strips this
header and its secret companion `X-Gpu-Lease-Token` upstream. `/status` and the lease's model listing are local snapshots,
and heartbeats report the remaining time without extending the deadline.
Use `gpu-broker release LEASE_ID` to cancel proxy requests, stop the exact
Colab session, and verify removal against `colab sessions` and `colab usage`.
If the broker reports `teardown_unconfirmed`, check the named session and
provider assignment count before approving another run.

The lease response returns a public 12-hex `lease_id` and a separate high-entropy
`lease_token`; keep the token private. Both `X-Gpu-Lease` and
`X-Gpu-Lease-Token` are required for `/v1/*`. The `require_hard_provider_cap`
request field and `--require-hard-provider-cap` option refuse providers such as
Colab that cannot enforce a hardware CU cutoff.

`GET /status` reports an explicit guarantee contract. Request deadlines,
approved GPU tiers, concurrent leases, and the broker inference cutoff are
enforced locally. Provider CU consumption is best-effort bounded because the
provider does not expose a hardware cutoff. Admission requires a validated
conservative tier rate and fresh telemetry, and reserves teardown CU plus
monitoring and teardown time before allocation. Unknown rates, stale telemetry,
or insufficient remaining budget are refused; actual observable excess is
reported as `overshoot_cu`.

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
python3 -I -B -W default bin/test_gpu_broker_bounded.py
python3 -I -B -W default bin/test_homeostat.py
```
