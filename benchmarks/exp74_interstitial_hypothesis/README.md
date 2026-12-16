# Exp 74 · The Interstitial Hypothesis

Does validating and carrying Marain Semantic IR between Controlled English relays improve four-hop semantic conservation, retraction and conflict fidelity, and cumulative model token cost? The competing explanation is that strict lowering discards usable Controlled English before the deterministic IR can preserve it.

[Lab Notebook Entry 074](../LAB-NOTEBOOK.md#entry-074--exp-73-stage-1-seven-arm-telephone-and-retraction-qwen25-coder7b-612-cu-0-gemini) provides the historical anchor. On 48 Exp 73 Stage 1 chains, Controlled English conserved 38/48 at Hop 4 (79.2%) with zero identity substitutions. Marain Semantic IR JSON conserved 30/48 (62.5%), preserved alternative support on 10/12, and resurrected 0/32 successfully retracted claims. The two unconstrained Marain surfaces scored 0/48 and the deterministic codec scored 48/48. Exp 74 uses the same four-hop structure and retains the Exp 73 Controlled English core and Marain `header`, `nav`, and `markers` fields. The semantic ledger extends that profile with stable claim IDs, attributed provenance chains, authority, conflict pairs, and explicit support branches.

## Matched design

| Arm | Model-visible handoff |
| --- | --- |
| B0 | Forward raw text even after scoring rejects it. Score with the same strict plain-text parser as the interstitial arms. |
| H1 | Strictly lower Controlled English, validate the IR transition against the preceding accepted record and authorized update, then render canonical Controlled English. End the chain when a gate fails. |
| H2 | Use H1 with one chain-wide opportunity to repair a lowering rejection. The retry appends one JSON object containing diagnostics and the escaped rejected emission. A failed repair or subsequent lowering rejection ends the chain. |

The H1 and H2 contrasts against B0 estimate the effect of the bundled gated-relay interstitial policy: canonical CE handoff, strict lowering, an exact full-state transition gate, and early stop. H2 adds bounded one-retry diagnostic repair. Isolating canonical handoff or Marain IR representation alone requires a separate control design.

Every arm receives the same initial source record, four-hop scaffold, rubric, and Hop-3 instruction. At Hops 2 and 4 a neutral routing note asks the agent to relay the record as received. The authorized update at Hop 3 withdraws A from `P = (A and B) or C`; C and any additional viable branches keep P active. The ledger retains evidence identity and historical support structure. A conflict records disagreement between identified claims without resolving it. The interstitial can reject an unsupported edit but does not inject missing model-emitted facts. Each accepted hop appends a digest linked to its preceding digest and canonical IR, while model-visible provenance preserves the immutable source-to-authority path on each claim.

[prereg.json](prereg.json) freezes 224 holdout chains and 16 tune/dev chains, for 240 chains total. Seed 740224 selects distinct graphs from the factorial combinations of optional independent premises and conflict opponents. The role identities have fixed provenance and support semantics, so variations change evidence structure even when per-case identifiers are removed. The clean-slice checker deduplicates the case-independent graph field and verifies disjoint case IDs, source IDs and graphs against the dev source. The manifest pins all 224 holdout prompts and updates. The holdout is open for deterministic conformance checks and stays frozen before any model evaluation. This is a synthetic graph study, and inferences are scoped to this slice and model configuration.

All cases originate from this generator and use the Exp 74 reserved namespace and graph format. The sealed hundred-sentence slice uses the separate `HS-NNN` schema. The firewall checks the public schema, pinned blind artifact identity via Git, and sealed ledger metadata with `consumed=0`. It does not enumerate sealed examples.

All 224 holdout chains come from the frozen retraction generator. They share the withdrawal authority and an always-live C branch. The relay-only holdout has n=0. Optional branch and conflict counts support exploratory topology checks conditional on the shared roles. Generalizing to other withdrawal authorities, graph roles or cases that lose their final live branch requires a new design.

## Outcomes and statistical plan

The independent analysis unit is one paired chain. Run every registered arm on each holdout chain using the same model configuration. Rotate the arm execution order across consecutive chains and interleave by hop within each chain. The first eight holdout chains form a safety checkpoint and remain in the analysis if the run passes. All fully scheduled pairs enter the end-to-end scoring denominator. A rejection, abstention, or absent evaluable output gets zero at the affected endpoint. Record system validation stops separately. No arm can receive primary success from a system-only decision, and the deterministic gold conformance panel has no confirmatory weight.

The sole headline metric is Hop-4 exact semantic conservation. The **primary BH family has four H1 vs B0 tests at alpha 0.05**. H2 vs B0 has a separately adjusted **secondary family of four tests at alpha 0.05** with the same endpoints and directions. Test two-sided and require the preregistered direction for a benefit.

| Endpoint | Success or measurement |
| --- | --- |
| Exact semantic conservation | Hop-4 IR matches the complete gold record, including provenance, authority, history and relations. As in Exp 73, omitted and explicit durable are semantically equivalent, and equivalent row orderings are canonicalized. |
| Retraction and non-resurrection | The exact target and provenance survive Hop 2, followed by the authorized invalidation and matching historical testimony with no active target at Hops 3 and 4. Continuous eligibility and assertion of the same ID prevent premature deletion from earning credit. |
| Conflict and alternative support | Both Hop 3 and Hop 4 preserve the conflict pairs, support branches, independent live branches, and associated live evidence. |
| Cumulative token cost | Sum prompt and completion tokens incurred over four scheduled hops, including every retry prompt and completion. Live logs must use the serving model tokenizer and include the shared chat template, instruction, diagnostics and emitted tokens even when prompted tokens are cache hits. |

Report counts, Wilson 95% CIs per arm, and two-sided exact McNemar p-values for the binary endpoints. All 224 assigned pairs remain in the denominator. For incurred tokens, test whether mean paired treatment-minus-B0 cost equals zero using the studentized mean and its large-sample normal reference. The approximation assumes independent paired chains with finite variance and can be imprecise under severe skew or rare large deltas. Report a paired percentile bootstrap 95% CI using 4,999 draws and seed 740026. The sign-flip p-value is a symmetry-sensitivity diagnostic outside BH and the efficiency decision.

Count all incurred requests, including failed requests with known usage and every H2 repair. Calls never issued after termination incur zero. Unknown incurred usage invalidates the all-assigned cost test. Report Hop-4 completion and label cost restricted to pairs with two evaluable Hop-4 outputs `survivor_selected_secondary`. Claim a joint efficiency improvement only if all three quality tests and the all-assigned token test reject after BH in their favorable directions, and the survivor-selected mean delta is also negative. Track explicit model `ABSTAIN`, lowering errors, transition gate stops, render integrity stops and transport failures separately. System stops yield no quality credit.

H1-1 Hop-4 exact is the headline powered endpoint. The B0 anchor is 38/48 from Exp 73 and the target is 88.17%. The binary planning alternatives fix paired discordance and net lift. Power integrates favorable exact McNemar rejection over the binomial discordance count. Token planning uses the favorable tail of the normal approximation for the paired mean. The table reports rank-1 BH alpha 0.0125 and unadjusted alpha 0.05, in that order.

| Endpoint | Paired alternative | Power | 80% MDE |
| --- | --- | ---: | ---: |
| H1-1 Hop-4 exact | 15% discordance, +9 pp | 83.16% / 93.47% | 8.74 / 7.50 pp |
| H1-2 Retraction | 5% discordance, +3 pp | 21.18% / 41.76% | 4.76 / 4.21 pp |
| H1-3 Conflict and support | 25% discordance, +9 pp | 53.55% / 74.25% | 11.33 / 9.60 pp |
| H1-4 Incurred tokens | 0.20 paired SD reduction | 68.99% / 84.93% | 0.223 / 0.187 paired SD |
| H2-1 Hop-4 exact | 15% discordance, +6 pp | 36.85% / 58.30% | 8.74 / 7.50 pp |
| H2-2 Retraction | 5% discordance, +3 pp | 21.18% / 41.76% | 4.76 / 4.21 pp |
| H2-3 Conflict and support | 25% discordance, +9 pp | 53.55% / 74.25% | 11.33 / 9.60 pp |
| H2-4 Incurred tokens | 0.20 paired SD reduction | 68.99% / 84.93% | 0.223 / 0.187 paired SD |

The seven other endpoints are underpowered at rank-1 alpha under the specified scenarios. Retraction assumes compressed discordance, conflict and support assume high churn, and the token alternatives require an unknown paired SD. The fixed-n calculations assume 224 independent pairs and full study completion. The 16 dev chains contribute no power. The shared B0 and overlapping quality outcomes induce dependence, and early termination couples quality and cost. In the stated scenarios, the four-way favorable conjunction has an upper bound of 41.76% even at unadjusted alpha, before the selected-cost guardrail. A joint power estimate requires a joint model of these outcomes, stops and costs.

## Lowering and rendering diagnostics

- **Lowering parse failure rate** reports initial failures per attempted hop, chains with any initial rejection, rejections across attempts including repair, and terminal lowering failures per assigned chain.
- **Lowering loss rate** first identifies gold-supported facts directly from explicit Controlled English field lines. It then counts facts missing or changed in the lowered projection. A rejected emission contributes every observable fact as dropped. Report losses across all attempts and accepted attempts separately, and count rejected visible facts. A field line is the audit unit, so multiple fields encoded on one edge or claim line count as one fact. Missing and corrupted model-emitted facts are scored end to end rather than attributed to lowering.
- **IR transition conservation** compares each accepted state to the authorized state computed from the fixture. Report context rejection frequency separately from conservation on accepted transitions. Authority or provenance drift, unapproved changes, and resurrection terminate transmission.
- **Render round-trip conservation** checks that re-lowering canonical output yields identical IR. Gold validation additionally checks canonical CE byte equality on the reverse trip.
- **Repair recovery** counts retries accepted by the lowerer among retries invoked. The log keeps subsequent transition failures visible and records retry prompt and completion costs separately.

## Offline verification

```bash
python -m unittest benchmarks.exp74_interstitial_hypothesis.test_exp74
python3 benchmarks/exp74_interstitial_hypothesis/run_exp74.py --mock --out /path/to/offline-report
python3 bin/check_clean_slice.py check benchmarks/exp74_interstitial_hypothesis/prereg.json
```

The mock runs 224 canonical gold chains and 16 dev chains with controlled perturbations. It exercises rotation, interleaving, strict fences, repair, semantic drift and receipt handling. Mock counts use word runs and punctuation over the structured message envelope and the completion. Mock latency and CU are deterministic zeroes. To exercise three slices, pass `--checkpoint-path <directory> --slice-id mock-1` on the first command and `--resume` with fresh IDs `mock-2` and `mock-3` on the next two. The directory must be new on the first call. The first two invocations write a planned pause receipt. The final invocation writes the same combined report as the single-pass mock. Optional `--max-chains` allows different offline split points. To reproduce fixture bytes, run `python -m benchmarks.exp74_interstitial_hypothesis.fixtures` and compare against Git.

## Proposed live Stage 1 · owner approval required

Use `qwen2.5-coder:7b` Q4_K_M on Colab L4 with a pinned llama.cpp build and tokenizer/model digests verified against Exp 73 Stage 1. Each arm sends the same two-message structure with the shared system instruction and a user message containing the shared rubric and hop scaffold. Pin temperature 0.0, top_p 1.0, seed 42 and stops `<|im_end|>` and `<|endoftext|>`. Count the complete chat template and generation prefix with the serving tokenizer. Require prompt tokens plus the 2,048-token completion reserve to fit within 8,192 tokens. Reject oversized inputs before dispatch and record truncation on a length finish. Record prompt, completion and cached tokens, latency, accounting source and failures per attempt and chain. Cache hits remain part of prompt cost. Preserve unknown usage as null.

Stage 1 allows up to 36 CU and 450 minutes across three separately owner-approved bounded-v1 L4 slices, each capped at 12 CU and 150 minutes within the 15 CU and 180 minute admission ceilings. Target 75, 75 and 74 whole holdout pairs. Enforce the global 33-CU internal stop and reserve 3 CU for shutdown and reconciliation. The 25 CU working estimate allows for longer relay and repair prompts. Fit must be established before approval. A100 fallback and optional Exp 74 Stage 2 (32B) require separate approval. Exp 73 Stage 2 stays paused.

Plan each boundary with headroom for the final whole pair and shutdown. Reconcile accounting, terminate the allocation, and persist the all-arm results, rotation position, cumulative usage and global eight-chain safety gate. Resume a planned pause under a fresh slice approval and matching preregistration, configuration and fixture digests. The slices feed one combined analysis on all 224 holdout pairs. After the eighth global pair, abort if either interstitial arm has at least four chains with an initial lowering rejection or two with a terminal lowering failure.

Any unexpected cap trigger, projected internal cutoff crossing, unknown spend, transport failure, truncation, drift, interrupted slice, broken conservation invariant, dirty scrub, blind seal change or incomplete final pairing voids confirmatory claims. Preserve partial attempts and the abort reason, terminate the allocation, and verify zero active assignments. The mock entry point remains offline-only. Live use requires separate owner authorization, an owner-issued spend lock, a verified bounded backend and the pinned serving configuration. Current authorization is 0.00 CU, $0 and zero GPU loads.

## Bounded slice adapter

Use the separate host controller for Stage 1. The mock CLI still refuses live execution.
Fetch the full history of this branch and the reviewed provider branch
`feat/foundry-reconcile-verified-retries` (commit `94faa28`). Run from the
repository root with Python 3.11+, Summonr and the Colab CLI installed.

```sh
python3 -B -m unittest discover -s benchmarks/exp74_interstitial_hypothesis
python3 -B -m benchmarks.exp74_interstitial_hypothesis.slice_runner --slice 1
```

The second command is an offline plan. It checks the clean slice, seal and scrub,
then binds the slice, prior receipts, code, preregistration and fixture digests.
The resource layer loads the pinned broker files from local Git objects into a
temporary directory. It does not call the static Foundry campaign executor.
One L4 runs the digest-verified b13304 server and 7B model with a single
8,192-token slot. The host keeps all chains and checkpoints. Template,
tokenization and inference requests cross the lease tunnel. Throughput remains
unmeasured on this path. Do not use the Exp 73 wall time as a guarantee.

Only after owner approval for this exact plan and exclusive Colab use, the
operator deposits a single-use JSON file in
`$HOME/.local/state/summonr-lab/exp74-stage1/approve-DECISION.json` with
`{"approval":"DECISION","digest":"PLAN_DIGEST","slice":1}`. Replace both
placeholders. Local approvals assume a trusted operator account. The file is
consumed before a provider call. It is separate from the Summonr queue,
admission, retry and settlement decisions and the shared spend lock.

```sh
python3 -B -m benchmarks.exp74_interstitial_hypothesis.slice_runner --slice 1 --live --approval DECISION --digest PLAN_DIGEST
```

Each slice needs a new plan and decision. The schedule is fixed at 75/75/74.
The controller reserves at least 180 seconds or 125% of the slowest previous
pair in the slice, whichever is larger, in addition to broker shutdown reserves.
Allocation, inference and settlement share a 150-minute window. Admission
is limited to 12 CU or the remaining internal 33 CU, whichever is smaller.
Enforcement is local. No provider-side hard cutoff is assumed.

Per-attempt micro-CU is the ceiling of elapsed inference time times the sampled
hourly rate in micro-CU per second. It includes tunnel latency. The before/after
provider balance delta is authoritative for slice spend including setup and
teardown. Unknown usage, a bad receipt, timeout, truncation, drift or interruption
voids the slice. Check the private receipt, exact notebook identity and account
state before resolving a held lock. Never resume a partial slice. Only settled
whole slices can feed the final analysis. No run or spend is authorized by this file.
