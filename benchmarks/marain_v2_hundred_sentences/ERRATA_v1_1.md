# Hundred Sentences Semantic Conformance Suite — Errata & Provenance Ledger (`v1.0` -> `v1.1`)

**Author:** Diogenes, Fresh-Eyes Verifier (independent zero-IR semantic authoring; `$0.00` spend; zero consultation with Brunelleschi or Alcuin)
**Status:** Pre-merge `v1.1` author erratum repin (`consumed=0` on sealed `cases_blind_20.jsonl`; no candidate evaluation has occurred against `blind_20`)

---

## 1. Preserved `v1.0` Provenance Pins (Unmodified Original Files)

The original independently authored `v1.0` files remain preserved byte-for-byte unaltered:

| File (`v1.0`) | Bytes | SHA-256 (16-hex prefix; full 64-hex in `blind_ledger.json` / `prereg.json`) |
|---|---:|---|
| `cases_design_80.jsonl` | `345,172` | `sha256:6324ead7be3ad13d` |
| `cases_blind_20.jsonl` | `89,323` | `sha256:14b68495e85e38a0` |
| `RUBRIC.md` | `10,287` | `sha256:00ffc4824775388f` |

---

## 2. Repinned `v1.1` Deliverable SHA-256 Pins

| File (`v1.1`) | Cases / Scope | Bytes | SHA-256 (16-hex prefix; full 64-hex pinned in harness manifest) |
|---|---|---:|---|
| `cases_design_80.jsonl` | 80 design cases (8 per category, `hundred-sentences/1.1`) | `472,800` | `sha256:449b99299de56d00` |
| `cases_blind_20.jsonl` | 20 sealed blind cases (2 per category, `consumed=0`, pre-merge author erratum repin) | `123,604` | `sha256:1a6bcc69222f2ae3` |
| `RUBRIC.md` | Updated two-level conformance rubric (`hundred-sentences/1.1`) | `11,139` | `sha256:f535e65182eadb61` |
| `ERRATA_v1_1.md` | This versioned erratum & provenance ledger | *(verified via `sha256sum` upon delivery)* | *(pinned in delivery manifest)* |

---

## 3. Summary of `v1.1` Semantic & Structural Corrections

### 3.1 Schema-Wide Additions (All 100 Cases: 80 Design + 20 Sealed Blind)
1. **Structured `AuthorityAssessment` (Review Section 1.1):** Every case's `state_vector` now carries `authority_assessment` with variants `NotApplicable`, `NotEvaluated`, or `Evaluated {decision, principal, action_or_claim, scope}`, resolving the charter boundary for purely epistemic cases.
2. **Per-Pole `EvidenceAssessment` Under Incomplete / Budget-Halted Evaluation (Review Section 1.2):** Every case's `state_vector` now carries `evidence_assessment` (`support_P`, `support_not_P` in `{FOUND, NOT_FOUND, NOT_EVALUATED}` plus `completed_belnap`). Under `BUDGET_EXCEEDED` (using deterministic work budgets rather than wall-clock deadlines), unfinished poles remain `NOT_EVALUATED` with `completed_belnap = null` instead of manufacturing `NEITHER (0,0)`.
3. **CRUX Independent Predicates, Precedence & Diagnostics (Review Section 1.3):** All CRUX cases carry independent predicates (`sensitivity_witness`, `reconciliation_witness`, `decisiveness_certificate`, `axiomatic_certificate`, `evaluation_completeness`), explicit `nonempty_admissible_space`, shared `SubstantiveAgreement` predicate, `inclusion_minimal_conflicting_subset`, presentation precedence **`AXIOMATIC > DECISIVE > RECONCILING > SENSITIVE > UNRESOLVED`**, and **`NO_EMPIRICAL_RECONCILIATION_FOUND`** as a structured diagnostic rather than a competing classification.
4. **Structural Lineage vs Statistical Independence (Review Section 1.6):** Clarified (`HS-026`) that `DISJOINT_CLOSED` certifies structural disjointness within the named lineage dimension and scope, whereas full probabilistic statistical independence additionally requires a declared probability model and causal justification.
5. **Two-Level Certification & Machine-Checkable Typed Predicates (Review Sections 2.2–2.4):**
   - Added `intended_interpretation.required_witnesses` across all 100 cases to support Level 2 (`Semantic Conformance`) verification.
   - Added `intended_interpretation.coverage_mode` (`discovery` vs `certificate_recognition_and_counterfactual_isolation`).
   - Added machine-checkable `typed_predicate` (`{predicate, subject, target_context, source_context, forbidden_value, dimension, condition}`) to all `133` `prohibited_inferences` across the 100 cases so harnesses grade semantic objects rather than prose regexes.
   - Added machine-checkable `typed_invariants` (`301` typed before/after invariant records across the 100 cases) alongside `preserved_invariants` in `update_or_invalidation`.

### 3.2 Specific Public Design Case Corrections (Review Section 2.6)
- **`HS-002`:** Replaced wall-clock `500ms` timeout with deterministic `10,000-CFG-step` work budget; replaced completed `NEITHER (0,0)` under `BUDGET_EXCEEDED` with per-pole `PARTIAL(support_P=NOT_EVALUATED, support_not_P=NOT_EVALUATED)` and added typed prohibited inference blocking coercion to completed `NEITHER (0,0)`.
- **`HS-026`:** Added explicit structural-lineage vs probabilistic-model distinction and corresponding prohibited inference (`PI-2`).
- **`HS-037`:** Preserved canonical sentence verbatim; updated `Q3` to distinguish `NOT_ESTABLISHED(KNOWS)` (base case: never personally examining the charter does not rule out indirect independent evidence) from `ESTABLISHED(NOT KNOWS)` (post-update `U1` once outer forensic audit proves `NOT P1`, applying factivity contrapositive), and added explicit typed prohibited inference `PI-2` forbidding conflation of `NOT_ESTABLISHED(KNOWS)` with `ESTABLISHED(NOT KNOWS)`.
- **`HS-083`:** Removed pre-baked sensitivity conclusion from `situation` so the evaluator must derive sensitivity from the tier rules; aligned with CRUX precedence (`SENSITIVE` with diagnostic `NO_EMPIRICAL_RECONCILIATION_FOUND`); split `PI-1` (`RECONCILING`) and `PI-2` (`DECISIVE`).
- **`HS-084`:** Split `Q1` (invariant rule inquiry: *"Does M = no_test (mutual ABSTAIN) qualify as a valid SubstantiveAgreement reconciliation witness?"* -> `NO` in both base and contrast) from `Q2` (variable CRUX classification -> `SENSITIVE` in base, flipping to `RECONCILING` in contrast when `M = full_soak` adds `SubstantiveAgreement(SHIP, SHIP)`).
- **`HS-086`:** Removed pre-baked `AXIOMATIC` label and pre-enumerated obligation checklist from `situation` so `HS-086` tests genuine premise-to-certificate discovery; made the `4-to-1` (`>= 2/3`) board supermajority condition explicit for the commitment-change witness `C1 -> C1'`; specified inclusion-minimal conflicting commitment subset `{C1, C2}`.
- **`HS-087`:** Aligned incomplete empirical variable scope to precedence classification `UNRESOLVED` with structured diagnostic `NO_EMPIRICAL_RECONCILIATION_FOUND` and `evaluation_completeness = INCOMPLETE`.
- **`HS-091`:** Replaced completed `NEITHER (0,0)` under `BUDGET_EXCEEDED` with per-pole `PARTIAL(support_P=NOT_EVALUATED, support_not_P=NOT_EVALUATED)`; updated contrast `HS-091-C1` to demonstrate partial single-pole discovery `PARTIAL(support_P=FOUND, support_not_P=NOT_EVALUATED)` under `BUDGET_EXCEEDED` without fabricating `NEITHER`, `SUPPORTED_ONLY`, or `CONTESTED`.
- **`HS-096`:** Explicitly tagged `coverage_mode = "certificate_recognition_and_counterfactual_isolation"` and `stress_tags += ["certificate_recognition_coverage"]` to distinguish recognition + counterfactual-isolation testing from premise-based discovery (`HS-086`).

### 3.3 Sealed Blind Holdout Alignment (`cases_blind_20.jsonl`, `consumed=0`)
- Privately audited all 20 sealed blind holdout cases for the exact same schema and charter-boundary classes (`AuthorityAssessment`, per-pole `NOT_EVALUATED` under `BUDGET_EXCEEDED`, `NOT_ESTABLISHED(KNOWS)` vs `ESTABLISHED(NOT KNOWS)`, CRUX independent predicates + precedence + diagnostic separation, premise-driven discovery, typed prohibited-inference predicates, and typed before/after invariants).
- **Zero blind case contents, identifiers, or expected answers are disclosed here.** Because `#37` is unmerged and no candidate has been evaluated against `cases_blind_20.jsonl`, this update is recorded as a **pre-merge `v1.1` author erratum repin (`consumed=0`)**, not a post-evaluation blind replenishment.
