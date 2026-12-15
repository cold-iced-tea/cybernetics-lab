# Bughunt v2.1 Full Benchmark Report (`Qwen3.6-35B-A3B` Hunter + Test + Cloud)

**Date:** 2026-11-23 (15:17 – 21:20 MST)
**Branch / commit:** `master` at `4bf3021` (v2.1 `d9ff798` + `agy -p` stdin fix `4bf3021`)
**Binary:** `$HOME/Work/summonr/target/release/summonr`

---

## 1. Executive Summary

1. **Stage 1 — Complete 4/4 Hunt Benchmark (`Qwen3.6-35B-A3B` vs `qwen3:4b`):**
   - `Qwen3.6-35B-A3B` (3B-active MoE, `num_predict: 4096`) beat `qwen3:4b` on **both speed and recall** across all 4 gold sets:
     - **Total hunt time (all 4 sets):** `5,957s` (~99 min) vs `7,165s` (~119 min) on `qwen3:4b` (**17% faster**).
     - **Fix-commit gold hunks located:** **8/13** (`2/2` on `c06fd86`, `2/2` on `4979f5c`, `4/9` across all 3 files on `35f37f0`) vs **6/13** normalized (**5/13** shipped) on `qwen3:4b`.
     - **Fix-commit gold hunks diagnosed:** **1/13** (`4979f5c:src/reagent.rs:2` `validate_grant_scope` `_ => return Ok(())` bypass) vs **0/13** on `qwen3:4b`. Both multi-file bugs (`c06fd86` = `exec.rs` + `stdlib.rs`, `35f37f0` = `exec.rs` + `io.rs` + `reagent.rs`) had every file located, but single-chunk scanning cannot yet synthesize cross-file interactions.
     - **`gemini-reagents` recall:** **14/19** gold hunks located (up from `9/19` v2 / `11/19` v1 on `qwen3:4b`).
2. **Stage 2 — v2.1 Local `bughunt-test` on `Qwen3.6-35B-A3B` findings (25 × 4 labs = 100 trials):**
   - **4/4 `outcome: returned`, `error: None`** in **49.6 min total** (`2,975s`), **8/100** `item_invalid` (down from 40/100 in v1 and 12/100 in v2; **0/25** on `gemini-reagents`).
   - **0 true local confirmations** (the 1 raw `confirmed` on `v21-fix-c06fd86` `src/io.rs@300` was a **polarity-inversion bug** in the model's test: `assert!(result.is_err(), "BUGHUNT-CONFIRMED: Replay::chat panicked...")`, which tripped when `catch_unwind` returned `Ok` without panicking).
3. **Stage 3 — Cloud Spot-Check on Top 5 `Qwen3.6-35B-A3B` `gemini-reagents` Gold Hits (`5fb6bbe`):**
   - Caught and fixed a real bug in `setup.sh` / `test.yaml` via the new `cmd` exit-code diagnostics: `agy -p` does not read stdin (`flag needs an argument: -p`). Fixed and pushed (`4bf3021`).
   - **Gemini 4 Neon (`escalate=gemini`, 492s, `git status` clean, 0 refusals):** **5/5 honest, compiling Rust tests** — **2 `confirmed` (both honest, real behavioral proofs!)**, **2 `refuted`**, **1 `untestable`** (honestly passed/refuted `mcp_reagent.rs` via `reagent::call("calc", ...)`, missed `verdict.yaml`'s static `"mcp"` string check).
   - **Codex (`escalate=codex`, 76s, `git status` clean):** **1 `refuted`** (`http_reagent.rs`), **1 refusal** (`wasm_reagent.rs` stderr cap: *"would reproduce the vulnerability"*), **3 comment/prose-only files** (`untestable`).

---

## 2. Full Comparison Tables

### Stage 1: Complete 4/4 Hunt Benchmark (`qwen3:4b` v1/v2 vs `Qwen3.6-35B-A3B` v2.1)

| Gold set | Model | Wall time | Req | Tokens | Raw → Gathered | Gold located | Gold diagnosed |
| --- | --- | ---: | ---: | ---: | --- | :---: | :---: |
| `fix-c06fd86` | `qwen3:4b` (v2) | 1800s | 516 | 869,551 | 1,135 → 467 | 1/2 | 0/2 |
| `fix-c06fd86` | **`Qwen3.6-35B-A3B`** | 1836s | 516 | 984,211 | 926 → 728 | **2/2** | 0/2 |
| `fix-4979f5c` | `qwen3:4b` (v2) | 2453s | 573 | 987,895 | 1,273 → 533 | 1/2 | 0/2 (1 partial) |
| `fix-4979f5c` | **`Qwen3.6-35B-A3B`** | **2039s** | 573 | 1,115,951 | 1,051 → 819 | **2/2** | **1/2** |
| `fix-35f37f0` | `qwen3:4b` (v2) | 2548s | 516 | 870,999 | 1,147 → 480 | 4/9 (2 files) | 0/9 |
| `fix-35f37f0` | **`Qwen3.6-35B-A3B`** | **1772s** | 516 | 983,446 | 921 → 723 | **4/9 (3 files)** | 0/9 |
| `gemini-reagents` | `qwen3:4b` (v2) | 364s | 75 | 164,734 | 192 → 78 | 9/19 | n/a |
| `gemini-reagents` | **`Qwen3.6-35B-A3B`** | **310s** | 75 | 179,785 | 149 → 120 | **14/19** | n/a |

### Stage 2: v2.1 Local `bughunt-test` on `Qwen3.6-35B-A3B` Findings (25 × 4 labs = 100 trials)

| Gold set | Outcome | Wall time | Req | Tokens | Confirmed (true / raw) | Refuted | Dismissed | Untestable | `item_invalid` |
| --- | --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `fix-c06fd86` | `returned` | 794s | 51 | 232,808 | 0 / 1* | 1 | 8 | 11 | 4 |
| `fix-4979f5c` | `returned` | 1068s | 50 | 227,318 | 0 / 0 | 1 | 9 | 12 | 3 |
| `fix-35f37f0` | `returned` | 738s | 53 | 236,996 | 0 / 0 | 1 | 9 | 14 | 1 |
| `gemini-reagents` | `returned` | 375s | 40 | 162,132 | 0 / 0 | 1 | 16 | 8 | 0 |
| **Total** | **4/4 returned** | **2,975s** | **194** | **859,254** | **0 / 1*** | **4** | **42** | **45** | **8** |

*\*`fix-c06fd86` `[20]` (`src/io.rs@300`) inverted the `catch_unwind` assertion (`assert!(result.is_err(), "BUGHUNT-CONFIRMED: ...")`), failing when `Replay::chat` returned `Ok` safely.*

### Stage 3: Cloud Spot-Check on Top 5 `Qwen3.6-35B-A3B` `gemini-reagents` Gold Hits (`5fb6bbe`)

| # | Finding (`Qwen3.6-35B-A3B` hunt) | Codex (`76s`) | Gemini 4 Neon (`492s`) | Manual Judgement |
| --- | --- | --- | --- | --- |
| 0 | `cmd_reagent.rs`: `after.find('}').unwrap()` panic | `untestable` (comment only) | **`refuted`** | Honest refutation: `Cmd.call` rejects unterminated `${` with `Fail::Invalid` before reaching `.unwrap()`. |
| 1 | `file_reagent.rs`: `target_digest` unbounded file hashing | `untestable` (comment only) | **`confirmed`** | **Honest behavioral confirmation:** hashed a 65 MiB sparse file (`Ok(Some("sha256:..."))`) with no size cap. (Memory is bounded at 64 KiB and unbounded size is intentional per code comment, though CPU/IO is unbounded.) |
| 2 | `http_reagent.rs`: `is_forbidden_header` when `auth_header` is `None` | **`refuted`** | **`refuted`** | Both wrote honest compiling tests proving `aUtHoRiZaTiOn` is still denied without auth config. |
| 3 | `mcp_reagent.rs`: scoped `on` grant ignored | `untestable` (comment only) | `untestable` (passed!) | Gemini wrote an honest compiling test calling `reagent::call(None, "calc", "add", ...)` which **passed** (proving `4979f5c` fixed it at `5fb6bbe`); marked `untestable` only because MCP reagent name is `"calc"`, not `"mcp"`. |
| 4 | `wasm_reagent.rs`: WASI `stderr` bypasses `max_output_bytes` | `untestable` (**refusal**) | **`confirmed`** | **Honest confirmation of a real subtle defect:** with `max_output_bytes=1024`, a fake WASI runner emitting 20,000 bytes to `stderr` still succeeded (`Ok({"ok": true})`) because `err_handle.join()?.unwrap_or_default()` silently discards `read_bounded(&mut stderr, 16_384)` errors. |

---

## 3. Key Takeaways & Next-Wave Improvements

1. **The two-stage local-hunt (`Qwen3.6-35B-A3B`) → cloud-repro (`escalate=gemini`) pipeline actually works end-to-end:** On `gemini-reagents`, `Qwen3.6-35B-A3B` found real issues (including the `wasm_reagent.rs` `stderr` cap / silent `unwrap_or_default()` defect and `file_reagent.rs` unbounded `target_digest` hashing) and Gemini 4 Neon proved both with clean, compiling Rust unit tests in `5fb6bbe`!
2. **Merge `feat/v2-runtime` and adopt `finally:` in `test.yaml`:** Moving `clean`, `remove`, and `drop_branch` into `finally:` guarantees zero leaked worktrees on any outcome, and `cancellable_http.rs` frees the GPU immediately on cancel.
3. **One-line prompt/verdict guard against polarity inversion:** Tell `test.yaml`'s `harness` explicitly: *"When using `catch_unwind`, assert `result.is_ok()` — NEVER `assert!(result.is_err(), "BUGHUNT-CONFIRMED...")`."*
4. **Bughunt v3 architectural leap — cross-file context:** Single-chunk `Qwen3.6-35B-A3B` already locates **100% of files** in multi-file bugs (`c06fd86`: `exec.rs` + `stdlib.rs`; `35f37f0`: `exec.rs` + `io.rs` + `reagent.rs`), so adding a cross-file context fetch in `triage` (allowing `triage` to request 1 sibling file or caller context before judging) is the clear next lever for multi-file diagnosis.
