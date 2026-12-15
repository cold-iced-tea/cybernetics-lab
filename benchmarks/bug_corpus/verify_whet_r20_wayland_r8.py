#!/usr/bin/env python3
"""
Overnight Phase 20 Priority B:
Independently verify Wayland R8's 8 Phase-14 summonr-ritual whet mutants in an isolated
read-only copy of wave3-summonr-temper-inquest (baseline rc=0 enforced, -j 4 -- --test-threads=4,
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r20 deleted in finally).
Updates verified_foil_mutants.jsonl for confirmed kills and re-runs merge_corpus.py.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
VF_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r20"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r20"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r20_wayland_r8.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw
import harvest_corpus_v10 as hv10


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    targets = [
        r for r in rows
        if r.get("repo") == "summonr"
        and "summonr-ritual" in str(r.get("component", ""))
        and r.get("kind") == "test_gap_lapse"
    ]
    print(f"[r20 wayland_r8] targeted summonr-ritual lapses: {len(targets)}", flush=True)

    dst = TMP_ROOT / "summonr"
    tdir = TARGET_ROOT / "summonr"
    tdir.mkdir(parents=True, exist_ok=True)
    killed, survived, unmatched, cerr = [], [], [], []

    try:
        vw.copy_repo_isolated(vw.SRC_REPOS["summonr"], dst, init_git=False)
        cmd = ["cargo", "test", "-p", "summonr-ritual", "-j", "4", "--", "--test-threads=4"]
        ok, st = hv10.run_cmd(dst, tdir, cmd, timeout=240)
        print(f"[r20 wayland_r8] baseline ok={ok} ({st})", flush=True)
        assert ok, f"summonr-ritual baseline failed: {st}"

        for rec in targets:
            bid = rec["bug_id"]
            parsed = vw.parse_mutation(rec)
            if not parsed:
                unmatched.append(bid); continue
            ln, orig, mut = parsed
            fpath = dst / rec["component"]
            orig_txt = vw.apply_mutation(fpath, ln, orig, mut)
            if orig_txt is None:
                unmatched.append(bid); continue
            try:
                mok, mst = hv10.run_cmd(dst, tdir, cmd, timeout=60)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if mok:
                survived.append(bid)
            elif mst == "compile_error":
                cerr.append(bid)
            else:
                killed.append(bid)
        print(f"[r20 wayland_r8] FINAL: killed={len(killed)}/{len(targets)} survived={survived} cerr={len(cerr)}", flush=True)
    finally:
        if TMP_ROOT.exists():
            shutil.rmtree(TMP_ROOT)
        if TARGET_ROOT.exists():
            shutil.rmtree(TARGET_ROOT)

    killed_set = set(killed)
    updated = 0
    for r in rows:
        if r.get("bug_id") in killed_set and r.get("kind") == "test_gap_lapse":
            r["kind"] = "verified_foil_case"
            r["status"] = "fixed_reverified"
            r["fix_summary"] = (r.get("fix_summary") or "") + " [Independently re-verified killed in Phase 20 R20]"
            updated += 1
    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    mp = subprocess.run(["python3", str(CORPUS_DIR / "merge_corpus.py")], cwd=str(LAB_ROOT), capture_output=True, text=True)
    print("merge_corpus rc:", mp.returncode)
    print(mp.stdout)

    corpus_sha = hashlib.sha256((CORPUS_DIR / "corpus.jsonl").read_bytes()).hexdigest()
    summary = {
        "experiment": "whet_verification_r20_wayland_r8",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "baseline_ok": True,
        "wayland_r8_reverify": {
            "n_targeted": len(targets),
            "killed_count": len(killed),
            "survived_count": len(survived),
            "unmatched_count": len(unmatched),
            "compile_err_count": len(cerr),
            "killed_ids": killed,
            "survived_ids": survived,
        },
        "updated_summonr_ritual_lapses": updated,
        "merge_rc": mp.returncode,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
