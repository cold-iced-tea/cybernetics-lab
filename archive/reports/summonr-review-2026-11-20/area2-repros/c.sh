#!/bin/bash
# usage: c.sh file  -> prints valid + errors + normalized steps
export SUMMONR_HOME=/tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area2/home
mkdir -p $SUMMONR_HOME
/home/ozymandias/Work/summonr/target/debug/summonr compile "$1" --json | python3 -c '
import json,sys
d=json.load(sys.stdin)
print("ok:",d["ok"])
dd=d.get("data") or {}
for x in dd.get("diagnostics",[]): print("  DIAG:",x["message"])
if d.get("error"): print("  ERR:",d["error"]["message"])
if "definition" in dd:
  print(json.dumps(dd["definition"]["steps"],indent=None))
  if len(sys.argv)>1: print(json.dumps(dd["definition"],indent=1))
'
