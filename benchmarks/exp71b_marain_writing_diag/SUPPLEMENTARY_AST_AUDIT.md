# Supplementary Full-Frame Canonical AST Audit & Directional Error Decomposition — Exp 71b

**Classification:** `supplementary_exploratory` (offline re-audit of saved Exp 71b outputs; **$0.00 live inference spend**, **0 Colab CU**).  
**Preservation guarantee:** All preregistered Exp 71b files (`score.py`, `prereg.json`, `slice_manifest.json`, `benchmarks/results/exp71b_marain_writing_diag*.json*`, and Entry 072 in `benchmarks/LAB-NOTEBOOK.md` / `benchmarks/MANIFEST.jsonl`) are preserved verbatim with zero edits.

## 1. Motivation & Scorer Defect

`score.py` (lines 45–78, 162–179) extracts navigation groups while discarding the complete `header.f` and group-level `unit`/`total`/`units` metadata, and sets `semantic_round_trip=True` exclusively from navigation structure, provenance, roles, taint, target identities, and multiplicities. Replacing `task=WRONG` and `act=PETITION` across all 32/32 frozen cases in count-lenient outputs passes `score.py` (`semantic_round_trip=True`) while failing the independent full-frame canonical AST scorer (`supplementary_ast_audit.py`).

## 2. Full-Frame Canonical AST Audit (Saved 7B Outputs, `n=32` per arm, `96` rows total)

| Metric | `7b__a6_strict_fixed` | `7b__a6_lexical_prov` | `7b__v03_count_lenient` |
|---|---:|---:|---:|
| Raw complete-frame parse (pre-`extract()`) | 32/32 (100.0%) | 32/32 (100.0%) | 32/32 (100.0%) |
| Extracted-frame parse | 32/32 (100.0%) | 32/32 (100.0%) | 32/32 (100.0%) |
| Unevaluable outputs | 0/32 (0.0%) | 0/32 (0.0%) | 0/32 (0.0%) |
| Navigation-content accuracy (strict / semantic) | 13/32 (40.6%) | 14/32 (43.8%) | 16/32 (50.0%) |
| Header accuracy (strict / semantic) | **0/32 (0.0%)** | **0/32 (0.0%)** | **32/32 (100.0%)** |
| Markers accuracy (strict / semantic) | 32/32 (100.0%) | 32/32 (100.0%) | 32/32 (100.0%) |
| **Full-frame strict AST exact (`pred_ir == gold_ir`)** | **0/32 (0.0%)** | **0/32 (0.0%)** | **16/32 (50.0%)** |
| **Full-frame semantic accuracy (order-insensitive, multiplicity-preserving)** | **0/32 (0.0%)** | **0/32 (0.0%)** | **16/32 (50.0%)** |
| Speech-act mutation (conditional on evaluable) | 0/32 (0.0%) | 0/32 (0.0%) | 0/32 (0.0%) |
| Provenance inflation (conditional on evaluable `CALLS`) | **4/32 (12.5%)** | 0/32 (0.0%) | 0/32 (0.0%) |
| Provenance erosion (conditional on evaluable `CONTAINS`) | 0/32 (0.0%) | 0/32 (0.0%) | 0/32 (0.0%) |

### Key Supplementary Findings

1. **100% header hallucination on both A6 arms vs 0% on `v03_count_lenient`:** Under full-frame canonical AST scoring, `a6_strict_fixed` and `a6_lexical_prov` drop from `13/32` and `14/32` (nav-only `score.py`) to **0/32 (0.0%)** because 7B fabricates positional header tokens (`wager`: 27/32 A6-strict, 20/32 A6-lexical; `dur`: 16/32 A6-strict, 19/32 A6-lexical; plus `updated=1`, `inv=[:]`, `quarantined=?`, `loop=ok(10)` on 3/32 A6-strict and 2/32 A6-lexical). By contrast, `v03_count_lenient`'s explicit `key=value` header achieves **32/32 (100.0%)** header accuracy and **16/32 (50.0%)** full-frame exact AST accuracy.
2. **4th provenance inflation case uncovered (`m71b-15`):** `score.py` returned early on `m71b-15` because `root` was autocorrected (`src/lexical/rounding.rs:downard` -> `downward`), masking that `a6_strict_fixed` also inflated `CALLS` from `<~` (`heuristic`) to `<=` (`exact`). Conditional on evaluable `CALLS` groups, provenance inflation on `a6_strict_fixed` is **4/32 (12.5%)** vs **0/32 (0.0%)** on `a6_lexical_prov` and `v03_count_lenient`.

### Per-Field-Group Diff Row Counts (`n=32` per arm)

| Field Group | Field | `7b__a6_strict_fixed` | `7b__a6_lexical_prov` | `7b__v03_count_lenient` |
|---|---|---:|---:|---:|
| `header.f` | `version` / `task` / `loop_action` / `act` | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| `header.f` | `updated` / `inv` / `quarantined` / `loop_n` | 3 / 3 / 3 / 3 | 2 / 2 / 2 / 2 | 0 / 0 / 0 / 0 |
| `header.f` | `dur` / `wager` | 16 / 27 | 19 / 20 | 0 / 0 |
| `header.f` | **any header diff** | **32** | **32** | **0** |
| `navigation` | `root` / `prov` / `dir` / `kind` / `unit` / `total` / `units` | 1 / 4 / 0 / 0 / 0 / 1 / 4 | 1 / 0 / 0 / 0 / 0 / 1 / 4 | 1 / 0 / 0 / 0 / 0 / 1 / 6 |
| `navigation` | **any nav diff** | **8** | **5** | **6** |
| `leaves` | `target` / `count` / `role` / `taint` | 0 / 4 / 12 / 0 | 0 / 4 / 14 / 0 | 0 / 6 / 10 / 0 |
| `leaves` | `missing_leaves` / `extra_leaves` | 1 / 0 | 1 / 0 | 1 / 0 |
| `leaves` | **any leaf diff** | **15** | **18** | **16** |
| `markers` | **any marker diff** | **0** | **0** | **0** |

## 3. Three-Category Directional Error Decomposition

Using the explicit field transition matrix in `error_decomposition.py` with deterministic primary precedence `Inflation > Erosion > Substitution`:

### Full-Frame Decomposition (`n=32` per arm)

| Arm | Clean Pass | Unevaluable | Failed | Overlap: Inflation | Overlap: Erosion | Overlap: Substitution | Primary: Inflation | Primary: Erosion | Primary: Substitution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 0 | 0 | 32 | 32 (100.0%) | 4 (12.5%) | 13 (40.6%) | 32 (100.0%) | 0 (0.0%) | 0 (0.0%) |
| `7b__a6_lexical_prov` | 0 | 0 | 32 | 32 (100.0%) | 3 (9.4%) | 14 (43.8%) | 32 (100.0%) | 0 (0.0%) | 0 (0.0%) |
| `7b__v03_count_lenient` | 16 | 0 | 16 | 6 (18.8%) | 1 (3.1%) | 11 (34.4%) | 6 (37.5% of failed) | 0 (0.0%) | 10 (62.5% of failed) |

### Body & Markers Only Decomposition (Isolating Navigation/Leaf Errors from Header Inflation)

| Arm | Clean Pass | Unevaluable | Failed | Overlap: Inflation | Overlap: Erosion | Overlap: Substitution | Primary: Inflation | Primary: Erosion | Primary: Substitution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 13 | 0 | 19 | 8 (25.0%) | 1 (3.1%) | 13 (40.6%) | 8 (42.1% of failed) | 0 (0.0%) | 11 (57.9% of failed) |
| `7b__a6_lexical_prov` | 14 | 0 | 18 | 4 (12.5%) | 1 (3.1%) | 14 (43.8%) | 4 (22.2% of failed) | 0 (0.0%) | 14 (77.8% of failed) |
| `7b__v03_count_lenient` | 16 | 0 | 16 | 6 (18.8%) | 1 (3.1%) | 11 (34.4%) | 6 (37.5% of failed) | 0 (0.0%) | 10 (62.5% of failed) |

## 4. Artifacts & Verification

- Scorer: `benchmarks/exp71b_marain_writing_diag/supplementary_ast_audit.py`
- Error decomposition: `benchmarks/exp71b_marain_writing_diag/error_decomposition.py`
- Results: `benchmarks/results/exp71b_supplementary_ast_audit.json`, `benchmarks/results/exp71b_supplementary_ast_audit_rows.jsonl`, `benchmarks/results/exp71b_error_decomposition.json`
- Tests: `tests/test_exp71b_supplementary_ast_audit.py` (15 tests, including all 10 `header.f`, 7 `navigation`, 4 `leaves`, and marker identity/content single-field mutations).
