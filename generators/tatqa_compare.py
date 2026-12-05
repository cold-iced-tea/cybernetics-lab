"""Paired comparison of TAT-QA runs on the same questions (official exact match per question).

Usage: tatqa_compare.py CASES.jsonl BASE.jsonl OTHER.jsonl [OTHER.jsonl ...]
For each OTHER vs BASE: both-right, base-only, other-only, both-wrong, exact two-sided McNemar p,
and accuracy split by where the answer comes from (table / text / table-text) and by gold scale.
Only questions present in every run are compared.
"""
import json
import sys
from math import comb
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tatqa_score import gold_questions, score  # noqa: E402


def load(path):
    return {r["id"]: r for r in (json.loads(l) for l in open(path))}


def mcnemar(b, c):
    n, k = b + c, min(b, c)
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def main():
    cases = [json.loads(l) for l in open(sys.argv[1])]
    runs = [(Path(p).stem, load(p)) for p in sys.argv[2:]]
    common = set.intersection(*(set(r) for _, r in runs))
    cases = [c for c in cases if c["id"] in common]
    gold = gold_questions(cases)
    order = list(gold)
    right = {name: dict(zip(order, score(gold, rows))) for name, rows in runs}
    meta = {c["id"]: c for c in cases}
    base = runs[0][0]
    out = {"n": len(order), "accuracy": {}, "by_source": {}, "by_scale": {}, "paired": []}
    for name, _ in runs:
        out["accuracy"][name] = round(100 * sum(right[name].values()) / len(order), 1)
        for field, key in (("answer_from", "by_source"), ("gold_scale", "by_scale")):
            groups = {}
            for uid in order:
                groups.setdefault(meta[uid][field] or "none", []).append(right[name][uid])
            out[key].setdefault(name, {g: f"{100 * sum(v) / len(v):.1f} ({len(v)})" for g, v in sorted(groups.items())})
    for name, _ in runs[1:]:
        a, o = right[base], right[name]
        both = sum(1 for u in order if a[u] and o[u])
        b_only = sum(1 for u in order if a[u] and not o[u])
        o_only = sum(1 for u in order if o[u] and not a[u])
        out["paired"].append({"base": base, "other": name, "both_right": both, "base_only": b_only,
                              "other_only": o_only, "both_wrong": len(order) - both - b_only - o_only,
                              "mcnemar_p": float(f"{mcnemar(b_only, o_only):.2g}")})
    print(json.dumps(out, indent=1))


main()
