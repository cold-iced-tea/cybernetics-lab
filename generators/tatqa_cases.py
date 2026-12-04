"""TAT-QA arithmetic questions as Summonr benchmark cases.

Usage: tatqa_cases.py SPLIT N SEED > cases/tatqa-SPLIT.jsonl
  SPLIT: dev (tatqa_dataset_dev.json) or test (tatqa_dataset_test_gold.json)
  N:     sample size (questions with answer_type == "arithmetic"); 0 = all

Source: TAT-QA (Zhu et al., ACL 2021), CC BY 4.0, https://github.com/NExTplusplus/TAT-QA
The sample is drawn with random.Random(SEED) from the arithmetic questions in file order, before any run.
"""
import hashlib, json, random, sys
from pathlib import Path

SRC = {"dev": "tatqa_dataset_dev.json", "test": "tatqa_dataset_test_gold.json"}


def render(ctx):
    rows = [" | ".join(c.strip() for c in r) for r in ctx["table"]["table"]]
    paras = sorted(ctx["paragraphs"], key=lambda p: p["order"])
    return "TABLE\n" + "\n".join(rows) + "\n\nTEXT\n" + "\n".join(f"[{p['order']}] {p['text']}" for p in paras)


def main():
    split, n, seed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    path = Path(__file__).resolve().parent.parent / "external" / "tatqa" / SRC[split]
    raw = path.read_bytes()
    data = json.loads(raw)
    items = []
    for ctx in data:
        context = render(ctx)
        for q in ctx["questions"]:
            if q.get("answer_type") != "arithmetic":
                continue
            items.append({"id": q["uid"], "split": split, "question": q["question"], "context": context,
                          "gold_answer": q["answer"], "gold_scale": q["scale"], "answer_from": q["answer_from"],
                          "derivation": q.get("derivation", ""), "source_sha256": hashlib.sha256(raw).hexdigest(),
                          "seed": seed, "generator": "tatqa_cases.py v1"})
    if n:
        items = random.Random(seed).sample(items, n)
    for it in items:
        print(json.dumps(it))


if __name__ == "__main__":
    main()
