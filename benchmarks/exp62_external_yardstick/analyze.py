#!/usr/bin/env python3
"""Wilson intervals, exact McNemar, and BH for the pre-registered Exp 62 family."""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "benchmarks"))
from common.stats import mcnemar_exact, wilson_ci  # noqa: E402

CHECKERS = [
    "shutter_rules", "scry_verify", "scry_gate_diff", "leyline_taint", "leyline_flow",
    "summonr_bug_scan", "summonr_bug_scan_tuned", "summonr_transmutation_gate", "summonr_pool_kill",
]
BASELINES = ["test_suite", "lint"]
ROWS = _REPO / "benchmarks" / "results" / "exp62_external_yardstick_rows.jsonl"
OUT = _REPO / "benchmarks" / "results" / "exp62_external_yardstick.json"


def bh(pvals: list[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: (pvals[i], i))
    q = [1.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = min(1.0, running)
    return q


def load_rows() -> list[dict]:
    return [json.loads(ln) for ln in ROWS.read_text(encoding="utf-8").splitlines() if ln.strip()]


def flags(rows: list[dict], checker: str, role: str) -> dict[str, bool]:
    return {r["case_id"]: bool(r["flagged"]) for r in rows if r["checker"] == checker and r["role"] == role}


def rate_block(rows: list[dict], checker: str, role: str) -> dict:
    subset = [r for r in rows if r["checker"] == checker and r["role"] == role]
    n = len(subset)
    k = sum(1 for r in subset if r["flagged"])
    cannot = sum(1 for r in subset if r["cannot_run"])
    p, lo, hi = wilson_ci(k, n)
    return {
        "k": k, "n": n, "cannot_run": cannot,
        "rate": p, "wilson95": [lo, hi],
    }


def exact(rows: list[dict], checker: str) -> dict:
    by_case: dict[str, dict] = {}
    for r in rows:
        if r["checker"] == checker:
            by_case[r["case_id"]] = r
    n = len(by_case)
    correct = 0
    for r in by_case.values():
        want = r["role"] == "positive"
        if bool(r["flagged"]) == want:
            correct += 1
    p, lo, hi = wilson_ci(correct, n)
    return {"k": correct, "n": n, "rate": p, "wilson95": [lo, hi]}


def main() -> int:
    rows = load_rows()
    cases = [json.loads(ln) for ln in (_PKG / "cases.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    n_pos = sum(1 for c in cases if c["role"] == "positive")
    n_eff = len({c["template_id"] for c in cases})
    pre = json.loads((_PKG / "prereg.json").read_text(encoding="utf-8"))
    family = pre["comparisons"]["family"]
    tests = []
    pvals = []
    for spec in family:
        kind = "catch" if spec["id"].startswith("catch_") else "far"
        baseline = spec["id"].rsplit("_vs_", 1)[1]
        checker_name = spec["id"][len(kind) + 1: spec["id"].rfind("_vs_")]
        role = "positive" if kind == "catch" else "control"
        a = flags(rows, baseline, role)
        b = flags(rows, checker_name, role)
        ids = sorted(set(a) & set(b))
        paired = mcnemar_exact([a[i] for i in ids], [b[i] for i in ids])
        # mcnemar_exact treats the second sequence as B. n01 = A false, B true.
        b_only = int(paired["n01_b_only"])
        a_only = int(paired["n10_a_only"])
        if kind == "catch":
            direction_ok = b_only > a_only
        else:
            direction_ok = a_only > b_only
        tests.append({
            "id": spec["id"],
            "checker": checker_name,
            "baseline": baseline,
            "metric": spec["metric"],
            "n": len(ids),
            "baseline_only": a_only,
            "checker_only": b_only,
            "p_value": paired["p_value"],
            "direction_ok": direction_ok,
        })
        pvals.append(float(paired["p_value"]))
    qs = bh(pvals) if pvals else []
    for test, q in zip(tests, qs):
        test["q"] = q
        test["survives"] = bool(test["direction_ok"] and q < 0.05)
    by_checker: dict[str, list[dict]] = defaultdict(list)
    for test in tests:
        by_checker[test["checker"]].append(test)
    headlines = []
    for checker in CHECKERS:
        group = by_checker[checker]
        finding = len(group) == 4 and all(t["survives"] for t in group)
        headlines.append({
            "checker": checker,
            "finding": finding,
            "verdict": "finding" if finding else "null",
            "catch": rate_block(rows, checker, "positive"),
            "false_alarm": rate_block(rows, checker, "control"),
            "exact_accuracy": exact(rows, checker),
        })
    baselines = {
        name: {
            "catch": rate_block(rows, name, "positive"),
            "false_alarm": rate_block(rows, name, "control"),
            "exact_accuracy": exact(rows, name),
        }
        for name in BASELINES
    }
    classes: dict[str, int] = defaultdict(int)
    langs: dict[str, int] = defaultdict(int)
    repos: dict[str, int] = defaultdict(int)
    test_only = 0
    for case in cases:
        if case["role"] != "positive":
            continue
        classes[case["bug_class"]] += 1
        langs[case["language"]] += 1
        repos[case["repo"]] += 1
        test_only += int(bool(case["test_only"]))
    summary = {
        "experiment": "exp62_external_yardstick",
        "model": "none",
        "n": len(cases),
        "n_eff": n_eff,
        "n_positives": n_pos,
        "n_controls": len(cases) - n_pos,
        "overlap": 0,
        "languages": dict(langs),
        "bug_class_from_revert_message": dict(classes),
        "test_only_positives": test_only,
        "repos": dict(repos),
        "baselines": baselines,
        "checkers": headlines,
        "family": tests,
        "primary": "exact_accuracy, descriptive, no model contrast",
        "alpha": 0.05,
    }
    OUT.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"n": summary["n"], "n_eff": n_eff, "verdicts": {h["checker"]: h["verdict"] for h in headlines}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
