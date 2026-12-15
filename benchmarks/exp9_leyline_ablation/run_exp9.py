#!/usr/bin/env python3
"""Exp 9: Leyline + Marain 3-Arm Bug Localization Ablation.

Compares three tool interfaces on the 50 blind holdout bugs in
benchmarks/exp5_organism/assay-bugs.jsonl (summonr@c8598682 & scry@cbebb31b):
  - Arm A (rg_slice):       rg_search + 100-line read_slice
  - Arm B (leyline_json):   leyline (find, deps, read) in JSON format
  - Arm C (leyline_marain): leyline (find, deps, read) in Marain compact format

Fixes rep_0's 0-adoption confound by giving Arms B & C an explicit Leyline-first
tool interface with no raw Bash bias.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import re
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

DATASET_PATH = BENCH_ROOT / "exp5_organism" / "assay-bugs.jsonl"
LEYLINE_BIN = Path.home() / "Work/leyline/target/release/leyline"
LEYLINE_V3_BIN = Path.home() / "orca/workspaces/leyline/leyline-body-fts/target/release/leyline"
DEFAULT_BASELINE_JSON = BENCH_ROOT / "results" / "exp9_leyline_ablation_qwen14b.json"
SOURCE_REPOS = {
    "summonr": (Path.home() / "Work/summonr", "c85986822215d5802b5fd93d9ff9ca453e863078"),
    "scry": (Path.home() / "Work/scry", "cbebb31b7159ea80aef874847eb346f1698307db"),
}
CACHE_ROOT = Path.home() / ".cache" / "exp9_repos"

MAX_TOOL_CALLS = 5
MAX_OBS_CHARS = 5500
SLICE_LINES = 100
_LEYLINE_LOCK = threading.Lock()
_CKPT_LOCK = threading.Lock()

# Pre-registered grading equivalences for bugs where the ground-truth symbol
# is a missing trait override (BUG-052) or a newly extracted helper (BUG-096).
EXTRA_ACCEPTED_TARGETS: dict[str, set[tuple[str, str]]] = {
    "BUG-052": {
        ("crates/summonr-backend/src/io.rs", "Recording::simulates"),
        ("crates/summonr-backend/src/io.rs", "Recording"),
        ("crates/summonr-backend/src/io.rs", "Io::simulates"),
    },
    "BUG-096": {
        ("crates/summonr-backend/src/backend.rs", "ollama_endpoint"),
        ("crates/summonr-backend/src/backend.rs", "HttpProto::chat_url"),
        ("crates/summonr-backend/src/backend.rs", "ollama_show_info"),
        ("crates/summonr-backend/src/backend.rs", "unload"),
        ("crates/summonr-backend/src/backend.rs", "FingerprintCache::get"),
        ("crates/summonr-backend/src/backend.rs", "served_models"),
    },
}


def ensure_clean_repos_and_indexes(
    leyline_v3_bin: Path | None = None,
    need_v3: bool = False,
) -> dict[str, tuple[Path, Path, Path | None]]:
    """Export exact commits to $HOME/.cache/exp9_repos and ensure Leyline SQLite indexes.

    CRITICAL: v3 body-FTS binary migrates SQLite to schema v3 and v0.1 refuses v3 DBs,
    so v3 uses its own separate `{name}_v3.sqlite` database path.
    """
    CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    out: dict[str, tuple[Path, Path, Path | None]] = {}
    for name, (src_repo, commit) in SOURCE_REPOS.items():
        dst = CACHE_ROOT / name
        db = CACHE_ROOT / f"{name}.sqlite"
        db_v3 = CACHE_ROOT / f"{name}_v3.sqlite"
        marker = CACHE_ROOT / f".{name}_{commit[:12]}.ok"
        if not marker.exists() or not dst.is_dir():
            if dst.exists():
                subprocess.run(["rm", "-rf", str(dst)], check=True)
            dst.mkdir(parents=True, exist_ok=True)
            arch = subprocess.Popen(
                ["git", "-C", str(src_repo), "archive", commit],
                stdout=subprocess.PIPE,
            )
            subprocess.run(["tar", "-x", "-C", str(dst)], stdin=arch.stdout, check=True)
            assert arch.wait() == 0
            if db.exists():
                db.unlink()
            if db_v3.exists():
                db_v3.unlink()
            subprocess.run(
                [str(LEYLINE_BIN), "--root", str(dst), "--db", str(db), "index"],
                check=True,
                capture_output=True,
                text=True,
            )
            marker.write_text(commit + "\n", encoding="utf-8")
        elif not db.exists():
            subprocess.run(
                [str(LEYLINE_BIN), "--root", str(dst), "--db", str(db), "index"],
                check=True,
                capture_output=True,
                text=True,
            )
        if need_v3:
            if leyline_v3_bin is None or not leyline_v3_bin.is_file():
                raise FileNotFoundError(f"Leyline v3 binary not found: {leyline_v3_bin}")
            marker_v3 = CACHE_ROOT / f".{name}_{commit[:12]}_v3.ok"
            if not marker_v3.exists() or not db_v3.exists():
                if db_v3.exists():
                    db_v3.unlink()
                subprocess.run(
                    [str(leyline_v3_bin), "--root", str(dst), "--db", str(db_v3), "index"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                marker_v3.write_text(f"{commit}\n{leyline_v3_bin}\n", encoding="utf-8")
        out[name] = (dst, db, db_v3 if need_v3 else None)
    return out


def load_holdout_bugs(limit: int | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with DATASET_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r.get("split") == "holdout":
                rows.append(r)
    if limit is not None:
        return rows[:limit]
    return rows


def redact_bug(bug: dict[str, Any], redact: bool = True) -> tuple[str, str]:
    """Deterministically mask target symbol name and strip test name prefix."""
    title = bug["title"]
    repro = bug.get("repro_summary", "")
    m = re.search(r"(FAILED|PANICKED)(?:\s+at\s+[^:]+)?:\s*(.*)", repro)
    failure = m.group(2).strip() if m else repro
    if not redact:
        return title, failure

    sym = bug["symbol"]
    stem = bug["file"].rsplit("/", 1)[-1].removesuffix(".rs")
    parts: list[str] = []
    for s in sym.split("/"):
        parts.append(f"{stem}::{s}")
        parts.append(s)
        if "::" in s:
            short = s.split("::")[-1]
            if len(short) >= 4 and short not in ("new", "main", "render", "value", "schema"):
                parts.append(short)
    parts = sorted(set(parts), key=len, reverse=True)
    red_title = title
    red_fail = failure
    for p in parts:
        if len(p) >= 4 and p not in ("main", "value", "schema", "render"):
            pat = rf"\b{re.escape(p)}\b"
            red_title = re.sub(pat, "<target>", red_title)
            red_fail = re.sub(pat, "<target>", red_fail)
    return red_title, red_fail


def normalize_file(path: str) -> str:
    p = path.strip().strip("`\"'")
    if ":" in p and not p.endswith(".rs") and not p.endswith(".py"):
        # Handle accidental file:symbol passed as file
        p = p.split(":", 1)[0]
    p = p.lstrip("./").lstrip("/")
    return p


def normalize_symbol(sym: str, file_hint: str = "") -> tuple[str, str]:
    """Normalize symbol string; also return updated file if 'file:symbol' was passed."""
    s = sym.strip().strip("`\"'")
    f_out = file_hint
    if ":" in s and not s.startswith("::"):
        # Distinguish 'path/to/file.rs:Type::method' from 'Type::method'
        idx = s.find(":")
        if idx > 0 and (idx + 1 >= len(s) or s[idx + 1] != ":"):
            maybe_file, rest = s[:idx], s[idx + 1 :]
            if maybe_file.endswith((".rs", ".py")):
                if not f_out:
                    f_out = normalize_file(maybe_file)
                s = rest.strip()
    # Normalize Rust trait-impl Leyline syntax: 'Type as Trait<...>::method' -> 'Type::method'
    s = re.sub(r"\s+as\s+[^:]+::", "::", s)
    # Strip leading 'fn ' or trailing '()'
    s = re.sub(r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+", "", s)
    s = re.sub(r"\([^)]*\)$", "", s).strip()
    return f_out, s


def grade_submission(bug: dict[str, Any], pred_file: str, pred_symbol: str) -> dict[str, bool]:
    nf = normalize_file(pred_file)
    nf, ns = normalize_symbol(pred_symbol, nf)

    gt_file = normalize_file(bug["file"])
    gt_syms = [normalize_symbol(s)[1] for s in bug["symbol"].split("/")]
    accepted: set[tuple[str, str]] = {(gt_file, s) for s in gt_syms}
    if bug["id"] in EXTRA_ACCEPTED_TARGETS:
        accepted |= EXTRA_ACCEPTED_TARGETS[bug["id"]]

    file_hit = nf == gt_file
    exact_hit = (nf, ns) in accepted
    # Secondary diagnostic: short symbol name match (ignoring Type:: prefix) in exact file
    short_pred = ns.split("::")[-1] if ns else ""
    short_accepted = {s.split("::")[-1] for (f, s) in accepted if f == gt_file}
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
        "-g",
        "*.py",
        "--",
        pattern,
        str(target),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode == 1:
        return f"NO_MATCHES for pattern={pattern!r}"
    if r.returncode != 0:
        # Retry with -F (fixed string) if regex syntax error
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
    leyline_bin: Path = LEYLINE_BIN,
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
# System Prompts
# ---------------------------------------------------------------------------

SYSTEM_ARM_A = """You are a precise Rust bug localization agent.
Your goal: identify the exact repository file path and enclosing symbol (`file` and `symbol`) containing the bug described in the report.
You have at most 5 exploration tool calls before you MUST call `submit`.

Available tools (respond with EXACTLY ONE JSON object and no extra text):
1. {"tool": "rg_search", "pattern": "<regex_or_text>", "path": "<optional_subdir_or_file>"}
   Search .rs/.py files with ripgrep (returns up to 40 matching file:line:text hits).
2. {"tool": "read_slice", "file": "<repo_relative_path>", "start_line": 1}
   Read a 100-line numbered slice starting at start_line.
3. {"tool": "submit", "file": "<repo_relative_path>", "symbol": "<symbol_name>"}
   Submit your final localization. For methods inside `impl Type`, use `Type::method` (e.g. `ScryView::new`). For free functions, use `fn_name`.

Rules:
- Output ONLY a single valid JSON object per turn.
- Verify the enclosing function/method name before submitting.
- Do not repeat identical tool calls."""


def make_leyline_system_prompt(fmt_label: str, body_fts: bool = False) -> str:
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
    return f"""You are a precise Rust bug localization agent using the Leyline code-graph index ({fmt_label} output format).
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
   Submit your final localization. For methods inside `impl Type`, use `Type::method` (e.g. `ScryView::new`). For free functions, use `fn_name`.

Rules:
- Output ONLY a single valid JSON object per turn.
- {start_rule}
- Do not repeat identical tool calls."""


SYSTEM_ARM_D = """You are a precise Rust bug localization agent with ripgrep text search and the Leyline code-graph index (Marain compact output format).
Your goal: identify the exact repository file path and enclosing symbol (`file` and `symbol`) containing the bug described in the report.
You have at most 5 exploration tool calls before you MUST call `submit`.

Available tools (respond with EXACTLY ONE JSON object and no extra text):
1. {"tool": "rg_search", "pattern": "<regex_or_text>", "path": "<optional_subdir_or_file>"}
   Search .rs/.py files with ripgrep (returns up to 40 matching file:line:text hits; best for literal error messages, strings, or body expressions).
2. {"tool": "leyline_find", "query": "<terms>", "detail": "fold|preview|full", "limit": 8}
   Search indexed symbols by symbol name, type, file path, signature, or docstring.
   Returns canonical `symbol_id`s in the form `path/to/file.rs:symbol`.
3. {"tool": "leyline_deps", "symbol_id": "<path:symbol>", "direction": "in|out|both", "edge_kinds": "CALLS,USES_TYPE"}
   Inspect 1-hop incoming callers (`in`), outgoing callees (`out`), or both (`both`) for a `symbol_id`.
4. {"tool": "leyline_read", "symbol_id": "<path:symbol>", "include_imports": false}
   Read the exact source code of a single symbol by its `symbol_id`.
5. {"tool": "submit", "file": "<repo_relative_path>", "symbol": "<symbol_name>"}
   Submit your final localization. For methods inside `impl Type`, use `Type::method` (e.g. `ScryView::new`). For free functions, use `fn_name`.

Rules:
- Output ONLY a single valid JSON object per turn.
- Use `rg_search` for literal strings/body text and `leyline_find` / `leyline_deps` / `leyline_read` to inspect exact symbols and callers/callees.
- Verify the enclosing function/method name before submitting.
- Do not repeat identical tool calls."""


# ---------------------------------------------------------------------------
# Episode runner
# ---------------------------------------------------------------------------


@dataclass
class EpisodeResult:
    bug_id: str
    repo: str
    arm: str
    gt_file: str
    gt_symbol: str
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
    bug: dict[str, Any],
    repo_root: Path,
    db_path: Path,
    leyline_bin: Path = LEYLINE_BIN,
    redact: bool = True,
) -> EpisodeResult:
    t0 = time.perf_counter()
    red_title, red_fail = redact_bug(bug, redact=redact)

    if arm == "rg_slice":
        sys_prompt = SYSTEM_ARM_A
        allowed_explore = {"rg_search", "read_slice"}
    elif arm == "leyline_json":
        sys_prompt = make_leyline_system_prompt("JSON", body_fts=False)
        allowed_explore = {"leyline_find", "leyline_deps", "leyline_read"}
    elif arm == "leyline_marain":
        sys_prompt = make_leyline_system_prompt("Marain compact", body_fts=False)
        allowed_explore = {"leyline_find", "leyline_deps", "leyline_read"}
    elif arm == "hybrid_rg_marain":
        sys_prompt = SYSTEM_ARM_D
        allowed_explore = {"rg_search", "leyline_find", "leyline_deps", "leyline_read"}
    elif arm == "leyline_body_fts_marain":
        sys_prompt = make_leyline_system_prompt("Marain compact", body_fts=True)
        allowed_explore = {"leyline_find", "leyline_deps", "leyline_read"}
    else:
        raise ValueError(f"Unknown arm: {arm}")

    user_prompt = (
        f"Repository: `{bug['repo']}`\n"
        f"Bug ID: {bug['id']} (class: {bug.get('bug_class', 'unknown')})\n"
        f"Symptom: {red_title}\n"
        f"Observed test failure: {red_fail}\n\n"
        f"Localize the exact buggy `file` and `symbol` within {MAX_TOOL_CALLS} tool calls."
    )

    messages: list[dict[str, str]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]

    task_id = f"exp9-{arm}-{bug['id']}"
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

    max_turns = MAX_TOOL_CALLS + 2  # up to 5 tool calls + submit + 1 grace turn for format error

    while turns < max_turns:
        turns += 1
        # Keep conversation safely within model context window
        while sum(len(m["content"]) for m in messages) > 22000 and len(messages) > 4:
            # Trim the oldest tool observation (index 3)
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

        # Execute exploration tool
        tool_calls += 1
        if tool == "rg_search":
            obs = run_rg_search(repo_root, action.get("pattern", ""), action.get("path", ""))
        elif tool == "read_slice":
            obs = run_read_slice(repo_root, action.get("file", ""), action.get("start_line", 1))
        elif tool == "leyline_find":
            fmt = "json" if arm == "leyline_json" else "marain"
            obs = run_leyline_cmd(repo_root, db_path, task_id, fmt, "find", action, leyline_bin=leyline_bin)
        elif tool == "leyline_deps":
            fmt = "json" if arm == "leyline_json" else "marain"
            obs = run_leyline_cmd(repo_root, db_path, task_id, fmt, "deps", action, leyline_bin=leyline_bin)
        elif tool == "leyline_read":
            fmt = "json" if arm == "leyline_json" else "marain"
            obs = run_leyline_cmd(repo_root, db_path, task_id, fmt, "read", action, leyline_bin=leyline_bin)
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
    grades = grade_submission(bug, pred_file, pred_symbol)
    return EpisodeResult(
        bug_id=bug["id"],
        repo=bug["repo"],
        arm=arm,
        gt_file=bug["file"],
        gt_symbol=bug["symbol"],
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
# Deterministic offline mock model (exercises real rg & leyline tools!)
# ---------------------------------------------------------------------------


def make_mock_fn() -> Any:
    def mock_fn(messages: list[dict[str, str]], _schema: dict[str, Any] | None) -> str:
        sys_msg = messages[0]["content"]
        user_msg = messages[1]["content"]
        turn_idx = sum(1 for m in messages if m["role"] == "assistant")
        is_rg = "rg_search" in sys_msg
        is_leyline = "leyline_find" in sys_msg

        # Extract a plausible query keyword from the symptom
        tokens = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{5,}\b", user_msg)
        stop = {"Repository", "Symptom", "Observed", "failure", "Localize", "within", "target", "method", "function", "summonr", "without", "instead", "returns", "ignores", "rejects", "silently", "accepts"}
        cands = [t for t in tokens if t not in stop]
        q = cands[0] if cands else "parse"

        if is_rg and is_leyline:
            # Arm D (hybrid_rg_marain): exercise rg_search + leyline_find + leyline_read
            if turn_idx == 0:
                return json.dumps({"tool": "rg_search", "pattern": q})
            if turn_idx == 1:
                return json.dumps({"tool": "leyline_find", "query": q, "detail": "preview", "limit": 5})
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
            return json.dumps({"tool": "submit", "file": "unknown.rs", "symbol": "unknown"})
        elif is_rg:
            if turn_idx == 0:
                return json.dumps({"tool": "rg_search", "pattern": q})
            if turn_idx == 1:
                last = messages[-1]["content"]
                m = re.search(r"^([^\s:]+\.rs):(\d+):", last, re.MULTILINE)
                if m:
                    return json.dumps({"tool": "read_slice", "file": m.group(1), "start_line": max(1, int(m.group(2)) - 5)})
                return json.dumps({"tool": "submit", "file": "unknown.rs", "symbol": "unknown"})
            last = messages[-1]["content"]
            fm = re.search(r"^([^\s(]+\.rs)\s+\(lines", last)
            fnm = re.search(r"fn\s+([A-Za-z0-9_]+)\s*[<(]", last)
            return json.dumps({
                "tool": "submit",
                "file": fm.group(1) if fm else "unknown.rs",
                "symbol": fnm.group(1) if fnm else "unknown",
            })
        else:
            if turn_idx == 0:
                return json.dumps({"tool": "leyline_find", "query": q, "detail": "preview", "limit": 5})
            if turn_idx == 1:
                last = messages[-1]["content"]
                # Extract first symbol_id from either JSON or Marain
                m_json = re.search(r'"symbol_id"\s*:\s*"([^"]+)"', last)
                m_marain = re.search(r"^([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", last, re.MULTILINE)
                sid = m_json.group(1) if m_json else (m_marain.group(1) if m_marain else "")
                if sid:
                    return json.dumps({"tool": "leyline_deps", "symbol_id": sid, "direction": "both"})
                return json.dumps({"tool": "submit", "file": "unknown.rs", "symbol": "unknown"})
            if turn_idx == 2:
                last = messages[-1]["content"]
                m_json = re.search(r'"symbol_id"\s*:\s*"([^"]+)"', last)
                m_marain = re.search(r"([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", last)
                sid = m_json.group(1) if m_json else (m_marain.group(1) if m_marain else "")
                if sid:
                    return json.dumps({"tool": "leyline_read", "symbol_id": sid})
            # Extract symbol_id from conversation history
            for m in reversed(messages):
                if m["role"] == "user":
                    mj = re.search(r'"symbol_id"\s*:\s*"([^"]+)"', m["content"])
                    mm = re.search(r"([a-zA-Z0-9_./-]+\.rs:[^\s\[]+)", m["content"])
                    sid = mj.group(1) if mj else (mm.group(1) if mm else "")
                    if sid and ":" in sid:
                        f, s = sid.split(":", 1)
                        return json.dumps({"tool": "submit", "file": f, "symbol": s})
            return json.dumps({"tool": "submit", "file": "unknown.rs", "symbol": "unknown"})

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
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Exp 9: Leyline + Marain Localization Ablation (Arms A-E)")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--model", default="qwen2.5-14b")
    ap.add_argument("--mock", action="store_true", help="Run offline deterministic smoke test")
    ap.add_argument("--limit", type=int, default=None, help="Limit number of holdout bugs (for smoke tests)")
    ap.add_argument("--no-redact", action="store_true", help="Do not redact target symbol names from bug titles")
    ap.add_argument("--arms", default="rg_slice,leyline_json,leyline_marain")
    ap.add_argument("--workers", type=int, default=1, help="Concurrent episode workers (vLLM continuous batching)")
    ap.add_argument("--checkpoint", type=Path, default=None, help="JSONL checkpoint file for resume")
    ap.add_argument("--leyline-v3-bin", type=Path, default=LEYLINE_V3_BIN, help="Leyline v3 body-FTS binary for Arm E")
    ap.add_argument(
        "--baseline-json",
        type=str,
        default=None,
        help=f"Baseline JSON with Arms A/B/C for paired McNemar (default: {DEFAULT_BASELINE_JSON} in live mode; 'none' to disable)",
    )
    ap.add_argument("--gpu-owner", default="", help="Optional X-Gpu-Owner header for gpu-broker")
    ap.add_argument("--output", "--out", dest="output", type=Path, required=True)
    args = ap.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    need_v3 = "leyline_body_fts_marain" in arms
    repos = ensure_clean_repos_and_indexes(leyline_v3_bin=args.leyline_v3_bin, need_v3=need_v3)
    bugs = load_holdout_bugs(limit=args.limit)
    redact = not args.no_redact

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

    # Load existing checkpointed episodes if present
    cached: dict[tuple[str, str], EpisodeResult] = {}
    if args.checkpoint and args.checkpoint.exists():
        with args.checkpoint.open("r", encoding="utf-8") as cf:
            for ln in cf:
                ln = ln.strip()
                if not ln:
                    continue
                d = json.loads(ln)
                ep = EpisodeResult(**d)
                cached[(ep.bug_id, ep.arm)] = ep
        print(f"[exp9] Loaded {len(cached)} cached episodes from {args.checkpoint}", flush=True)

    print(
        f"[exp9] Starting {'MOCK' if args.mock else 'LIVE'} run: "
        f"model={client.model} n_bugs={len(bugs)} arms={arms} workers={args.workers} redact={redact}",
        flush=True,
    )

    t_all = time.perf_counter()
    if args.checkpoint:
        args.checkpoint.parent.mkdir(parents=True, exist_ok=True)

    def _run_one(bug: dict[str, Any], arm: str) -> tuple[EpisodeResult, bool]:
        key = (bug["id"], arm)
        if key in cached:
            return cached[key], True
        repo_root, db_v1, db_v3 = repos[bug["repo"]]
        if arm == "leyline_body_fts_marain":
            assert db_v3 is not None
            ep = run_episode(client, arm, bug, repo_root, db_v3, leyline_bin=args.leyline_v3_bin, redact=redact)
        else:
            ep = run_episode(client, arm, bug, repo_root, db_v1, leyline_bin=LEYLINE_BIN, redact=redact)
        if args.checkpoint:
            with _CKPT_LOCK:
                with args.checkpoint.open("a", encoding="utf-8") as cf:
                    cf.write(json.dumps(ep.__dict__) + "\n")
        return ep, False

    ep_map: dict[tuple[str, str], EpisodeResult] = {}
    if args.workers <= 1:
        for i, bug in enumerate(bugs, 1):
            line_parts = [f"[{i:02d}/{len(bugs):02d}] {bug['id']} ({bug['repo']})"]
            for arm in arms:
                ep, was_cached = _run_one(bug, arm)
                ep_map[(bug["id"], arm)] = ep
                mark = "OK" if ep.exact_hit else ("FILE" if ep.file_hit else "MISS")
                tag = "(cached)" if was_cached else ""
                line_parts.append(f"{arm}={mark}({ep.tool_calls}c,{ep.total_tokens}t,{ep.wall_clock_sec:.1f}s){tag}")
            print(" | ".join(line_parts), flush=True)
    else:
        tasks = [(bug, arm) for bug in bugs for arm in arms]
        done_by_bug: dict[str, dict[str, tuple[EpisodeResult, bool]]] = {b["id"]: {} for b in bugs}
        completed_bugs = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(_run_one, bug, arm): (bug, arm) for bug, arm in tasks}
            for fut in concurrent.futures.as_completed(futs):
                bug, arm = futs[fut]
                ep, was_cached = fut.result()
                ep_map[(bug["id"], arm)] = ep
                done_by_bug[bug["id"]][arm] = (ep, was_cached)
                if len(done_by_bug[bug["id"]]) == len(arms):
                    completed_bugs += 1
                    line_parts = [f"[{completed_bugs:02d}/{len(bugs):02d}] {bug['id']} ({bug['repo']})"]
                    for a in arms:
                        e_a, c_a = done_by_bug[bug["id"]][a]
                        mark = "OK" if e_a.exact_hit else ("FILE" if e_a.file_hit else "MISS")
                        tag = "(cached)" if c_a else ""
                        line_parts.append(f"{a}={mark}({e_a.tool_calls}c,{e_a.total_tokens}t,{e_a.wall_clock_sec:.1f}s){tag}")
                    print(" | ".join(line_parts), flush=True)

    results_by_arm: dict[str, list[EpisodeResult]] = {
        a: [ep_map[(b["id"], a)] for b in bugs] for a in arms
    }

    wall_total = round(time.perf_counter() - t_all, 2)

    arm_summaries = {a: summarize_arm(results_by_arm[a]) for a in arms}

    # Load baseline arms (e.g. A/B/C) for exact paired McNemar comparison if available
    baseline_path: Path | None = None
    if args.baseline_json is not None:
        if args.baseline_json.lower() != "none":
            baseline_path = Path(args.baseline_json)
    elif not args.mock and DEFAULT_BASELINE_JSON.is_file():
        baseline_path = DEFAULT_BASELINE_JSON

    combined_by_arm: dict[str, dict[str, EpisodeResult]] = {
        a: {e.bug_id: e for e in eps} for a, eps in results_by_arm.items()
    }
    baseline_arms_loaded: list[str] = []
    if baseline_path and baseline_path.is_file():
        bdata = json.loads(baseline_path.read_text(encoding="utf-8"))
        for b_arm, b_eps in (bdata.get("episodes") or {}).items():
            if b_arm not in combined_by_arm:
                combined_by_arm[b_arm] = {d["bug_id"]: EpisodeResult(**d) for d in b_eps}
                baseline_arms_loaded.append(b_arm)

    bug_ids = [b["id"] for b in bugs]
    mcnemar: dict[str, Any] = {}
    pairs = [
        ("rg_slice", "leyline_json"),
        ("rg_slice", "leyline_marain"),
        ("leyline_json", "leyline_marain"),
        ("rg_slice", "hybrid_rg_marain"),
        ("leyline_marain", "hybrid_rg_marain"),
        ("rg_slice", "leyline_body_fts_marain"),
        ("leyline_marain", "leyline_body_fts_marain"),
        ("hybrid_rg_marain", "leyline_body_fts_marain"),
    ]
    for a1, a2 in pairs:
        if a1 in combined_by_arm and a2 in combined_by_arm:
            if all(bid in combined_by_arm[a1] and bid in combined_by_arm[a2] for bid in bug_ids):
                mcnemar[f"{a2}_vs_{a1}_exact"] = mcnemar_exact(
                    [combined_by_arm[a1][bid].exact_hit for bid in bug_ids],
                    [combined_by_arm[a2][bid].exact_hit for bid in bug_ids],
                )
                mcnemar[f"{a2}_vs_{a1}_file"] = mcnemar_exact(
                    [combined_by_arm[a1][bid].file_hit for bid in bug_ids],
                    [combined_by_arm[a2][bid].file_hit for bid in bug_ids],
                )

    payload = {
        "summary": {
            "experiment": "exp9_leyline_ablation",
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "model": client.model,
            "mode": "mock" if args.mock else "live",
            "n_bugs": len(bugs),
            "max_tool_calls": MAX_TOOL_CALLS,
            "redact_target_symbol": redact,
            "repos": {k: v[1] for k, v in SOURCE_REPOS.items()},
            "leyline_bin": str(LEYLINE_BIN),
            "leyline_v3_bin": str(args.leyline_v3_bin) if need_v3 else None,
            "baseline_json": str(baseline_path) if baseline_arms_loaded else None,
            "baseline_arms_loaded": baseline_arms_loaded,
            "wall_clock_sec_total": wall_total,
            "arms": arm_summaries,
            "mcnemar": mcnemar,
        },
        "episodes": {
            arm: [ep.__dict__ for ep in eps] for arm, eps in results_by_arm.items()
        },
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\n[exp9] Saved results to {args.output} (total wall={wall_total}s)", flush=True)

    print("\n=== SUMMARY ===")
    for arm, s in arm_summaries.items():
        lo, hi = s["exact_wilson_95"]
        print(
            f"  {arm:15s}: exact={s['exact_hits']}/{s['n']} ({s['exact_acc']*100:.1f}%, CI [{lo*100:.1f}%, {hi*100:.1f}%]) "
            f"| file={s['file_hits']}/{s['n']} ({s['file_acc']*100:.1f}%) "
            f"| adopted={s['tool_adopted']}/{s['n']} "
            f"| tok={s['total_visible_tokens']:,} (obs_est={s['tool_obs_est_tokens_total']:,}) "
            f"| turns={s['turns']['mean']:.2f} | calls={s['tool_calls']['mean']:.2f} "
            f"| wall={s['wall_clock_sec_total']:.1f}s (mean {s['wall_clock_sec']['mean']:.2f}s)"
        )
    print("\n=== McNEMAR (exact) ===")
    for k, v in mcnemar.items():
        if k.endswith("_exact"):
            print(f"  {k}: n01={v['n01_b_only']} n10={v['n10_a_only']} delta={v['delta']:+.3f} p={v['p_value']:.4g}")


if __name__ == "__main__":
    main()
