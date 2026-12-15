# Phase 1: The Hundred Sentences Semantic Conformance Suite (`marain_v2_hundred_sentences`)

`$0.00` local semantic conformance infrastructure for evaluating candidate Marain v2 IR encodings and evaluators against 100 independently authored natural-language cases (`cases_design_80.jsonl` + `cases_blind_20.jsonl`).

## Procedural Separation & Blind-Case Governance

- **Independent Authoring**: Diogenes (Fresh-Eyes Verifier) authors the 100 natural-language cases (`80` design + `20` blind) without inspecting any candidate IR encoding.
- **Blind-Case Access Policy**: Kernel authors (`Brunelleschi`, `Alcuin`) must **never** open or inspect `cases_blind_20.jsonl`.
- **Cryptographic Seals**: Both splits are sealed by exact SHA-256 in `blind_ledger.json` and `prereg.json`, with canonical JSON row hashes pinned in `slice_manifest.json`.
- **Explicit Blind Evaluation Gate**: `harness.evaluate_split(..., split="blind_20")` refuses to run unless `allow_blind_eval=True` (CLI `--allow-blind-eval`) is explicitly passed, verifies the SHA-256 seal, blocks restricted kernel-author roles, logs an immutable consumption event to `blind_ledger.json`, and flags `replenishment_required: true` once an epoch's blind budget is spent.

## Semantic Dimensions Enforced

1. **Four Orthogonal Axes** (never collapsed):
   - `EvidenceState`: `UNEXAMINED`, `SUPPORTED`, `CONTRADICTED`, `CONFLICTING`, `ABSENT`, `STALE`
   - `ArgumentStatus`: `UNARGUED`, `DEFENDED`, `CHALLENGED`, `DEFEATED`, `REINSTATED`, `DEADLOCKED`
   - `EvaluationStatus`: `TRUE`, `FALSE`, `UNDETERMINED`, `SUSPENDED`, `OVERRIDDEN`, `INVALIDATED`
   - `AuthorityStatus`: `UNATTESTED`, `INFORMAL`, `DELEGATED`, `AUTHORITATIVE`, `REVOKED`, `UNAUTHORIZED`
2. **`DEPENDENCE` Closure Certificates**: Exact acyclic transitive closure over `transitive_propositions`, `transitive_events`, and `transitive_derivations` for every derivation.
3. **5-Class `CRUX` Taxonomy**: `EMPIRICAL_CRUX`, `NORMATIVE_CRUX`, `DEFINITIONAL_CRUX`, `INFERENTIAL_CRUX`, `AUTHORITY_CRUX`.
4. **Strict Typed Identifiers**: Disjoint registries and prefix patterns for `PropId` (`prop:*`), `EventId` (`evt:*`), `DerivationId` (`drv:*`), and `AgentId` (`agt:*`).
5. **Perspective-Bounded `KNOWS_FACTIVE`**: Indexed strictly by `(AgentId, PropId)` with factive truth enforcement (`holds=True` requires `EvaluationStatus == TRUE`) and zero cross-agent leakage.
6. **Three Distinct Abstention Outcomes**: `INSUFFICIENT_INFORMATION`, `AMBIGUOUS_INTERPRETATION`, `UNSUPPORTED_SEMANTICS` (never collapsed into each other or into `TRUE`/`FALSE`).
7. **Minimal-Pair Contrasts, Invalidation Updates, and Prohibited Inferences**:
   - Minimal pairs fail if an adapter collapses paired cases to identical semantic outputs.
   - Invalidation updates verify exact `DEPENDENCE`-closure propagation and preservation of independent derivations.
   - Prohibited inferences trigger an immediate hard fail when emitted or implied.

## Ingesting Diogenes's 100 Cases

Once Diogenes delivers `cases_design_80.jsonl` and `cases_blind_20.jsonl` along with their SHA-256 digests:

```bash
python3 -m benchmarks.marain_v2_hundred_sentences.ingest_diogenes \
  --design <PATH_TO_CASES_DESIGN_80_JSONL> \
  --design-sha256 <DIOGENES_DESIGN_SHA256> \
  --blind <PATH_TO_CASES_BLIND_20_JSONL> \
  --blind-sha256 <DIOGENES_BLIND_SHA256>
```

After committing the sealed files, verify the clean-slice contract without `--allow-uncommitted`:

```bash
python3 bin/check_clean_slice.py check benchmarks/marain_v2_hundred_sentences/prereg.json
```

## Running Unit Tests

```bash
python3 -m unittest discover -s tests -p "test_marain_v2_hundred_sentences.py" -v
```
