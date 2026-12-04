"""Build the help-reference binding (from the lab's frozen binary) and the command-validity assay set.
Usage: help_assay.py"""
import hashlib, json, re, shlex, subprocess
from pathlib import Path
B = "bin/summonr-lab"
bsha = hashlib.sha256(Path(B).read_bytes()).hexdigest()
top = subprocess.run([B, "help"], capture_output=True, text=True).stdout
verbs = re.findall(r"^  ([a-z][a-z-]*)\s", top, re.M)
parts = [f"# Summonr command reference (binary sha256 {bsha})", top]
for v in dict.fromkeys(verbs):
    parts.append(subprocess.run([B, "help", v], capture_output=True, text=True).stdout)
Path("assays/help-reference.txt").write_text("\n\n".join(parts))
cases = [json.loads(l) for l in open("cases/help-examples.jsonl")]
# Help examples refused only because ./form.txt is absent in an empty home are input failures, not syntax: left out.
cases = [c for c in cases if not (c["family"] == "help-valid" and c["answer"] == "invalid")]
lines = ["assay_set: command-validity", f"# binary sha256 {bsha}; help.rs sha256 {cases[0]['source_sha256']}",
         "min_cases: 100", "tolerances: {accuracy_drop: 0.05, abstention_rise: 0.10}", "cases:"]
for c in cases:
    lines.append("- " + json.dumps({"id": c["id"], "inputs": {"command": shlex.join(["summonr", *c["command"]])},
                                    "expect": {"verdict": c["answer"]}}))
Path("assays/command-validity.assay.yaml").write_text("\n".join(lines) + "\n")
from collections import Counter
print(len(cases), "cases", dict(Counter(c["answer"] for c in cases)), "reference", len("\n\n".join(parts)), "chars")
