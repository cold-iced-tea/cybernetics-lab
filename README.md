# Summonr lab data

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

`describe_ritual` on the lab core now shows these baselines (accuracy, interval, abstention, mean_ms, tokens,
mode, recorded) to any agent, from the C1 change.
