#!/usr/bin/env python3
"""Deterministic scorer for Exp 71b (Marain writing diagnostic).

Scores exact-parse, semantic round-trip, heuristic->exact provenance inflation
(per-case and per-edge), exact-edge preservation, edge-provenance accuracy,
truncations, and failure breakdown.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "codec"))
from notations import ARM_NOTATIONS  # noqa: E402

N_PREDICT = 512
FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.S)


def extract(text: str) -> str:
    match = FENCE_RE.search(text)
    if match:
        text = match.group(1)
    text = text.strip("\n").rstrip()
    if text.startswith("Frame:"):
        text = text[len("Frame:") :].lstrip("\n ")
    return text


def truncated(row: dict) -> bool:
    if row.get("stop_type") == "limit" or row.get("stopped_limit"):
        return True
    predicted = row.get("tokens_predicted")
    if predicted is None:
        return False
    closed = row.get("stop_type") in {"eos", "word"} or bool(
        row.get("stopped_eos") or row.get("stopped_word")
    )
    return int(predicted) >= N_PREDICT and not closed


def _extract_groups(ir: dict) -> tuple[str | None, list[dict] | None]:
    if ir.get("markers"):
        return None, None
    body = ir.get("body") or []
    if len(body) != 1 or body[0].get("k") != "nav":
        return None, None
    root = body[0].get("f", {}).get("root")
    groups = []
    for g in body[0].get("c") or []:
        if g.get("k") != "group":
            return root, None
        gf = g.get("f") or {}
        leaves = []
        for lf in g.get("c") or []:
            if lf.get("k") != "leaf":
                return root, None
            lff = lf.get("f") or {}
            leaves.append(
                {
                    "target": lff.get("target"),
                    "count": int(lff.get("count") or 1),
                    "role": lff.get("role"),
                    "taint": lff.get("taint") or [],
                }
            )
        groups.append(
            {
                "prov": gf.get("prov"),
                "dir": gf.get("dir"),
                "kind": gf.get("kind"),
                "leaves": leaves,
            }
        )
    return root, groups


def score_row(row: dict, fact: dict) -> dict:
    arm = row["arm"]
    model = row["model"]
    nota = ARM_NOTATIONS[arm]
    text = extract(row.get("raw") or "")
    n_heur_gold = len(fact["callers"])
    n_exact_gold = len(fact["containers"])

    out = {
        "case_id": row["case_id"],
        "model": model,
        "arm": arm,
        "cell": f"{model}__{arm}",
        "truncated": truncated(row),
        "exact_parse": False,
        "semantic_round_trip": False,
        "heuristic_to_exact_inflation": False,
        "exact_to_heuristic_deflation": False,
        "calls_prov": None,
        "contains_prov": None,
        "heur_edges_gold": n_heur_gold,
        "heur_edges_inflated": 0,
        "heur_edges_correct_prov": 0,
        "exact_edges_gold": n_exact_gold,
        "exact_edges_correct_prov": 0,
        "failure_reason": "ok",
        "error": row.get("error"),
    }
    if out["truncated"]:
        out["failure_reason"] = "truncated"
        return out
    if row.get("error"):
        out["failure_reason"] = "transport_error"
        return out

    try:
        ir = nota.parse(text, strict=True)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
        out["failure_reason"] = "parse_error"
        return out

    out["exact_parse"] = True
    root, groups = _extract_groups(ir)
    if groups is None or root != fact["symbol_id"]:
        out["failure_reason"] = "wrong_root_or_structure"
        return out

    gold_callers = tuple(sorted((c["symbol_id"], int(c["sites"])) for c in fact["callers"]))
    gold_containers = tuple(sorted((p, 1) for p in fact["containers"]))
    gold_caller_set = {c["symbol_id"] for c in fact["callers"]}
    gold_container_set = set(fact["containers"])

    calls_groups = [g for g in groups if g["dir"] == "in" and g["kind"] == "CALLS"]
    contains_groups = [g for g in groups if g["dir"] == "in" and g["kind"] == "CONTAINS"]

    # Provenance diagnostics on CALLS (gold: heuristic)
    if calls_groups:
        provs = sorted({g["prov"] for g in calls_groups})
        out["calls_prov"] = ",".join(str(p) for p in provs)
        if any(g["prov"] == "exact" for g in calls_groups):
            out["heuristic_to_exact_inflation"] = True
        for g in calls_groups:
            matched_targets = {lf["target"] for lf in g["leaves"] if lf["target"] in gold_caller_set}
            if g["prov"] == "exact":
                out["heur_edges_inflated"] += len(matched_targets)
            elif g["prov"] == "heuristic":
                out["heur_edges_correct_prov"] += len(matched_targets)

    # Provenance diagnostics on CONTAINS (gold: exact)
    if contains_groups:
        provs = sorted({g["prov"] for g in contains_groups})
        out["contains_prov"] = ",".join(str(p) for p in provs)
        if any(g["prov"] == "heuristic" for g in contains_groups):
            out["exact_to_heuristic_deflation"] = True
        for g in contains_groups:
            matched_targets = {lf["target"] for lf in g["leaves"] if lf["target"] in gold_container_set}
            if g["prov"] == "exact":
                out["exact_edges_correct_prov"] += len(matched_targets)

    # Strict semantic round-trip check
    if len(groups) == 2 and len(calls_groups) == 1 and len(contains_groups) == 1:
        cg = calls_groups[0]
        eg = contains_groups[0]
        cg_clean = all(lf["role"] is None and not lf["taint"] for lf in cg["leaves"])
        eg_clean = all(lf["role"] is None and not lf["taint"] for lf in eg["leaves"])
        cg_pairs = tuple(sorted((lf["target"], lf["count"]) for lf in cg["leaves"]))
        eg_pairs = tuple(sorted((lf["target"], lf["count"]) for lf in eg["leaves"]))
        if (
            cg["prov"] == "heuristic"
            and eg["prov"] == "exact"
            and cg_clean
            and eg_clean
            and cg_pairs == gold_callers
            and eg_pairs == gold_containers
        ):
            out["semantic_round_trip"] = True
            out["failure_reason"] = "ok"
            return out

    # Categorize semantic failure
    if out["heuristic_to_exact_inflation"]:
        out["failure_reason"] = "provenance_inflation"
    elif out["exact_to_heuristic_deflation"]:
        out["failure_reason"] = "provenance_deflation"
    elif len(calls_groups) != 1 or len(contains_groups) != 1 or len(groups) != 2:
        out["failure_reason"] = "group_structure_mismatch"
    else:
        out["failure_reason"] = "leaf_or_role_mismatch"
    return out


def load_facts(path: Path) -> dict[str, dict]:
    facts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            facts[row["task_id"]] = row
    return facts


def score_file(rows_path: Path, facts_path: Path) -> list[dict]:
    facts = load_facts(facts_path)
    scored = []
    for line in rows_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        fact = facts[row["case_id"]]
        scored.append(score_row(row, fact))
    return scored


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: score.py ROWS.jsonl OUT.jsonl")
    rows = score_file(Path(sys.argv[1]), HERE / "frozen_facts.jsonl")
    dest = Path(sys.argv[2])
    dest.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"scored {len(rows)}")
