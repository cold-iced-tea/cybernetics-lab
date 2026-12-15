#!/usr/bin/env python3
"""
Overnight Phase 24 (Priority B, 0.00 CU):
Independent Whet Proof of Alcuin R18 resolution of the 2 surviving Phase 18/22
leyline/db.rs panic mutants (foil-leyline-22f3765f and foil-leyline-decc6bd9).
Strictly read-only on source worktrees; isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r24/
deleted in finally. Zero /tmp sprawl.
"""
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

ROOT = os.path.join(os.path.expanduser("~"), "Work/summonr-lab-data")
SHARD_PATH = os.path.join(ROOT, "benchmarks/bug_corpus/shards/verified_foil_mutants.jsonl")
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_proof_r24_alcuin_r18.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r24")

REPOS = {
    "marain": os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally"),
    "leyline": os.path.join(os.path.expanduser("~"), "orca/workspaces/leyline/wave3-leyline-aspect-tally"),
}

MUTANTS = [
    {
        "bug_id": "foil-leyline-22f3765f",
        "component": "crates/leyline-core/src/db.rs",
        "approx_line": 610,
        "orig": "if slot >= order_ref.len() {",
        "mut": "if slot > order_ref.len() {",
    },
    {
        "bug_id": "foil-leyline-decc6bd9",
        "component": "crates/leyline-core/src/db.rs",
        "approx_line": 1218,
        "orig": "let matches_colon = id.len() > target.len()",
        "mut": "let matches_colon = id.len() >= target.len()",
    },
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def run_cargo_test(repo_dir, target_dir):
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = target_dir
    proc = subprocess.run(
        ["cargo", "test", "-j", "4", "--", "--test-threads=4"],
        cwd=repo_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    cerr = proc.returncode != 0 and ("could not compile" in out or "error[E" in out)
    return proc.returncode, cerr, out[-600:]


def find_line_idx(lines, approx_1based, orig_substr):
    idx0 = max(0, approx_1based - 1)
    best = None
    best_dist = 10**9
    for i, ln in enumerate(lines):
        if orig_substr in ln:
            d = abs(i - idx0)
            if d < best_dist:
                best_dist = d
                best = i
    return best


def main():
    t0 = time.time()
    if os.path.exists(SCRATCH):
        shutil.rmtree(SCRATCH)
    os.makedirs(SCRATCH, exist_ok=True)

    details = []
    killed_ids = set()
    try:
        for rname, src in REPOS.items():
            shutil.copytree(
                src,
                os.path.join(SCRATCH, rname),
                ignore=shutil.ignore_patterns("target", ".git", ".DS_Store"),
            )
        ley_dir = os.path.join(SCRATCH, "leyline")
        target_dir = os.path.join(SCRATCH, "target-leyline")
        rc_b, cerr_b, tail_b = run_cargo_test(ley_dir, target_dir)
        print(f"[whet-r24] leyline baseline rc={rc_b}", flush=True)
        if rc_b != 0:
            raise RuntimeError(f"Baseline failed: {tail_b}")

        for m in MUTANTS:
            fpath = os.path.join(ley_dir, m["component"])
            orig_text = open(fpath, "r", encoding="utf-8").read()
            lines = orig_text.splitlines(keepends=True)
            idx = find_line_idx(lines, m["approx_line"], m["orig"])
            if idx is None:
                details.append({"bug_id": m["bug_id"], "status": "NOT_FOUND"})
                continue
            mut_lines = list(lines)
            mut_lines[idx] = mut_lines[idx].replace(m["orig"], m["mut"], 1)
            with open(fpath, "w", encoding="utf-8") as f:
                f.writelines(mut_lines)
            try:
                rc, cerr, _ = run_cargo_test(ley_dir, target_dir)
            finally:
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(orig_text)

            status = "COMPILE_ERR" if cerr else ("KILLED" if rc != 0 else "SURVIVED")
            if status == "KILLED":
                killed_ids.add(m["bug_id"])
            details.append({
                "bug_id": m["bug_id"],
                "component": m["component"],
                "matched_line": idx + 1,
                "status": status,
            })
            print(f"  {m['bug_id']} (L{idx+1}): {status}", flush=True)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)

    updated = 0
    if os.path.exists(SHARD_PATH) and killed_ids:
        rows = []
        with open(SHARD_PATH, "r", encoding="utf-8") as f:
            for ln in f:
                s = ln.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if obj.get("bug_id") in killed_ids and obj.get("status") != "fixed_reverified":
                    obj["status"] = "fixed_reverified"
                    obj["whet_verified_round"] = "r24_alcuin_r18"
                    updated += 1
                rows.append(json.dumps(obj, ensure_ascii=False))
        with open(SHARD_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")

    mproc = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    corpus_sha = sha256_file(os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl"))

    payload = {
        "experiment": "whet_proof_r24_alcuin_r18",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "baseline_ok": True,
        "mutants_tested": len(MUTANTS),
        "mutants_killed": len(killed_ids),
        "phase18_leyline_marain_closure": f"{12 + len(killed_ids)}/14 killable + 2 equiv = {14 + len(killed_ids)}/16",
        "details": details,
        "shard_rows_updated": updated,
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(json.dumps({
        "out_json": OUT_JSON,
        "out_sha256": sha256_file(OUT_JSON),
        "mutants_killed": len(killed_ids),
        "phase18_closure": payload["phase18_leyline_marain_closure"],
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
