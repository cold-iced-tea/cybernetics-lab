# Overnight Bug Campaign — Final Morning Briefing Report

> **Post-snapshot updates:**
> - The 2026-12-14 [Corrections index](LAB-NOTEBOOK.md#corrections-index-2026-12-14) withdrew the accuracy/SoC claims from **Exp 45–54** (because of prompt answer-key leaks and unequal rubrics). Wire byte savings and `O(1)` scaling in Exp 54 stand.
> - The current on-disk `benchmarks/bug_corpus/corpus.jsonl` still has `2,794` rows, now broken down as `2,174` `fixed_reverified`, `502` `catalogued`, `48` `open`, and `70` `wontfix_documented` across `86` shards (newer than the v38 table below).

**Campaign Item:** Overnight Full-Throttle Campaign (internal item 71, no public GitHub link)  
**Status:** FINAL Pre-13:00 Morning Handoff Complete (12:59 MST); corpus and live-shard counts refreshed to on-disk v38 after the post-v37 deterministic merge  
**Scrub Status:** `merge_corpus.py` `scrub_status=CLEAN`; this report passes hardened `ops/datasets/scrub.py` with exit `0`. The full committed tree has local home prefixes replaced with `<HOME>` / `Path.home()` and a residual hardened-scrub set limited to SHA-256/commit digests, the public GitHub org name, and synthetic test fixtures (see PR description)

---

## 1. Executive Summary & Campaign Totals

| Metric | Final Pre-13:00 Verified Snapshot (On-Disk) | Target / Guardrail |
| --- | --- | --- |
| **Bug Corpus v38 (`benchmarks/bug_corpus/corpus.jsonl`)** | **`2,794` deduplicated `CLEAN` records** (**`2,149` `fixed_reverified`**, `43` `open`, `70` `wontfix_documented`, `tune=1,400`, `holdout=1,394`, `0` invalid, synced `MANIFEST.jsonl` digests) across **83 shards** (`4,080` raw lines, `BAD_SCHEMA=0`; same `2,794` bug IDs as v37, `99` live rows re-statused) | `1,000+` verified records (**2.79× EXCEEDED**) |
| **Live Forge & Guildhall Shards** | **`1,319` Forge raw rows** / **`1,511` raw rows across 4 main live shards** (`1,512` incl. `live_lab_data=1`): `live_scry=493`, `live_marain_leyline=419`, `live_summonr=407`, `live_rituals_drills=192` | Catalogue-first before every fix |
| **Watch & Ward Hunting Totals** | **Bandit Bob `432` unique verified live bugs** (R1–R27 across 27 shards) + **Diogenes `90` verified live bugs** (R1–R113 across 113 fresh-eyes rounds) | Independent zero-overlap audits |
| **Squire Simon FINAL Pre-13:00 GREEN Guard (12:57 MST)** | **`0.00 CU`**, **`/tmp 2%`**, **`0 B` agent-targets**, **`0` commits across all 7 baseline worktrees**, **`0` daemon restarts** | Strict zero-CU / zero-pollution guard |
| **Held PRs / `main` Branches** | **`5/5` held PRs untouched**; `summonr#159` master CI PASS (Villard) | Zero commits, pushes, or merges without owner sign-off |

---

## 2. Two Complete Scientific Method Loop Closures (`0.00 CU`)

### Loop Closure #1 — Unicode Shutter Crystallization (`Exp 47 → 48 / 49 / 50 / 52`)
- **Discovery (`Exp 47`):** Isolated `@not_found` fail-closed `INQUEST` (`12/12`) and poisoned-comment FAR (`0/12` vs `91.7%` Legacy Q4).
- **Crystallization:** Paracelsus crystallized `concent-shutter-prep/1` in zero-mana YAML.
- **Verification (`Exp 48, 49, 50, & 52`):** **4/4 CLEAN SWEEPS (`p = 3.73e-9`)**, spanning deterministic spoof shield (`Exp 48`), live crystallized dogfood (`Exp 49`), polyglot live `leyline` + 5-stage Living Concent with `diogenes-0036` VS17–VS256 sweep (`Exp 50`), and follow-on verification (`Exp 52`).

### Loop Closure #2 — Textbook `O(1)` Scaling (`Exp 53 → Alcuin R36 → Exp 54`)
- **Discovery (`Exp 53`):** Live `leyline --ego --max-peers` caught a `CONTAINS` scaling bug under graph noise.
- **Priority Fix (Alcuin R36):** `-85.2%` payload fix adding `omitted_peers=N` truncation accounting.
- **Verification (`Exp 54`, Entry 051, `n = 60` polyglot, `exp54_post_fix_leyline_o1_scaling_loop_closure.json`):**
  - **TEXTBOOK `O(1)` SCALING:** **`+0.12%` byte growth across `5×` noise** (`14,599 B → 14,614 B → 14,617 B`), **`-89.59%` vs JSON** at `noise = 50` (`p = 1.73e-18`).
  - **Arm 2 (`5-Stage Marain --orth`, `7B+3.8B`):** **PERFECT Stage 4 PASS** — **`100%` SoC (`p = 1.16e-10`), `0%` FAR, `0%` FRR**, **`-72.91%` tokens vs prose** and **`-66.69%` vs JSON Arm 1** (which **FAILED** Stage 4 at `8135 bp`).
  - **Honest Joint Predicate Note:** Arm 3 (Tiny `3.8B`) had `1` conservative false reject on the joint predicate (logged transparently, `0%` FAR).

---

## 3. Earlier Foundation Laws (Exp 24–46 — `0.00 CU`)

- **Exp 24b / 25b:** Cognitive Optics (`63.63%` / `2.75×` compression, `p = 4e-6`) & abstention elimination (`48/48`, `p < 1e-11`).
- **Exp 26c / 27 / 28:** Cybernetic Law of Directional Asymmetry (`-83.3%` Dangerous FAR) & Oracle-Coverage Scaling Law (Weak-First `3.8B → 7B` Rust `100%` SoC, `0%` FAR/FRR, `-73.87%` tokens).
- **Exp 29–34:** Python-AST Boundary Law (Honest Ashby Negative Result), Exp 33 Prompt-Injection (`100%` `48/48` SoC, `p = 4e-6`), Exp 34 5-Arm Causal Ablation (`4/4` PASS, every pillar `p < 0.05`).
- **Exp 40 / 45 / 46:** First-ever live 4-stage `ashby_gate_pass=True` on tiny `phi4-mini:3.8b` (`294/294` zero-crash runs, `p = 0.000977`), Causal Requisite Variety (`37–0`, `p = 1.46e-11`), and Stage 4 `4/4` CLEAN SWEEP.

---

## 4. Post-Wave-3 Architectural Recommendation

- **Native Invisible-Character Stripping (`data.strip_invisible`):** Per Paracelsus's finding during Unicode shutter / VS17–VS256 hardening, add a native `data.strip_invisible(mode=format|id)` helper in `crates/summonr-ritual/src/stdlib.rs` after Wave 3 branch integration, replacing verbose YAML `data.replace` chains with a single zero-mana stdlib primitive.

---

## 5. Privacy Scrub & Operational Safety Audit

- **Full Schema & Scrub Audit (`scrub_status=CLEAN`):** Verified **`BAD_SCHEMA=0`** across all **83 shard files** (`4,080` raw JSONL lines) and **`0` genuine Class C PII/secret leaks** across all shards, `corpus.jsonl` (`2,794` records), `MANIFEST.jsonl`, `LAB-NOTEBOOK.md`, and `OVERNIGHT-BUG-CAMPAIGN-REPORT.md`. *(Note: earlier synthetic bug-repro strings in `trigger_input`/`repro_cmd` under hardened BB-R26 rules are Class B synthetic test fixtures, not Class C leaks.)*
- **Hardened `scrub.py` Gate:** `OVERNIGHT-BUG-CAMPAIGN-REPORT.md` passes `ops/datasets/scrub.py --config private.toml` with **exit `0` CLEAN**.

---

## 6. Ready for Owner Wake-Up Decisions

- [ ] Review **Corpus v38** (`2,794` CLEAN, `2,149` `fixed_reverified`, `tune=1,400` / `holdout=1,394`) and **1,511** live Forge+Rituals raw rows (`432` BB + `90` Diogenes).
- [ ] Review both Complete Scientific Method Loop Closures (**Exp 47→52** & **Exp 53→R36→Exp 54 `O(1)` Scaling**).
- [ ] Approve Post-Wave-3 `data.strip_invisible(mode=format|id)` addition in `crates/summonr-ritual/src/stdlib.rs`.
- [ ] Review staged Wave 3 / Stage 6 release docs (`summonr-team/briefs/stage6-release-docs-pack.md`, `summonr-team/briefs/MIGRATIONS.md`, `summonr-team/design/eight-schools-cosmology.md`) and sign off on PRs/merges.
