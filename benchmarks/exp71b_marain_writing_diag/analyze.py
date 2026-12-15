#!/usr/bin/env python3
"""Wilson 95% CIs, edge-provenance metrics, failure breakdowns, and
pre-registered paired exact McNemar + Benjamini-Hochberg (alpha=0.05) analysis
for Exp 71b.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH / "common"))
from stats import mcnemar_exact, wilson_ci  # noqa: E402

CELLS = (
    "7b__a6_strict_fixed",
    "7b__a6_lexical_prov",
    "7b__v03_count_lenient",
    "32b__a6_strict_fixed",
    "32b__a6_lexical_prov",
    "32b__v03_count_lenient",
)
METRICS = ("exact_parse", "semantic_round_trip", "heuristic_to_exact_inflation")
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


def summarize_cells(rows: list[dict]) -> dict:
    by_cell: dict[str, list[dict]] = {c: [] for c in CELLS}
    for row in rows:
        by_cell[row["cell"]].append(row)
    out = {}
    for cell in CELLS:
        got = by_cell[cell]
        n = len(got)
        if n == 0:
            out[cell] = {"n": 0, "status": "unrun_budget_ceiling"}
            continue
        cell_stats: dict = {"n": n, "status": "complete"}
        for metric in METRICS:
            k = sum(1 for r in got if r[metric])
            point, lo, hi = wilson_ci(k, n)
            cell_stats[metric] = {"k": k, "n": n, "rate": point, "wilson95": [lo, hi]}

        # Per-edge provenance metrics
        heur_gold = sum(r["heur_edges_gold"] for r in got)
        heur_infl = sum(r["heur_edges_inflated"] for r in got)
        heur_ok = sum(r["heur_edges_correct_prov"] for r in got)
        exact_gold = sum(r["exact_edges_gold"] for r in got)
        exact_ok = sum(r["exact_edges_correct_prov"] for r in got)
        tot_edges = heur_gold + exact_gold
        tot_ok = heur_ok + exact_ok

        p_hi, lo_hi, hi_hi = wilson_ci(heur_infl, heur_gold) if heur_gold else (0.0, 0.0, 0.0)
        p_ep, lo_ep, hi_ep = wilson_ci(tot_ok, tot_edges) if tot_edges else (0.0, 0.0, 0.0)
        cell_stats["per_edge_heuristic_inflation"] = {
            "k": heur_infl,
            "n": heur_gold,
            "rate": p_hi,
            "wilson95": [lo_hi, hi_hi],
        }
        cell_stats["edge_provenance_accuracy"] = {
            "k": tot_ok,
            "n": tot_edges,
            "rate": p_ep,
            "wilson95": [lo_ep, hi_ep],
        }
        cell_stats["exact_to_heuristic_deflation"] = {
            "k": sum(1 for r in got if r["exact_to_heuristic_deflation"]),
            "n": n,
        }
        cell_stats["truncations"] = sum(1 for r in got if r["truncated"])
        cell_stats["failure_breakdown"] = dict(sorted(Counter(r["failure_reason"] for r in got).items()))
        out[cell] = cell_stats
    return out


def run_family(rows: list[dict], prereg_path: Path) -> list[dict]:
    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
    family = prereg["comparisons"]["family"]
    ids = sorted({r["case_id"] for r in rows})
    grid = {(r["case_id"], r["cell"]): r for r in rows}
    present_cells = {r["cell"] for r in rows}
    raw = []
    for item in family:
        arm_a = item["arm_a"]
        arm_b = item["arm_b"]
        metric = item["metric"]
        if arm_a not in present_cells or arm_b not in present_cells:
            raw.append(
                {
                    "id": item["id"],
                    "contrast": item["contrast"],
                    "arm_a": arm_a,
                    "arm_b": arm_b,
                    "metric": metric,
                    "status": "unrun_budget_ceiling",
                    "p_value": None,
                    "q_value_completed": None,
                    "q_value_full_family": None,
                    "finding": False,
                }
            )
            continue
        a_ok = [bool(grid[(cid, arm_a)][metric]) for cid in ids]
        b_ok = [bool(grid[(cid, arm_b)][metric]) for cid in ids]
        stat = mcnemar_exact(a_ok, b_ok)
        ka = sum(a_ok)
        kb = sum(b_ok)
        raw.append(
            {
                "id": item["id"],
                "contrast": item["contrast"],
                "arm_a": arm_a,
                "arm_b": arm_b,
                "metric": metric,
                "status": "complete",
                "k_a": ka,
                "k_b": kb,
                "n": len(ids),
                "n10_a_only": stat["n10_a_only"],
                "n01_b_only": stat["n01_b_only"],
                "p_value": stat["p_value"],
            }
        )

    # BH across completed tests
    comp_idx = [i for i, t in enumerate(raw) if t["status"] == "complete"]
    if comp_idx:
        q_comp = benjamini_hochberg([raw[i]["p_value"] for i in comp_idx])
        for i, q in zip(comp_idx, q_comp):
            raw[i]["q_value_completed"] = q

    # Conservative BH across full pre-registered family (unrun tests treated as p=1.0)
    full_p = [t["p_value"] if t["status"] == "complete" else 1.0 for t in raw]
    q_full = benjamini_hochberg(full_p)
    for t, q in zip(raw, q_full):
        if t["status"] == "complete":
            t["q_value_full_family"] = q
            t["finding"] = q < ALPHA
    return raw


def analyze(rows: list[dict], prereg_path: Path) -> dict:
    return {
        "cells": summarize_cells(rows),
        "family": run_family(rows, prereg_path),
        "alpha": ALPHA,
        "correction": "BH",
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: analyze.py SCORED.jsonl OUT.json")
    rows = [json.loads(ln) for ln in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if ln.strip()]
    out = analyze(rows, HERE / "prereg.json")
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"analyzed {len(rows)} rows across {len(out['cells'])} cells, {len(out['family'])} BH tests")
