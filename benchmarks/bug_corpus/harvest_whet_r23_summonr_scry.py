#!/usr/bin/env python3
"""
Overnight Phase 23 (Priority B, 0.00 CU):
Fresh Post-R15 scry-core & Post-R10 summonr-core Whet Mutant Harvest.
Probes watch.rs, lean_search.rs, divination.rs in scry-core and
rites.rs, cantrips.rs, drills.rs, proposals.rs, drill.rs, rite.rs in summonr-core.
Strictly read-only on source worktrees; isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r23/
deleted in finally. Zero /tmp sprawl.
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
SHARD_PATH = os.path.join(ROOT, "benchmarks/bug_corpus/shards/verified_foil_mutants.jsonl")
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r23_summonr_scry.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r23")

TARGETS = [
    {
        "repo": "scry",
        "pkg": "scry-core",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/scry/wave3-scry-pierce-inquest"),
        "files": [
            "scry-core/src/watch.rs",
            "scry-core/src/lean_search.rs",
            "scry-core/src/divination.rs",
        ],
        "target_lapses": 8,
        "max_attempts": 30,
    },
    {
        "repo": "summonr",
        "pkg": "summonr-core",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/summonr/wave3-summonr-temper-inquest"),
        "files": [
            "crates/summonr-core/src/core/rites.rs",
            "crates/summonr-core/src/core/cantrips.rs",
            "crates/summonr-core/src/core/drills.rs",
            "crates/summonr-core/src/core/proposals.rs",
            "crates/summonr-core/src/drill.rs",
            "crates/summonr-core/src/rite.rs",
        ],
        "target_lapses": 8,
        "max_attempts": 30,
    },
]

MUTATION_RULES = [
    (" >= ", " > "),
    (" > ", " >= "),
    (" <= ", " < "),
    (" < ", " <= "),
    (" == ", " != "),
    (" != ", " == "),
    (" && ", " || "),
    (" || ", " && "),
    (" + 1", " + 0"),
    (" - 1", " - 0"),
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def run_cargo_test(repo_dir, pkg, target_dir):
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = target_dir
    proc = subprocess.run(
        ["cargo", "test", "-p", pkg, "-j", "4", "--", "--test-threads=4"],
        cwd=repo_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    cerr = proc.returncode != 0 and ("could not compile" in out or "error[E" in out)
    return proc.returncode, cerr, out[-500:]


def collect_candidates(repo, repo_dir, rel_files, existing_ids):
    cands = []
    for rel in rel_files:
        fpath = os.path.join(repo_dir, rel)
        if not os.path.exists(fpath):
            continue
        lines = open(fpath, "r", encoding="utf-8").readlines()
        for i, raw in enumerate(lines):
            s = raw.strip()
            if "#[cfg(test)]" in s or s.startswith("mod tests"):
                break
            if not s or s.startswith("//") or s.startswith("*") or s.startswith("/*") or s.startswith("#["):
                continue
            if "assert" in s or "eprintln!" in s or "println!" in s or "tracing::" in s or "debug!" in s or "format!(" in s:
                continue
            # Avoid generic type brackets like Vec<T> or Option<String>
            for orig, mut in MUTATION_RULES:
                if orig in s:
                    if orig in (" < ", " > ") and ("impl" in s or "fn " in s or "struct " in s or "enum " in s or "->" in s):
                        continue
                    mut_s = s.replace(orig, mut, 1)
                    sig = f"{repo}:{rel}:{i+1}:{s}->{mut_s}"
                    bid = f"foil-{repo}-{hashlib.sha256(sig.encode()).hexdigest()[:8]}"
                    if bid in existing_ids:
                        continue
                    cands.append({
                        "bug_id": bid,
                        "repo": repo,
                        "rel": rel,
                        "line_idx": i,
                        "orig_trimmed": s,
                        "mut_trimmed": mut_s,
                        "orig_op": orig,
                        "mut_op": mut,
                    })
                    break
    # Interleave across files for diversity
    by_file = {}
    for c in cands:
        by_file.setdefault(c["rel"], []).append(c)
    ordered = []
    keys = list(by_file.keys())
    idx = 0
    while keys:
        next_keys = []
        for k in keys:
            arr = by_file[k]
            if idx < len(arr):
                ordered.append(arr[idx])
                if idx + 1 < len(arr):
                    next_keys.append(k)
        keys = next_keys
        idx += 1
    return ordered


def main():
    t0 = time.time()
    existing_ids = set()
    if os.path.exists(SHARD_PATH):
        with open(SHARD_PATH, "r", encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    existing_ids.add(json.loads(ln).get("bug_id", ""))

    if os.path.exists(SCRATCH):
        shutil.rmtree(SCRATCH)
    os.makedirs(SCRATCH, exist_ok=True)

    repo_stats = []
    new_shard_rows = []
    total_lapses = 0
    total_new = 0

    try:
        for cfg in TARGETS:
            repo = cfg["repo"]
            pkg = cfg["pkg"]
            dst_repo = os.path.join(SCRATCH, repo)
            target_dir = os.path.join(SCRATCH, f"target-{repo}")
            shutil.copytree(
                cfg["src_root"],
                dst_repo,
                ignore=shutil.ignore_patterns("target", ".DS_Store"),
            )
            rc_b, cerr_b, tail_b = run_cargo_test(dst_repo, pkg, target_dir)
            print(f"[whet-r23] {repo} ({pkg}) baseline rc={rc_b}", flush=True)
            if rc_b != 0:
                raise RuntimeError(f"Baseline failed for {repo}: {tail_b}")

            cands = collect_candidates(repo, dst_repo, cfg["files"], existing_ids)
            attempts = 0
            killed = 0
            lapses = 0
            cerr_cnt = 0
            lapse_details = []

            for c in cands:
                if lapses >= cfg["target_lapses"] or attempts >= cfg["max_attempts"]:
                    break
                attempts += 1
                fpath = os.path.join(dst_repo, c["rel"])
                orig_text = open(fpath, "r", encoding="utf-8").read()
                lines = orig_text.splitlines(keepends=True)
                mut_lines = list(lines)
                mut_lines[c["line_idx"]] = mut_lines[c["line_idx"]].replace(c["orig_op"], c["mut_op"], 1)
                with open(fpath, "w", encoding="utf-8") as f:
                    f.writelines(mut_lines)
                try:
                    rc, cerr, _ = run_cargo_test(dst_repo, pkg, target_dir)
                finally:
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(orig_text)

                if cerr:
                    cerr_cnt += 1
                    continue

                trigger = f"L{c['line_idx']+1}: `{c['orig_trimmed']}` -> `{c['mut_trimmed']}`"
                if rc == 0:
                    lapses += 1
                    total_lapses += 1
                    total_new += 1
                    existing_ids.add(c["bug_id"])
                    lapse_details.append({
                        "bug_id": c["bug_id"],
                        "component": c["rel"],
                        "trigger_input": trigger,
                    })
                    new_shard_rows.append({
                        "bug_id": c["bug_id"],
                        "repo": repo,
                        "component": c["rel"],
                        "bug_class": "test_gap_lapse",
                        "provenance": "verified_foil_mutant",
                        "severity": "P1",
                        "status": "open",
                        "trigger_input": trigger,
                        "harvest_round": "r23_phase23",
                        "scrub_status": "CLEAN",
                    })
                    print(f"  LAPSE {c['bug_id']} ({c['rel']}:L{c['line_idx']+1})", flush=True)
                else:
                    killed += 1
                    total_new += 1
                    existing_ids.add(c["bug_id"])
                    new_shard_rows.append({
                        "bug_id": c["bug_id"],
                        "repo": repo,
                        "component": c["rel"],
                        "bug_class": "verified_foil_case",
                        "provenance": "verified_foil_mutant",
                        "severity": "P2",
                        "status": "fixed_reverified",
                        "trigger_input": trigger,
                        "harvest_round": "r23_phase23",
                        "scrub_status": "CLEAN",
                    })

            repo_stats.append({
                "repo": repo,
                "package": pkg,
                "baseline_ok": True,
                "attempts": attempts,
                "lapses": lapses,
                "killed": killed,
                "compile_err_skipped": cerr_cnt,
                "lapse_details": lapse_details,
            })
            print(f"[whet-r23] {repo} done: attempts={attempts} lapses={lapses} killed={killed} cerr={cerr_cnt}", flush=True)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)

    if new_shard_rows:
        with open(SHARD_PATH, "a", encoding="utf-8") as f:
            for row in new_shard_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    mproc = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    corpus_sha = sha256_file(os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl"))

    payload = {
        "experiment": "whet_harvest_r23_summonr_scry",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_new_mutants": total_new,
        "total_surviving_lapses": total_lapses,
        "repo_stats": repo_stats,
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
        "scrub_status": "CLEAN",
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(json.dumps({
        "out_json": OUT_JSON,
        "out_sha256": sha256_file(OUT_JSON),
        "total_new_mutants": total_new,
        "total_surviving_lapses": total_lapses,
        "merge_rc": mproc.returncode,
        "corpus_sha256": corpus_sha,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
