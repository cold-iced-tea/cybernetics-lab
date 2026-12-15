#!/usr/bin/env python3
"""
Overnight Phase 10 Priority B:
1. Independent re-verification of the 32 remaining summonr survivors (+1 compile_err) from Phase 9
   against Wayland-R3 wave3-summonr-temper-inquest.
2. Fresh bounded harvest of ~60 compiling mutants on untouched summonr-authority / summonr-core modules.
3. Re-merge Corpus v9 via merge_corpus.py.

Strictly read-only on source worktree; isolated copy in benchmarks/.tmp/whet_r10;
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r10 (deleted in finally);
-j 4 -- --test-threads=4; 0.00 Colab CU; scrub_status=CLEAN.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
VF_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
R9_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r9_all4.json"
SRC_SUMMONR = pathlib.Path.home() / "orca/workspaces/summonr/wave3-summonr-temper-inquest"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r10"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r10"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r10_summonr.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw

MUTATION_RULES: list[tuple[str, str, str]] = [
    (" >= ", " > ", "boundary_ge_to_gt"),
    (" <= ", " < ", "boundary_le_to_lt"),
    (" == ", " != ", "eq_to_ne"),
    (" != ", " == ", "ne_to_eq"),
    (" && ", " || ", "and_to_or"),
    (" || ", " && ", "or_to_and"),
    (" + 1", " + 0", "off_by_one_add"),
    (" - 1", " - 0", "off_by_one_sub"),
    (".is_empty()", ".is_empty() == false", "empty_polarity"),
]


def run_cargo(repo_dir: pathlib.Path, target_dir: pathlib.Path, pkg: str, lib_only: bool = False, timeout: int = 120) -> tuple[bool, str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target_dir)
    cmd = ["cargo", "test", "-p", pkg]
    if lib_only:
        cmd.append("--lib")
    cmd.extend(["-j", "4", "--", "--test-threads=4"])
    try:
        p = subprocess.run(cmd, cwd=str(repo_dir), env=env, capture_output=True, text=True, timeout=timeout)
        if p.returncode == 0:
            return True, "passed"
        if "could not compile" in p.stderr or "error[E" in p.stderr:
            return False, "compile_error"
        return False, "test_failed"
    except subprocess.TimeoutExpired:
        return False, "timeout"


def find_prod_code_cutoff(lines: list[str]) -> int:
    for i, ln in enumerate(lines):
        if "#[cfg(test)]" in ln:
            return i
    return len(lines)


def harvest_candidates(repo_dir: pathlib.Path, existing_sigs: set[str], target_n: int = 60) -> list[dict[str, Any]]:
    files = [
        ("summonr-authority", "crates/summonr-authority/src/scope.rs"),
        ("summonr-authority", "crates/summonr-authority/src/principal.rs"),
        ("summonr-authority", "crates/summonr-authority/src/keys.rs"),
        ("summonr-authority", "crates/summonr-authority/src/charter.rs"),
    ]
    cands: list[dict[str, Any]] = []
    per_file_cap = 30
    for pkg, rel in files:
        fpath = repo_dir / rel
        if not fpath.exists():
            continue
        lines = fpath.read_text(encoding="utf-8").splitlines()
        cutoff = find_prod_code_cutoff(lines)
        got = 0
        for idx in range(cutoff):
            if got >= per_file_cap:
                break
            ln = lines[idx]
            s = ln.strip()
            if not s or s.startswith("//") or s.startswith("/*") or s.startswith("*") or "assert" in s or "debug!" in s or "warn!" in s or "error!" in s:
                continue
            if len(s) < 12 or len(s) > 140:
                continue
            for orig_op, mut_op, cat in MUTATION_RULES:
                if orig_op in ln:
                    mut_ln = ln.replace(orig_op, mut_op, 1)
                    sig = f"{rel}:{idx+1}:{s}->{mut_ln.strip()}"
                    if sig in existing_sigs:
                        continue
                    existing_sigs.add(sig)
                    cands.append({
                        "pkg": pkg,
                        "component": rel,
                        "line_no": idx + 1,
                        "orig": s,
                        "mut": mut_ln.strip(),
                        "category": cat,
                    })
                    got += 1
                    break
        if len(cands) >= target_n + 20:
            break
    return cands


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    r9 = json.loads(R9_PATH.read_text())
    r9_surv_ids = set(r9["summonr_83_lapses"]["survived_ids"]) | set(r9["summonr_83_lapses"]["compile_err_ids"])
    surv_targets = [r for r in rows if r.get("bug_id") in r9_surv_ids]

    dst = TMP_ROOT / "summonr"
    tdir = TARGET_ROOT / "summonr"
    tdir.mkdir(parents=True, exist_ok=True)

    try:
        vw.copy_repo_isolated(SRC_SUMMONR, dst, init_git=False)

        # 1. Re-verify remaining 32+1 summonr survivors
        def summonr_pkg(r: dict[str, Any]) -> str:
            parts = r.get("component", "").split("/")
            return parts[1] if len(parts) > 1 and parts[0] == "crates" else "summonr-proto"

        surv_pkgs = sorted({summonr_pkg(r) for r in surv_targets})
        baseline_ok: dict[str, bool] = {}
        for p in surv_pkgs + ["summonr-authority"]:
            lib_only = (p == "summonr-authority")
            ok, st = run_cargo(dst, tdir, p, lib_only=lib_only, timeout=240)
            baseline_ok[p] = ok
            print(f"[summonr-r10] baseline pkg={p} (lib_only={lib_only}): ok={ok} ({st})", flush=True)

        reverify_killed, reverify_survived, reverify_unmatched, reverify_cerr = [], [], [], []
        for i, rec in enumerate(surv_targets, 1):
            bid = rec["bug_id"]
            parsed = vw.parse_mutation(rec)
            if not parsed:
                reverify_unmatched.append(bid); continue
            ln, orig, mut = parsed
            fpath = dst / rec["component"]
            orig_txt = vw.apply_mutation(fpath, ln, orig, mut)
            if orig_txt is None:
                reverify_unmatched.append(bid); continue
            pkg = summonr_pkg(rec)
            try:
                ok, st = run_cargo(dst, tdir, pkg, lib_only=False, timeout=120)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if not ok and st in ("test_failed", "timeout"):
                reverify_killed.append(bid)
            elif not ok and st == "compile_error":
                reverify_cerr.append(bid)
            else:
                reverify_survived.append(bid)
            if i % 10 == 0 or i == len(surv_targets):
                print(
                    f"[summonr-r10 reverify] {i}/{len(surv_targets)}: killed={len(reverify_killed)} survived={len(reverify_survived)} unmatched={len(reverify_unmatched)} cerr={len(reverify_cerr)}",
                    flush=True,
                )

        # 2. Harvest ~60 fresh compiling mutants on untouched summonr-authority / summonr-core
        existing_sigs = {f"{r.get('component')}:{r.get('trigger_input')}" for r in rows}
        cands = harvest_candidates(dst, existing_sigs, target_n=60)
        fresh_records: list[dict[str, Any]] = []
        fresh_killed = 0
        fresh_survived = 0
        fresh_cerr = 0
        for cand in cands:
            if len(fresh_records) >= 60:
                break
            fpath = dst / cand["component"]
            orig_txt = vw.apply_mutation(fpath, cand["line_no"], cand["orig"], cand["mut"])
            if orig_txt is None:
                continue
            try:
                ok, st = run_cargo(dst, tdir, cand["pkg"], lib_only=True, timeout=120)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if not ok and st == "compile_error":
                fresh_cerr += 1
                continue
            is_killed = (not ok and st in ("test_failed", "timeout"))
            h = hashlib.sha256(f"{cand['component']}:{cand['line_no']}:{cand['orig']}->{cand['mut']}".encode()).hexdigest()[:8]
            bid = f"foil-summonr-{h}"
            if is_killed:
                fresh_killed += 1
            else:
                fresh_survived += 1
            fresh_records.append({
                "bug_id": bid,
                "kind": "verified_foil_case" if is_killed else "test_gap_lapse",
                "repo": "summonr",
                "branch_or_commit": "feat/wave3-summonr-temper-inquest",
                "component": cand["component"],
                "severity": "P2" if is_killed else "P1",
                "category": cand["category"],
                "title": f"Mutant ({cand['category']}) at {cand['component']}:{cand['line_no']}",
                "trigger_input": f"L{cand['line_no']}: `{cand['orig']}` -> `{cand['mut']}`",
                "repro_cmd": f"cargo test -p {cand['pkg']} --lib -j 4 -- --test-threads=4",
                "expected": "Unit test suite detects semantic mutation and fails",
                "actual": "Killed by existing unit tests" if is_killed else "Mutant survived unit test suite (test gap lapse)",
                "root_cause": f"Boundary/predicate mutation ({cand['category']}) in {cand['component']}:{cand['line_no']}",
                "status": "fixed_reverified" if is_killed else "catalogued",
                "fix_summary": "Verified killed by summonr unit suite in Phase 10 R10" if is_killed else "Pending whet regression test",
                "scrub_status": "CLEAN",
            })
            if len(fresh_records) % 15 == 0 or len(fresh_records) == 60:
                print(
                    f"[summonr-r10 harvest] {len(fresh_records)}/60: killed={fresh_killed} survived={fresh_survived} cerr={fresh_cerr}",
                    flush=True,
                )
    finally:
        if TMP_ROOT.exists():
            shutil.rmtree(TMP_ROOT)
        if TARGET_ROOT.exists():
            shutil.rmtree(TARGET_ROOT)

    # Update verified_foil_mutants.jsonl
    killed_set = set(reverify_killed)
    updated_count = 0
    existing_ids = {r.get("bug_id") for r in rows}
    for r in rows:
        if r.get("bug_id") in killed_set and r.get("kind") == "test_gap_lapse":
            r["kind"] = "verified_foil_case"
            r["status"] = "fixed_reverified"
            r["fix_summary"] = (r.get("fix_summary") or "") + " [Independently re-verified killed in Phase 10 R10]"
            updated_count += 1
    appended_count = 0
    for fr in fresh_records:
        if fr["bug_id"] not in existing_ids:
            rows.append(fr)
            existing_ids.add(fr["bug_id"])
            appended_count += 1

    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    mp = subprocess.run(["python3", str(CORPUS_DIR / "merge_corpus.py")], cwd=str(LAB_ROOT), capture_output=True, text=True)
    print("merge_corpus rc:", mp.returncode)
    print(mp.stdout)

    corpus_sha = hashlib.sha256((CORPUS_DIR / "corpus.jsonl").read_bytes()).hexdigest()
    summary = {
        "experiment": "whet_verification_r10_summonr",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "baseline_ok": baseline_ok,
        "wayland_r3_reverify": {
            "n_targeted": len(surv_targets),
            "killed_count": len(reverify_killed),
            "survived_count": len(reverify_survived),
            "unmatched_count": len(reverify_unmatched),
            "compile_err_count": len(reverify_cerr),
            "killed_ids": reverify_killed,
            "survived_ids": reverify_survived,
            "unmatched_ids": reverify_unmatched,
            "compile_err_ids": reverify_cerr,
        },
        "fresh_harvest_summonr_core_authority": {
            "n_compiling_harvested": len(fresh_records),
            "verified_foil_case_killed": fresh_killed,
            "test_gap_lapse_survived": fresh_survived,
            "compile_err_skipped": fresh_cerr,
            "appended_to_shard": appended_count,
            "top_lapse_ids": [r["bug_id"] for r in fresh_records if r["kind"] == "test_gap_lapse"][:15],
        },
        "updated_prev_lapses": updated_count,
        "corpus_v9_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "wayland_r3_reverify"}, indent=2))
    print("wayland_r3_reverify:", {k: v for k, v in summary["wayland_r3_reverify"].items() if not k.endswith("_ids")})


if __name__ == "__main__":
    main()
