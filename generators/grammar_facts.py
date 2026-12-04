"""Questions about Summonr's command grammar whose answers are computed from src/grammar.rs.
Usage: grammar_facts.py SUMMONR_REPO OUT.jsonl"""
import hashlib, json, re, sys
from collections import Counter
from pathlib import Path

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
src_path = repo / "src/grammar.rs"
src = src_path.read_text()
sha = hashlib.sha256(src.encode()).hexdigest()
verbs_body = src[src.index("pub const VERBS"):src.index("pub const CLAUSES")]
verbs = re.findall(r'\(\s*"([^"]*)",\s*"([^"]*)",\s*(true|false),', verbs_body)
clauses_body = src[src.index("pub const CLAUSES"):]
clauses_body = clauses_body[:clauses_body.index("];")]
clauses = re.findall(r'\(\s*"([^"]*)",\s*"([^"]*)",\s*"', clauses_body)
cases = []
seen = set()
VERSION = 3
def add(family, key, q, a):
    cases.append(dict(id=f"{family}:{key}", family=family, question=q, answer=a,
                      source="src/grammar.rs", source_sha256=sha, generator_version=VERSION))
for kw, plain, target in verbs:
    if plain:
        add("verb-plain", kw, f"What is the plain spelling of the command keyword `{kw}`?", plain)
        add("verb-keyword", plain, f"Which command keyword has the plain spelling `{plain}`?", kw)
    add("verb-target", kw, f"Does the command `{kw}` take a positional target? Answer yes or no.",
        "yes" if target == "true" else "no")
# v2: answers are the bare words, without argument placeholders; only real --flags are asked about.
# v3: a keyword with several flags (or a flag with several keywords) has no single answer; leave it out.
pairs = {(kw.split()[0], flag.split()[0]) for kw, flag in clauses if flag.split()[0].startswith("--")}
k_count = Counter(k for k, _ in pairs); f_count = Counter(f for _, f in pairs)
for k, f in sorted(pairs):
    if k_count[k] > 1 or f_count[f] > 1:
        continue
    add("clause-flag", k, f"Which flag (for example --name) is the flag spelling of the clause keyword `{k}`? Give the flag only.", f)
    add("clause-keyword", f, f"Which clause keyword is the keyword spelling of the flag `{f}`? Give the keyword only.", k)
add("set-plainless", "all", "List every command keyword with no plain spelling.",
    sorted(kw for kw, plain, _ in verbs if not plain))
add("set-targeted", "all", "List every command keyword that takes a positional target.",
    sorted(kw for kw, _, t in verbs if t == "true"))
out.write_text("".join(json.dumps(c) + "\n" for c in cases))
print(f"{len(cases)} cases from {src_path} sha256 {sha[:12]}")
