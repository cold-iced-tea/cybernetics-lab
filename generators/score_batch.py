"""Score an answer per question against a batch key and append the result to runs/.
Usage: score_batch.py BATCH_ID AGENT MODEL ANSWER_FILE"""
import json, re, sys, time
from pathlib import Path
bid, agent, model, ans_file = sys.argv[1:5]
d = Path("batches") / bid
def parse(text):
    return {m[1]: m[2].strip().strip("`") for m in re.finditer(r"^\s*(?:[•●○▸>*\-]\s*)?Q(\d+):\s*(.*?)\s*$", text, re.M)}
key, got = parse((d / "key.txt").read_text()), parse(Path(ans_file).read_text())
ids = json.loads((d / "cases.json").read_text())
rows = [dict(case=ids[int(q) - 1], expected=key[q], got=got.get(q), correct=got.get(q) == key[q])
        for q in sorted(key, key=int)]
rec = dict(batch=bid, agent=agent, model=model, ts=time.time(),
           correct=sum(r["correct"] for r in rows), total=len(rows), cases=rows)
with open("runs/grammar-facts.jsonl", "a") as f: f.write(json.dumps(rec) + "\n")
print(f"{bid} {agent} ({model}): {rec['correct']}/{rec['total']}")
for r in rows:
    if not r["correct"]: print(f"  ✕ {r['case']}: expected {r['expected']!r} got {r['got']!r}")
