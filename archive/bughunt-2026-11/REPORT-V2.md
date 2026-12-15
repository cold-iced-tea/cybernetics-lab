# Bughunt v2 Overnight Report & 35B-A3B A/B Hunt Results

**Date:** 2026-11-23 (04:14 – 05:36 MST)
**Branch / commit:** `master` at `aeab2af` (includes `34b4259` runtime/perf/DX stack + `feat/bughunt-v2` commits `fb4b29c`, `bfff1a5`, `aeab2af`)
**Binary:** `$HOME/Work/summonr/target/release/summonr`

---

## 1. Executive Summary

1. **Bughunt v2 shipped and pushed to `master` (`aeab2af`):**
   - Adopted `each` `keep:`, `data.range`, `data.index_of`, `data.flatten`, `data.unique_by`, `data.coalesce`, `data.filter` `params:`, `env:` + `stdin:` for cloud CLIs, `inscribe <DIR>`, `--brief --cancel-on-drop`, and a new sandboxed write-path drill (`test.drill.yaml` with `sandbox: {repos: [bughunt-target]}`).
   - **8/8 offline drills PASS** with **zero compile-time lint warnings**, and **676 Rust tests PASS**.
2. **v2 `gather` + `score` rescore across all 4 saved overnight hunt sets (12.3s total!):**
   - Cut gathered noise by **12–15%** across all four sets by dropping angle-echoes and `"does not panic"` / `"no vulnerability"` claims.
   - Per-line indentation normalization in `score.yaml` automatically recovered `4979f5c:src/reagent.rs:2` (`0/2 → 1/2` gold).
3. **v2 `bughunt-test` across all 4 labs (100 findings total, `triage=true`, `keep: [result]`, `num_predict: 6144`):**
   - **4/4 labs returned `outcome: returned`, `error: None`** (eliminated all 4 v1 1 MiB loop failures; worktrees & `repro` branches cleaned up automatically).
   - **3.7× faster:** total wall time dropped from **8,038s (2h 14m) → 2,175s (36m 15s)**; total tokens dropped **992,904 → 719,569 (-27.5%)**.
   - **3.3× fewer truncations:** `item_invalid` dropped from **40/100 → 12/100**.
   - **0 false confirmations** (down from 3/3 in v1); triage dismissed **61/100** false leads in ~3s each without wasting Cargo builds.
4. **Breakthrough: `Qwen3.6-35B-A3B` A/B hunt (`--model` override, `num_predict=4096`) beat `qwen3:4b` on BOTH speed and accuracy:**
   - Because `Qwen3.6-35B-A3B` is a 3B-active MoE, it ran **15–17% FASTER than `qwen3:4b`** on both sets (`gemini-reagents`: **310s** vs 364s; `fix-4979f5c`: **2039s** vs 2453s).
   - **`gemini-reagents`:** located **14/19** gold hunks (vs 11/19 v1 / 9/19 v2 on 4B) with fewer raw findings (149 vs 192, **27.5%** gathered hit rate).
   - **`fix-4979f5c`:** located **2/2** gold hunks (`authorize_mcp` + `validate_grant_scope`, vs 0/2 shipped / 1/2 norm on 4B) and **accurately diagnosed `validate_grant_scope`'s `_ => return Ok(())` bypass** — the first real fix-commit diagnosis by a local model.

---

## 2. Detailed Comparison Tables

### v1 vs v2 `bughunt-rescore` (on saved `qwen3:4b` hunts)

| Gold set | v1 Gathered (gold) | v2 Gathered (gold) | Noise cut | v2 Wall time |
| --- | --- | --- | ---: | ---: |
| `fix-c06fd86` | 547 (`1/2`) | **467** (`1/2`) | -14.6% | 3.49s |
| `fix-4979f5c` | 624 (`0/2`) | **533** (`1/2` recovered) | -14.6% | 4.24s |
| `fix-35f37f0` | 558 (`4/9`) | **480** (`4/9`) | -14.0% | 3.74s |
| `gemini-reagents` | 89 (`11/19`*) | **78** (`9/19`*) | -12.4% | 0.82s |

*\*The 2 hunks dropped on `gemini-reagents` (`gemini-6`, `gemini-48`) had only verbatim angle-echo claims (`"Untrusted text reaching a path"`).*

### v1 vs v2 `bughunt-test` (local `Qwen3.6-35B-A3B` / `qwen3:4b`, 25 findings × 4 labs)

| Gold set | v1 Outcome / Time | v2 Outcome / Time | v1 Req / Tok | v2 Req / Tok | v1 Verdicts (C/R/U/Inv) | v2 Verdicts (C/R/D/U/Inv) |
| --- | --- | --- | --- | --- | --- | --- |
| `fix-c06fd86` | `invalid` / 1777s | **`returned` / 574s** | 32 / 223,555 | 40 / 180,160 | 1* / 6 / 9 / 9 | 0 / 0 / **15** / 6 / 4 |
| `fix-4979f5c` | `invalid` / 1997s | **`returned` / 410s** | 34 / 248,037 | 38 / 154,879 | 1* / 3 / 11 / 10 | 0 / 0 / **17** / 6 / 2 |
| `fix-35f37f0` | `invalid` / 2269s | **`returned` / 544s** | 32 / 264,203 | 40 / 177,465 | 1* / 3 / 9 / 12 | 0 / 2 / **15** / 5 / 3 |
| `gemini-reagents` | `invalid` / 1995s | **`returned` / 647s** | 36 / 257,109 | 45 / 207,065 | 0 / 2 / 14 / 9 | 0 / 0 / **14** / 8 / 3 |
| **Total** | **0/4 returned / 8038s** | **4/4 returned / 2175s** | 134 / 992,904 | 163 / 719,569 | 3* / 14 / 43 / 40 | **0 / 2 / 61 / 25 / 12** |

*Legend: C = confirmed (`*` = all 3 in v1 were false confirmations), R = refuted, D = dismissed by triage, U = untestable, Inv = `item_invalid` (truncated).*

### A/B Hunt: `qwen3:4b` vs `Qwen3.6-35B-A3B` (same 3 angles, v2 rituals)

| Gold set | Model | Wall time | Req | Tokens | Raw → Gathered | Gold located | Gold diagnosed |
| --- | --- | ---: | ---: | ---: | --- | :---: | :---: |
| `gemini-reagents` | `qwen3:4b` (v1/v2) | 364s | 75 | 164,734 | 192 → 78 | 9/19 (v2) | n/a |
| `gemini-reagents` | **`Qwen3.6-35B-A3B`** | **310s** (-15%) | 75 | 179,785 | 149 → 120 | **14/19** (33 hits) | n/a |
| `fix-4979f5c` | `qwen3:4b` (v1/v2) | 2453s | 573 | 987,895 | 1,273 → 533 | 1/2 (v2) | 0/2 (1 partial) |
| `fix-4979f5c` | **`Qwen3.6-35B-A3B`** | **2039s** (-17%) | 573 | 1,115,951 | 1,051 → 819 | **2/2** (3 hits) | **1/2** (`validate_grant_scope`) |

---

## 3. End-to-End Test of `ab35b-fix-4979f5c` Gold Hits (50s, 7 req, 24.8k tok)

Running v2 `bughunt-test` on the 3 gold-hitting findings from `ab35b-fix-4979f5c` produced two super instructive observations:

1. **`src/reagent.rs@1200` (`validate_grant_scope`):** `Qwen3.6-35B-A3B` wrote a **real, compiling Rust test on the first try** calling `crate::reagent::validate_grant_scope("unknown", &on, &into)` that failed with `BUGHUNT-CONFIRMED: unknown reagent bypassed scope validation`.
   - **Tiny edge case found in our new `verdict.yaml` guard:** The model quoted `"BUGHUNT-CONFIRMED"` inside a `//` comment while explaining the prompt instructions, so `data.split(test_file, "BUGHUNT-CONFIRMED")` counted 2 occurrences (1 in comment + 1 in `panic!`) and marked it `untestable`.
   - *Nuance:* The test passed empty `on`/`into` maps (which `4979f5c` still allows for MCP reagents; the real exploit passes non-empty `on`/`into`), so it proved the `_ => return Ok(())` path rather than the full scoped-grant bypass.
2. **`src/reagent.rs@750` (`authorize_mcp`):** Because `authorize_mcp` is private (`fn authorize_mcp`, not `pub(crate)`), the model copied `authorize_mcp` into `bughunt_repro.rs` and tested its own copy — and `verdict.yaml`'s `names_code` guard caught it cold and marked it `untestable`.

---

## 4. Recommended Next Steps (v2.1)

1. **Switch `scan-file.yaml`'s default model from `qwen3:4b` to `Qwen3.6-35B-A3B`** (with `num_predict: 4096`): it is **15–17% faster** on this GPU, locates significantly more gold hunks (`14/19` vs `9/19`, `2/2` vs `1/2`), and actually diagnoses real bugs.
2. **Fix the comment-quote false negative in `verdict.yaml`:** Instead of counting `"BUGHUNT-CONFIRMED"` anywhere in `test_file` (which counts `//` comments), count occurrences of `"BUGHUNT-CONFIRMED` (with the opening quote) or strip comment lines first (or count `panic!(` + `assert` lines containing `BUGHUNT-CONFIRMED`).
3. **Give `test.yaml` crate-level `pub(crate)` call guidance for private functions:** When a finding targets a private `fn` (like `authorize_mcp`), instruct the test writer to call the public entry point in the same module (`crate::reagent::authorize(...)`) rather than copying the private function.
4. **Fix `ollama.service` boot ordering:** Add `After=docker.service` / `Requires=docker.service` to `/etc/systemd/system/ollama.service.d/override.conf` so host reboots never leave Ollama unbound.
