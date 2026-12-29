# Handoff Brief for Erasmus, High Practitioner

> **Historical snapshot (superseded):** Written 2026-12-13. The PR statuses below ("Open") are stale, and Exp 14 Stage 2 was subsequently executed (see `benchmarks/LAB-NOTEBOOK.md`, Session 1 Results, and `benchmarks/results/exp14_transformers_stage2_live.json`).

**Date:** 2026-12-13 | **Status:** Ready to stage **Exp 14 Stage 2** (`huggingface/transformers` 30-PR Longitudinal Compression Run)

---

## 1. Current Pinned Baseline & Shipped Artifacts
- **Standalone Marain v0.2.1 (Published):** https://github.com/cold-iced-tea/marain (`97d91c2ab67a`, zero-dep pure-Rust, Claude 0-High, 10k round-trip green; legacy phonetic experiment archived to `$HOME/Archive/marain-legacy`)
- **Leyline PR #1 (Open, Claude 0-High):** https://github.com/cold-iced-tea/leyline/pull/1 (`9e1d689abea7`, Body-FTS5 + Tier-3 BM25 `OR`, release binary `<HOME>/orca/workspaces/leyline/leyline-body-fts/target/release/leyline`, `36/36` tests, `0.0%` `find` `@not_found` across 30 unseen external Rust bugs & `huggingface/transformers`)
- **Summonr PR #159 (Open, Claude 0-High):** https://github.com/cold-iced-tea/summonr/pull/159 (`7249c2d92ae1`, Rung 1 `S3` ABA/`openat2`/`flock` + `S7` two-level IFC, Exp 10 v2 `5/5` passed)
- **Scry:** `<HOME>/Work/scry/target/release/scry` (`cbebb31b7159`, `feat/advanced-logic-gates`)
- **Lab Data & Dispatch Template:** `<HOME>/Work/summonr-lab-data/benchmarks/` (`MANIFEST.jsonl`, `LAB-NOTEBOOK.md`, `WORKER-DISPATCH-TEMPLATE.md`)

---

## 2. Exp 14 Stage 1 Gate — PASSED (4/4 → **GO**)
- **Receipt:** `<HOME>/Work/summonr-lab-data/benchmarks/results/exp14_transformers_stage1.json` (`sha256=b16ecdba1dde`)
- **Cached Subject Repo:** `$HOME/.cache/transformers-longitudinal` (`3924b12e5eb50c905ddbca311c829b31e8b2707b`, 600 commits)
- **Held-Out Split:** `<HOME>/Work/summonr-lab-data/benchmarks/exp14_transformers_stage1/heldout_40_commits.json` (40 chronological multi-file commits)
- **Stage 1 Highlights:**
  - `leyline` indexed `3,356` files / `62,062` nodes / `164,702` edges in `18.16s`; incremental refresh `p95=0.248s`.
  - Marain median wire compression: **62.42%**; Tier-3 BM25 `OR` `find` `@not_found`: **0.00%** (`0/20`).
  - `scry query blast-radius --file <seed> --commits 300`: **`n01=21, n10=0` (`p = 9.54e-7`)** hidden-peer catch over static imports; Macro Recall@10 nearly tripled (`5.77% → 16.38%`).
  - **CLI note for Stage 2:** Use `scry query blast-radius --file <seed> --commits 300` (not `scry digest repo --focus-file`, which is Rust-only).

---

## 3. Next Mission for Erasmus: Stage Exp 14 Stage 2
1. **Finish/verify Stage 2 harness & 30-PR `--mock` smoke test** (`benchmarks/exp14_transformers_stage2/`, 0 CU — check if partial scaffold exists from interrupted worker):
   - 30 chronological multi-file `transformers` commits (10 tune PRs `#1–10` + 20 blind holdout PRs `#11–30`).
   - **Arm A (`standard_agent`):** Unbatched `rg_search` + `read_slice` + raw JSON/stderr + LLM review on every PR.
   - **Arm B (`full_bounded_stack`):** Batched `leyline` (`9e1d689abea7`, Marain) + pre-edit `scry query blast-radius` Ghost Arch warnings + out-of-model $\beta_1$ loop breaker + `summonr` blast-radius hold + longitudinal `scry crystallize` / `verify --exhaustive` / `diff` vitrification after PR #10.
2. **Provision G4 (96 GB Blackwell) or H100 (80 GB) on Colab** (`grimoire-l4` was cleanly stopped to save CU):
   - Serve **`Qwen/Qwen2.5-32B-Instruct-AWQ`** (or **`Qwen/Qwen2.5-72B-Instruct-AWQ`**) with `--max-model-len 16384 --enable-auto-tool-choice --tool-call-parser hermes`.
   - Tunnel to `:18510` and attach `$HOME/Work/summonr-lab-data/bin/gpu-broker serve --session <session> --gpu <g4|a100|l4> --port 18500 --max-minutes <N> --max-cu <X> --idle-minutes 10` (both `--max-minutes` and `--max-cu` are mandatory; see `docs/gpu-broker.md`).
3. **Run Stage 2 live** via `gpu-broker` (`:18500/v1`), record to `MANIFEST.jsonl` via `lab_ctl.py record`, and track the **Vitrification Curve** (marginal tokens, turns, wall-clock, hidden-peer recall, and false-accept rate across PRs `#1–10` → `#11–20` → `#21–30`).
4. **Secondary Backlog (after Stage 2):** Exp 15 (Compaction-Boundary Amnesia), Exp 16 (GE-Weighted Blast-Radius Gate), Exp 17 (Persistence Attractor Breaker + Intrinsic State-Change Clocks).
