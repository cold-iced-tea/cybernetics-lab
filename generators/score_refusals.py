"""Run receipt-total on the doctored receipts (and a matched sample of honest ones) and score refusals.

An assay cannot expect a refusal (gap: no expected-failure outcome), so this runs each case with
`run --wait --json` on the lab core and reads the outcome.

Usage: score_refusals.py RITUAL OUT.json [N_HONEST]
Correct: doctored -> status failed with the subtotal mismatch message; honest -> returned.
"""
import json, subprocess, sys

ritual, out = sys.argv[1], sys.argv[2]
n_honest = int(sys.argv[3]) if len(sys.argv) > 3 else 20
cases = [json.loads(l) for l in open("cases/receipts.jsonl")]
doctored = [c for c in cases if c["expect_refusal"]]
honest = [c for c in cases if c["family"] == "plain"][:n_honest]
rows = []
for c in doctored + honest:
    p = subprocess.run(["./lab.sh", "run", ritual, "--arg", "text=" + c["text"], "--wait", "--json"],
                       capture_output=True, text=True)
    try:
        env = json.loads(p.stdout)
    except json.JSONDecodeError:
        env = {"ok": False, "error": {"message": p.stderr[-300:]}}
    data = env.get("data") or {}
    status = data.get("outcome") or data.get("status") or ("error" if not env.get("ok") else "?")
    text = json.dumps(env)
    refused = "do not add up" in text
    ok = refused if c["expect_refusal"] else (status == "returned")
    rows.append({"id": c["id"], "expect_refusal": c["expect_refusal"], "status": status, "refused": refused, "correct": ok})
    print(c["id"], status, "refused" if refused else "", "OK" if ok else "MISS", flush=True)
summary = {
    "ritual": ritual,
    "doctored_refused": sum(r["correct"] for r in rows if r["expect_refusal"]), "doctored": len(doctored),
    "honest_returned": sum(r["correct"] for r in rows if not r["expect_refusal"]), "honest": len(honest),
}
json.dump({"summary": summary, "rows": rows}, open(out, "w"), indent=1)
print(json.dumps(summary))
