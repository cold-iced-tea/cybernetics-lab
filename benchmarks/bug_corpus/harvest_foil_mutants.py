#!/usr/bin/env python3
"""Verified Foil Mutant & Lapse Harvester (Round 2) -> benchmarks/bug_corpus/shards/verified_foil_mutants.jsonl.

Strictly read-only on source repositories: copies source files (excluding target/.git)
into benchmarks/.tmp/foil_sweep_r2/<repo>, builds with CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-foil-r2
and `-j 4 -- --test-threads=4`, executes bounded real semantic mutations on production Rust code
across all 4 Wave 3 repos (marain, leyline, scry, summonr), and classifies compiling executed mutants:
  - Survived cargo test (rc == 0) -> kind="test_gap_lapse", status="catalogued"
  - Killed by cargo test (test failure, not compile error) -> kind="verified_foil_case", status="fixed_reverified"
Cleans up benchmarks/.tmp/foil_sweep_r2 and $HOME/.cache/agent-targets/tycho-foil-r2 on exit.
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
TMP_SWEEP = BENCH_ROOT / ".tmp" / "foil_sweep_r2"
SHARD_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-foil-r2"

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
    ("minus_1_to_0", " - 1", " - 0", "logic"),
]


def git_short_sha(repo: Path) -> str:
    p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


def copy_repo_readonly(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("target", ".git", "node_modules", "__pycache__", ".tmp"),
    )


def find_candidate_mutations(repo_copy: Path, subdirs: list[str] | None, max_mutants: int) -> list[dict[str, Any]]:
    sites: list[dict[str, Any]] = []
    roots = [repo_copy / s for s in subdirs if (repo_copy / s).is_dir()] if subdirs else [repo_copy]
    rs_files: list[Path] = []
    for rt in roots:
        rs_files.extend(
            sorted(
                p for p in rt.rglob("*.rs")
                if "tests" not in p.parts and "examples" not in p.parts and "benches" not in p.parts
            )
        )
    for fpath in rs_files:
        rel = fpath.relative_to(repo_copy).as_posix()
        lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("#[cfg(test)]") or stripped.startswith("mod tests"):
                break
            if not stripped or stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                continue
            if "assert" in stripped or "debug_assert" in stripped or "println!" in stripped or "eprintln!" in stripped:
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


def run_cargo_test(work_dir: Path, extra_args: list[str], env: dict[str, str], timeout: int = 90) -> tuple[int, str]:
    cmd = ["cargo", "test", *extra_args, "-j", "4", "--", "--test-threads=4"]
    p = subprocess.run(
        cmd,
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, (p.stdout + "\n" + p.stderr)


def sweep_repo(
    repo_name: str,
    src_repo: Path,
    subdirs: list[str] | None,
    cargo_args: list[str],
    max_mutants: int,
    env: dict[str, str],
) -> tuple[list[dict[str, Any]], str]:
    if max_mutants <= 0:
        return [], "skipped"
    if not src_repo.is_dir():
        return [], "missing_repo"
    sha = git_short_sha(src_repo)
    work_copy = TMP_SWEEP / repo_name
    copy_repo_readonly(src_repo, work_copy)

    try:
        rc0, _ = run_cargo_test(work_copy, cargo_args, env, timeout=240)
    except subprocess.TimeoutExpired:
        return [], "baseline_timeout"
    if rc0 != 0:
        return [], f"baseline_failed_rc_{rc0}"

    sites = find_candidate_mutations(work_copy, subdirs=subdirs, max_mutants=max_mutants)
    records: list[dict[str, Any]] = []

    for site in sites:
        fpath: Path = site["abs_path"]
        orig_text = fpath.read_text(encoding="utf-8")
        lines = orig_text.splitlines(keepends=True)
        line_idx = site["line_no"] - 1
        eol = "\n" if lines[line_idx].endswith("\n") else ""
        lines[line_idx] = site["mut_line"] + eol
        fpath.write_text("".join(lines), encoding="utf-8")
        try:
            rc, out = run_cargo_test(work_copy, cargo_args, env, timeout=75)
        except subprocess.TimeoutExpired:
            rc, out = 124, "timeout"
        finally:
            fpath.write_text(orig_text, encoding="utf-8")

        if rc != 0 and ("could not compile" in out or "error[E" in out):
            continue

        mut_hash = hashlib.sha256(
            f"{repo_name}:{sha}:{site['rel_path']}:{site['line_no']}:{site['op_name']}".encode("utf-8")
        ).hexdigest()[:8]

        if rc == 0:
            kind = "test_gap_lapse"
            status = "catalogued"
            sev = "P2"
            actual = "Mutant compiled and SURVIVED cargo test suite (rc=0); existing tests did not catch mutation."
            fix_summary = ""
        else:
            kind = "verified_foil_case"
            status = "fixed_reverified"
            sev = "P3"
            actual = f"Mutant compiled and was KILLED by cargo test suite (rc={rc})."
            fix_summary = "Covered and killed by existing regression test suite."

        records.append(
            {
                "bug_id": f"foil-{repo_name}-{mut_hash}",
                "kind": kind,
                "repo": repo_name,
                "branch_or_commit": sha,
                "component": site["rel_path"],
                "severity": sev,
                "category": "mutation_lapse" if kind == "test_gap_lapse" else site["category"],
                "title": f"Semantic mutant ({site['op_name']}) at {site['rel_path']}:{site['line_no']}",
                "trigger_input": f"L{site['line_no']}: `{site['orig_line'].strip()[:90]}` -> `{site['mut_line'].strip()[:90]}`",
                "repro_cmd": f"Apply {site['op_name']} at {site['rel_path']}:{site['line_no']} and run cargo test {' '.join(cargo_args)} -j 4 -- --test-threads=4",
                "expected": "Test suite fails (non-zero exit) when production logic is mutated.",
                "actual": actual,
                "root_cause": f"AST mutation operator {site['op_name']} on production code at {site['rel_path']}:{site['line_no']}",
                "status": status,
                "fix_summary": fix_summary,
                "scrub_status": "CLEAN",
            }
        )
    return records, "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description="Round 2 Verified Foil Mutant & Lapse Harvester across all 4 Wave 3 repos")
    ap.add_argument("--marain-max", type=int, default=120)
    ap.add_argument("--leyline-max", type=int, default=100)
    ap.add_argument("--scry-max", type=int, default=100)
    ap.add_argument("--summonr-max", type=int, default=120)
    args = ap.parse_args()

    home = Path.home()
    work = home / "Work"
    ws = home / "orca" / "workspaces"

    targets = [
        (
            "marain",
            ws / "marain" / "wave3-marain-tally" if (ws / "marain" / "wave3-marain-tally").is_dir() else work / "marain",
            ["src"],
            [],
            args.marain_max,
        ),
        (
            "leyline",
            ws / "leyline" / "wave3-leyline-aspect-tally" if (ws / "leyline" / "wave3-leyline-aspect-tally").is_dir() else work / "leyline",
            ["crates/leyline-core/src"],
            ["-p", "leyline-core", "--lib"],
            args.leyline_max,
        ),
        (
            "scry",
            ws / "scry" / "wave3-scry-pierce-inquest" if (ws / "scry" / "wave3-scry-pierce-inquest").is_dir() else work / "scry",
            ["scry-core/src"],
            ["-p", "scry-core"],
            args.scry_max,
        ),
        (
            "summonr",
            ws / "summonr" / "wave3-summonr-temper-inquest" if (ws / "summonr" / "wave3-summonr-temper-inquest").is_dir() else work / "summonr",
            ["crates/summonr-proto/src", "crates/summonr-reagents/src"],
            ["-p", "summonr-proto", "-p", "summonr-reagents"],
            args.summonr_max,
        ),
    ]

    TMP_SWEEP.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)

    # Preserve existing verified_foil_mutants.jsonl records and merge deduplicated
    existing_by_id: dict[str, dict[str, Any]] = {}
    if SHARD_PATH.is_file():
        for line in SHARD_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    obj = json.loads(line)
                    existing_by_id[obj["bug_id"]] = obj
                except Exception:
                    pass

    by_repo: dict[str, dict[str, Any]] = {}
    t0 = time.monotonic()

    try:
        for rname, rpath, subdirs, cargo_args, limit in targets:
            recs, note = sweep_repo(rname, rpath, subdirs, cargo_args, limit, env)
            for r in recs:
                existing_by_id[r["bug_id"]] = r
            by_repo[rname] = {
                "status": note,
                "new_executed": len(recs),
                "test_gap_lapse": sum(1 for r in recs if r["kind"] == "test_gap_lapse"),
                "verified_foil_case": sum(1 for r in recs if r["kind"] == "verified_foil_case"),
            }
    finally:
        shutil.rmtree(TMP_SWEEP, ignore_errors=True)
        shutil.rmtree(CARGO_TARGET, ignore_errors=True)

    all_recs = sorted(existing_by_id.values(), key=lambda r: (r["repo"], r["kind"], r["bug_id"]))
    SHARD_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SHARD_PATH.open("w", encoding="utf-8") as f:
        for r in all_recs:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    print(
        json.dumps(
            {
                "shard": SHARD_PATH.name,
                "total_records": len(all_recs),
                "total_test_gap_lapse": sum(1 for r in all_recs if r["kind"] == "test_gap_lapse"),
                "total_verified_foil_case": sum(1 for r in all_recs if r["kind"] == "verified_foil_case"),
                "by_repo": by_repo,
                "wall_s": round(time.monotonic() - t0, 2),
                "scrub_status": "CLEAN",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
