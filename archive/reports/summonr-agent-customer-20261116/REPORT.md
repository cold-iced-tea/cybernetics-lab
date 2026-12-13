# Summonr as an agent's toolchain: a practitioner probe

## Question and limits

Can an agent author a useful bounded judgment capability, inspect its contract, test its failure behavior, and maintain it without turning every step into another model request?

The task was to review a documentation claim against supplied evidence, return supported/contradicted/insufficient, and enforce that any supporting quote exists verbatim in the evidence. This is useful for documentation maintenance and research triage. Quote existence is mechanically checkable; semantic support is not established by that check.

This is a practitioner probe by an agent already familiar with Summonr, not an independent novice usability study. I used the public CLI, connected MCP discovery tools, documentation, and implementation source. The environment forbids socket connections, so I could not complete a public-transport end-to-end run or assess real model quality. Mechanical execution used an explicitly documented in-process test harness. No claim about savings, accuracy, production readiness, or general adoption follows.

All artifacts live outside the Summonr checkout. No runtime features or grants were changed to make the task pass. Frozen benchmarks were not modified.

## Work produced

- `review-doc-claim.json`: one bounded model judgment followed by deterministic evidence checks; no external-resource grants.
- `sources.json`: frozen excerpts from this checkout with source paths, line ranges, and content digests.
- `cases.json`: eight constructed diagnostic claims, manually labeled relative to the supplied excerpts. These are probes, not a representative population or naturally occurring issue count.
- `mechanics.drill.json`: eight scripted-response cases covering success, invalid output, absent evidence, and a maintenance change.
- `run.py`: a public-CLI runner with isolated state, explicit model selection, per-call envelopes/timing, and cassettes.
- `check_mechanics.py`: a restricted-environment harness using a temporary source copy and isolated core state. It executes the real dispatcher and executor without socket transport or real inference.

## What I observed

### Discovery and contract inspection

The attached MCP server exposed three saved mailbox capabilities. Listing gave concise names and inputs. Describing `classify-message` supplied the contract hash, version, input declarations, return names, limits, effects, authority, and baseline summary. This is useful machine-facing information: I could determine the scope without a conversational interview.

The installed capability set did not contain an appropriate documentation reviewer. That is a property of the connected grimoire, not evidence that Summonr cannot express the task. I did not misuse a mail classifier to perform an unrelated task.

The attached MCP surface did not provide compilation, authoring, or drills. I moved to local files and CLI development. The rule that callers cannot grant authority or approve held effects is intentional and appropriate. However, safe authoring assistance and offline validation could be more directly accessible without transferring those powers.

### Authoring

The runtime accepted the complete first valid definition. A separate deliberately malformed reference (`input.source`) was rejected with a structured diagnostic identifying the step and explaining the accepted reference namespaces. See `compile-observations.json`. This was a diagnostic probe, not an accidental authoring failure.

The task has a clear division: the model judges the claim; pure operations check quote occurrence. I used split/count/compare/assert to express substring membership. That takes four operations because the documented toolbox does not offer a direct literal containment operation. It is expressible, but the composition is verbose for this common evidence check.

The schema describes the model response and the nested final return object. Reusing the schema in the authoring script avoided manual duplication, but the emitted definition still contains both. Authoring ergonomics matter to agents as well as humans: redundant declarations cost context and create maintenance opportunities for mismatch.

### Mechanical execution and repair

The first six-case drill produced four passes and two expectation mismatches. Both protective checks rejected the unwanted response, but I expected outcome `failed`; the executor returned `invalid`. The drill gave the actual outcome and the explanatory error. I corrected my expectations, preserving the first attempt in `mechanics-first-attempt.json` and its original drill.

The corrected version passed six of six scripted cases. This establishes behavior for those supplied replies, not real-model quality.

One accepted case quotes only the word `endpoint` from `The endpoint is read-only.` Its valid quote does not justify an arbitrary claim. This deliberately demonstrates the boundary of the evidence check. The runtime should not label mere quote membership as proof of semantic entailment.

### Maintenance

I strengthened the contract: an insufficient-evidence verdict must carry an empty quote. Previously that requirement lived only in the model instructions. I added a deterministic branch and a rejection case, plus a positive contradiction case. The revised drill passed eight of eight. The per-execution tool-call ceiling remains four: the branches consume four or two pure operations, respectively.

This was an actual procedure change and regression check. It illustrates a practical benefit of this architecture: a response rule can move out of the prompt into an enforced check. It also illustrates the work required to identify which rules belong there.

### Environment and transport

Offline compilation works. The public CLI attempt cannot start the core because the sandbox denies binding its Unix socket. A direct Ollama probe likewise reports `Operation not permitted`. These are environment restrictions, not demonstrated product defects. The attached MCP connection is available, but it cannot install or execute a new authored ritual; I did not bypass that authority boundary.

The in-process harness validates the executor and drill behavior without claiming to validate the public transport. Its elapsed time includes compilation and is not an inference-latency measurement. Scripted `model_calls: 1` means one scripted model site was exercised; no real backend request was made.

## Assessment as an agent customer

The most convincing part is the machine-facing contract and failure record. An agent can inspect effects and limits, receive a precise refusal, and inspect which expectation disagreed with execution. Those are useful operational objects, not merely human-readable explanations.

The main friction is the discontinuity between consuming installed capabilities and developing new ones. I needed several documentation pages and implementation reads, then local file authoring and a separate test path. Some of that was due to the sandbox; some is intrinsic to the current development surface. These should be measured separately.

The agent's unit of convenience is a complete useful operation with a typed result, explicit failure modes, and evidence it can retrieve. A deep toolbox is valuable when discovery, composition, and failure recovery remain consistent as the number of operations grows. Exposing every low-level primitive as another tool call would impose orchestration cost; saved rituals can package those compositions.

The human vocabulary is not the central friction here. JSON authoring, flag syntax, and MCP contracts let an agent operate without depending on the themed names. The readable language and agent toolbox can share semantics and enforcement while serving different interaction needs.

## What has not been established

No real model was evaluated. No direct-call baseline was run. There is no measured advantage in total cost, semantic accuracy, context use, or completion rate. This small case supports the utility of explicit contracts, deterministic checks, and actionable failure reports; it does not prove the broader product thesis.

The next useful measurement is to run the frozen claims against a named local model through `run.py`, inspect disagreements manually, then compare with a short direct-model implementation using equivalent prompts, schema, checks, and evidence. Include authoring, maintenance, retries, and review. The competing implementation must receive equally competent engineering.

## Reproduce

From this directory, compile without inference:

```bash
python3 run.py --output /tmp/summonr-review-preflight
```

From an unrestricted session with the desired model server configured:

```bash
python3 run.py --execute --model ollama/YOUR-MODEL --output /tmp/summonr-review-live
```

The live command processes eight diagnostic claims by default, with one admitted model request per case, no automatic retries, a two-minute ritual deadline, and an 8,000-token declared budget per invocation. Ollama's combined prompt/output accounting is not an exact hard total-token ceiling. The directory must not exist. Each run records its cassette and the script stops its isolated core afterward.
