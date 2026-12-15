#!/usr/bin/env python3
"""
Overnight Phase 36 (Priority B, 0.00 CU):
Fresh Whet Harvest R36 (>= 100 new verified mutants, >= 54 fresh surviving test_gap_lapse mutants)
& Corpus v34 SHATTERING 2,500+ DEDUPLICATED CLEAN (0 invalid, 0 quarantined, 2x merge determinism)
+ exact SHA-256 digests of corpus.jsonl, splits/tune.jsonl, and splits/holdout.jsonl for MANIFEST sync.
Isolated scratch in $HOME/.cache/agent-targets/tycho-p36/whet-r36/ deleted in finally.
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
OUT_JSON = os.path.join(ROOT, "benchmarks/results/whet_harvest_r36.json")
MERGE_SCRIPT = os.path.join(ROOT, "benchmarks/bug_corpus/merge_corpus.py")
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache/agent-targets/tycho-p36/whet-r36")

CANON = [
    "bug_id", "kind", "repo", "branch_or_commit", "component", "severity",
    "category", "title", "trigger_input", "repro_cmd", "expected", "actual",
    "root_cause", "status", "fix_summary", "scrub_status",
]

SUMMONR_SRC = os.path.join(os.path.expanduser("~"), "orca/workspaces/summonr/wave3-summonr-temper-inquest")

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
        "repo": "summonr",
        "pkg": "summonr-proto",
        "src_root": SUMMONR_SRC,
        "copy_git": False,
        "files": [
            "crates/summonr-proto/src/cancel.rs",
            "crates/summonr-proto/src/config.rs",
            "crates/summonr-proto/src/ipc_frame.rs",
            "crates/summonr-proto/src/outcome.rs",
            "crates/summonr-proto/src/schema.rs",
            "crates/summonr-proto/src/tool.rs",
            "crates/summonr-proto/src/util.rs",
            "crates/summonr-proto/src/window_design.rs",
        ],
    },
    {
        "repo": "summonr",
        "pkg": "summonr-backend",
        "src_root": SUMMONR_SRC,
        "copy_git": False,
        "files": [
            "crates/summonr-backend/src/attune.rs",
            "crates/summonr-backend/src/backend.rs",
            "crates/summonr-backend/src/cassette.rs",
            "crates/summonr-backend/src/command_backend.rs",
            "crates/summonr-backend/src/io.rs",
            "crates/summonr-backend/src/plan.rs",
            "crates/summonr-backend/src/records.rs",
        ],
    },
    {
        "repo": "summonr",
        "pkg": "summonr-reagents",
        "src_root": SUMMONR_SRC,
        "copy_git": False,
        "files": [
            "crates/summonr-reagents/src/cancellable_http.rs",
            "crates/summonr-reagents/src/reagent.rs",
            "crates/summonr-reagents/src/reagents/cmd_reagent.rs",
            "crates/summonr-reagents/src/reagents/file_reagent.rs",
            "crates/summonr-reagents/src/reagents/git_reagent.rs",
            "crates/summonr-reagents/src/reagents/http_reagent.rs",
            "crates/summonr-reagents/src/reagents/lot_reagent.rs",
            "crates/summonr-reagents/src/reagents/mcp_reagent.rs",
            "crates/summonr-reagents/src/reagents/proc.rs",
            "crates/summonr-reagents/src/reagents/sight_reagent.rs",
            "crates/summonr-reagents/src/reagents/trial_reagent.rs",
        ],
    },
    {
        "repo": "summonr",
        "pkg": "summonr-ritual",
        "src_root": SUMMONR_SRC,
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
    try:
        proc = subprocess.run(
            ["cargo", "test", "-p", pkg, "--lib", "-j", "4", "--", "--test-threads=4"],
            cwd=repo_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return 124, False, "timeout (infinite-loop mutant killed)"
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
            if any(k in s for k in ("assert", "eprintln!", "println!", "tracing::", "debug!", "format!")):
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
        "repro_cmd": f"cargo test -p {pkg} --lib -j 4 -- --test-threads=4",
        "expected": "cargo test fails (mutant killed)",
        "actual": "mutant survived tests" if is_lapse else "mutant killed by tests",
        "root_cause": "missing boundary/predicate test coverage" if is_lapse else "covered by unit/whet suite",
        "status": "open" if is_lapse else "fixed_reverified",
        "fix_summary": "pending whet test [r36_phase36]" if is_lapse else "killed by test suite [r36_phase36]",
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

    target_total_new = 100
    target_total_lapses = 54
    per_pkg_cap = 26
    total_lapses = 0
    new_rows = []
    repo_stats = []

    try:
        for cfg in TARGETS:
            if len(new_rows) >= target_total_new and total_lapses >= target_total_lapses:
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

            rc_b, _, _ = run_cargo_test(dst_repo, pkg, target_dir)
            print(f"[whet-r36] {repo} ({pkg}) baseline rc={rc_b}", flush=True)
            if rc_b != 0:
                repo_stats.append({"repo": repo, "package": pkg, "baseline_ok": False, "skipped_mid_edit": True})
                continue

            cands = collect_candidates(repo, dst_repo, cfg["files"], existing_ids)
            attempts = killed = lapses = cerr_cnt = 0
            lapse_details = []

            for c in cands:
                if attempts >= per_pkg_cap:
                    break
                if len(new_rows) >= target_total_new and total_lapses >= target_total_lapses:
                    break
                fpath = os.path.join(dst_repo, c["rel"])
                orig_text = open(fpath, "r", encoding="utf-8").read()
                lines = orig_text.splitlines(keepends=True)
                orig_line = lines[c["line_idx"]]
                mut_line = orig_line.replace(c["orig_op"], c["mut_op"], 1)
                if mut_line == orig_line:
                    continue
                lines[c["line_idx"]] = mut_line
                try:
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.writelines(lines)
                    rc, cerr, _ = run_cargo_test(dst_repo, pkg, target_dir)
                finally:
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(orig_text)

                if cerr:
                    cerr_cnt += 1
                    continue
                attempts += 1
                is_lapse = (rc == 0)
                if is_lapse:
                    lapses += 1
                    total_lapses += 1
                else:
                    killed += 1
                existing_ids.add(c["bug_id"])
                trig = f"L{c['line_idx']+1}: `{c['orig_trimmed']}` -> `{c['mut_trimmed']}`"
                row = make_canon_row(
                    c["bug_id"], repo, pkg, c["rel"],
                    "test_gap_lapse" if is_lapse else "verified_foil_case",
                    trig, is_lapse,
                )
                new_rows.append(row)
                if is_lapse:
                    lapse_details.append({"bug_id": c["bug_id"], "component": c["rel"], "trigger_input": trig})
                print(
                    f"  [{pkg}] {c['bug_id']} ({c['rel']}:L{c['line_idx']+1}) -> {'LAPSE' if is_lapse else 'KILLED'} (new={len(new_rows)}, lapses={total_lapses})",
                    flush=True,
                )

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

        with open(SHARD_PATH, "a", encoding="utf-8") as f:
            for r in new_rows:
                f.write(json.dumps(r) + "\n")

        bad_schema = 0
        seen_ids = set()
        dup_ids = 0
        with open(SHARD_PATH, "r", encoding="utf-8") as f:
            for ln in f:
                if not ln.strip():
                    continue
                obj = json.loads(ln)
                if list(obj.keys()) != CANON:
                    bad_schema += 1
                bid = obj.get("bug_id", "")
                if bid in seen_ids:
                    dup_ids += 1
                seen_ids.add(bid)

        m1 = subprocess.run(["python3", MERGE_SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=120)
        corpus_path = os.path.join(ROOT, "benchmarks/bug_corpus/corpus.jsonl")
        sha1 = sha256_file(corpus_path)
        m2 = subprocess.run(["python3", MERGE_SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=120)
        sha2 = sha256_file(corpus_path)
        merge_det = (m1.returncode == 0 and m2.returncode == 0 and sha1 == sha2)
        m2_summary = json.loads(m2.stdout) if m2.returncode == 0 else {}

        pat = re.compile(r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[A-Za-z0-9_-]{30,}|xoxb-[A-Za-z0-9-]+|BEGIN PRIVATE KEY)")
        scrub_hits = len(pat.findall(open(SHARD_PATH, "r", encoding="utf-8", errors="ignore").read()))
        scrub_status = "CLEAN" if scrub_hits == 0 and m2_summary.get("scrub_status") == "CLEAN" else f"DIRTY({scrub_hits})"

        out = {
            "experiment": "whet_harvest_r36",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "colab_cu_spent": 0.0,
            "wall_clock_s": round(time.time() - t0, 2),
            "total_new_mutants": len(new_rows),
            "total_surviving_lapses": total_lapses,
            "verified_foil_mutants_bad_schema": bad_schema,
            "verified_foil_mutants_dup_ids": dup_ids,
            "repo_stats": repo_stats,
            "merge_rc_pass1": m1.returncode,
            "merge_rc_pass2": m2.returncode,
            "merge_deterministic": merge_det,
            "corpus_v34_total": m2_summary.get("total_merged", 0),
            "corpus_v34_fixed_reverified": m2_summary.get("by_status", {}).get("fixed_reverified", 0),
            "corpus_v34_skipped_invalid": m2_summary.get("skipped_invalid", 0),
            "corpus_v34_quarantined": len(m2_summary.get("scrub_hits", [])),
            "corpus_sha256": m2_summary.get("sha256", {}).get("corpus.jsonl", sha2),
            "tune_sha256": m2_summary.get("sha256", {}).get("splits/tune.jsonl", ""),
            "holdout_sha256": m2_summary.get("sha256", {}).get("splits/holdout.jsonl", ""),
            "scrub_status": scrub_status,
        }
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        print(json.dumps({k: v for k, v in out.items() if k != "repo_stats"}, indent=2), flush=True)
    finally:
        if os.path.exists(SCRATCH):
            shutil.rmtree(SCRATCH, ignore_errors=True)
        parent = os.path.dirname(SCRATCH)
        if os.path.exists(parent) and not os.listdir(parent):
            os.rmdir(parent)


if __name__ == "__main__":
    main()
