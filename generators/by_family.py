"""Per-family accuracy and misses of an assay run. Usage: by_family.py RUN.json [SHOW_MISSES]"""
import json, sys
from collections import defaultdict
d = json.load(open(sys.argv[1]))["data"]
fam = defaultdict(lambda: [0, 0])
miss = []
for t in d["trials"]:
    f = t["case"].rsplit("-", 1)[0]
    fam[f][1] += 1
    fam[f][0] += t["correct"]
    if not t["correct"]:
        miss.append(t)
for f, (c, n) in sorted(fam.items()):
    print(f"{f:22} {c:3}/{n:<3} {100*c/n:5.1f}%")
if len(sys.argv) > 2:
    for t in miss[: int(sys.argv[2])]:
        print("MISS", t["case"], t["outcome"], "exp", t["expected"], "got", json.dumps(t["got"])[:160], (t["error"] or "")[:160])
