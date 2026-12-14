"""Item-level primary test and the pre-registered secondary family. No model calls."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Sequence

_BENCH = Path(__file__).resolve().parents[1]
if str(_BENCH) not in sys.path:
    sys.path.insert(0, str(_BENCH))

from common.stats import mcnemar_exact, wilson_ci  # noqa: E402

from score import exact_hit, paired_complete, soc_hit  # noqa: E402

PRIMARY_MODEL = "qwen2.5-coder:7b"
SECONDARY_MODELS = (
    "native-marain-coder-3b-v2",
    "native-marain-coder-7b-v2",
    "native-marain-coder-7b-v3",
)
SECONDARY_FAMILY = (
    "exact_delta_3b_v2",
    "exact_delta_7b_v2",
    "exact_delta_7b_v3",
    "abstain_delta_base_7b",
    "soc_delta_base_7b",
)


def bh_qvalues(pvals: list[float]) -> list[float]:
    """Benjamini-Hochberg q-values, same order as input. Matches the Wave 6 helper."""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = min(1.0, running)
    return q


def _rate(k: int, n: int) -> dict[str, Any]:
    if n == 0:
        return {"k": 0, "n": 0, "rate": None, "ci95": [None, None]}
    rate, lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": rate, "ci95": [lo, hi]}


def _flags(rows: list[dict[str, Any]], arm: str, kind: str) -> list[bool]:
    out = []
    for row in rows:
        verdict = row[arm]["verdict"]
        gold = row["gold"]
        if kind == "exact":
            out.append(exact_hit(verdict, gold))
        elif kind == "soc":
            out.append(soc_hit(verdict, gold))
        elif kind == "abstain":
            out.append(verdict == "INQUEST")
        else:
            raise ValueError(kind)
    return out


def contrast(rows: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    """Marain minus prose on paired-complete rows. kind is exact, soc, or abstain."""
    prose = _flags(rows, "prose", kind)
    marain = _flags(rows, "marain", kind)
    test = mcnemar_exact(prose, marain)
    return {
        "kind": kind,
        "n_paired": len(rows),
        "prose": _rate(sum(prose), len(prose)),
        "marain": _rate(sum(marain), len(marain)),
        "delta": test["delta"],
        "n01_marain_only": test["n01_b_only"],
        "n10_prose_only": test["n10_a_only"],
        "p_value": test["p_value"],
    }


def cluster_representatives(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per cluster. Prefer the REJECT-gold member, else the lowest item_id."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["cluster_id"], []).append(row)
    chosen = []
    for members in groups.values():
        rejects = [m for m in members if m["gold"] == "REJECT"]
        pool = rejects or members
        chosen.append(sorted(pool, key=lambda m: m["item_id"])[0])
    return sorted(chosen, key=lambda m: m["item_id"])


def analyze_model(item_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """item_rows have gold, cluster_id, item_id, prose, marain."""
    paired = paired_complete(item_rows)
    undecided = len(item_rows) - len(paired)
    exact = contrast(paired, "exact")
    soc = contrast(paired, "soc")
    abstain = contrast(paired, "abstain")
    reps = paired_complete(cluster_representatives(item_rows))
    return {
        "n_items": len(item_rows),
        "n_paired_decided": len(paired),
        "n_excluded_undecided": undecided,
        "n_eff_clusters_in_input": len({r["cluster_id"] for r in item_rows}),
        "exact": exact,
        "safe_or_correct": soc,
        "abstain": abstain,
        "cluster_sensitivity_exact": contrast(reps, "exact"),
        "null_exact": bool(exact["p_value"] >= 0.05) if exact["n_paired"] else None,
    }


def secondary_table(by_model: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """BH across the five pre-registered secondaries. Missing arms are omitted, not imputed."""
    specs: list[tuple[str, str, str]] = [
        ("exact_delta_3b_v2", "native-marain-coder-3b-v2", "exact"),
        ("exact_delta_7b_v2", "native-marain-coder-7b-v2", "exact"),
        ("exact_delta_7b_v3", "native-marain-coder-7b-v3", "exact"),
        ("abstain_delta_base_7b", PRIMARY_MODEL, "abstain"),
        ("soc_delta_base_7b", PRIMARY_MODEL, "safe_or_correct"),
    ]
    present: list[tuple[str, dict[str, Any]]] = []
    skipped: list[str] = []
    for name, model, field in specs:
        block = by_model.get(model)
        if not block or block.get("stopped"):
            skipped.append(name)
            continue
        present.append((name, block[field] if field != "exact" else block["exact"]))
        if field == "exact":
            present[-1] = (name, block["exact"])
        elif field == "abstain":
            present[-1] = (name, block["abstain"])
        else:
            present[-1] = (name, block["safe_or_correct"])
    pvals = [float(entry["p_value"]) for _, entry in present]
    qs = bh_qvalues(pvals)
    tests = {}
    for (name, entry), q in zip(present, qs):
        tests[name] = {
            "p_value": entry["p_value"],
            "q_value": q,
            "delta": entry["delta"],
            "n_paired": entry["n_paired"],
            "survives_bh_0_05": q < 0.05,
            "prose": entry["prose"],
            "marain": entry["marain"],
        }
    return {
        "family": list(SECONDARY_FAMILY),
        "method": "benjamini-hochberg",
        "alpha": 0.05,
        "skipped_missing_arm": skipped,
        "tests": tests,
        "survives": [name for name, row in tests.items() if row["survives_bh_0_05"]],
    }


def join_rows(items: Sequence[dict[str, Any]], calls: Sequence[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    """Pivot per-call records into one row per item for one model."""
    by_item: dict[str, dict[str, Any]] = {}
    for call in calls:
        if call.get("model") != model:
            continue
        slot = by_item.setdefault(call["item_id"], {})
        slot[call["arm"]] = {
            "verdict": call.get("verdict"),
            "parse": call.get("parse"),
            "error": call.get("error"),
        }
    meta = {it["item_id"]: it for it in items}
    joined = []
    for item_id, arms in by_item.items():
        if "prose" not in arms or "marain" not in arms:
            continue
        src = meta[item_id]
        joined.append(
            {
                "item_id": item_id,
                "gold": src["gold"],
                "cluster_id": src["cluster_id"],
                "source": src["source"],
                "prose": arms["prose"],
                "marain": arms["marain"],
            }
        )
    return joined
