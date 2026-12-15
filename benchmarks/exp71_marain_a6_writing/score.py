#!/usr/bin/env python3
"""Deterministic exact-parse and semantic round-trip scorer.

A model is not the judge. Exact-parse is the notation's strict parser on the
complete generation. A length-truncated generation fails both rates. Semantic
round-trip compares the parsed caller facts with the frozen leyline record.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "codec"))
from a6 import A6  # noqa: E402
from candidates import A1  # noqa: E402

N_PREDICT = 700
FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.S)


def notation_for(arm: str):
    if arm.startswith("a6_"):
        return A6
    if arm.startswith("v03_"):
        return A1
    raise KeyError(arm)


def extract(text: str) -> str:
    match = FENCE_RE.search(text)
    if match:
        text = match.group(1)
    text = text.strip("\n").rstrip()
    if text.startswith("Frame:"):
        text = text[len("Frame:") :].lstrip("\n ")
    return text


def truncated(row: dict) -> bool:
    """Length stop. On llama.cpp b13304 the length stop is stop_type 'limit'.

    The response field named truncated was false on a limit stop during the
    pre-spend probe, so it is not the rule.
    """
    if row.get("stop_type") == "limit" or row.get("stopped_limit"):
        return True
    predicted = row.get("tokens_predicted")
    if predicted is None:
        return False
    closed = row.get("stop_type") in {"eos", "word"} or bool(row.get("stopped_eos") or row.get("stopped_word"))
    return int(predicted) >= N_PREDICT and not closed


def _leaf_pairs(node: dict) -> list[tuple[str, int]] | None:
    if node.get("markers"):
        return None
    body = node.get("body") or []
    if len(body) != 1 or body[0].get("k") != "nav":
        return None
    root = body[0].get("f", {}).get("root")
    kids = body[0].get("c") or []
    if len(kids) != 1 or kids[0].get("k") != "group":
        return None
    fields = kids[0].get("f") or {}
    if fields.get("prov") != "heuristic" or fields.get("dir") != "in" or fields.get("kind") != "CALLS":
        return None
    pairs = []
    for leaf in kids[0].get("c") or []:
        if leaf.get("k") != "leaf":
            return None
        got = leaf.get("f") or {}
        if got.get("role") is not None:
            return None
        if got.get("taint") not in (None, [], ()):
            return None
        pairs.append((got.get("target"), int(got.get("count") or 1)))
    return [(root, tuple(sorted(pairs)))]


def semantic_match(ir: dict, fact: dict) -> bool:
    parsed = _leaf_pairs(ir)
    if parsed is None:
        return False
    root, pairs = parsed[0]
    if root != fact["symbol_id"]:
        return False
    gold = tuple(sorted((c["symbol_id"], int(c["sites"])) for c in fact["callers"]))
    return pairs == gold


def score_row(row: dict, fact: dict) -> dict:
    nota = notation_for(row["arm"])
    text = extract(row.get("raw") or "")
    out = {
        "case_id": row["case_id"],
        "arm": row["arm"],
        "truncated": truncated(row),
        "exact_parse": False,
        "semantic_round_trip": False,
        "error": row.get("error"),
    }
    if out["truncated"] or row.get("error"):
        return out
    try:
        ir = nota.parse(text)
    except Exception as exc:  # parser rejects non-frames
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return out
    out["exact_parse"] = True
    out["semantic_round_trip"] = semantic_match(ir, fact)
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
