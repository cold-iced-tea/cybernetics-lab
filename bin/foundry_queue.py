#!/usr/bin/env python3
"""Offline queue preparation and observed profile comparison. No Colab calls."""
import argparse
import json
import os
from pathlib import Path

import colab_foundry as foundry
from foundry_capacity import MAX_ASSIGN_ATTEMPTS


def bundle(args):
    chains = []
    for path in args.inputs:
        for line in path.read_text().splitlines():
            if line.strip():
                chains.append(json.loads(line))
    spec = foundry.prepare(dict(objective=args.objective, profile=args.profile,
                               slots=args.slots, window=args.window, max_tokens=args.max_tokens,
                               queue_seconds=args.queue_seconds, capacity_seconds=args.capacity_seconds,
                               fresh_connection=args.fresh_connection,
                               max_assign_attempts=args.max_assign_attempts,
                               minutes=args.minutes, max_cu=args.cu, benchmark=False, chains=chains))
    with args.out.open("x") as out:
        json.dump(spec, out, indent=2)
    print(json.dumps(foundry.plan(spec), indent=2))


def report(args):
    choices = []
    for file in sorted(foundry.STORE.glob("foundry-*/report.json")):
        r = json.loads(file.read_text())
        if not r["benchmark"] or r["status"] != "completed" or not r.get("clear") or r.get("overshoots"):
            continue
        baseline = r["stages"][0]
        for s in r["stages"]:
            if s["correct"] < baseline["correct"] or not s["correct"] or s["completed"] != r["chains"]:
                continue
            overhead = r["setup_seconds"] + r["teardown_seconds"]
            estimate = (overhead + s["seconds"] * args.chains/s["completed"])*r["rate_cu_hr"]/3600
            choices.append(dict(profile=r["profile"], width=s["width"], decision=r["decision"],
                                correct=s["correct"], trials=s["completed"],
                                changed=s["changes_vs_serial"], estimated_cu=round(estimate,4),
                                projected_correct_per_cu=round(s["correct"]*args.chains/s["completed"]/estimate,2)))
    if not choices:
        print("No qualified calibration results. No automatic tier selection.")
    for choice in sorted(choices, key=lambda x: -x["projected_correct_per_cu"]):
        print(json.dumps(choice))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    create = actions.add_parser("bundle", help="combine compatible JSONL chains under one budget")
    create.add_argument("inputs", type=Path, nargs="+")
    create.add_argument("--out", type=Path, required=True)
    create.add_argument("--profile", choices=foundry.PROFILES, required=True)
    create.add_argument("--objective", required=True)
    create.add_argument("--slots", type=int, required=True)
    create.add_argument("--window", type=int, default=2048)
    create.add_argument("--max-tokens", type=int, default=128)
    create.add_argument("--queue-seconds", type=int, default=0)
    create.add_argument("--capacity-seconds", type=int, default=600)
    create.add_argument("--max-assign-attempts", type=int, choices=range(1, MAX_ASSIGN_ATTEMPTS + 1),
                        default=1, help="maximum allocation POSTs after verified reconciliation")
    create.add_argument("--fresh-connection", action="store_true",
                        help="clear the allocation adapter's connection pool before sending")
    create.add_argument("--minutes", type=int, required=True)
    create.add_argument("--cu", type=float, required=True)
    create.set_defaults(fn=bundle)
    compare = actions.add_parser("compare")
    compare.add_argument("--chains", type=int, default=128)
    compare.set_defaults(fn=report)
    args = parser.parse_args()
    if args.fn == report and args.chains < 1:
        parser.error("positive chain count required")
    os.umask(0o077)
    args.fn(args)
