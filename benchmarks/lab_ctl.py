#!/usr/bin/env python3
"""Cybernetics Lab control CLI — keeps all experiments, receipts, and archives off the floor.

Subcommands:
  new-exp <slug>             Scaffold a new experiment directory under benchmarks/<slug>/
  record <result.json>       Hash a result JSON + pin repo SHAs into benchmarks/MANIFEST.jsonl
  sweep-check                Scan ~ and ~/Work for loose lab files that belong in cybernetics-lab
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
from pathlib import Path

LAB_ROOT = Path("/home/ozymandias/Work/summonr-lab-data")  # Public: cold-iced-tea/cybernetics-lab
PRIVATE_ROOT = Path("/home/ozymandias/Work/summonr-team")   # Private/non-public internal lab data & briefs
BENCH_ROOT = LAB_ROOT / "benchmarks"
MANIFEST_PATH = BENCH_ROOT / "MANIFEST.jsonl"
REPOS = {
    "summonr": Path("/home/ozymandias/Work/summonr"),
    "scry": Path("/home/ozymandias/Work/scry"),
    "leyline": Path("/home/ozymandias/Work/leyline"),
}


def git_head(repo: Path) -> str:
    if not (repo / ".git").exists():
        return "absent"
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd_new_exp(slug: str) -> None:
    d = BENCH_ROOT / slug
    d.mkdir(parents=True, exist_ok=True)
    readme = d / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {slug}\n\n"
            f"- Created: {dt.datetime.now(dt.timezone.utc).isoformat()}\n"
            f"- Hypothesis & kill criterion: TODO\n"
            f"- Results destination: `../results/{slug}_*.json`\n"
        )
    print(f"Scaffolded {d}")


def cmd_record(result_path: Path, note: str) -> None:
    p = result_path.resolve()
    if not p.is_file():
        raise SystemExit(f"Not found: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    summary = data.get("summary", data)
    rel = str(p.relative_to(LAB_ROOT)) if p.is_relative_to(LAB_ROOT) else str(p)
    entry = {
        "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "path": rel,
        "sha256": sha256_file(p),
        "bytes": p.stat().st_size,
        "experiment": summary.get("experiment", p.stem),
        "model": summary.get("model") or summary.get("models") or "unknown",
        "repos": {k: git_head(v) for k, v in REPOS.items()},
        "note": note,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MANIFEST_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    print(f"Recorded {rel} (sha256={entry['sha256'][:12]}) into {MANIFEST_PATH}")


def cmd_sweep_check() -> None:
    home = Path("/home/ozymandias")
    work = home / "Work"
    suspects: list[Path] = []
    for base in (home, work):
        if not base.is_dir():
            continue
        for item in sorted(base.iterdir()):
            name = item.name
            if name in ("summonr", "scry", "leyline", "summonr-lab-data", "summonr-team", "marain", "Work", "Projects"):
                continue
            if any(k in name.lower() for k in ("bench", "report", "assay", "results-", "lab-note", "playtest", "verification")):
                suspects.append(item)
    if not suspects:
        print("Floor is spotless — no loose lab files found in ~ or ~/Work.")
    else:
        print(f"Found {len(suspects)} loose lab item(s) outside cybernetics-lab:")
        for s in suspects:
            print(f"  - {s}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Cybernetics Lab organizer & manifest recorder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_new = sub.add_parser("new-exp")
    p_new.add_argument("slug")
    p_rec = sub.add_parser("record")
    p_rec.add_argument("result_json", type=Path)
    p_rec.add_argument("--note", default="")
    sub.add_parser("sweep-check")

    args = ap.parse_args()
    if args.cmd == "new-exp":
        cmd_new_exp(args.slug)
    elif args.cmd == "record":
        cmd_record(args.result_json, args.note)
    elif args.cmd == "sweep-check":
        cmd_sweep_check()


if __name__ == "__main__":
    main()
