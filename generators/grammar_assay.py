"""Build the answer-from-grammar binding and assay set from src/grammar.rs and cases/grammar-facts.jsonl.
Usage: grammar_assay.py SUMMONR_REPO"""
import hashlib, json, sys
from pathlib import Path
src = (Path(sys.argv[1]) / "src/grammar.rs").read_text()
sha = hashlib.sha256(src.encode()).hexdigest()
tables = src[src.index("pub const VERBS"):]
tables = tables[:tables.index("];", tables.index("pub const CLAUSES")) + 2]
Path("assays/grammar-tables.txt").write_text(
    "// From Summonr src/grammar.rs, sha256 " + sha + "\n"
    "// VERBS rows: (keyword, plain spelling, takes positional target, meaning). An empty plain spelling means none.\n"
    "// CLAUSES rows: (keyword spelling, flag spelling, meaning).\n" + tables + "\n")
cases = [json.loads(l) for l in open("cases/grammar-facts.jsonl")]
stale = [c["id"] for c in cases if c["source_sha256"] != sha]
assert not stale, f"{len(stale)} cases were generated from another grammar.rs; regenerate first"
lines = ["assay_set: grammar-facts-v3", f"# generated from grammar.rs sha256 {sha}", "min_cases: 50",
         "tolerances: {accuracy_drop: 0.05, abstention_rise: 0.10}", "cases:"]
for c in cases:
    if isinstance(c["answer"], str):
        lines.append("- " + json.dumps({"id": c["id"], "inputs": {"question": c["question"]}, "expect": {"answer": c["answer"]}}))
Path("assays/grammar-facts.assay.yaml").write_text("\n".join(lines) + "\n")
print(len(lines) - 5, "cases; binding", len(tables), "chars")
