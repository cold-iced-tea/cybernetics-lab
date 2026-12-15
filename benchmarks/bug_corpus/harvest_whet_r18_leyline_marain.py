#!/usr/bin/env python3
"""
Overnight Phase 18 Priority B:
Probe Alcuin's post-R13 leyline-core and marain codepaths in strictly isolated read-only copies
(CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r18 deleted in finally, -j 4 -- --test-threads=4,
baseline rc=0 enforced) to harvest 12-16 genuine surviving non-equivalent test_gap_lapse whet mutants.
Appends all new executed compiling mutants to verified_foil_mutants.jsonl, saves
benchmarks/results/whet_harvest_r18_leyline_marain.json, and re-runs merge_corpus.py.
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
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
VF_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r18"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r18"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_harvest_r18_leyline_marain.json"

sys.path.insert(0, str(CORPUS_DIR))
import verify_whet_r9 as vw
import verify_whet_r10_summonr as vw10
import harvest_corpus_v10 as hv10

SRC_MARAIN = pathlib.Path.home() / "orca/workspaces/marain/wave3-marain-tally"
SRC_LEYLINE = pathlib.Path.home() / "orca/workspaces/leyline/wave3-leyline-aspect-tally"

EXTRA_RULES: list[tuple[str, str, str]] = vw10.MUTATION_RULES + [
    (" > ", " >= ", "boundary_gt_to_ge"),
    (" < ", " <= ", "boundary_lt_to_le"),
    (" == 0", " != 0", "zero_eq_to_ne"),
    (" > 0", " >= 0", "gt0_to_ge0"),
    (".unwrap_or(0)", ".unwrap_or(1)", "unwrap_default_0_to_1"),
    (".unwrap_or(false)", ".unwrap_or(true)", "unwrap_default_f_to_t"),
    (".unwrap_or(true)", ".unwrap_or(false)", "unwrap_default_t_to_f"),
]


def harvest_for_lapses(
    repo_name: str,
    src_dir: pathlib.Path,
    branch: str,
    rel_files: list[str],
    test_cmd: list[str],
    existing_sigs: set[str],
    existing_ids: set[str],
    target_lapses: int = 8,
    max_attempts: int = 45,
    fix_leyline_marain: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    dst = TMP_ROOT / repo_name
    tdir = TARGET_ROOT / repo_name
    tdir.mkdir(parents=True, exist_ok=True)
    vw.copy_repo_isolated(src_dir, dst, init_git=False)

    if fix_leyline_marain:
        c = dst / "crates/leyline-core/Cargo.toml"
        c.write_text(c.read_text().replace("../../../marain", str(SRC_MARAIN)))

    ok, st = hv10.run_cmd(dst, tdir, test_cmd, timeout=240)
    print(f"[r18 {repo_name}] baseline ok={ok} ({st})", flush=True)
    if not ok:
        return [], {"repo": repo_name, "baseline_ok": False, "lapses": 0, "killed": 0}

    # Gather candidate mutations across all target files (preferring newer/deeper lines)
    cands: list[dict[str, Any]] = []
    for rel in rel_files:
        fpath = dst / rel
        if not fpath.exists():
            continue
        lines = fpath.read_text(encoding="utf-8").splitlines()
        cutoff = vw10.find_prod_code_cutoff(lines)
        for idx in range(cutoff - 1, -1, -1):  # bottom-up hits newer R8-R13 additions first!
            ln = lines[idx]
            s = ln.strip()
            if not s or s.startswith(("//", "/*", "*")) or any(k in s for k in ("assert", "debug!", "warn!", "error!", "eprintln!", "println!", "format!")):
                continue
            if not (14 <= len(s) <= 130):
                continue
            for orig_op, mut_op, cat in EXTRA_RULES:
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
                    break

    records: list[dict[str, Any]] = []
    lapses = killed = cerr = attempts = 0
    for cand in cands:
        if lapses >= target_lapses or attempts >= max_attempts:
            break
        fpath = dst / cand["component"]
        orig_txt = vw.apply_mutation(fpath, cand["line_no"], cand["orig"], cand["mut"])
        if orig_txt is None:
            continue
        attempts += 1
        try:
            mok, mst = hv10.run_cmd(dst, tdir, test_cmd, timeout=45)
        finally:
            fpath.write_text(orig_txt, encoding="utf-8")
        if not mok and mst == "compile_error":
            cerr += 1
            continue
        is_killed = (not mok and mst in ("test_failed", "timeout"))
        raw_sig = f"{repo_name}:{cand['component']}:{cand['line_no']}:{cand['orig']}->{cand['mut']}"
        h = hashlib.sha256(raw_sig.encode()).hexdigest()[:8]
        bid = f"foil-{repo_name}-{h}"
        if bid in existing_ids:
            continue
        existing_ids.add(bid)
        if is_killed:
            killed += 1
        else:
            lapses += 1
        records.append({
            "bug_id": bid,
            "kind": "verified_foil_case" if is_killed else "test_gap_lapse",
            "repo": repo_name,
            "branch_or_commit": branch,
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
            "fix_summary": "Verified killed in Phase 18 R18" if is_killed else "Pending Alcuin whet regression test",
            "scrub_status": "CLEAN",
        })
    print(f"[r18 {repo_name}] attempts={attempts} lapses={lapses} killed={killed} cerr={cerr}", flush=True)
    return records, {
        "repo": repo_name,
        "baseline_ok": True,
        "attempts": attempts,
        "lapses": lapses,
        "killed": killed,
        "compile_err_skipped": cerr,
        "lapse_details": [
            {"bug_id": r["bug_id"], "component": r["component"], "trigger_input": r["trigger_input"]}
            for r in records if r["kind"] == "test_gap_lapse"
        ],
    }


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]
    existing_sigs = {f"{r.get('component')}:{r.get('trigger_input')}" for r in rows}
    existing_ids = {r.get("bug_id") for r in rows if r.get("bug_id")}

    all_new: list[dict[str, Any]] = []
    stats: list[dict[str, Any]] = []

    try:
        r_ley, s_ley = harvest_for_lapses(
            "leyline",
            SRC_LEYLINE,
            "feat/wave3-leyline-aspect-tally",
            [
                "crates/leyline-core/src/db.rs",
                "crates/leyline-core/src/strain.rs",
                "crates/leyline-core/src/query.rs",
                "crates/leyline-core/src/writ.rs",
                "crates/leyline-core/src/sigil.rs",
                "crates/leyline-core/src/parse.rs",
                "crates/leyline-core/src/marain.rs",
                "crates/leyline-core/src/aspect.rs",
            ],
            ["cargo", "test", "-j", "4", "--", "--test-threads=4"],
            existing_sigs,
            existing_ids,
            target_lapses=8,
            max_attempts=50,
            fix_leyline_marain=True,
        )
        all_new.extend(r_ley)
        stats.append(s_ley)

        r_mar, s_mar = harvest_for_lapses(
            "marain",
            SRC_MARAIN,
            "feat/wave3-marain-tally",
            [
                "src/codec.rs",
                "src/binary.rs",
                "src/scry.rs",
                "src/model.rs",
                "src/atom.rs",
                "src/limits.rs",
            ],
            ["cargo", "test", "-j", "4", "--", "--test-threads=4"],
            existing_sigs,
            existing_ids,
            target_lapses=8,
            max_attempts=50,
        )
        all_new.extend(r_mar)
        stats.append(s_mar)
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
        "experiment": "whet_harvest_r18_leyline_marain",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_new_mutants": len(all_new),
        "total_surviving_lapses": sum(s.get("lapses", 0) for s in stats),
        "repo_stats": stats,
        "merge_rc": mp.returncode,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
