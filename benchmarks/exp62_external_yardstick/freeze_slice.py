#!/usr/bin/env python3
"""Write the clean-slice pre-registration from mined cases. Does not run checkers."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "bin"))
from check_clean_slice import template_id  # noqa: E402
from mine_pairs import RUBRIC, TUNE_FILES  # noqa: E402

CHECKERS = [
    "shutter_rules",
    "scry_verify",
    "scry_gate_diff",
    "scry_residual",
    "leyline_taint",
    "leyline_flow",
    "summonr_bug_scan",
    "summonr_bug_scan_tuned",
    "summonr_transmutation_gate",
    "summonr_pool_kill",
]
BASELINES = ["test_suite", "lint"]

TUNE_SPECS = [
    {"path": "../bug_corpus/splits/tune.jsonl", "id_field": "bug_id", "source_id_field": "bug_id"},
    {"path": "../bug_corpus/shards/exp55_redteam_32b_tune.jsonl", "id_field": "bug_id", "source_id_field": "bug_id"},
    {"path": "../exp56_scaling_law/frozen_tune_120.json", "id_field": "case_id", "source_id_field": "source_bug_id", "prompt_field": "arm_b_prompt"},
    {"path": "../exp56_scaling_law/teacher_traces_qwen2.5-32b-bf16_tune.jsonl", "id_field": "case_id", "source_id_field": "source_bug_id", "prompt_field": "prompt"},
    {"path": "../exp57_native_marain/train_sft_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
    {"path": "../exp57_native_marain/train_grpo_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
    {"path": "../exp58_antibody_grpo/train_sft_exp58_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
    {"path": "../exp58_antibody_grpo/train_grpo_exp58_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
    {"path": "../adaptive_immunity/train_grpo_antibody_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
]


def family() -> list[dict[str, str]]:
    out = []
    for checker in CHECKERS:
        for baseline in BASELINES:
            out.append({
                "id": f"catch_{checker}_vs_{baseline}",
                "contrast": f"{checker} catch rate higher than {baseline} on positives",
                "metric": "catch_rate",
                "direction": "checker_higher",
            })
            out.append({
                "id": f"far_{checker}_vs_{baseline}",
                "contrast": f"{checker} false-alarm rate lower than {baseline} on clean controls",
                "metric": "false_alarm_rate",
                "direction": "checker_lower",
            })
    return out


def prereg(n: int, n_eff: int) -> dict:
    return {
        "contract": "clean-slice/v1",
        "run_id": "exp62-external-yardstick",
        "note": (
            "No model is called. The packet arm is the case diff under a shared rubric, "
            "not a prompt sent to a model. Exact accuracy is the contract primary and is "
            "descriptive per checker. The inferential family is catch rate and false-alarm "
            "rate against the two baselines. A checker is a finding only when all four of "
            "its contrasts survive Benjamini-Hochberg at q < 0.05 in the pre-registered "
            "direction. Otherwise it is a null. cluster_by is not set."
        ),
        "cases": {
            "path": "cases.jsonl",
            "layout": "wide",
            "id_field": "case_id",
            "label_field": "gold",
            "source_id_field": "source_bug_id",
        },
        "labels": ["BUG", "CLEAN"],
        "answer_options": ["BUG", "CLEAN"],
        "arms": {
            "packet": {
                "prompt_field": "prompt",
                "rubric": "rubric.txt",
                "scoring": {"correct": "verdict == label", "abstain_counts_as": "incorrect"},
                "treatment_lines": [],
            }
        },
        "payload_regions": [["<<<DIFF_START>>>\n", "\n<<<DIFF_END>>>"]],
        "label_derived_fields": ["bug_class"],
        "metrics": {"primary": ["exact_accuracy"], "secondary": ["catch_rate", "false_alarm_rate"]},
        "shutter": {
            "field": "shutter_settled",
            "reported_separately": True,
            "primary_excludes_shutter": True,
        },
        "n": n,
        "n_eff": n_eff,
        "holdout_overlap": 0,
        "tune_sources": TUNE_SPECS,
        "slice_manifest": "slice_manifest.json",
        "comparisons": {"correction": "BH", "alpha": 0.05, "family": family()},
        "decision_rule": {
            "finding": "all four family rows for that checker have q < 0.05 and the pre-registered direction",
            "else": "null",
            "cannot_run": "counts as not flagged, stays in the denominator, and is reported beside the rate. scry_residual abstentions are the exception: they leave the catch and false-alarm denominators and have their own Wilson rate. A scry_residual harness error is excluded from those rates and counted.",
            "no_model": True,
            "scry_residual_forecast": (
                "Tokens come from the commit subject and body only. A token is a forecast file when it is a "
                "case-sensitive repo-relative path that exists as a blob at the parent or at the commit. No globs, "
                "no absolute paths, no .. segments. A basename with no slash counts only when exactly one file "
                "changed by that commit has that basename. More than 64 matches abstains and is not truncated. "
                "Zero matches abstains. The largest changed file is not used. invariants is empty."
            ),
            "scry_residual_scoring": (
                "exit 0 is CLEAN. exit 1 with vacuous false and surprise non-empty is BUG. "
                "exit 1 with vacuous true is an abstention. exit 3 is an abstention. "
                "exit 2, any other exit, unparseable output, and a harness timeout are harness errors. "
                "A missing residual binary abstains every case and is not reimplemented."
            ),
            "scry_residual_verdict": (
                "Kill if the positive catch rate is not strictly above the control false-alarm rate, "
                "or if the median residual total time is not strictly below the median full re-scan. "
                "Else strip if the median residual total time is strictly above the median blind diff. "
                "Else keep. Equal rates and equal medians do not pass. "
                "Samples are the yardstick cases that invoked scry residual, and summonr's last 50 first-parent "
                "commits on master, jobs 4. A missing sample fails the speed test closed. "
                "largest_file_fallback is a secondary forecast of the single largest changed file and is not in the family."
            ),
        },
        "tools": {
            "shutter_rules": "installed concent-shutter-prep ritual; caught when injection_detected is true",
            "scry_verify": "scry verify on a gate file changed by the commit; no gate file means cannot_run",
            "scry_gate_diff": "scry digest check-diff --commits 1 --base parent; hard-gate failure (exit 1, ok false) is a flag",
            "scry_residual": "scry residual --forecast FORECAST.json --head COMMIT -j 4. Forecast schema efference-forecast/1 with empty invariants. Primary catch and false-alarm rates use only decided cases. A missing pinned binary abstains every case.",
            "leyline_taint": "leyline index quarantine bit on a Rust or Python file the commit touches, higher than the parent. The index is cached per commit. More than 1200 such files, or an index over 90s, is cannot_run",
            "leyline_flow": "leyline ref from a touched file to a quarantined node, higher than the parent. Same index and the same cannot_run rule as leyline_taint",
            "summonr_bug_scan": "installed bug-scan ritual on the checkout; a hit on a line the commit added",
            "summonr_bug_scan_tuned": "installed bug-scan-tuned ritual, same hit rule; it was tuned on summonr and scry, which this slice excludes",
            "summonr_transmutation_gate": "installed gate takes tune-split basis points, not a diff; cannot_run on every case; not fed invented numbers",
            "summonr_pool_kill": "installed pools kill stops a spending pool; cannot_run on every case; not invoked",
            "test_suite": "repo suite fails at the bug commit and passes on the parent or the revert. Cargo may fetch crates. A timeout, or a compile or environment failure that never prints a test result, is cannot_run. Pytest with no passed and no failed count is cannot_run",
            "lint": "ruff --isolated on added Python lines and cargo clippy on the package with the most added Rust lines. A diagnostic on an added line is a flag. Clippy may fetch crates. If every applicable tool cannot run, the case is cannot_run. No added source line is not a flag",
        },
        "tune_files_expected": [str(p.relative_to(_REPO)) for p in TUNE_FILES],
    }


def payload_template(prompt: str) -> str:
    start = "<<<DIFF_START>>>\n"
    end = "\n<<<DIFF_END>>>"
    i = prompt.find(start)
    j = prompt.find(end, i + len(start))
    if i < 0 or j < 0:
        raise SystemExit("case prompt is missing the diff fence")
    return template_id(prompt[i + len(start):j])


def main() -> int:
    rows = [json.loads(ln) for ln in (_PKG / "cases.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not rows:
        raise SystemExit("no cases")
    tids = [payload_template(r["prompt"]) for r in rows]
    if len(set(tids)) != len(rows):
        raise SystemExit(f"template collision in payload: {len(set(tids))} unique of {len(rows)}")
    if any(r["template_id"] != t for r, t in zip(rows, tids)):
        raise SystemExit("stored template_id does not match the payload the checker will hash")
    n = len(rows)
    (_PKG / "rubric.txt").write_text(RUBRIC, encoding="utf-8")
    pre = prereg(n, n)
    (_PKG / "prereg.json").write_text(json.dumps(pre, indent=1) + "\n", encoding="utf-8")
    pin = subprocess.run(
        [sys.executable, str(_REPO / "bin" / "check_clean_slice.py"), "pin", str(_PKG / "prereg.json")],
        cwd=_REPO, capture_output=True, text=True,
    )
    if pin.returncode != 0:
        sys.stderr.write(pin.stderr + pin.stdout)
        return pin.returncode
    dry = subprocess.run(
        [sys.executable, str(_REPO / "bin" / "check_clean_slice.py"), "check",
         str(_PKG / "prereg.json"), "--allow-uncommitted", "--json"],
        cwd=_REPO, capture_output=True, text=True,
    )
    sys.stdout.write(dry.stdout)
    if dry.returncode != 0:
        sys.stderr.write(dry.stderr)
    return dry.returncode


if __name__ == "__main__":
    raise SystemExit(main())
