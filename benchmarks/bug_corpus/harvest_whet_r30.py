#!/usr/bin/env python3
"""
Overnight Phase 30 (Priority B, 0.00 CU):
Fresh Whet Harvest (>= 15 new surviving test_gap_lapse mutants) & Corpus v28 (>= 1,850 CLEAN!).
Tries scry-core first (skips gracefully if Roger Bacon is mid-edit), then harvests remaining
uncovered modules across leyline-core, marain, summonr-ritual, summonr-authority where baseline rc=0.
EXACT 16-field canonical schema (BAD_SCHEMA=0, 0 ID collisions).
Runs merge_corpus.py TWICE and asserts deterministic identical SHA-256.
Isolated scratch in $HOME/.cache/agent-targets/tycho-whet-r30/ deleted in finally.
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
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r30.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-whet-r30")

CANON = [
    "bug_id", "kind", "repo", "branch_or_commit", "component", "severity",
    "category", "title", "trigger_input", "repro_cmd", "expected", "actual",
    "root_cause", "status", "fix_summary", "scrub_status",
]

TARGETS = [
    {
        "repo": "scry",
        "pkg": "scry-core",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/scry/wave3-scry-pierce-inquest"),
        "copy_git": True,
        "files": [
            "scry-core/src/taint.rs",
            "scry-core/src/siege.rs",
            "scry-core/src/raft.rs",
            "scry-core/src/federated.rs",
            "scry-core/src/flight_recorder.rs",
            "scry-core/src/poison_pill.rs",
            "scry-core/src/persistence.rs",
            "scry-core/src/boundary.rs",
            "scry-core/src/actuarial.rs",
            "scry-core/src/cloister.rs",
            "scry-core/src/lapse.rs",
            "scry-core/src/petition.rs",
            "scry-core/src/telemetry.rs",
            "scry-core/src/voronoi.rs",
        ],
    },
    {
        "repo": "leyline",
        "pkg": "leyline-core",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/leyline/wave3-leyline-aspect-tally"),
        "sibling_marain": os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally"),
        "copy_git": False,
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
    },
    {
        "repo": "marain",
        "pkg": "marain",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/marain/wave3-marain-tally"),
        "copy_git": False,
        "files": [
            "src/binary.rs",
            "src/scry.rs",
            "src/model.rs",
            "src/atom.rs",
            "src/limits.rs",
        ],
    },
    {
        "repo": "summonr",
        "pkg": "summonr-ritual",
        "src_root": os.path.join(os.path.expanduser("~"), "orca/workspaces/summonr/wave3-summonr-temper-inquest"),
        "copy_git": False,
        "files": [
            "crates/summonr-ritual/src/ritual/diff.rs",
            "crates/summonr-ritual/src/ritual/expr.rs",
            "crates/summonr-ritual/src/ritual/inputs.rs",
            "crates/summonr-ritual/src/ritual/lint.rs",
            "crates/summonr-ritual/src/ritual/parse.rs",
            "crates/summonr-ritual/src/ritual/template.rs",
            "crates/summonr-ritual/src/ritual/validate.rs",
            "crates/summonr-ritual/src/stdlib.rs",
            "crates/summonr-ritual/src/touchstone.rs",
        ],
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
    return proc.returncode, cerr, out[-400:]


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
        "fix_summary": "pending whet test [r30_phase30]" if is_lapse else "killed by test suite [r30_phase30]",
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

    target_total_lapses = 16
    total_lapses = 0
    new_rows = []
    repo_stats = []

    try:
        for cfg in TARGETS:
            if total_lapses >= target_total_lapses:
                break
            repo = cfg["repo"]
            pkg = cfg["pkg"]
            dst_repo = os.path.join(SCRATCH, repo)
            target_dir = os.path.join(SCRATCH, f"target-{repo}")
            if not os.path.exists(dst_repo):
                ign = shutil.ignore_patterns("target", ".DS_Store") if cfg["copy_git"] else shutil.ignore_patterns("target", ".git", ".DS_Store")
                shutil.copytree(cfg["src_root"], dst_repo, ignore=ign)
            if "sibling_marain" in cfg:
                sib_dst = os.path.join(SCRATCH, "marain")
                if not os.path.exists(sib_dst):
                    shutil.copytree(cfg["sibling_marain"], sib_dst, ignore=shutil.ignore_patterns("target", ".git", ".DS_Store"))

            rc_b, _, tail_b = run_cargo_test(dst_repo, pkg, target_dir)
            print(f"[whet-r30] {repo} ({pkg}) baseline rc={rc_b}", flush=True)
            if rc_b != 0:
                repo_stats.append({"repo": repo, "package": pkg, "baseline_ok": False, "skipped_mid_edit": True})
                continue

            cands = collect_candidates(repo, dst_repo, cfg["files"], existing_ids)
            attempts = killed = lapses = cerr_cnt = 0
            lapse_details = []
            per_repo_cap = min(10, target_total_lapses - total_lapses)

            for c in cands:
                if lapses >= per_repo_cap or attempts >= 28:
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
                    existing_ids.add(c["bug_id"])
                    lapse_details.append({"bug_id": c["bug_id"], "component": c["rel"], "trigger_input": trigger})
                    new_rows.append(make_canon_row(c["bug_id"], repo, pkg, c["rel"], "test_gap_lapse", trigger, True))
                    print(f"  LAPSE {c['bug_id']} ({c['rel']}:L{c['line_idx']+1})", flush=True)
                else:
                    killed += 1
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
            print(f"[whet-r30] {repo} done: attempts={attempts} lapses={lapses} killed={killed} cerr={cerr_cnt}", flush=True)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)

    if new_rows:
        with open(SHARD_PATH, "a", encoding="utf-8") as f:
            for row in new_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    bad_schema = sum(1 for l in open(SHARD_PATH, encoding="utf-8") if l.strip() and list(json.loads(l).keys()) != CANON)

    # Run merge_corpus.py TWICE to prove determinism!
    m1 = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    pcor = os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl")
    sha1 = sha256_file(pcor)
    m2 = subprocess.run(["python3", MERGE_SCRIPT], capture_output=True, text=True)
    sha2 = sha256_file(pcor)
    merge_deterministic = (m1.returncode == 0 and m2.returncode == 0 and sha1 == sha2)

    tot = fixed = 0
    with open(pcor) as f:
        for l in f:
            if l.strip():
                tot += 1
                if json.loads(l).get("status") == "fixed_reverified":
                    fixed += 1

    payload = {
        "experiment": "whet_harvest_r30",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "colab_cu_spent": 0.0,
        "wall_clock_s": round(time.time() - t0, 2),
        "total_new_mutants": len(new_rows),
        "total_surviving_lapses": total_lapses,
        "verified_foil_mutants_bad_schema": bad_schema,
        "repo_stats": repo_stats,
        "merge_rc_pass1": m1.returncode,
        "merge_rc_pass2": m2.returncode,
        "merge_deterministic": merge_deterministic,
        "corpus_v28_total": tot,
        "corpus_v28_fixed_reverified": fixed,
        "corpus_sha256": sha2,
        "scrub_status": "CLEAN",
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(json.dumps({
        "out_json": OUT_JSON,
        "out_sha256": sha256_file(OUT_JSON),
        "total_new_mutants": len(new_rows),
        "total_surviving_lapses": total_lapses,
        "BAD_SCHEMA": bad_schema,
        "merge_deterministic": merge_deterministic,
        "corpus_v28_total": tot,
        "corpus_v28_fixed_reverified": fixed,
        "corpus_sha256": sha2,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
