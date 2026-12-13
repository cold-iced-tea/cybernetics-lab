# Agent-customer test 2: consuming a live capability

## Scope

Use the connected Summonr MCP interface as an agent customer: discover a suitable installed capability, inspect its contract, recover from an invalid input, preview effects, invoke it with caller controls, retrieve the result, and determine whether the evidence supports composing further work.

The workload is one constructed purchase-receipt message. It is supplied directly to `classify-message`; no mailbox is read or modified. This tests capability consumption, not authoring. It is not a representative classification benchmark.

No implementation or configuration was changed. Raw inputs and complete tool responses are preserved in `observations.json`.

## Observations

| Step | Expectation | Observed result |
| --- | --- | --- |
| List rituals | Discover a relevant installed capability | Three mailbox capabilities, with descriptions and input names |
| Describe classifier | Inspect authority, model, bounds, and result contract | Hash, version, typed input, effects, declared limits, authority, and baseline summary returned; output field names but no output types or enum values |
| Preview with `message` instead of `text` | Reject an undeclared input | `invalid_invocation` names the unknown input and the declared `text` input |
| Preview with repaired input | Resolve effects without inference | No missing permissions; explicit statement that no inference or external action occurred |
| Run with an all-zero expected hash | Refuse a contract mismatch before execution | A run was admitted, with a different actual hash and one reported model request |
| Retrieve that run | Obtain structured outcome and usage | `returned`, folder `Receipts`, an appropriate reason, 283 reported tokens, one reported request |
| Run with correct hash and `limits.requests: 0` | Admit no model request | Another run was admitted with one reported model request |
| Stop the zero-budget run | Limit further work after unexpected admission | `state_conflict`: the run had already ended as `returned` |
| Retrieve zero-budget run | Confirm terminal state and accounting | `returned`, same classification and reason, 283 reported tokens, one reported request |

The valid preview and input repair were usable without consulting source code. The input error was actionable. Pending results included an explicit `check_run` continuation; terminal results remained structured and easy to consume.

## Critical finding: advertised controls did not hold on this invocation path

The `run_ritual` interface advertised `expected_hash` as a refusal guard and accepted a `limits` object with a request ceiling. Both were supplied in these probes. The connected path nevertheless admitted a mismatched-hash invocation and reported a model request under a zero-request ceiling.

First run: `s-2ca03a9b`.
Second run: `s-1a473f8c`.

Actual contract hash reported by both runs:

`89c7490621da65e489da16e58ff2ac9de58b41af5621cc5beca744b985b0ee35`

The mismatch probe supplied 64 zeroes. The budget probe supplied the actual hash and `limits: {requests: 0, tokens: 4000, time: "45s"}`. It also supplied an idempotency key, but key reuse was not tested and no idempotency conclusion follows.

This establishes a discrepancy between the advertised caller interface and the observed path. It does not identify whether the connector dropped fields, the MCP process is older, the core is older, or another compatibility issue intervened. I stopped further inference testing after the discrepancy rather than assume the other caller controls worked.

## Comparison with this checkout

Only after observing the discrepancy did I inspect local implementation code. The checked-out `src/mcp.rs` forwards `expected_hash`, `idempotency_key`, and `limits` to `invoke`. `src/core.rs` checks the expected hash and narrows resource limits. The isolated existing test `core::robustness_tests::caller_hash_and_limits_are_checked_without_inference` passed.

That test exercises local resolution and narrowing. It is not an end-to-end demonstration of the installed MCP connection. Its passing result is compatible with deployment or argument-forwarding skew. The connected server's short run IDs and relatively small contract response are clues worth investigating, not proof of a particular version.

The first local test command used an incomplete exact filter and ran zero tests. I corrected it to the fully qualified name and confirmed one test actually ran. The recorded stdout is from the corrected invocation.

## Other agent-experience findings

### Output contracts need to be composable

The description named `folder` and `reason`, but did not expose their types or the allowed folders. An agent can submit a valid request yet still lack the information needed to type-check the next operation. The result is readable JSON; the interface should also make its declared result structure discoverable where such a schema exists.

### Evidence access crosses an interface boundary

The compact result pointed to `summonr record RUN_ID --json`. The exposed MCP toolbox has no corresponding full-record retrieval operation. An MCP-only agent can see a result, accounting summary, and local CLI instruction, but cannot independently retrieve the payloads and evidence through the same surface. A remote caller may have no shell on that host.

I did not retrieve the full record or confirm a backend fingerprint. The two model requests and 566 tokens are server-reported accounting, not an independent measurement. One obvious receipt classification does not measure model quality.

### Failure recovery should respect terminal races

The stop response clearly identified that the target had already returned. Checking the run then recovered the terminal result. That is an ordinary race, not evidence that cancellation is broken. I did not test cancellation of a confirmed long-running operation.

### Public support needs to be discoverable

The generic tool schema described controls, but the observed connection did not honor two of them. An agent needs a dependable way to distinguish supported capabilities from fields an older component may ignore. Unknown or unsupported controls should fail explicitly. A version number alone may not be sufficient; a capability negotiation result or conformance check is worth evaluating.

## Refinements to evaluate later

1. **First priority: investigate interface/runtime skew.** Identify the connected MCP binary, core, and argument forwarding. Prove guard enforcement across the actual public path, not just isolated resolver tests.
2. **Add conformance probes.** A deliberately mismatched hash must fail without an inference request; a zero request ceiling must not dispatch a model call. Run these through the same transport callers use.
3. **Complete output discovery.** Return available output schemas and their provenance, without inventing schemas for unconstrained results.
4. **Keep evidence reachable through MCP.** Consider bounded full-record/event retrieval, with identity scoping and explicit pagination/truncation semantics.
5. **Make supported controls explicit.** Reject unsupported fields and expose compatibility information that an agent can inspect before entrusting a task.

These are findings and design candidates only. Nothing was implemented during this test.

## Assessment

The consumption path has real strengths: concise discovery, understandable contracts, precise input rejection, useful preview, explicit continuation, and structured terminal outcomes. However, the most consequential result is the caller-control discrepancy. A deep toolbox must be reliable about what its arguments mean across every layer. This test provides a concrete reason to prioritize conformance and deployment visibility over expanding the number of tools.

## Follow-up: after restarting the connected processes

The contract now includes execution_class, model_sites, output_schema, and return_types. The wrong expected hash is rejected with state_conflict before a run is admitted. With the correct hash, requests: 0 ends as exhausted with zero requests and zero reported tokens. The original guard discrepancy is resolved after the process restart and should not be treated as an outstanding enforcement defect in the current connection. This strongly supports stale running components as the explanation, without identifying which process previously dropped the controls. The runtime also warns that the saved baseline predates fingerprints covering every model site. No baseline was replaced. See after-process-restart.json.
