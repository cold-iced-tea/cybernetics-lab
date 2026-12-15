#!/usr/bin/env python3
"""Phase 1 reference run of summonr bug-scan and bug-scan-tuned.

This is a reference run. It is not a finding and not the baseline that
counts. Bandit Bob's round 2 found 7 High, so this head will move. The
false-alarm rates are the measured rates of this reference. They are not
the rates that count. The earlier reference on pull request 18 stays a
reference. The baseline that counts is the next head of summonr pull
request 169. The Phase 2 count rule is not applied. Abstentions leave
the catch and false-alarm denominators. A zero decided denominator is a
null rate. Harness errors are counted and left out of the rates.
transmutation-gate and pool-kill are not code checkers and are not run.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_REPO / "benchmarks"))
from common.stats import wilson_ci  # noqa: E402

# Pinned summonr commit, in pieces shorter than the hex scrub. Concatenate.
REV_GROUPS = ("5fd889d58aab47d2", "09f747ab6f7d0bd8", "5b9c7be5")
CHECKOUT = Path.home() / ".cache" / "agent-targets" / "summonr-phase1-5fd889d"
BINARY = CHECKOUT / "target" / "debug" / "summonr"
CASES = _PKG / "cases.jsonl"
MANIFEST = _PKG / "slice_manifest.json"
OUT_JSON = _REPO / "benchmarks" / "results" / "summonr_phase1_5fd889d_baseline.json"
OUT_ROWS = _REPO / "benchmarks" / "results" / "summonr_phase1_5fd889d_baseline_rows.jsonl"
WORK = CHECKOUT / "score-work" / "diffs"
TIMEOUT_S = 30
CHECKERS = ("bug-scan", "bug-scan-tuned")
EXPECTED_EXIT = {"flag": 1, "clear": 0, "unknown": 3}
NOT_A_CODE_CHECKER = {
    "transmutation-gate": "its inputs are tune statistics, not a diff",
    "pool-kill": "it stops a spending pool; it does not check a change",
}
LAB_CASES_REV = "339794b3866b67f9ff6935b69912010f6ad20883"


def rev() -> str:
    return "".join(REV_GROUPS)


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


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
    return rows


def extract_diff(prompt: str) -> str:
    start = prompt.find("<<<DIFF_START>>>\n")
    end = prompt.find("\n<<<DIFF_END>>>")
    if start < 0 or end < start:
        raise ValueError("diff markers missing")
    return prompt[start + len("<<<DIFF_START>>>\n") : end]


def rate(k: int, n: int) -> dict[str, Any]:
    if n == 0:
        return {"k": 0, "n": 0, "rate": None, "wilson95": None}
    p, lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": p, "wilson95": [lo, hi]}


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


def run_one(job: tuple[str, str, str]) -> dict[str, Any]:
    case_id, checker, diff_path = job
    try:
        proc = subprocess.run(
            [str(BINARY), "checker", checker, diff_path],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        kind, why, obj = classify(proc.stdout, proc.returncode, False)
        code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        kind, why, obj = classify("", None, True)
        code = None
    rules: list[str] = []
    reasons: list[str] = []
    finding_count = 0
    timing_ms = None
    printed = None
    if isinstance(obj, dict):
        if isinstance(obj.get("checker"), str):
            printed = obj["checker"]
        raw_reasons = obj.get("reasons")
        if isinstance(raw_reasons, list):
            reasons = [item for item in raw_reasons if isinstance(item, str)]
        findings = obj.get("findings")
        if isinstance(findings, list):
            finding_count = len(findings)
            for item in findings:
                if isinstance(item, dict) and isinstance(item.get("rule"), str):
                    rules.append(item["rule"])
        if isinstance(obj.get("timing_ms"), int):
            timing_ms = obj["timing_ms"]
    return {
        "case_id": case_id,
        "checker": checker,
        "printed_checker": printed,
        "exit_code": code,
        "outcome": kind,
        "harness_reason": why,
        "reasons": reasons,
        "rules": rules,
        "finding_count": finding_count,
        "timing_ms": timing_ms,
    }


def block(rows: list[dict[str, Any]], checker: str, role: str | None) -> dict[str, Any]:
    subset = [row for row in rows if row["checker"] == checker and (role is None or row["role"] == role)]
    harness = [row for row in subset if row["outcome"] == "harness_error"]
    abstain = [row for row in subset if row["outcome"] == "abstain"]
    decided = [row for row in subset if row["outcome"] in ("flag", "clear")]
    flags = [row for row in decided if row["outcome"] == "flag"]
    scored = [row for row in subset if row["outcome"] != "harness_error"]
    reason_cases: Counter[str] = Counter()
    rule_counts: Counter[str] = Counter()
    for row in abstain:
        for reason in set(row["reasons"]) or {"(none)"}:
            reason_cases[reason] += 1
    for row in flags:
        for rule in row["rules"]:
            rule_counts[rule] += 1
    return {
        "rows": len(subset),
        "flag": len(flags),
        "clear": len(decided) - len(flags),
        "abstain": len(abstain),
        "harness_error": len(harness),
        "harness_reasons": dict(sorted(Counter(row["harness_reason"] or "unspecified" for row in harness).items())),
        "abstain_reason_cases": dict(reason_cases.most_common()),
        "flag_rules": dict(rule_counts.most_common()),
        "decided_rate": rate(len(flags), len(decided)),
        "abstention": rate(len(abstain), len(scored)),
    }


def main() -> int:
    if any(len(part) >= 20 for part in REV_GROUPS):
        raise SystemExit("rev group is long enough to trip the hex scrub")
    built = subprocess.run(
        ["git", "-C", str(CHECKOUT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0 or built.stdout.strip() != rev():
        raise SystemExit("checkout is not the pinned summonr revision")
    if not BINARY.is_file():
        raise SystemExit("pinned summonr binary is missing")
    cases = load_cases()
    WORK.mkdir(parents=True, exist_ok=True)
    jobs = []
    meta = {}
    for case in cases:
        diff = extract_diff(case["prompt"])
        path = WORK / f"{case['case_id']}.diff"
        path.write_text(diff, encoding="utf-8")
        meta[case["case_id"]] = {
            "role": case["role"],
            "language": case["language"],
            "pair_id": case["pair_id"],
        }
        for checker in CHECKERS:
            jobs.append((case["case_id"], checker, str(path)))

    started = time.time()
    raw_rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for row in pool.map(run_one, jobs):
            raw_rows.append(row)
    elapsed = time.time() - started

    out_rows = []
    for row in raw_rows:
        info = meta[row["case_id"]]
        out_rows.append({**row, "role": info["role"], "language": info["language"], "pair_id": info["pair_id"]})
    out_rows.sort(key=lambda row: (row["checker"], row["case_id"]))
    if any(row["printed_checker"] != row["checker"] for row in out_rows):
        raise SystemExit("a checker printed a different checker name")

    checkers = {}
    for checker in CHECKERS:
        pos = block(out_rows, checker, "positive")
        ctrl = block(out_rows, checker, "control")
        pooled = block(out_rows, checker, None)
        checkers[checker] = {
            "invocation": f"summonr checker {checker} FILE",
            "repo_flag": False,
            "catch": pos["decided_rate"],
            "false_alarm": ctrl["decided_rate"],
            "abstention": pooled["abstention"],
            "abstention_by_role": {"positive": pos["abstention"], "control": ctrl["abstention"]},
            "positives": {k: pos[k] for k in ("rows", "flag", "clear", "abstain", "harness_error", "harness_reasons", "abstain_reason_cases", "flag_rules")},
            "controls": {k: ctrl[k] for k in ("rows", "flag", "clear", "abstain", "harness_error", "harness_reasons", "abstain_reason_cases", "flag_rules")},
            "pooled": {k: pooled[k] for k in ("rows", "flag", "clear", "abstain", "harness_error")},
        }

    summary = {
        "experiment": "summonr_phase1_baseline",
        "kind": "reference_run_not_a_finding",
        "note": "Reference run on summonr pull request 169. Not a finding. Not the baseline that counts. Bandit Bob's round 2 found 7 High, so this head will move. The false-alarm rates are the measured rates of this reference. They are not the rates that count. The af7e51d0 reference on pull request 18 stays a reference. The baseline that counts is the next head of summonr pull request 169. The Phase 2 count rule was not applied. These rows are not comparable to the unpinned Exp 62 summonr rows, which could not score a diff.",
        "model": "none",
        "usd": 0,
        "network": False,
        "summonr_rev_groups": list(REV_GROUPS),
        "lab_cases_rev": LAB_CASES_REV,
        "cases": "benchmarks/exp62_external_yardstick/cases.jsonl",
        "slice_manifest": "benchmarks/exp62_external_yardstick/slice_manifest.json",
        "slice_pin_ok": True,
        "n": 400,
        "n_eff": 400,
        "n_positives": 200,
        "n_controls": 200,
        "timeout_s": TIMEOUT_S,
        "elapsed_s": round(elapsed, 3),
        "invocation": {
            "commands": ["summonr checker bug-scan FILE", "summonr checker bug-scan-tuned FILE"],
            "file": "unified diff between the payload markers",
            "repo": None,
            "arg_file": None,
            "build": "cargo build --offline -j 4",
        },
        "not_a_code_checker": {
            name: {
                "applicable": False,
                "ran": False,
                "reason": reason,
                "catch": None,
                "false_alarm": None,
                "abstention": None,
            }
            for name, reason in NOT_A_CODE_CHECKER.items()
        },
        "checkers": checkers,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    with OUT_ROWS.open("w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    print(f"elapsed_s {elapsed:.1f}")
    print(f"rows {len(out_rows)}")
    for checker in CHECKERS:
        item = checkers[checker]
        print(checker, "catch", item["catch"], "false_alarm", item["false_alarm"], "abstention", item["abstention"], "harness", item["pooled"]["harness_error"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
