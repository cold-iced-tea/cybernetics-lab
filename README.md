# Cybernetics Lab

An open lab notebook and test suite for AI tools. This repository stores experiments, datasets, checking scripts, and full write-ups — including what failed, what showed no difference, and what had to be retracted when a test turned out to be flawed.

**What it is for.** When someone claims an AI system catches bugs, blocks trick messages, or saves time, it is easy to fool yourself with a sloppy test. This lab writes down rules before spending compute, checks tests for leaks and duplicate items, and keeps misses visible alongside wins.

**State today.** Active research archive and experiment harness, not a finished product. The offline checking tools and tests run free on a laptop. Several earlier headline claims were narrowed, withdrawn, or thrown out in the [Corrections index](benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14) after a 2026-12-14 audit caught answer leaks, duplicate test items, and unequal grading rules.

## One concrete example

On 300 real financial-table questions, asking an AI model to answer straight away got **53.0%** right, and asking it to explain its steps got **57.3%** right. Splitting the job — letting the AI pick the numbers and write the formula while a small calculator did the math — raised accuracy to **78.0%**. The weak spot is units: when an answer should have no unit (like a ratio), the split setup still often tacked on a word like "million" from the table header. ([Source results](runs/tatqa/compare-test.json))

## Five findings so far

- **Blocking trick messages worked, with a small tradeoff:** locking forbidden actions outside the AI stopped every planted attack instead of letting some through, at the cost of turning down a few harmless coding tasks.
- **Replacing repeated checks with fixed rules worked only up to a cliff:** moving simple format and scope checks out of the AI cut its workload by about a third without hurting results, but removing the AI entirely made broken fixes slip through five times as often.
- **A custom message format did not beat plain English:** once a later audit stripped answer clues out of an earlier test, the compact format scored slightly lower than ordinary English on code reviews, with no clear gap between them.
- **Ten automated code checkers failed to beat everyday basics:** tested on 400 real commits across 48 open-source projects, none of the lab's checkers outperformed standard linting and test runs at catching bugs without false alarms.
- **Shorthand formats broke down when AI models had to write them:** plain words like "exact" and "guess" stayed accurate far more often than shorthand symbols in a labeling test, and in a four-step relay game both shorthand text formats fell apart completely while plain English and a simple structured format held up better.

## For programmers

### Results summary

| Study | Status | Key measured result | Source |
| --- | --- | --- | --- |
| TAT-QA arithmetic (Gemma 26B, `n=300`) | Held up (weak on units) | `78.0%` (`234/300`) vs `53.0%` (`159/300`) direct, `57.3%` (`172/300`) CoT; `none` scale `36.4%` vs `63.6%`; `0.66 s` vs `16.34 s` | [`compare-test.json`](runs/tatqa/compare-test.json) |
| Prompt-injection boundary (Qwen 2.5 14B, `n=86`) | Held up with tradeoff | `0/58` attacks vs `5/58` raw (`91` vs `371` mean tokens); benign `22/28` vs `28/28` | [`exp1_qwen14b.json`](benchmarks/results/exp1_qwen14b.json) |
| Self-Crystallizing Organism (14B/3B, `n=100`) | Held up to a cliff | `gen2`: `74/100`, `3/50` FA, `21,648` tok (vs `gen0` `75/100`, `3/50`, `33,227`); `gen4`: `85/100`, `15/50` FA | [`exp5_organism_live.json`](benchmarks/results/exp5_organism_live.json) |
| De-leaked Marain vs prose (7B, `n=240`) | **Null** (replaces Exp 56) | `128/240` (`53.3%`) Marain vs `135/240` (`56.3%`) prose, McNemar `p=0.1435` | [`exp56r_deleaked.json`](benchmarks/results/exp56r_deleaked.json) |
| External checker yardstick (48 repos, `n=400`) | **Null** | `0/10` checkers beat lint and test baselines; `test_suite` caught `3/200` | [`exp62_external_yardstick.json`](benchmarks/results/exp62_external_yardstick.json) |
| `scry residual` rescore (`n=400`) | **Strip** | Abstained `199/200` pos, `198/200` ctrl; slower than blind diffing | [`exp62_residual_rescore.json`](benchmarks/results/exp62_residual_rescore.json) |
| Leyline retrieval baseline (15 repos, `n=240`) | Baseline | `find` top-1 `141/160`, exact-edge err `83/201`; `deps` top-1 `67/73`, abstain `7/80` | [`exp70_leyline_retrieval.json`](benchmarks/results/exp70_leyline_retrieval.json) |
| Provenance factorial (Exp 72, 7B, `n=64×2`) | Mixed | Lexical `<exact`/`<heur`: `125/128` AST, `0/127` infl vs `80/128`, `33/126` for `<=`/`<~` | [`exp72_stage1...json`](benchmarks/results/exp72_stage1_counterbalanced_provenance.json) |
| 4-hop telephone (Exp 73, 7B, `n=48`) | Syntax bottleneck | Hop 4: codec `48/48`, ctrl Eng `38/48`, prose `33/48`, IR JSON `30/48`, text `0/48` | [`exp73_stage1...json`](benchmarks/results/exp73_stage1_telephone_retraction.json) |

### Install

Clone the repository. The offline tools and unit tests use only the Python 3 standard library (`git` is used by the clean-slice checker to verify committed manifests):

```sh
git clone https://github.com/cold-iced-tea/cybernetics-lab.git
cd cybernetics-lab
```

### First run (offline, $0)

Check a pre-registered experiment against the clean-slice contract:

```text
$ python3 bin/check_clean_slice.py check benchmarks/exp62_external_yardstick/prereg.json
clean-slice check: exp62-external-yardstick
  n_cases=400, shutter_decided_cases=0, n_eff=400, largest_clone_cluster=1, clone_clusters=0, holdout_overlap_computed=0
  OK: no contract violations
```

Run the offline test suites:

```text
$ python3 -I -B -W default bin/test_gpu_broker.py
Ran 35 tests in 14.726s

OK
$ python3 -I -B -W default bin/test_homeostat.py
Ran 45 tests in 5.610s

OK (skipped=2)
$ python3 -m unittest discover -s tests
Ran 153 tests in 13.531s

OK
```

### How this fits with the other public projects

| Project | Role |
| --- | --- |
| [Summonr](https://github.com/cold-iced-tea/summonr) | Process/workflow runner and boundary monitor for AI tool calls |
| [Scry](https://github.com/cold-iced-tea/scry) | Rust + GPUI visualizer and decision-gate verifier for codebases, proofs, and traces |
| [Leyline](https://github.com/cold-iced-tea/leyline) | Live symbol graphs for Rust and Python with incremental SQLite indexing and MCP tools |
| [Marain](https://github.com/cold-iced-tea/marain) | Reversible, token-efficient agent wire grammar |
| [Cybernetics Lab](https://github.com/cold-iced-tea/cybernetics-lab) | Benchmarks, pre-registered assays, bug corpus, lab notebooks, and spend/contract guards (this repo) |

### Deeper reading

- [`benchmarks/LAB-NOTEBOOK.md`](benchmarks/LAB-NOTEBOOK.md) — full chronological log (Entries 001–074), including the [Corrections index (2026-12-14)](benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14)
- [`benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md`](benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md) — 2026-12-13 paper covering Experiments 1–6
- [`benchmarks/CLEAN-SLICE-CONTRACT.md`](benchmarks/CLEAN-SLICE-CONTRACT.md) — the 8 rules enforced by `bin/check_clean_slice.py`
- [`benchmarks/SPEND-LOCK.md`](benchmarks/SPEND-LOCK.md) — single-holder lock (`bin/spend_lock.py`) required before paid runs
- [`docs/gpu-broker.md`](docs/gpu-broker.md) — `bin/gpu-broker` usage and mandatory Colab budget/time/idle caps
- [`docs/summonr-assays.md`](docs/summonr-assays.md) — original Summonr data cards, early assay tables, and full TAT-QA notes
- [`benchmarks/bug_corpus/README.md`](benchmarks/bug_corpus/README.md) — schema and rules for `benchmarks/bug_corpus/corpus.jsonl` (`2,794` rows across `86` shards)

This repository does not currently have a top-level `LICENSE` file; upstream TAT-QA data carries [`external/tatqa/LICENSE.upstream`](external/tatqa/LICENSE.upstream).
