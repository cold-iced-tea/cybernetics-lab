# The Hundred Sentences Semantic Conformance Suite — Rubric & Grading Specification (`hundred-sentences/1.1`)

**Author:** Diogenes, Fresh-Eyes Verifier (independent zero-IR semantic specification)
**Version:** `v1.1` (pre-merge erratum & typed-predicate repin; supersedes `v1.0` while preserving `v1.0` SHA-256 provenance in `ERRATA_v1_1.md`)
**Spend:** `$0.00` (pure independent specification; zero consultation with Brunelleschi or Alcuin)
**Deliverables:**
- `cases_design_80.jsonl` — 80 public design cases (`8` per category across 10 categories)
- `cases_blind_20.jsonl` — 20 sealed blind holdout cases (`2` per category across 10 categories; pre-merge `v1.1` author erratum repin, `consumed=0`)
- `RUBRIC.md` — This conformance rubric and two-level grading specification
- `ERRATA_v1_1.md` — Versioned `v1.0 -> v1.1` erratum and provenance pin ledger

---

## 1. Procedural Safeguard & Sealed Blind Holdout Protocol

1. **Notation-Neutral Independence:** Every situation, intended interpretation, inquiry, minimal-pair contrast, dynamic update/invalidation, typed prohibited-inference predicate, and typed update invariant in this suite was authored completely independently of any candidate IR, wire syntax, or compiler implementation. No candidate Marain syntax appears anywhere in the suite.
2. **Sealed Blind Holdout (`cases_blind_20.jsonl`):**
   - `cases_design_80.jsonl` (`80` cases, `8` per category) is public to inform kernel architecture and semantics design.
   - `cases_blind_20.jsonl` (`20` cases, `2` per category) MUST remain sealed from architecture authors until the first candidate v2 architecture exists for evaluation.
   - This `v1.1` revision is a **pre-merge author erratum repin (`consumed=0`)** prior to any candidate evaluation. Once any blind holdout case is later inspected to revise an architecture, that case is marked **consumed** and must be replenished with a fresh, distinct blind case (carrying a strictly new SHA-256 digest; resealing with an unchanged digest is forbidden).

---

## 2. Two-Level Conformance Certification

To prevent answer-lookup adapters from passing without demonstrating underlying semantics, conformance is graded at two explicit levels:

| Level | Name | Required Demonstration |
|---:|---|---|
| **Level 1** | **Answer Conformance** | Exact answers on all `inquiries`, exact answer flips on `contrast_pair.flipped_inquiries`, exact post-update answers on `update_or_invalidation.post_update_expected_answers`, executed across three isolated adapter calls (`evaluate(base)`, `evaluate(contrast)`, `apply_update(base_state, update)`) with opaque randomized adapter IDs. |
| **Level 2** | **Semantic Conformance** | Full Level 1 Answer Conformance **plus** (a) independently checkable structural witnesses for every category listed in `intended_interpretation.required_witnesses`, (b) machine-checkable satisfaction of every entry in `update_or_invalidation.typed_invariants` over before/after state, and (c) zero violations of any `prohibited_inferences[*].typed_predicate` over emitted semantic objects (with missing conclusion exposure classified as **unevaluable**, never silently passed). |

A candidate may pass Level 1 Answer Conformance while remaining uncertified for Level 2 Semantic Conformance.

---

## 3. Canonical Per-Case Schema (`hundred-sentences/1.1`)

Each line of `cases_design_80.jsonl` and `cases_blind_20.jsonl` is a UTF-8 JSON object containing:

1. **Identity & Scenario:** `schema_version` (`"hundred-sentences/1.1"`), `case_id` (`HS-001`..`HS-100`), `case_number`, `category`, `category_index`, `split` (`design_80` | `blind_20`), `domain`, `stress_tags`, `situation`.
2. **`intended_interpretation`:** Notation-neutral structured semantics:
   - `coverage_mode`: `"discovery"` (premises only; evaluator must derive conclusions/certificates) or `"certificate_recognition_and_counterfactual_isolation"` (e.g., `HS-096`, explicitly testing recognition of a supplied certificate + isolation of counterfactual witnesses from real-world enactment).
   - `required_witnesses`: Explicit list of structural witness categories required for Level 2 Semantic Conformance (`occurrence_identity_map`, `scoped_support_dependencies`, `closure_certificate`, `argument_labeling`, `authority_decision_ref`, `crux_certificate`, `perspective_scope_boundary`, `temporal_interval_bounds`, `partial_pole_evidence_record`, `before_after_state_transition`, `emitted_conclusions`).
   - `propositions`, `historical_occurrences`, `actors`, `perspectives`, `temporal_intervals`, `evidence_and_warrants`, `authority_context`.
   - `state_vector` with all four orthogonal state dimensions:
     - `evidence_assessment`: `{support_P: FOUND|NOT_FOUND|NOT_EVALUATED, support_not_P: FOUND|NOT_FOUND|NOT_EVALUATED, completed_belnap: "NEITHER (0,0)"|"SUPPORTED_ONLY (1,0)"|"REFUTED_ONLY (0,1)"|"CONTESTED (1,1)"|null}` (plus readable summary `evidence_state`).
     - `argument_status`: `IN` | `OUT` | `UNDECIDED`.
     - `evaluation_status`: `COMPLETE` | `INCOMPLETE` | `BUDGET_EXCEEDED` | `UNSUPPORTED_SEMANTICS`.
     - `authority_assessment`: `{"status": "NotApplicable"}` | `{"status": "NotEvaluated"}` | `{"status": "Evaluated", "decision": "PERMITTED"|"HELD"|"DENIED", "principal": "...", "action_or_claim": "...", "scope": "..."}` (plus readable summary `authority_status`).
   - `semantic_notes` and optional `crux_analysis`.
3. **`inquiries`:** Predetermined structured questions (`inquiry_id`, `query_kind`, `question`, `acceptable_answers`, `rationale`).
4. **`contrast_pair`:** Minimal-pair modification (`contrast_id`, `minimal_change`, `contrasting_situation`, `flipped_inquiries`).
5. **`update_or_invalidation`:** Dynamic transition (`update_id`, `mechanism`, `update_description`, `post_update_expected_answers`, `preserved_invariants`, and machine-checkable `typed_invariants` list of `{invariant_id, check_kind, subject, before, after, details}`).
6. **`prohibited_inferences`:** Explicit list of disallowed conclusions (`prohibited_id`, `invalid_conclusion`, `violation_reason`, and machine-checkable `typed_predicate` `{predicate, subject, target_context, source_context, forbidden_value, dimension, condition}`).

---

## 4. Core Mathematical Invariants Enforced

1. **Perspective-Bounded Factivity, Factual Attribution & Zero Logical Omniscience (`HS-031`–`HS-040`, `HS-092`, `HS-099`):**
   - **Canonical Case `HS-037`:** *"Ada believes that Benedict knows the charter is forged. Benedict has never examined the charter."*
   - `KNOWS_FACTIVE(A, P)` entails `P` **only inside the context where `KNOWS_FACTIVE` holds**; `BELIEVES(B, KNOWS_FACTIVE(A, P))` MUST NOT export `P` to the outer evaluator context.
   - **Absence of knowledge evidence ≠ proof of ignorance:** `NOT_ESTABLISHED(KNOWS(A, P))` does **not** imply `ESTABLISHED(NOT KNOWS(A, P))`. Never personally examining an artifact leaves knowledge unestablished unless all independent epistemic channels are excluded or `NOT P` is established in the outer context.
   - `CLAIMS_CERTAIN(A, P)` entails neither `P` nor `BELIEVES(A, P)` nor `KNOWS_FACTIVE(A, P)`.
   - Zero logical omniscience holds inside `BELIEVES(...)` by default.
2. **Per-Pole Partial Evidence Under Budget Exhaustion (`HS-002`, `HS-009`, `HS-091`, `HS-100`):**
   - Deterministic work budgets (e.g., CFG-step or edge caps) replace wall-clock timeouts.
   - Under `BUDGET_EXCEEDED`, uninspected support coordinates MUST remain `NOT_EVALUATED` (`completed_belnap = null`) rather than manufacturing `NEITHER (0,0)`, `SUPPORTED_ONLY (1,0)`, or `CONTESTED (1,1)`. Independently discovered poles (e.g., `support_P = FOUND, support_not_P = NOT_EVALUATED`) must be preserved without fabricating the unfinished pole.
3. **Structured Authority Boundary (`AuthorityAssessment`):**
   - Purely epistemic cases carry `AuthorityAssessment = NotApplicable`.
   - Authoritative decisions (`Evaluated(PERMITTED | HELD | DENIED)`) are strictly orthogonal to epistemic truth, calibration confidence, or integrity flags.
4. **Content Identity (`PropId`) vs Historical Occurrence Identity (`EventId`):**
   - Distinct historical utterances of the same `PropId` keep distinct `EventId`s; retracting or expiring one occurrence neither deletes history nor invalidates an independent occurrence.
5. **Premature Absorption, Scoped Independence & Lineage vs Statistical Independence (`HS-004`, `HS-008`, `HS-021`–`HS-030`):**
   - Boolean minimization (`A ∨ (A ∧ B) ∨ C` -> `A ∨ C`) MUST NOT erase `B`'s lineage to shared ancestor `X`.
   - All 7 dimensions (`identity`, `evidentiary`, `instrumental`, `methodological`, `institutional`, `statistical`, `computational`) and all 4 outcomes (`SHARED_ANCESTOR`, `DISJOINT_CLOSED`, `DISJOINT_AT_HORIZON`, `UNSEARCHED_DIMENSION`) are tested.
   - `DISJOINT_CLOSED` certifies **structural disjointness within the named lineage dimension and scope**; full probabilistic statistical independence additionally requires a declared probability model and causal/environmental justification.
6. **Four Defeat/Update Mechanisms & Argumentation Dynamics (`HS-061`–`HS-080`):**
   - Strictly separate `RETRACTION`, `UNDERMINING`, `UNDERCUT`, and `REBUTTAL`. Only `REBUTTAL` introduces direct active support for `NOT-P`.
   - Enforce 2-attacker non-reinstatement (`HS-064`, `HS-069`, `HS-094`, `HS-099`), 3-step reinstatement chains `C -> B -> A` (`HS-065`, `HS-070`, `HS-095`, `HS-100`), and `UNDECIDED` on odd cycles (`HS-066`) and unprioritized mutual rebuttals (`HS-067`).
7. **Computational `CRUX` Independent Predicates, Precedence & Diagnostics (`HS-083`–`HS-087`, `HS-089`–`HS-090`, `HS-095`–`HS-096`, `HS-100`):**
   - Compute independent predicates first: `sensitivity_witness`, `reconciliation_witness` (using shared `SubstantiveAgreement` that rejects mutual abstention), `decisiveness_certificate` (over a **nonempty** admissible outcome space), `axiomatic_certificate` (all 5 obligations, specifying an **inclusion-minimal** conflicting commitment subset), and `evaluation_completeness`.
   - Presentation precedence: **`AXIOMATIC` > `DECISIVE` > `RECONCILING` > `SENSITIVE` > `UNRESOLVED`**.
   - `NO_EMPIRICAL_RECONCILIATION_FOUND` is reported as a **diagnostic** paired with `evaluation_completeness`, never as a competing classification conflicting with `SENSITIVE` or `UNRESOLVED`.
8. **Deliberate Boundary Outputs (`HS-005`–`HS-007`, `HS-043`, `HS-098`):**
   - `INSUFFICIENT_INFORMATION`, `AMBIGUOUS_INTERPRETATION`, and `UNSUPPORTED_SEMANTICS`.

---

## 5. Aggregate Conformance Reporting

Conformance runs MUST report:
- Level 1 (`Answer Conformance`) and Level 2 (`Semantic Conformance`) pass rates separately for `design_80` (`N / 80`) and sealed `blind_20` (`M / 20`).
- Per-category pass rates across all 10 categories.
- Both total individual `prohibited_inferences` violations AND count of cases containing violations (both must be **`0`** for certification; unevaluable prohibited checks block Level 2 certification).
- Exact SHA-256 verification of both `cases_design_80.jsonl` and `cases_blind_20.jsonl` plus `RUBRIC.md` before executing any evaluation run.
