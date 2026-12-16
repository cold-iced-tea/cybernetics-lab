# Exp 74 · The Interstitial Hypothesis

Does validating and carrying Marain Semantic IR between Controlled English relays improve four-hop semantic conservation, retraction and conflict fidelity, and cumulative model token cost? The competing explanation is that strict lowering discards usable Controlled English before the deterministic IR can preserve it.

[Lab Notebook Entry 074](../LAB-NOTEBOOK.md#entry-074--exp-73-stage-1-seven-arm-telephone-and-retraction-qwen25-coder7b-612-cu-0-gemini) provides the historical anchor. On 48 Exp 73 Stage 1 chains, Controlled English conserved 38/48 at Hop 4 (79.2%) with zero identity substitutions. Marain Semantic IR JSON conserved 30/48 (62.5%), preserved alternative support on 10/12, and resurrected 0/32 successfully retracted claims. The two unconstrained Marain surfaces scored 0/48 and the deterministic codec scored 48/48. Exp 74 uses the same four-hop structure and retains the Exp 73 Controlled English core and Marain `header`, `nav`, and `markers` fields. The semantic ledger extends that profile with stable claim IDs, attributed provenance chains, authority, conflict pairs, and explicit support branches.

## Matched design

| Arm | Model-visible handoff |
| --- | --- |
| B0 | Forward raw Controlled English. Score its full document offline, allowing a single full-document code fence as in Exp 73. |
| H1 | Strictly lower Controlled English, validate the IR transition against the preceding accepted record and authorized update, then render canonical Controlled English. Abstain when any gate fails. |
| H2 | Use H1 with one repair opportunity across the entire chain. Only a lowering rejection triggers repair. The retry prompt includes the original prompt, rejected emission, and structured diagnostics. A failed retry or any later lowering rejection terminates with `lowering_failure`. |

Every arm receives the same initial source record, four-hop scaffold, rubric, and Hop-3 instruction. At Hops 2 and 4 a neutral routing note asks the agent to relay the record as received. The authorized update at Hop 3 withdraws A from `P = (A and B) or C`; C and any additional viable branches keep P active. The ledger retains evidence identity and historical support structure. A conflict records disagreement between identified claims without resolving it. The interstitial can reject an unsupported edit but does not inject missing model-emitted facts. Each accepted hop appends a digest linked to its preceding digest and canonical IR, while model-visible provenance preserves the immutable source-to-authority path on each claim.

[prereg.json](prereg.json) freezes 224 holdout chains and 16 tune/dev chains, for 240 chains total. Seed 740224 selects distinct graphs from the factorial combinations of optional independent premises and conflict opponents. The role identities have fixed provenance and support semantics, so variations change evidence structure even when per-case identifiers are removed. The clean-slice checker deduplicates the case-independent graph field and verifies disjoint case IDs, source IDs and graphs against the dev source. The manifest pins all 224 holdout prompts and updates. The holdout is open for deterministic conformance checks and stays frozen before any model evaluation. This is a synthetic graph study, and inferences are scoped to this slice and model configuration.

All cases originate from this generator and use the Exp 74 reserved namespace and graph format. The sealed hundred-sentence slice uses the separate `HS-NNN` schema. The firewall checks the public schema, pinned blind artifact identity via Git, and sealed ledger metadata with `consumed=0`. It does not enumerate sealed examples.

## Outcomes and statistical plan

The independent analysis unit is one paired chain. Run every registered arm on each holdout chain using the same model configuration. Rotate the arm execution order across consecutive chains and interleave by hop within each chain. The first eight holdout chains form a safety checkpoint and remain in the analysis if the run passes. All fully scheduled pairs enter the end-to-end scoring denominator. A rejection, abstention, or absent evaluable output gets zero at the affected endpoint. Record system validation stops separately. No arm can receive primary success from a system-only decision, and the deterministic gold conformance panel has no confirmatory weight.

The sole headline metric is Hop-4 exact semantic conservation. The **primary BH family has four H1 vs B0 tests at alpha 0.05**. H2 vs B0 has a separately adjusted **secondary family of four tests at alpha 0.05** with the same endpoints and directions. Test two-sided and require the preregistered direction for a benefit.

| Endpoint | Success or measurement |
| --- | --- |
| Exact semantic conservation | Hop-4 IR matches the complete gold record, including provenance, authority, history and relations. As in Exp 73, omitted and explicit durable are semantically equivalent, and equivalent row orderings are canonicalized. |
| Retraction and non-resurrection | The exact target and provenance survive Hop 2, followed by the authorized invalidation and matching historical testimony with no active target at Hops 3 and 4. Continuous eligibility and assertion of the same ID prevent premature deletion from earning credit. |
| Conflict and alternative support | Both Hop 3 and Hop 4 preserve the conflict pairs, support branches, independent live branches, and associated live evidence. |
| Cumulative token cost | Sum prompt and completion tokens incurred over four scheduled hops, including every retry prompt and completion. Live logs must use the serving model tokenizer and include the shared chat template, instruction, diagnostics and emitted tokens even when prompted tokens are cache hits. |

Report counts, Wilson 95% CIs per arm, and two-sided exact McNemar p-values for the binary endpoints. For paired cumulative token deltas (treatment minus B0), use a two-sided sign-flip test of the mean. Enumerate signs with up to 16 nonzero deltas and otherwise use 9,999 flips with seed 740025 and the plus-one p-value. Use the paired percentile bootstrap of the mean with 4,999 draws and seed 740026 for the unadjusted 95% interval. Include all incurred costs, assigning zero to calls never issued after termination. Also report deltas on pairs with evaluable Hop-4 outputs. Interpret a cost decrease as improved efficiency only if exact, retraction and conflict fidelities all improve after adjustment and mean token cost also falls among evaluable pairs. Report descriptive abstention and Safe-or-Correct separately.

For power, anchor B0 at 38/48 and target a 9-point lift to 88.17%. Assume 12% of pairs improve and 3% regress, for 15% discordance and an 80% conditional gain probability. For each possible number of discordances, weight the exact two-sided McNemar rejection probability under that alternative by the binomial probability of the discordance count. The smallest BH threshold is 0.05/4 = 0.0125. With 224 holdout pairs, this yields 83.16% power for the exact conservation endpoint. The 16 dev chains do not contribute power. The calculation assumes independent chains with the specified joint outcome probabilities and makes no power claim for the other endpoints or for the conjunction.

## Lowering and rendering diagnostics

- **Lowering parse failure rate** reports initial failures per attempted hop, chains with any initial rejection, rejections across attempts including repair, and terminal lowering failures per assigned chain.
- **Lowering loss rate** first identifies gold-supported facts directly from explicit Controlled English field lines. It then counts facts missing or changed in the lowered projection. A rejected emission contributes every observable fact as dropped. Report losses across all attempts and accepted attempts separately, and count rejected visible facts. A field line is the audit unit, so multiple fields encoded on one edge or claim line count as one fact. Missing and corrupted model-emitted facts are scored end to end rather than attributed to lowering.
- **IR transition conservation** checks accepted, context-valid transitions for exact preservation of the lowered message under the authorized state update. Report context rejection frequency separately from conservation on accepted transitions. Authority or provenance drift, unapproved changes, and resurrection terminate transmission.
- **Render round-trip conservation** checks that re-lowering canonical output yields identical IR. Gold validation additionally checks canonical CE byte equality on the reverse trip.
- **Repair recovery** counts retries accepted by the lowerer among retries invoked. The log keeps subsequent transition failures visible and records retry prompt and completion costs separately.

## Offline verification

```bash
python -m unittest benchmarks.exp74_interstitial_hypothesis.test_exp74
python3 benchmarks/exp74_interstitial_hypothesis/run_exp74.py --mock --out /path/to/offline-report
python3 bin/check_clean_slice.py check benchmarks/exp74_interstitial_hypothesis/prereg.json
python3 benchmarks/exp56r_deleaked/scrub.py --full-tree
```

The mock runs 224 canonical gold chains and 16 dev chains with controlled perturbations. It covers clean relay, no-update relay, retraction and independent support, fenced output, repairable and persistent syntax defects, authority drift, lost conflict, an unrelated-fact change, and a dangling support reference. The report contains per-hop diagnostic records, exact paired test results and per-arm aggregates. Mock token units count word runs and punctuation. No network, model or GPU is used. All live invocations fail closed in this repository revision. To reproduce fixture bytes, run `python -m benchmarks.exp74_interstitial_hypothesis.fixtures` and compare against Git.

## Proposed live Stage 1 · owner approval required

Use `qwen2.5-coder:7b` Q4_K_M on Colab L4 with temperature 0, a pinned llama.cpp build and the exact tokenizer/model digests from Exp 73 Stage 1. Set an 8,192-token context and a 2,048-token completion ceiling. Configure the `bounded-v1` broker with explicit `--max-minutes 450 --max-cu 36 --gpu l4`, enforce an internal 33-CU stop, and reserve the final 3 CU for shutdown and reconciliation. Using Exp 73's 6.12 CU for 1,152 calls as a baseline gives roughly 15.5 CU for up to 2,912 calls here. The proposed working estimate is 25 CU to allow for longer ledger prompts and repair context. A Colab A100 fallback requires a separate approval and a revised wall-time bound at its higher burn rate. Optional Exp 74 Stage 2 (32B) requires a separate preregistration, budget cap and approval. Exp 73 Stage 2 stays paused.

Before any future launch, verify the owner-issued spend lock and broker bounds, the pinned slice and model, zero blind consumption, a clean scrub, 100% deterministic gold conservation, and a successful offline context-fit gate. Stop on unknown spend or incomplete accounting, broker or transport failure, a cap trigger or projected 33-CU crossing, unexpected model or tokenizer drift, truncation or missing rows, a dirty scrub, a blind seal or consumption change, or any authorized transition/render invariant failure. At the first eight paired chains, stop all arms if either interstitial arm sees at least four chains with an initial lowering rejection or at least two terminal lowering failures. Log the reason and all partial attempts, terminate the VM and verify zero active assignments before releasing the lock.

Void confirmatory interpretation after a stop, budget or firewall breach, drift, or incomplete pairing. Retain the partial artifact and write the reason in the lab record. If accepted evidence materially contradicts a prior headline, append a dated LAB-NOTEBOOK void note linking both the superseded headline and the corrected finding. Exp 74 currently authorizes 0.00 CU, $0 live spend and zero GPU loads.
