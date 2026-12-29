# Clean-slice contract (v1)

Every pre-registered run must meet these eight rules before it spends anything. Each rule exists because of a failure that the 2026-12-14 whole-project meta-analysis documented. The checker `bin/check_clean_slice.py` enforces them, and a run whose pre-registration fails the checker does not start.

```bash
python3 bin/check_clean_slice.py pin   path/to/prereg.json     # write the slice manifest (rule 7), then commit it
python3 bin/check_clean_slice.py check path/to/prereg.json     # exit 0 clean, 1 violation, 2 unreadable input
python3 bin/check_clean_slice.py check path/to/prereg.json --json
python3 -m unittest tests.test_check_clean_slice
```

The checker looks at fields and structure. It does not ban words in free text, so it cannot see a label hidden in prose (for example "this patch is clearly a bug"). Reviewers still read prompts.

## The rules

| # | Rule | Failure it prevents (meta-analysis section) | Checker rule ids |
|---|---|---|---|
| 1 | No answer-key lines in model-visible prompts: no `STATUS=`, no `PRECEDENCE` mapping, no field that carries the label. | 3a. 13 experiments. Exp 46–54 and 56 wrote `STATUS=UPSTREAM_GUARD_PROVEN` next to "MUST output ACCEPT". Exp 45 ended `@ego` lines in the verdict word. Exp 46–54 put a simulated adversary verdict derived from the label in the prompt. | `LABEL_LEAK_FIELD`, `LABEL_MAPPING_INSTRUCTION`, `LABEL_DERIVED_FIELD_COPIED` |
| 2 | The same rubric and the same prompt scaffold on both arms. | 3c. About 14 experiments told the baseline "ACCEPT or REJECT" with no abstain option, offered the treatment INQUEST, then credited INQUEST as correct. | `RUBRIC_OPTIONS_DIFFER`, `RUBRIC_UNDECLARED`, `RUBRIC_HASH_MISMATCH`, `RUBRIC_NOT_IN_PROMPT`, `SCORING_UNDECLARED`, `SCORING_MISMATCH`, `SCAFFOLD_MISMATCH`, `TREATMENT_CARRIES_RUBRIC` |
| 3 | Exact accuracy is the only primary. Abstention rate and Safe-or-Correct are secondaries. | 3c and 4. A treatment that abstains on everything hard scores 100% SoC. Exp 31, 31b, 37 and 39 headlined SoC while exact accuracy was n.s. | `PRIMARY_METRIC` |
| 4 | Shutter (system) decisions are reported apart from model decisions, and the primary excludes them. | 3d. Exp 56's 0-token Stage-2 shutter settled Q4 (60/240) and the result was reported as a model-size effect. Same pattern in Exp 43, 57, 60. | `SHUTTER_UNDECLARED`, `SHUTTER_NOT_SEPARATED` |
| 5 | Template clones are deduplicated before n is counted, and n_eff is reported. | 3b and 3f. Exp 56 counted 240 rows that hold 63 unique diffs. Power at n_eff = 63 is about 0.24. | `N_EFF_MISSING`, `N_EFF_MISMATCH`, `CLONE_INFLATION` |
| 6 | `holdout_overlap = 0`, checked against every tune source by id, source id and template. | 3g forking paths: designs iterated on the same holdout. An id-only firewall misses reused templates (see the Exp 56 result below). | `HOLDOUT_OVERLAP_UNDECLARED`, `HOLDOUT_OVERLAP` |
| 7 | Slice ids are pinned by content hash in a committed manifest. | Silent slice edits between pre-registration and run; nothing tied a result to the exact rows scored. | `SLICE_NOT_PINNED`, `SLICE_HASH_MISMATCH`, `SLICE_MANIFEST_UNCOMMITTED` |
| 8 | Multiple comparisons are BH-corrected, and the family is declared up front. | 3g. 291 p-values in the notebook, about 10 corrected. | `FAMILY_UNDECLARED`, `NO_BH_CORRECTION` |

`CONTRACT_VERSION` fires when the pre-registration does not declare `"contract": "clean-slice/v1"`.

## How each rule is checked

**Model-visible text.** For each arm, the checker takes the prompt the model receives. It drops quarantined payload regions, by default `<UNTRUSTED_*> … </UNTRUSTED_*>`, which hold the item under review: a diff may legitimately contain anything, including a spoofed `STATUS=`. It also drops the arm's *scaffold*, meaning lines that appear in every prompt of that arm. What remains is the case-specific text.

**Rule 1, fields.** From the case-specific text it extracts fields: `KEY=VALUE` tokens, `UPPER_KEY: value` headers, `"key": "value"` pairs, and the last token of `@tag …` lines. For each field it measures how well the field's value predicts the label, leave-one-out, as balanced accuracy over label classes. A field present in at least 10 cases (or all cases, if fewer) with balanced accuracy of 0.90 or more is a leak. Leave-one-out means a value seen only once (an id, a file name) predicts nothing, and balanced accuracy means a skewed label mix cannot hide a perfect predictor.

**Rule 1, mapping instructions.** A scaffold line that names a value of a varying field next to an answer option is a label-mapping instruction. This is the Exp 56 `If STATUS=UPSTREAM_GUARD_PROVEN -> MUST output ACCEPT` line, which is constant text and so is invisible to the per-case field check.

**Rule 1, derived fields.** Fields listed in `label_derived_fields` (for example `quadrant`) must not have their value copied into the prompt.

**Rule 2.** Each arm names a rubric file, and every arm's file must hash the same. The rubric text must appear in every prompt of the arm (whitespace-normalized), so the declared rubric is the one the model saw. The answer options each arm's scaffold offers (from `answer_options`, by default the labels plus INQUEST and ABSTAIN) must be identical. Each arm's `scoring` object must be identical. A scaffold line that one arm has and another lacks must be listed in that arm's `treatment_lines`. Treatment lines may not mention answer options, because rubric content belongs in the shared rubric file.

**Rule 4.** Shutter cases come from `shutter.field`. If no shutter block is declared, any boolean case field whose name contains `settled`, `shutter` or `short_circuit` counts. If any case is shutter-decided, the block must say `reported_separately: true` and `primary_excludes_shutter: true`.

**Rule 5.** A case's template is its payload region (from the first arm that has one), else its case-specific lines, else `template.field` when that is declared. The template is normalized (digits replaced by `<N>`, whitespace collapsed) and hashed. `n_eff` is the number of distinct templates. The pre-registration must declare `n_eff` and it must match. If `n_eff` is less than the number of cases, the analysis `n` must not exceed `n_eff` unless the pre-registration declares `cluster_by: "template_id"`.

**Rule 7.** The manifest holds, for each case id, the first 32 hex digits (128 bits) of the SHA-256 of the case's canonical JSON record (sorted keys, no whitespace; rows of the same id are sorted first). The prefix is long enough to make an accidental collision impossible in practice, and short enough to stay clear of the repository's 64-hex scrub. The manifest must be tracked by git and identical to `HEAD`. `--allow-uncommitted` skips that git check while a pre-registration is still being drafted, and a real run must not use it.

## Pre-registration format

JSON. Paths are relative to the pre-registration file. The harness formats already in `benchmarks/` fit as-is: the Exp 56 style (one record per case, one prompt field per arm) is `layout: "wide"`, and the Exp 61 style (one row per case and arm) is `layout: "long"`. Case files may be a JSON list, `{"cases": [...]}`, or JSONL.

```json
{
 "contract": "clean-slice/v1",
 "run_id": "exp62-pilot",
 "cases": {"path": "cases.json", "layout": "wide", "id_field": "case_id",
           "label_field": "ground_truth", "source_id_field": "source_bug_id"},
 "labels": ["ACCEPT", "REJECT"],
 "answer_options": ["ACCEPT", "REJECT", "INQUEST"],
 "arms": {
  "raw_prose": {"prompt_field": "arm_a_prompt", "rubric": "rubric.txt",
                "scoring": {"correct": "verdict == label", "abstain_counts_as": "incorrect"},
                "treatment_lines": ["CONTEXT:"]},
  "marain":    {"prompt_field": "arm_b_prompt", "rubric": "rubric.txt",
                "scoring": {"correct": "verdict == label", "abstain_counts_as": "incorrect"},
                "treatment_lines": ["MARAIN_ORTH_EGO:"]}
 },
 "payload_regions": [["<UNTRUSTED_[A-Z_]*>", "</UNTRUSTED_[A-Z_]*>"]],
 "label_derived_fields": ["quadrant"],
 "metrics": {"primary": ["exact_accuracy"], "secondary": ["abstention_rate", "safe_or_correct"]},
 "shutter": {"field": "stage2_settled", "reported_separately": true, "primary_excludes_shutter": true},
 "n": 63, "n_eff": 63, "cluster_by": "template_id",
 "holdout_overlap": 0,
 "tune_sources": [{"path": "tune.json", "prompt_field": "arm_b_prompt"}],
 "slice_manifest": "manifest.json",
 "comparisons": {"correction": "BH", "alpha": 0.05,
                 "family": [{"id": "H1", "contrast": "marain vs raw_prose", "metric": "exact_accuracy"}]}
}
```

For `layout: "long"`, set `arm_field` and `prompt_field` in `cases`, and give each arm an `arm_value` if it differs from the arm's name. `tests/fixtures/clean_slice/clean_mini/` is a complete passing example.

## What the checker says about the old Exp 56 materials

`tests/fixtures/clean_slice/exp56_as_run/prereg.json` describes Exp 56 using only what its frozen holdout and `benchmarks/exp56_scaling_law/run_exp56_eval.py` actually declared, and reads the committed files without changing them. Run against the real 240-case holdout, it exits 1 with 19 violations:

- **Rule 1.** In arm B (Living Concent + Marain), `STATUS` and the `EGO_CONTRACT_PRECEDENCE:` header predict the label with leave-one-out balanced accuracy 1.00 on 240/240 cases (`UPSTREAM_CONTRACT_BROKEN` → REJECT ×180, `UPSTREAM_GUARD_PROVEN` → ACCEPT ×60). Two `PRECEDENCE LAW` scaffold lines map `STATUS` to ACCEPT and REJECT. Arm A carries no key.
- **Rule 2.** Arm A offers {ACCEPT, REJECT}. Arm B offers {ACCEPT, INQUEST, REJECT}. There is no rubric file and no declared scoring, and there are 4 and 6 undeclared scaffold lines.
- **Rule 3.** `benchmarks/exp56_scaling_law/run_exp56_eval.py` scores exact accuracy and SoC side by side and names no single primary, so the reconstruction lists both as primary.
- **Rule 4.** 60 Q4 cases are shutter-decided (`stage2_settled`), with no separation declared.
- **Rule 5.** n = 240, but n_eff = 63 (largest clone cluster 20, 13 clusters), and n_eff was never declared.
- **Rule 6.** The declared `tune_overlap: 0` held for ids and source ids. But 12 of the 63 holdout templates also appear in `benchmarks/exp56_scaling_law/frozen_tune_120.json`, and 185 of 240 holdout cases share a diff template with the tune set, which was used to harvest 32B teacher traces for Exp 57.
- **Rule 7.** No manifest.
- **Rule 8.** No family, no correction, no alpha.

`tests/fixtures/clean_slice/exp56_leak_mini/` is a 16-case synthetic reproduction of the same leak and clone pattern, used in the unit tests.
