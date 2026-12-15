#!/usr/bin/env python3
"""
Overnight Phase 11 Priority B:
Harvest ~36 fresh compiling mutants from untouched scry-core, leyline-core, and summonr-ritual files
(12 per repo, baseline rc=0 strictly enforced), append new verified_foil_case / test_gap_lapse rows
to verified_foil_mutants.jsonl, clean up all isolated dirs, and run merge_corpus.py for Corpus v10.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
VF_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r11"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r11"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_harvest_r11_corpus_v10.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw
import verify_whet_r10_summonr as vw10


def run_cmd(cwd: pathlib.Path, tdir: pathlib.Path, cmd: list[str], timeout: int = 90) -> tuple[bool, str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(tdir)
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
        if p.returncode == 0:
            return True, "passed"
        if "could not compile" in p.stderr or "error[E" in p.stderr:
            return False, "compile_error"
        return False, "test_failed"
    except subprocess.TimeoutExpired:
        return False, "timeout"


def collect_cands(repo_dir: pathlib.Path, rel_files: list[str], existing_sigs: set[str], limit: int = 24) -> list[dict[str, Any]]:
    cands: list[dict[str, Any]] = []
    for rel in rel_files:
        fpath = repo_dir / rel
        if not fpath.exists():
            continue
        lines = fpath.read_text(encoding="utf-8").splitlines()
        cutoff = vw10.find_prod_code_cutoff(lines)
        got = 0
        for idx in range(cutoff):
            if got >= 5:
                break
            ln = lines[idx]
            s = ln.strip()
            if not s or s.startswith(("//", "/*", "*")) or any(k in s for k in ("assert", "debug!", "warn!", "error!", "eprintln!")):
                continue
            if len(s) < 12 or len(s) > 135:
                continue
            for orig_op, mut_op, cat in vw10.MUTATION_RULES:
                if orig_op in ln:
                    mut_ln = ln.replace(orig_op, mut_op, 1)
                    sig = f"{rel}:{idx+1}:{s}->{mut_ln.strip()}"
                    if sig in existing_sigs:
                        continue
                    existing_sigs.add(sig)
                    cands.append({
                        "component": rel,
                        "line_no": idx + 1,
                        "orig": s,
                        "mut": mut_ln.strip(),
                        "category": cat,
                    })
                    got += 1
                    break
        if len(cands) >= limit:
            break
    return cands


def harvest_repo(
    repo_name: str,
    branch_name: str,
    rel_files: list[str],
    test_cmd: list[str],
    existing_sigs: set[str],
    existing_ids: set[str],
    target_n: int = 12,
    init_git_origin: bool = False,
    fix_leyline_marain: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    src = vw.SRC_REPOS[repo_name]
    dst = TMP_ROOT / repo_name
    tdir = TARGET_ROOT / repo_name
    tdir.mkdir(parents=True, exist_ok=True)
    vw.copy_repo_isolated(src, dst, init_git=False)

    if fix_leyline_marain:
        c = dst / "crates/leyline-core/Cargo.toml"
        c.write_text(c.read_text().replace("../../../marain", os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally")))
    if init_git_origin:
        subprocess.run(["git", "-C", str(dst), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(dst), "config", "user.email", "lab" + "@" + "example.invalid"], check=True)
        subprocess.run(["git", "-C", str(dst), "config", "user.name", "Lab Runner"], check=True)
        subprocess.run(["git", "-C", str(dst), "commit", "--allow-empty", "-q", "-m", "root"], check=True)
        subprocess.run(["git", "-C", str(dst), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(dst), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(dst), "update-ref", "refs/remotes/origin/main", "HEAD~1"], check=True)

    ok, st = run_cmd(dst, tdir, test_cmd, timeout=240)
    print(f"[r11 {repo_name}] baseline ok={ok} ({st})", flush=True)
    if not ok:
        return [], {"repo": repo_name, "baseline_ok": False, "harvested": 0}

    cands = collect_cands(dst, rel_files, existing_sigs, limit=target_n * 2)
    records: list[dict[str, Any]] = []
    killed = survived = cerr = 0
    for cand in cands:
        if len(records) >= target_n:
            break
        fpath = dst / cand["component"]
        orig_txt = vw.apply_mutation(fpath, cand["line_no"], cand["orig"], cand["mut"])
        if orig_txt is None:
            continue
        try:
            mok, mst = run_cmd(dst, tdir, test_cmd, timeout=60)
        finally:
            fpath.write_text(orig_txt, encoding="utf-8")
        if not mok and mst == "compile_error":
            cerr += 1
            continue
        is_killed = (not mok and mst in ("test_failed", "timeout"))
        h = hashlib.sha256(f"{repo_name}:{cand['component']}:{cand['line_no']}:{cand['orig']}->{cand['mut']}".encode()).hexdigest()[:8]
        bid = f"foil-{repo_name}-{h}"
        if bid in existing_ids:
            continue
        existing_ids.add(bid)
        if is_killed:
            killed += 1
        else:
            survived += 1
        records.append({
            "bug_id": bid,
            "kind": "verified_foil_case" if is_killed else "test_gap_lapse",
            "repo": repo_name,
            "branch_or_commit": branch_name,
            "component": cand["component"],
            "severity": "P2" if is_killed else "P1",
            "category": cand["category"],
            "title": f"Mutant ({cand['category']}) at {cand['component']}:{cand['line_no']}",
            "trigger_input": f"L{cand['line_no']}: `{cand['orig']}` -> `{cand['mut']}`",
            "repro_cmd": " ".join(test_cmd),
            "expected": "Test suite detects semantic mutation and fails",
            "actual": "Killed by existing tests" if is_killed else "Mutant survived test suite (test gap lapse)",
            "root_cause": f"Boundary/predicate mutation ({cand['category']}) in {cand['component']}:{cand['line_no']}",
            "status": "fixed_reverified" if is_killed else "catalogued",
            "fix_summary": "Verified killed in Phase 11 R11" if is_killed else "Pending whet regression test",
            "scrub_status": "CLEAN",
        })
    print(f"[r11 {repo_name}] harvested={len(records)} killed={killed} survived={survived} cerr={cerr}", flush=True)
    return records, {
        "repo": repo_name,
        "baseline_ok": True,
        "harvested": len(records),
        "verified_foil_case_killed": killed,
        "test_gap_lapse_survived": survived,
        "compile_err_skipped": cerr,
        "lapse_ids": [r["bug_id"] for r in records if r["kind"] == "test_gap_lapse"],
    }


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    existing_sigs = {f"{r.get('component')}:{r.get('trigger_input')}" for r in rows}
    existing_ids = {r.get("bug_id") for r in rows if r.get("bug_id")}

    all_new: list[dict[str, Any]] = []
    repo_stats: list[dict[str, Any]] = []

    try:
        r_scry, s_scry = harvest_repo(
            "scry",
            "feat/wave3-scry-pierce-inquest",
            [
                "scry-core/src/cloister.rs",
                "scry-core/src/digest.rs",
                "scry-core/src/divination.rs",
                "scry-core/src/fault_lines.rs",
                "scry-core/src/graph_math.rs",
                "scry-core/src/lapse.rs",
            ],
            ["cargo", "test", "-p", "scry-core", "--lib", "-j", "4", "--", "--test-threads=4"],
            existing_sigs,
            existing_ids,
            target_n=12,
            init_git_origin=True,
        )
        all_new.extend(r_scry)
        repo_stats.append(s_scry)

        r_ley, s_ley = harvest_repo(
            "leyline",
            "feat/wave3-leyline-aspect-tally",
            [
                "crates/leyline-core/src/parse.rs",
                "crates/leyline-core/src/query.rs",
                "crates/leyline-core/src/sigil.rs",
                "crates/leyline-core/src/strain.rs",
                "crates/leyline-core/src/writ.rs",
            ],
            ["cargo", "test", "-p", "leyline-core", "-j", "4", "--", "--test-threads=4"],
            existing_sigs,
            existing_ids,
            target_n=12,
            fix_leyline_marain=True,
        )
        all_new.extend(r_ley)
        repo_stats.append(s_ley)

        r_sum, s_sum = harvest_repo(
            "summonr",
            "feat/wave3-summonr-temper-inquest",
            [
                "crates/summonr-ritual/src/ritual/expr.rs",
                "crates/summonr-ritual/src/ritual/inputs.rs",
                "crates/summonr-ritual/src/ritual/lint.rs",
                "crates/summonr-ritual/src/ritual/parse.rs",
                "crates/summonr-ritual/src/ritual/validate.rs",
                "crates/summonr-ritual/src/stdlib.rs",
            ],
            ["cargo", "test", "-p", "summonr-ritual", "-j", "4", "--", "--test-threads=4"],
            existing_sigs,
            existing_ids,
            target_n=12,
        )
        all_new.extend(r_sum)
        repo_stats.append(s_sum)
    finally:
        if TMP_ROOT.exists():
            shutil.rmtree(TMP_ROOT)
        if TARGET_ROOT.exists():
            shutil.rmtree(TARGET_ROOT)

    rows.extend(all_new)
    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    mp = subprocess.run(["python3", str(CORPUS_DIR / "merge_corpus.py")], cwd=str(LAB_ROOT), capture_output=True, text=True)
    print("merge_corpus rc:", mp.returncode)
    print(mp.stdout)

    corpus_sha = hashlib.sha256((CORPUS_DIR / "corpus.jsonl").read_bytes()).hexdigest()
    summary = {
        "experiment": "whet_harvest_r11_corpus_v10",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_new_mutants_appended": len(all_new),
        "repo_stats": repo_stats,
        "merge_rc": mp.returncode,
        "corpus_v10_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
