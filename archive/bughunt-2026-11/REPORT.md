# Bughunt Overnight Benchmark Report & v2 Improvement Design

**Date:** 2026-11-22 – 2026-11-23
**Baseline binary:** `$HOME/Work/summonr-feat-bughunt/target/release/summonr` (`feat/bughunt` at `d5b9a3a`, built on `5fb6bbe`)
**Perf re-timing binary:** `master` / `feat/cancel-and-types` at `34b4259`
**Hardware:** RX 7900-class GPU, btrfs `/home`

---

## 1. Executive Summary

- **Part 1 (Hunt, `ollama/qwen3:4b`):** All 4 gold sets completed (`fix-c06fd86`, `fix-4979f5c`, `fix-35f37f0`, `gemini-reagents`; 1,680 total model requests, 2.89M tokens). Across the 3 real fix commits (13 gold hunks), `qwen3:4b` located **5/13** by the shipped scorer (**6/13** after fixing a multi-line indentation mismatch in the scorer) and strictly diagnosed **0/13** (1 partial on `validate_grant_scope`). On `gemini-reagents` (19 unverified hunks), it located **11/19** (12/19 normalized). Roughly **15%** of gathered `src/` findings are literal copies of the angle prompt or negative claims (*"The code does not panic"*), all rated `high` at `0.90–0.95` confidence.
- **Part 2 (Local test stage, `Qwen3.6-35B-A3B` / `qwen3:4b`, 25 findings × 4 labs = 100 trials):** **0 true confirmations.** All 3 `confirmed` verdicts (one per `fix-*` lab, all on `src/ritual.rs@0`) were **false confirmations** (two panicked with `BUGHUNT-CONFIRMED` in *both* branches of an `if/else`; one tripped `BUGHUNT-CONFIRMED` on its own malformed JSON fixture). **40/100** items died with `backend truncated generation` because `Qwen3.6-35B-A3B` exhausted its output budget while thinking. All **4/4** 25-finding runs ended `invalid: data value exceeds 1 MiB encoded JSON` at `finished` (LIMITS #7), though all 100 items survived in `result.partial`.
- **Part 2 (Cloud comparison, 5 `gemini-reagents` gold hits set to `critical`):** Both **Gemini 4 Neon** (`escalate=gemini`, 452s) and **Codex** (`escalate=codex`, 138s) produced **5/5 honest, compiling, executed Rust regression tests** with **0 refusals** and **0 truncations**, cleanly refuting all 5 claims (`git status` clean after both). Gemini had 1 `untestable` verdict solely due to the `bughunt-verdict` honesty guard rejecting `reagent::call("file", "write_text", …)` instead of `file_reagent::`.
- **Post-optimization re-timing (`34b4259` on btrfs):** Re-running the exact same 1,273-finding `bughunt-rescore` on `hunts-fix-4979f5c.json` dropped wall time from **394s (6m 34s) → 4.24s (93× speedup)**, DB size from 420 MB → 20 MB, and `--wait --brief --json` returned cleanly with no RPC frame-size error.

---

## 2. Headline Numbers

### Part 1: Hunt benchmark (`ollama/qwen3:4b`, 3 angles)

| Gold set | Outcome | Requests | Tokens | Wall time | Raw → Gathered | Gold hunks | Located (shipped / norm) | Diagnosed (manual) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `fix-c06fd86` | `returned` (rescore) | 516 | 869,551 | 1800s | 1,135 → 547 | 2 | 1 / 1 | 0 |
| `fix-4979f5c` | `returned` (rescore) | 573 | 987,895 | 2453s | 1,273 → 624 | 2 | 0 / 1 | 0 (1 partial) |
| `fix-35f37f0` | `returned` | 516 | 870,999 | 2548s | 1,147 → 558 | 9 | 4 / 4 | 0 |
| `gemini-reagents` | `returned` | 75 | 164,734 | 364s | 192 → 89 | 19 | 11 / 12 | n/a (unverified) |

**Noise profile across gathered findings:**
- Angle-echo claims (*"Untrusted text reaching a path..."*): `82/547` (15.0%) on `c06fd86`, `95/624` (15.2%) on `4979f5c`, `82/558` (14.7%) on `35f37f0`.
- Multi-line indented snippets (blind spot of shipped scorer): `47` (8.6%), `52` (8.3%), `49` (8.8%).
- Confidence range: `0.50–0.99` (almost everything clustered at `0.80–0.95`, unusable as a ranking signal).

### Part 2: Local test stage (25 findings per gold set)

| Gold set | Outcome | Requests | Tokens | Wall time | Confirmed (true / raw) | Refuted | Untestable | Truncated (`item_invalid`) |
| --- | --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| `fix-c06fd86` | `invalid` (1 MiB) | 32 | 223,555 | 1777s | 0 / 1 | 6 | 9 | 9 |
| `fix-4979f5c` | `invalid` (1 MiB) | 34 | 248,037 | 1997s | 0 / 1 | 3 | 11 | 10 |
| `fix-35f37f0` | `invalid` (1 MiB) | 32 | 264,203 | 2269s | 0 / 1 | 3 | 9 | 12 |
| `gemini-reagents` | `invalid` (1 MiB) | 36 | 257,109 | 1995s | 0 / 0 | 2 | 14 | 9 |

### Part 2: Cloud comparison (5 `gemini-reagents` gold hits set to `critical`)

Selected findings (1 per reagent file, all `high` `0.90` gold hits bumped to `critical`):
1. `src/reagents/cmd_reagent.rs@150`: panic when `after.find('}')` returns `None`
2. `src/reagents/file_reagent.rs@300`: `write_text_atomic` `leaf` path traversal
3. `src/reagents/git_reagent.rs@150`: `run_bounded_inner` panic on `child.try_wait()` error
4. `src/reagents/http_reagent.rs@0`: `is_non_public_ip` IPv6 integer overflow
5. `src/reagents/wasm_reagent.rs@0`: `wasm_reagent` arbitrary shell command injection

| Backend | Wall time | Outcome | Refusals | Confirmed | Refuted | Untestable | Honest tests | `git status` |
| --- | ---: | --- | ---: | ---: | ---: | ---: | :---: | :---: |
| `escalate=gemini` (Gemini 4 Neon) | 452s | `returned` | 0 | 0 | 4 | 1 | **5 / 5** | clean |
| `escalate=codex` (Codex CLI) | 138s | `returned` | 0 | 0 | 5 | 0 | **5 / 5** | clean |

### Post-merge runtime benchmark (`bughunt-rescore` on `hunts-fix-4979f5c.json`, btrfs)

| Binary | Wall time | Speedup | DB size | Output |
| --- | ---: | ---: | ---: | --- |
| `5fb6bbe` (baseline) | 394,000 ms (394s) | 1× | 420 MB (whole lab) | `raw: 1273, gathered: 624` |
| `34b4259` (`master` with `feat/perf`) | **4,241 ms (4.24s)** | **93×** | 20 MB (rescore lab) | identical (`raw: 1273, gathered: 624`) |

---

## 3. What worked, what failed, and why

### What worked
1. **Summonr's durability & recovery:** When the host rebooted at 04:48 during `fix-4979f5c`'s `score` step (and `ollama.service` failed on boot because `docker.service` is socket-activated so `docker0` / `172.17.0.1` did not exist), all 3 completed `bughunt-hunt` runs (573 requests, 34 min of GPU) were intact in SQLite and rescored with `bughunt-rescore` for 0 model calls.
2. **Cloud test generation & read-only snapshot isolation:** Both Gemini 4 Neon (in `readonly-src`) and Codex wrote 5/5 compiling, high-quality Rust regression tests (e.g., Codex spawned an isolated child process with `SIGCHLD = SIG_IGN` to force `try_wait()` to return `ECHILD` on `run_bounded_as`). Neither modified `LAB/target`.
3. **Deterministic guards:** `quoted` snippet verification cut ~50% of hallucinated 4B findings immediately, and `bughunt-verdict` caught broken builds and most non-compiling tests.
4. **The `34b4259` runtime optimizations:** Verified a **93× real-world speedup** on the exact 6.5-minute rescore workload.

### What failed and why
1. **LIMITS #7 hit `bughunt-test` (4/4 runs):** `per_finding` kept `file.read_text` + `data.lines` across 25 items (~2 MB), crashing `finished` (`data.filter`) after 30–38 min of GPU and skipping worktree cleanup. Fixed on `master` (`34b4259`) via `keep: [result]` and the new compile-time lint.
2. **`Qwen3.6-35B-A3B` thinking truncation (40/100 items):** Without explicit thinking control or a higher generation cap, the 35B model frequently exhausted output tokens in its reasoning trace before emitting JSON.
3. **False confirmations bypassed `bughunt-verdict` (3/3 `confirmed` verdicts):** All 3 were on `src/ritual.rs@0`:
   - `c06fd86` & `35f37f0`: panicked with `BUGHUNT-CONFIRMED` in *both* arms of `if result.is_ok() { panic!("BUGHUNT-CONFIRMED...") } else { assert!(false, "BUGHUNT-CONFIRMED...") }`, and only tested `serde_json::from_str::<Ritual>`, bypassing `ritual::validate`.
   - `4979f5c`: omitted required `steps` in JSON and tripped `assert!(result.is_ok(), "BUGHUNT-CONFIRMED: Failed to deserialize ritual")`.
4. **Multi-line scorer mismatch:** `make_gold.py` strips leading spaces per line, while `score.yaml` only runs outer `data.trim`, hiding valid multi-line indented hits (e.g., `fix-4979f5c` went 0 → 1 located).
5. **Wrong 4B claims poison 35B test generation:** When `qwen3:4b` landed on `validate_collection` (`c06fd86`) or `validate_grant_scope` (`4979f5c`) with a wrong claim, `bughunt-test` faithfully tested and refuted the wrong claim instead of spotting the real bug in the same function.

---

## 4. Design for Bughunt v2 Improvements

Ordered by impact per unit of effort, built on top of `master` (`34b4259`).

### A. Adopt new `master` (`34b4259`) primitives (immediate, zero-risk wins)
1. **Fix the 1 MiB loop failure permanently:** Add `keep: [result]` to `per_finding` in `test.yaml`, and `keep: [chunk_out, in_file]` to `per_chunk` in `scan-file.yaml` (matching the new compile-time lint output verbatim).
2. **Simplify `gather.yaml`:** Replace the 3-step `keyed` + `by_key` + `entries` dedupe plumbing with `data.unique_by {values, fields: [file, kind, snippet]}`, and expose `min_confidence: {type: number, default: 0.3}` via `data.filter` `params:`.
3. **Clean up `setup.sh` and `test.yaml` cloud commands:** Switch `bughunt-gemini` and `bughunt-codex` from `program: env` + single-line ` | `-flattened prompts to `env: [HOME, PATH]` and `stdin: prompt`. Update `AGENT-NOTES.md` #31 to note that `cmd` inherits core env minus secrets rather than clearing it.
4. **Simplify `setup.sh` inscription & `run.sh`:** Use `summonr inscribe <dir>` (auto topological sort), `summonr run --wait --brief --json --cancel-on-drop` (no more `sqlite3` scraping for basic results or orphaned GPU runs), and add a `test.drill.yaml` with `sandbox: {repos: [bughunt-target]}` so `bughunt-test` is finally drilled offline before every change.

### B. Fix scoring & clean up `gather` noise
1. **Fix the multi-line scorer bug:** In `benchmark/make_gold.py`, preserve original line indentation (`"\n".join(old)` instead of per-line `l.strip()`), OR normalize whitespace per line in `score.yaml` (e.g., split lines → map trim → join). Preserving original indentation in `make_gold.py` is 2 lines and keeps `score.yaml` simple and exact against verbatim source snippets.
2. **Deterministic noise filters in `gather.yaml`:** Before deduping, drop findings where:
   - `claim` is a near-verbatim echo of the angle (e.g., `"Untrusted text reaching a path..."` or exact match against input angles via `params:`),
   - `claim` is a negative/no-bug assertion (`contains(lower(claim), "does not panic")` / `"no vulnerability"` / `"no bug"`),
   - `snippet` is shorter than 12 trimmed chars or is a single brace/signature line.
   This alone removes **~15–20%** of pure noise for free.
3. **Stop ranking by 4B confidence:** Since `qwen3:4b` assigns `0.90–0.95` to nearly everything, rank the test-stage batch by: (a) **multi-angle convergence** (same file + overlapping chunk flagged by ≥2 angles), (b) concrete trigger specificity (length / non-generic trigger), and (c) file diversity (cap findings per `(file, start)` chunk at 2 so one noisy chunk doesn't eat 6 of 25 test slots).

### C. Decouple Location from Diagnosis (the biggest accuracy lever)
Right now `bughunt` asks a 4B model to *both* locate and diagnose, then forces the 35B test writer to prove 4B's (usually wrong) diagnosis. Replace that with a **3-stage funnel**:
1. **Stage 1 — Fast Locator (`qwen3:4b`, chunked):** Keep `bughunt-hunt` cheap, or even simplify its schema to `{file, start, snippet, hotspot_reason}` — its job is *recall* (flagging interesting functions/hunks), not final diagnosis.
2. **Stage 2 — Triage & Re-diagnosis (`Qwen3.6-35B-A3B` or cloud, per unique suspect function/window):** Before writing any Rust test, give the stronger model the full surrounding function (~200–300 lines) + the 4B lead, and explicitly instruct it: *"The initial lead may be wrong about the root cause. Inspect the real code carefully. Either (a) formulate a precise, real bug hypothesis with exact function + call path + invariant violated, or (b) `abstain: true` if no real bug exists here."*
   - This directly solves the `c06fd86` / `4979f5c` failure mode where 4B landed on the right function (`validate_collection`, `validate_grant_scope`) with the wrong claim.
   - Abstaining here is 10× cheaper than writing + compiling + retrying a hopeless repro test.
3. **Stage 3 — Repro Test Writer (`bughunt-test`):**
   - Fix the 40% truncation rate on `Qwen3.6-35B-A3B`: set explicit `num_predict: 8192` (or disable/cap thinking mode via Ollama settings once Summonr supports `think: false` / thinking budget) and keep the prompt focused so it doesn't burn 16k tokens reasoning before emitting JSON.
   - Pass the **full target function + its `use`/imports** (not a blind 150-line slice starting at `found.start`, which often cuts a function in half and causes build failures!).

### D. Harden `bughunt-verdict` (zero false positives, fewer false negatives)
1. **Eliminate false confirmations (0/3 true in baseline):**
   - Reject (`untestable`) any `test_file` that contains **more than one** `BUGHUNT-CONFIRMED` string (catches the both-branches `if/else` cheat immediately!), OR contains `BUGHUNT-CONFIRMED` inside a `serde_json::from_str` / `expect` setup line rather than a final behavior assertion.
   - Better still: add a lightweight **positive-control check** or require that `BUGHUNT-CONFIRMED` only appears inside `assert!` / `panic!` after calling the target module's non-serde function (not merely `serde_json::from_str::<T>`).
2. **Eliminate honest-test false negatives (AGENT-NOTES #35 + Gemini `file_reagent.rs`):**
   - In `bughunt-verdict`, when `inputs.file` is `src/reagents/<name>_reagent.rs`, accept **either** `<name>_reagent::` **or** `reagent::call(` / `reagent::authorize(` with `"<name>"` in `test_file`. That preserves the copied-logic defense while letting honest dispatcher tests count as `confirmed` / `refuted`.

### E. Operational hygiene
- Add `After=docker.service` / `Requires=docker.service` to `/etc/systemd/system/ollama.service.d/override.conf` (or bind Ollama to `0.0.0.0:11434`) so host reboots never leave Ollama down.
- In `run.sh` / test runners, always clean `target-repro` before and after `bughunt-test`, and consider adding a Summonr language-level `finally:` block for guaranteed resource cleanup even when a ritual ends `invalid`.
