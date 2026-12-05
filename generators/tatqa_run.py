"""Run one TAT-QA ritual over a case file through Summonr, one `run --wait --json` per case. Resumable.

Usage: tatqa_run.py RITUAL CASES.jsonl OUT.jsonl
Each output row: {id, ritual, outcome, answer, scale, expression, tokens, requests, ms, error, summon}
"""
import json, os, subprocess, sys, time

ritual, cases_path, out_path = sys.argv[1:4]
done = set()
if os.path.exists(out_path):
    done = {json.loads(l)["id"] for l in open(out_path)}
cases = [json.loads(l) for l in open(cases_path)]
with open(out_path, "a") as out:
    for i, c in enumerate(cases):
        if c["id"] in done:
            continue
        t0 = time.time()
        p = subprocess.run(["./lab.sh", "run", ritual, "--arg", "question=" + c["question"],
                            "--arg", "context=" + c["context"], "--wait", "--json"],
                           capture_output=True, text=True)
        ms = int((time.time() - t0) * 1000)
        try:
            env = json.loads(p.stdout)
        except json.JSONDecodeError:
            env = {"error": {"message": (p.stderr or p.stdout)[-300:]}}
        d = env.get("data") or {}
        res = d.get("result") or {}
        err = d.get("error") or (env.get("error") or {}).get("message")
        row = {"id": c["id"], "ritual": ritual, "outcome": d.get("outcome"), "answer": res.get("answer"),
               "scale": res.get("scale"), "expression": res.get("expression"), "tokens": d.get("tokens"),
               "requests": d.get("requests"), "ms": ms, "error": err, "summon": d.get("id")}
        out.write(json.dumps(row) + "\n")
        out.flush()
        print(f"{i + 1}/{len(cases)} {c['id'][:8]} {row['outcome']} {row['answer']} {row['scale']} tok={row['tokens']}",
              flush=True)
