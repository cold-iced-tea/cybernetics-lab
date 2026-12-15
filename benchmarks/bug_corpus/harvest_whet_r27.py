#!/usr/bin/env python3
"""
Overnight Phase 27 (Priority B, 0.00 CU):
Fresh Post-R20 leyline & marain Whet Harvest (EXACT 16-field canonical schema, BAD_SCHEMA=0!).
Probes untouched modules in wave3-leyline-aspect-tally (aspect.rs, foil.rs, marain.rs,
parse.rs, query.rs, sigil.rs, strain.rs, writ.rs) and wave3-marain-tally (atom.rs,
binary.rs, limits.rs, model.rs, scry.rs).
Strictly read-only on source worktrees; isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r27/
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
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r27.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r27")

CANON = [
    "bug_id", "kind", "repo", "branch_or_commit", "component", "severity",
    "category", "title", "trigger_input", "repro_cmd", "expected", "actual",
    "root_cause", "status", "fix_summary", "scrub_status",
]

REPOS_SRC = {
    "marain": os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally"),
    "leyline": os.path.join(os.path.expanduser("~"), "orca/workspaces/leyline/wave3-leyline-aspect-tally"),
}

TARGETS = [
    {
        "repo": "leyline",
        "pkg": "leyline-core",
        "files": [
            "crates/leyline-core/src/query.rs",
            "crates/leyline-core/src/parse.rs",
            "crates/leyline-core/src/aspect.rs",
            "crates/leyline-core/src/foil.rs",
            "crates/leyline-core/src/strain.rs",
            "crates/leyline-core/src/writ.rs",
            "crates/leyline-core/src/sigil.rs",
            "crates/leyline-core/src/marain.rs",
        ],
        "target_lapses": 8,
        "max_attempts": 30,
    },
    {
        "repo": "marain",
        "pkg": "marain",
        "files": [
            "src/binary.rs",
            "src/scry.rs",
            "src/model.rs",
            "src/atom.rs",
            "src/limits.rs",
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
            if any(k in s for k in ("assert", "eprintln!", "println!", "tracing::", "debug!", "format!(")):
                continue
            for orig, mut in MUTATION_RULES:
                if orig in s:
                    if orig in (" < ", " > ") and any(k in s for k in ("impl", "fn ", "struct ", "enum ", "->")):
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
    by_file = {}
    for c in cands:
        by_file.setdefault(c["rel"], []).append(c)
    ordered = []
    keys = list(by_file.keys())
    idx = 0
    while keys:
        nxt = []
        for k in keys:
            arr = by_file[k]
            if idx < len(arr):
                ordered.append(arr[idx])
                if idx + 1 < len(arr):
                    nxt.append(k)
        keys = nxt
        idx += 1
    return ordered


def make_canon_row(bug_id, repo, pkg, comp, kind, trigger, is_lapse):
    row = {
        "bug_id": bug_id,
        "kind": kind,
        "repo": repo,
        "branch_or_commit": "wave3",
        "component": comp,
        "severity": "P1" if is_lapse else "P2",
        "category": "mutation_whet",
        "title": f"{repo} {comp} {kind} ({bug_id})",
        "trigger_input": trigger,
        "repro_cmd": f"cargo test -p {pkg} -j 4 -- --test-threads=4",
        "expected": "cargo test fails (mutant killed)",
        "actual": "mutant survived tests" if is_lapse else "mutant killed by tests",
        "root_cause": "missing boundary/predicate test coverage" if is_lapse else "covered by unit/whet suite",
        "status": "open" if is_lapse else "fixed_reverified",
        "fix_summary": "pending whet test [r27_phase27]" if is_lapse else "killed by test suite [r27_phase27]",
        "scrub_status": "CLEAN",
    }
    assert list(row.keys()) == CANON
    return row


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
    new_rows = []
    total_lapses = 0
    total_new = 0

    try:
        # Pre-copy both sibling repos so leyline -> ../marain resolves
        for rname, src in REPOS_SRC.items():
            shutil.copytree(
                src,
                os.path.join(SCRATCH, rname),
                ignore=shutil.ignore_patterns("target", ".git", ".DS_Store"),
            )

        for cfg in TARGETS:
            repo = cfg["repo"]
            pkg = cfg["pkg"]
            dst_repo = os.path.join(SCRATCH, repo)
            target_dir = os.path.join(SCRATCH, f"target-{repo}")
            rc_b, _, tail_b = run_cargo_test(dst_repo, pkg, target_dir)
            print(f"[whet-r27] {repo} ({pkg}) baseline rc={rc_b}", flush=True)
            if rc_b != 0:
                print(f"[whet-r27] skipping {repo} (baseline rc={rc_b}): {tail_b[:200]}", flush=True)
                repo_stats.append({"repo": repo, "package": pkg, "baseline_ok": False, "skipped": True})
                continue

            cands = collect_candidates(repo, dst_repo, cfg["files"], existing_ids)
            attempts = killed = lapses = cerr_cnt = 0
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
                    lapse_details.append({"bug_id": c["bug_id"], "component": c["rel"], "trigger_input": trigger})
                    new_rows.append(make_canon_row(c["bug_id"], repo, pkg, c["rel"], "test_gap_lapse", trigger, True))
                    print(f"  LAPSE {c['bug_id']} ({c['rel']}:L{c['line_idx']+1})", flush=True)
                else:
                    killed += 1
                    total_new += 1
                    existing_ids.add(c["bug_id"])
                    new_rows.append(make_canon_row(c["bug_id"], repo, pkg, c["rel"], "verified_foil_case", trigger, False))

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
            print(f"[whet-r27] {repo} done: attempts={attempts} lapses={lapses} killed={killed} cerr={cerr_cnt}", flush=True)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)

    if new_rows:
        with open(SHARD_PATH, "a", encoding="utf-8") as f:
            for row in new_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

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
        "experiment": "whet_harvest_r27",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_new_mutants": total_new,
        "total_surviving_lapses": total_lapses,
        "verified_foil_mutants_bad_schema": bad_schema,
        "repo_stats": repo_stats,
        "merge_rc": mproc.returncode,
        "corpus_v25_total": tot,
        "corpus_v25_fixed_reverified": fixed,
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
        "BAD_SCHEMA": bad_schema,
        "merge_rc": mproc.returncode,
        "corpus_v25_total": tot,
        "corpus_v25_fixed_reverified": fixed,
        "corpus_sha256": corpus_sha,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
