#!/usr/bin/env python3
"""Phase 1 reference run of leyline taint and leyline flow.

This is a reference run. It is not a finding and not the baseline that
counts. Bandit Bob found 5 High, so this head will move. The false-alarm
rates are the measured rates of this reference. They are not the rates
that count. The baseline that counts is the next head of leyline pull
request 9. This run's root is the parent image. Each row's root_revision
is the parent commit of the mined commit. There is no post-image pass.
The Phase 2 count rule is not applied. These rates are not comparable
to the unpinned Exp 62 leyline rows. Abstentions leave the catch and
false-alarm denominators. A zero decided denominator is a null rate.
Harness errors are counted and left out of the rates.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "benchmarks"))
from common.stats import wilson_ci  # noqa: E402

# Pinned leyline commit, in pieces shorter than the hex scrub. Concatenate.
REV_GROUPS = ("3fef5a9b8d202cfd", "c597bdd6fa9da96e", "06b81d0d")
RESULT_KIND = "reference_run_not_a_finding"
RESULT_NOTE = (
    "Reference run on leyline pull request 9. Not a finding. Not the baseline that counts. "
    "Bandit Bob found 5 High, so this head will move. The false-alarm rates are the measured "
    "rates of this reference. They are not the rates that count. The baseline that counts is "
    "the next head of leyline pull request 9. This run's root is the parent image. Each row's "
    "root_revision is the parent commit of the mined commit, the tree supplied as --root. "
    "There is no post-image pass. This binary does not check the root by git blob id. "
    "The Phase 2 count rule was not applied. These rows are not comparable to the unpinned "
    "Exp 62 leyline_taint or leyline_flow rows."
)
ROOT_IMAGE = "parent"
ROOT_TEXT = (
    "parent image: detached checkout of the parent commit of the mined commit. "
    "No post-image pass."
)
CACHE = Path.home() / ".cache" / "agent-targets" / "leyline-phase1-3fef5a9"
CHECKOUT = CACHE / "src"
BINARY = CACHE / "target" / "release" / "leyline"
YARDSTICK = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
ROOTS = CACHE / "roots"
SCRATCH = CACHE / "scratch"
WORK = CACHE / "score-work"
DIFFS = WORK / "diffs"
DONE = WORK / "done"
CASES = _PKG / "cases.jsonl"
MANIFEST = _PKG / "slice_manifest.json"
OUT_JSON = _REPO / "benchmarks" / "results" / "leyline_phase1_3fef5a9_baseline.json"
OUT_ROWS = _REPO / "benchmarks" / "results" / "leyline_phase1_3fef5a9_baseline_rows.jsonl"
TIMEOUT_S = 90
INDEX_DEADLINE_S = 60
CHECKERS = ("taint", "flow")
EXPECTED_EXIT = {"flag": 1, "clear": 0, "unknown": 3}
PRINTED = {"taint": "leyline-taint", "flow": "leyline-flow"}
ADVISORY = frozenset(
    {
        "non_code_files_ignored",
        "neighbour_names_ambiguous",
        "neighbour_files_too_large",
        "git_crosscheck_skipped",
    }
)
HAZARD = frozenset({"new_quarantine", "new_tainted_edge", "new_tainted_flow"})
NOT_A_REASON = frozenset({"findings_truncated"})
LAB_CASES_REV = "339794b3866b67f9ff6935b69912010f6ad20883"
MAX_WORKERS = 4
SCRUB_DAMAGED = (
    "ysd4032fac0f598510",
    "ysf151e75fa4db3a55",
    "ysecc83af3d993a117",
    "ys5f962b996835f4b0",
    "ys2e4a5541593eba13",
    "ysfab9ca69aae8fe53",
    "ys9c148bb186a03540",
    "ys93a3b2c002cc5ac4",
    "yse947a30812717072",
    "ys76545c0c5742a6de",
    "ys7414ef9ad58dffc2",
    "ys44e332372c50e6f6",
    "ys44adc95a0091f33e",
    "yse2c031ed947d4a3a",
)
_print_lock = threading.Lock()
_fatal = {"msg": None}
_fatal_lock = threading.Lock()


def rev() -> str:
    return "".join(REV_GROUPS)


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def extract_diff(prompt: str) -> str:
    """Stored diff between the markers, including its own trailing newline.

    The summonr scorer searches for the newline that introduces the end
    marker and therefore drops the diff's last byte. The stored digest
    includes that byte. This slice is the text between the markers, and
    the file is written with no further newline.
    """
    start = prompt.find("<<<DIFF_START>>>\n")
    end = prompt.find("<<<DIFF_END>>>")
    if start < 0 or end < start:
        raise ValueError("diff markers missing")
    return prompt[start + len("<<<DIFF_START>>>\n") : end]


def fmt_rate(k: int, n: int) -> str:
    """One decimal, or two when the percent is exact at hundredths (6.25%)."""
    if n == 0:
        return "null"
    hundred = Fraction(100 * k, n)
    if hundred.denominator == 1:
        return f"{int(hundred)}.0%"
    if (hundred * 10).denominator == 1:
        return f"{float(hundred):.1f}%"
    if (hundred * 100).denominator == 1:
        return f"{float(hundred):.2f}%"
    return f"{float(hundred):.1f}%"


def fmt_bound(x: float) -> str:
    return f"{x * 100:.1f}%"


def _self_test_rounding() -> None:
    """Entry 066 published these figures from the same Wilson function."""
    expect = {
        (50, 189): ("26.5%", "20.7%", "33.2%"),
        (25, 400): ("6.25%", "4.3%", "9.1%"),
        (29, 400): ("7.25%", "5.1%", "10.2%"),
        (11, 200): ("5.5%", "3.1%", "9.6%"),
        (1, 1): ("100.0%", "20.7%", "100.0%"),
        (0, 2): ("0.0%", "0.0%", "65.8%"),
    }
    for (k, n), (rate, lo, hi) in expect.items():
        if fmt_rate(k, n) != rate:
            raise SystemExit(f"rate format drifted for {k}/{n}")
        _p, got_lo, got_hi = wilson_ci(k, n)
        if fmt_bound(got_lo) != lo or fmt_bound(got_hi) != hi:
            raise SystemExit(f"wilson format drifted for {k}/{n}")


def load_cases() -> list[dict[str, Any]]:
    rows = [json.loads(ln) for ln in CASES.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != 400:
        raise SystemExit(f"expected 400 cases, found {len(rows)}")
    roles = Counter(row["role"] for row in rows)
    if roles["positive"] != 200 or roles["control"] != 200:
        raise SystemExit(f"expected 200/200, found {dict(roles)}")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    pinned = {item["id"]: item["sha256_32"] for item in manifest["items"]}
    if len(pinned) != 400:
        raise SystemExit(f"manifest has {len(pinned)} items")
    for row in rows:
        digest = hashlib.sha256(canonical(row)).hexdigest()[:32]
        if pinned.get(row["case_id"]) != digest:
            raise SystemExit(f"slice mismatch for {row['case_id']}")
    damaged = set(SCRUB_DAMAGED)
    present = {row["case_id"] for row in rows}
    if not damaged <= present:
        raise SystemExit("a scrub-damaged case id is not in the slice")
    return rows


def pin_check() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO / "bin" / "check_clean_slice.py"), "check", str(_PKG / "prereg.json")],
        cwd=str(_REPO),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit("clean-slice pin check failed")


def assert_checkout() -> None:
    if any(len(part) >= 20 for part in REV_GROUPS):
        raise SystemExit("rev group is long enough to trip the hex scrub")
    built = subprocess.run(
        ["git", "-C", str(CHECKOUT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0 or built.stdout.strip() != rev():
        raise SystemExit("checkout is not the pinned leyline revision")
    if not BINARY.is_file():
        raise SystemExit("pinned leyline binary is missing")


def parent_of(repo: str, commit: str) -> str:
    src = YARDSTICK / repo.replace("/", "__")
    if not src.is_dir():
        raise SystemExit(f"yardstick clone missing for {repo}")
    got = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "--verify", f"{commit}^"],
        capture_output=True,
        text=True,
        check=False,
    )
    if got.returncode != 0 or len(got.stdout.strip()) != 40:
        raise SystemExit(f"parent missing for {repo}")
    head = subprocess.run(
        ["git", "-C", str(src), "cat-file", "-t", commit],
        capture_output=True,
        text=True,
        check=False,
    )
    if head.returncode != 0 or head.stdout.strip() != "commit":
        raise SystemExit(f"commit missing for {repo}")
    return got.stdout.strip()


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_ASKPASS", None)
    return env


def checker_env() -> dict[str, str]:
    env = git_env()
    env["LEYLINE_SCRATCH_DIR"] = str(SCRATCH)
    env["CARGO_NET_OFFLINE"] = "true"
    for key in list(env):
        if "proxy" in key.lower():
            env.pop(key, None)
    return env


def run_git(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=git_env(),
        stdin=subprocess.DEVNULL,
    )


def ensure_clone(repo: str) -> Path:
    src = YARDSTICK / repo.replace("/", "__")
    dest = ROOTS / repo.replace("/", "__")
    if (dest / ".git").exists():
        return dest
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    proc = run_git(["git", "clone", "--local", "--no-checkout", str(src), str(dest)], 180)
    if proc.returncode != 0:
        raise RuntimeError(f"local clone failed for {repo}")
    return dest


def checkout_parent(dest: Path, parent: str) -> None:
    proc = run_git(["git", "-C", str(dest), "checkout", "-f", "--detach", parent], 180)
    if proc.returncode != 0:
        raise RuntimeError("detached parent checkout failed")
    got = run_git(["git", "-C", str(dest), "rev-parse", "HEAD"], 30)
    if got.returncode != 0 or got.stdout.strip() != parent:
        raise RuntimeError("detached checkout is not the parent")


def classify(stdout: str, code: int | None, timed_out: bool) -> tuple[str, str | None, dict | None]:
    if timed_out:
        return "harness_error", "timeout", None
    if code == 2:
        return "harness_error", "exit_2", None
    text = stdout.strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return "harness_error", "unparseable", None
    if not isinstance(obj, dict):
        return "harness_error", "unparseable", None
    verdict = obj.get("verdict")
    if not isinstance(verdict, str) or verdict not in EXPECTED_EXIT:
        return "harness_error", "unparseable", obj
    if EXPECTED_EXIT[verdict] != code:
        return "harness_error", "verdict_exit_disagree", obj
    if verdict == "unknown":
        return "abstain", None, obj
    return verdict, None, obj


def rules_of(obj: dict | None) -> tuple[list[str], list[str], str | None, int]:
    if not isinstance(obj, dict):
        return [], [], None, 0
    printed = obj.get("checker") if isinstance(obj.get("checker"), str) else None
    advisory: list[str] = []
    other: list[str] = []
    advisory_n = 0
    findings = obj.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if not isinstance(item, dict):
                continue
            rule = item.get("rule")
            if not isinstance(rule, str) or not rule.replace("_", "").isalnum() or rule != rule.lower():
                continue
            if rule in NOT_A_REASON:
                continue
            if rule in ADVISORY:
                advisory.append(rule)
                advisory_n += 1
            else:
                other.append(rule)
    return sorted(set(other)), sorted(set(advisory)), printed, advisory_n


def run_checker(checker: str, diff_path: Path, root: Path) -> dict[str, Any]:
    cmd = [str(BINARY), checker, "--diff", str(diff_path), "--root", str(root)]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env=checker_env(),
    )
    try:
        out, _err = proc.communicate(timeout=TIMEOUT_S)
        kind, why, obj = classify(out, proc.returncode, False)
        code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        kind, why, obj = classify("", None, True)
        code = None
    other, advisory, printed, advisory_n = rules_of(obj)
    if kind != "harness_error" and printed != PRINTED[checker]:
        kind, why = "harness_error", "checker_name"
        other = []
        advisory = []
        advisory_n = 0
    reasons = other if kind == "abstain" else []
    flag_rules = [rule for rule in other if rule in HAZARD] if kind == "flag" else []
    accompanying = [rule for rule in other if rule not in HAZARD] if kind == "flag" else []
    return {
        "checker": checker,
        "exit_code": code,
        "outcome": kind,
        "harness_reason": why,
        "reasons": reasons,
        "advisory_rules": advisory,
        "advisory_findings": advisory_n,
        "flag_rules": flag_rules,
        "accompanying_rules": accompanying,
    }


def mark_fatal(message: str) -> None:
    with _fatal_lock:
        if _fatal["msg"] is None:
            _fatal["msg"] = message


def score_repo(repo: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    dest: Path | None = None
    try:
        if _fatal["msg"]:
            return rows
        dest = ensure_clone(repo)
        for case in cases:
            if _fatal["msg"]:
                break
            done_path = DONE / f"{case['case_id']}.json"
            if done_path.is_file():
                saved = json.loads(done_path.read_text(encoding="utf-8"))
                for item in saved:
                    item.setdefault("root_revision", case["parent"])
                rows.extend(saved)
                continue
            checkout_parent(dest, case["parent_resolved"])
            case_rows = []
            started = time.monotonic()
            for checker in CHECKERS:
                got = run_checker(checker, DIFFS / f"{case['case_id']}.diff", dest)
                case_rows.append(
                    {
                        "case_id": case["case_id"],
                        "checker": checker,
                        "role": case["role"],
                        "outcome": got["outcome"],
                        "exit_code": got["exit_code"],
                        "reasons": got["reasons"],
                        "advisory_rules": got["advisory_rules"],
                        "advisory_findings": got["advisory_findings"],
                        "harness_reason": got["harness_reason"],
                        "flag_rules": got["flag_rules"],
                        "accompanying_rules": got["accompanying_rules"],
                        "root_revision": case["parent"],
                    }
                )
            done_path.write_text(json.dumps(case_rows) + "\n", encoding="utf-8")
            rows.extend(case_rows)
            elapsed = time.monotonic() - started
            brief = " ".join(f"{row['checker']}={row['outcome']}" for row in case_rows)
            with _print_lock:
                print(f"done {case['case_id']} {case['role']} {brief} {elapsed:.1f}s", flush=True)
    except Exception as exc:
        mark_fatal(f"{repo}: {exc.__class__.__name__}")
    finally:
        if dest is not None and dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
    return rows


def rate(k: int, n: int) -> dict[str, Any]:
    if n == 0:
        return {"k": 0, "n": 0, "rate": None, "wilson95": None}
    p, lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": p, "wilson95": [lo, hi]}


def block(rows: list[dict[str, Any]], checker: str, role: str | None) -> dict[str, Any]:
    subset = [row for row in rows if row["checker"] == checker and (role is None or row["role"] == role)]
    harness = [row for row in subset if row["outcome"] == "harness_error"]
    abstain = [row for row in subset if row["outcome"] == "abstain"]
    decided = [row for row in subset if row["outcome"] in ("flag", "clear")]
    flags = [row for row in decided if row["outcome"] == "flag"]
    scored = [row for row in subset if row["outcome"] != "harness_error"]
    reason_cases: Counter[str] = Counter()
    advisory_cases: Counter[str] = Counter()
    advisory_findings = 0
    flag_rules: Counter[str] = Counter()
    for row in abstain:
        for reason in row["reasons"] or ["(none)"]:
            reason_cases[reason] += 1
    for row in subset:
        advisory_findings += int(row.get("advisory_findings", len(row["advisory_rules"])))
        for rule in set(row["advisory_rules"]):
            advisory_cases[rule] += 1
    for row in flags:
        for rule in row["flag_rules"]:
            flag_rules[rule] += 1
    return {
        "rows": len(subset),
        "flag": len(flags),
        "clear": len(decided) - len(flags),
        "abstain": len(abstain),
        "harness_error": len(harness),
        "harness_reasons": dict(sorted(Counter(row["harness_reason"] or "unspecified" for row in harness).items())),
        "abstain_reason_cases": dict(reason_cases.most_common()),
        "advisory_case_counts": dict(advisory_cases.most_common()),
        "advisory_finding_count": advisory_findings,
        "flag_rules": dict(flag_rules.most_common()),
        "decided_rate": rate(len(flags), len(decided)),
        "abstention": rate(len(abstain), len(scored)),
    }


def malformed_ids(rows: list[dict[str, Any]], checker: str) -> list[str]:
    found = []
    for row in rows:
        if row["checker"] != checker or row["outcome"] != "abstain":
            continue
        if any(("malformed" in reason) or ("parse_disagrees" in reason) for reason in row["reasons"]):
            found.append(row["case_id"])
    return sorted(found)


def set_relation(found: list[str]) -> str:
    got = set(found)
    damaged = set(SCRUB_DAMAGED)
    if got == damaged:
        return "exactly_these_14"
    if got < damaged:
        return "subset"
    return "different_set"


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "advisory_rules": row["advisory_rules"],
        "case_id": row["case_id"],
        "checker": row["checker"],
        "exit_code": row["exit_code"],
        "harness_reason": row["harness_reason"],
        "outcome": row["outcome"],
        "reasons": row["reasons"],
        "role": row["role"],
        "root_revision": row["root_revision"],
    }


def scrub_breakdown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {(row["case_id"], row["checker"]): row for row in rows}
    out = []
    for case_id in SCRUB_DAMAGED:
        for checker in CHECKERS:
            row = by_id[(case_id, checker)]
            out.append(public_row(row))
    return out


def prepare_inputs(cases: list[dict[str, Any]]) -> None:
    DIFFS.mkdir(parents=True, exist_ok=True)
    DONE.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    ROOTS.mkdir(parents=True, exist_ok=True)
    for case in cases:
        diff = extract_diff(case["prompt"])
        digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:32]
        if digest != case["diff_sha256_32"]:
            raise SystemExit(f"extracted diff does not match the stored digest for {case['case_id']}")
        path = DIFFS / f"{case['case_id']}.diff"
        path.write_text(diff, encoding="utf-8")
        case["parent_resolved"] = parent_of(case["repo"], case["commit"])
        if case["parent_resolved"] != case["parent"]:
            raise SystemExit(f"resolved parent disagrees with the stored parent for {case['case_id']}")


def cleanup_runtime() -> None:
    if ROOTS.exists():
        shutil.rmtree(ROOTS, ignore_errors=True)
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH, ignore_errors=True)


def main() -> int:
    _self_test_rounding()
    assert_checkout()
    pin_check()
    cases = load_cases()
    prepare_inputs(cases)
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        by_repo[case["repo"]].append(case)
    started = time.time()
    raw_rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(score_repo, repo, by_repo[repo]) for repo in sorted(by_repo)]
        for future in as_completed(futures):
            raw_rows.extend(future.result())
    elapsed = time.time() - started
    if _fatal["msg"]:
        print(f"fatal {_fatal['msg']}", flush=True)
        return 1
    if len(raw_rows) != 800:
        print(f"expected 800 rows, found {len(raw_rows)}", flush=True)
        return 1
    out_rows = sorted(raw_rows, key=lambda row: (row["checker"], row["case_id"]))
    seen = {(row["case_id"], row["checker"]) for row in out_rows}
    if len(seen) != 800:
        print("duplicate case rows", flush=True)
        return 1

    checkers = {}
    for checker in CHECKERS:
        pos = block(out_rows, checker, "positive")
        ctrl = block(out_rows, checker, "control")
        pooled = block(out_rows, checker, None)
        found = malformed_ids(out_rows, checker)
        keep = ("rows", "flag", "clear", "abstain", "harness_error", "harness_reasons", "abstain_reason_cases", "advisory_case_counts", "advisory_finding_count", "flag_rules")
        checkers[checker] = {
            "command": f"leyline {checker} --diff FILE --root ROOT",
            "catch": pos["decided_rate"],
            "false_alarm": ctrl["decided_rate"],
            "abstention": pooled["abstention"],
            "abstention_by_role": {"positive": pos["abstention"], "control": ctrl["abstention"]},
            "positives": {key: pos[key] for key in keep},
            "controls": {key: ctrl[key] for key in keep},
            "pooled": {key: pooled[key] for key in ("rows", "flag", "clear", "abstain", "harness_error", "harness_reasons", "advisory_case_counts", "advisory_finding_count")},
            "malformed_or_parse_disagrees": {
                "relation_to_14": set_relation(found),
                "case_ids": found,
                "n": len(found),
            },
        }

    summary = {
        "experiment": "leyline_phase1_baseline",
        "kind": RESULT_KIND,
        "note": RESULT_NOTE,
        "root_image": ROOT_IMAGE,
        "model": "none",
        "usd": 0,
        "network_during_checkers": False,
        "leyline_rev_groups": list(REV_GROUPS),
        "leyline_pr": 9,
        "leyline_branch": "feat/checkers-taint-flow-diff",
        "lab_cases_rev": LAB_CASES_REV,
        "cases": "benchmarks/exp62_external_yardstick/cases.jsonl",
        "slice_manifest": "benchmarks/exp62_external_yardstick/slice_manifest.json",
        "slice_pin_ok": True,
        "n": 400,
        "n_eff": 400,
        "n_positives": 200,
        "n_controls": 200,
        "harness_timeout_s": TIMEOUT_S,
        "index_deadline_s": INDEX_DEADLINE_S,
        "timeout_note": "Leyline's own index deadline is 60 seconds, and its own timeout returns unknown. That unknown is an abstention. The harness timeout is 90 seconds, so a checker that exits inside its own deadline is recorded, and a hung process is a harness error. Scry and summonr used 30 seconds because those checkers have no 60 second internal deadline.",
        "elapsed_s": round(elapsed, 3),
        "workers": MAX_WORKERS,
        "invocation": {
            "commands": ["leyline taint --diff FILE --root ROOT", "leyline flow --diff FILE --root ROOT"],
            "file": "unified diff between the payload markers, with no extra newline",
            "root": ROOT_TEXT,
            "stdin": "null",
            "build": "cargo build --release --locked --offline -j 4",
            "cargo_target_dir": "agent-targets/leyline-phase1-3fef5a9/target",
            "scratch_env": "LEYLINE_SCRATCH_DIR",
        },
        "scrub_damaged_14": {
            "kept_in_primary": True,
            "second_rate_published": False,
            "note": "These 14 stored diffs lost an added-line marker. An abstention on one of them came from the scrub. It stays in the primary abstention numerator and is not counted against leyline. A flag or a clear is reported as it happened. No corrected-set rate is published.",
            "cases": scrub_breakdown(out_rows),
        },
        "checkers": checkers,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    with OUT_ROWS.open("w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(public_row(row), sort_keys=True) + "\n")
    cleanup_runtime()
    if WORK.exists():
        shutil.rmtree(WORK, ignore_errors=True)
    print(f"elapsed_s {elapsed:.1f}", flush=True)
    for checker in CHECKERS:
        item = checkers[checker]
        print(
            checker,
            "catch",
            fmt_rate(item["catch"]["k"], item["catch"]["n"]) if item["catch"]["n"] else "null",
            item["catch"],
            "false_alarm",
            item["false_alarm"],
            "abstention",
            item["abstention"],
            "relation",
            item["malformed_or_parse_disagrees"]["relation_to_14"],
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
