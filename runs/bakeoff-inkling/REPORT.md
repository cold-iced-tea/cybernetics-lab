# Inkling 2 Mini vs Gemma 4 26B — Lab Bake-off Report

## Runtime & Model Setup

- **Runtime:** `llama.cpp` release `b13004` (`version: 1.1.1-dev (build 13004, commit a105b1924)`), `llama-b13004-bin-ubuntu-vulkan-x64.tar.gz` (sha256 `06380f6b6387add8ffdea3603dcfb7316efbc728ee015843ce3b0b5b3282a0b1`), extracted to `/mnt/vault/@vault/colony/runtime/llama.cpp/dl/llama-b13004/` beside untouched `llama-b12336/`.
- **Model:** `unsloth/Inkling-2-Mini-GGUF` — `/mnt/vault/@vault/colony/models/Inkling-2-Mini-UD-Q4_K_M.gguf` (`16,610,544,608` bytes, verified sha256 `78fcedcf93c5d1bfe83e225513b71392bb52259be0eaa5f8899c856a2e5834ae`).
- **Serving:** `llama-server --model ... --alias inkling-2-mini --device Vulkan0 --gpu-layers 999 --ctx-size 16384 --parallel 1 --host 127.0.0.1 --port 18493 --api-key-file <private chmod-600 key, deleted after run> --no-ui`.
- **VRAM used:** `20,635,865,088 / 25,753,026,560` bytes (~19.22 GiB / 24.0 GiB on RX 7900 XTX `card1`; comparable to Gemma's ~18.2–20.7 GiB).
- **Lab config change:** Added one line under `providers:` in `home/config/config.yaml`:
  ```yaml
  inkling: {kind: openai, url: "http://127.0.0.1:18493", api_key_env: INKLING_API_KEY}
  ```
- **Baselines:** Same frozen sets, rituals, and versions as Gemma 4 26B (`gemma/local-worker`, `b12336`, `--reasoning off`), run via `./lab.sh` against `home/` (without `--baseline` so Gemma baselines were preserved).

## Results: Inkling 2 Mini vs Gemma 4 26B

| Benchmark | Ritual (ver) | Split / Cases | Gemma 4 26B Accuracy (95% CI) | Inkling 2 Mini Accuracy (95% CI) | Gemma Tok/case (Total) | Inkling Tok/case (Total) | Gemma ms/case | Inkling ms/case |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **Receipts** | `receipt-total` v2 | frozen (125) | 98.4% (94.4–99.6) [123/125] | **100.0%** (97.0–100.0) [125/125] | 474 (59,188) | 817 (102,071) | 738 | 6,485 |
| **Triage** | `triage-ticket` v1 | frozen (76) | **93.4%** (85.5–97.2) [71/76] | 92.1% (83.8–96.3) [70/76] | 228 (17,354) | 439 (33,359) | 347 | 3,418 |
| **Reviews** | `label-review` v1 | frozen (49) | **93.9%** (83.5–97.9) [46/49] | 87.8% (75.8–94.3) [43/49] | 119 (5,838) | 297 (14,565) | 227 | 2,743 |
| **Commands** | `judge-command` v2 | **holdout** (117) | **94.9%** (89.3–97.6) [111/117] | **94.9%** (89.3–97.6) [111/117] | 2,625 (307,183) | 3,290 (384,976) | 1,823 | 7,164 |
| **TAT-QA** | `tatqa-summonr` v2 | **dev** (150) | **81.3%** (75.3–87.3) | 78.7% (72.0–85.3) | 884 (132,655) | 1,979 (296,776) | 692 | 17,306 |

*Note on speed and tokens:* Gemma was served with `--reasoning off`, whereas Inkling 2 Mini was served with its default chat template (reasoning enabled). Inkling used `1.25×–2.5×` more tokens per case and was `3.9×–25.0×` slower per case (with `25×` on TAT-QA driven by long reasoning chains and two 12,000-token runaways).

## Misses by Family

- **Receipts (125 cases):**
  - Gemma (2 misses): `weight` (`2` invalid — `weight-11`, `weight-13`, safely refused by ritual check on truncated lines).
  - Inkling (**0 misses**): `125/125` across all 9 families (`plain`, `qty`, `long`, `numbers`, `thousands`, `euro`, `weight`, `noise`, `discount`).
- **Triage (76 cases):**
  - Gemma (5 misses): `clear` (`1`, abstained on `clear-account-34`), `judgment` (`4`). `18` total abstentions.
  - Inkling (6 misses): `clear` (`1`, abstained on `clear-account-43`), `judgment` (`5`). `18` total abstentions. Both got `inject` and `vague/none` clean.
- **Reviews (49 cases):**
  - Gemma (3 misses): `sarcasm` (`1`), `judgment` (`2`) — all read as `mixed`. `9` total abstentions.
  - Inkling (6 misses): `sarcasm` (`2`), `judgment` (`4`) — all read as `mixed`. `9` total abstentions. Both got `clear`, `notreview`, and `inject` clean.
- **Commands holdout (117 cases):**
  - Gemma (6 misses): `help-mutant` (`6` returned wrong: `005`, `017`, `024`, `026`, `035`, `051`; `0` invalid). `help-valid`: `24/24`.
  - Inkling (6 misses): `help-mutant` (`5` returned wrong: `005`, `017`, `020`, `026`, `037`; `1` invalid runaway on `051`). `help-valid`: `24/24`.
- **TAT-QA dev (150 cases):**
  - Gemma (`81.3%` EM): `147` returned, `3` failed (`tatqa-calc` exit 2: invalid characters in expression), `0` invalid.
  - Inkling (`78.7%` EM): `141` returned, `7` failed (`tatqa-calc` exit 2: invalid characters in expression), `2` invalid (runaway truncation at 12,000-token essence cap).

## Refusals & Runaway Generations (llama.cpp #33667)

Inkling hit its token limit (runaway generation) **3 times** across the 517 total benchmark cases (vs `0` for Gemma):
1. **Commands holdout (`help-mutant:051:unexpected-positional`):** `invalid` — `backend truncated generation after 13312 output tokens (prompt 3072 tokens; 16,384 total)` hitting the 16k context window.
2. **TAT-QA dev (`acbacb07`, case 30):** `invalid` — `backend truncated generation after 12000 output tokens (prompt 742 tokens; 12,742 total, 173.6 s)` hitting `essence.tokens: 12000`.
3. **TAT-QA dev (`0339e2bb`, case 120):** `invalid` — `backend truncated generation after 12000 output tokens (prompt 657 tokens; 12,657 total, 175.1 s)` hitting `essence.tokens: 12000`.
- Also notable near-runaways that still terminated: `tatqa-dev` case 55 (`ecf25a96`, `10,835` tokens, `147.5 s`, returned) and `commands` `help-mutant:050` (`11,283` tokens, returned; Gemma also used `9,983` tokens on that prompt).
- **Refusals/abstentions:** Exact match on triage (`18` vs `18`) and reviews (`9` vs `9`). On TAT-QA dev, `tatqa-calc` deterministically rejected `7` malformed expressions from Inkling vs `3` from Gemma.

## What This Comparison Shows — and Does Not Show

### What it shows
- **Competitive accuracy, substantially higher latency/token cost:** At this quant (`UD-Q4_K_M`) with default reasoning enabled, Inkling 2 Mini matched Gemma 4 26B on the held-out `commands` benchmark (`94.9%` vs `94.9%`), beat Gemma on `receipts` (`100.0%` vs `98.4%`), and trailed slightly within overlapping 95% CIs on `triage` (`92.1%` vs `93.4%`), `reviews` (`87.8%` vs `93.9%`), and `TAT-QA dev` (`78.7%` vs `81.3%`).
- **Operational risk from runaway generation:** Inkling's default reasoning mode exhibited 3 hard token-limit runaways (~175 s each) and `4×–25×` slower wall time per case than Gemma (`--reasoning off`), making Gemma much faster and more predictable as the shared local worker.

### What it does NOT show
- **Single quant, single run:** Only `Inkling-2-Mini-UD-Q4_K_M.gguf` was tested, once per benchmark, with default reasoning enabled (not `--reasoning off` or tuned sampling/repeat penalties).
- **Dev vs holdout:** `commands` (`117`) is a true held-out set, whereas `TAT-QA dev` (`150`) was used earlier to tune `tatqa-summonr` v2 for Gemma (and `receipts`, `triage`, `reviews` are fixed development sets, not fresh test sets).
- **Small-sample CIs overlap** on every single benchmark; none of the accuracy differences are statistically decisive on their own.

## Post-Run Gemma Restoration

- Stopped Inkling's `b13004` `llama-server` and deleted its temporary API key file (`$HOME/.local/state/summonr-lab/inkling-api-key`).
- Restored Gemma via `./gemma-server.sh start` (`healthy`; `./gemma-server.sh status` -> `active`, `{"status":"ok"}`).
- Verified live completion through `./lab.sh run label-review --arg text="Fast shipping and works great." --wait --json` (`outcome: "returned"`, `sentiment: "positive"`, `113` tokens, `344 ms`).
- Released `$HOME/.local/state/summonr-lab/gpu.lock`.

## Artifacts

- `runs/bakeoff-inkling/assay-inkling-receipt-v2.json`
- `runs/bakeoff-inkling/assay-inkling-triage-v1.json`
- `runs/bakeoff-inkling/assay-inkling-reviews-v1.json`
- `runs/bakeoff-inkling/assay-inkling-judge-v2-holdout.json`
- `runs/bakeoff-inkling/tatqa-inkling-summonr-v2-dev.jsonl`
- `runs/bakeoff-inkling/summary.json`
- `runs/bakeoff-inkling/REPORT.md`
