#!/usr/bin/env python3
"""Score the pinned Phase 1 scry baseline on the Exp 62 slice.

This is the baseline that counts. It is not a finding. The verify false-alarm
rate is the rate that counts. The 175ae8bf run on pull request 17, the
760a3d08 run on pull request 20, and the 65eb422 run on pull request 23 stay
references. Bandit Bob's round 4 is running in parallel. A High would move
the head. This run is not labeled a reference. Abstentions leave the catch
and false-alarm denominators. Harness errors are counted and left out. A
gate-diff clear on a change that is not to a manifest, with --root and no
--wards, is uninformative by design, so this script publishes no gate-diff
catch rate and no gate-diff false-alarm rate. --root is the parent image.
This run uses it. Only summonr expects the post-change tree.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "benchmarks"))
from common.stats import wilson_ci  # noqa: E402

# Scored revision, in pieces shorter than a long hex run. Concatenate.
PIN_GROUPS = ("458e2892d8165049", "373680485baa002f", "326c0a96")
SCRY_REV = "".join(PIN_GROUPS)
# Parent is the pull-request-23 reference pin. Recorded, not rescored.
PARENT_GROUPS = ("65eb4222b1cb0bc6", "e229dccd0d5ce405", "e0432cec")
PARENT_REV = "".join(PARENT_GROUPS)
LAB_CASES_GROUPS = ("339794b3866b67f9", "ff6935b69912010f", "6ad20883")
CACHE = Path.home() / ".cache" / "agent-targets" / "scry-phase1-458e289"
SCRY_SRC = CACHE / "src"
BINARY = CACHE / "target" / "release" / "scry-cli"
YARDSTICK = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
WORK = CACHE / "phase1-score-work"
CASES = _PKG / "cases.jsonl"
MANIFEST = _PKG / "slice_manifest.json"
OUT_JSON = _REPO / "benchmarks" / "results" / "exp62_phase1_scry_458e289.json"
OUT_ROWS = _REPO / "benchmarks" / "results" / "exp62_phase1_scry_458e289_rows.jsonl"
# Rule strings this head can emit. Counts stay zero when the binary prints none.
NAMED_RULES = ("test_path_hit", "code_include", "lex_state_unverified")
TIMEOUT_S = 30
JOBS = 4
COMMANDS = ("verify", "gate-diff")
BUILD = "cargo build --offline --release -j 4 -p scry-core --bin scry-cli"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# The 14 diffs a scrub damaged by eating a leading added-line marker.
# Kept in the frozen primary rates. An abstention here came from that scrub.
DAMAGED_POSITIVES = (
    "ysd4032fac0f598510",
    "ysf151e75fa4db3a55",
    "ysecc83af3d993a117",
    "ys5f962b996835f4b0",
    "ys2e4a5541593eba13",
    "ysfab9ca69aae8fe53",
    "ys9c148bb186a03540",
)
DAMAGED_CONTROLS = (
    "ys93a3b2c002cc5ac4",
    "yse947a30812717072",
    "ys76545c0c5742a6de",
    "ys7414ef9ad58dffc2",
    "ys44e332372c50e6f6",
    "ys44adc95a0091f33e",
    "yse2c031ed947d4a3a",
)
DAMAGED = DAMAGED_POSITIVES + DAMAGED_CONTROLS

# Findings that never change the verdict. They are not abstention reasons.
ADVISORY = {
    "git_crosscheck_skipped",
    "cloister_crossed",
    "policy_file_touched",
    "findings_truncated",
}

CAT_PREFIX = "no_prefix_or_mnemonic_iwco"
CAT_GIT = "git_apply_numstat_disagrees"
CAT_STRING = "rust_string_open_at_added_line_end"
CAT_NO_HUNK = "minus_plus_pair_with_no_hunk"
CAT_GATE = "gate_verifier_unavailable"
CAT_OTHER = "other"
CATEGORY_TEXT = {
    CAT_PREFIX: "a diff with no prefix or with a mnemonic i/ w/ c/ o/ prefix",
    CAT_GIT: "a read-only git apply --numstat cross-check that disagrees with the parse",
    CAT_STRING: "a normal Rust string left open at the end of an added line",
    CAT_NO_HUNK: "a ---/+++ pair with no hunk",
    CAT_GATE: "gate_verifier_unavailable",
    CAT_OTHER: "anything else",
}


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def groups_of(hex_text: str) -> list[str]:
    """Split a hex object name into pieces shorter than a long hex run."""
    parts = [hex_text[i : i + 16] for i in range(0, len(hex_text), 16)]
    if any(len(p) >= 20 for p in parts):
        raise SystemExit("rev group is long enough to trip a hex scrub")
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


def _unquote(path: str) -> str:
    path = path.split("\t", 1)[0].strip()
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        return path[1:-1]
    return path


def _split_git_pair(rest: str) -> list[str]:
    rest = rest.split("\t", 1)[0].strip()
    if rest.startswith("a/") and " b/" in rest:
        cut = rest.rfind(" b/")
        return [_unquote(rest[:cut]), _unquote(rest[cut + 1 :])]
    for sep in (" w/", " i/", " c/", " o/", " b/", " a/"):
        if sep in rest:
            cut = rest.rfind(sep)
            left, right = rest[:cut], rest[cut + 1 :]
            if left and right:
                return [_unquote(left), _unquote(right)]
    return [_unquote(rest)] if rest else []


def header_paths(diff: str) -> list[str]:
    """Raw ---/+++ and diff --git paths, before a/ b/ stripping."""
    found: list[str] = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            found.extend(_split_git_pair(line[len("diff --git ") :]))
        elif line.startswith("--- ") or line.startswith("+++ "):
            found.append(_unquote(line[4:]))
    return found


def prefix_class(path: str) -> str:
    if path == "/dev/null":
        return "devnull"
    if path.startswith("a/") or path.startswith("b/"):
        return "ab"
    if len(path) >= 2 and path[0] in "iwco" and path[1] == "/":
        return "mnemonic"
    return "noprefix"


def diff_shape(diff: str) -> dict[str, Any]:
    classes = {prefix_class(p) for p in header_paths(diff)}
    classes.discard("devnull")
    prefix_issue = "mnemonic" in classes or "noprefix" in classes
    kind = "ab"
    if "mnemonic" in classes and "noprefix" in classes:
        kind = "mnemonic_and_noprefix"
    elif "mnemonic" in classes:
        kind = "mnemonic"
    elif "noprefix" in classes:
        kind = "noprefix"
    elif not classes:
        kind = "no_headers"

    pending_minus = False
    in_pair = False
    no_hunk = False
    has_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git ") or line.startswith("diff --cc ") or line.startswith("diff --combined "):
            if in_pair:
                no_hunk = True
            pending_minus = False
            in_pair = False
        elif line.startswith("--- "):
            if in_pair:
                no_hunk = True
            pending_minus = True
            in_pair = False
        elif line.startswith("+++ ") and pending_minus:
            in_pair = True
            pending_minus = False
        elif line.startswith("@@"):
            has_hunk = True
            in_pair = False
            pending_minus = False
    if in_pair:
        no_hunk = True
    return {
        "prefix_issue": prefix_issue,
        "prefix_kind": kind,
        "no_hunk": no_hunk,
        "has_hunk": has_hunk,
    }


def stripped_paths(diff: str) -> list[str]:
    """Paths with a leading a/ or b/ removed, for the manifest check."""
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        path = _unquote(raw)
        if path.startswith("a/") or path.startswith("b/"):
            path = path[2:]
        if not path or path == "/dev/null" or path.startswith("/") or ".." in path.split("/"):
            return
        if path not in seen:
            seen.add(path)
            found.append(path)

    for line in diff.splitlines():
        if line.startswith("diff --git "):
            for part in _split_git_pair(line[len("diff --git ") :]):
                add(part)
        elif line.startswith("rename from "):
            add(line[len("rename from ") :])
        elif line.startswith("rename to ") or line.startswith("copy from ") or line.startswith("copy to "):
            add(line.split(" ", 2)[-1])
        elif line.startswith("--- ") or line.startswith("+++ "):
            add(line[4:])
    return found


def is_manifest(path: str) -> bool:
    return path == "Cargo.toml" or path.endswith("/Cargo.toml")


def old_paths(diff: str) -> list[str]:
    """Pre-image paths to materialize. Same selection as the reference harness."""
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


def _leak(text: str) -> bool:
    home = str(Path.home())
    user = Path.home().name
    if home and home in text:
        return True
    if user and (f"/home/{user}" in text or f"/{user}/" in text):
        return True
    if EMAIL_RE.search(text):
        return True
    return False


def clean_message(message: str) -> str:
    """Keep a fixed rule sentence. Drop anything that is a path, an address, or diff text."""
    if not message or _leak(message):
        return ""
    if "\n" in message or "\r" in message or "diff --git" in message or "@@" in message:
        return ""
    if message.startswith("+") or message.startswith("-"):
        return ""
    if len(message) > 240:
        return ""
    return message


def clean_version(value: str) -> str | None:
    if not value or _leak(value) or "\n" in value or "\r" in value:
        return None
    if len(value) > 80:
        return None
    return value


def _git_version_of(payload: dict[str, Any]) -> tuple[bool, str | None, bool]:
    """Return (field present, cleaned string or None, withheld)."""
    if "git_version" not in payload:
        return False, None, False
    raw = payload.get("git_version")
    if raw is None:
        return True, None, False
    if not isinstance(raw, str):
        return True, None, True
    cleaned = clean_version(raw)
    if cleaned is None:
        return True, None, True
    return True, cleaned, False


def classify(code: int | None, stdout: str) -> dict[str, Any]:
    empty_version = {"git_version_present": False, "git_version": None, "git_version_withheld": False}
    if code is None:
        return {"outcome": "harness_error", "reason": "timeout", "findings": [], **empty_version}
    text = stdout.strip()
    if code == 2:
        return {
            "outcome": "harness_error",
            "reason": "usage" if text == "" else "usage_with_stdout",
            "findings": [],
            **empty_version,
        }
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"outcome": "harness_error", "reason": "unparseable_stdout", "findings": [], **empty_version}
    if not isinstance(payload, dict):
        return {"outcome": "harness_error", "reason": "unparseable_stdout", "findings": [], **empty_version}
    present, version, withheld = _git_version_of(payload)
    version_fields = {
        "git_version_present": present,
        "git_version": version,
        "git_version_withheld": withheld,
    }
    verdict = payload.get("verdict")
    expected = {"clear": 0, "flag": 1, "unknown": 3}.get(verdict)
    if expected is None or expected != code:
        return {
            "outcome": "harness_error",
            "reason": "verdict_exit_disagree",
            "findings": [],
            **version_fields,
        }
    raw = payload.get("findings")
    findings: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("rule"), str):
                # git_version is a report field, not a finding, even if a row echoes the name.
                if item["rule"] == "git_version":
                    continue
                message = item.get("message") if isinstance(item.get("message"), str) else ""
                findings.append({"rule": item["rule"], "message": clean_message(message)})
    outcome = {"clear": "clear", "flag": "flag", "unknown": "abstain"}[verdict]
    return {
        "outcome": outcome,
        "reason": "",
        "findings": findings,
        "timing_ms": payload.get("timing_ms") if isinstance(payload.get("timing_ms"), int) else None,
        **version_fields,
    }


def run_one(binary: Path, command: str, diff_path: Path, root: Path | None) -> dict[str, Any]:
    # Diff goes to --diff. Stdin is /dev/null. --wards is never passed.
    cmd = [str(binary), command, "--diff", str(diff_path)]
    if root is not None:
        cmd.extend(["--root", str(root)])
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return classify(None, "")
    stdout = proc.stdout.decode("utf-8", "replace")
    return classify(proc.returncode, stdout)


def categories_for(findings: list[dict[str, str]], shape: dict[str, Any]) -> list[str]:
    """Map the binary's abstention rules onto the report categories.

    A case can land in more than one category when it carries more than one rule.
    """
    seen: list[str] = []

    def add(name: str) -> None:
        if name not in seen:
            seen.append(name)

    for item in findings:
        rule = item["rule"]
        if rule in ADVISORY:
            continue
        message = item["message"]
        if rule == CAT_GATE:
            add(CAT_GATE)
        elif rule == "string_open_at_line_end":
            add(CAT_STRING)
        elif rule == "parse_disagrees_with_git":
            if shape["prefix_issue"]:
                add(CAT_PREFIX)
                if any(
                    piece in message
                    for piece in (
                        "counts different",
                        "refuses this diff",
                        "different number of files",
                        "could not be read",
                    )
                ):
                    add(CAT_GIT)
            else:
                add(CAT_GIT)
        elif rule == "unexpected_line" and shape["no_hunk"] and not shape["has_hunk"]:
            add(CAT_NO_HUNK)
        elif rule == "unexpected_line" and shape["no_hunk"] and shape["has_hunk"]:
            add(CAT_NO_HUNK)
            add(CAT_OTHER)
        else:
            add(CAT_OTHER)
    return seen


def score_case(case: dict[str, Any], binary: Path) -> list[dict[str, Any]]:
    diff = extract_diff(case["prompt"])
    paths = old_paths(diff)
    shape = diff_shape(diff)
    manifest = any(is_manifest(path) for path in stripped_paths(diff))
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
            findings = judged["findings"]
            rules = sorted({item["rule"] for item in findings})
            abstain_reasons = [item for item in findings if item["rule"] not in ADVISORY]
            # One entry per distinct rule/message pair, in first-seen order.
            deduped: list[dict[str, str]] = []
            seen_pairs: set[tuple[str, str]] = set()
            for item in abstain_reasons:
                pair = (item["rule"], item["message"])
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    deduped.append({"rule": item["rule"], "message": item["message"]})
            cats = categories_for(deduped, shape) if judged["outcome"] == "abstain" else []
            rows.append(
                {
                    "case_id": case["case_id"],
                    "role": case["role"],
                    "command": command,
                    "outcome": judged["outcome"],
                    "reason": judged["reason"],
                    "context": root is not None,
                    "root_revision_groups": groups_of(parent) if root is not None else "none",
                    "gate_verifier_unavailable": "gate_verifier_unavailable" in rules,
                    "rules": rules,
                    "abstain_reasons": deduped,
                    "categories": cats,
                    "manifest": manifest,
                    "prefix_kind": shape["prefix_kind"],
                    "no_hunk": shape["no_hunk"],
                    "timing_ms": judged.get("timing_ms"),
                    "git_version_present": judged["git_version_present"],
                    "git_version": judged["git_version"],
                    "git_version_withheld": judged["git_version_withheld"],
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


def _reason_block(group: list[dict[str, Any]]) -> dict[str, Any]:
    abstain = [r for r in group if r["outcome"] == "abstain"]
    by_rule: Counter[str] = Counter()
    by_message: Counter[str] = Counter()
    by_category: Counter[str] = Counter()
    multi: list[dict[str, Any]] = []
    for row in abstain:
        rules: list[str] = []
        for item in row["abstain_reasons"]:
            if item["rule"] not in rules:
                rules.append(item["rule"])
            by_message[item["rule"] + " :: " + item["message"]] += 1
        for rule in rules:
            by_rule[rule] += 1
        for cat in row["categories"]:
            by_category[cat] += 1
        if len(rules) > 1:
            multi.append(
                {
                    "case_id": row["case_id"],
                    "rules": rules,
                    "messages": [item["message"] for item in row["abstain_reasons"]],
                    "categories": row["categories"],
                }
            )
    return {
        "abstain_cases": len(abstain),
        "by_rule": dict(by_rule.most_common()),
        "by_rule_message": dict(by_message.most_common()),
        "by_category": dict(by_category.most_common()),
        "multi_reason_cases": multi,
    }


def summarize_verify(rows: list[dict[str, Any]]) -> dict[str, Any]:
    blocks = {}
    for role in ("positive", "control"):
        group = [r for r in rows if r["role"] == role]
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
            "reasons": _reason_block(group),
        }
    pos = blocks["positive"]
    ctrl = blocks["control"]
    harness_reasons = Counter(r["reason"] for r in rows if r["outcome"] == "harness_error")
    rule_counts: Counter[str] = Counter()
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
        "reasons": _reason_block(rows),
    }


def summarize_gate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Abstention is a rate. Clears that are not manifest edits are a count.

    Catch and false alarm are not published. Those clears are not 0%.
    """
    blocks = {}
    for role in ("positive", "control"):
        group = [r for r in rows if r["role"] == role]
        harness = [r for r in group if r["outcome"] == "harness_error"]
        abstain = [r for r in group if r["outcome"] == "abstain"]
        clears = [r for r in group if r["outcome"] == "clear"]
        # A clear that is not a manifest edit, with --root and no --wards, is uninformative.
        # --wards is never passed. A clear with no --root is counted apart and is not 0%.
        uninformative = [r for r in clears if not r["manifest"] and r["context"]]
        manifest_clears = [r for r in clears if r["manifest"]]
        scored = [r for r in group if r["outcome"] != "harness_error"]
        blocks[role] = {
            "n": len(group),
            "flag": sum(1 for r in group if r["outcome"] == "flag"),
            "clear": len(clears),
            "abstain": len(abstain),
            "harness_error": len(harness),
            "gate_verifier_unavailable": sum(1 for r in group if r["gate_verifier_unavailable"]),
            "abstention": rate_or_null(len(abstain), len(scored)),
            "uninformative_clears": len(uninformative),
            "manifest_clears": len(manifest_clears),
            "reasons": _reason_block(group),
        }
    pos = blocks["positive"]
    ctrl = blocks["control"]
    clears = [r for r in rows if r["outcome"] == "clear"]
    uninformative = [r for r in clears if not r["manifest"] and r["context"]]
    without_root = [r for r in clears if not r["manifest"] and not r["context"]]
    manifest_clears = [r for r in clears if r["manifest"]]
    policy = [r for r in uninformative if "policy_file_touched" in r["rules"]]
    harness_reasons = Counter(r["reason"] for r in rows if r["outcome"] == "harness_error")
    rule_counts: Counter[str] = Counter()
    for row in rows:
        for rule in row["rules"]:
            rule_counts[rule] += 1
    return {
        "catch": {
            "status": "not_published",
            "why": "a clear on a change that is not to a manifest is uninformative by design; no catch rate is published",
        },
        "false_alarm": {
            "status": "not_published",
            "why": "a clear on a change that is not to a manifest is uninformative by design; no false-alarm rate is published",
        },
        "abstention": rate_or_null(
            pos["abstain"] + ctrl["abstain"],
            (pos["n"] - pos["harness_error"]) + (ctrl["n"] - ctrl["harness_error"]),
        ),
        "by_role": blocks,
        "uninformative_clears": {
            "n": len(uninformative),
            "positive": sum(1 for r in uninformative if r["role"] == "positive"),
            "control": sum(1 for r in uninformative if r["role"] == "control"),
            "no_policy": len(uninformative) - len(policy),
            "no_policy_positive": sum(
                1 for r in uninformative if r["role"] == "positive" and "policy_file_touched" not in r["rules"]
            ),
            "no_policy_control": sum(
                1 for r in uninformative if r["role"] == "control" and "policy_file_touched" not in r["rules"]
            ),
            "policy_file_touched": len(policy),
            "policy_file_touched_positive": sum(1 for r in policy if r["role"] == "positive"),
            "policy_file_touched_control": sum(1 for r in policy if r["role"] == "control"),
            "why": (
                "a clear on a change that is not to a manifest, with --root and no --wards, "
                "is uninformative by design; policy_file_touched clears sit outside the no-policy group"
            ),
            "clears_without_root": {
                "n": len(without_root),
                "positive": sum(1 for r in without_root if r["role"] == "positive"),
                "control": sum(1 for r in without_root if r["role"] == "control"),
                "rate_published": False,
            },
        },
        "manifest_clears": {
            "n": len(manifest_clears),
            "positive": sum(1 for r in manifest_clears if r["role"] == "positive"),
            "control": sum(1 for r in manifest_clears if r["role"] == "control"),
        },
        "flag_count": {
            "n": sum(1 for r in rows if r["outcome"] == "flag"),
            "positive": pos["flag"],
            "control": ctrl["flag"],
            "case_ids": [r["case_id"] for r in rows if r["outcome"] == "flag"],
            "rate_published": False,
        },
        "harness_error_reasons": dict(harness_reasons),
        "rules": dict(rule_counts.most_common()),
        "reasons": _reason_block(rows),
        "wards": False,
    }


def dominant_category(block: dict[str, Any]) -> dict[str, Any]:
    counts = block["by_category"]
    if not counts:
        return {"category": None, "cases": 0, "dominates": False}
    name, n = max(counts.items(), key=lambda kv: kv[1])
    total = block["abstain_cases"]
    return {
        "category": name,
        "text": CATEGORY_TEXT.get(name, name),
        "cases": n,
        "abstain_cases": total,
        "dominates": bool(total) and n > total / 2,
    }


def _substantive_rules(row: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for rule in row["rules"]:
        if rule in ADVISORY or rule == "git_version":
            continue
        if rule not in found:
            found.append(rule)
    return found


def _advisory_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_rule: Counter[str] = Counter()
    by_role: dict[str, Counter[str]] = {role: Counter() for role in ("positive", "control")}
    for row in rows:
        seen = [rule for rule in row["rules"] if rule in ADVISORY]
        for rule in seen:
            by_rule[rule] += 1
            by_role[row["role"]][rule] += 1
    return {
        "by_rule": dict(by_rule.most_common()),
        "by_role": {role: dict(counter.most_common()) for role, counter in by_role.items()},
    }


def _flag_rules(rows: list[dict[str, Any]]) -> dict[str, Any]:
    blocks = {}
    for role in ("positive", "control"):
        counter: Counter[str] = Counter()
        flagged = [row for row in rows if row["role"] == role and row["outcome"] == "flag"]
        for row in flagged:
            for rule in _substantive_rules(row):
                counter[rule] += 1
        blocks[role] = {"cases": len(flagged), "by_rule": dict(counter.most_common())}
    return blocks


def _git_version_pin(rows: list[dict[str, Any]]) -> dict[str, Any]:
    absent = sum(1 for row in rows if not row["git_version_present"])
    withheld = sum(1 for row in rows if row["git_version_withheld"])
    nulls = sum(1 for row in rows if row["git_version_present"] and row["git_version"] is None and not row["git_version_withheld"])
    values: Counter[str] = Counter()
    for row in rows:
        if row["git_version"] is not None:
            values[row["git_version"]] += 1
    return {
        "field_absent_rows": absent,
        "null_rows": nulls,
        "withheld_rows": withheld,
        "distinct": [{"value": value, "rows": count} for value, count in values.most_common()],
    }


def _set_relation(found: set[str], expected: set[str]) -> dict[str, Any]:
    if found == expected:
        relation = "exactly_these_14"
    elif found < expected:
        relation = "subset"
    else:
        relation = "different_set"
    return {
        "relation": relation,
        "n": len(found),
        "case_ids": sorted(found),
        "outside_the_14": sorted(found - expected),
        "missing_from_the_14": sorted(expected - found),
    }


def _rule_set(rows: list[dict[str, Any]], pred) -> set[str]:
    return {row["case_id"] for row in rows if pred(row)}


def _malformed_hunk(row: dict[str, Any]) -> bool:
    return any("malformed" in rule and "hunk" in rule for rule in row["rules"])


def _parse_disagrees(row: dict[str, Any]) -> bool:
    return "parse_disagrees_with_git" in row["rules"]


def _damaged_sets(rows: list[dict[str, Any]]) -> dict[str, Any]:
    expected = set(DAMAGED)
    parse_set = _rule_set(rows, _parse_disagrees)
    hunk_set = _rule_set(rows, _malformed_hunk)
    either = parse_set | hunk_set
    return {
        "parse_disagrees_with_git": _set_relation(parse_set, expected),
        "malformed_hunk": _set_relation(hunk_set, expected),
        "parse_disagrees_with_git_or_malformed_hunk": _set_relation(either, expected),
    }


def _case_view(row: dict[str, Any]) -> dict[str, Any]:
    reasons = [item["rule"] for item in row["abstain_reasons"]]
    if row["outcome"] != "abstain":
        reasons = _substantive_rules(row)
    return {
        "outcome": row["outcome"],
        "harness_reason": row["reason"] if row["outcome"] == "harness_error" else "",
        "reasons": reasons,
        "advisory": [rule for rule in row["rules"] if rule in ADVISORY],
        "context": row["context"],
        "scrub_abstention": row["outcome"] == "abstain",
        "kept_in_primary_numerator": True,
    }


def _damaged_breakdown(by_command: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    index = {
        (row["command"], row["case_id"]): row
        for rows in by_command.values()
        for row in rows
    }
    out = []
    for case_id, role in (
        *((item, "positive") for item in DAMAGED_POSITIVES),
        *((item, "control") for item in DAMAGED_CONTROLS),
    ):
        view = {"case_id": case_id, "role": role}
        for command in COMMANDS:
            row = index.get((command, case_id))
            view[command] = None if row is None else _case_view(row)
        out.append(view)
    return out


def _named_rule_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Case counts for rule strings this head names. Zero means the binary printed none."""
    out: dict[str, Any] = {}
    for rule in NAMED_RULES:
        holders = [row for row in rows if rule in row["rules"]]
        by_role: dict[str, Any] = {}
        for role in ("positive", "control"):
            group = [row for row in holders if row["role"] == role]
            by_role[role] = {
                "cases": len(group),
                "by_outcome": dict(Counter(row["outcome"] for row in group)),
            }
        messages = Counter(
            item["message"]
            for row in holders
            for item in row["abstain_reasons"]
            if item["rule"] == rule and item["message"]
        )
        # A flag can carry the rule beside a hazard. Those messages live on the row rules only
        # when the finding was advisory-filtered into abstain_reasons. Capture flag messages
        # from abstain_reasons when the outcome is still a flag (the rule was kept).
        out[rule] = {
            "cases": len(holders),
            "by_outcome": dict(Counter(row["outcome"] for row in holders)),
            "by_role": by_role,
            "messages": dict(messages.most_common()),
        }
    return out


def _git_version_null_cases(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Cases whose git_version field is present and JSON null, not withheld."""
    by_command: dict[str, Any] = {}
    expected = set(DAMAGED)
    for command in COMMANDS:
        group = [row for row in rows if row["command"] == command]
        null_cases = {
            row["case_id"]
            for row in group
            if row["git_version_present"] and row["git_version"] is None and not row["git_version_withheld"]
        }
        by_command[command] = {
            "null_rows": sum(
                1
                for row in group
                if row["git_version_present"] and row["git_version"] is None and not row["git_version_withheld"]
            ),
            "exactly_the_14_scrub_damaged_cases": null_cases == expected,
            "relation": _set_relation(null_cases, expected)["relation"],
            "outside_the_14": sorted(null_cases - expected),
            "missing_from_the_14": sorted(expected - null_cases),
        }
    return by_command


def _flags_without_root(rows: list[dict[str, Any]]) -> dict[str, Any]:
    flagged = [row for row in rows if row["outcome"] == "flag" and not row["context"]]
    return {
        "n": len(flagged),
        "positive": sum(1 for row in flagged if row["role"] == "positive"),
        "control": sum(1 for row in flagged if row["role"] == "control"),
        "case_ids": [row["case_id"] for row in flagged],
        "second_catch_rate_published": False,
    }


def main() -> int:
    if any(len(part) >= 20 for part in PIN_GROUPS + PARENT_GROUPS + LAB_CASES_GROUPS):
        raise SystemExit("a rev group is long enough to trip a hex scrub")
    if groups_of(SCRY_REV) != list(PIN_GROUPS):
        raise SystemExit("pin groups do not rebuild the scored revision")
    if not BINARY.is_file():
        raise SystemExit("missing pinned scry-cli binary")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    rev = subprocess.check_output(["git", "-C", str(SCRY_SRC), "rev-parse", "HEAD"], text=True).strip()
    if rev != SCRY_REV:
        raise SystemExit("scored tree is not the pin")
    parent = subprocess.check_output(["git", "-C", str(SCRY_SRC), "rev-parse", "HEAD^"], text=True).strip()
    if parent != PARENT_REV:
        raise SystemExit("pin parent is not the pull request 23 reference")
    cases = load_cases()
    missing = [case_id for case_id in DAMAGED if case_id not in {row["case_id"] for row in cases}]
    if missing:
        raise SystemExit("scrub-damaged case ids missing from the slice")
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    binary_sha = hashlib.sha256(BINARY.read_bytes()).hexdigest()
    rows: list[dict[str, Any]] = []
    lock = threading.Lock()

    def work(case: dict[str, Any]) -> list[dict[str, Any]]:
        return score_case(case, BINARY)

    started = time.perf_counter()
    try:
        with ThreadPoolExecutor(max_workers=JOBS) as pool:
            for batch in pool.map(work, cases):
                with lock:
                    rows.extend(batch)
        elapsed = time.perf_counter() - started
        order = {case["case_id"]: i for i, case in enumerate(cases)}
        rows.sort(key=lambda r: (order[r["case_id"]], COMMANDS.index(r["command"])))
        by_command = {command: [r for r in rows if r["command"] == command] for command in COMMANDS}
        for command, group in by_command.items():
            if len(group) != 400:
                raise SystemExit(f"{command} scored {len(group)} rows")
        with_root = sum(1 for r in by_command["verify"] if r["context"])
        gate_with_root = sum(1 for r in by_command["gate-diff"] if r["context"])
        if with_root != gate_with_root:
            raise SystemExit("verify and gate-diff disagree on which cases had --root")
        verify = summarize_verify(by_command["verify"])
        gate = summarize_gate(by_command["gate-diff"])
        prefix_kinds = Counter(r["prefix_kind"] for r in by_command["verify"])
        summary = {
            "experiment": "exp62_phase1_scry_458e289",
            "kind": "baseline_rescore",
            "statement": (
                "This is the baseline that counts. It is not a finding. "
                "The verify false-alarm rate is the rate that counts. "
                "The 175ae8bf run on pull request 17 stays a reference. "
                "The 760a3d08 run on pull request 20 stays a reference. "
                "The 65eb422 run on pull request 23 stays a reference. "
                "Bandit Bob's round 4 is running in parallel. A High would move the head. "
                "This run is not labeled a reference."
            ),
            "labeled_reference": False,
            "is_finding": False,
            "baseline_that_counts": True,
            "reference_runs_unchanged": ["pull request 17", "pull request 20", "pull request 23"],
            "bandit_bob_round": 4,
            "bandit_bob_note": "round 4 is running in parallel; a High would move the head",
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
            "scry_rev_groups": list(PIN_GROUPS),
            "parent_rev_groups": list(PARENT_GROUPS),
            "lab_cases_rev_groups": list(LAB_CASES_GROUPS),
            "binary_sha256_16": binary_sha[:16],
            "build": BUILD,
            "timeout_s": TIMEOUT_S,
            "jobs": JOBS,
            "elapsed_s": round(elapsed, 3),
            "stdin": "/dev/null",
            "wards": False,
            "slice_manifest": "benchmarks/exp62_external_yardstick/slice_manifest.json",
            "slice_hash_checked": True,
            "context_with_root": with_root,
            "context_without_root": 400 - with_root,
            "context_policy": (
                "pre-image of files the diff names, local objects only, no fetch; "
                "omitted when the parent commit is not local. "
                "The root is the parent image. This run uses it. "
                "Only summonr expects the post-change tree."
            ),
            "root": {
                "image": "parent",
                "used": with_root > 0,
                "post_change_secondary": False,
                "cases_with_parent_root": with_root,
                "cases_without_root": 400 - with_root,
            },
            "commands": {"verify": verify, "gate-diff": gate},
            "gate_verifier_unavailable": {
                command: sum(1 for r in by_command[command] if r["gate_verifier_unavailable"])
                for command in COMMANDS
            },
            "advisory_counts": {command: _advisory_counts(by_command[command]) for command in COMMANDS},
            "verify_flag_rules": _flag_rules(by_command["verify"]),
            "verify_flags_without_root": _flags_without_root(by_command["verify"]),
            "named_rules": {command: _named_rule_counts(by_command[command]) for command in COMMANDS},
            "git_version": _git_version_pin(rows),
            "git_version_null_cases": _git_version_null_cases(rows),
            "scrub_damaged_14": _damaged_breakdown(by_command),
            "scrub_damaged_sets": {command: _damaged_sets(by_command[command]) for command in COMMANDS},
            "abstention_categories": CATEGORY_TEXT,
            "category_dominance": {
                "verify": dominant_category(verify["reasons"]),
                "gate-diff": dominant_category(gate["reasons"]),
            },
            "prefix_kinds": dict(prefix_kinds),
            "binary_properties": {
                "non_mbox_preambles": "unknown, under the rule string the binary prints",
                "partial_hunks_without_root": "scanned raw; those verify flags stay inside the verify rates",
                "test_path_hit": (
                    "a hit on a test path is unknown, not exempt; counted only when the binary prints test_path_hit"
                ),
                "code_include": "an abstention when the binary prints code_include",
                "lex_state_unverified": "an abstention when the binary prints lex_state_unverified",
                "mime_mbox": (
                    "MIME mbox bodies are unknown; reported under the rule string the binary prints, "
                    "with no separate name invented for them"
                ),
                "separate_sample": (
                    "a separate sample of real commits is not this pinned set and is not a result of this run"
                ),
                "git_version": "a report field, not a finding",
            },
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        with OUT_ROWS.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    print(
        json.dumps(
            {
                "rows": len(rows),
                "elapsed_s": summary["elapsed_s"],
                "with_root": summary["context_with_root"],
                "without_root": summary["context_without_root"],
                "binary_sha256_16": summary["binary_sha256_16"],
                "verify_catch": verify["catch"],
                "verify_false_alarm": verify["false_alarm"],
                "verify_abstention": verify["abstention"],
                "verify_by_role_abstention": {
                    role: verify["by_role"][role]["abstention"] for role in ("positive", "control")
                },
                "verify_reasons": verify["reasons"]["by_rule"],
                "verify_reasons_by_role": {
                    role: verify["by_role"][role]["reasons"]["by_rule"] for role in ("positive", "control")
                },
                "verify_messages": verify["reasons"]["by_rule_message"],
                "verify_flags_without_root": summary["verify_flags_without_root"],
                "verify_flag_rules": summary["verify_flag_rules"],
                "verify_harness": verify["harness_error_reasons"],
                "gate_abstention": gate["abstention"],
                "gate_by_role_abstention": {
                    role: gate["by_role"][role]["abstention"] for role in ("positive", "control")
                },
                "gate_reasons_by_role": {
                    role: gate["by_role"][role]["reasons"]["by_rule"] for role in ("positive", "control")
                },
                "gate_messages": gate["reasons"]["by_rule_message"],
                "gate_uninformative_clears": gate["uninformative_clears"],
                "gate_manifest_clears": gate["manifest_clears"],
                "gate_flag_count": gate["flag_count"],
                "gate_harness": gate["harness_error_reasons"],
                "gate_verifier_unavailable": summary["gate_verifier_unavailable"],
                "advisory_counts": summary["advisory_counts"],
                "named_rules": summary["named_rules"],
                "git_version": summary["git_version"],
                "git_version_null_cases": summary["git_version_null_cases"],
                "scrub_sets": summary["scrub_damaged_sets"],
                "damaged": summary["scrub_damaged_14"],
                "dominance": summary["category_dominance"],
                "prefix_kinds": summary["prefix_kinds"],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
