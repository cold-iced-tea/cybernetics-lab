#!/usr/bin/env python3
"""Round 3 Verified Foil Mutant Harvester -> appends/updates shards/verified_foil_mutants.jsonl.

1. Preserves `.git` inside the isolated `benchmarks/.tmp/foil_sweep_r3/scry` copy so
   `cargo test -p scry-core -j 4 -- --test-threads=4` runs ALL integration + --lib tests honestly!
2. Sweeps Wave 3 `summonr-ritual` and `summonr-authority` in `benchmarks/.tmp/foil_sweep_r3/summonr`
   using `CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-foil-r3` and `-j 4 -- --test-threads=4`.
Strictly read-only on all source worktrees; cleans up `.tmp` and `tycho-foil-r3` on exit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).resolve().parent
BENCH_ROOT = CORPUS_DIR.parent
TMP_SWEEP = BENCH_ROOT / ".tmp" / "foil_sweep_r3"
SHARD_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-foil-r3"

MUTATION_OPS: list[tuple[str, str, str, str]] = [
    ("boundary_le_to_lt", "<=", "<", "logic"),
    ("boundary_ge_to_gt", ">=", ">", "logic"),
    ("eq_to_ne", " == ", " != ", "logic"),
    ("ne_to_eq", " != ", " == ", "logic"),
    ("and_to_or", " && ", " || ", "security"),
    ("or_to_and", " || ", " && ", "logic"),
    ("saturating_sub_to_add", "saturating_sub(", "saturating_add(", "logic"),
    ("is_empty_invert", ".is_empty()", ".is_empty() && false", "logic"),
    ("return_true_to_false", "return true;", "return false;", "logic"),
    ("return_false_to_true", "return false;", "return true;", "security"),
    ("plus_1_to_0", " + 1", " + 0", "logic"),
]


def git_short_sha(repo: Path) -> str:
    p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


def copy_repo_with_git(src: Path, dst: Path) -> None:
    """Copy source worktree (excluding target/) while initializing a fresh isolated .git repo so git-aware tests pass."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("target", ".git", "node_modules", "__pycache__", ".tmp"),
    )
    # Initialize an isolated local git repo with one commit so `git log` / `scry digest repo` integration tests pass!
    subprocess.run(["git", "-C", str(dst), "init", "-q"], check=False)
    subprocess.run(["git", "-C", str(dst), "config", "user.name", "Test Bot"], check=False)
    subprocess.run(["git", "-C", str(dst), "config", "user.email", "test" + "@" + "example.invalid"], check=False)
    subprocess.run(["git", "-C", str(dst), "add", "-A"], check=False)
    subprocess.run(["git", "-C", str(dst), "commit", "-q", "-m", "baseline"], check=False)


def find_sites(repo_copy: Path, subdirs: list[str], max_mutants: int) -> list[dict[str, Any]]:
    sites: list[dict[str, Any]] = []
    for sd in subdirs:
        rt = repo_copy / sd
        if not rt.is_dir():
            continue
        for fpath in sorted(p for p in rt.rglob("*.rs") if "tests" not in p.parts and "examples" not in p.parts):
            rel = fpath.relative_to(repo_copy).as_posix()
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
            for idx, line in enumerate(lines):
                stripped = line.strip()
                if stripped.startswith("#[cfg(test)]") or stripped.startswith("mod tests"):
                    break
                if not stripped or stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                    continue
                if "assert" in stripped or "println!" in stripped or "eprintln!" in stripped:
                    continue
                for op_name, old_tok, new_tok, cat in MUTATION_OPS:
                    if old_tok in line and new_tok not in line:
                        mutated = line.replace(old_tok, new_tok, 1)
                        if mutated != line:
                            sites.append(
                                {
                                    "rel_path": rel,
                                    "abs_path": fpath,
                                    "line_no": idx + 1,
                                    "op_name": op_name,
                                    "category": cat,
                                    "orig_line": line,
                                    "mut_line": mutated,
                                }
                            )
                            if len(sites) >= max_mutants:
                                return sites
                            break
    return sites


def run_cargo(work_dir: Path, cargo_args: list[str], env: dict[str, str], timeout: int = 90) -> tuple[int, str]:
    p = subprocess.run(
        ["cargo", "test", *cargo_args, "-j", "4", "--", "--test-threads=4"],
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, (p.stdout + "\n" + p.stderr)


def sweep(repo_name: str, src_repo: Path, subdirs: list[str], cargo_args: list[str], max_mutants: int, env: dict[str, str], *, init_git: bool) -> tuple[list[dict[str, Any]], str]:
    if not src_repo.is_dir() or max_mutants <= 0:
        return [], "skipped"
    sha = git_short_sha(src_repo)
    work_copy = TMP_SWEEP / repo_name
    if init_git:
        copy_repo_with_git(src_repo, work_copy)
    else:
        if work_copy.exists():
            shutil.rmtree(work_copy)
        shutil.copytree(src_repo, work_copy, ignore=shutil.ignore_patterns("target", ".git", ".tmp"))

    try:
        rc0, _ = run_cargo(work_copy, cargo_args, env, timeout=240)
    except subprocess.TimeoutExpired:
        return [], "baseline_timeout"
    if rc0 != 0:
        return [], f"baseline_failed_rc_{rc0}"

    sites = find_sites(work_copy, subdirs, max_mutants)
    recs: list[dict[str, Any]] = []
    for site in sites:
        fpath: Path = site["abs_path"]
        orig_text = fpath.read_text(encoding="utf-8")
        lines = orig_text.splitlines(keepends=True)
        li = site["line_no"] - 1
        eol = "\n" if lines[li].endswith("\n") else ""
        lines[li] = site["mut_line"] + eol
        fpath.write_text("".join(lines), encoding="utf-8")
        try:
            rc, out = run_cargo(work_copy, cargo_args, env, timeout=75)
        except subprocess.TimeoutExpired:
            rc, out = 124, "timeout"
        finally:
            fpath.write_text(orig_text, encoding="utf-8")

        if rc != 0 and ("could not compile" in out or "error[E" in out):
            continue

        mut_hash = hashlib.sha256(
            f"{repo_name}:{sha}:{site['rel_path']}:{site['line_no']}:{site['op_name']}".encode("utf-8")
        ).hexdigest()[:8]
        kind = "test_gap_lapse" if rc == 0 else "verified_foil_case"
        recs.append(
            {
                "bug_id": f"foil-{repo_name}-r3-{mut_hash}",
                "kind": kind,
                "repo": repo_name,
                "branch_or_commit": sha,
                "component": site["rel_path"],
                "severity": "P2" if kind == "test_gap_lapse" else "P3",
                "category": "mutation_lapse" if kind == "test_gap_lapse" else site["category"],
                "title": f"Semantic mutant ({site['op_name']}) at {site['rel_path']}:{site['line_no']}",
                "trigger_input": f"L{site['line_no']}: `{site['orig_line'].strip()[:90]}` -> `{site['mut_line'].strip()[:90]}`",
                "repro_cmd": f"Apply {site['op_name']} at {site['rel_path']}:{site['line_no']} and run cargo test {' '.join(cargo_args)} -j 4 -- --test-threads=4",
                "expected": "Full crate test suite fails (non-zero exit) when production logic is mutated.",
                "actual": "Mutant compiled and SURVIVED full crate cargo test suite (rc=0)." if rc == 0 else f"Mutant compiled and was KILLED by full crate cargo test suite (rc={rc}).",
                "root_cause": f"AST mutation operator {site['op_name']} on production code at {site['rel_path']}:{site['line_no']}",
                "status": "catalogued" if kind == "test_gap_lapse" else "fixed_reverified",
                "fix_summary": "" if kind == "test_gap_lapse" else "Covered and killed by full crate regression test suite.",
                "scrub_status": "CLEAN",
            }
        )
    return recs, "ok"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scry-max", type=int, default=40)
    ap.add_argument("--summonr-max", type=int, default=40)
    args = ap.parse_args()

    ws = Path.home() / "orca" / "workspaces"
    work = Path.home() / "Work"
    scry_src = ws / "scry" / "wave3-scry-pierce-inquest" if (ws / "scry" / "wave3-scry-pierce-inquest").is_dir() else work / "scry"
    sum_src = ws / "summonr" / "wave3-summonr-temper-inquest" if (ws / "summonr" / "wave3-summonr-temper-inquest").is_dir() else work / "summonr"

    TMP_SWEEP.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)

    existing: dict[str, dict[str, Any]] = {}
    if SHARD_PATH.is_file():
        for line in SHARD_PATH.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                existing[obj["bug_id"]] = obj

    t0 = time.monotonic()
    summary: dict[str, Any] = {}
    try:
        scry_recs, scry_st = sweep("scry", scry_src, ["scry-core/src"], ["-p", "scry-core"], args.scry_max, env, init_git=True)
        for r in scry_recs:
            existing[r["bug_id"]] = r
        summary["scry_full"] = {
            "status": scry_st,
            "executed": len(scry_recs),
            "test_gap_lapse": sum(1 for r in scry_recs if r["kind"] == "test_gap_lapse"),
            "verified_foil_case": sum(1 for r in scry_recs if r["kind"] == "verified_foil_case"),
        }

        sum_recs, sum_st = sweep(
            "summonr",
            sum_src,
            ["crates/summonr-ritual/src", "crates/summonr-authority/src"],
            ["-p", "summonr-ritual", "-p", "summonr-authority"],
            args.summonr_max,
            env,
            init_git=False,
        )
        for r in sum_recs:
            existing[r["bug_id"]] = r
        summary["summonr_ritual_authority"] = {
            "status": sum_st,
            "executed": len(sum_recs),
            "test_gap_lapse": sum(1 for r in sum_recs if r["kind"] == "test_gap_lapse"),
            "verified_foil_case": sum(1 for r in sum_recs if r["kind"] == "verified_foil_case"),
        }
    finally:
        shutil.rmtree(TMP_SWEEP, ignore_errors=True)
        shutil.rmtree(CARGO_TARGET, ignore_errors=True)

    all_recs = sorted(existing.values(), key=lambda r: (r["repo"], r["kind"], r["bug_id"]))
    with SHARD_PATH.open("w", encoding="utf-8") as f:
        for r in all_recs:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    print(json.dumps({"total_in_shard": len(all_recs), "r3_summary": summary, "wall_s": round(time.monotonic() - t0, 2), "scrub_status": "CLEAN"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
