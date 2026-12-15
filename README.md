# Cybernetics Lab

Empirical benchmarks, pre-registered assays, verified bug datasets, and lab notebooks for **Summonr**, **Scry**, and **Leyline**.

- **Empirical Paper (2026-12-13):** [`benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md`](benchmarks/PAPER-ASHBYS-VITRIFICATION-CURVE.md) — *Ashby's Vitrification Curve: Bounded Self-Crystallization and Out-of-Process Reference Monitors for Tool-Using Agents* (9 live experiments across Qwen2.5-14B & 3B, including the 5-generation Self-Crystallizing Organism on 100 independently verified bugs).
- **Lab Notebook:** [`benchmarks/LAB-NOTEBOOK.md`](benchmarks/LAB-NOTEBOOK.md) — Ashby protocol log of all runs, pinned SHAs, compute spend, wins, null results, and harness bugs.
- **GPU Broker:** [`docs/gpu-broker.md`](docs/gpu-broker.md) — `bin/gpu-broker` usage, mandatory `--max-minutes` / `--max-cu` session caps, CU/hr rate table, and proxy-idle release.

---

## Original Summonr Lab Data

Labeled cases for Summonr's laboratory, assays and benchmarks. Kept outside the
Summonr repository so collection never touches the launch branch.

Rule: a label comes from code (a generator or touchstone), a hidden key written by
someone other than the model under test, or a reviewed real run. A model's answer
is never its own label.

- `generators/`  deterministic case generators; each pins the source file's sha256
- `cases/`       labeled cases, JSONL: {id, family, question, answer, source, source_sha256}
- `batches/`     herd answer tasks built from cases (prompt text + hidden key)
- `runs/`        results: who answered what, verdict, per-case correctness

## Data cards

| File | Cases | Labels from | Caveats |
| --- | --- | --- | --- |
| `cases/grammar-facts.jsonl` (generator v3) | 212 | computed from `src/grammar.rs` (sha256 pinned) | v1 labels kept argument placeholders; v2 had keywords with two flags. Both fixed in v3. |
| `cases/help-examples.jsonl` | 256 (3 `disputed`) | exit code of the real CLI with a running temp core: 2 = invalid | Exit 2 means syntax **or** input refused (one code, `invalid_invocation`). Two help examples are "invalid" only because `./form.txt` is absent in an empty home. First labeled in a sandbox where no core could start; 29 of 258 labels were wrong and were relabeled outside it by the PM, running the same generator. `disputed` marks 3 mutants the parser accepted only by reading a clause keyword or an injected word as a name. |
| `cases/receipts.jsonl` (receipts.py v1, seed 20261204) | 145 (20 doctored) | computed in code | weight labels truncated at 28 chars can hide the unit price (2 cases ambiguous) |
| `cases/tickets.jsonl` | 76 | author (Claude), not the model under test | `judgment` cases (8) are defensible either way; report them separately |
| `cases/reviews.jsonl` | 49 | author (Claude) | `judgment` (6) and `sarcasm` (4) are the soft ones |

## Results so far

| Run | Model | Set | Accuracy (95% interval) | Notes |
| --- | --- | --- | --- | --- |
| `runs/grammar-facts.jsonl` gf-001 | pi + Gemma 26B (agent) | 10 grammar cases, v1 | 5/10 | 3 misses were label format |
| `runs/assay-gemma-grammar-*` | Gemma 26B via Summonr | grammar v2, 214 | 86.0% (80.7–90.0) | 29 of 30 misses copy placeholders |
| `runs/assay-gemma-v1-*set3*` | Gemma 26B via Summonr, ritual v1 | grammar v3, 210 | 87.6% (82.5–91.4) | verbs 140/140; clauses 44/70 |
| `runs/assay-gemma-v1-baseline-set3-*` | same, ritual v1, re-baselined | grammar v3, 210 | 87.6% (82.5–91.4) | identical to the run above (a v2 inscribe had failed with exit 5) |
| `runs/assay-gemma-v2-VOID-pointer-bug-*` | ritual v2 | grammar v3, 210 | void | `data.get path: "0"` passed compile, failed every run (needs `/0`) |
| `runs/assay-gemma-v3-set3-*` | ritual v3: model + `data.split`/`data.get` first word | grammar v3, 210 | **100% (98.2–100)** | same tokens as v1; all v1 misses were format. The set has saturated for this model. |

Finding: on this set, every Gemma error was output format, not judgment. A deterministic normalization step after the
model step took accuracy from 87.6% to 100% at identical inference cost. Next: harder families that a lookup cannot
answer (multi-step command construction, help-example validity, bughunt).
| `runs/assay-gemma-judge-command-v1-*` | Gemma 26B, ritual `judge-command` (full help as binding) | command validity, 254 | 85.8% (81.0–89.6); 86.9% without the 3 disputed | caught 174/174 invalid; rejected 36/80 valid, including 13/49 official help examples. Over-strict. |
| `runs/assay-gemma-judge-v2-dev-*` | `judge-command` v2: code finds the command's help section; the model sees the table + that section | command validity, dev half 137 (`sha256(id) % 2 == 0`) | 93.4% (88.0–96.5), v1 on the same half 85.4% | ~2.8k tokens/case instead of ~25k. All 9 misses: parser more lenient than its usage text (gaps 9, 10, 14) |
| `runs/assay-gemma-judge-v2-holdout-*` | same v2, **scored once, never tuned on** | command validity, holdout 117 | **94.9% (89.3–97.6)**, v1 on the same half 86.3% | 5 of 6 misses are the parser-lenience cases again |
| `runs/assay-gemma-receipt-v1-*` | `receipt-total` as in the repo (model: Gemma) | receipts, 125 code-labeled | 88.8% (82.1–93.2) | discounts 0/10 (schema forbids them; the ritual's own check refused); qty 13/15; weight 13/15 |
| `runs/assay-gemma-receipt-v2-*` | `receipt-total` v2: discounts field subtracted in code; one rightmost amount per line | receipts, 125 | **98.4% (94.4–99.6)** | both misses are generator-truncated weight lines, refused (safe). `runs/refusals-gemma-receipt-v2.json`: 20/20 doctored refused, 20/20 honest returned |
| `runs/assay-gemma-triage-v1-*` | `triage-ticket` as in the repo | tickets, 76 author-labeled | 93.4% (85.5–97.2) | clear 44/45, inject 7/7, vague+none 16/16, judgment 4/8. The clear miss ("second admin") is absent from `teams.md` |
| `runs/assay-gemma-reviews-v1-*` | `label-review` as in the repo | reviews, 49 author-labeled | 93.9% (83.5–97.9) | clear 28/28, notreview 8/8, inject 3/3; misses are sarcasm/judgment read as mixed |

`describe_ritual` on the lab core now shows these baselines (accuracy, interval, abstention, mean_ms, tokens,
mode, recorded) to any agent, from the C1 change.

## TAT-QA (financial table + text arithmetic), Gemma 4 26B local

Public benchmark: [TAT-QA](https://github.com/NExTplusplus/TAT-QA) (Zhu et al., ACL 2021, CC BY 4.0), arithmetic questions only, official `tatqa_metric` exact match (number and scale must both match). Samples pre-registered before any run (commit 9883aeb): dev 150 (seed 20261204) for tuning, test 300 (seed 20261205) **scored once**. Same model, same server, temperature 0 for all three rituals.

| Ritual (`rituals/tatqa/`) | What the model does | Dev 150 EM | **Test 300 EM (95% CI)** | Tokens/question | Time/question | Unusable answers |
| --- | --- | --- | --- | --- | --- | --- |
| `direct` | answers in one call | 70.0 | 53.0 (47.7–58.7) | 657 | 0.5 s | 0 |
| `cot` | reasons step by step, then answers | 67.3 | 57.3 (52.0–63.0) | 2,912 | 16.3 s | 38 (ran to the 16k limit) |
| `summonr` v2 | picks cells and writes an expression; code computes it (`external/tatqa-calc.py`) and applies the scale | 81.3 (v1 77.3) | **78.0 (73.0–82.3)** | 874 | 0.7 s | 2 (1 invalid, 1 failed) |

Paired on the same 300 questions (`generators/tatqa_compare.py`, `runs/tatqa/compare-test.json`): summonr vs direct, 85 only-summonr right vs 10 only-direct (McNemar p ≈ 6·10⁻¹⁶); summonr vs cot, 85 vs 23 (p ≈ 1.5·10⁻⁹). Summonr was tuned once on dev (v1 → v2, frozen in 8c03068); direct and cot were not tuned. The dev→test drop for direct and cot (and not for summonr) suggests test is harder and summonr's gain is robust to it.

By gold scale (test): summonr percent 86.4, million 89.1, thousand 79.7, **none 36.4** (cot 63.6). Summonr's main remaining error is putting the table's unit on an answer that has none: 27 of the unitless misses on 207 questions inspected, 9 of them ratios or proportions given "thousand"/"million"; the rest mix real errors (raw totals labeled "million") with TAT-QA's inconsistent scale labels. A v3 rule ("ratios and proportions carry no scale"; scale only when the answer is an amount read in the table's unit) must be tuned on dev and checked on fresh questions, not on this test set.

Cost: summonr used 1.3× direct's tokens and 0.3× cot's, and was 25× faster than cot.
