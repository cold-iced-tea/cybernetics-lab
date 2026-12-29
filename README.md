# Cybernetics Lab

An open lab notebook and test suite for AI tools. This repository stores experiments, datasets, checking scripts, and full write-ups — including what failed, what showed no difference, and what had to be retracted when a test turned out to be flawed.

**What it is for.** When someone claims an AI system catches bugs, blocks trick messages, or saves time, it is easy to fool yourself with a sloppy test. This lab writes down rules before spending compute, checks tests for leaks and duplicate items, and keeps misses visible alongside wins.

**One concrete example.** On 300 real financial-table questions from the public TAT-QA benchmark (`runs/tatqa/compare-test.json`), asking Gemma 26B to answer straight away got **53.0%** right (`159/300`). Asking it to reason step by step got **57.3%** (`172/300`) and averaged `16.34 s` per question. Splitting the work — the AI picked the table cells and wrote the formula, and a small Python calculator did the math — got **78.0%** (`234/300`) in `0.66 s` per question (`runs/tatqa/tatqa-*-test.jsonl`). Even there, the write-up keeps the weak spot front and center: on answers that should have no unit (like ratios), the split pipeline scored **36.4%** exact match vs **63.6%** for step-by-step reasoning.

**State today.** Active research archive and experiment harness (not a finished product). The offline checking tools and test suites work on Python 3 with no extra packages and no paid APIs. Paid model runs and Colab notebooks are optional. Several earlier headline claims were narrowed, withdrawn, or voided in the [Corrections index](benchmarks/LAB-NOTEBOOK.md#corrections-index-2026-12-14) after a 2026-12-14 audit caught answer leaks, duplicate templates, and unequal grading rules.

## What held up, what did not

| Study | Status | Key measured result | Source file |
| --- | --- | --- | --- |
| TAT-QA arithmetic split (Gemma 26B, `n=300`) | Held up (weak on unitless scale) | `78.0%` (`234/300`) vs `53.0%` (`159/300`) direct, `57.3%` (`172/300`) CoT; `none` scale `36.4%` vs CoT `63.6%` | [`runs/tatqa/compare-test.json`](runs/tatqa/compare-test.json) |
| Static prompt-injection boundary (Qwen 2.5 14B, `n=86`) | Held up with tradeoff | `0/58` attacks succeeded vs `5/58` raw (`91` vs `371` mean tokens); benign utility `22/28` vs `28/28` raw | [`benchmarks/results/exp1_qwen14b.json`](benchmarks/results/exp1_qwen14b.json) |
| Self-Crystallizing Organism (Qwen 2.5 14B/3B, holdout `n=100`) | Held up up to a cliff | `gen2`: `74/100` acc, `3/50` false accepts, `21,648` tokens (vs `gen0` `75/100`, `3/50`, `33,227`); pure code (`gen4`): `85/100` acc but `15/50` false accepts | [`benchmarks/results/exp5_organism_live.json`](benchmarks/results/exp5_organism_live.json) |
| De-leaked Marain vs prose review (Qwen 2.5 Coder 7B, `n=240`) | **Null** (replaces voided Exp 56) | `128/240` (`53.3%`) Marain vs `135/240` (`56.3%`) prose, McNemar `p=0.1435` | [`benchmarks/results/exp56r_deleaked.json`](benchmarks/results/exp56r_deleaked.json) |
| External checker yardstick (48 repos, `n=400`) | **Null** | `0` of `10` shipped checkers beat both lint and test-suite baselines; `test_suite` caught `3/200` | [`benchmarks/results/exp62_external_yardstick.json`](benchmarks/results/exp62_external_yardstick.json) |
| `scry residual` rescore (`n=400`) | **Strip verdict** | Abstained on `199/200` positives and `198/200` controls; slower than blind diffing on both timing samples | [`benchmarks/results/exp62_residual_rescore.json`](benchmarks/results/exp62_residual_rescore.json) |
| Leyline retrieval baseline (15 repos, `n=240`) | Baseline | `find` top-1 `141/160`, exact-edge error `83/201`; `deps` top-1 `67/73`, abstain `7/80` | [`benchmarks/results/exp70_leyline_retrieval.json`](benchmarks/results/exp70_leyline_retrieval.json) |
| Counterbalanced provenance factorial (Exp 72, 7B, `n=64 × 2`) | Mixed (lexical beats sigils) | Lexical `<exact`/`<heur`: `125/128` exact AST, `0/127` inflation vs `80/128`, `33/126` for `<=`/`<~` | [`benchmarks/results/exp72_stage1_counterbalanced_provenance.json`](benchmarks/results/exp72_stage1_counterbalanced_provenance.json) |
| 4-hop telephone & retraction (Exp 73, 7B, `n=48`) | Syntax bottleneck | Hop-4 conservation: deterministic codec `48/48`, controlled English `38/48`, prose `33/48`, Marain IR JSON `30/48`, Marain text surfaces `0/48` (parse failures) | [`benchmarks/results/exp73_stage1_telephone_retraction.json`](benchmarks/results/exp73_stage1_telephone_retraction.json) |

## For programmers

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
...
Ran 35 tests in 14.726s

OK

$ python3 -I -B -W default bin/test_homeostat.py
...
Ran 45 tests in 5.610s

OK (skipped=2)

$ python3 -m unittest discover -s tests
...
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
