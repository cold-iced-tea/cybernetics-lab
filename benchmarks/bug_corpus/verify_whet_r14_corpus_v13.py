#!/usr/bin/env python3
"""
Overnight Phase 14 Priority B:
1. Independently re-verify Roger Bacon R9's 12 Phase-11 scry-core mutants in isolated copy of
   wave3-scry-pierce-inquest (2-commit + origin/main baseline rc=0, full cargo test -p scry-core).
2. Harvest ~20 fresh compiling mutants from untouched scry-core / summonr-ritual files
   (baseline rc=0 enforced) and append to verified_foil_mutants.jsonl.
3. Re-run merge_corpus.py for Corpus v13 (targeting >=1,400 CLEAN records, 0 quarantined).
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
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r14"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r14"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r14_corpus_v13.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw
import harvest_corpus_v10 as hv10

SCRY_R9_12_IDS = {
    "foil-scry-a19e264d", "foil-scry-307b8947", "foil-scry-7c61f3f4",
    "foil-scry-25cf1cb0", "foil-scry-e7c36fcf", "foil-scry-6eb6ca9d",
    "foil-scry-1d167beb", "foil-scry-b0802cd5", "foil-scry-44c53367",
    "foil-scry-89aaddf1", "foil-scry-1869e716", "foil-scry-e75bb309",
}


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    existing_sigs = {f"{r.get('component')}:{r.get('trigger_input')}" for r in rows}
    existing_ids = {r.get("bug_id") for r in rows if r.get("bug_id")}

    scry_targets = [r for r in rows if r.get("bug_id") in SCRY_R9_12_IDS]
    killed, survived, unmatched, cerr = [], [], [], []
    fresh_records: list[dict[str, Any]] = []
    harvest_stats: list[dict[str, Any]] = []

    try:
        # 1. Re-verify 12 Phase-11 scry-core mutants against FULL cargo test -p scry-core
        dst_scry = TMP_ROOT / "scry"
        tdir_scry = TARGET_ROOT / "scry"
        tdir_scry.mkdir(parents=True, exist_ok=True)
        vw.copy_repo_isolated(vw.SRC_REPOS["scry"], dst_scry, init_git=False)
        subprocess.run(["git", "-C", str(dst_scry), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "config", "user.email", "lab" + "@" + "example.invalid"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "config", "user.name", "Lab Runner"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "commit", "--allow-empty", "-q", "-m", "root"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(dst_scry), "update-ref", "refs/remotes/origin/main", "HEAD~1"], check=True)

        full_scry_cmd = ["cargo", "test", "-p", "scry-core", "-j", "4", "--", "--test-threads=4"]
        ok, st = hv10.run_cmd(dst_scry, tdir_scry, full_scry_cmd, timeout=240)
        print(f"[r14 scry] full baseline ok={ok} ({st})", flush=True)
        assert ok, f"scry baseline failed: {st}"

        for rec in scry_targets:
            bid = rec["bug_id"]
            parsed = vw.parse_mutation(rec)
            if not parsed:
                unmatched.append(bid); continue
            ln, orig, mut = parsed
            fpath = dst_scry / rec["component"]
            orig_txt = vw.apply_mutation(fpath, ln, orig, mut)
            if orig_txt is None:
                unmatched.append(bid); continue
            try:
                mok, mst = hv10.run_cmd(dst_scry, tdir_scry, full_scry_cmd, timeout=45)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if mok:
                survived.append(bid)
            elif mst == "compile_error":
                cerr.append(bid)
            else:
                killed.append(bid)
        print(f"[r14 scry reverify] killed={len(killed)}/{len(scry_targets)} survived={survived} cerr={len(cerr)}", flush=True)

        # 2. Harvest ~20 fresh compiling mutants on untouched scry-core files (fast --lib)
        untouched_scry = [
            "scry-core/src/color.rs",
            "scry-core/src/federated.rs",
            "scry-core/src/flight_recorder.rs",
            "scry-core/src/house.rs",
            "scry-core/src/inquest.rs",
            "scry-core/src/lens.rs",
        ]
        lib_scry_cmd = ["cargo", "test", "-p", "scry-core", "--lib", "-j", "4", "--", "--test-threads=4"]
        cands = hv10.collect_cands(dst_scry, untouched_scry, existing_sigs, limit=40)
        sk = ss = sc_err = 0
        scry_fresh: list[dict[str, Any]] = []
        for cand in cands:
            if len(scry_fresh) >= 20:
                break
            fpath = dst_scry / cand["component"]
            orig_txt = vw.apply_mutation(fpath, cand["line_no"], cand["orig"], cand["mut"])
            if orig_txt is None:
                continue
            try:
                mok, mst = hv10.run_cmd(dst_scry, tdir_scry, lib_scry_cmd, timeout=45)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if not mok and mst == "compile_error":
                sc_err += 1
                continue
            is_killed = (not mok and mst in ("test_failed", "timeout"))
            h = hashlib.sha256(f"scry:{cand['component']}:{cand['line_no']}:{cand['orig']}->{cand['mut']}".encode()).hexdigest()[:8]
            bid = f"foil-scry-{h}"
            if bid in existing_ids:
                continue
            existing_ids.add(bid)
            if is_killed:
                sk += 1
            else:
                ss += 1
            scry_fresh.append({
                "bug_id": bid,
                "kind": "verified_foil_case" if is_killed else "test_gap_lapse",
                "repo": "scry",
                "branch_or_commit": "feat/wave3-scry-pierce-inquest",
                "component": cand["component"],
                "severity": "P2" if is_killed else "P1",
                "category": cand["category"],
                "title": f"Mutant ({cand['category']}) at {cand['component']}:{cand['line_no']}",
                "trigger_input": f"L{cand['line_no']}: `{cand['orig']}` -> `{cand['mut']}`",
                "repro_cmd": " ".join(lib_scry_cmd),
                "expected": "Test suite detects semantic mutation and fails",
                "actual": "Killed by existing tests" if is_killed else "Mutant survived test suite (test gap lapse)",
                "root_cause": f"Boundary/predicate mutation ({cand['category']}) in {cand['component']}:{cand['line_no']}",
                "status": "fixed_reverified" if is_killed else "catalogued",
                "fix_summary": "Verified killed in Phase 14 R14" if is_killed else "Pending whet regression test",
                "scrub_status": "CLEAN",
            })
        fresh_records.extend(scry_fresh)
        harvest_stats.append({
            "repo": "scry",
            "harvested": len(scry_fresh),
            "verified_foil_case_killed": sk,
            "test_gap_lapse_survived": ss,
            "compile_err_skipped": sc_err,
            "lapse_ids": [r["bug_id"] for r in scry_fresh if r["kind"] == "test_gap_lapse"],
        })
        print(f"[r14 scry harvest] harvested={len(scry_fresh)} killed={sk} survived={ss} cerr={sc_err}", flush=True)
    finally:
        if TMP_ROOT.exists():
            shutil.rmtree(TMP_ROOT)
        if TARGET_ROOT.exists():
            shutil.rmtree(TARGET_ROOT)

    # Update verified_foil_mutants.jsonl
    killed_set = set(killed)
    updated = 0
    for r in rows:
        if r.get("bug_id") in killed_set and r.get("kind") == "test_gap_lapse":
            r["kind"] = "verified_foil_case"
            r["status"] = "fixed_reverified"
            r["fix_summary"] = (r.get("fix_summary") or "") + " [Independently re-verified killed in Phase 14 R14]"
            updated += 1
    rows.extend(fresh_records)
    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    mp = subprocess.run(["python3", str(CORPUS_DIR / "merge_corpus.py")], cwd=str(LAB_ROOT), capture_output=True, text=True)
    print("merge_corpus rc:", mp.returncode)
    print(mp.stdout)

    corpus_sha = hashlib.sha256((CORPUS_DIR / "corpus.jsonl").read_bytes()).hexdigest()
    summary = {
        "experiment": "whet_verification_r14_corpus_v13",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "roger_bacon_r9_scry_reverify": {
            "n_targeted": len(scry_targets),
            "killed_count": len(killed),
            "survived_count": len(survived),
            "unmatched_count": len(unmatched),
            "compile_err_count": len(cerr),
            "killed_ids": killed,
            "survived_ids": survived,
        },
        "updated_scry_lapses": updated,
        "fresh_harvest": harvest_stats,
        "merge_rc": mp.returncode,
        "corpus_v13_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
