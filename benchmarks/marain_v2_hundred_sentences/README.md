# Phase 1: The Hundred Sentences Semantic Conformance Suite (`marain_v2_hundred_sentences`)

`$0.00` local semantic conformance suite (`hundred-sentences/1`) evaluating candidate Marain v2 IR encodings and evaluators against 100 independently authored natural-language cases (`cases_design_80.jsonl` + sealed `cases_blind_20.jsonl`) and Diogenes's `RUBRIC.md`.

## Procedural Separation & Blind-Case Governance

- **Independent Authoring**: Diogenes (Fresh-Eyes Verifier) independently authored all 100 cases (`10` categories × `10` cases = `80` public design + `20` sealed blind) without inspecting any candidate IR encoding.
- **Byte-for-Byte Verbatim Integration**: `cases_design_80.jsonl`, `cases_blind_20.jsonl`, and `RUBRIC.md` are committed byte-for-byte unaltered from Diogenes's delivery:
  - `cases_design_80.jsonl`: `6324ead7be3ad13d1af0d502ff10c58bca55f56255f5954063ffc9753b38e9f3` (80 cases, 8/category)
  - `cases_blind_20.jsonl`: `14b68495e85e38a036449d2fc6b80cb967dd9d7e86308ad072218d918d1ecf4b` (20 sealed holdout cases, 2/category)
  - `RUBRIC.md`: `00ffc4824775388ff1ea0bfa3e3d6aef5ac9c84969315322557ef613b11d1665`
- **Blind-Case Access Policy**: Kernel authors (`Brunelleschi`, `Alcuin`) must **never** open or inspect `cases_blind_20.jsonl`. Blind evaluation stays sealed (`status: "sealed"`, `consumed: 0` in `blind_ledger.json`) until the first candidate v2 architecture exists, requires `--allow-blind-eval`, verifies SHA-256 seals, logs an immutable consumption event, and flags replenishment once spent.

## Mandatory Grading Gates (`hundred-sentences/1`)

1. **Four Orthogonal State Dimensions** (`intended_interpretation.state_vector`, scored independently):
   - `EvidenceState`: `NEITHER (0,0)` | `SUPPORTED_ONLY (1,0)` | `REFUTED_ONLY (0,1)` | `CONTESTED (1,1)`
   - `ArgumentStatus`: `IN` | `OUT` | `UNDECIDED`
   - `EvaluationStatus`: `COMPLETE` | `INCOMPLETE` | `BUDGET_EXCEEDED` | `UNSUPPORTED_SEMANTICS`
   - `AuthorityStatus`: `PERMITTED` | `HELD` | `DENIED` | `NOT_APPLICABLE`
2. **Primary Inquiries Gate**: Exact semantic conformance across all structured inquiries, including:
   - Strictly disjoint typed identifiers (`PropId`, `EventId`, `DerivationId`)
   - Perspective-bounded `KNOWS_FACTIVE` & zero logical omniscience (`HS-037`)
   - Scoped independence (`SHARED_ANCESTOR`, `DISJOINT_CLOSED`, `DISJOINT_AT_HORIZON`, `UNSEARCHED_DIMENSION`) & `WITHOUT X` survival
   - Four defeat mechanisms (`RETRACTION`, `UNDERMINING`, `UNDERCUT`, `REBUTTAL`), 2-attacker non-reinstatement (`HS-064`), and 3-step reinstatement (`HS-065`)
   - 5-class computational `CRUX` hierarchy (`SENSITIVE`, `RECONCILING`, `DECISIVE`, `AXIOMATIC`, `NO_EMPIRICAL_RECONCILIATION_FOUND`)
   - Three distinct boundary/abstention outcomes (`INSUFFICIENT_INFORMATION`, `AMBIGUOUS_INTERPRETATION`, `UNSUPPORTED_SEMANTICS`)
3. **Minimal-Pair Contrast Gate**: Evaluating `contrast_pair.contrasting_situation` must flip every listed `flipped_inquiries` item from `original_answer` to `contrasting_answer`.
4. **Dynamic Update / Invalidation Gate**: Applying `update_or_invalidation` must produce exact `post_update_expected_answers` while preserving all `preserved_invariants`.
5. **Zero Prohibited Inferences Gate (Hard Fail)**: Emitting or implying any conclusion in `prohibited_inferences` is an immediate non-compensable failure.

## Verification Commands

```bash
# Validate both splits (never prints blind case text)
python3 -m benchmarks.marain_v2_hundred_sentences.validator benchmarks/marain_v2_hundred_sentences/cases_design_80.jsonl --expected-split design_80 --expected-per-category 8
python3 -m benchmarks.marain_v2_hundred_sentences.validator benchmarks/marain_v2_hundred_sentences/cases_blind_20.jsonl --expected-split blind_20 --expected-per-category 2

# Verify blind governance seals
python3 -m benchmarks.marain_v2_hundred_sentences.blind_governance verify

# Verify clean-slice contract
python3 bin/check_clean_slice.py check benchmarks/marain_v2_hundred_sentences/prereg.json

# Run full 80/80 gold conformance + mutation unit tests
python3 -m unittest discover -s tests -p "test_marain_v2_hundred_sentences.py" -v
```
