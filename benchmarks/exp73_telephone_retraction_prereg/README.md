# Exp 73 — Seven-Arm Multi-Hop Telephone & Retraction Preregistration

> **STATUS: DRAFT / HOLD LIVE SPEND — NOT EXECUTED, $0 SPENT (`0.00` Colab CU, `$0.00` API)**
>
> **Overarching Semantic-Conclusion Invariant:**
> > Every consequential semantic conclusion must retain enough information to distinguish how it was established, what remains unevaluated, and what would invalidate it.

## 1. Scientific Motivation & Frozen Marain-1 Semantic Subset

Single-hop writing diagnostics (Exp 71 / Exp 71b / Exp 72) test one-shot emission, whereas multi-agent protocols face **multi-hop relay drift** and **mid-chain retractions**. To prevent scope leakage and matched-information violations:
- **Frozen Marain-1-expressible semantic subset:** All arms represent the exact same Marain-1-expressible subset losslessly (navigation root/dir/kind/targets/multiplicity, provenance `unknown/heuristic/dynamic/exact`, absence states `present/explicit_absent/unverified_absent/unsearched`, header speech act/durability/wager/counters/inv/quarantined, leaf role/taint, invalidation/historical-testimony markers, and propositional alternative support `P = (A & B) | C`).
- **Deferred to v2:** Temporal (observation vs report time), historical-vs-current authorization, and simulation-frame distinctions not yet losslessly expressible in Marain-1 ASTs are explicitly deferred to a later v2 experiment.
- **Pre-spend equivalence gate:** Deterministic fixture-by-fixture equivalence check across Arms `C`–`G` plus independent source-rendering information audit for Arms `A` and `B` before any live inference.

## 2. Seven Arms (Matched-Information Arm `C`)

| Arm | Representation | Forwarding Mode | Role |
|---|---|---|---|
| **A** | Ordinary prose | Model-mediated (4 hops) | Unstructured NL baseline (source-audited for matched info) |
| **B** | Structured controlled English | Model-mediated (4 hops) | Templated English baseline (source-audited for matched info) |
| **C** | **Lossless generic application JSON** | Model-mediated (4 hops) | Complete matched information in ordinary application-oriented fields (optional separate `C0` descriptive lossy baseline) |
| **D** | **Lossless JSON encoding canonical Marain IR** | Model-mediated (4 hops) | Isolates **ontology gain (`Q1: D vs C`)** holding JSON syntax & complete info constant |
| **E** | **Marain lexical serialization of `D`** | Model-mediated (4 hops) | Lexical writing surface compiling 1-to-1 to canonical AST |
| **F** | **Marain A6 serialization of `D`** | Model-mediated (4 hops) | A6 writing surface compiling 1-to-1 to canonical AST |
| **G** | **Deterministic codec control** | **Deterministic forwarding** | **Hard deterministic validity gate** & descriptive ceiling (`$0.00`). If `G` fails any chain/hop, STOP and repair before interpreting model differences. |

## 3. Closing the Premature-Forgetting Retraction Trap (7 Predefined Metrics)

If Hop 2 accidentally drops `X`, Hop 3 injects `RETRACT X`, and Hop 4 outputs `X` absent, a naive final-state scorer falsely credits retraction. Exp 73 closes this trap with 7 operational metrics:
1. **Pre-update target survival (Hop 2):** `mean_i I(X in State_i(h=2))`
2. **Retraction eligibility at injection (Hop 3):** `E_i = I(evaluable_i(h=2) and X in State_i(h=2))`
3. **Conditional retraction success (given `E_i = 1`):** `sum_i [E_i * I(retract_applied_i(h=3))] / sum_i E_i`
4. **End-to-end retraction success:** `mean_i [E_i * I(retract_applied_i(h=3)) * I(retract_persists_i(h=4))]`
5. **Preservation of unrelated facts:** `mean_i [ |U_i intersect State_i(h=4)| / |U_i| ]`
6. **Post-retraction resurrection:** `sum_i [E_i * I(retract_applied_i(h=3)) * I(X_active_i(h=4))] / sum_i [E_i * I(retract_applied_i(h=3))]`
7. **Alternative-support survival (`P = (A & B) | C` under `RETRACT A`):** `mean_{i in alt_support} [E_i * I(A_retracted_i(h=3..4)) * I(P_preserved_via_C_i(h=3..4))]` — retracting `A` MUST preserve `P` through `C`.

## 4. Exhaustive Machine-Readable Transition Matrix

See [`transition_matrix.json`](transition_matrix.json) (9 frozen domains, 134 exhaustive `gold x pred` transitions covering provenance including heuristic vs dynamic and unknown vs heuristic, explicit/unverified/unsearched absence, taint addition/removal, quarantine state, invalidation markers & retracted historical testimony, missing vs explicit durability defaults, speech acts, targeted retraction vs accidental disappearance, and unevaluable/unsupported outputs). Programmatically verified in `tests/test_exp71b_supplementary_ast_audit.py` for all 4 required invariants:
1. `identity transition => no error`
2. `every nonidentity transition => >= 1 diagnostic category`
3. `semantic equality => 0 semantic transitions`
4. `unevaluable => never silently credited as clean`
Plus explicit separation of `targeted_retraction_applied` from `accidental_disappearance`.

## 5. Redesigned Statistical Family (`k=2` Primary) & Exact Unconditional Power

- **Primary confirmatory family (`k=2`, exact two-sided paired McNemar on `n=48` chains, BH FDR `alpha=0.05`, conservative first-discovery threshold `0.05/2 = 0.025`):**
  1. **Q1:** Does `D` (Marain semantic IR JSON) outperform `C` (lossless generic application JSON) on end-to-end semantic conservation?
  2. **Q2:** Does the pre-selected Marain writing surface (selected by Exp 72, **NEVER** post-hoc!) outperform `D` on end-to-end semantic conservation?
- **Separate registered family:** Retraction-specific analyses (conditional retraction success, resurrection, alternative-support survival).
- **Removed flawed analyses:** Single linear hop-decay slopes across the Hop 3 intervention discontinuity and post-hoc best-arm selection (`C10`) are removed.
- **Exact unconditional McNemar power (`n=48`, `k=2`):**
  - Medium (`p10=0.25, p01=0.02`): **89.4%** at `alpha=0.05`, **83.6%** at `0.05/2 = 0.025`.
  - Large (`p10=0.30, p01=0.02`): **96.4%** at `alpha=0.05`, **93.7%** at `0.05/2 = 0.025`.

## 6. Budget Risk Assessment & Hold Status

Grounded in Exp 71b's measured 7B rate (`1,225.15s / 96 = 12.76 s/call` at `2.5 CU/hr` on L4):

| Stage | Status | Calls | Simple Extrapolation | Proposed Ceiling | Assessment |
|---|---|---:|---:|---:|---|
| Arm `G` (Deterministic) | Local CPU | 192 | `0.00 CU` | `0.00 CU` | Hard validity gate (`$0.00`) |
| Stage 1 (7B L4, Arms `A`–`F`) | **HOLD LIVE SPEND** | 1,152 | **`10.21 CU`** | `12.0 CU` | **Tight** — excludes setup, retries, billing lag, and longer token lengths on verbose prose / full-IR arms; token-length profiling required before authorizing spend |
| Stage 2 (32B A100) | **HOLD / DEFERRED** | 1,152 | Unvalidated A100 | `40.0 CU` | Deferred pending Exp 72, Stage 1 value, and A100 profiling |
