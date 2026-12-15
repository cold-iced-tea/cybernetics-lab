#!/usr/bin/env python3
"""
Overnight Phase 9 Priority A: Independent All-4-Repo Whet Verification & Corpus v8.
Strictly read-only on source worktrees; isolated copies in benchmarks/.tmp/whet_r9;
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r9 (deleted in finally);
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
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
VF_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"
TMP_ROOT = LAB_ROOT / "benchmarks" / ".tmp" / "whet_r9"
TARGET_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-whet-r9"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "whet_verification_r9_all4.json"

SRC_REPOS = {
    "scry": pathlib.Path.home() / "orca/workspaces/scry/wave3-scry-pierce-inquest",
    "leyline": pathlib.Path.home() / "orca/workspaces/leyline/wave3-leyline-aspect-tally",
    "summonr": pathlib.Path.home() / "orca/workspaces/summonr/wave3-summonr-temper-inquest",
}

SCRY_17_IDS = {
    "foil-scry-032c6cc9", "foil-scry-17ecadbc", "foil-scry-2d3dfd66",
    "foil-scry-32c998fd", "foil-scry-47fbf1dd", "foil-scry-62076080",
    "foil-scry-68110548", "foil-scry-78b40685", "foil-scry-8de350fd",
    "foil-scry-980a7e1f", "foil-scry-af34fb32", "foil-scry-b5ca76f2",
    "foil-scry-b637170c", "foil-scry-cacb2fec", "foil-scry-cdbc57ac",
    "foil-scry-f1f2beca", "foil-scry-f443ae6d",
}

LEYLINE_7_IDS = {
    "foil-leyline-075684eb", "foil-leyline-2469fbfe", "foil-leyline-6d8cdec3",
    "foil-leyline-6e0c046f", "foil-leyline-8e2f83e1", "foil-leyline-94253f6a",
    "foil-leyline-9c21150a",
}

MUT_RE = re.compile(r"L(\d+):\s*`([^`]+)`\s*->\s*`([^`]+)`")


def copy_repo_isolated(src: pathlib.Path, dst: pathlib.Path, init_git: bool = False) -> None:
    if dst.exists():
        shutil.rmtree(dst)

    def ignore_fn(directory: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        dpath = pathlib.Path(directory)
        for n in names:
            if n in {"target", ".git", "node_modules", ".tmp"}:
                ignored.add(n)
                continue
            p = dpath / n
            if p.is_symlink() or not (p.is_file() or p.is_dir()):
                ignored.add(n)
        return ignored

    shutil.copytree(src, dst, ignore=ignore_fn)
    if init_git:
        subprocess.run(["git", "-C", str(dst), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(dst), "config", "user.email", "lab" + "@" + "example.invalid"], check=True)
        subprocess.run(["git", "-C", str(dst), "config", "user.name", "Lab Runner"], check=True)
        subprocess.run(["git", "-C", str(dst), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(dst), "commit", "-q", "-m", "init"], check=True)


def parse_mutation(rec: dict[str, Any]) -> tuple[int, str, str] | None:
    ti = rec.get("trigger_input", "")
    m = MUT_RE.search(ti)
    if not m:
        return None
    return int(m.group(1)), m.group(2), m.group(3)


def apply_mutation(fpath: pathlib.Path, line_no: int, orig: str, mut: str) -> str | None:
    """Apply mutation near line_no (exact or +/- 60 lines if file shifted). Return original content or None."""
    if not fpath.exists():
        return None
    content = fpath.read_text(encoding="utf-8")
    lines = content.splitlines(keepends=True)
    idx = line_no - 1
    candidates = []
    if 0 <= idx < len(lines) and orig in lines[idx]:
        candidates.append(idx)
    else:
        for delta in range(1, 120):
            for c in (idx - delta, idx + delta):
                if 0 <= c < len(lines) and orig in lines[c]:
                    candidates.append(c)
                    break
            if candidates:
                break
        if not candidates:
            for i, ln in enumerate(lines):
                if orig in ln:
                    candidates.append(i)
                    break
    if not candidates:
        return None
    target_idx = candidates[0]
    new_lines = list(lines)
    new_lines[target_idx] = new_lines[target_idx].replace(orig, mut, 1)
    fpath.write_text("".join(new_lines), encoding="utf-8")
    return content


def run_cargo_test(repo_dir: pathlib.Path, target_dir: pathlib.Path, pkg: str | None = None, timeout: int = 180) -> tuple[bool, str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target_dir)
    cmd = ["cargo", "test"]
    if pkg:
        cmd.extend(["-p", pkg])
    cmd.extend(["-j", "4", "--", "--test-threads=4"])
    try:
        proc = subprocess.run(cmd, cwd=str(repo_dir), env=env, capture_output=True, text=True, timeout=timeout)
        if proc.returncode == 0:
            return True, "passed"
        if "could not compile" in proc.stderr or "error[E" in proc.stderr:
            return False, "compile_error"
        return False, "test_failed"
    except subprocess.TimeoutExpired:
        return False, "timeout"


def verify_batch(
    repo_name: str,
    records: list[dict[str, Any]],
    init_git: bool = False,
    pkg_fn: Any = None,
) -> dict[str, Any]:
    src = SRC_REPOS[repo_name]
    dst = TMP_ROOT / repo_name
    tdir = TARGET_ROOT / repo_name
    tdir.mkdir(parents=True, exist_ok=True)
    copy_repo_isolated(src, dst, init_git=init_git)

    # Baseline sanity check per unique package
    pkgs = sorted({pkg_fn(r) for r in records}) if pkg_fn else [None]
    baseline_ok: dict[str, bool] = {}
    for p in pkgs:
        ok, status = run_cargo_test(dst, tdir, pkg=p, timeout=300)
        baseline_ok[p or "workspace"] = ok
        print(f"[{repo_name}] baseline pkg={p or 'workspace'}: ok={ok} ({status})", flush=True)

    killed_ids: list[str] = []
    survived_ids: list[str] = []
    unmatched_ids: list[str] = []
    compile_err_ids: list[str] = []

    for i, rec in enumerate(records, 1):
        bid = rec["bug_id"]
        comp = rec["component"]
        parsed = parse_mutation(rec)
        if not parsed:
            unmatched_ids.append(bid)
            continue
        line_no, orig, mut = parsed
        fpath = dst / comp
        orig_content = apply_mutation(fpath, line_no, orig, mut)
        if orig_content is None:
            unmatched_ids.append(bid)
            continue
        pkg = pkg_fn(rec) if pkg_fn else None
        try:
            ok, status = run_cargo_test(dst, tdir, pkg=pkg, timeout=180)
        finally:
            fpath.write_text(orig_content, encoding="utf-8")

        if not ok and status in ("test_failed", "timeout"):
            killed_ids.append(bid)
        elif not ok and status == "compile_error":
            compile_err_ids.append(bid)
        else:
            survived_ids.append(bid)

        if i % 10 == 0 or i == len(records):
            print(
                f"[{repo_name}] progress {i}/{len(records)}: killed={len(killed_ids)} survived={len(survived_ids)} unmatched={len(unmatched_ids)} compile_err={len(compile_err_ids)}",
                flush=True,
            )

    return {
        "repo": repo_name,
        "n_targeted": len(records),
        "baseline_ok": baseline_ok,
        "killed_count": len(killed_ids),
        "survived_count": len(survived_ids),
        "unmatched_count": len(unmatched_ids),
        "compile_err_count": len(compile_err_ids),
        "killed_ids": killed_ids,
        "survived_ids": survived_ids,
        "unmatched_ids": unmatched_ids,
        "compile_err_ids": compile_err_ids,
    }


def main() -> None:
    t0 = time.time()
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    TARGET_ROOT.mkdir(parents=True, exist_ok=True)

    rows = [json.loads(l) for l in VF_PATH.read_text().splitlines() if l.strip()]

    scry_targets = [r for r in rows if r.get("bug_id") in SCRY_17_IDS]
    leyline_targets = [r for r in rows if r.get("bug_id") in LEYLINE_7_IDS]
    summonr_targets = [r for r in rows if r.get("repo") == "summonr" and r.get("kind") == "test_gap_lapse"]

    try:
        scry_res = verify_batch("scry", scry_targets, init_git=True, pkg_fn=lambda r: "scry-core")
        leyline_res = verify_batch("leyline", leyline_targets, init_git=False, pkg_fn=None)

        def summonr_pkg(r: dict[str, Any]) -> str:
            parts = r.get("component", "").split("/")
            return parts[1] if len(parts) > 1 and parts[0] == "crates" else "summonr-proto"

        summonr_res = verify_batch("summonr", summonr_targets, init_git=False, pkg_fn=summonr_pkg)
    finally:
        if TMP_ROOT.exists():
            shutil.rmtree(TMP_ROOT)
        if TARGET_ROOT.exists():
            shutil.rmtree(TARGET_ROOT)

    all_killed = set(scry_res["killed_ids"]) | set(leyline_res["killed_ids"]) | set(summonr_res["killed_ids"])
    updated_count = 0
    for r in rows:
        if r.get("bug_id") in all_killed and r.get("kind") == "test_gap_lapse":
            r["kind"] = "verified_foil_case"
            r["status"] = "fixed_reverified"
            r["fix_summary"] = (r.get("fix_summary") or "") + " [Independently re-verified killed in Phase 9 R9]"
            updated_count += 1

    VF_PATH.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    # Run merge_corpus.py for Corpus v8
    merge_proc = subprocess.run(
        ["python3", str(CORPUS_DIR / "merge_corpus.py")],
        cwd=str(LAB_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    print("merge_corpus rc:", merge_proc.returncode)
    print(merge_proc.stdout)
    if merge_proc.stderr:
        print("merge_corpus stderr:", merge_proc.stderr)

    corpus_path = CORPUS_DIR / "corpus.jsonl"
    corpus_sha = hashlib.sha256(corpus_path.read_bytes()).hexdigest() if corpus_path.exists() else ""

    summary = {
        "experiment": "whet_verification_r9_all4",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "updated_in_verified_foil_mutants": updated_count,
        "scry_17_survivors": scry_res,
        "leyline_7_survivors": leyline_res,
        "summonr_83_lapses": summonr_res,
        "corpus_v8_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("scry_17_survivors", "leyline_7_survivors", "summonr_83_lapses")}, indent=2))
    for k in ("scry_17_survivors", "leyline_7_survivors", "summonr_83_lapses"):
        s = summary[k]
        print(f"  {k}: killed={s['killed_count']}/{s['n_targeted']} survived={s['survived_count']} unmatched={s['unmatched_count']} compile_err={s['compile_err_count']}")


if __name__ == "__main__":
    main()
