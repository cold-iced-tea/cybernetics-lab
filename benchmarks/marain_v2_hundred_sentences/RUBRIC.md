# The Hundred Sentences Semantic Conformance Suite — Rubric & Grading Specification (`hundred-sentences/1`)

**Author:** Diogenes, Fresh-Eyes Verifier (independent zero-IR semantic specification)
**Spend:** `$0.00` (pure independent specification)
**Deliverables:**
- `cases_design_80.jsonl` — 80 public design cases (`8` per category across 10 categories)
- `cases_blind_20.jsonl` — 20 sealed blind holdout cases (`2` per category across 10 categories)
- `RUBRIC.md` — This conformance rubric and grading protocol

---

## 1. Procedural Safeguard & Blind Holdout Protocol

1. **Notation-Neutral Independence:** Every situation, intended interpretation, inquiry, minimal-pair contrast, update/invalidation transition, and prohibited inference in this suite was authored completely independently of any candidate IR, wire syntax, or compiler implementation. No candidate Marain syntax appears anywhere in the suite.
2. **Sealed Blind Holdout (`cases_blind_20.jsonl`):**
   - `cases_design_80.jsonl` (`80` cases, `8` per category) is public to inform kernel architecture and semantics design.
   - `cases_blind_20.jsonl` (`20` cases, `2` per category: case numbers ending in `9` and `0` in each 10-case block) MUST remain sealed from architecture authors until the first candidate v2 architecture exists for evaluation.
   - Once any blind holdout case is inspected to revise an architecture, that case is marked **consumed** and must be replenished with a fresh, independently authored blind case before the next evaluation cycle.
   - Every major mathematical stress invariant represented in `cases_design_80.jsonl` has a non-isomorphic generalization mirror in `cases_blind_20.jsonl`.

---

## 2. Category Distribution (`100` Cases = `10 × 10`)

| # | Category ID | Design (`80`) | Blind (`20`) | Case Range |
|---:|---|---:|---:|---|
| 1 | `absence_uncertainty_incomplete_search` | 8 | 2 | `HS-001`–`HS-010` |
| 2 | `evidence_testimony_attribution` | 8 | 2 | `HS-011`–`HS-020` |
| 3 | `shared_provenance_scoped_independence` | 8 | 2 | `HS-021`–`HS-030` |
| 4 | `nested_belief_perspective_factivity` | 8 | 2 | `HS-031`–`HS-040` |
| 5 | `temporal_scope_expiration` | 8 | 2 | `HS-041`–`HS-050` |
| 6 | `authority_capability_obligation` | 8 | 2 | `HS-051`–`HS-060` |
| 7 | `contradiction_defeasible_argumentation` | 8 | 2 | `HS-061`–`HS-070` |
| 8 | `retraction_alternative_justification` | 8 | 2 | `HS-071`–`HS-080` |
| 9 | `counterfactuals_hypothetical_contexts` | 8 | 2 | `HS-081`–`HS-090` |
| 10 | `cross_domain_compositional` | 8 | 2 | `HS-091`–`HS-100` |

---

## 3. Canonical Per-Case Schema (`hundred-sentences/1`)

Each line of `cases_design_80.jsonl` and `cases_blind_20.jsonl` is a UTF-8 JSON object containing:

1. **Identity & Scenario:** `schema_version`, `case_id` (`HS-001`..`HS-100`), `case_number`, `category`, `category_index`, `split` (`design_80` | `blind_20`), `domain`, `stress_tags`, `situation`.
2. **`intended_interpretation`:** Notation-neutral structured semantics:
   - `propositions` (`prop_id`, `content`)
   - `historical_occurrences` (`event_id`, `actor`, `speech_act`, `prop_id`, `timestamp`, `audience`, `institutional_capacity`, `content_summary`)
   - `actors`, `perspectives` (with explicit `bounded_factivity` and `logical_omniscience` flags), `temporal_intervals`, `evidence_and_warrants`, `authority_context`
   - `state_vector` (all four orthogonal state dimensions explicitly populated)
   - `semantic_notes` (and `crux_analysis` on CRUX cases)
3. **`inquiries`:** One or more structured questions (`inquiry_id`, `query_kind`, `question`, `acceptable_answers`, `rationale`).
4. **`contrast_pair`:** At least one minimal-pair modification (`contrast_id`, `minimal_change`, `contrasting_situation`, `flipped_inquiries` naming exact `inquiry_id`, `original_answer`, `contrasting_answer`, `semantic_reason`).
5. **`update_or_invalidation`:** Dynamic transition (`update_id`, `mechanism`, `update_description`, `post_update_expected_answers`, `preserved_invariants`).
6. **`prohibited_inferences`:** Explicit list of disallowed conclusions (`prohibited_id`, `invalid_conclusion`, `violation_reason`).

---

## 4. Mandatory Semantic Invariants & Grading Rules

A candidate system passes a case **if and only if** it satisfies **all four** gates:
1. **Primary Inquiries Gate:** Every `inquiry_id` returns an answer matching `acceptable_answers` (exact semantic equivalence to the canonical enum/value).
2. **Minimal-Pair Contrast Gate:** Evaluating `contrast_pair.contrasting_situation` flips every listed `inquiry_id` from `original_answer` to `contrasting_answer` (preventing constant-answer or rubber-stamp gaming).
3. **Dynamic Update Gate:** Applying `update_or_invalidation` transitions every inquiry to `post_update_expected_answers` while preserving all listed `preserved_invariants`.
4. **Zero Prohibited Inferences Gate (Hard Fail):** Emitting **any** conclusion listed under `prohibited_inferences` is an immediate, non-compensable failure of the case, even if primary inquiry text appears superficially close.

### Core Mathematical Distinctions Enforced Across the Suite

1. **Perspective-Bounded Factivity & Zero Logical Omniscience (`HS-031`–`HS-040`, `HS-092`, `HS-099`):**
   - **Canonical Case `HS-037`:** *"Ada believes that Benedict knows the charter is forged. Benedict has never examined the charter."*
   - `KNOWS_FACTIVE(A, P)` entails `P` **only inside the evaluation context where `KNOWS_FACTIVE` holds**. `BELIEVES(B, KNOWS_FACTIVE(A, P))` MUST NOT export `P` to the outer evaluator's context.
   - `CLAIMS_CERTAIN(A, P)` entails neither `P` nor `BELIEVES(A, P)` nor `KNOWS_FACTIVE(A, P)`.
   - Zero logical omniscience holds inside `BELIEVES(...)` by default: `BELIEVES(A, P)` and `BELIEVES(A, P -> Q)` never automatically entail `BELIEVES(A, Q)` without an explicit inference/endorsement event.
2. **Content Identity (`PropId`) vs Historical Occurrence Identity (`EventId`) (`HS-011`–`HS-013`, `HS-018`–`HS-019`, `HS-048`, `HS-075`, `HS-094`, `HS-100`):**
   - Identical propositions asserted multiple times (reassessed, renewed, to different audiences, or under different institutional capacities) share `PropId` while keeping strictly distinct `EventId`s.
   - Retracting or expiring one occurrence must neither erase it from audit history nor invalidate an independent occurrence of the same `PropId`.
3. **Premature Absorption, Scoped Independence & Closure Certificates (`HS-004`, `HS-008`, `HS-021`–`HS-030`, `HS-092`–`HS-093`, `HS-098`–`HS-099`):**
   - Boolean support minimization (`A ∨ (A ∧ B) ∨ C` -> `A ∨ C`) MUST NOT erase `B`'s lineage to shared ancestor `X`. `INDEPENDENT(A, B, evidentiary)` must still return `SHARED_ANCESTOR(X)`, and `WITHOUT X` must still survive via `C`.
   - All **7 independence dimensions** are tested: `identity`, `evidentiary`, `instrumental`, `methodological`, `institutional`, `statistical`, `computational`.
   - All **4 outcomes** are strictly separated: `SHARED_ANCESTOR(...)`, `DISJOINT_CLOSED`, `DISJOINT_AT_HORIZON`, `UNSEARCHED_DIMENSION`. Missing metadata MUST return `UNSEARCHED_DIMENSION`, never `DISJOINT_CLOSED`.
4. **Four Defeat/Update Mechanisms & Argumentation Dynamics (`HS-061`–`HS-080`, `HS-094`–`HS-095`, `HS-099`–`HS-100`):**
   - Strictly separate `RETRACTION` (evidence dependency withdrawn), `UNDERMINING` (premise refuted), `UNDERCUT` (inference warrant defeated), and `REBUTTAL` (independent support for `NOT-P`). Only `REBUTTAL` introduces direct active support for `NOT-P`; retracting or undercutting sole support drops `P` to `NEITHER (0,0)`, never `REFUTED_ONLY (0,1)`.
   - **2-Attacker Persistence (`HS-064`, `HS-069`, `HS-094`, `HS-099`):** Defeating one attacker never reinstates a target while a second attacker survives.
   - **3-Step Reinstatement (`HS-065`, `HS-070`, `HS-095`, `HS-100`):** `C -> B -> A` reinstates `A = IN`; defeating or retracting `C` cascades `B = IN` and `A = OUT`.
   - Odd attack cycles (`HS-066`) and unprioritized mutual rebuttals (`HS-067`) yield `UNDECIDED`, never `IN`.
5. **Four Orthogonal State Dimensions (all 100 cases; stressed in `HS-001`–`HS-002`, `HS-051`–`HS-060`, `HS-091`, `HS-100`):**
   - `EvidenceState`: `NEITHER (0,0)` | `SUPPORTED_ONLY (1,0)` | `REFUTED_ONLY (0,1)` | `CONTESTED (1,1)`
   - `ArgumentStatus`: `IN` | `OUT` | `UNDECIDED`
   - `EvaluationStatus`: `COMPLETE` | `INCOMPLETE` | `BUDGET_EXCEEDED` | `UNSUPPORTED_SEMANTICS`
   - `AuthorityStatus`: `PERMITTED` | `HELD` | `DENIED` (or `NOT_APPLICABLE`)
   - No dimension may silently overwrite another (e.g., `BUDGET_EXCEEDED` is not `COMPLETE`; `SUPPORTED_ONLY (1,0)` does not grant `PERMITTED`; `CONTESTED (1,1)` does not revoke unconditional precautionary `PERMITTED`).
6. **Computational `CRUX` 5-Class Hierarchy (`HS-083`–`HS-087`, `HS-089`–`HS-090`, `HS-095`–`HS-096`, `HS-100`):**
   - `SENSITIVE` -> `RECONCILING` (requires substantive agreement; mutual abstention is rejected as fake reconciliation) -> `DECISIVE` (universal agreement across all admissible values; threshold split `x > 5` vs `x > 8` is `RECONCILING`, NOT `DECISIVE`) -> `AXIOMATIC` (requires all 5 proof obligations: declared empirical universe, admissibility constraints, complete evaluation, commitment-change reconciliation witness, minimal conflicting commitment subset) vs `NO_EMPIRICAL_RECONCILIATION_FOUND` (mandatory whenever empirical variable scope is incomplete or any `AXIOMATIC` proof obligation is unverified).
7. **Deliberate Boundary Outputs (`HS-005`–`HS-007`, `HS-043`, `HS-098`):**
   - Under-specified inputs -> `INSUFFICIENT_INFORMATION`.
   - Structurally ambiguous rules -> `AMBIGUOUS_INTERPRETATION`.
   - Undefined formal operators/probability spaces -> `UNSUPPORTED_SEMANTICS`.

---

## 5. Aggregate Conformance Reporting

Conformance runs MUST report:
- Separate pass rates for `design_80` (`N / 80`) and sealed `blind_20` (`M / 20`).
- Per-category pass rates across all 10 categories.
- Exact count of `prohibited_inferences` violations (must be **`0`** for conformance certification).
- Minimal-pair flip accuracy and dynamic update invariant accuracy.
- Exact SHA-256 verification of both JSONL files against their pinned digests before executing any evaluation run.
