#!/usr/bin/env python3
"""EXP14-STAGE1-TRANSFORMERS-PREFLIGHT: Zero-GPU (0.00 CU) pre-flight on huggingface/transformers.

Measures:
  1. Leyline v3 (9e1d689abea7) scale & incremental refresh latency on src/transformers,
     plus 50 paired JSON vs. Marain queries (find / deps / read) & Tier-3 BM25 OR @not_found rate.
  2. Assay-2 Git Time-Travel Co-Change Prediction across 40 chronological held-out multi-file
     commits with strict per-commit temporal holdout (evaluated at commit~1, zero future leakage):
       - Arm A: Static-Only (leyline deps IMPORTS,CALLS on seed file & symbols)
       - Arm B: Static + scry Co-Change Ghost Arches (scry query blast-radius --commits 300)
  3. Stage 1 -> Stage 2 Go/No-Go Gate evaluation.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci  # noqa: E402

LEYLINE_BIN = Path.home() / "orca/workspaces/leyline/leyline-body-fts/target/release/leyline"
SCRY_BIN = Path.home() / "Work/scry/target/release/scry"
TF_REPO = Path.home() / ".cache" / "transformers-longitudinal"
CACHE_DIR = Path.home() / ".cache" / "exp14_stage1"
TMP_DIR = BENCH_ROOT / ".tmp" / "exp14_stage1"
OUT_DIR = BENCH_ROOT / "exp14_transformers_stage1"
RESULT_JSON = BENCH_ROOT / "results" / "exp14_transformers_stage1.json"

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "cant", "for", "from",
    "has", "have", "in", "into", "is", "it", "its", "no", "not", "of", "on", "or",
    "that", "the", "this", "to", "use", "using", "when", "with", "fix", "add",
    "make", "update", "support", "remove", "replace", "handle", "ensure", "avoid",
    "allow", "enable", "disable", "check", "set", "get", "new", "only", "all",
    "if", "else", "via", "per", "after", "before", "instead", "more", "less",
}


def run_cmd(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int = 300) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    dt_s = time.perf_counter() - t0
    return p.returncode, p.stdout, p.stderr, dt_s


def git_head(repo: Path, short: int | None = 12) -> str:
    args = ["git", "-C", str(repo), "rev-parse"]
    if short:
        args.append(f"--short={short}")
    args.append("HEAD")
    rc, out, _, _ = run_cmd(args)
    return out.strip() if rc == 0 else "unknown"


def est_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def select_heldout_commits(repo: Path, n_commits: int = 40) -> tuple[list[dict[str, Any]], int]:
    """Select newest n_commits chronological multi-file commits (3-15 .py files under src/transformers/ or tests/)."""
    rc, out, err, _ = run_cmd(
        ["git", "-C", str(repo), "log", "--no-renames", "--format=COMMIT %H %ct %s", "--numstat"],
        timeout=120,
    )
    if rc != 0:
        raise RuntimeError(f"git log failed: {err}")

    commits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in out.splitlines():
        if line.startswith("COMMIT "):
            if cur is not None:
                commits.append(cur)
            parts = line.split(" ", 3)
            cur = {
                "sha": parts[1],
                "timestamp": int(parts[2]),
                "subject": parts[3] if len(parts) > 3 else "",
                "files": [],
            }
        elif line.strip() and cur is not None:
            parts = line.split("\t")
            if len(parts) == 3:
                add = 0 if parts[0] == "-" else int(parts[0])
                rem = 0 if parts[1] == "-" else int(parts[1])
                cur["files"].append({"path": parts[2], "added": add, "deleted": rem, "loc": add + rem})
    if cur is not None:
        commits.append(cur)

    eligible: list[dict[str, Any]] = []
    for git_idx, c in enumerate(commits):
        subj_l = c["subject"].lower()
        if any(k in subj_l for k in ("release:", "bump version", "version bump", "chore: bump")):
            continue
        py_files = [
            f for f in c["files"]
            if f["path"].endswith(".py")
            and (f["path"].startswith("src/transformers/") or f["path"].startswith("tests/"))
        ]
        src_py = [f for f in py_files if f["path"].startswith("src/transformers/")]
        if 3 <= len(py_files) <= 15 and len(src_py) >= 1:
            # Primary seed file: highest diff-LOC .py file in src/transformers/ (tie-break lexicographically)
            src_sorted = sorted(src_py, key=lambda f: (-f["loc"], f["path"]))
            seed = src_sorted[0]
            gt_peers = sorted({f["path"] for f in py_files if f["path"] != seed["path"]})
            eligible.append({
                "git_idx_from_head": git_idx,
                "sha": c["sha"],
                "timestamp": c["timestamp"],
                "subject": c["subject"],
                "py_file_count": len(py_files),
                "src_py_count": len(src_py),
                "test_py_count": len(py_files) - len(src_py),
                "seed_file": seed["path"],
                "seed_diff_loc": seed["loc"],
                "gt_peers": gt_peers,
                "all_py_files": sorted({f["path"] for f in py_files}),
            })
            if len(eligible) >= n_commits:
                break

    if len(eligible) < n_commits:
        raise RuntimeError(f"Only found {len(eligible)} eligible commits (need {n_commits})")

    # Verify at least 300 prior commits exist before the earliest held-out commit
    earliest_idx = eligible[-1]["git_idx_from_head"]
    prior_commits_available = len(commits) - 1 - earliest_idx
    return eligible, prior_commits_available


def extract_prose_query(subject: str) -> str:
    """Deterministically build a multi-word prose symptom query from a commit subject."""
    s = re.sub(r"\(#\d+\)", "", subject)
    s = re.sub(r"\[[^\]]+\]", " ", s)
    s = re.sub(r"[^A-Za-z0-9_\s]", " ", s)
    toks = [t for t in s.split() if len(t) >= 3 and t.lower() not in STOPWORDS]
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for t in toks:
        tl = t.lower()
        if tl not in seen:
            seen.add(tl)
            uniq.append(t)
    return " ".join(uniq[:5]) if uniq else "attention cache"


def run_procedure_1(heldout: list[dict[str, Any]], env: dict[str, str]) -> dict[str, Any]:
    """Procedure 1: Leyline scale, incremental refresh, and 50 paired JSON vs Marain queries."""
    root = TF_REPO / "src" / "transformers"
    db_path = CACHE_DIR / "tf_v3.sqlite"
    for p in CACHE_DIR.glob("tf_v3.sqlite*"):
        p.unlink()

    # 1a. Full index --finalize
    rc, out, err, index_wall_s = run_cmd(
        [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "index", "--finalize"],
        env=env,
        timeout=300,
    )
    index_json = json.loads(out) if rc == 0 and out.strip() else {"raw_stdout": out[:500], "raw_stderr": err[:500]}
    db_size_bytes = db_path.stat().st_size if db_path.exists() else 0

    node_kinds: dict[str, int] = {}
    edge_kinds: dict[str, int] = {}
    if db_path.exists():
        con = sqlite3.connect(str(db_path))
        node_kinds = dict(con.execute("SELECT kind, count(*) FROM nodes GROUP BY kind").fetchall())
        edge_kinds = dict(con.execute("SELECT kind, count(*) FROM edges GROUP BY kind").fetchall())
        con.close()

    # 1b. Incremental single-file re-index latency (5x touch/modify + restore)
    probe_rel = "models/auto/tokenization_auto.py"
    probe_file = root / probe_rel
    orig_bytes = probe_file.read_bytes()
    inc_latencies: list[float] = []
    inc_rcs: list[int] = []
    inc_updated: list[int] = []
    try:
        for i in range(5):
            probe_file.write_bytes(orig_bytes + f"\n# exp14_stage1_incremental_probe_{i}\n".encode("utf-8"))
            irc, iout, ierr, idt = run_cmd(
                [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "index", "--finalize"],
                env=env,
                timeout=60,
            )
            inc_latencies.append(idt)
            inc_rcs.append(irc)
            upd = json.loads(iout).get("_meta", {}).get("indexed_files_updated", -1) if irc == 0 else -1
            inc_updated.append(upd)
    finally:
        probe_file.write_bytes(orig_bytes)
        run_cmd(
            [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "index", "--finalize"],
            env=env,
            timeout=60,
        )

    # 1c. Sample 50 queries targeting symbols touched in the 40 held-out commits
    # Collect real symbols in tf_v3.sqlite belonging to files touched in the 40 held-out commits
    touched_src_rels: list[str] = []
    seen_rels: set[str] = set()
    for c in heldout:
        for p in c["all_py_files"]:
            if p.startswith("src/transformers/"):
                rel = p[len("src/transformers/"):]
                if rel not in seen_rels:
                    seen_rels.add(rel)
                    touched_src_rels.append(rel)

    con = sqlite3.connect(str(db_path))
    candidate_syms: list[tuple[str, str, str, str]] = []  # (id, name, kind, file_path)
    for rel in touched_src_rels:
        rows = con.execute(
            "SELECT id, name, kind, file_path FROM nodes "
            "WHERE file_path = ? AND kind IN ('class', 'function', 'method') "
            "ORDER BY (end_line - start_line) DESC LIMIT 4",
            (rel,),
        ).fetchall()
        for r in rows:
            candidate_syms.append(r)
    con.close()

    # Build 50 deterministic queries:
    #   - 10 find (symbol name from held-out commits)
    #   - 10 find (multi-word prose symptom queries from held-out commit messages)
    #   - 15 deps (IMPORTS,CALLS on symbols from held-out commits)
    #   - 15 read (symbols from held-out commits)
    queries: list[dict[str, Any]] = []

    # 10 symbol-name find queries (distinct symbol names)
    seen_qnames: set[str] = set()
    for sym_id, name, kind, fpath in candidate_syms:
        if len(name) >= 5 and name not in seen_qnames and not name.startswith("_"):
            seen_qnames.add(name)
            queries.append({
                "op": "find",
                "subtype": "symbol_name",
                "arg": name,
                "source_file": fpath,
            })
            if len(queries) == 10:
                break

    # 10 multi-word prose symptom find queries from held-out commit messages
    for c in heldout:
        pq = extract_prose_query(c["subject"])
        if len(pq.split()) >= 2:
            queries.append({
                "op": "find",
                "subtype": "prose_symptom",
                "arg": pq,
                "source_commit": c["sha"][:12],
                "commit_subject": c["subject"],
            })
            if sum(1 for q in queries if q["subtype"] == "prose_symptom") == 10:
                break

    # 15 deps queries (pick symbols with diverse files)
    used_deps_files: set[str] = set()
    for sym_id, name, kind, fpath in candidate_syms:
        if fpath not in used_deps_files:
            used_deps_files.add(fpath)
            queries.append({
                "op": "deps",
                "subtype": "symbol_deps",
                "arg": sym_id,
                "source_file": fpath,
            })
            if sum(1 for q in queries if q["op"] == "deps") == 15:
                break

    # 15 read queries (diverse files, preferring classes/functions with non-trivial body)
    used_read_files: set[str] = set()
    for sym_id, name, kind, fpath in candidate_syms:
        if fpath not in used_read_files:
            used_read_files.add(fpath)
            queries.append({
                "op": "read",
                "subtype": "symbol_read",
                "arg": sym_id,
                "source_file": fpath,
            })
            if sum(1 for q in queries if q["op"] == "read") == 15:
                break

    assert len(queries) == 50, f"Expected 50 queries, built {len(queries)}"

    query_results: list[dict[str, Any]] = []
    tool_failures = 0
    json_parse_errors = 0

    for idx, q in enumerate(queries):
        op = q["op"]
        arg = q["arg"]
        tid_j = f"exp14-q{idx}-j"
        tid_m = f"exp14-q{idx}-m"
        if op == "find":
            cmd_j = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_j, "find", arg, "--format", "json", "--limit", "10"]
            cmd_m = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_m, "find", arg, "--format", "marain", "--limit", "10"]
        elif op == "deps":
            cmd_j = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_j, "deps", arg, "--edge-kinds", "IMPORTS,CALLS", "--format", "json"]
            cmd_m = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_m, "deps", arg, "--edge-kinds", "IMPORTS,CALLS", "--format", "marain"]
        else:
            cmd_j = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_j, "read", arg, "--format", "json"]
            cmd_m = [str(LEYLINE_BIN), "--root", str(root), "--db", str(db_path), "--task-id", tid_m, "read", arg, "--format", "marain"]

        rc_j, out_j, err_j, dt_j = run_cmd(cmd_j, env=env, timeout=30)
        rc_m, out_m, err_m, dt_m = run_cmd(cmd_m, env=env, timeout=30)
        if rc_j != 0 or rc_m != 0:
            tool_failures += 1

        parsed_j: dict[str, Any] = {}
        if rc_j == 0:
            try:
                parsed_j = json.loads(out_j)
            except json.JSONDecodeError:
                json_parse_errors += 1

        is_not_found = False
        match_count = None
        if op == "find":
            matches = parsed_j.get("matches", [])
            match_count = len(matches)
            is_not_found = (match_count == 0) or out_m.lstrip().startswith("@not_found")

        jc = len(out_j)
        mc = len(out_m)
        jt = est_tokens(out_j)
        mt = est_tokens(out_m)
        comp_ratio = (1.0 - (mc / jc)) if jc > 0 else 0.0
        tok_comp_ratio = (1.0 - (mt / jt)) if jt > 0 else 0.0

        query_results.append({
            "idx": idx,
            "op": op,
            "subtype": q["subtype"],
            "arg": arg,
            "rc_json": rc_j,
            "rc_marain": rc_m,
            "latency_json_s": round(dt_j, 4),
            "latency_marain_s": round(dt_m, 4),
            "json_chars": jc,
            "marain_chars": mc,
            "json_est_tokens": jt,
            "marain_est_tokens": mt,
            "char_compression": round(comp_ratio, 4),
            "token_compression": round(tok_comp_ratio, 4),
            "not_found": is_not_found,
            "match_count": match_count,
        })

    # Aggregate compression & @not_found stats
    all_comp = [r["char_compression"] for r in query_results]
    all_tok_comp = [r["token_compression"] for r in query_results]
    by_op: dict[str, Any] = {}
    for op in ("find", "deps", "read"):
        sub = [r for r in query_results if r["op"] == op]
        jc_tot = sum(r["json_chars"] for r in sub)
        mc_tot = sum(r["marain_chars"] for r in sub)
        jt_tot = sum(r["json_est_tokens"] for r in sub)
        mt_tot = sum(r["marain_est_tokens"] for r in sub)
        by_op[op] = {
            "n": len(sub),
            "median_char_compression": round(statistics.median([r["char_compression"] for r in sub]), 4),
            "mean_char_compression": round(statistics.fmean([r["char_compression"] for r in sub]), 4),
            "aggregate_char_compression": round(1.0 - mc_tot / jc_tot, 4) if jc_tot else 0.0,
            "aggregate_token_compression": round(1.0 - mt_tot / jt_tot, 4) if jt_tot else 0.0,
            "json_chars_total": jc_tot,
            "marain_chars_total": mc_tot,
            "json_est_tokens_total": jt_tot,
            "marain_est_tokens_total": mt_tot,
        }

    find_all = [r for r in query_results if r["op"] == "find"]
    find_sym = [r for r in find_all if r["subtype"] == "symbol_name"]
    find_prose = [r for r in find_all if r["subtype"] == "prose_symptom"]
    nf_all = sum(1 for r in find_all if r["not_found"])
    nf_sym = sum(1 for r in find_sym if r["not_found"])
    nf_prose = sum(1 for r in find_prose if r["not_found"])

    jc_all = sum(r["json_chars"] for r in query_results)
    mc_all = sum(r["marain_chars"] for r in query_results)

    return {
        "full_index": {
            "rc": rc,
            "wall_clock_s": round(index_wall_s, 3),
            "db_path": str(db_path),
            "db_size_bytes": db_size_bytes,
            "db_size_mb": round(db_size_bytes / (1024 * 1024), 2),
            "files": index_json.get("files"),
            "nodes": index_json.get("nodes"),
            "edges": index_json.get("edges"),
            "node_kinds": node_kinds,
            "edge_kinds": edge_kinds,
        },
        "incremental_reindex": {
            "probe_file": probe_rel,
            "iterations": 5,
            "latencies_s": [round(x, 4) for x in inc_latencies],
            "rcs": inc_rcs,
            "indexed_files_updated": inc_updated,
            "stats": {k: round(v, 4) for k, v in summarize_numeric(inc_latencies).items()},
        },
        "compression_and_find_health": {
            "n_queries": len(query_results),
            "tool_failures": tool_failures,
            "json_parse_errors": json_parse_errors,
            "median_char_compression": round(statistics.median(all_comp), 4),
            "mean_char_compression": round(statistics.fmean(all_comp), 4),
            "median_token_compression": round(statistics.median(all_tok_comp), 4),
            "aggregate_char_compression": round(1.0 - mc_all / jc_all, 4) if jc_all else 0.0,
            "json_chars_total": jc_all,
            "marain_chars_total": mc_all,
            "by_op": by_op,
            "find_not_found": {
                "all": {"k": nf_all, "n": len(find_all), "rate": round(nf_all / len(find_all), 4), "wilson_95": [round(x, 4) for x in wilson_ci(nf_all, len(find_all))]},
                "symbol_name": {"k": nf_sym, "n": len(find_sym), "rate": round(nf_sym / len(find_sym), 4)},
                "prose_symptom": {"k": nf_prose, "n": len(find_prose), "rate": round(nf_prose / len(find_prose), 4)},
            },
            "queries": query_results,
        },
    }


def extract_peer_file_from_node_id(node_id: str) -> str | None:
    """Convert a leyline node_id (relative to src/transformers/) to repo-relative path."""
    rel = node_id.split(":", 1)[0]
    if not rel.endswith(".py"):
        return None
    return f"src/transformers/{rel}"


def get_arm_a_static_peers(
    wt_root: Path,
    db_path: Path,
    seed_file: str,
    env: dict[str, str],
) -> tuple[list[tuple[str, int]], int, int]:
    """Arm A: leyline deps (IMPORTS,CALLS) for seed file node + symbol nodes in seed file."""
    if not seed_file.startswith("src/transformers/"):
        return [], 0, 0
    rel = seed_file[len("src/transformers/"):]

    con = sqlite3.connect(str(db_path))
    rows = con.execute(
        "SELECT id, kind, (end_line - start_line) AS span FROM nodes WHERE file_path = ? ORDER BY CASE WHEN kind='file' THEN 0 ELSE 1 END, span DESC",
        (rel,),
    ).fetchall()
    con.close()

    if not rows:
        return [], 0, 0

    # Query file node + up to 24 largest symbol nodes via leyline deps CLI
    target_ids = [r[0] for r in rows[:25]]
    peer_counts: Counter[str] = Counter()
    tool_failures = 0
    parse_errors = 0

    for idx, sym_id in enumerate(target_ids):
        rc, out, _, _ = run_cmd(
            [
                str(LEYLINE_BIN),
                "--root", str(wt_root),
                "--db", str(db_path),
                "--task-id", f"armA-{idx}",
                "deps", sym_id,
                "--edge-kinds", "IMPORTS,CALLS",
                "--direction", "both",
                "--hops", "1",
                "--format", "json",
            ],
            env=env,
            timeout=30,
        )
        if rc != 0:
            tool_failures += 1
            continue
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            parse_errors += 1
            continue
        for edge in data.get("edges", []):
            for endpoint in (edge.get("src_id", ""), edge.get("dst_id", "")):
                peer = extract_peer_file_from_node_id(endpoint)
                if peer and peer != seed_file:
                    peer_counts[peer] += 1

    ranked = sorted(peer_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked, tool_failures, parse_errors


def get_scry_cochange_peers(
    wt_repo: Path,
    seed_file: str,
    env: dict[str, str],
) -> tuple[list[tuple[str, int]], int, int, str | None]:
    """Run scry query blast-radius --file <seed> --commits 300 on strict temporal holdout worktree."""
    if not (wt_repo / seed_file).is_file():
        return [], 0, 0, "seed_absent_at_parent_commit"

    rc, out, err, _ = run_cmd(
        [str(SCRY_BIN), "query", "blast-radius", str(wt_repo), "--file", seed_file, "--commits", "300"],
        env=env,
        timeout=60,
    )
    if rc != 0:
        return [], 1, 0, f"scry_rc_{rc}: {err.strip()[:200]}"
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return [], 0, 1, "scry_json_parse_error"

    peers: list[tuple[str, int]] = []
    for item in data.get("file_co_changes", []):
        if isinstance(item, list) and len(item) == 2:
            fpath, score = str(item[0]), int(item[1])
            if fpath != seed_file and fpath.endswith(".py") and (
                fpath.startswith("src/transformers/") or fpath.startswith("tests/")
            ):
                peers.append((fpath, score))
    peers.sort(key=lambda kv: (-kv[1], kv[0]))
    return peers, 0, 0, None


def fuse_arm_b_rrf(
    arm_a: list[tuple[str, int]],
    scry_peers: list[tuple[str, int]],
    k: int = 5,
) -> list[str]:
    """Parameter-free Reciprocal Rank Fusion (k=5) combining Arm A static peers + scry co-change peers."""
    rank_a = {p: i + 1 for i, (p, _) in enumerate(arm_a)}
    rank_s = {p: i + 1 for i, (p, _) in enumerate(scry_peers)}
    score_a = dict(arm_a)
    score_s = dict(scry_peers)
    all_peers = set(rank_a) | set(rank_s)

    def key_fn(p: str) -> tuple[float, int, int, str]:
        rrf = 0.0
        if p in rank_a:
            rrf += 1.0 / (k + rank_a[p])
        if p in rank_s:
            rrf += 1.0 / (k + rank_s[p])
        return (-rrf, -score_s.get(p, 0), -score_a.get(p, 0), p)

    return sorted(all_peers, key=key_fn)


def run_procedure_2(heldout: list[dict[str, Any]], env: dict[str, str]) -> dict[str, Any]:
    """Procedure 2: Assay-2 Git Time-Travel Co-Change Prediction on 40 held-out commits."""
    wt_repo = CACHE_DIR / "wt_holdout"
    db_holdout = CACHE_DIR / "tf_holdout.sqlite"

    # Clean any stale worktree or DB
    if wt_repo.exists():
        run_cmd(["git", "-C", str(TF_REPO), "worktree", "remove", "--force", str(wt_repo)], env=env)
        if wt_repo.exists():
            shutil.rmtree(wt_repo)
    for p in CACHE_DIR.glob("tf_holdout.sqlite*"):
        p.unlink()

    # Process commits in chronological order (oldest -> newest) so incremental leyline index is fast
    ordered = list(reversed(heldout))
    first_parent = f"{ordered[0]['sha']}~1"
    rc, _, err, _ = run_cmd(
        ["git", "-C", str(TF_REPO), "worktree", "add", "--detach", str(wt_repo), first_parent],
        env=env,
        timeout=120,
    )
    if rc != 0:
        raise RuntimeError(f"git worktree add failed: {err}")

    per_commit_rows: list[dict[str, Any]] = []
    leakage_violations = 0
    arm_a_tool_failures = 0
    arm_a_parse_errors = 0
    arm_b_tool_failures = 0
    arm_b_parse_errors = 0

    t_proc2_start = time.perf_counter()
    try:
        for i, c in enumerate(ordered):
            sha = c["sha"]
            parent_ref = f"{sha}~1"
            rc_co, _, err_co, _ = run_cmd(
                ["git", "-C", str(wt_repo), "checkout", "--quiet", "--force", parent_ref],
                env=env,
                timeout=60,
            )
            if rc_co != 0:
                raise RuntimeError(f"checkout {parent_ref} failed: {err_co}")

            # Strict temporal holdout leakage check: target commit MUST NOT be ancestor of wt HEAD
            rc_anc, _, _, _ = run_cmd(
                ["git", "-C", str(wt_repo), "merge-base", "--is-ancestor", sha, "HEAD"],
                env=env,
            )
            if rc_anc == 0:
                leakage_violations += 1

            # Index / incrementally update leyline DB at commit~1
            rc_idx, _, _, dt_idx = run_cmd(
                [
                    str(LEYLINE_BIN),
                    "--root", str(wt_repo / "src" / "transformers"),
                    "--db", str(db_holdout),
                    "index", "--finalize",
                ],
                env=env,
                timeout=300,
            )
            if rc_idx != 0:
                arm_a_tool_failures += 1

            seed = c["seed_file"]
            gt_peers = c["gt_peers"]
            gt_set = set(gt_peers)

            t_a0 = time.perf_counter()
            arm_a_ranked, tf_a, pe_a = get_arm_a_static_peers(wt_repo / "src" / "transformers", db_holdout, seed, env)
            dt_a = time.perf_counter() - t_a0
            arm_a_tool_failures += tf_a
            arm_a_parse_errors += pe_a

            t_b0 = time.perf_counter()
            scry_ranked, tf_b, pe_b, scry_note = get_scry_cochange_peers(wt_repo, seed, env)
            dt_b = time.perf_counter() - t_b0
            arm_b_tool_failures += tf_b
            arm_b_parse_errors += pe_b

            arm_a_list = [p for p, _ in arm_a_ranked]
            arm_b_list = fuse_arm_b_rrf(arm_a_ranked, scry_ranked, k=5)

            a_top5 = set(arm_a_list[:5])
            a_top10 = set(arm_a_list[:10])
            b_top5 = set(arm_b_list[:5])
            b_top10 = set(arm_b_list[:10])

            a_hits5 = sorted(gt_set & a_top5)
            a_hits10 = sorted(gt_set & a_top10)
            b_hits5 = sorted(gt_set & b_top5)
            b_hits10 = sorted(gt_set & b_top10)

            missed_by_a10 = sorted(gt_set - a_top10)
            hidden_caught_b10 = sorted(set(missed_by_a10) & b_top10)
            missed_by_a_all = sorted(gt_set - set(arm_a_list))
            hidden_caught_b_all = sorted(set(missed_by_a_all) & set(arm_b_list))

            n_gt = len(gt_peers)
            per_commit_rows.append({
                "chronological_idx": i,
                "sha": sha,
                "parent_sha": git_head(wt_repo, short=None),
                "subject": c["subject"],
                "seed_file": seed,
                "seed_diff_loc": c["seed_diff_loc"],
                "n_gt_peers": n_gt,
                "gt_peers": gt_peers,
                "arm_a_pred_count": len(arm_a_list),
                "scry_pred_count": len(scry_ranked),
                "scry_note": scry_note,
                "arm_a_top10": arm_a_list[:10],
                "scry_top10": scry_ranked[:10],
                "arm_b_top10": arm_b_list[:10],
                "arm_a_recall_5": round(len(a_hits5) / n_gt, 4),
                "arm_a_recall_10": round(len(a_hits10) / n_gt, 4),
                "arm_a_prec_10": round(len(a_hits10) / 10.0, 4),
                "arm_b_recall_5": round(len(b_hits5) / n_gt, 4),
                "arm_b_recall_10": round(len(b_hits10) / n_gt, 4),
                "arm_b_prec_10": round(len(b_hits10) / 10.0, 4),
                "arm_a_hit_5": len(a_hits5) > 0,
                "arm_a_hit_10": len(a_hits10) > 0,
                "arm_b_hit_5": len(b_hits5) > 0,
                "arm_b_hit_10": len(b_hits10) > 0,
                "arm_a_hits_10": a_hits10,
                "arm_b_hits_10": b_hits10,
                "missed_by_a10_count": len(missed_by_a10),
                "hidden_caught_b10": hidden_caught_b10,
                "missed_by_a_all_count": len(missed_by_a_all),
                "hidden_caught_b_all": hidden_caught_b_all,
                "index_s": round(dt_idx, 3),
                "arm_a_s": round(dt_a, 3),
                "scry_s": round(dt_b, 3),
            })
            print(
                f"[{i+1:02d}/40] {sha[:10]} gt={n_gt} "
                f"A@10={len(a_hits10)}/{n_gt} B@10={len(b_hits10)}/{n_gt} "
                f"hidden_catch={len(hidden_caught_b10)} scry={len(scry_ranked)} "
                f"(idx={dt_idx:.2f}s A={dt_a:.2f}s scry={dt_b:.2f}s)",
                flush=True,
            )
    finally:
        run_cmd(["git", "-C", str(TF_REPO), "worktree", "remove", "--force", str(wt_repo)], env=env)
        if wt_repo.exists():
            shutil.rmtree(wt_repo)

    proc2_wall_s = time.perf_counter() - t_proc2_start

    # Compute pair-level and commit-level paired vectors for McNemar & Wilson CIs
    pair_a5: list[bool] = []
    pair_b5: list[bool] = []
    pair_a10: list[bool] = []
    pair_b10: list[bool] = []

    for r in per_commit_rows:
        a5_s = set(r["arm_a_top10"][:5])
        a10_s = set(r["arm_a_top10"])
        b5_s = set(r["arm_b_top10"][:5])
        b10_s = set(r["arm_b_top10"])
        for peer in r["gt_peers"]:
            pair_a5.append(peer in a5_s)
            pair_b5.append(peer in b5_s)
            pair_a10.append(peer in a10_s)
            pair_b10.append(peer in b10_s)

    n_commits = len(per_commit_rows)
    n_pairs = len(pair_a10)

    # Micro peer recall (with Wilson 95% CI)
    a_r5_k = sum(pair_a5)
    b_r5_k = sum(pair_b5)
    a_r10_k = sum(pair_a10)
    b_r10_k = sum(pair_b10)

    # Commit-level Hit@5 and Hit@10 (with Wilson 95% CI)
    c_a5 = [r["arm_a_hit_5"] for r in per_commit_rows]
    c_b5 = [r["arm_b_hit_5"] for r in per_commit_rows]
    c_a10 = [r["arm_a_hit_10"] for r in per_commit_rows]
    c_b10 = [r["arm_b_hit_10"] for r in per_commit_rows]

    # Hidden-peer catch rate (peer-level among peers missed by Arm A@10, and commit-level)
    n_missed_a10 = sum(1 for a in pair_a10 if not a)
    k_hidden_caught_b10 = sum(1 for a, b in zip(pair_a10, pair_b10) if (not a) and b)
    k_commits_hidden_caught = sum(1 for r in per_commit_rows if len(r["hidden_caught_b10"]) > 0)

    # Also uncapped hidden-peer catch (missed by entire Arm A static graph, caught by Arm B)
    n_missed_a_all = sum(r["missed_by_a_all_count"] for r in per_commit_rows)
    k_hidden_caught_all = sum(len(r["hidden_caught_b_all"]) for r in per_commit_rows)

    macro_a_r5 = statistics.fmean(r["arm_a_recall_5"] for r in per_commit_rows)
    macro_b_r5 = statistics.fmean(r["arm_b_recall_5"] for r in per_commit_rows)
    macro_a_r10 = statistics.fmean(r["arm_a_recall_10"] for r in per_commit_rows)
    macro_b_r10 = statistics.fmean(r["arm_b_recall_10"] for r in per_commit_rows)
    macro_a_p10 = statistics.fmean(r["arm_a_prec_10"] for r in per_commit_rows)
    macro_b_p10 = statistics.fmean(r["arm_b_prec_10"] for r in per_commit_rows)

    mcnemar_pairs_10 = mcnemar_exact(pair_a10, pair_b10)
    mcnemar_pairs_5 = mcnemar_exact(pair_a5, pair_b5)
    mcnemar_commits_10 = mcnemar_exact(c_a10, c_b10)
    mcnemar_commits_5 = mcnemar_exact(c_a5, c_b5)

    return {
        "n_commits": n_commits,
        "n_gt_peer_pairs": n_pairs,
        "wall_clock_s": round(proc2_wall_s, 3),
        "leakage_violations": leakage_violations,
        "arm_a_tool_failures": arm_a_tool_failures,
        "arm_a_parse_errors": arm_a_parse_errors,
        "arm_b_tool_failures": arm_b_tool_failures,
        "arm_b_parse_errors": arm_b_parse_errors,
        "arm_a": {
            "macro_recall_5": round(macro_a_r5, 4),
            "macro_recall_10": round(macro_a_r10, 4),
            "macro_precision_10": round(macro_a_p10, 4),
            "micro_peer_recall_5": {"k": a_r5_k, "n": n_pairs, "wilson_95": [round(x, 4) for x in wilson_ci(a_r5_k, n_pairs)]},
            "micro_peer_recall_10": {"k": a_r10_k, "n": n_pairs, "wilson_95": [round(x, 4) for x in wilson_ci(a_r10_k, n_pairs)]},
            "commit_hit_5": {"k": sum(c_a5), "n": n_commits, "wilson_95": [round(x, 4) for x in wilson_ci(sum(c_a5), n_commits)]},
            "commit_hit_10": {"k": sum(c_a10), "n": n_commits, "wilson_95": [round(x, 4) for x in wilson_ci(sum(c_a10), n_commits)]},
            "mean_wall_s_per_commit": round(statistics.fmean(r["arm_a_s"] for r in per_commit_rows), 4),
        },
        "arm_b": {
            "macro_recall_5": round(macro_b_r5, 4),
            "macro_recall_10": round(macro_b_r10, 4),
            "macro_precision_10": round(macro_b_p10, 4),
            "micro_peer_recall_5": {"k": b_r5_k, "n": n_pairs, "wilson_95": [round(x, 4) for x in wilson_ci(b_r5_k, n_pairs)]},
            "micro_peer_recall_10": {"k": b_r10_k, "n": n_pairs, "wilson_95": [round(x, 4) for x in wilson_ci(b_r10_k, n_pairs)]},
            "commit_hit_5": {"k": sum(c_b5), "n": n_commits, "wilson_95": [round(x, 4) for x in wilson_ci(sum(c_b5), n_commits)]},
            "commit_hit_10": {"k": sum(c_b10), "n": n_commits, "wilson_95": [round(x, 4) for x in wilson_ci(sum(c_b10), n_commits)]},
            "mean_scry_s_per_commit": round(statistics.fmean(r["scry_s"] for r in per_commit_rows), 4),
        },
        "hidden_peer_catch": {
            "peer_level_at_10": {
                "caught": k_hidden_caught_b10,
                "missed_by_a10": n_missed_a10,
                "wilson_95": [round(x, 4) for x in wilson_ci(k_hidden_caught_b10, n_missed_a10)],
            },
            "commit_level_at_10": {
                "commits_with_hidden_catch": k_commits_hidden_caught,
                "n_commits": n_commits,
                "wilson_95": [round(x, 4) for x in wilson_ci(k_commits_hidden_caught, n_commits)],
            },
            "uncapped_peer_level": {
                "caught": k_hidden_caught_all,
                "missed_by_a_all": n_missed_a_all,
                "wilson_95": [round(x, 4) for x in wilson_ci(k_hidden_caught_all, n_missed_a_all)],
            },
        },
        "lifts": {
            "macro_recall_5_pp": round((macro_b_r5 - macro_a_r5) * 100.0, 2),
            "macro_recall_10_pp": round((macro_b_r10 - macro_a_r10) * 100.0, 2),
            "micro_peer_recall_10_pp": round(((b_r10_k - a_r10_k) / n_pairs) * 100.0, 2) if n_pairs else 0.0,
            "commit_hit_10_pp": round(((sum(c_b10) - sum(c_a10)) / n_commits) * 100.0, 2) if n_commits else 0.0,
            "macro_precision_10_pp": round((macro_b_p10 - macro_a_p10) * 100.0, 2),
        },
        "paired_mcnemar": {
            "peer_level_at_10": mcnemar_pairs_10,
            "peer_level_at_5": mcnemar_pairs_5,
            "commit_hit_at_10": mcnemar_commits_10,
            "commit_hit_at_5": mcnemar_commits_5,
        },
        "per_commit": per_commit_rows,
    }


def main() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_JSON.parent.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["TMPDIR"] = str(TMP_DIR)

    # Check /tmp before run to verify zero /tmp pollution from our run
    tmp_before = set(os.listdir("/tmp"))

    t_total = time.perf_counter()
    print("=== Selecting 40 chronological held-out multi-file commits ===", flush=True)
    heldout, prior_commits_available = select_heldout_commits(TF_REPO, n_commits=40)
    print(f"Selected {len(heldout)} commits (earliest idx={heldout[-1]['git_idx_from_head']}, prior_commits_available={prior_commits_available})", flush=True)

    print("=== Running Procedure 1: Leyline Scale & Marain Compression Health ===", flush=True)
    proc1 = run_procedure_1(heldout, env)
    print(
        f"Proc1 done: index_rc={proc1['full_index']['rc']} wall={proc1['full_index']['wall_clock_s']}s "
        f"inc_p95={proc1['incremental_reindex']['stats']['p95']}s "
        f"marain_med_comp={proc1['compression_and_find_health']['median_char_compression']:.4f} "
        f"find_nf={proc1['compression_and_find_health']['find_not_found']['all']['rate']:.4f}",
        flush=True,
    )

    print("=== Running Procedure 2: Assay-2 Git Time-Travel Co-Change Prediction ===", flush=True)
    proc2 = run_procedure_2(heldout, env)

    # Verify cleanliness / scrub_status
    _, git_status_out, _, _ = run_cmd(["git", "-C", str(TF_REPO), "status", "--porcelain"], env=env)
    tmp_after = set(os.listdir("/tmp"))
    new_tmp_entries = sorted(p for p in (tmp_after - tmp_before) if "exp14" in p or "leyline" in p or "scry" in p or "transformers" in p)
    scrub_clean = (
        proc2["leakage_violations"] == 0
        and len(new_tmp_entries) == 0
        and git_status_out.strip() == ""
        and prior_commits_available >= 300
    )
    scrub_status = "CLEAN" if scrub_clean else "DIRTY"

    # Evaluate Stage 1 -> Stage 2 Go/No-Go Gates
    g1_pass = (
        proc1["full_index"]["rc"] == 0
        and proc1["incremental_reindex"]["stats"]["p95"] < 1.0
        and all(rc == 0 for rc in proc1["incremental_reindex"]["rcs"])
    )
    g2_pass = (
        proc1["compression_and_find_health"]["median_char_compression"] >= 0.45
        and proc1["compression_and_find_health"]["find_not_found"]["all"]["rate"] < 0.15
    )
    g3_p_pair = proc2["paired_mcnemar"]["peer_level_at_10"]["p_value"]
    g3_p_commit = proc2["paired_mcnemar"]["commit_hit_at_10"]["p_value"]
    g3_lift_macro_pp = proc2["lifts"]["macro_recall_10_pp"]
    g3_lift_micro_pp = proc2["lifts"]["micro_peer_recall_10_pp"]
    g3_pass = (
        (g3_p_pair < 0.05 and proc2["paired_mcnemar"]["peer_level_at_10"]["delta"] > 0)
        or (g3_p_commit < 0.05 and proc2["paired_mcnemar"]["commit_hit_at_10"]["delta"] > 0)
        or g3_lift_macro_pp >= 15.0
        or g3_lift_micro_pp >= 15.0
    )
    g4_pass = scrub_status == "CLEAN"

    overall_verdict = "GO" if (g1_pass and g2_pass and g3_pass and g4_pass) else "NO-GO"
    total_wall_s = time.perf_counter() - t_total

    result = {
        "summary": {
            "experiment": "exp14_transformers_stage1",
            "model": "none (0.00 CU deterministic zero-token pre-flight)",
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "overall_verdict": overall_verdict,
            "scrub_status": scrub_status,
            "total_wall_clock_s": round(total_wall_s, 3),
        },
        "pinned_environment": {
            "summonr_sha": git_head(Path.home() / "Work/summonr"),
            "scry_sha": git_head(Path.home() / "Work/scry"),
            "leyline_sha": git_head(Path.home() / "orca/workspaces/leyline/leyline-body-fts"),
            "marain_sha": git_head(Path.home() / "Work/marain"),
            "summonr_lab_data_sha": git_head(LAB_ROOT),
            "subject_repo": "https://github.com/huggingface/transformers.git",
            "subject_head_sha": git_head(TF_REPO, short=None),
            "prior_commits_available_before_earliest_heldout": prior_commits_available,
        },
        "gates": {
            "gate_1_leyline_scale_and_incremental": {
                "pass": g1_pass,
                "criterion": "leyline index rc=0 AND incremental refresh p95 < 1.0s",
                "observed_rc": proc1["full_index"]["rc"],
                "observed_inc_p95_s": proc1["incremental_reindex"]["stats"]["p95"],
            },
            "gate_2_marain_and_find_health": {
                "pass": g2_pass,
                "criterion": "Marain median compression >= 45% AND Tier-3 find @not_found < 15%",
                "observed_median_char_compression": proc1["compression_and_find_health"]["median_char_compression"],
                "observed_find_not_found_rate": proc1["compression_and_find_health"]["find_not_found"]["all"]["rate"],
            },
            "gate_3_ghost_arches_hidden_peer_catch": {
                "pass": g3_pass,
                "criterion": "Statistically significant hidden-peer catch (p < 0.05) OR >= +15 pp Recall@10 lift",
                "observed_peer_mcnemar_p": g3_p_pair,
                "observed_commit_mcnemar_p": g3_p_commit,
                "observed_macro_recall_10_lift_pp": g3_lift_macro_pp,
                "observed_micro_recall_10_lift_pp": g3_lift_micro_pp,
            },
            "gate_4_scrub_clean": {
                "pass": g4_pass,
                "criterion": "scrub_status=CLEAN (zero /tmp pollution, zero future leakage, clean repo)",
                "leakage_violations": proc2["leakage_violations"],
                "new_tmp_entries": new_tmp_entries,
                "tf_git_status": git_status_out.strip(),
            },
        },
        "procedure_1_leyline_marain": proc1,
        "procedure_2_assay2_cochange": proc2,
    }

    RESULT_JSON.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "heldout_40_commits.json").write_text(json.dumps(heldout, indent=2) + "\n", encoding="utf-8")
    print(f"\n=== COMPLETE: verdict={overall_verdict} scrub={scrub_status} wall={total_wall_s:.2f}s ===", flush=True)
    print(f"Wrote {RESULT_JSON}", flush=True)


if __name__ == "__main__":
    main()
