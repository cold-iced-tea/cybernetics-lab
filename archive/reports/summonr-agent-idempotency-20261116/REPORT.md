# Agent-customer test 3: live execution and idempotency

The connected MCP server ran `classify-message` against one constructed purchase-receipt message. No mailbox was read or modified. The task tested request semantics, not general classification accuracy.

## Results

| Probe | Observation |
| --- | --- |
| Inspect contract | Current hash, typed input, return types, declared limits, effects, and authority available |
| Initial bounded invocation | Accepted, then returned `Receipts` with an appropriate reason |
| Identical resubmission | Returned the original run ID and result |
| Same key with changed amount | Rejected with `state_conflict`: key already used with different arguments |
| Retrieve full record through MCP | Available, including complete event trace and effective limits |
| Repeat again after record retrieval | Same run ID, result, and reported usage |

Run: `s-44dacf5d78f055912a5954a6a371e65c`.

The recorded effective limits were 1 request, 4,000 tokens, and 45,000 ms, narrower than the saved ritual defaults. The terminal record reported one request, 265 input tokens and 34 output tokens (299 total). Its event trace contained one `model.attempt` and one successful `model` event. Repeated submissions reported the same request count and result. These are runtime-reported records, not independent network instrumentation.

The invocation used the inspected expected hash and a unique idempotency key. All identical repeats used the same complete argument object. The changed-input probe changed only the receipt amount. There were no automatic retries after a failure and no changes to implementation, permissions, configuration, or baseline.

## Agent experience

The public toolbox was sufficient for discovery, submission, continuation/result retrieval, and full evidence inspection. No local shell was needed to complete the workload; local files were used only to archive the test report. This closes the previous evidence-retrieval gap on the refreshed connection.

An agent can safely recover the same result after an uncertain submission by reusing its key in this tested scenario. Distinct requests are not silently conflated: changing task input produced an explicit conflict. The evidence path now supports checking the result instead of accepting only a compact success message.

The first tool call returned `running`; the repeat returned a terminal result. This does not establish that the repeat reached the server before the initial run completed. Concurrent duplicate admission, persistence across a core restart, other caller identities, and expired or retained idempotency-key policy were not tested.

## Finding to retain for refinement

The initial response included a warning that the saved baseline predates fingerprints covering every model site. Both repeated responses returned `warnings: []`. The original warning remained in the full event trace.

This is an observed consistency difference, not a demonstrated execution-safety failure. Decide whether a duplicate response should retain admission warnings, distinguish current warnings from original warnings, or explicitly direct callers to recorded warnings. A caller that lost the first response could otherwise miss the warning in the compact result.

No baseline was replaced. No implementation refinement was made.

See `observations.json` for the exact arguments, responses, and recorded trace.
