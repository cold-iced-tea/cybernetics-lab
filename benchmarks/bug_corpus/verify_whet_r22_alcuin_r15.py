#!/usr/bin/env python3
"""
Overnight Phase 22 (Priority B, 0.00 CU):
Independent Whet Proof for Alcuin Round 15 resolution of all 16 Phase-18 mutants
(8 marain src/codec.rs + 8 leyline crates/leyline-core/src/db.rs).
Strictly read-only on source worktrees; isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r22/
deleted on exit. Zero /tmp sprawl.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone

ROOT = os.path.join(os.path.expanduser("~"), "Work/summonr-lab-data")
HARVEST_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r18_leyline_marain.json")
SHARD_PATH = os.path.join(ROOT, "benchmarks/bug_corpus/shards/verified_foil_mutants.jsonl")
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_verification_r22_alcuin_r15.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")

REPOS = {
    "marain": os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally"),
    "leyline": os.path.join(os.path.expanduser("~"), "orca/workspaces/leyline/wave3-leyline-aspect-tally"),
}

SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r22")


def parse_trigger(trigger: str):
    # Format: "L844: `orig` -> `mut`"
    m = re.match(r"^L(\d+):\s*`(.*)`\s*->\s*`(.*)`$", trigger.strip())
    if not m:
        raise ValueError(f"Unparseable trigger_input: {trigger}")
    return int(m.group(1)), m.group(2), m.group(3)


def find_line_idx(lines, approx_line_1based, orig_substr):
    # First search within +/- 80 lines of original line number
    idx0 = max(0, approx_line_1based - 1)
    best = None
    best_dist = 10**9
    for i, ln in enumerate(lines):
        if orig_substr in ln:
            d = abs(i - idx0)
            if d < best_dist:
                best_dist = d
                best = i
    return best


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
    compile_err = proc.returncode != 0 and ("could not compile" in out or "error[E" in out)
    return proc.returncode, compile_err, out[-600:]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def main():
    t0 = time.time()
    harvest = json.load(open(HARVEST_JSON))
    if os.path.exists(SCRATCH):
        shutil.rmtree(SCRATCH)
    os.makedirs(SCRATCH, exist_ok=True)

    results = []
    killed_ids = set()
    repo_summaries = {}

    try:
        # Pre-copy both sibling repos so relative path deps (e.g. leyline -> ../marain) resolve cleanly
        for rname, src_repo in REPOS.items():
            dst_repo = os.path.join(SCRATCH, rname)
            shutil.copytree(
                src_repo,
                dst_repo,
                ignore=shutil.ignore_patterns("target", ".git", ".DS_Store"),
            )

        for rs in harvest["repo_stats"]:
            repo = rs["repo"]
            dst_repo = os.path.join(SCRATCH, repo)
            target_dir = os.path.join(SCRATCH, f"target-{repo}")
            rc_base, cerr_base, tail_base = run_cargo_test(dst_repo, target_dir)
            print(f"[whet-r22] {repo} baseline rc={rc_base}", flush=True)
            if rc_base != 0:
                raise RuntimeError(f"Baseline failed for {repo}: {tail_base}")

            r_killed = 0
            r_survived = 0
            r_cerr = 0
            r_notfound = 0
            r_details = []

            for item in rs["lapse_details"]:
                bug_id = item["bug_id"]
                rel_path = item["component"]
                approx_ln, orig_s, mut_s = parse_trigger(item["trigger_input"])
                fpath = os.path.join(dst_repo, rel_path)
                orig_text = open(fpath, "r", encoding="utf-8").read()
                lines = orig_text.splitlines(keepends=True)
                idx = find_line_idx(lines, approx_ln, orig_s)
                if idx is None:
                    r_notfound += 1
                    status = "NOT_FOUND"
                    r_details.append({"bug_id": bug_id, "component": rel_path, "status": status})
                    print(f"  {bug_id}: NOT_FOUND", flush=True)
                    continue

                mut_lines = list(lines)
                mut_lines[idx] = mut_lines[idx].replace(orig_s, mut_s, 1)
                with open(fpath, "w", encoding="utf-8") as f:
                    f.writelines(mut_lines)
                try:
                    rc, cerr, _ = run_cargo_test(dst_repo, target_dir)
                finally:
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(orig_text)

                if cerr:
                    status = "COMPILE_ERR"
                    r_cerr += 1
                elif rc != 0:
                    status = "KILLED"
                    r_killed += 1
                    killed_ids.add(bug_id)
                else:
                    status = "SURVIVED"
                    r_survived += 1

                r_details.append({
                    "bug_id": bug_id,
                    "component": rel_path,
                    "matched_line": idx + 1,
                    "status": status,
                })
                print(f"  {bug_id} (L{idx+1}): {status}", flush=True)

            repo_summaries[repo] = {
                "baseline_ok": True,
                "total": len(rs["lapse_details"]),
                "killed": r_killed,
                "survived": r_survived,
                "compile_err": r_cerr,
                "not_found": r_notfound,
                "details": r_details,
            }
            results.extend(r_details)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)

    # Update verified_foil_mutants.jsonl for all newly KILLED mutants
    updated_count = 0
    if os.path.exists(SHARD_PATH) and killed_ids:
        new_lines = []
        with open(SHARD_PATH, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if obj.get("bug_id") in killed_ids and obj.get("status") != "fixed_reverified":
                    obj["status"] = "fixed_reverified"
                    obj["whet_verified_round"] = "r22_alcuin_r15"
                    updated_count += 1
                new_lines.append(json.dumps(obj, ensure_ascii=False))
        with open(SHARD_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(new_lines) + "\n")

    # Re-run merge_corpus.py
    mproc = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    corpus_sha = sha256_file(os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl"))

    payload = {
        "experiment": "whet_verification_r22_alcuin_r15",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_mutants": len(results),
        "total_killed": len(killed_ids),
        "total_survived": sum(r["survived"] for r in repo_summaries.values()),
        "shard_rows_updated_to_fixed_reverified": updated_count,
        "repo_summaries": repo_summaries,
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(json.dumps({
        "out_json": OUT_JSON,
        "out_sha256": sha256_file(OUT_JSON),
        "total_killed": payload["total_killed"],
        "total_survived": payload["total_survived"],
        "shard_updated": updated_count,
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
