"""Sample single-answer cases into one herd answer task. The key never enters the prompt.
Usage: make_batch.py CASES.jsonl BATCH_ID N SEED"""
import json, random, sys
from pathlib import Path
cases = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
bid, n, seed = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
pool = [c for c in cases if isinstance(c["answer"], str)]
pick = random.Random(seed).sample(pool, n)
d = Path("batches") / bid; d.mkdir(parents=True, exist_ok=True)
qs = "\n".join(f"Q{i+1}: {c['question']}" for i, c in enumerate(pick))
(d / "prompt.txt").write_text(
    "Read-only; edit no files. Answer from the Summonr source (src/grammar.rs). "
    "Give one line per question, exactly `Qn: <answer>` with the bare answer and no other text.\n" + qs)
(d / "key.txt").write_text("".join(f"Q{i+1}: {c['answer']}\n" for i, c in enumerate(pick)))
(d / "cases.json").write_text(json.dumps([c["id"] for c in pick]))
print(d)
