#!/usr/bin/env python3
"""Exp 12: External 6-Crate Rust Generalization Shootout.

Out-of-distribution generalization benchmark of Leyline + Marain (cb44400 body-FTS5)
on 22 real-world ground-truth bug commits (36 gold hunks) across 6 unseen Rust crates
(http, httparse, rust-url, semver, tar-rs, toml) with zero Summonr/Scry tuning bias.

Arms:
  - Arm A (rg_slice):                rg_search + 100-line read_slice
  - Arm C (leyline_marain_v1):       baseline v0.1 leyline (find, deps, read in Marain)
  - Arm E (leyline_body_fts_marain): cb44400 leyline (find w/ body-FTS5, deps, read in Marain)

Also computes zero-GPU JSON vs Marain token compression across all 6 external crates.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))

from common.llm_client import LLMClient, extract_json_object  # noqa: E402
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci  # noqa: E402

GOLD_DIR = Path.home() / "bughunt-bench/external-gold"
REPOS_DIR = Path.home() / "bughunt-bench/external-repos"
CACHE_ROOT = Path.home() / ".cache" / "exp12_repos"

LEYLINE_V1_BIN = Path.home() / "Work/leyline/target/release/leyline"
LEYLINE_V3_BIN = Path.home() / "orca/workspaces/leyline/leyline-body-fts/target/release/leyline"

MAX_TOOL_CALLS = 5
MAX_OBS_CHARS = 5500
SLICE_LINES = 100
_LEYLINE_LOCK = threading.Lock()
_CKPT_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Repo export, dual indexing (v1 + v3), and ground-truth symbol resolution
# ---------------------------------------------------------------------------


def _find_hunk_lines(file_lines: list[str], hunk_text: str) -> tuple[int, int] | None:
    """Locate 1-based inclusive line range of a gold hunk in the target file."""
    hl = [ln.strip() for ln in hunk_text.splitlines() if ln.strip()]
    if not hl:
        return None
    stripped_file = [ln.strip() for ln in file_lines]
    n = len(hl)
    for i in range(len(stripped_file) - n + 1):
        if stripped_file[i : i + n] == hl:
            return (i + 1, i + n)
    # Fallback: unique match on longest anchor lines
    for anc in sorted(hl, key=len, reverse=True)[:4]:
        hits = [idx + 1 for idx, line in enumerate(stripped_file) if line == anc]
        if len(hits) == 1:
            return (hits[0], hits[0])
    return None


def _resolve_hunk_symbols(
    dst: Path,
    db_path: Path,
    by_file: dict[str, list[dict[str, Any]]],
) -> dict[str, list[str]]:
    """Resolve each gold hunk's line range in `target` to enclosing Leyline nodes (or const/static)."""
    conn = sqlite3.connect(str(db_path))
    resolved: dict[str, list[str]] = {}
    try:
        for rel_file, hunks in by_file.items():
            fpath = dst / rel_file
            file_lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            rows = conn.execute(
                "SELECT id, kind, name, start_line, end_line "
                "FROM nodes WHERE file_path = ? AND kind != 'file' AND is_test = 0 "
                "ORDER BY (end_line - start_line) ASC",
                (rel_file,),
            ).fetchall()
            syms: list[str] = []
            for h in hunks:
                rng = _find_hunk_lines(file_lines, h.get("text", ""))
                if rng is None:
                    continue
                s, e = rng
                overlapping = []
                for nid, kind, name, sl, el in rows:
                    ov = min(e, el) - max(s, sl) + 1
                    if ov > 0:
                        overlapping.append((ov, el - sl, nid, kind, name, sl, el))
                if overlapping:
                    fn_ov = [x for x in overlapping if x[3] in ("function", "method")]
                    pool = fn_ov if fn_ov else overlapping
                    pool.sort(key=lambda x: (-x[0], x[1]))
                    best = pool[0]
                    sym = best[2].split(":", 1)[1] if ":" in best[2] else best[4]
                    syms.append(sym)
                else:
                    # Top-level const/static: check hunk text first, then scan upward up to 25 lines
                    consts = re.findall(r"\b(?:const|static)\s+([A-Z][A-Z0-9_]*)\b", h.get("text", ""))
                    if consts:
                        syms.extend(consts)
                    else:
                        window_start = max(0, s - 25)
                        found_const = None
                        for idx in range(s - 1, window_start - 1, -1):
                            m = re.search(r"\b(?:const|static)\s+([A-Z][A-Z0-9_]*)\b", file_lines[idx])
                            if m:
                                found_const = m.group(1)
                                break
                        if found_const:
                            syms.append(found_const)
            resolved[rel_file] = sorted(set(syms))
    finally:
        conn.close()
    return resolved


def load_and_prepare_cases(
    leyline_v1_bin: Path,
    leyline_v3_bin: Path,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Load all 22 ext-*.json gold cases, export target commits, index v1 & v3 DBs, resolve GT symbols."""
    CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    gold_files = sorted(GOLD_DIR.glob("ext-*.json"))
    if limit is not None:
        gold_files = gold_files[:limit]

    cases: list[dict[str, Any]] = []
    for p in gold_files:
        d = json.loads(p.read_text(encoding="utf-8"))
        cid = p.stem
        repo = d["repo_name"]
        target = d["target"]
        src_repo = REPOS_DIR / repo
        dst = CACHE_ROOT / cid
        db_v1 = CACHE_ROOT / f"{cid}_v1.sqlite"
        db_v3 = CACHE_ROOT / f"{cid}_v3.sqlite"
        marker = CACHE_ROOT / f".{cid}_{target}.ok"

        if not marker.exists() or not dst.is_dir():
            if dst.exists():
                subprocess.run(["rm", "-rf", str(dst)], check=True)
            dst.mkdir(parents=True, exist_ok=True)
            arch = subprocess.Popen(
                ["git", "-C", str(src_repo), "archive", target],
                stdout=subprocess.PIPE,
            )
            subprocess.run(["tar", "-x", "-C", str(dst)], stdin=arch.stdout, check=True)
            assert arch.wait() == 0
            for db in (db_v1, db_v3):
                if db.exists():
                    db.unlink()
            subprocess.run(
                [str(leyline_v1_bin), "--root", str(dst), "--db", str(db_v1), "index"],
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [str(leyline_v3_bin), "--root", str(dst), "--db", str(db_v3), "index"],
                check=True,
                capture_output=True,
                text=True,
            )
            marker.write_text(f"{target}\n", encoding="utf-8")
        else:
            if not db_v1.exists():
                subprocess.run(
                    [str(leyline_v1_bin), "--root", str(dst), "--db", str(db_v1), "index"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            if not db_v3.exists():
                subprocess.run(
                    [str(leyline_v3_bin), "--root", str(dst), "--db", str(db_v3), "index"],
                    check=True,
                    capture_output=True,
                    text=True,
                )

        gt_by_file = _resolve_hunk_symbols(dst, db_v3, d["by_file"])
        gt_files = sorted(d["by_file"].keys())
        gt_pairs: list[tuple[str, str]] = []
        for f, syms in gt_by_file.items():
            for s in syms:
                gt_pairs.append((f, s))

        cases.append({
            "id": cid,
            "repo": repo,
            "target": target,
            "fix_commit": d.get("fix_commit", ""),
            "category": d.get("category", "unknown"),
            "tags": d.get("tags", []),
            "summary": d.get("summary", ""),
            "hunk_count": sum(len(v) for v in d["by_file"].values()),
            "gt_files": gt_files,
            "gt_by_file": gt_by_file,
            "gt_pairs": gt_pairs,
            "repo_root": dst,
            "db_v1": db_v1,
            "db_v3": db_v3,
        })
    return cases


# ---------------------------------------------------------------------------
# Normalization, redaction, and grading (matching Exp 9 rigor)
# ---------------------------------------------------------------------------


def normalize_file(path: str) -> str:
    p = path.strip().strip("`\"'")
    if ":" in p and not p.endswith(".rs") and not p.endswith(".py"):
        p = p.split(":", 1)[0]
    p = p.lstrip("./").lstrip("/")
    return p


def normalize_symbol(sym: str, file_hint: str = "") -> tuple[str, str]:
    """Normalize symbol string; also return updated file if 'file:symbol' was passed."""
    s = sym.strip().strip("`\"'")
    f_out = file_hint
    if ":" in s and not s.startswith("::"):
        idx = s.find(":")
        if idx > 0 and (idx + 1 >= len(s) or s[idx + 1] != ":"):
            maybe_file, rest = s[:idx], s[idx + 1 :]
            if maybe_file.endswith((".rs", ".py")):
                if not f_out:
                    f_out = normalize_file(maybe_file)
                s = rest.strip()
    # Normalize Rust trait-impl Leyline syntax:
    #   'HeaderMap as Extend<(HeaderName, T)>::extend' -> 'HeaderMap::extend'
    #   'Table as de::Deserialize<...>::deserialize::Visitor as de::Visitor<...>::visit_map'
    while " as " in s:
        s_new = re.sub(r"\s+as\s+[^:]+(?:::[A-Za-z_][A-Za-z0-9_<>', ]*)*?(?=::[a-z_][a-zA-Z0-9_]*\b)", "", s, count=1)
        if s_new == s:
            s_new = re.sub(r"\s+as\s+[^:]+::", "::", s, count=1)
        if s_new == s:
            break
        s = s_new
    s = re.sub(r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:const\s+)?fn\s+", "", s)
    s = re.sub(r"^(?:pub(?:\([^)]*\))?\s+)?(?:const|static)\s+", "", s)
    s = re.sub(r"\([^)]*\)$", "", s).strip()
    return f_out, s


def redact_case(case: dict[str, Any], redact: bool = True) -> str:
    """Deterministically mask exact file paths and target symbol names in the symptom summary."""
    summary = case["summary"]
    if not redact:
        return summary

    tokens_to_mask: list[str] = []
    # Mask exact file paths and basenames
    for f in case["gt_files"]:
        tokens_to_mask.append(f)
        base = f.rsplit("/", 1)[-1]
        if base not in ("lib.rs", "mod.rs", "main.rs"):
            tokens_to_mask.append(base)
    # Mask target symbol names (full, normalized, and short method/fn names)
    stop_short = {"new", "main", "render", "value", "schema", "parse", "from", "into", "next", "default", "PATH"}
    for _f, raw_sym in case["gt_pairs"]:
        norm_sym = normalize_symbol(raw_sym)[1]
        for s in (raw_sym, norm_sym):
            if len(s) >= 4 and s not in stop_short:
                tokens_to_mask.append(s)
            if "::" in s:
                short = s.split("::")[-1]
                if len(short) >= 4 and short not in stop_short:
                    tokens_to_mask.append(short)
                # Also mask `Type::method` tail for nested paths like `form_urlencoded::Serializer::for_suffix`
                parts = s.split("::")
                if len(parts) >= 2:
                    tail2 = "::".join(parts[-2:])
                    if len(tail2) >= 4:
                        tokens_to_mask.append(tail2)

    redacted = summary
    for tok in sorted(set(tokens_to_mask), key=len, reverse=True):
        pat = rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])"
        redacted = re.sub(pat, "<target>", redacted)
    return redacted


def grade_submission(case: dict[str, Any], pred_file: str, pred_symbol: str) -> dict[str, bool]:
    nf = normalize_file(pred_file)
    nf, ns = normalize_symbol(pred_symbol, nf)

    gt_files = {normalize_file(f) for f in case["gt_files"]}
    accepted: set[tuple[str, str]] = set()
    for f, raw_sym in case["gt_pairs"]:
        gf = normalize_file(f)
        ns_gt = normalize_symbol(raw_sym)[1]
        accepted.add((gf, ns_gt))
        # For deeply nested trait-impl symbols like `Table::deserialize::Visitor::visit_map`,
        # also accept the direct enclosing `Visitor::visit_map` or `Table::deserialize`.
        parts = ns_gt.split("::")
        if len(parts) > 2:
            accepted.add((gf, "::".join(parts[-2:])))
            accepted.add((gf, "::".join(parts[:2])))

    file_hit = nf in gt_files
    exact_hit = (nf, ns) in accepted
    short_pred = ns.split("::")[-1] if ns else ""
    short_accepted = {s.split("::")[-1] for (f, s) in accepted if f == nf}
    short_hit = file_hit and bool(short_pred) and (short_pred in short_accepted)
    return {
        "exact_hit": exact_hit,
        "file_hit": file_hit,
        "short_symbol_hit": short_hit,
    }


def _truncate(text: str, limit: int = MAX_OBS_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


# ---------------------------------------------------------------------------
# Tool backends
# ---------------------------------------------------------------------------


def run_rg_search(repo_root: Path, pattern: str, sub_path: str = "") -> str:
    pattern = str(pattern or "").strip()
    if not pattern:
        return "ERROR: pattern is required."
    target = repo_root
    if sub_path:
        cand = (repo_root / sub_path.lstrip("/")).resolve()
        if not str(cand).startswith(str(repo_root.resolve())):
            return "ERROR: path escapes repository root."
        if cand.exists():
            target = cand
        else:
            return f"ERROR: path not found: {sub_path}"
    cmd = [
        "rg",
        "-n",
        "--no-heading",
        "--color=never",
        "--max-count",
        "6",
        "--max-filesize",
        "500K",
        "-g",
        "*.rs",
        "--",
        pattern,
        str(target),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode == 1:
        return f"NO_MATCHES for pattern={pattern!r}"
    if r.returncode != 0:
        cmd_fixed = cmd[:1] + ["-F"] + cmd[1:]
        r2 = subprocess.run(cmd_fixed, capture_output=True, text=True, timeout=15)
        if r2.returncode == 1:
            return f"NO_MATCHES for literal pattern={pattern!r}"
        if r2.returncode != 0:
            return f"ERROR: rg failed: {r.stderr.strip()[:300]}"
        r = r2
    prefix = str(repo_root.resolve()) + "/"
    lines = []
    for ln in r.stdout.splitlines():
        if ln.startswith(prefix):
            ln = ln[len(prefix) :]
        lines.append(ln)
        if len(lines) >= 40:
            lines.append("...[capped at 40 matches]")
            break
    return _truncate("\n".join(lines))


def run_read_slice(repo_root: Path, file_path: str, start_line: int = 1) -> str:
    rel = normalize_file(str(file_path or ""))
    if not rel:
        return "ERROR: file is required."
    cand = (repo_root / rel).resolve()
    if not str(cand).startswith(str(repo_root.resolve())):
        return "ERROR: path escapes repository root."
    if not cand.is_file():
        return f"ERROR: file not found: {rel}"
    try:
        start = max(1, int(start_line))
    except (TypeError, ValueError):
        start = 1
    lines = cand.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    end = min(total, start + SLICE_LINES - 1)
    if start > total:
        return f"ERROR: start_line {start} exceeds file length ({total} lines)."
    body = [f"{rel} (lines {start}-{end} of {total}):"]
    for i in range(start, end + 1):
        body.append(f"{i:4d}: {lines[i - 1]}")
    return _truncate("\n".join(body))


def run_leyline_cmd(
    repo_root: Path,
    db_path: Path,
    task_id: str,
    fmt: str,
    subcmd: str,
    args: dict[str, Any],
    leyline_bin: Path,
) -> str:
    base = [
        str(leyline_bin),
        "--root",
        str(repo_root),
        "--db",
        str(db_path),
        "--task-id",
        task_id,
    ]
    if subcmd == "find":
        q = str(args.get("query") or "").strip()
        if not q:
            return "ERROR: query is required."
        detail = str(args.get("detail") or "preview").strip()
        if detail not in ("fold", "preview", "full"):
            detail = "preview"
        try:
            limit = max(1, min(15, int(args.get("limit", 8))))
        except (TypeError, ValueError):
            limit = 8
        cmd = base + ["find", q, "--detail", detail, "--limit", str(limit), "--format", fmt]
        if args.get("kind"):
            cmd += ["--kind", str(args["kind"])]
    elif subcmd == "deps":
        sid = str(args.get("symbol_id") or "").strip()
        if not sid:
            return "ERROR: symbol_id is required (format 'path/to/file.rs:symbol')."
        direction = str(args.get("direction") or "both").strip()
        if direction not in ("in", "out", "both"):
            direction = "both"
        cmd = base + ["deps", sid, "--direction", direction, "--format", fmt]
        ek = args.get("edge_kinds")
        if ek:
            if isinstance(ek, list):
                ek = ",".join(str(x) for x in ek)
            cmd += ["--edge-kinds", str(ek)]
    elif subcmd == "read":
        sid = str(args.get("symbol_id") or "").strip()
        if not sid:
            return "ERROR: symbol_id is required (format 'path/to/file.rs:symbol')."
        cmd = base + ["read", sid, "--format", fmt]
        if args.get("include_imports"):
            cmd.append("--include-imports")
    else:
        return f"ERROR: unknown leyline subcommand {subcmd!r}"

    with _LEYLINE_LOCK:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    out = r.stdout.strip()
    if r.returncode != 0 and not out:
        return f"ERROR: leyline {subcmd} failed: {r.stderr.strip()[:400]}"
    return _truncate(out)


# ---------------------------------------------------------------------------
# Zero-GPU token compression benchmark (JSON vs Marain across all 6 crates)
# ---------------------------------------------------------------------------


def run_compression_benchmark(cases: list[dict[str, Any]], leyline_v3_bin: Path) -> dict[str, Any]:
    """Measure JSON vs Marain payload compression for find/deps/read across all 6 external crates."""
    # Pick one representative case per crate (first case of each crate)
    by_crate: dict[str, dict[str, Any]] = {}
    for c in cases:
        if c["repo"] not in by_crate:
            by_crate[c["repo"]] = c

    per_crate: dict[str, Any] = {}
    totals = {
        op: {"json_chars": 0, "marain_chars": 0, "json_est_toks": 0, "marain_est_toks": 0, "count": 0}
        for op in ("find", "deps", "read")
    }

    for crate, c in sorted(by_crate.items()):
        dst = c["repo_root"]
        db3 = c["db_v3"]
        conn = sqlite3.connect(str(db3))
        rows = conn.execute(
            "SELECT id, name FROM nodes WHERE kind IN ('function', 'method') AND is_test = 0 ORDER BY id LIMIT 5"
        ).fetchall()
        conn.close()

        crate_stats = {
            op: {"json_chars": 0, "marain_chars": 0, "json_est_toks": 0, "marain_est_toks": 0, "count": 0}
            for op in ("find", "deps", "read")
        }

        # 1. find queries (using crate tags + top symbol names)
        find_queries = list(dict.fromkeys([*c.get("tags", []), *[r[1] for r in rows[:3]]]))[:4]
        for q in find_queries:
            q_clean = re.sub(r"[^A-Za-z0-9_ ]+", " ", q).strip()
            if not q_clean:
                continue
            j_out = run_leyline_cmd(dst, db3, f"comp-{crate}", "json", "find", {"query": q_clean, "detail": "preview", "limit": 8}, leyline_v3_bin)
            m_out = run_leyline_cmd(dst, db3, f"comp-{crate}", "marain", "find", {"query": q_clean, "detail": "preview", "limit": 8}, leyline_v3_bin)
            for d in (crate_stats["find"], totals["find"]):
                d["json_chars"] += len(j_out)
                d["marain_chars"] += len(m_out)
                d["json_est_toks"] += (len(j_out) + 3) // 4
                d["marain_est_toks"] += (len(m_out) + 3) // 4
                d["count"] += 1

        # 2. deps + read on up to 3 real symbols per crate
        for sid, _name in rows[:3]:
            for op, op_args in (("deps", {"symbol_id": sid, "direction": "both"}), ("read", {"symbol_id": sid})):
                j_out = run_leyline_cmd(dst, db3, f"comp-{crate}", "json", op, op_args, leyline_v3_bin)
                m_out = run_leyline_cmd(dst, db3, f"comp-{crate}", "marain", op, op_args, leyline_v3_bin)
                for d in (crate_stats[op], totals[op]):
                    d["json_chars"] += len(j_out)
                    d["marain_chars"] += len(m_out)
                    d["json_est_toks"] += (len(j_out) + 3) // 4
                    d["marain_est_toks"] += (len(m_out) + 3) // 4
                    d["count"] += 1

        for op in ("find", "deps", "read"):
            jc = crate_stats[op]["json_chars"]
            mc = crate_stats[op]["marain_chars"]
            crate_stats[op]["reduction_pct"] = round((1.0 - mc / jc) * 100.0, 2) if jc else 0.0
        jc_all = sum(crate_stats[op]["json_chars"] for op in ("find", "deps", "read"))
        mc_all = sum(crate_stats[op]["marain_chars"] for op in ("find", "deps", "read"))
        crate_stats["overall_reduction_pct"] = round((1.0 - mc_all / jc_all) * 100.0, 2) if jc_all else 0.0
        per_crate[crate] = crate_stats

    for op in ("find", "deps", "read"):
        jc = totals[op]["json_chars"]
        mc = totals[op]["marain_chars"]
        totals[op]["reduction_pct"] = round((1.0 - mc / jc) * 100.0, 2) if jc else 0.0
    jc_tot = sum(totals[op]["json_chars"] for op in ("find", "deps", "read"))
    mc_tot = sum(totals[op]["marain_chars"] for op in ("find", "deps", "read"))
    return {
        "overall": {
            "json_chars": jc_tot,
            "marain_chars": mc_tot,
            "json_est_toks": sum(totals[op]["json_est_toks"] for op in ("find", "deps", "read")),
            "marain_est_toks": sum(totals[op]["marain_est_toks"] for op in ("find", "deps", "read")),
            "reduction_pct": round((1.0 - mc_tot / jc_tot) * 100.0, 2) if jc_tot else 0.0,
        },
        "by_op": totals,
        "by_crate": per_crate,
    }


# ---------------------------------------------------------------------------
# System prompts (identical structure to Exp 9)
# ---------------------------------------------------------------------------

SYSTEM_ARM_A = """You are a precise Rust bug localization agent.
Your goal: identify the exact repository file path and enclosing symbol (`file` and `symbol`) containing the bug described in the report.
You have at most 5 exploration tool calls before you MUST call `submit`.

Available tools (respond with EXACTLY ONE JSON object and no extra text):
1. {"tool": "rg_search", "pattern": "<regex_or_text>", "path": "<optional_subdir_or_file>"}
   Search .rs files with ripgrep (returns up to 40 matching file:line:text hits).
2. {"tool": "read_slice", "file": "<repo_relative_path>", "start_line": 1}
   Read a 100-line numbered slice starting at start_line.
3. {"tool": "submit", "file": "<repo_relative_path>", "symbol": "<symbol_name>"}
   Submit your final localization. For methods inside `impl Type`, use `Type::method`. For free functions, use `fn_name`. For top-level constants, use `CONST_NAME`.

Rules:
- Output ONLY a single valid JSON object per turn.
- Verify the enclosing function/method/constant name before submitting.
- Do not repeat identical tool calls."""


def make_leyline_system_prompt(body_fts: bool = False) -> str:
    if body_fts:
        find_desc = (
            "Search indexed symbols by symbol name, type, file path, signature, docstring, or function body tokens "
            "(including error messages, identifiers, and literals)."
        )
        start_rule = (
            "Start with `leyline_find` using error strings, identifiers, or domain/type terms from the bug report, "
            "use `leyline_deps` to hop to callees/callers, and `leyline_read` to confirm the buggy symbol."
        )
    else:
        find_desc = (
            "Search indexed symbols by symbol name, type, file path, signature, or docstring "
            "(does NOT grep raw body lines; query concepts, types, callers, or module names)."
        )
        start_rule = (
            "Start with `leyline_find` using domain/type/caller terms from the bug report, "
            "use `leyline_deps` to hop to callees/callers, and `leyline_read` to confirm the buggy symbol."
        )
    return f"""You are a precise Rust bug localization agent using the Leyline code-graph index (Marain compact output format).
Your goal: identify the exact repository file path and enclosing symbol (`file` and `symbol`) containing the bug described in the report.
You have at most 5 exploration tool calls before you MUST call `submit`.

Available tools (respond with EXACTLY ONE JSON object and no extra text):
1. {{"tool": "leyline_find", "query": "<terms>", "detail": "fold|preview|full", "limit": 8}}
   {find_desc}
   Returns canonical `symbol_id`s in the form `path/to/file.rs:symbol`.
2. {{"tool": "leyline_deps", "symbol_id": "<path:symbol>", "direction": "in|out|both", "edge_kinds": "CALLS,USES_TYPE"}}
   Inspect 1-hop incoming callers (`in`), outgoing callees (`out`), or both (`both`) for a `symbol_id`.
3. {{"tool": "leyline_read", "symbol_id": "<path:symbol>", "include_imports": false}}
   Read the exact source code of a single symbol by its `symbol_id`.
4. {{"tool": "submit", "file": "<repo_relative_path>", "symbol": "<symbol_name>"}}
   Submit your final localization. For methods inside `impl Type`, use `Type::method`. For free functions, use `fn_name`. For top-level constants, use `CONST_NAME`.

Rules:
- Output ONLY a single valid JSON object per turn.
- {start_rule}
- Do not repeat identical tool calls."""


# ---------------------------------------------------------------------------
# Episode runner
# ---------------------------------------------------------------------------


@dataclass
class EpisodeResult:
    case_id: str
    repo: str
    category: str
    arm: str
    gt_files: list[str]
    gt_symbols: list[str]
    pred_file: str
    pred_symbol: str
    exact_hit: bool
    file_hit: bool
    short_symbol_hit: bool
    tool_calls: int
    turns: int
    tool_adopted: bool
    parse_errors: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    tool_obs_chars: int
    tool_obs_est_tokens: int
    wall_clock_sec: float
    trace: list[dict[str, Any]]


def run_episode(
    client: LLMClient,
    arm: str,
    case: dict[str, Any],
    leyline_v1_bin: Path,
    leyline_v3_bin: Path,
    redact: bool = True,
) -> EpisodeResult:
    t0 = time.perf_counter()
    red_summary = redact_case(case, redact=redact)

    if arm == "rg_slice":
        sys_prompt = SYSTEM_ARM_A
        allowed_explore = {"rg_search", "read_slice"}
        db_path = case["db_v1"]
        leyline_bin = leyline_v1_bin
    elif arm == "leyline_marain_v1":
        sys_prompt = make_leyline_system_prompt(body_fts=False)
        allowed_explore = {"leyline_find", "leyline_deps", "leyline_read"}
        db_path = case["db_v1"]
        leyline_bin = leyline_v1_bin
    elif arm == "leyline_body_fts_marain":
        sys_prompt = make_leyline_system_prompt(body_fts=True)
        allowed_explore = {"leyline_find", "leyline_deps", "leyline_read"}
        db_path = case["db_v3"]
        leyline_bin = leyline_v3_bin
    else:
        raise ValueError(f"Unknown arm: {arm}")

    tags_str = ", ".join(case.get("tags", [])) or "none"
    user_prompt = (
        f"Repository: `{case['repo']}`\n"
        f"Case ID: {case['id']}\n"
        f"Category: {case['category']} | Tags: {tags_str}\n"
        f"Symptom: {red_summary}\n\n"
        f"Localize the exact buggy `file` and `symbol` within {MAX_TOOL_CALLS} tool calls."
    )

    messages: list[dict[str, str]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]

    repo_root: Path = case["repo_root"]
    task_id = f"exp12-{arm}-{case['id']}"
    tool_calls = 0
    turns = 0
    parse_errors = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    tool_obs_chars = 0
    tool_obs_est_tokens = 0
    pred_file = ""
    pred_symbol = ""
    trace: list[dict[str, Any]] = []

    max_turns = MAX_TOOL_CALLS + 2

    while turns < max_turns:
        turns += 1
        while sum(len(m["content"]) for m in messages) > 22000 and len(messages) > 4:
            if len(messages[3]["content"]) > 400:
                messages[3]["content"] = messages[3]["content"][:400] + "\n...[older observation trimmed]"
            else:
                break

        resp = client.chat(messages, max_tokens=256, temperature=0.0)
        prompt_tokens += resp.prompt_tokens
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens

        raw_text = resp.content.strip()
        messages.append({"role": "assistant", "content": raw_text})
        action = extract_json_object(raw_text)

        if not action or not isinstance(action.get("tool"), str):
            parse_errors += 1
            trace.append({"turn": turns, "error": "invalid_json", "raw": raw_text[:200]})
            if tool_calls >= MAX_TOOL_CALLS:
                messages.append({
                    "role": "user",
                    "content": 'Invalid JSON. Tool budget exhausted. Reply ONLY with {"tool": "submit", "file": "...", "symbol": "..."}.',
                })
            else:
                messages.append({
                    "role": "user",
                    "content": "Invalid JSON. Respond with a single JSON object containing a valid `tool` field.",
                })
            continue

        tool = action["tool"].strip()

        if tool == "submit":
            pred_file = str(action.get("file") or "")
            pred_symbol = str(action.get("symbol") or "")
            trace.append({"turn": turns, "tool": "submit", "file": pred_file, "symbol": pred_symbol})
            break

        if tool not in allowed_explore:
            parse_errors += 1
            trace.append({"turn": turns, "error": f"disallowed_tool:{tool}"})
            messages.append({
                "role": "user",
                "content": f"Tool `{tool}` is not available in this arm. Allowed: {sorted(allowed_explore | {'submit'})}.",
            })
            continue

        if tool_calls >= MAX_TOOL_CALLS:
            trace.append({"turn": turns, "error": "budget_exhausted_forced_submit", "attempted": tool})
            messages.append({
                "role": "user",
                "content": 'Tool budget (5/5) is exhausted. You MUST now reply ONLY with {"tool": "submit", "file": "...", "symbol": "..."}.',
            })
            continue

        tool_calls += 1
        if tool == "rg_search":
            obs = run_rg_search(repo_root, action.get("pattern", ""), action.get("path", ""))
        elif tool == "read_slice":
            obs = run_read_slice(repo_root, action.get("file", ""), action.get("start_line", 1))
        elif tool == "leyline_find":
            obs = run_leyline_cmd(repo_root, db_path, task_id, "marain", "find", action, leyline_bin)
        elif tool == "leyline_deps":
            obs = run_leyline_cmd(repo_root, db_path, task_id, "marain", "deps", action, leyline_bin)
        elif tool == "leyline_read":
            obs = run_leyline_cmd(repo_root, db_path, task_id, "marain", "read", action, leyline_bin)
        else:
            obs = f"ERROR: unhandled tool {tool}"

        obs_chars = len(obs)
        obs_toks = (obs_chars + 3) // 4
        tool_obs_chars += obs_chars
        tool_obs_est_tokens += obs_toks
        trace.append({
            "turn": turns,
            "tool": tool,
            "args": {k: v for k, v in action.items() if k != "tool"},
            "obs_chars": obs_chars,
            "obs_preview": obs[:220],
        })

        rem = MAX_TOOL_CALLS - tool_calls
        if rem == 0:
            suffix = '\n\n[Tool budget 5/5 used. You MUST now call {"tool": "submit", "file": "...", "symbol": "..."}.]'
        else:
            suffix = f"\n\n[Tool calls used: {tool_calls}/{MAX_TOOL_CALLS}. {rem} remaining before submit.]"
        messages.append({"role": "user", "content": obs + suffix})

    wall_sec = time.perf_counter() - t0
    grades = grade_submission(case, pred_file, pred_symbol)
    gt_syms_flat = sorted({f"{f}:{s}" for f, s in case["gt_pairs"]})
    return EpisodeResult(
        case_id=case["id"],
        repo=case["repo"],
        category=case["category"],
        arm=arm,
        gt_files=case["gt_files"],
        gt_symbols=gt_syms_flat,
        pred_file=pred_file,
        pred_symbol=pred_symbol,
        exact_hit=grades["exact_hit"],
        file_hit=grades["file_hit"],
        short_symbol_hit=grades["short_symbol_hit"],
        tool_calls=tool_calls,
        turns=turns,
        tool_adopted=(tool_calls > 0),
        parse_errors=parse_errors,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        tool_obs_chars=tool_obs_chars,
        tool_obs_est_tokens=tool_obs_est_tokens,
        wall_clock_sec=round(wall_sec, 3),
        trace=trace,
    )


# ---------------------------------------------------------------------------
# Deterministic offline mock model (0 CU smoke test exercising real tools)
# ---------------------------------------------------------------------------


def make_mock_fn() -> Any:
    def mock_fn(messages: list[dict[str, str]], _schema: dict[str, Any] | None) -> str:
        sys_msg = messages[0]["content"]
        user_msg = messages[1]["content"]
        turn_idx = sum(1 for m in messages if m["role"] == "assistant")
        is_rg = "rg_search" in sys_msg

        tokens = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{4,}\b", user_msg)
        stop = {
            "Repository", "Symptom", "Category", "Localize", "within", "target",
            "exact", "buggy", "symbol", "calls", "valid", "which", "where", "after",
            "before", "without", "instead", "accepted", "panicked", "overflowed",
        }
        cands = [t for t in tokens if t not in stop and not t.startswith("ext_")]
        q = cands[0] if cands else "parse"

        if is_rg:
            if turn_idx == 0:
                return json.dumps({"tool": "rg_search", "pattern": q})
            if turn_idx == 1:
                last = messages[-1]["content"]
                m = re.search(r"^([^\s:]+\.rs):(\d+):", last, re.MULTILINE)
                if m:
                    return json.dumps({"tool": "read_slice", "file": m.group(1), "start_line": max(1, int(m.group(2)) - 5)})
                return json.dumps({"tool": "submit", "file": "src/lib.rs", "symbol": "unknown"})
            last = messages[-1]["content"]
            fm = re.search(r"^([^\s(]+\.rs)\s+\(lines", last)
            fnm = re.search(r"fn\s+([A-Za-z0-9_]+)\s*[<(]", last)
            return json.dumps({
                "tool": "submit",
                "file": fm.group(1) if fm else "src/lib.rs",
                "symbol": fnm.group(1) if fnm else "unknown",
            })
        else:
            if turn_idx == 0:
                return json.dumps({"tool": "leyline_find", "query": q, "detail": "preview", "limit": 5})
            if turn_idx == 1:
                last = messages[-1]["content"]
                m_marain = re.search(r"([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", last)
                if m_marain:
                    return json.dumps({"tool": "leyline_deps", "symbol_id": m_marain.group(1), "direction": "both"})
                return json.dumps({"tool": "submit", "file": "src/lib.rs", "symbol": "unknown"})
            if turn_idx == 2:
                last = messages[-1]["content"]
                m_marain = re.search(r"([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", last)
                if m_marain:
                    return json.dumps({"tool": "leyline_read", "symbol_id": m_marain.group(1)})
            for m in reversed(messages):
                if m["role"] == "user":
                    mm = re.search(r"([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", m["content"])
                    if mm and ":" in mm.group(1):
                        f, s = mm.group(1).split(":", 1)
                        return json.dumps({"tool": "submit", "file": f, "symbol": s})
            return json.dumps({"tool": "submit", "file": "src/lib.rs", "symbol": "unknown"})

    return mock_fn


# ---------------------------------------------------------------------------
# Aggregation & reporting
# ---------------------------------------------------------------------------


def summarize_arm(episodes: list[EpisodeResult]) -> dict[str, Any]:
    n = len(episodes)
    exact_k = sum(1 for e in episodes if e.exact_hit)
    file_k = sum(1 for e in episodes if e.file_hit)
    short_k = sum(1 for e in episodes if e.short_symbol_hit)
    adopted_k = sum(1 for e in episodes if e.tool_adopted)
    p_ex, lo_ex, hi_ex = wilson_ci(exact_k, n)
    p_fi, lo_fi, hi_fi = wilson_ci(file_k, n)
    p_sh, lo_sh, hi_sh = wilson_ci(short_k, n)

    tool_counts: dict[str, int] = {}
    not_found_calls = 0
    not_found_episodes = 0
    total_explore_calls = 0
    for e in episodes:
        ep_nf = False
        for step in e.trace:
            t = step.get("tool")
            if t and t != "submit":
                tool_counts[t] = tool_counts.get(t, 0) + 1
                total_explore_calls += 1
                prev = str(step.get("obs_preview") or "")
                if "@not_found" in prev or '"not_found"' in prev or "NO_MATCHES" in prev:
                    not_found_calls += 1
                    ep_nf = True
        if ep_nf:
            not_found_episodes += 1

    # Per-crate breakdown
    crates = sorted({e.repo for e in episodes})
    per_crate: dict[str, Any] = {}
    for cr in crates:
        ceps = [e for e in episodes if e.repo == cr]
        cn = len(ceps)
        cek = sum(1 for e in ceps if e.exact_hit)
        cfk = sum(1 for e in ceps if e.file_hit)
        per_crate[cr] = {
            "n": cn,
            "exact_hits": cek,
            "exact_acc": round(cek / cn, 4) if cn else 0.0,
            "file_hits": cfk,
            "file_acc": round(cfk / cn, 4) if cn else 0.0,
            "total_tokens": sum(e.total_tokens for e in ceps),
        }

    return {
        "n": n,
        "exact_hits": exact_k,
        "exact_acc": round(p_ex, 4),
        "exact_wilson_95": [round(lo_ex, 4), round(hi_ex, 4)],
        "file_hits": file_k,
        "file_acc": round(p_fi, 4),
        "file_wilson_95": [round(lo_fi, 4), round(hi_fi, 4)],
        "short_symbol_hits": short_k,
        "short_symbol_acc": round(p_sh, 4),
        "short_symbol_wilson_95": [round(lo_sh, 4), round(hi_sh, 4)],
        "tool_adopted": adopted_k,
        "tool_adoption_rate": round(adopted_k / n, 4) if n else 0.0,
        "parse_errors_total": sum(e.parse_errors for e in episodes),
        "tool_call_breakdown": tool_counts,
        "not_found_calls": not_found_calls,
        "not_found_call_rate": round(not_found_calls / total_explore_calls, 4) if total_explore_calls else 0.0,
        "not_found_episodes": not_found_episodes,
        "not_found_episode_rate": round(not_found_episodes / n, 4) if n else 0.0,
        "total_visible_tokens": sum(e.total_tokens for e in episodes),
        "prompt_tokens_total": sum(e.prompt_tokens for e in episodes),
        "completion_tokens_total": sum(e.completion_tokens for e in episodes),
        "tokens_per_bug": summarize_numeric([float(e.total_tokens) for e in episodes]),
        "tool_obs_chars_total": sum(e.tool_obs_chars for e in episodes),
        "tool_obs_est_tokens_total": sum(e.tool_obs_est_tokens for e in episodes),
        "tool_obs_est_tokens_per_bug": summarize_numeric([float(e.tool_obs_est_tokens) for e in episodes]),
        "tool_calls": summarize_numeric([float(e.tool_calls) for e in episodes]),
        "turns": summarize_numeric([float(e.turns) for e in episodes]),
        "wall_clock_sec_total": round(sum(e.wall_clock_sec for e in episodes), 2),
        "wall_clock_sec": summarize_numeric([e.wall_clock_sec for e in episodes]),
        "per_crate": per_crate,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Exp 12: External 6-Crate Rust Generalization Shootout")
    ap.add_argument("--base-url", default="http://127.0.0.1:18500/v1")
    ap.add_argument("--model", default="qwen2.5-14b")
    ap.add_argument("--mock", action="store_true", help="Run offline deterministic smoke test (0 CU)")
    ap.add_argument("--limit", type=int, default=None, help="Limit number of cases")
    ap.add_argument("--no-redact", action="store_true", help="Do not redact target file/symbol names")
    ap.add_argument("--arms", default="rg_slice,leyline_marain_v1,leyline_body_fts_marain")
    ap.add_argument("--workers", type=int, default=1, help="Concurrent episode workers")
    ap.add_argument("--checkpoint", type=Path, default=None, help="JSONL checkpoint file for resume")
    ap.add_argument("--leyline-v1-bin", type=Path, default=LEYLINE_V1_BIN)
    ap.add_argument("--leyline-v3-bin", type=Path, default=LEYLINE_V3_BIN)
    ap.add_argument("--gpu-owner", default="", help="Optional X-Gpu-Owner header for gpu-broker")
    ap.add_argument("--output", "--out", dest="output", type=Path, required=True)
    args = ap.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    redact = not args.no_redact

    print("[exp12] Preparing 22 external Rust cases and dual Leyline indexes (v1 + v3)...", flush=True)
    cases = load_and_prepare_cases(args.leyline_v1_bin, args.leyline_v3_bin, limit=args.limit)
    print(f"[exp12] Prepared {len(cases)} cases across {len({c['repo'] for c in cases})} crates.", flush=True)

    print("[exp12] Running zero-GPU JSON vs Marain token compression benchmark...", flush=True)
    compression = run_compression_benchmark(cases, args.leyline_v3_bin)
    print(
        f"[exp12] Compression (JSON -> Marain): overall={compression['overall']['reduction_pct']:.1f}% "
        f"(find={compression['by_op']['find']['reduction_pct']:.1f}%, "
        f"deps={compression['by_op']['deps']['reduction_pct']:.1f}%, "
        f"read={compression['by_op']['read']['reduction_pct']:.1f}%)",
        flush=True,
    )

    extra_headers = {"X-Gpu-Owner": args.gpu_owner} if args.gpu_owner else None
    client = LLMClient(
        base_url=args.base_url,
        model="mock-deterministic" if args.mock else args.model,
        temperature=0.0,
        max_tokens=256,
        timeout=120.0,
        extra_headers=extra_headers,
        mock_fn=make_mock_fn() if args.mock else None,
    )

    cached: dict[tuple[str, str], EpisodeResult] = {}
    if args.checkpoint and args.checkpoint.exists():
        with args.checkpoint.open("r", encoding="utf-8") as cf:
            for ln in cf:
                ln = ln.strip()
                if not ln:
                    continue
                d = json.loads(ln)
                ep = EpisodeResult(**d)
                cached[(ep.case_id, ep.arm)] = ep
        print(f"[exp12] Loaded {len(cached)} cached episodes from {args.checkpoint}", flush=True)

    print(
        f"[exp12] Starting {'MOCK' if args.mock else 'LIVE'} run: "
        f"model={client.model} n_cases={len(cases)} arms={arms} workers={args.workers} redact={redact}",
        flush=True,
    )

    t_all = time.perf_counter()
    if args.checkpoint:
        args.checkpoint.parent.mkdir(parents=True, exist_ok=True)

    def _run_one(case: dict[str, Any], arm: str) -> tuple[EpisodeResult, bool]:
        key = (case["id"], arm)
        if key in cached:
            return cached[key], True
        ep = run_episode(client, arm, case, args.leyline_v1_bin, args.leyline_v3_bin, redact=redact)
        if args.checkpoint:
            with _CKPT_LOCK:
                with args.checkpoint.open("a", encoding="utf-8") as cf:
                    cf.write(json.dumps(ep.__dict__) + "\n")
        return ep, False

    ep_map: dict[tuple[str, str], EpisodeResult] = {}
    if args.workers <= 1:
        for i, case in enumerate(cases, 1):
            parts = [f"[{i:02d}/{len(cases):02d}] {case['id']} ({case['repo']})"]
            for arm in arms:
                ep, was_cached = _run_one(case, arm)
                ep_map[(case["id"], arm)] = ep
                mark = "OK" if ep.exact_hit else ("FILE" if ep.file_hit else "MISS")
                tag = "(cached)" if was_cached else ""
                parts.append(f"{arm}={mark}({ep.tool_calls}c,{ep.total_tokens}t,{ep.wall_clock_sec:.1f}s){tag}")
            print(" | ".join(parts), flush=True)
    else:
        tasks = [(case, arm) for case in cases for arm in arms]
        done_by_case: dict[str, dict[str, tuple[EpisodeResult, bool]]] = {c["id"]: {} for c in cases}
        completed = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(_run_one, case, arm): (case, arm) for case, arm in tasks}
            for fut in concurrent.futures.as_completed(futs):
                case, arm = futs[fut]
                ep, was_cached = fut.result()
                ep_map[(case["id"], arm)] = ep
                done_by_case[case["id"]][arm] = (ep, was_cached)
                if len(done_by_case[case["id"]]) == len(arms):
                    completed += 1
                    parts = [f"[{completed:02d}/{len(cases):02d}] {case['id']} ({case['repo']})"]
                    for a in arms:
                        e_a, c_a = done_by_case[case["id"]][a]
                        mark = "OK" if e_a.exact_hit else ("FILE" if e_a.file_hit else "MISS")
                        tag = "(cached)" if c_a else ""
                        parts.append(f"{a}={mark}({e_a.tool_calls}c,{e_a.total_tokens}t,{e_a.wall_clock_sec:.1f}s){tag}")
                    print(" | ".join(parts), flush=True)

    results_by_arm: dict[str, list[EpisodeResult]] = {
        a: [ep_map[(c["id"], a)] for c in cases] for a in arms
    }
    wall_total = round(time.perf_counter() - t_all, 2)
    arm_summaries = {a: summarize_arm(results_by_arm[a]) for a in arms}

    # Exact paired McNemar tests across all pairs
    mcnemar: dict[str, Any] = {}
    pairs = [
        ("rg_slice", "leyline_marain_v1"),
        ("rg_slice", "leyline_body_fts_marain"),
        ("leyline_marain_v1", "leyline_body_fts_marain"),
    ]
    for a1, a2 in pairs:
        if a1 in results_by_arm and a2 in results_by_arm:
            mcnemar[f"{a2}_vs_{a1}_exact"] = mcnemar_exact(
                [e.exact_hit for e in results_by_arm[a1]],
                [e.exact_hit for e in results_by_arm[a2]],
            )
            mcnemar[f"{a2}_vs_{a1}_file"] = mcnemar_exact(
                [e.file_hit for e in results_by_arm[a1]],
                [e.file_hit for e in results_by_arm[a2]],
            )

    payload = {
        "summary": {
            "experiment": "exp12_external_rust",
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "model": client.model,
            "mode": "mock" if args.mock else "live",
            "n_cases": len(cases),
            "n_hunks": sum(c["hunk_count"] for c in cases),
            "crates": sorted({c["repo"] for c in cases}),
            "max_tool_calls": MAX_TOOL_CALLS,
            "redact_target_symbol": redact,
            "leyline_v1_bin": str(args.leyline_v1_bin),
            "leyline_v3_bin": str(args.leyline_v3_bin),
            "wall_clock_sec_total": wall_total,
            "compression": compression,
            "arms": arm_summaries,
            "mcnemar": mcnemar,
        },
        "cases": [
            {
                "id": c["id"],
                "repo": c["repo"],
                "target": c["target"],
                "fix_commit": c["fix_commit"],
                "category": c["category"],
                "tags": c["tags"],
                "hunk_count": c["hunk_count"],
                "gt_files": c["gt_files"],
                "gt_by_file": c["gt_by_file"],
                "redacted_summary": redact_case(c, redact=redact),
            }
            for c in cases
        ],
        "episodes": {
            arm: [ep.__dict__ for ep in eps] for arm, eps in results_by_arm.items()
        },
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\n[exp12] Saved results to {args.output} (total wall={wall_total}s)", flush=True)

    print("\n=== SUMMARY (22 External Rust Bugs across 6 Unseen Crates) ===")
    for arm, s in arm_summaries.items():
        lo_e, hi_e = s["exact_wilson_95"]
        lo_f, hi_f = s["file_wilson_95"]
        print(
            f"  {arm:24s}: exact={s['exact_hits']:2d}/{s['n']} ({s['exact_acc']*100:5.1f}%, CI [{lo_e*100:4.1f}%, {hi_e*100:4.1f}%]) "
            f"| file={s['file_hits']:2d}/{s['n']} ({s['file_acc']*100:5.1f}%, CI [{lo_f*100:4.1f}%, {hi_f*100:4.1f}%]) "
            f"| nf_calls={s['not_found_calls']} ({s['not_found_call_rate']*100:4.1f}%) "
            f"| tok={s['total_visible_tokens']:,} (obs={s['tool_obs_est_tokens_total']:,}) "
            f"| calls={s['tool_calls']['mean']:.2f} | wall={s['wall_clock_sec_total']:.1f}s"
        )
    print("\n=== McNEMAR (Exact & File) ===")
    for k, v in mcnemar.items():
        print(f"  {k:48s}: n01={v['n01_b_only']} n10={v['n10_a_only']} delta={v['delta']:+.3f} p={v['p_value']:.4g}")


if __name__ == "__main__":
    main()
