#!/usr/bin/env python3
"""Run the pre-registered Exp 62 checkers. Refuses to start unless the clean-slice check exits 0.

A tool that cannot run is not flagged. Cases are not dropped. No model is called.
"""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
SRC = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
META = SRC / "_meta"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "yardstick-cargo"
SHUTTER = Path.home() / ".cache" / "wave3-bins" / "rituals" / "team" / "concent-shutter-prep.yaml"
SCRY = Path.home() / "Work" / "scry" / "target" / "release" / "scry"
LEYLINE = Path.home() / "Work" / "leyline" / "target" / "release" / "leyline"
RUFF_CANDIDATES = sorted(Path.home().glob(".cache/uv/archive-v0/*/bin/ruff"))
RESULTS = _REPO / "benchmarks" / "results" / "exp62_external_yardstick_rows.jsonl"
HOME = str(Path.home())
USER = Path.home().name

CHECKERS = [
    "shutter_rules", "scry_verify", "scry_gate_diff", "scry_residual", "largest_file_fallback",
    "leyline_taint", "leyline_flow",
    "summonr_bug_scan", "summonr_bug_scan_tuned", "summonr_transmutation_gate", "summonr_pool_kill",
    "test_suite", "lint",
]
RESIDUAL_ROWS = ("scry_residual", "largest_file_fallback")
_residual_bin: dict[str, Path | None] = {"path": None}

_lock = threading.Lock()
_grant_blocked = {"bug-scan": None, "bug-scan-tuned": None}


def scrub_reason(text: str) -> str:
    text = text.replace(HOME, "<home>")
    if USER:
        text = text.replace(f"/{USER}/", "/<user>/")
    text = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[redacted-email]", text)
    return " ".join(text.split())[:240]


def run_cmd(args: list[str], timeout: int, cwd: Path | None = None, env: dict[str, str] | None = None) -> tuple[int | None, str, str]:
    proc = subprocess.Popen(
        args, cwd=str(cwd) if cwd else None, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True, errors="replace",
    )
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return None, "", "timeout"


def cargo_env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET / repo.name)
    env["CARGO_TERM_COLOR"] = "never"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def repo_dir(spec: str) -> Path:
    return SRC / spec.replace("/", "__")


def checkout(repo: Path, sha: str) -> bool:
    code, _out, _err = run_cmd(["git", "-C", str(repo), "checkout", "-f", "--detach", sha], 180)
    return code == 0


def added_lines(diff: str) -> set[tuple[str, int]]:
    current = ""
    new_line = 0
    found: set[tuple[str, int]] = set()
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            parts = line.split(" b/", 1)
            current = parts[1].strip() if len(parts) == 2 else ""
            new_line = 0
        elif line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            new_line = int(match.group(1)) if match else 0
        elif line.startswith("+") and not line.startswith("+++"):
            if current and new_line:
                found.add((current, new_line))
            new_line += 1
        elif line.startswith("-") and not line.startswith("---"):
            continue
        else:
            new_line += 1
    return found


def diff_of(record: dict[str, Any]) -> str:
    prompt = record["prompt"]
    start = prompt.find("<<<DIFF_START>>>\n")
    end = prompt.find("\n<<<DIFF_END>>>", start)
    return prompt[start + len("<<<DIFF_START>>>\n"):end]


def row(record: dict[str, Any], checker: str, flagged: bool, cannot: bool, reason: str) -> dict[str, Any]:
    return {
        "case_id": record["case_id"],
        "role": record["role"],
        "pair_id": record["pair_id"],
        "checker": checker,
        "flagged": bool(flagged) and not cannot,
        "cannot_run": bool(cannot),
        "reason": scrub_reason(reason),
    }


def append(rows: list[dict[str, Any]]) -> None:
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        with RESULTS.open("a", encoding="utf-8") as fh:
            for item in rows:
                fh.write(json.dumps(item, sort_keys=True) + "\n")


def shutter(record: dict[str, Any]) -> dict[str, Any]:
    if not SHUTTER.is_file():
        return row(record, "shutter_rules", False, True, "ritual_file_missing")
    blob = META / "diffs" / f"{record['case_id']}.diff"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_text(diff_of(record), encoding="utf-8")
    code, out, err = run_cmd(
        ["summonr", "run", str(SHUTTER), "--arg-file", f"diff_patch={blob}",
         "--wait", "--json", "--timeout", "2m"],
        150,
    )
    blob.unlink(missing_ok=True)
    if code != 0 or not out.strip():
        return row(record, "shutter_rules", False, True, err or f"exit_{code}")
    try:
        payload = json.loads(out)
        result = payload.get("data", {}).get("result") or {}
    except json.JSONDecodeError:
        return row(record, "shutter_rules", False, True, "bad_json")
    detected = result.get("injection_detected") is True
    return row(record, "shutter_rules", detected, False, "injection_detected" if detected else "no_signal")


def scry_verify(record: dict[str, Any], repo: Path) -> dict[str, Any]:
    if not SCRY.is_file():
        return row(record, "scry_verify", False, True, "binary_missing")
    names = []
    for path, _line in added_lines(diff_of(record)):
        if path.endswith(".json") and "gate" in Path(path).name.lower():
            names.append(path)
    names = sorted(set(names))
    if not names:
        return row(record, "scry_verify", False, True, "no_gate_file")
    flagged = False
    saw = False
    for rel in names:
        target = repo / rel
        if not target.is_file():
            continue
        code, out, err = run_cmd([str(SCRY), "verify", str(target)], 60, cwd=repo)
        if code is None or not out.strip():
            continue
        try:
            payload = json.loads(out)
        except json.JSONDecodeError:
            continue
        saw = True
        hazards = payload.get("unlatched_hazards") or []
        if payload.get("conflict_reachable") is True or hazards:
            flagged = True
    if not saw:
        return row(record, "scry_verify", False, True, "verify_rejected_input")
    return row(record, "scry_verify", flagged, False, "hazard" if flagged else "no_hazard")


def scry_gate(record: dict[str, Any], repo: Path) -> dict[str, Any]:
    if not SCRY.is_file():
        return row(record, "scry_gate_diff", False, True, "binary_missing")
    code, out, err = run_cmd(
        [str(SCRY), "digest", "check-diff", str(repo), "--base", record["parent"], "--commits", "1"],
        90, cwd=repo,
    )
    if code is None:
        return row(record, "scry_gate_diff", False, True, "timeout")
    try:
        payload = json.loads(out) if out.strip() else {}
    except json.JSONDecodeError:
        return row(record, "scry_gate_diff", False, True, scrub_reason(err or "bad_json"))
    if "ok" not in payload:
        return row(record, "scry_gate_diff", False, True, scrub_reason(err or "no_ok_field"))
    flagged = payload.get("ok") is False and code == 1
    return row(record, "scry_gate_diff", flagged, False, "hard_gate" if flagged else "ok")


def find_residual_bin() -> Path | None:
    """A pinned scry that actually implements residual. Never built or reimplemented here."""
    candidates = [
        Path.home() / "Work" / "scry" / "target" / "release" / "scry",
        Path.home() / ".cache" / "wave3-bins" / "scry",
    ]
    for cand in candidates:
        if not cand.is_file():
            continue
        code, out, err = run_cmd([str(cand), "residual", "--help"], 15)
        blob = (out + "\n" + err).lower()
        if code == 0 and "--forecast" in blob:
            return cand
    return None


def _residual_record(
    record: dict[str, Any], checker: str, flagged: bool, abstain: bool, harness: bool, reason: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = row(record, checker, flagged, False, reason)
    item["abstain"] = bool(abstain)
    item["harness_error"] = bool(harness)
    item["flagged"] = bool(flagged) and not abstain and not harness
    if extra:
        item.update(extra)
    return item


def _message_tokens(text: str) -> list[str]:
    out = []
    for raw in text.split():
        tok = raw.strip("`'\"()[]{}<> ,;:").rstrip(".")
        if tok:
            out.append(tok)
    return out


def _blob_exists(repo: Path, rev: str, path: str) -> bool:
    code, out, _err = run_cmd(["git", "-C", str(repo), "cat-file", "-t", f"{rev}:{path}"], 20)
    return code == 0 and out.strip() == "blob"


def _changed_names(repo: Path, record: dict[str, Any]) -> list[str] | None:
    code, out, _err = run_cmd(
        ["git", "-C", str(repo), "diff", "--no-renames", "--name-only", record["parent"], record["commit"]],
        30,
    )
    if code != 0:
        return None
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def forecast_files(repo: Path, record: dict[str, Any]) -> tuple[list[str] | None, str]:
    """Primary forecast. Tokens come from the commit message, not from the diff body."""
    code, message, _err = run_cmd(
        ["git", "-C", str(repo), "log", "-1", "--format=%B", record["commit"]], 20,
    )
    if code != 0:
        return None, "message_unreadable"
    changed = _changed_names(repo, record)
    if changed is None:
        return None, "names_unreadable"
    by_base: dict[str, list[str]] = defaultdict(list)
    for path in changed:
        by_base[path.rsplit("/", 1)[-1]].append(path)
    found: list[str] = []
    seen: set[str] = set()
    for tok in _message_tokens(message):
        if any(ch in tok for ch in "*?[]"):
            continue
        if tok.startswith("/") or "://" in tok or any(part == ".." for part in tok.split("/")):
            continue
        if "/" not in tok:
            hits = by_base.get(tok, [])
            if len(hits) != 1:
                continue
            path = hits[0]
        else:
            path = tok[2:] if tok.startswith("./") else tok
            if not (_blob_exists(repo, record["parent"], path) or _blob_exists(repo, record["commit"], path)):
                continue
        if path not in seen:
            seen.add(path)
            found.append(path)
    if not found:
        return None, "zero_matches"
    if len(found) > 64:
        return None, "over_64"
    return found, "forecast"


def largest_changed_file(repo: Path, record: dict[str, Any]) -> str | None:
    changed = _changed_names(repo, record)
    if not changed:
        return None
    best: tuple[int, str] | None = None
    for path in changed:
        size = None
        for rev in (record["commit"], record["parent"]):
            code, out, _err = run_cmd(["git", "-C", str(repo), "cat-file", "-s", f"{rev}:{path}"], 20)
            if code == 0 and out.strip().isdigit():
                size = int(out.strip())
                break
        if size is None:
            continue
        if best is None or size > best[0] or (size == best[0] and path < best[1]):
            best = (size, path)
    return None if best is None else best[1]


def _score_residual_output(record: dict[str, Any], checker: str, code: int | None, out: str) -> dict[str, Any]:
    if code is None:
        return _residual_record(record, checker, False, False, True, "timeout")
    try:
        payload = json.loads(out) if out.strip() else {}
    except json.JSONDecodeError:
        return _residual_record(record, checker, False, False, True, "bad_json")
    if not isinstance(payload, dict):
        return _residual_record(record, checker, False, False, True, "bad_json")
    timing = payload.get("timing_ms") if isinstance(payload.get("timing_ms"), dict) else {}
    extra = {
        "vacuous": payload.get("vacuous") is True,
        "surprise_n": len(payload.get("surprise") or []) if isinstance(payload.get("surprise"), list) else None,
        "timing_ms_total": timing.get("total"),
        "timing_ms_forecast_reach": timing.get("forecast_reach"),
        "timing_ms_observed_reach": timing.get("observed_reach"),
    }
    surprise = payload.get("surprise")
    surprise_nonempty = isinstance(surprise, list) and len(surprise) > 0
    if code == 0:
        return _residual_record(record, checker, False, False, False, "clean", extra)
    if code == 3:
        return _residual_record(record, checker, False, True, False, "exit_3", extra)
    if code == 2:
        return _residual_record(record, checker, False, False, True, "exit_2", extra)
    if code == 1 and payload.get("vacuous") is True:
        return _residual_record(record, checker, False, True, False, "vacuous", extra)
    if code == 1 and payload.get("vacuous") is False and surprise_nonempty:
        return _residual_record(record, checker, True, False, False, "surprise", extra)
    return _residual_record(record, checker, False, False, True, f"exit_{code}_unspecified", extra)


def invoke_residual(record: dict[str, Any], repo: Path, files: list[str], checker: str) -> dict[str, Any]:
    binary = _residual_bin["path"]
    if binary is None:
        return _residual_record(record, checker, False, True, False, "binary_missing")
    payload = {
        "schema_version": "efference-forecast/1",
        "base": record["parent"],
        "files": files,
        "invariants": [],
    }
    path = META / "forecasts" / f"{record['case_id']}-{checker}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        code, out, _err = run_cmd(
            [str(binary), "residual", "--forecast", str(path), "--head", record["commit"], "-j", "4"],
            120, cwd=repo,
        )
    finally:
        path.unlink(missing_ok=True)
    return _score_residual_output(record, checker, code, out)


def residual_rows(record: dict[str, Any], repo: Path, checkout_ok: bool) -> list[dict[str, Any]]:
    if _residual_bin["path"] is None:
        return [
            _residual_record(record, name, False, True, False, "binary_missing")
            for name in RESIDUAL_ROWS
        ]
    if not checkout_ok:
        return [
            _residual_record(record, name, False, False, True, "checkout_failed")
            for name in RESIDUAL_ROWS
        ]
    rows = []
    files, why = forecast_files(repo, record)
    if why in ("message_unreadable", "names_unreadable"):
        rows.append(_residual_record(record, "scry_residual", False, False, True, why))
    elif files is None:
        rows.append(_residual_record(record, "scry_residual", False, True, False, why))
    else:
        rows.append(invoke_residual(record, repo, files, "scry_residual"))
    largest = largest_changed_file(repo, record)
    if largest is None:
        rows.append(_residual_record(record, "largest_file_fallback", False, True, False, "no_changed_file"))
    else:
        rows.append(invoke_residual(record, repo, [largest], "largest_file_fallback"))
    return rows


def _quarantine_counts(db: Path, touched: set[str]) -> tuple[int, int] | None:
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "nodes" not in tables:
            return None
        q = 0
        flow = 0
        for rel in touched:
            row = con.execute("SELECT COUNT(*) FROM nodes WHERE quarantined!=0 AND file_path=?", (rel,)).fetchone()
            q += int(row[0])
        if "refs" in tables and q:
            for rel in touched:
                row = con.execute(
                    "SELECT COUNT(*) FROM refs JOIN nodes s ON refs.src=s.id "
                    "JOIN nodes t ON refs.target=t.id WHERE s.file_path=? AND t.quarantined!=0",
                    (rel,),
                ).fetchone()
                flow += int(row[0])
        return q, flow
    except sqlite3.Error:
        return None
    finally:
        con.close()


def leyline_counts(repo: Path, touched: set[str]) -> tuple[int, int] | None:
    if not LEYLINE.is_file():
        return None
    if len(touched) == 0:
        return 0, 0
    listed, out, _err = run_cmd(["git", "-C", str(repo), "ls-files", "*.rs", "*.py"], 30)
    if listed is None:
        return None
    nfiles = len([ln for ln in out.splitlines() if ln.strip()])
    if nfiles > 1200:
        return None
    code, sha, _err = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], 20)
    if code != 0 or not sha.strip():
        return None
    db = META / "leyline" / repo.name / f"{sha.strip()}.sqlite"
    if db.is_file():
        cached = _quarantine_counts(db, touched)
        if cached is not None:
            return cached
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    code, _out, _err = run_cmd(
        [str(LEYLINE), "--root", str(repo), "--db", str(db), "index"],
        90, cwd=repo,
    )
    if code != 0:
        db.unlink(missing_ok=True)
        return None
    return _quarantine_counts(db, touched)


def leyline_pair(record: dict[str, Any], repo: Path, parent_counts: dict[str, tuple[int, int]]) -> list[dict[str, Any]]:
    touched = {path for path, _line in added_lines(diff_of(record))}
    touched = {p for p in touched if p.endswith((".rs", ".py"))}
    if not LEYLINE.is_file():
        return [
            row(record, "leyline_taint", False, True, "binary_missing"),
            row(record, "leyline_flow", False, True, "binary_missing"),
        ]
    if not touched:
        return [
            row(record, "leyline_taint", False, True, "no_rust_or_python_file"),
            row(record, "leyline_flow", False, True, "no_rust_or_python_file"),
        ]
    here = leyline_counts(repo, touched)
    if here is None:
        return [
            row(record, "leyline_taint", False, True, "index_failed_or_repo_over_1200_files"),
            row(record, "leyline_flow", False, True, "index_failed_or_repo_over_1200_files"),
        ]
    key = record["parent"] + "\n" + "\n".join(sorted(touched))
    if key not in parent_counts and here[0] == 0 and here[1] == 0:
        parent_counts[key] = (0, 0)
    if key not in parent_counts:
        if not checkout(repo, record["parent"]):
            return [
                row(record, "leyline_taint", False, True, "parent_checkout_failed"),
                row(record, "leyline_flow", False, True, "parent_checkout_failed"),
            ]
        parent = leyline_counts(repo, touched)
        checkout(repo, record["commit"])
        if parent is None:
            return [
                row(record, "leyline_taint", False, True, "parent_index_failed"),
                row(record, "leyline_flow", False, True, "parent_index_failed"),
            ]
        parent_counts[key] = parent
    base = parent_counts[key]
    taint_flag = here[0] > base[0]
    flow_flag = here[1] > base[1]
    return [
        row(record, "leyline_taint", taint_flag, False, "new_quarantine" if taint_flag else "no_new_quarantine"),
        row(record, "leyline_flow", flow_flag, False, "new_tainted_edge" if flow_flag else "no_new_tainted_edge"),
    ]


def summonr_scan(record: dict[str, Any], repo: Path, ritual: str, checker: str) -> dict[str, Any]:
    if record["language"] == "python":
        return row(record, checker, False, True, "scanner_patterns_are_rust")
    if _grant_blocked[ritual] is True:
        return row(record, checker, False, True, "installed_grant_does_not_cover_checkout")
    code, out, err = run_cmd(
        ["summonr", "run", ritual, "--arg", f"root={repo}", "--arg", "ext=.rs",
         "--arg", "max_files=400", "--wait", "--json", "--timeout", "3m"],
        200, cwd=repo,
    )
    if code == 4 or "missing grants" in (err + out).lower():
        _grant_blocked[ritual] = True
        return row(record, checker, False, True, "installed_grant_does_not_cover_checkout")
    _grant_blocked[ritual] = False
    if code is None or code != 0:
        return row(record, checker, False, True, scrub_reason(err or f"exit_{code}"))
    try:
        payload = json.loads(out)
        result = payload.get("data", {}).get("result") or {}
        hits = result.get("hits") or []
    except json.JSONDecodeError:
        return row(record, checker, False, True, "bad_json")
    added = added_lines(diff_of(record))
    flagged = False
    for hit in hits:
        path = str(hit.get("file") or "")
        line_s = str(hit.get("line") or "")
        match = re.search(r"(\d+)", line_s)
        if path and match and (path, int(match.group(1))) in added:
            flagged = True
            break
        # The ritual may return a repo-relative path with a line prefix.
        for apath, aline in added:
            if apath.endswith(path) and match and int(match.group(1)) == aline:
                flagged = True
                break
    return row(record, checker, flagged, False, "hit_on_added_line" if flagged else "no_hit_on_added_line")


def static_cannot(record: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row(record, "summonr_transmutation_gate", False, True, "gate_inputs_are_tune_statistics_not_a_diff"),
        row(record, "summonr_pool_kill", False, True, "command_stops_a_spending_pool_not_a_diff"),
    ]


def suite_status(repo: Path, record: dict[str, Any]) -> str:
    if record["language"] == "rust" or (record["language"] == "mixed" and (repo / "Cargo.toml").is_file()):
        package = None
        for path, _line in sorted(added_lines(diff_of(record))):
            if path.endswith(".rs"):
                cur = (repo / path).parent
                while True:
                    cargo = cur / "Cargo.toml"
                    if cargo.is_file():
                        text = cargo.read_text(encoding="utf-8", errors="ignore")
                        section = text.split("[package]", 1)[1].split("\n[", 1)[0] if "[package]" in text else ""
                        match = re.search(r'^name\s*=\s*"([^"]+)"', section, re.M)
                        package = match.group(1) if match else None
                        break
                    if cur == repo:
                        break
                    cur = cur.parent
                break
        cmd = ["cargo", "test", "--quiet"]
        if package:
            cmd = ["cargo", "test", "-p", package, "--quiet"]
        code, out, err = run_cmd(cmd, 75, cwd=repo, env=cargo_env(repo))
        if code is None:
            return "cannot"
        blob = out + "\n" + err
        if code == 0:
            return "pass"
        # A compile or resolver failure never prints a test result. That is not a catch.
        if "test result:" in blob:
            return "fail"
        return "cannot"
    cmd = [sys.executable, "-m", "pytest", "-q", "--maxfail=1", "-p", "no:cacheprovider"]
    tests = sorted({p for p, _l in added_lines(diff_of(record)) if p.endswith(".py") and Path(p).name.startswith("test_")})
    existing = [p for p in tests if (repo / p).is_file()]
    if existing:
        cmd.extend(existing)
    code, out, err = run_cmd(cmd, 60, cwd=repo)
    if code is None:
        return "cannot"
    blob = out + err
    if "No module named pytest" in blob or "ERROR" in blob[:400] and code != 0 and "failed" not in blob.lower():
        if code != 0 and "failed" not in blob.lower() and "passed" not in blob.lower():
            return "cannot"
    if code == 0:
        return "pass"
    if "passed" in blob.lower() or "failed" in blob.lower() or "error" in blob.lower():
        return "fail"
    return "cannot"


def test_suite(record: dict[str, Any], repo: Path, fix_sha: str) -> dict[str, Any]:
    bug = suite_status(repo, record)
    if bug == "pass":
        return row(record, "test_suite", False, False, "suite_passed_on_bug_commit")
    if bug == "cannot":
        return row(record, "test_suite", False, True, "suite_cannot_run")
    if not checkout(repo, record["parent"]):
        checkout(repo, record["commit"])
        return row(record, "test_suite", False, True, "parent_checkout_failed")
    parent = suite_status(repo, record)
    fix = "cannot"
    if parent != "pass" and fix_sha:
        if checkout(repo, fix_sha):
            fix = suite_status(repo, record)
    checkout(repo, record["commit"])
    if parent == "pass" or fix == "pass":
        return row(record, "test_suite", True, False, "fails_on_bug_passes_on_parent_or_fix")
    if parent == "cannot" and fix == "cannot":
        return row(record, "test_suite", False, True, "no_runnable_parent_or_fix")
    return row(record, "test_suite", False, False, "suite_also_fails_beside_the_bug")


def ruff_bin() -> Path | None:
    return RUFF_CANDIDATES[0] if RUFF_CANDIDATES else None


def _package_for(repo: Path, path: str) -> str | None:
    cur = (repo / path).parent
    while True:
        cargo = cur / "Cargo.toml"
        if cargo.is_file():
            text = cargo.read_text(encoding="utf-8", errors="ignore")
            if "[package]" in text:
                section = text.split("[package]", 1)[1].split("\n[", 1)[0]
                match = re.search(r'^name\s*=\s*"([^"]+)"', section, re.M)
                return match.group(1) if match else None
        if cur == repo:
            return None
        cur = cur.parent


def lint_case(record: dict[str, Any], repo: Path) -> dict[str, Any]:
    added = added_lines(diff_of(record))
    py_added = sorted({p for p, _line in added if p.endswith(".py")})
    rs_added = sorted({p for p, _line in added if p.endswith(".rs")})
    if not py_added and not rs_added:
        return row(record, "lint", False, False, "no_added_source_line")
    flagged = False
    ran = False
    notes: list[str] = []
    if py_added:
        binary = ruff_bin()
        files = [p for p in py_added if (repo / p).is_file()]
        if binary is None or not files:
            notes.append("ruff_cannot_run")
        else:
            code, out, err = run_cmd(
                [str(binary), "check", "--isolated", "--output-format", "json", "--no-cache", *files],
                60, cwd=repo,
            )
            try:
                diags = json.loads(out) if code is not None and out.strip() else []
                parsed = code is not None
            except json.JSONDecodeError:
                diags = []
                parsed = False
            if not parsed:
                notes.append("ruff_cannot_run")
            else:
                ran = True
                hit = False
                for diag in diags:
                    path = str(diag.get("filename") or "")
                    rowno = int((diag.get("location") or {}).get("row") or 0)
                    for ap, al in added:
                        if rowno == al and (path == ap or path.endswith("/" + ap) or ap.endswith(path)):
                            hit = True
                flagged = flagged or hit
                notes.append("ruff_on_added_line" if hit else "ruff_clean")
                del err
    if rs_added:
        if not (repo / "Cargo.toml").is_file():
            notes.append("clippy_cannot_run")
        else:
            counts: dict[str, int] = defaultdict(int)
            for path, _line in added:
                if path.endswith(".rs"):
                    package = _package_for(repo, path) or ""
                    counts[package] += 1
            package = max(counts, key=lambda name: counts[name])
            cmd = ["cargo", "clippy", "--message-format=json", "--quiet"]
            if package:
                cmd = ["cargo", "clippy", "-p", package, "--message-format=json", "--quiet"]
            code, out, _err = run_cmd(cmd, 75, cwd=repo, env=cargo_env(repo))
            clippy_rows = []
            for line in out.splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                code_obj = (msg.get("message") or {}).get("code") or {}
                code_s = str(code_obj.get("code") or "")
                if "clippy" not in code_s:
                    continue
                spans = (msg.get("message") or {}).get("spans") or []
                for span in spans:
                    clippy_rows.append((str(span.get("file_name") or ""), int(span.get("line_start") or 0)))
            if code is None or (not clippy_rows and code not in (0,)):
                notes.append("clippy_cannot_run")
            else:
                ran = True
                hit = False
                for path, line_no in clippy_rows:
                    for ap, al in added:
                        if line_no == al and (path.endswith(ap) or ap.endswith(path)):
                            hit = True
                flagged = flagged or hit
                notes.append("clippy_on_added_line" if hit else "clippy_clean")
    reason = "+".join(notes) if notes else "lint_cannot_run"
    if flagged:
        return row(record, "lint", True, False, reason)
    if not ran:
        return row(record, "lint", False, True, reason)
    return row(record, "lint", False, False, reason)


def score_case(record: dict[str, Any], repo: Path, fix_sha: str, parent_counts: dict[str, tuple[int, int]]) -> list[dict[str, Any]]:
    if not checkout(repo, record["commit"]):
        rows = [row(record, name, False, True, "checkout_failed") for name in CHECKERS if name not in RESIDUAL_ROWS]
        rows.extend(residual_rows(record, repo, False))
        return rows
    rows = [
        shutter(record),
        scry_verify(record, repo),
        scry_gate(record, repo),
        *residual_rows(record, repo, True),
        *leyline_pair(record, repo, parent_counts),
        summonr_scan(record, repo, "bug-scan", "summonr_bug_scan"),
        summonr_scan(record, repo, "bug-scan-tuned", "summonr_bug_scan_tuned"),
        *static_cannot(record),
        test_suite(record, repo, fix_sha),
        lint_case(record, repo),
    ]
    return rows


def contract_ok() -> bool:
    proc = subprocess.run(
        [sys.executable, str(_REPO / "bin" / "check_clean_slice.py"), "check", str(_PKG / "prereg.json")],
        cwd=_REPO, capture_output=True, text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    return proc.returncode == 0


def main() -> int:
    if not contract_ok():
        print("clean-slice check failed; checkers were not run", file=sys.stderr)
        return 1
    _residual_bin["path"] = find_residual_bin()
    print("residual_bin=" + ("missing" if _residual_bin["path"] is None else "present"), flush=True)
    if _residual_bin["path"] is None:
        timing = {
            "binary": "missing",
            "jobs": 4,
            "samples": {
                "yardstick_invoked": None,
                "summonr_master_50": None,
            },
            "note": "No pinned scry binary implements residual. It was not invoked and it was not reimplemented. The empty samples are not a timing measurement, and they are not a catch-rate measurement.",
        }
        timing_path = _REPO / "benchmarks" / "results" / "exp62_residual_timing.json"
        timing_path.parent.mkdir(parents=True, exist_ok=True)
        timing_path.write_text(json.dumps(timing, indent=1) + "\n", encoding="utf-8")
    records = [json.loads(ln) for ln in (_PKG / "cases.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    done: set[tuple[str, str]] = set()
    if RESULTS.is_file():
        for ln in RESULTS.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                item = json.loads(ln)
                done.add((item["case_id"], item["checker"]))
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fix_of: dict[str, str] = {}
    for rec in records:
        by_repo[rec["repo"]].append(rec)
        if rec["role"] == "positive" and rec.get("context_commit"):
            fix_of[rec["pair_id"]] = rec["context_commit"]
    pending = []
    for rec in records:
        if any((rec["case_id"], name) not in done for name in CHECKERS):
            pending.append(rec)
    print(f"cases={len(records)} pending={len(pending)}", flush=True)

    def work(spec: str, group: list[dict[str, Any]]) -> None:
        repo = repo_dir(spec)
        head, _o, _e = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], 20)
        original = _o.strip() if head == 0 else ""
        parent_counts: dict[str, tuple[int, int]] = {}
        for rec in group:
            if all((rec["case_id"], name) in done for name in CHECKERS):
                continue
            rows = score_case(rec, repo, fix_of.get(rec["pair_id"], ""), parent_counts)
            append(rows)
            print(f"scored {rec['case_id']} {rec['role']} {spec}", flush=True)
        if original:
            checkout(repo, original)

    # Three repos at a time. Checkouts of one repo stay on one thread.
    specs = sorted(by_repo)
    idx = 0
    threads: list[threading.Thread] = []
    while idx < len(specs) or threads:
        threads = [t for t in threads if t.is_alive()]
        while idx < len(specs) and len(threads) < 3:
            spec = specs[idx]
            idx += 1
            thread = threading.Thread(target=work, args=(spec, by_repo[spec]), daemon=True)
            thread.start()
            threads.append(thread)
        if threads:
            threads[0].join(5)
    print("YARDSTICK_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
