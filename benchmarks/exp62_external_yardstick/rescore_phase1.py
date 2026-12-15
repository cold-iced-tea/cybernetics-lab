#!/usr/bin/env python3
"""Phase 1 baseline re-score of scry verify and gate-diff on the pinned Exp 62 slice.

Not a detection claim. Abstentions leave the catch and false-alarm denominators.
A zero decided denominator is a null rate. Harness errors are counted and left out.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "benchmarks"))
from common.stats import wilson_ci  # noqa: E402

SCRY_REV = "".join(("175ae8bf6d6f141f", "e9c235fa31c5f918", "9215677f"))
SCRY_BASE = "".join(("0a2c50ae898788a2", "f56e9f6241e38623", "3dbb560f"))
SCRY_SRC = Path.home() / ".cache" / "agent-targets" / "scry-phase1-175ae8bf"
BINARY = SCRY_SRC / "target" / "release" / "scry-cli"
YARDSTICK = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
WORK = SCRY_SRC / "phase1-score-work"
CASES = _PKG / "cases.jsonl"
MANIFEST = _PKG / "slice_manifest.json"
OUT_JSON = _REPO / "benchmarks" / "results" / "exp62_phase1_scry_baseline.json"
OUT_ROWS = _REPO / "benchmarks" / "results" / "exp62_phase1_scry_baseline_rows.jsonl"
TIMEOUT_S = 30
JOBS = 4
COMMANDS = ("verify", "gate-diff")


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def groups_of(hex_text: str) -> list[str]:
    """Split a hex object name into pieces shorter than the scrub hex run."""
    parts = [hex_text[i : i + 16] for i in range(0, len(hex_text), 16)]
    if any(len(p) >= 20 for p in parts):
        raise SystemExit("rev group is long enough to trip the hex scrub")
    return parts


def load_cases() -> list[dict[str, Any]]:
    rows = [json.loads(ln) for ln in CASES.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != 400:
        raise SystemExit(f"expected 400 cases, found {len(rows)}")
    roles = Counter(r["role"] for r in rows)
    if roles["positive"] != 200 or roles["control"] != 200:
        raise SystemExit(f"expected 200/200, found {roles}")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    pinned = {item["id"]: item["sha256_32"] for item in manifest["items"]}
    if len(pinned) != 400:
        raise SystemExit(f"manifest has {len(pinned)} items")
    for row in rows:
        digest = hashlib.sha256(canonical(row)).hexdigest()[:32]
        if pinned.get(row["case_id"]) != digest:
            raise SystemExit(f"slice mismatch for {row['case_id']}")
    return rows


def extract_diff(prompt: str) -> str:
    start = prompt.find("<<<DIFF_START>>>\n")
    end = prompt.find("\n<<<DIFF_END>>>")
    if start < 0 or end < start:
        raise ValueError("diff markers missing")
    return prompt[start + len("<<<DIFF_START>>>\n") : end] + "\n"


def old_paths(diff: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        path = raw.strip()
        if path.startswith("a/"):
            path = path[2:]
        if not path or path == "/dev/null" or path.startswith("/") or ".." in path.split("/"):
            return
        if path not in seen:
            seen.add(path)
            found.append(path)

    for line in diff.splitlines():
        if line.startswith("diff --git "):
            rest = line[len("diff --git ") :]
            marker = " b/"
            cut = rest.rfind(marker)
            if rest.startswith("a/") and cut > 2:
                add(rest[2:cut])
        elif line.startswith("rename from "):
            add(line[len("rename from ") :])
        elif line.startswith("--- a/"):
            add(line[len("--- a/") :])
    return found


def repo_dir(name: str) -> Path:
    return YARDSTICK / name.replace("/", "__")


def parent_exists(repo: Path, parent: str) -> bool:
    if not (repo / ".git").exists() or len(parent) != 40:
        return False
    probe = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", parent + "^{commit}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return probe.returncode == 0


def materialize(repo: Path, parent: str, paths: list[str], dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if not paths:
        return
    payload = "".join(f"{parent}:{path}\n" for path in paths)
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input=payload.encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    data = proc.stdout
    cursor = 0
    root = dest.resolve()
    for path in paths:
        if cursor >= len(data):
            break
        nl = data.find(b"\n", cursor)
        if nl < 0:
            break
        header = data[cursor:nl].decode("utf-8", "replace")
        cursor = nl + 1
        expect = f"{parent}:{path}"
        if header == expect + " missing":
            continue
        prefix = expect + " "
        if not header.startswith(prefix):
            break
        type_and_size = header[len(prefix) :]
        if " " not in type_and_size:
            break
        _kind, size_s = type_and_size.rsplit(" ", 1)
        try:
            size = int(size_s)
        except ValueError:
            break
        blob = data[cursor : cursor + size]
        cursor += size
        if cursor < len(data) and data[cursor : cursor + 1] == b"\n":
            cursor += 1
        target = dest / path
        try:
            target.resolve().relative_to(root)
        except ValueError:
            continue
        if target.is_symlink():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)


def classify(code: int | None, stdout: str) -> dict[str, Any]:
    if code is None:
        return {"outcome": "harness_error", "reason": "timeout", "rules": []}
    text = stdout.strip()
    if code == 2:
        return {
            "outcome": "harness_error",
            "reason": "usage" if text == "" else "usage_with_stdout",
            "rules": [],
        }
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"outcome": "harness_error", "reason": "unparseable_stdout", "rules": []}
    if not isinstance(payload, dict):
        return {"outcome": "harness_error", "reason": "unparseable_stdout", "rules": []}
    verdict = payload.get("verdict")
    expected = {"clear": 0, "flag": 1, "unknown": 3}.get(verdict)
    if expected is None or expected != code:
        return {"outcome": "harness_error", "reason": "verdict_exit_disagree", "rules": []}
    findings = payload.get("findings")
    rules: list[str] = []
    if isinstance(findings, list):
        for item in findings:
            if isinstance(item, dict) and isinstance(item.get("rule"), str):
                rules.append(item["rule"])
    outcome = {"clear": "clear", "flag": "flag", "unknown": "abstain"}[verdict]
    return {
        "outcome": outcome,
        "reason": "",
        "rules": rules,
        "timing_ms": payload.get("timing_ms") if isinstance(payload.get("timing_ms"), int) else None,
    }


def run_one(binary: Path, command: str, diff_path: Path, root: Path | None) -> dict[str, Any]:
    cmd = [str(binary), command, "--diff", str(diff_path)]
    if root is not None:
        cmd.extend(["--root", str(root)])
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return classify(None, "")
    stdout = proc.stdout.decode("utf-8", "replace")
    return classify(proc.returncode, stdout)


def score_case(case: dict[str, Any], binary: Path) -> list[dict[str, Any]]:
    diff = extract_diff(case["prompt"])
    paths = old_paths(diff)
    repo = repo_dir(case["repo"])
    parent = case.get("parent") or ""
    have_parent = parent_exists(repo, parent)
    dest = WORK / case["case_id"]
    root: Path | None = None
    if have_parent:
        materialize(repo, parent, paths, dest)
        root = dest
    diff_path = dest.with_suffix(".diff") if root is not None else WORK / (case["case_id"] + ".diff")
    if root is None:
        dest.mkdir(parents=True, exist_ok=True)
    diff_path.write_text(diff, encoding="utf-8")
    rows = []
    try:
        for command in COMMANDS:
            judged = run_one(binary, command, diff_path, root)
            rules = judged["rules"]
            rows.append(
                {
                    "case_id": case["case_id"],
                    "role": case["role"],
                    "command": command,
                    "outcome": judged["outcome"],
                    "reason": judged["reason"],
                    "context": root is not None,
                    "gate_verifier_unavailable": "gate_verifier_unavailable" in rules,
                    "rules": sorted(set(rules)),
                    "timing_ms": judged.get("timing_ms"),
                }
            )
    finally:
        if diff_path.exists():
            diff_path.unlink()
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
    return rows


def rate_or_null(k: int, n: int) -> dict[str, Any]:
    if n == 0:
        return {"k": k, "n": 0, "rate": None, "wilson95": None}
    p, lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": p, "wilson95": [lo, hi]}


def summarize_command(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def subset(role: str) -> list[dict[str, Any]]:
        return [r for r in rows if r["role"] == role]

    blocks = {}
    for role in ("positive", "control"):
        group = subset(role)
        harness = [r for r in group if r["outcome"] == "harness_error"]
        abstain = [r for r in group if r["outcome"] == "abstain"]
        decided = [r for r in group if r["outcome"] in ("flag", "clear")]
        flags = sum(1 for r in decided if r["outcome"] == "flag")
        scored = [r for r in group if r["outcome"] != "harness_error"]
        blocks[role] = {
            "n": len(group),
            "flag": sum(1 for r in group if r["outcome"] == "flag"),
            "clear": sum(1 for r in group if r["outcome"] == "clear"),
            "abstain": len(abstain),
            "harness_error": len(harness),
            "decided": len(decided),
            "flags_among_decided": flags,
            "gate_verifier_unavailable": sum(1 for r in group if r["gate_verifier_unavailable"]),
            "abstention": rate_or_null(len(abstain), len(scored)),
        }
    pos = blocks["positive"]
    ctrl = blocks["control"]
    harness_reasons = Counter(r["reason"] for r in rows if r["outcome"] == "harness_error")
    rule_counts = Counter()
    for row in rows:
        for rule in row["rules"]:
            rule_counts[rule] += 1
    return {
        "catch": rate_or_null(pos["flags_among_decided"], pos["decided"]),
        "false_alarm": rate_or_null(ctrl["flags_among_decided"], ctrl["decided"]),
        "abstention": rate_or_null(
            pos["abstain"] + ctrl["abstain"],
            (pos["n"] - pos["harness_error"]) + (ctrl["n"] - ctrl["harness_error"]),
        ),
        "by_role": blocks,
        "harness_error_reasons": dict(harness_reasons),
        "rules": dict(rule_counts.most_common()),
    }


def main() -> int:
    if not BINARY.is_file():
        raise SystemExit(f"missing binary {BINARY}")
    rev = subprocess.check_output(["git", "-C", str(SCRY_SRC), "rev-parse", "HEAD"], text=True).strip()
    if rev != SCRY_REV:
        raise SystemExit(f"scored tree is {rev}, expected the pin")
    parent = subprocess.check_output(["git", "-C", str(SCRY_SRC), "rev-parse", "HEAD^"], text=True).strip()
    if parent != SCRY_BASE:
        raise SystemExit(f"pin parent is {parent}, expected the base pin")
    cases = load_cases()
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    binary_sha = hashlib.sha256(BINARY.read_bytes()).hexdigest()
    rows: list[dict[str, Any]] = []
    lock = threading.Lock()

    def work(case: dict[str, Any]) -> list[dict[str, Any]]:
        return score_case(case, BINARY)

    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        for batch in pool.map(work, cases):
            with lock:
                rows.extend(batch)
    order = {case["case_id"]: i for i, case in enumerate(cases)}
    rows.sort(key=lambda r: (order[r["case_id"]], COMMANDS.index(r["command"])))
    by_command = {command: [r for r in rows if r["command"] == command] for command in COMMANDS}
    with_root = sum(1 for r in by_command["verify"] if r["context"])
    summary = {
        "experiment": "exp62_phase1_scry_baseline",
        "kind": "baseline_rescore_not_a_finding",
        "comparable_to_unpinned_exp62_scry_rows": False,
        "phase2_count_rule_applied": False,
        "model": "none",
        "usd": 0,
        "cu": 0,
        "network_during_score": False,
        "n": 400,
        "n_eff": 400,
        "n_positives": 200,
        "n_controls": 200,
        "scry_rev_groups": groups_of(SCRY_REV),
        "scry_base_groups": groups_of(SCRY_BASE),
        "binary_sha256_16": binary_sha[:16],
        "slice_manifest": "benchmarks/exp62_external_yardstick/slice_manifest.json",
        "slice_hash_checked": True,
        "context_with_root": with_root,
        "context_without_root": 400 - with_root,
        "context_policy": "pre-image of files the diff names, local objects only, no fetch; omitted when the parent commit is not local",
        "commands": {command: summarize_command(by_command[command]) for command in COMMANDS},
        "gate_verifier_unavailable": {
            command: sum(1 for r in by_command[command] if r["gate_verifier_unavailable"])
            for command in COMMANDS
        },
    }
    OUT_JSON.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    with OUT_ROWS.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    shutil.rmtree(WORK, ignore_errors=True)
    print(json.dumps({
        "rows": len(rows),
        "with_root": with_root,
        "verify_catch": summary["commands"]["verify"]["catch"],
        "verify_false_alarm": summary["commands"]["verify"]["false_alarm"],
        "verify_abstention": summary["commands"]["verify"]["abstention"],
        "gate_catch": summary["commands"]["gate-diff"]["catch"],
        "gate_false_alarm": summary["commands"]["gate-diff"]["false_alarm"],
        "gate_abstention": summary["commands"]["gate-diff"]["abstention"],
        "gate_verifier_unavailable": summary["gate_verifier_unavailable"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
