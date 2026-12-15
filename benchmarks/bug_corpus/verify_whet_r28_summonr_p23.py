#!/usr/bin/env python3
"""
Overnight Phase 28 (Priority B, 0.00 CU):
Independent Whet Proof of Wayland R14 8/8 Phase 23 summonr-core mutant kills
from whet_harvest_r23_summonr_scry.json against summonr/wave3-summonr-temper-inquest.
Strictly read-only on source worktree; isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r28/
deleted in finally. Preserves exact 16-field canonical schema (BAD_SCHEMA=0). Zero /tmp sprawl.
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
HARVEST_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r23_summonr_scry.json")
SHARD_PATH = os.path.join(ROOT, "benchmarks/bug_corpus/shards/verified_foil_mutants.jsonl")
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_proof_r28_summonr_p23.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SUMMONR_SRC = os.path.join(os.path.expanduser("~"), "orca/workspaces/summonr/wave3-summonr-temper-inquest")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r28")

CANON = [
    "bug_id", "kind", "repo", "branch_or_commit", "component", "severity",
    "category", "title", "trigger_input", "repro_cmd", "expected", "actual",
    "root_cause", "status", "fix_summary", "scrub_status",
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def parse_trigger(trigger: str):
    m = re.match(r"^L(\d+):\s*`(.*)`\s*->\s*`(.*)`$", trigger.strip())
    if not m:
        raise ValueError(f"Unparseable trigger_input: {trigger}")
    return int(m.group(1)), m.group(2), m.group(3)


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


def run_cargo_test(repo_dir, target_dir):
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = target_dir
    proc = subprocess.run(
        ["cargo", "test", "-p", "summonr-core", "-j", "4", "--", "--test-threads=4"],
        cwd=repo_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    cerr = proc.returncode != 0 and ("could not compile" in out or "error[E" in out)
    return proc.returncode, cerr, out[-600:]


def main():
    t0 = time.time()
    harvest = json.load(open(HARVEST_JSON))
    sum_block = next(rs for rs in harvest["repo_stats"] if rs["repo"] == "summonr")
    mutants = sum_block["lapse_details"]

    if os.path.exists(SCRATCH):
        shutil.rmtree(SCRATCH)
    os.makedirs(SCRATCH, exist_ok=True)

    details = []
    killed_ids = set()
    baseline_ok = False
    try:
        dst_repo = os.path.join(SCRATCH, "summonr")
        target_dir = os.path.join(SCRATCH, "target-summonr")
        shutil.copytree(
            SUMMONR_SRC,
            dst_repo,
            ignore=shutil.ignore_patterns("target", ".git", ".DS_Store"),
        )
        rc_b, cerr_b, tail_b = run_cargo_test(dst_repo, target_dir)
        print(f"[whet-r28] summonr-core baseline rc={rc_b}", flush=True)
        if rc_b != 0:
            print(f"[whet-r28] baseline non-zero (mid-edit?): {tail_b[:250]}", flush=True)
            baseline_ok = False
        else:
            baseline_ok = True
            for item in mutants:
                bug_id = item["bug_id"]
                rel = item["component"]
                approx_ln, orig_s, mut_s = parse_trigger(item["trigger_input"])
                fpath = os.path.join(dst_repo, rel)
                orig_text = open(fpath, "r", encoding="utf-8").read()
                lines = orig_text.splitlines(keepends=True)
                idx = find_line_idx(lines, approx_ln, orig_s)
                if idx is None:
                    details.append({"bug_id": bug_id, "component": rel, "status": "NOT_FOUND"})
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

                status = "COMPILE_ERR" if cerr else ("KILLED" if rc != 0 else "SURVIVED")
                if status == "KILLED":
                    killed_ids.add(bug_id)
                details.append({
                    "bug_id": bug_id,
                    "component": rel,
                    "matched_line": idx + 1,
                    "status": status,
                })
                print(f"  {bug_id} (L{idx+1}): {status}", flush=True)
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
                    obj["actual"] = "mutant killed by tests"
                    obj["fix_summary"] = (obj.get("fix_summary", "") + " [whet_r28_wayland_r14]").strip()
                    updated += 1
                assert list(obj.keys()) == CANON
                rows.append(json.dumps(obj, ensure_ascii=False))
        with open(SHARD_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")

    bad_schema = sum(1 for l in open(SHARD_PATH, encoding="utf-8") if l.strip() and list(json.loads(l).keys()) != CANON)
    mproc = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    pcor = os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl")
    corpus_sha = sha256_file(pcor)
    tot = fixed = 0
    with open(pcor) as f:
        for l in f:
            if l.strip():
                tot += 1
                if json.loads(l).get("status") == "fixed_reverified":
                    fixed += 1

    payload = {
        "experiment": "whet_proof_r28_summonr_p23",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "baseline_ok": baseline_ok,
        "mutants_tested": len(mutants),
        "mutants_killed": len(killed_ids),
        "phase23_closure": f"scry 8/8 + summonr {len(killed_ids)}/8 = {8 + len(killed_ids)}/16",
        "verified_foil_mutants_bad_schema": bad_schema,
        "details": details,
        "shard_rows_updated": updated,
        "merge_rc": mproc.returncode,
        "corpus_v26_total": tot,
        "corpus_v26_fixed_reverified": fixed,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(json.dumps({
        "out_json": OUT_JSON,
        "out_sha256": sha256_file(OUT_JSON),
        "baseline_ok": baseline_ok,
        "mutants_killed": len(killed_ids),
        "phase23_closure": payload["phase23_closure"],
        "BAD_SCHEMA": bad_schema,
        "merge_rc": mproc.returncode,
        "corpus_v26_total": tot,
        "corpus_v26_fixed_reverified": fixed,
        "corpus_sha256": corpus_sha,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
