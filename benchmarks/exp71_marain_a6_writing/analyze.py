#!/usr/bin/env python3
"""Wilson intervals, six exact McNemar tests, and Benjamini-Hochberg decisions."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
sys.path.insert(0, str(LAB / "common"))
from stats import mcnemar_exact, wilson_ci  # noqa: E402

ARMS = ("a6_constrained", "a6_free", "v03_constrained", "v03_free")
METRICS = ("exact_parse", "semantic_round_trip")
FAMILY = (
    ("a6_constrained_vs_a6_free_exact_parse", "a6_constrained", "a6_free", "exact_parse"),
    ("a6_constrained_vs_a6_free_semantic_round_trip", "a6_constrained", "a6_free", "semantic_round_trip"),
    ("a6_constrained_vs_v03_constrained_exact_parse", "a6_constrained", "v03_constrained", "exact_parse"),
    ("a6_constrained_vs_v03_constrained_semantic_round_trip", "a6_constrained", "v03_constrained", "semantic_round_trip"),
    ("v03_constrained_vs_v03_free_exact_parse", "v03_constrained", "v03_free", "exact_parse"),
    ("v03_constrained_vs_v03_free_semantic_round_trip", "v03_constrained", "v03_free", "semantic_round_trip"),
)
ALPHA = 0.05


def benjamini_hochberg(p_values: list[float]) -> list[float]:
    m = len(p_values)
    order = sorted(range(m), key=lambda i: (p_values[i], i))
    raw = [p_values[i] * m / (rank + 1) for rank, i in enumerate(order)]
    mono = [0.0] * m
    mono[-1] = min(1.0, raw[-1])
    for rank in range(m - 2, -1, -1):
        mono[rank] = min(raw[rank], mono[rank + 1])
    q = [0.0] * m
    for rank, i in enumerate(order):
        q[i] = min(1.0, mono[rank])
    return q


def rates(rows: list[dict]) -> dict:
    by_arm: dict[str, list[dict]] = {arm: [] for arm in ARMS}
    for row in rows:
        by_arm[row["arm"]].append(row)
    out = {}
    for arm in ARMS:
        got = by_arm[arm]
        n = len(got)
        out[arm] = {}
        for metric in METRICS:
            k = sum(1 for r in got if r[metric])
            point, lo, hi = wilson_ci(k, n)
            out[arm][metric] = {
                "k": k,
                "n": n,
                "rate": point,
                "wilson95": [lo, hi],
            }
    return out


def tests(rows: list[dict]) -> list[dict]:
    ids = sorted({r["case_id"] for r in rows})
    grid = {(r["case_id"], r["arm"]): r for r in rows}
    raw = []
    for test_id, arm_a, arm_b, metric in FAMILY:
        a_ok = [bool(grid[(cid, arm_a)][metric]) for cid in ids]
        b_ok = [bool(grid[(cid, arm_b)][metric]) for cid in ids]
        stat = mcnemar_exact(a_ok, b_ok)
        ka = sum(a_ok)
        kb = sum(b_ok)
        raw.append(
            {
                "id": test_id,
                "arm_a": arm_a,
                "arm_b": arm_b,
                "metric": metric,
                "k_a": ka,
                "k_b": kb,
                "n": len(ids),
                "n10_a_only": stat["n10_a_only"],
                "n01_b_only": stat["n01_b_only"],
                "p_value": stat["p_value"],
                "point_estimate_a_higher": ka > kb,
            }
        )
    q_values = benjamini_hochberg([t["p_value"] for t in raw])
    for test, q in zip(raw, q_values):
        test["q_value"] = q
        test["finding"] = q < ALPHA
        test["point_estimate_pass"] = bool(test["point_estimate_a_higher"] and not test["finding"])
    return raw


def analyze(rows: list[dict]) -> dict:
    return {"arms": rates(rows), "family": tests(rows), "alpha": ALPHA, "correction": "BH"}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: analyze.py SCORED.jsonl OUT.json")
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    Path(sys.argv[2]).write_text(json.dumps(analyze(rows), indent=1) + "\n", encoding="utf-8")
    print(f"analyzed {len(rows)}")
