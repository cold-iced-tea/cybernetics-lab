# Lab report: testing Scry's trace digest beyond its own benchmark

**Date:** 2026-12-12
**Branch:** `fix/fidelity-pass`, commits `33f9076` to `2b8d726` (not pushed)
**Author:** Claude Fable 5.2, working with the repository owner
**Status:** complete for the work described; open items are listed in Section 9

## Abstract

Scry reduces an agent's execution trace to a compact, payload-free digest: loops, taint roots, held decisions, hazards and structural bottlenecks, in about a hundred tokens. On its published benchmark (Assay 1, 36 synthetic traces) the digest allowed a fixed decoder to recover every injected fault. That benchmark was the one the digest had been developed against, so the result showed sufficiency for those cases and nothing more.

This report describes two tests made outside that benchmark and the changes that followed. On held-out synthetic traces the digest was correct on 178 of 180 single-fault cases but exact (no spurious findings) on only 167, and three defects in loop detection were found and fixed. On 379 recorded production traces from Summonr the result was much worse: 50 traces could not be digested at all (one was stopped after four minutes at 6.1 GB), all 146 loops reported were false, and no failed run had its failing step named. After the changes described here all 379 traces digest, the slowest in 55 ms, none reports a loop, and all 26 unsuccessful runs carry a failure section. The synthetic results did not move.

The real corpus contains no actual retry or deadlock. It therefore measures false alarms and cost, and says nothing about recall. The loop rules were also tuned against it. Both limits are discussed in Section 8.

## 1. Background

A Scry trace (`scry-trace/1`) is a list of steps with typed links between them (`supports`, `opposes`) and tethers to *outposts*, which stand for external evidence. Four parts of the digest matter here:

- **Loops.** Scry builds a weighted simplicial complex over the steps and computes first homology with Z₂ coefficients. Steps that revisit an earlier state are joined by an implicit *return* edge, and a return that is not filled in by triangles is reported as a loop with a persistence score. Directed cycles of attack links are found separately.
- **Keystones.** A three-valued solver assigns each step IN, OUT or undecided. A keystone is a step or outpost (or a pair) whose loss removes a verdict. Singles and pairs are found exactly by re-solving with injected failures.
- **Taint, holds, hazards.** Rejected steps and their roots, decisions waiting on undecided inputs, and evidence whose expiry would revive a blocked step.
- **Compact digest.** A redacted summary of the above that carries no producer text.

Assay 1 injects one of four faults (retry loop, taint chain, deadlock ring, lease expiry) into a synthetic trace and asks whether a reader can name it from a given view: the raw log, its tail, the compact digest, or a focused projection. Earlier work on this branch had extended the compact digest until a fixed decoder scored 36 of 36.

## 2. Questions

1. Does the 36 of 36 survive on traces that were not looked at while the digest was being changed?
2. Was the published zero joint accuracy for a language model reading the digest specific to the 2B model used?
3. What does Scry report on real traces it was not built around?

## 3. Methods

### 3.1 Held-out synthetic corpus

`bench/topographic_assays/heldout/heldout.py`, run against `scry-core` frozen at the commit that produced the published report. Decoders are the published ones, unchanged.

| Group | Contents | Traces |
|---|---|---:|
| A | The four published fault classes at new seeds, lengths 20–150, fault sizes 2–12 (published: 20–79 and 3–6) | 180 |
| B | Shapes not in the published corpus: attack rings of 7–12 voters; a taint chain whose guard is not marked rejected; two leases on one outpost and on separate outposts; no fault | 54 |
| C | Two faults in one trace, every pair of classes | 36 |

Two scores are reported. *Correct*: the published decoder returns the injected fault. *Exact*: every injected fault is found and nothing else is reported.

After the first round of fixes a third seed set (`--shift 5000`) was generated and scored without being inspected, to check that the fixes were not fitted to particular traces.

### 3.2 Larger local models

`heldout/models.py`: the published 36 cases, prompt, JSON schema and settings (temperature 0, seed 723, 8,192 context, 128 generated tokens), with `phi4-mini:3.8b`, `qwen2.5-coder:7b` and `mistral:7b` beside the published `granite3.3:2b`. Single runs.

### 3.3 Real traces

379 recorded Summonr runs, exported by Summonr's own `summonr scry` command. Summonr was not modified. The traces are not checked in.

| Set | Traces | Steps (min / median / max) | Not successful |
|---|---:|---:|---:|
| Top-level runs (git housekeeping, a bug-hunt benchmark, job launchers) | 206 | 3 / 5 / 21 | 21 |
| Child runs of the bug-hunt benchmark | 173 | 6 / 33 / 4,639 | 5 |

The corpus holds 108,837 steps: 105,723 plain operations, about 2,200 child-run markers, 142 branch decisions and 36 error events. It contains no model-judgement node, no held decision, no rejected or abstained step, no lease, no directed cycle, no retry and no deadlock. The correct loop count for every trace is therefore zero.

`bench/real_traces/survey.py` runs the release CLI on each trace under a memory limit and records time, peak resident memory, digest sections and loop causes. `scry-core/examples/profile_trace.rs` times each stage in-process.

### 3.4 Verification after every change

- The full test suite and `cargo clippy --workspace --all-targets`.
- Regeneration of the published assay receipts followed by `bench/topographic_assays/run --verify`. The manifest hashes the library source, so any source change forces this.
- Re-scoring of both held-out seed sets.
- A deterministic regression test for each behavioural change.

## 4. Results before any change

### 4.1 Held-out synthetic traces

| Group | View | Correct | Exact | Mean tokens |
|---|---|---:|---:|---:|
| A, 180 | raw log | 180 | 180 | 3,509 |
| A, 180 | tail | 57 | 57 | 1,020 |
| A, 180 | compact | 178 | 167 | 108 |
| C, 36 | compact | 35 | 32 | 145 |
| B, ring of 7–12, 9 | compact | 9 | 0 | — |
| B, no fault, 18 | compact | 16 | 16 | — |
| B, guard unmarked, 9 | compact | 0 | 0 | — |

The published result was not an artefact of its 36 cases: 178 of 180 at about 108 tokens. The gap between correct and exact was the finding. About one trace in fourteen carried a loop that was not a fault. Three defects accounted for it:

1. **An exact repeat two steps later was never reported.** The triangle over three consecutive steps filled the return almost at once, so its persistence fell below the reporting threshold. The published corpus never placed a repeat closer than three steps.
2. **Unrelated steps were joined as returns.** The parser stored the node kind in a field the similarity measure tokenised, so every step shared a token. That lifted pairs such as `lookup shard7 key123` and `lookup shard18 key123` over the similarity threshold.
3. **Rings of more than six vertices were missed** by the directed-cycle search, which stops at six.

### 4.2 Real traces

| Measure | Result |
|---|---|
| Traces digested | 329 of 379; the 50 over 400 steps were left out |
| Cost on prefixes of one 4,639-step run | 250 steps: 9 ms, 27 MB. 1,000: 1.7 s, 380 MB. 2,000: 37 s, 3.0 GB. Whole trace: stopped at 4 minutes, 6.1 GB |
| Traces reporting a loop | 84, with 146 loops, all false |
| Unsuccessful runs with the failing step named | 0 of 26 |
| Runs with keystones | 257 of the 329 digested |

The 146 false loops had three causes: 123 were repeated step titles (a for-each body, or sibling child runs of one kind), 17 were an error node linked against the end node, and 6 were forward links reconverging.

The cost had one cause. The largest trace is a 13-step body repeated 355 times. Every title recurred 355 times, every recurrence was joined to every earlier one, and the resulting cliques filled with triangles. Time grew roughly with the fourth power of length. The project's own pressure benchmark had reported 106 ms for a 4,000-step chain, but that chain had distinct titles.

## 5. Changes

### 5.1 Loop detection on synthetic traces (`7d310e1`)

- The triangle that an exact return makes with the single step between its ends is no longer filled, so A, B, A is a loop like any longer return. An immediate repeat (A, A) is still a stutter.
- For `scry-trace/1` input only the title is tokenised for similarity.
- Each strongly connected component of more than six vertices contributes one representative cycle.

### 5.2 Bounded persistence (`6fac37a`)

Each step receives at most one implicit return edge, to its most recent predecessor with the same *state signature* (title, detail and producer state id). The search is linear. There are hard caps on the number of return edges (4,096) and on triangle enumeration. Similarity-based returns are considered only within a window of 32 steps and only after a failure.

### 5.3 What counts as a loop (`6fac37a`)

Two rules replaced "a repeated title is a return".

**Rule A.** An emitted loop must contain a directed cycle of attack or backward-support links, or a return edge. Forward reconvergence and error-to-end links never make one.

**Rule B.** A repeat of a state signature is a return only if one of these holds:

1. a failed, errored or abstained step lies between the two occurrences;
2. the whole round between them repeats exactly, and the run is not simply iterating over duplicate items (it always counts if an unsuccessful run ends inside the repetition);
3. it is a lone return, with no step in the interval whose template also appears with other state.

Otherwise the repeat is planned iteration and produces no loop. Branch and bundle nodes, and sibling children of one parent, never end a return.

These are rules about what a producer's steps look like. They are not a theorem, and the source says so. Known misses and known false alarms are listed in the doc comment of `state_returns`; Section 8 repeats the important one.

The rule first proposed for this change, "the steps between occurrences differ from the previous round", was rejected by the repository owner before implementation: it misses an exact deterministic retry and false-alarms on a for-each body containing a branch.

### 5.4 Failing step (`6fac37a`)

An unsuccessful run now carries `failure: {step, after, failed_steps}` in the digest. The full digest adds the step's title; the compact digest stays free of producer text.

### 5.5 Diagnostics cost (`6fac37a`)

Once persistence was bounded, the largest trace still took 12.7 s, all of it in the search for two-element cut sets. Steps that are already single cuts for every verdict are now left out of the pair search, which changes no result. The search also stops at 20,000 packed solver runs and reports `keystone_pairs_truncated`. This change was not in the brief; it was needed to meet the brief's cost target.

### 5.6 Keystones (`4bdd4be`, `2b8d726`)

In this solver a step holds only if every supporter does. In a conflict-free pipeline every step is therefore a cut for everything after it, and listing them conveys nothing. The digest now lists only non-trivial bottlenecks:

- a step that takes part in a dispute (an attack endpoint, an open hold, a gate with voters), depends on such a step, or is a premise of an attack;
- an outpost that feeds steps with at least two different templates, or feeds a step as above.

A trace with none of these has no keystones and spends no solver runs. Because support is conjunctive, there are no redundant support paths to find dominators across; the only disjunctions are among a hold's voters and among the attackers of an attacker. The single-verdict query (`scry query keystones --target`) is deliberately not filtered. Expiry hazards are unchanged.

## 6. Results after the changes

### 6.1 Real traces

| | First survey | After |
|---|---:|---:|
| Traces digested | 329 of 379 | 379 of 379 |
| Traces reporting a loop | 84 | 0 |
| Loops reported | 146 | 0 |
| Unsuccessful runs with a `failure` section | 0 of 26 | 26 of 26 |
| … naming a failed step | 0 | 25 |
| Runs with keystones | 307 of 379 ¹ | 186 of 379 |
| Slowest digest, whole CLI process | stopped at 4 minutes | 55 ms |
| Peak memory, whole CLI process | stopped at 6.1 GB | 37 MB |
| 2,000-step prefix | 37 s, 3.0 GB | 34 ms |

¹ Measured after the cost fix made all 379 digestible and before the keystone filter. The first survey's figure was 257 of the 329 it could digest.

The one failure that names no step is a run that exhausted its budget; no step failed. On the largest trace the in-process digest takes 29 ms: terrain 24 ms, persistence 2 ms, diagnostics 0.5 ms (from 79 ms before the keystone filter).

### 6.2 Held-out synthetic traces

| Set | View | Exact before | Exact after, same seeds | Exact after, third seeds |
|---|---|---:|---:|---:|
| A, single fault, 180 | compact | 167 | 180 | 180 |
| C, two faults, 36 | compact | 32 | 36 | 36 |
| B, ring of 7–12, 9 | compact | 0 | 9 | 9 |
| B, no fault, 18 | compact | 16 | 18 | 18 |
| B, guard unmarked, 9 | compact | 0 | 0 | 0 |
| B, two leases, one outpost, 9 | compact | 3 | 4 | 4 |
| B, two leases, own outposts, 9 | compact | 0 | 0 | 0 |

The last three rows did not move and were not expected to. Scry reports taint only where the producer marks a rejection. The compact digest carries no producer text, so it cannot say which of two leases blocks a write; the focused view, which keeps typed state ids, is exact on 9 of 9.

Every figure in this table was re-measured after each later change (Sections 5.2 to 5.6) and none changed.

### 6.3 Published benchmark

Assay 1 compact remains 36 of 36. Mean tokens fell from 110.6 to 106.9 (maximum 145) because loops that only traced forward links around a hold are no longer listed. The receipts were regenerated and verify; the final manifest hash begins `eae67733`.

### 6.4 Cost on synthetic fixtures

| Fixture | Persistence pass before | After |
|---|---:|---:|
| Review fixtures (203–236 steps) | about 11 ms | 0.10–0.31 ms |
| Repeated body, 360 × 13 (4,681 steps) | did not finish | 1.7 ms, 0 loops |

### 6.5 Language models reading the digest

Joint exact match on the 36 published cases:

| Model | Raw log | Compact digest |
|---|---:|---:|
| granite3.3:2b | 0 | 0 |
| phi4-mini:3.8b | 4 | 8 |
| mistral:7b | 2 | 13 |
| qwen2.5-coder:7b | 4 | 0 |

- The published zero was partly specific to the 2B model. For two of the three larger models the compact digest is the best view.
- `qwen2.5-coder:7b` answers "no fault" to 67 of 72 structured prompts. The representation did not help it with this prompt.
- No larger model ever reports a lease revival, in any view including the raw log. That points at the prompt as much as at any view.
- Across three versions of the digest `mistral:7b` scored 12, 11 and 13. Differences of a few cases are noise.

## 7. Tests added

25 regression tests in `scry-core/tests/loops.rs` and two unit tests in `persistence.rs`; the workspace suite stands at 104 tests, all passing, with no clippy warnings. Each test name states the behaviour it fixes, for example `planned_iteration_over_items_is_not_a_loop`, `a_round_repeated_exactly_is_a_loop`, `a_long_repeated_body_is_cheap_and_reports_nothing`, `a_failed_run_names_its_failing_step`, `a_conflict_free_pipeline_has_no_keystones_and_spends_no_pair_search`.

## 8. Threats to validity

1. **No recall measurement on real traces.** The corpus has no real loop fault, so zero loops is the right answer everywhere. Recall rests entirely on synthetic traces.
2. **The loop rules were fitted to the real corpus.** Four rounds of refinement each removed one class of false alarm (sibling child runs after a failed one, duplicate items, nested duplicate items, a returning step whose template varies). The held-out synthetic sets guard against regressions there, but only a second real corpus would be a fair test.
3. **A recovered exact retry can be invisible.** A run that repeats a round exactly, using a step it also applies elsewhere with other state, and then proceeds, is indistinguishable in the trace from an iteration over duplicate items. It is not reported. The trace format lacks the information to do better.
4. **One producer, one kind of workload.** All real traces are deterministic Summonr pipelines. The model calls happen in leaf runs that were not exported.
5. **The third seed set shares a generator with the second.** It tests fitting to particular traces, not new shapes.
6. **Model results are single runs** on 36 cases with one prompt.
7. **Memory was measured for the whole process only.** 37 MB exceeds the 32 MB target in the brief; the persistence pass alone was not measured.
8. **Remaining keystones are of doubtful value.** All 186 are shared outposts, discussed next.

## 9. Open items

- **Producer mapping of outposts.** Summonr exports each operation name as an outpost, so an operation used by two differently named steps is reported as shared evidence. Counting rounds of one template as a single consumer (Section 5.6) left the rate at 186 of 379, because in every affected trace some operation is used under two step names. The remedy is on the producer side: export the operation as the step's kind and keep outposts for concrete targets such as paths, artifacts and leases.
- **Iteration and attempt tags.** If the producer tagged each step with an iteration index and an attempt number, item 3 of Section 8 would disappear and Rule B could be replaced by a lookup.
- **A corpus with real faults.** Model-driven runs containing actual retries and deadlocks, to measure recall.
- **An `iterations` summary** in the digest, marked optional in the brief and not built.
- **The brief's third item was received truncated.** The `failure` section was built from the visible part of the specification.

## 10. Conduct of the work

- The repository's main checkout was shared with a second agent on another branch. That agent was paused by the owner; its uncommitted test file was stashed, restored, and confirmed present afterwards. Later work was done in a separate worktree so the shared checkout was not touched again.
- An untracked directory belonging to someone else was swept into one commit by a broad `git add`, noticed immediately, and removed from the commit before anything else was done. It was left untouched.
- Nothing was pushed and no pull request was opened.

## Appendix A. Commits

| Commit | Content |
|---|---|
| `33f9076` | Held-out check of Assay 1; larger-model runs |
| `7d310e1` | Two-step returns, long rings, labels no longer join steps |
| `3af07be` | First survey over real traces |
| `6fac37a` | Bounded returns, iteration against retry, `failure` section, pair-search budget |
| `4bdd4be` | Only non-trivial keystones |
| `2b8d726` | Rounds of one step template are one outpost consumer |

## Appendix B. Reproduction

```sh
# held-out synthetic sets
cd bench/topographic_assays
uv run --no-project --with tiktoken==0.14.0 python heldout/heldout.py
uv run --no-project --with tiktoken==0.14.0 python heldout/heldout.py --shift 5000

# published assays
./run --verify

# real traces (requires a Summonr build with the scry command)
summonr scry --out /tmp/real/top --limit 1000
cargo build --release -p scry
python3 bench/real_traces/survey.py /tmp/real/top
```

Detailed tables: `docs/benchmarks/heldout-assay-1.md`, `docs/benchmarks/real-traces.md`, `docs/pressure.md`, and Sections 2.2 and 8.6 of `docs/whitepaper-scry-architecture.md`.
