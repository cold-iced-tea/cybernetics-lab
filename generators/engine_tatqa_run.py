"""Run a TAT-QA ritual over a JSONL case file against a given Summonr home and model.

Resumable: existing case IDs in OUT.jsonl are skipped.
Also supports repeating one case N times (--repeat-case N) to check determinism.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def run_one(
    bin_path: Path,
    home: Path,
    ritual: str,
    model: str,
    case: dict,
    *,
    seed: int | None = None,
    max_tokens: int = 1024,
) -> dict:
    env = dict(os.environ, SUMMONR_HOME=str(home))
    cmd = [
        str(bin_path),
        "run",
        ritual,
        "--model",
        model,
        "--arg",
        "question=" + case["question"],
        "--arg",
        "context=" + case["context"],
        "--set",
        "temperature=0",
        "--set",
        f"max_tokens={max_tokens}",
        "--wait",
        "--json",
    ]
    if seed is not None:
        cmd.extend(["--set", f"seed={seed}"])
    t0 = time.time()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    ms = int((time.time() - t0) * 1000)
    try:
        parsed = json.loads(p.stdout)
    except json.JSONDecodeError:
        parsed = {"error": {"message": (p.stderr or p.stdout)[-300:]}}
    d = parsed.get("data") or {}
    res = d.get("result") or {}
    err = d.get("error") or (parsed.get("error") or {}).get("message")
    return {
        "id": case["id"],
        "ritual": ritual,
        "model": model,
        "outcome": d.get("outcome"),
        "answer": res.get("answer"),
        "scale": res.get("scale"),
        "expression": res.get("expression"),
        "tokens": d.get("tokens"),
        "requests": d.get("requests"),
        "max_tokens": max_tokens,
        "ms": ms,
        "error": err,
        "summon": d.get("id"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run TAT-QA cases on a Summonr home + model.")
    ap.add_argument("ritual", help="Inscribed ritual name (e.g. tatqa-summonr)")
    ap.add_argument("cases", help="Input cases JSONL path")
    ap.add_argument("out", help="Output JSONL path")
    ap.add_argument(
        "--home",
        default=os.environ.get("SUMMONR_HOME"),
        help="SUMMONR_HOME directory (default: $SUMMONR_HOME)",
    )
    ap.add_argument("--model", required=True, help="Model ID (e.g. loom/ID or llamacpp/ID)")
    ap.add_argument(
        "--bin",
        default=str(Path(__file__).resolve().parent.parent / "bin" / "summonr-lab"),
        help="Path to summonr binary",
    )
    ap.add_argument("--seed", type=int, default=None, help="Optional integer seed")
    ap.add_argument("--max-tokens", type=int, default=1024, help="Explicit max_tokens sent to engine (default: 1024)")
    ap.add_argument("--limit", type=int, default=None, help="Optional limit on cases to run")
    ap.add_argument(
        "--repeat-first",
        type=int,
        default=0,
        help="If > 0, repeat only the first case N times instead of running all cases",
    )
    args = ap.parse_args(argv)
    if not args.home:
        ap.error("--home or SUMMONR_HOME is required")

    bin_path = Path(args.bin)
    home = Path(args.home)
    cases = [json.loads(l) for l in open(args.cases)]
    if args.limit is not None:
        cases = cases[: args.limit]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)

    if args.repeat_first > 0:
        case = cases[0]
        with open(args.out, "w") as out:
            for i in range(args.repeat_first):
                row = run_one(bin_path, home, args.ritual, args.model, case, seed=args.seed, max_tokens=args.max_tokens)
                row["repeat_index"] = i
                out.write(json.dumps(row) + "\n")
                out.flush()
                print(
                    f"repeat {i + 1}/{args.repeat_first} {case['id'][:8]} {row['outcome']} "
                    f"{row['answer']} {row['scale']} expr={row['expression']!r} tok={row['tokens']} ms={row['ms']}",
                    flush=True,
                )
        return 0

    done: set[str] = set()
    if os.path.exists(args.out):
        done = {json.loads(l)["id"] for l in open(args.out) if l.strip()}
    with open(args.out, "a") as out:
        for i, c in enumerate(cases):
            if c["id"] in done:
                continue
            row = run_one(bin_path, home, args.ritual, args.model, c, seed=args.seed, max_tokens=args.max_tokens)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(
                f"{i + 1}/{len(cases)} {c['id'][:8]} {row['outcome']} "
                f"{row['answer']} {row['scale']} tok={row['tokens']} ms={row['ms']}",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
