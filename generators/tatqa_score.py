"""Score TAT-QA runs with the official TAT-QA metric (tatqa_metric.TaTQAEmAndF1), restricted to the sampled questions.

Usage: external/venv/bin/python generators/tatqa_score.py CASES.jsonl RUN.jsonl [RUN.jsonl ...]
Prints, per run: exact match (official), 95% bootstrap interval, scale accuracy, tokens (mean, total),
mean wall ms, outcomes. A run that did not return counts as no prediction (0), as the official script does.
"""
import json, random, sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "external" / "tatqa"))
from tatqa_metric import TaTQAEmAndF1  # noqa: E402  (official scorer, CC BY 4.0 dataset, MIT code)

SRC = {"dev": "tatqa_dataset_dev.json", "test": "tatqa_dataset_test_gold.json"}


def gold_questions(cases):
    split = cases[0]["split"]
    data = json.load(open(Path(__file__).resolve().parent.parent / "external" / "tatqa" / SRC[split]))
    want = {c["id"] for c in cases}
    return {q["uid"]: q for ctx in data for q in ctx["questions"] if q["uid"] in want}


def score(gold, rows):
    em = TaTQAEmAndF1()
    per = []
    for uid, q in gold.items():
        r = rows.get(uid)
        pred, scale = None, ""
        if r and r["outcome"] == "returned" and r["answer"] is not None:
            pred = str(r["answer"])
            scale = "" if r["scale"] in (None, "none") else r["scale"]
        before = em._total_em
        em(ground_truth=q, prediction=pred, pred_scale=scale)
        per.append(em._total_em - before)
    return per


def main():
    cases = [json.loads(l) for l in open(sys.argv[1])]
    gold = gold_questions(cases)
    assert len(gold) == len(cases), (len(gold), len(cases))
    for path in sys.argv[2:]:
        rows = {json.loads(l)["id"]: json.loads(l) for l in open(path)}
        per = score(gold, rows)
        n = len(per)
        acc = sum(per) / n
        rng = random.Random(0)
        boots = sorted(sum(rng.choice(per) for _ in range(n)) / n for _ in range(2000))
        toks = [r["tokens"] or 0 for r in rows.values()]
        ms = [r["ms"] for r in rows.values()]
        print(json.dumps({"run": Path(path).name, "n": n, "answered": len(rows),
                          "exact_match": round(acc * 100, 1),
                          "ci95": [round(boots[49] * 100, 1), round(boots[1949] * 100, 1)],
                          "tokens_mean": round(sum(toks) / max(1, len(toks))), "tokens_total": sum(toks),
                          "ms_mean": round(sum(ms) / max(1, len(ms))),
                          "outcomes": dict(Counter(r["outcome"] for r in rows.values()))}))


if __name__ == "__main__":
    main()
