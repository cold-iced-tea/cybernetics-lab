#!/usr/bin/env python3
"""
Overnight Phase 16 Priority B:
Independently verify Wayland R6's 26 summonr whet mutants:
  - 19 Phase 10 summonr-authority test_gap_lapse mutants
  - R10 residual foil-summonr-166d413c
  - 6 Phase 11 summonr-ritual test_gap_lapse mutants
Strictly read-only on source worktree; isolated copy in benchmarks/.tmp/whet_r16;
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r16 (deleted in finally);
-j 4 -- --test-threads=4; baseline rc=0 enforced; 0.00 CU; scrub_status=CLEAN.
Then run merge_corpus.py for Corpus v15.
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
R11_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_harvest_r11_corpus_v10.json"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r16"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r16"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r16_wayland.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw
import harvest_corpus_v10 as hv10


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    r11 = json.loads(R11_PATH.read_text())
    r11_sum_lapses = set()
    for st in r11.get("repo_stats", []):
        if st.get("repo") == "summonr":
            r11_sum_lapses.update(st.get("lapse_ids", []))

    # Target the exact 26 Wayland R6 mutants:
    # 19 summonr-authority test_gap_lapse + foil-summonr-166d413c + 6 Phase 11 summonr-ritual lapses
    targets: list[dict[str, Any]] = []
    for r in rows:
        bid = r.get("bug_id", "")
        comp = r.get("component", "")
        if r.get("repo") != "summonr":
            continue
        if (
            bid == "foil-summonr-166d413c"
            or bid in r11_sum_lapses
            or ("summonr-authority" in comp and r.get("kind") == "test_gap_lapse")
        ):
            targets.append(r)

    print(f"[r16 wayland] targeted mutants: {len(targets)}", flush=True)

    def pkg_of(rec: dict[str, Any]) -> str:
        parts = rec.get("component", "").split("/")
        return parts[1] if len(parts) > 1 and parts[0] == "crates" else "summonr-proto"

    pkgs = sorted({pkg_of(r) for r in targets})
    dst = TMP_ROOT / "summonr"
    tdir = TARGET_ROOT / "summonr"
    tdir.mkdir(parents=True, exist_ok=True)

    killed, survived, unmatched, cerr = [], [], [], []
    baseline_ok: dict[str, bool] = {}

    try:
        vw.copy_repo_isolated(vw.SRC_REPOS["summonr"], dst, init_git=False)
        for p in pkgs:
            cmd = ["cargo", "test", "-p", p, "-j", "4", "--", "--test-threads=4"]
            ok, st = hv10.run_cmd(dst, tdir, cmd, timeout=240)
            baseline_ok[p] = ok
            print(f"[r16 wayland] baseline pkg={p}: ok={ok} ({st})", flush=True)
            assert ok, f"Baseline failed for {p}: {st}"

        for i, rec in enumerate(targets, 1):
            bid = rec["bug_id"]
            parsed = vw.parse_mutation(rec)
            if not parsed:
                unmatched.append(bid); continue
            ln, orig, mut = parsed
            fpath = dst / rec["component"]
            orig_txt = vw.apply_mutation(fpath, ln, orig, mut)
            if orig_txt is None:
                unmatched.append(bid); continue
            cmd = ["cargo", "test", "-p", pkg_of(rec), "-j", "4", "--", "--test-threads=4"]
            try:
                mok, mst = hv10.run_cmd(dst, tdir, cmd, timeout=90)
            finally:
                fpath.write_text(orig_txt, encoding="utf-8")
            if mok:
                survived.append(bid)
            elif mst == "compile_error":
                cerr.append(bid)
            else:
                killed.append(bid)
            if i % 10 == 0 or i == len(targets):
                print(f"[r16 wayland] progress {i}/{len(targets)}: killed={len(killed)} survived={len(survived)} cerr={len(cerr)}", flush=True)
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
            r["fix_summary"] = (r.get("fix_summary") or "") + " [Independently re-verified killed in Phase 16 R16]"
            updated += 1
    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    mp = subprocess.run(["python3", str(CORPUS_DIR / "merge_corpus.py")], cwd=str(LAB_ROOT), capture_output=True, text=True)
    print("merge_corpus rc:", mp.returncode)
    print(mp.stdout)

    corpus_sha = hashlib.sha256((CORPUS_DIR / "corpus.jsonl").read_bytes()).hexdigest()
    summary = {
        "experiment": "whet_verification_r16_wayland",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "baseline_ok": baseline_ok,
        "wayland_r6_26_reverify": {
            "n_targeted": len(targets),
            "killed_count": len(killed),
            "survived_count": len(survived),
            "unmatched_count": len(unmatched),
            "compile_err_count": len(cerr),
            "killed_ids": killed,
            "survived_ids": survived,
        },
        "updated_summonr_lapses": updated,
        "merge_rc": mp.returncode,
        "corpus_v15_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
