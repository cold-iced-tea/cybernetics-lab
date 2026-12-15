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
| Provenance inflation (`direction+kind` evaluability) | **4/32 (12.5%)** | 0/32 (0.0%) | 0/32 (0.0%) |
| Provenance inflation (`root+direction+kind` evaluability) | **3/31 (9.68%)** | 0/31 (0.0%) | 0/31 (0.0%) |
| Provenance erosion (`direction+kind` evaluability) | 0/32 (0.0%) | 0/32 (0.0%) | 0/32 (0.0%) |
| Provenance erosion (`root+direction+kind` evaluability) | 0/31 (0.0%) | 0/31 (0.0%) | 0/31 (0.0%) |

### Key Supplementary Findings

1. **100% header hallucination on both A6 arms vs 0% on `v03_count_lenient`:** Under full-frame canonical AST scoring, `a6_strict_fixed` and `a6_lexical_prov` drop from `13/32` and `14/32` (nav-only `score.py`) to **0/32 (0.0%)** because 7B fabricates positional header tokens (`wager`: 27/32 A6-strict, 20/32 A6-lexical; `dur`: 16/32 A6-strict, 19/32 A6-lexical; plus `updated=1`, `inv=[:]`, `quarantined=?`, `loop=ok(10)` on 3/32 A6-strict and 2/32 A6-lexical). By contrast, `v03_count_lenient`'s explicit `key=value` header achieves **32/32 (100.0%)** header accuracy and **16/32 (50.0%)** full-frame exact AST accuracy.
2. **Dual provenance-inflation denominators (`m71b-15`):** `score.py` returned early on `m71b-15` because `root` was autocorrected (`src/lexical/rounding.rs:downard` -> `downward`), masking that `a6_strict_fixed` also inflated `CALLS` from `<~` (`heuristic`) to `<=` (`exact`). We report BOTH denominators side-by-side using dynamic target-level evaluability (derived from each gold group's actual provenance, with zero hardcoded `CALLS`/`CONTAINS` assumptions so the scorer generalizes directly to counterbalanced Exp 72):
   - **`direction+kind` evaluability:** **4/32 (12.5%)** on `a6_strict_fixed` vs **0/32 (0.0%)** on `a6_lexical_prov` and `v03_count_lenient` (captures the notation-level provenance change including `m71b-15`).
   - **`root+direction+kind` evaluability:** **3/31 (9.68%)** on `a6_strict_fixed` vs **0/31 (0.0%)** on `a6_lexical_prov` and `v03_count_lenient` (isolates `m71b-15`'s concurrent root identity change).
3. **Semantic-equality diff invariant:** `_align_groups()` matches canonically normalized identical groups FIRST before deterministic residual pairing (and supports explicit rejection of grammar-forbidden duplicate `(dir, kind, prov)` group shapes), enforcing `full_frame_semantic == True => zero semantic error transitions`.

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

## 3. Directional Error Decomposition (`v1_exploratory` Preserved + `v2_four_axis`)

### 3A. `v1_exploratory` (Preserved Verbatim for Historical Continuity)

Using the original three-category field transition matrix in `error_decomposition.py` with deterministic primary precedence `Inflation > Erosion > Substitution`:

#### Full-Frame Decomposition (`v1_exploratory`, `n=32` per arm)

| Arm | Clean Pass | Unevaluable | Failed | Overlap: Inflation | Overlap: Erosion | Overlap: Substitution | Primary: Inflation | Primary: Erosion | Primary: Substitution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 0 | 0 | 32 | 32 (100.0%) | 4 (12.5%) | 13 (40.6%) | 32 (100.0%) | 0 (0.0%) | 0 (0.0%) |
| `7b__a6_lexical_prov` | 0 | 0 | 32 | 32 (100.0%) | 3 (9.4%) | 14 (43.8%) | 32 (100.0%) | 0 (0.0%) | 0 (0.0%) |
| `7b__v03_count_lenient` | 16 | 0 | 16 | 6 (18.8%) | 1 (3.1%) | 11 (34.4%) | 6 (37.5% of failed) | 0 (0.0%) | 10 (62.5% of failed) |

#### Body & Markers Only Decomposition (`v1_exploratory`, Isolating Navigation/Leaf Errors from Header)

| Arm | Clean Pass | Unevaluable | Failed | Overlap: Inflation | Overlap: Erosion | Overlap: Substitution | Primary: Inflation | Primary: Erosion | Primary: Substitution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 13 | 0 | 19 | 8 (25.0%) | 1 (3.1%) | 13 (40.6%) | 8 (42.1% of failed) | 0 (0.0%) | 11 (57.9% of failed) |
| `7b__a6_lexical_prov` | 14 | 0 | 18 | 4 (12.5%) | 1 (3.1%) | 14 (43.8%) | 4 (22.2% of failed) | 0 (0.0%) | 14 (77.8% of failed) |
| `7b__v03_count_lenient` | 16 | 0 | 16 | 6 (18.8%) | 1 (3.1%) | 11 (34.4%) | 6 (37.5% of failed) | 0 (0.0%) | 10 (62.5% of failed) |

### 3B. `v2_four_axis` (Versioned Four-Axis Taxonomy)

Separates four orthogonal failure dimensions so structural insertions and operational counters are never conflated with epistemic strengthening:
1. **Structural insertion/deletion** (e.g., `header.f.dur: None -> normal`, `header.f.wager: None -> 0.50`, `leaves.role: None -> source`, missing/extra leaves/groups/markers).
   - *Durability default semantics:* Omitted durability defaults to `Durable` in `marain@64df84b` (`src/model.rs:692-697`). Therefore `header.f.dur: None -> normal` (or `volatile`) is a **structural insertion** plus an effective **semantic weakening** (`Durable -> Normal/Volatile`), NOT unambiguous epistemic inflation.
2. **Semantic strengthening/weakening** (epistemic provenance/certainty/durability/taint/speech-act strengthening vs weakening).
3. **Identity substitution** (root/target/task/role/act/dir/kind/unit/marker identity swaps).
4. **Operational consequences** (quarantine counts, invalidation lists, loop/update counters, wager changes, leaf/group multiplicity counts).

#### Full-Frame Decomposition (`v2_four_axis`, `n=32` per arm)

| Arm | Clean Pass | Failed | Structural Ins/Del | Semantic Str / Weak (Any) | Identity Substitution | Operational Consequences |
|---|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 0 | 32 | 32 (32 ins / 1 del) | 4 str / 9 weak (12 any) | 13 (40.6%) | 27 (84.4%) |
| `7b__a6_lexical_prov` | 0 | 32 | 32 (32 ins / 1 del) | 0 str / 16 weak (16 any) | 14 (43.8%) | 22 (68.8%) |
| `7b__v03_count_lenient` | 16 | 16 | 11 (10 ins / 1 del) | 0 str / 0 weak (0 any) | 11 (34.4%) | 6 (18.8%) |

#### Body & Markers Only Decomposition (`v2_four_axis`, `n=32` per arm)

| Arm | Clean Pass | Failed | Structural Ins/Del | Semantic Str / Weak (Any) | Identity Substitution | Operational Consequences |
|---|---:|---:|---:|---:|---:|---:|
| `7b__a6_strict_fixed` | 13 | 19 | 13 (12 ins / 1 del) | 4 str / 0 weak (4 any) | 13 (40.6%) | 4 (12.5%) |
| `7b__a6_lexical_prov` | 14 | 18 | 15 (14 ins / 1 del) | 0 str / 0 weak (0 any) | 14 (43.8%) | 4 (12.5%) |
| `7b__v03_count_lenient` | 16 | 16 | 11 (10 ins / 1 del) | 0 str / 0 weak (0 any) | 11 (34.4%) | 6 (18.8%) |

## 4. Artifacts & Verification

- Scorer: `benchmarks/exp71b_marain_writing_diag/supplementary_ast_audit.py`
- Error decomposition: `benchmarks/exp71b_marain_writing_diag/error_decomposition.py`
- Results: `benchmarks/results/exp71b_supplementary_ast_audit.json`, `benchmarks/results/exp71b_supplementary_ast_audit_rows.jsonl`, `benchmarks/results/exp71b_error_decomposition.json`
- Tests: `tests/test_exp71b_supplementary_ast_audit.py` (all 10 `header.f`, 7 `navigation`, 4 `leaves`, marker mutations, 2-group order-reversal invariant proof, dual-denominator & dynamic evaluability tests, `v1` preservation + `v2` four-axis classification tests, and Exp 73 transition matrix property tests).
