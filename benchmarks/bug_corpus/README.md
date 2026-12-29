# Cybernetics Lab — Canonical Bug, Lapse & Foil Corpus (`bug_corpus/`)

Overnight Hunt → Catalogue-First → Fix → Optimize → Iterate verified dataset spanning **`marain`**, **`leyline`**, **`scry`**, **`summonr`**, **`summonr-team`**, and **`summonr-lab-data`**.

## Core Rules

1. **Catalogue-First Rule:** Every real defect discovered during live code hunting, fuzzing, adversarial review, or black-box QA MUST be appended (`status: "catalogued"`) with a minimal deterministic failing reproducer into the discoverer's shard **before** any fix is applied. Once fixed and covered by a regression test, append/update the record's verification status (`status: "fixed_reverified"`) with `fix_summary`.
2. **Strict Provenance Separation (`kind`):** Never inflate counts by mixing synthetic decoys with live bugs. Every record MUST declare one exact provenance kind:
   - `live_bug`: Real defect found in live Wave 3 code, CLI binaries, compilers, or rituals with a deterministic failing reproducer captured prior to fixing.
   - `test_gap_lapse`: Real surviving semantic mutant (`foil`) or boundary input that bypassed existing tests or guards (`lapse` → `whet`).
   - `historical_commit_bug`: Real bug-fix commit mined from repository git history with pre-fix/post-fix ground truth (`branch_or_commit` pinned).
   - `verified_foil_case`: Verified, deduplicated executable fault-injection, property, or boundary test record derived from real repository functions.
3. **One Writer Per Shard:** Each bot appends strictly to its assigned shard file under `shards/` to eliminate concurrent write races.
4. **Strict `scrub_status=CLEAN`:** Never store personal OS usernames, local home-directory paths, real names, emails, or secret tokens anywhere in shard records, fixtures, or reports. Use repo-relative paths (`crates/...`) or synthetic placeholders such as `/work/alice/...`.

## Canonical JSONL Record Schema

Every line in `shards/*.jsonl` and merged `corpus.jsonl` MUST be one valid single-line JSON object containing these fields:

```json
{
  "bug_id": "scry-wave3-0001",
  "kind": "live_bug",
  "repo": "scry",
  "branch_or_commit": "feat/wave3-scry-pierce-inquest",
  "component": "crates/scry-core/src/gate.rs",
  "severity": "P1",
  "category": "panic",
  "title": "Short imperative description of defect",
  "trigger_input": "Minimal anonymized input or AST/YAML/Marain payload",
  "repro_cmd": "Deterministic isolated command demonstrating failure",
  "expected": "Expected fail-closed or documented behavior",
  "actual": "Observed failing output, panic, or exit code",
  "root_cause": "Verified underlying cause",
  "status": "catalogued",
  "fix_summary": "",
  "scrub_status": "CLEAN"
}
```

### Allowed Field Values

- **`kind`:** `live_bug` | `test_gap_lapse` | `historical_commit_bug` | `verified_foil_case`
- **`severity`:** `P0` | `P1` | `P2` | `P3`
- **`category`:** `panic` | `logic` | `security` | `ifc_leak` | `parser` | `sqlite_wal` | `concurrency` | `cli_contract` | `perf` | `mutation_lapse` | `wire_drift` | `compiler` | `ritual_gate`
- **`status`:** `catalogued` | `open` | `regression_test_added` | `fixed_reverified` | `wontfix_documented`
- **`scrub_status`:** `"CLEAN"`

## Assigned Shard Files (`shards/`)

| Shard Path | Owner Bot | Provenance Scope |
|---|---|---|
| `shards/live_marain_leyline.jsonl` | Alcuin, Leyline & Marain Wright | `live_bug` / perf findings + fixes in Wave 3 `marain` & `leyline` |
| `shards/live_scry.jsonl` | Roger Bacon, Scry Lenswright | `live_bug` / perf findings + fixes in Wave 3 `scry` |
| `shards/live_summonr.jsonl` | Wayland, Summonr Smith | `live_bug` / perf findings + fixes in Wave 3 `summonr` |
| `shards/bandit_bob_r1.jsonl` *(and `_r2.jsonl`, ...)* | Bandit Bob | Read-only cross-family security/logic `live_bug` discoveries |
| `shards/diogenes_r1.jsonl` *(and `_r2.jsonl`, ...)* | Diogenes, Fresh-Eyes Verifier | Read-only black-box CLI torture/boundary `live_bug` discoveries |
| `shards/live_rituals_drills.jsonl` | Paracelsus, Lay Practitioner | Ritual/compiler/Scry-gate `live_bug` & `test_gap_lapse` findings |
| `shards/historical_git_bugs.jsonl` | Tycho, Lab Experimenter | Mined `historical_commit_bug` entries from repo git histories |
| `shards/verified_foil_mutants.jsonl` | Tycho, Lab Experimenter | Automated `test_gap_lapse` & `verified_foil_case` harvests |

## Merging, Splitting & Verification

Tycho merges and deduplicates `shards/*.jsonl` into:
- `corpus.jsonl` (deduplicated canonical union with per-`kind` & per-`status` tallies recorded in `benchmarks/MANIFEST.jsonl`)
- `splits/tune.jsonl` and `splits/holdout.jsonl` (strict chronological / repo-stratified tune/holdout splits; zero holdout leakage)
