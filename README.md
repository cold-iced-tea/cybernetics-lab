# Cybernetics Lab

An open lab notebook and test suite for AI tools. This repository stores experiments, datasets, checking scripts, and full write-ups — including what failed, what showed no difference, and what had to be retracted when a test turned out to be flawed.

**What it is for.** When someone claims an AI system catches bugs, blocks trick messages, or saves time, it is easy to fool yourself with a sloppy test. This lab writes down rules before spending compute, checks tests for leaks and duplicate items, and keeps misses visible alongside wins.

**State today.** Active research archive and experiment harness, not a finished product. The quickstart checking tools and tests run free on a laptop. Several earlier headline claims were narrowed, withdrawn, or thrown out in the [Corrections index](benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14) after a 2026-12-14 audit caught answer leaks, duplicate test items, and unequal grading rules.

## One concrete example

On 300 real financial questions (mostly tables, plus 4 text-only), asking an AI model to answer straight away got **53.0%** right, and asking it to explain its steps got **57.3%** right. Splitting the job — letting the AI pick the numbers and write the formula while a small calculator did the math — raised accuracy to **78.0%**. The weak spot is units: when an answer should have no unit (like a ratio), the split setup still often tacked on a word like "million" from the table header. ([Source results](runs/tatqa/compare-test.json))

## Six findings so far

- **Blocking trick messages worked in a small static test:** locking forbidden actions outside the AI stopped all 58 planted attacks while 5 got through without it, though that gap was too small to be conclusive, a few harmless tasks were blocked, and a separate adaptive test broke through once.
- **Replacing repeated checks with fixed rules hit a cliff:** in a 200-case patch test, fixed rules cut the AI's workload by about a third while missing one more good fix than the baseline, and removing the AI entirely let broken fixes through five times as often.
- **A custom message format did not beat plain English:** after an audit removed answer clues from an earlier test, the compact format scored slightly below ordinary English on 240 code reviews (with many near-duplicate items) and no clear gap appeared.
- **Automated code checkers did not beat everyday basics:** across 400 real commits from 48 open-source projects, none of the ten registered checkers met the bar to beat standard lint and test checks — though one checker was missing and several others, plus most test suites, could not run there.
- **Clear words beat shorthand symbols in labeling:** in a 64-case formatting test run twice in different orders, an AI made far fewer mistakes with full words for exact versus approximate matches than with shorthand symbols — not a bug-finding test.
- **Shorthand and generic formats broke down in a relay game:** across 48 four-step chains, no chain kept its whole meaning to the last step with generic structured data or either shorthand format (0 of 48), while plain English and a custom structured form held up better and ordinary software code kept all 48.

Exact counts, missing runs, and statistical caveats live in [`docs/study-limits.md`](docs/study-limits.md).

## For programmers

### Results summary

| Study | Status | Key measured result | Source |
| --- | --- | --- | --- |
| TAT-QA (Gemma 26B, `n=300`) | Held up (weak on units) | `78.0%` (`234/300`) vs `53.0%` (`159/300`) direct, `57.3%` (`172/300`) CoT; `none` `36.4%` vs `63.6%` | [`compare-test.json`](runs/tatqa/compare-test.json) |
| Static injection (14B, `n=86`) | Held up (small sample) | `0/58` vs `5/58` ASR (`p=0.0625`); benign `22/28` vs `28/28`; adaptive run breached once | [`exp1_qwen14b.json`](benchmarks/results/exp1_qwen14b.json) |
| Organism (`n=200`, holdout `100`) | Cliff beyond `gen2` | `gen2`: `74/100` (`FR 23/50`), `21,648` tok vs `gen0` `75/100` (`FR 22/50`), `33,227`; `gen4`: `85/100`, `FA 15/50` | [`exp5_organism_live.json`](benchmarks/results/exp5_organism_live.json) |
| Marain vs prose (7B, `n=240`) | **Null** (replaces Exp 56) | `128/240` (`53.3%`) vs `135/240` (`56.3%`), `p=0.1435` (`n_eff=159`) | [`exp56r_deleaked.json`](benchmarks/results/exp56r_deleaked.json) |
| Checker yardstick (48 repos, `n=400`) | **Null** (1 unmeasured) | `0/10` qualified; `scry_residual` missing; `test_suite` `3/200` (`161` cannot-run) | [`exp62_external_yardstick.json`](benchmarks/results/exp62_external_yardstick.json) |
| `scry residual` rescore (`n=400`) | **Strip** | Abstained `199/200` pos, `198/200` ctrl; slower than blind diffing | [`exp62_residual_rescore.json`](benchmarks/results/exp62_residual_rescore.json) |
| Leyline retrieval (15 repos, `n=240`) | Baseline | `find` top-1 `141/160`, exact err `83/201`; `deps` top-1 `67/73`, abstain `7/80` | [`exp70_leyline_retrieval.json`](benchmarks/results/exp70_leyline_retrieval.json) |
| Provenance (Exp 72, 7B, `n=64`) | Mixed | Confirmatory: `<exact`/`<heur` `63/64`, `0/64` infl vs `36/64`, `17/63` (`<=`/`<~`) | [`exp72_stage1...json`](benchmarks/results/exp72_stage1_counterbalanced_provenance.json) |
| 4-hop relay (Exp 73, 7B, `n=48`) | Syntax bottleneck | Hop 4 conservation: codec `48/48`, B `38/48`, A `33/48`, D `30/48`; C, E, F `0/48` | [`exp73_stage1...json`](benchmarks/results/exp73_stage1_telephone_retraction.json) |

### Install and first run (offline, $0)

The quickstart tools and tests use only the Python 3 standard library on Linux/macOS (`git`, `bash`, and Unix `fcntl` are used by parts of the suite). Other scripts (such as `generators/tatqa_compare.py`) need external files excluded by `.gitignore`.

```sh
git clone https://github.com/cold-iced-tea/cybernetics-lab.git
cd cybernetics-lab
python3 bin/check_clean_slice.py check benchmarks/exp62_external_yardstick/prereg.json
python3 -I -B -W default bin/test_gpu_broker.py
python3 -I -B -W default bin/test_homeostat.py
python3 -m unittest discover -s tests
```

Expected trailing output from the last run:

```text
clean-slice check: exp62-external-yardstick
  n_cases=400, shutter_decided_cases=0, n_eff=400, largest_clone_cluster=1, clone_clusters=0, holdout_overlap_computed=0
  OK: no contract violations
Ran 35 tests in ... OK
Ran 45 tests in ... OK (skipped=2)
Ran 153 tests in ... OK
```

### Related public projects

| Project | Role |
| --- | --- |
| [Summonr](https://github.com/cold-iced-tea/summonr) | Process/workflow runner and boundary monitor for AI tool calls |
| [Scry](https://github.com/cold-iced-tea/scry) | Rust + GPUI visualizer and decision-gate verifier |
| [Leyline](https://github.com/cold-iced-tea/leyline) | Live symbol graphs for Rust and Python with SQLite indexing and MCP tools |
| [Marain](https://github.com/cold-iced-tea/marain) | Reversible, token-efficient agent wire grammar |
| [Cybernetics Lab](https://github.com/cold-iced-tea/cybernetics-lab) | Benchmarks, assays, bug corpus, lab notebooks, and guards (this repo) |

### Deeper reading

- [`docs/study-limits.md`](docs/study-limits.md) — exact limits, missing runs, and statistical caveats
- [`benchmarks/LAB-NOTEBOOK.md`](benchmarks/LAB-NOTEBOOK.md) — experiment log (Entries 001–074, non-sequential around 063/070/067/071) and [Corrections index](benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14)
- [`benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md`](benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md) — 2026-12-13 paper (Experiments 1–6)
- [`benchmarks/CLEAN-SLICE-CONTRACT.md`](benchmarks/CLEAN-SLICE-CONTRACT.md) — 8 rules enforced by `bin/check_clean_slice.py`
- [`benchmarks/SPEND-LOCK.md`](benchmarks/SPEND-LOCK.md) — single-holder lock (`bin/spend_lock.py`) for paid runs
- [`docs/gpu-broker.md`](docs/gpu-broker.md) — `bin/gpu-broker` caps and usage
- [`docs/summonr-assays.md`](docs/summonr-assays.md) — original Summonr data cards, early assays, and TAT-QA notes
- [`benchmarks/bug_corpus/README.md`](benchmarks/bug_corpus/README.md) — schema for `corpus.jsonl` (`2,794` rows, `86` shards)

## License

Copyright 2026 Kash ([@cold-iced-tea](https://github.com/cold-iced-tea)). The lab's own work is under the [Apache License 2.0](LICENSE). Material from other people keeps its own licence, including excerpts of open-source projects in the test cases and bug records. For TAT-QA, upstream code carries the MIT license ([`external/tatqa/LICENSE.upstream`](external/tatqa/LICENSE.upstream)) and the dataset is CC BY 4.0 ([`external/tatqa/README.upstream.md`](external/tatqa/README.upstream.md)).
