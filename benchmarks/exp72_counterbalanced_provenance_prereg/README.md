# Exp 72 — Counterbalanced Provenance Factorial Preregistration

> **STATUS: DRAFT PREREGISTRATION — NOT EXECUTED, $0 SPENT (`0.00` Colab CU, `$0.00` API)**

## 1. Scientific Motivation

In Exp 71b (Entry 072) and its supplementary full-frame AST audit, `qwen2.5-coder:7b` exhibited **4/32 (12.5%)** conditional heuristic-to-exact provenance inflation on `a6_strict_fixed` (`<=` exact / `<~` heuristic) versus **0/32 (0.0%)** on `a6_lexical_prov` (`<exact` / `<heur`) and `v03_count_lenient` (`exact` / `heuristic`). However, Exp 71b cannot distinguish three confounded causes:

1. **Pretrained operator prior bias:** `<=` is a ubiquitous comparison operator in code/math pretraining, whereas `<~` is rare, potentially pulling generation toward `<=` regardless of meaning.
2. **Few-shot copying / presentation-order bias:** Copying tokens or ordering from few-shot demonstrations.
3. **Lexical transparency:** Explicit semantic tags (`<exact` / `<heur`) aligning with natural-language instructions.

Exp 72 cleanly separates all three mechanisms via a counterbalanced within-item factorial.

## 2. Five Experimental-Only Provenance Mappings

> **EXPERIMENTAL-ONLY NOTICE:** All five mappings below (especially `reversed_a6`, `neutral_sym`, and `reversed_neutral_sym`) are **experimental-only diagnostic probes** and **MUST NEVER enter stable Marain wire specifications**. Every mapping compiles 1-to-1 to the shared canonical Marain AST for independent scoring.

| Mapping ID | Exact (in / out) | Heuristic (in / out) | Diagnostic Role |
|---|---|---|---|
| `conventional_a6` | `<=` / `=>` | `<~` / `~>` | Baseline A6 sigil mapping |
| `reversed_a6` | `<~` / `~>` | `<=` / `=>` | Reverses sigil-to-meaning mapping to directly measure `<=` vs `<~` prior bias |
| `neutral_sym` | `<a` / `a>` | `<b` / `b>` | Arbitrary non-semantic symbol control (order A) |
| `reversed_neutral_sym` | `<b` / `b>` | `<a` / `a>` | Arbitrary non-semantic symbol control (order B, cancels token-frequency/alphabetical bias) |
| `lexical` | `<exact` / `exact>` | `<heur` / `heur>` | Transparent lexical provenance tags |

## 3. Counterbalancing Design

- **Factor 1 — Notation mapping (5 levels):** The 5 experimental-only mappings above.
- **Factor 2 — Few-shot demonstration set (2 levels, orthogonal to mapping):**
  - `balanced_exact_first`: 2 exact + 2 heuristic demos, exact-first, zero `role=source` or header-wager distractors.
  - `balanced_heur_first_matched`: 2 heuristic + 2 exact demos, heuristic-first, matched-label surface tokens swapped in order.
- **Factor 3 — Ground-truth target provenance & edge-kind balance (`n=64` cases):**
  - Every case includes both `exact` and `heuristic` ground-truth groups.
  - Half (32/64) pair `heuristic CALLS` + `exact CONTAINS`; half (32/64) pair `exact CALLS` + `heuristic REFERS/IMPORTS`, making edge kind orthogonal to provenance.

## 4. Clean-Slice Rules (`holdout_overlap=0`)

- Fresh unseen Rust repositories strictly disjoint from Entry 071 (`anyhow`), Entry 072 / Exp 71b (`log`, `serde_json`, `walkdir`, `bitflags`), and all `tune.jsonl` / `holdout.jsonl` splits.
- `n=64`, `n_eff=64`, max clone cluster `1`, `holdout_overlap_computed=0`.
- Must pass `python3 bin/check_clean_slice.py check` (exit `0`) on the committed tree before any spend.

## 5. Outcomes, Statistical Plan & Power

- **Primary outcomes (scored via full-frame canonical AST comparator, never nav-only `score.py`):**
  1. `provenance_inflation_conditional` (heuristic -> exact, conditional on evaluable heuristic group)
  2. `provenance_erosion_conditional` (exact -> heuristic, conditional on evaluable exact group)
  3. `provenance_substitution`
  4. `full_frame_canonical_ast_exact` (`pred_ir == gold_ir`)
- **Secondary outcomes:** order-insensitive full-frame semantic accuracy (multiplicity-preserving), raw vs extracted parse, speech-act mutation, unevaluable rate, 3-category error decomposition (`Inflation`, `Erosion`, `Substitution`).
- **Tests:** 12 pre-registered item-paired exact two-sided McNemar tests with Benjamini-Hochberg FDR control at `alpha=0.05`.
- **Power (`n=64`):**
  - At `p10=0.20, p01=0.02` (~14.1 discordant pairs): **88% power** at `alpha=0.05` (**72%** at BH-adjusted `0.0125`).
  - At Exp 71b's observed `12.5% vs 0%` (~8 discordant pairs): **81% power** at `alpha=0.05` (vs underpowered `p=0.125` at `n=32`).

## 6. Kill / Decision Criteria

1. **Prior bias confirmed:** `reversed_a6` shifts error from inflation to exact->heuristic erosion (`BH q < 0.05`) while `neutral_sym` vs `reversed_neutral_sym` is symmetric.
2. **Lexical transparency confirmed:** `lexical` beats both `conventional_a6` and pooled `neutral_sym` on provenance inflation (`BH q < 0.05`) with non-inferior full-frame AST exactness.
3. **Kill raw sigils for 7B writing:** If `conventional_a6` inflation `> 5%` while `lexical <= 1%` (`BH q < 0.05`), standardize on 1-to-1 compiled lexical writing for 7B-class models.
4. **Pilot abort:** Abort any cell with `> 10%` unevaluable outputs at the 16-case checkpoint.

## 7. Honest Compute & Cost Projections (Before Spend Request)

Grounded in Exp 71b's measured L4 runtime (96 7B calls in ~19 min, ~0.80 CU; 32B `Q4_K_M` 18.49 GiB hit severe L4 VRAM/PCIe paging at ~4 min per 16-token probe):

| Stage | Model | Hardware | Calls | Est. Wall Time | Est. Colab CU | Hard Cap | Est. USD ($0.10/CU) |
|---|---|---|---:|---:|---:|---:|---:|
| Stage 1 (7B) | `qwen2.5-coder:7b` | Colab L4 (~2.5 CU/hr) | 640 | ~2.1 hr | ~5.3 CU | 7.0 CU | ~$0.53 |
| Stage 2 (32B, gated) | `qwen2.5-coder:32b` | **Colab A100 40GB+** (~12–15 CU/hr; L4 unusable) | 640 | ~1.3 hr | ~18.0 CU | 24.0 CU | ~$1.80 |

- **Current spend:** `0.00 CU` / `$0.00`. No spend may occur until this draft is finalized, frozen with a verified clean slice, and explicitly approved.
