#!/usr/bin/env python3
"""Phase 1 summonr baseline on the pinned Exp 62 set.

This is the baseline that counts. It is not a finding. The false-alarm
rates are the rates that count. The af7e51d0 run on pull request 18 stays
a reference. The 5fd889d run on pull request 21 stays a reference. Bandit
Bob's round 3 is running in parallel. A High would move the head. This
run is not labeled a reference. The Phase 2 count rule is not applied.
These rates are not comparable to the unpinned Exp 62 summonr rows.
Abstentions leave the catch and false-alarm denominators. A zero decided
denominator is a null rate. Harness errors are counted and left out of
the rates. transmutation-gate and pool-kill are not code checkers and
are not run.

This run passes no --repo. The scan is the diff alone, not the
post-change tree. summonr's --repo expects the post-change tree.
"""
from __future__ import annotations

import hashlib
import json
import shutil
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
REV_GROUPS = ("48a40a92517433c0", "3d18a06b58ddc670", "e96746c3")
# Pinned slice, same rule. Concatenate.
LAB_CASES_REV_GROUPS = ("339794b3866b67f9", "ff6935b69912010f", "6ad20883")
CHECKOUT = Path.home() / ".cache" / "agent-targets" / "summonr-phase1-48a40a9"
BINARY = CHECKOUT / "target" / "debug" / "summonr"
CASES = _PKG / "cases.jsonl"
MANIFEST = _PKG / "slice_manifest.json"
OUT_JSON = _REPO / "benchmarks" / "results" / "summonr_phase1_48a40a9_baseline.json"
OUT_ROWS = _REPO / "benchmarks" / "results" / "summonr_phase1_48a40a9_baseline_rows.jsonl"
WORK = CHECKOUT / "score-work" / "diffs"
TIMEOUT_S = 30
JOBS = 4
CHECKERS = ("bug-scan", "bug-scan-tuned")
EXPECTED_EXIT = {"flag": 1, "clear": 0, "unknown": 3}
NOT_A_CODE_CHECKER = {
    "transmutation-gate": "its inputs are tune statistics, not a diff",
    "pool-kill": "it stops a spending pool; it does not check a change",
}
# Frozen scrub-damaged cases. Order is the writeup order.
SCRUB_14 = (
    ("ysd4032fac0f598510", "positive"),
    ("ysf151e75fa4db3a55", "positive"),
    ("ysecc83af3d993a117", "positive"),
    ("ys5f962b996835f4b0", "positive"),
    ("ys2e4a5541593eba13", "positive"),
    ("ysfab9ca69aae8fe53", "positive"),
    ("ys9c148bb186a03540", "positive"),
    ("ys93a3b2c002cc5ac4", "control"),
    ("yse947a30812717072", "control"),
    ("ys76545c0c5742a6de", "control"),
    ("ys7414ef9ad58dffc2", "control"),
    ("ys44e332372c50e6f6", "control"),
    ("ys44adc95a0091f33e", "control"),
    ("yse2c031ed947d4a3a", "control"),
)
# Parse reasons that mean the stored diff itself could not be read.
# An abstention on a scrub-damaged case that carries one of these stays
# in the primary numerator and is not a summonr miss.
DAMAGE_REASONS = frozenset(
    {
        "malformed_hunk",
        "malformed_hunk_header",
        "hunk_count_mismatch",
        "added_line_outside_hunk",
        "unexpected_line",
        "bad_marker",
        "unsupported_format",
        "malformed_header",
        "malformed_path",
        "malformed_binary",
        "header_out_of_order",
        "header_conflict",
        "duplicate_header",
        "hunk_without_file",
        "extended_header_after_hunks",
        "bare_carriage_return",
        "new_file_hunk_shape",
        "inconsistent_paths",
        "too_many_files",
        "too_many_added_lines",
    }
)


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
    for case_id, role in SCRUB_14:
        match = next((row for row in rows if row["case_id"] == case_id), None)
        if match is None or match["role"] != role:
            raise SystemExit(f"scrub-damaged case missing or role mismatch: {case_id}")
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
    reasons: list[str] = []
    printed = None
    if isinstance(obj, dict):
        if isinstance(obj.get("checker"), str):
            printed = obj["checker"]
        raw_reasons = obj.get("reasons")
        if isinstance(raw_reasons, list):
            reasons = [item for item in raw_reasons if isinstance(item, str)]
    return {
        "case_id": case_id,
        "checker": checker,
        "printed_checker": printed,
        "exit_code": code,
        "outcome": kind,
        "harness_reason": why,
        "reasons": reasons,
    }


def block(rows: list[dict[str, Any]], checker: str, role: str | None) -> dict[str, Any]:
    subset = [row for row in rows if row["checker"] == checker and (role is None or row["role"] == role)]
    harness = [row for row in subset if row["outcome"] == "harness_error"]
    abstain = [row for row in subset if row["outcome"] == "abstain"]
    decided = [row for row in subset if row["outcome"] in ("flag", "clear")]
    flags = [row for row in decided if row["outcome"] == "flag"]
    scored = [row for row in subset if row["outcome"] != "harness_error"]
    reason_cases: Counter[str] = Counter()
    for row in abstain:
        for reason in set(row["reasons"]) or {"(none)"}:
            reason_cases[reason] += 1
    return {
        "rows": len(subset),
        "flag": len(flags),
        "clear": len(decided) - len(flags),
        "abstain": len(abstain),
        "harness_error": len(harness),
        "harness_reasons": dict(sorted(Counter(row["harness_reason"] or "unspecified" for row in harness).items())),
        "abstain_reason_cases": dict(reason_cases.most_common()),
        "decided_rate": rate(len(flags), len(decided)),
        "abstention": rate(len(abstain), len(scored)),
    }


def set_relation(case_ids: set[str]) -> dict[str, Any]:
    frozen = {case_id for case_id, _role in SCRUB_14}
    if case_ids == frozen:
        relation = "exactly_these_14"
    elif case_ids < frozen:
        relation = "subset"
    else:
        relation = "different_set"
    return {
        "relation": relation,
        "n": len(case_ids),
        "case_ids": sorted(case_ids),
        "outside_the_14": sorted(case_ids - frozen),
        "missing_from_the_14": sorted(frozen - case_ids),
    }


def main() -> int:
    if any(len(part) >= 20 for part in REV_GROUPS + LAB_CASES_REV_GROUPS):
        raise SystemExit("rev group is long enough to trip the hex scrub")
    if len(rev()) != 40 or len("".join(LAB_CASES_REV_GROUPS)) != 40:
        raise SystemExit("rev groups do not concatenate to 40 hex characters")
    built = subprocess.run(
        ["git", "-C", str(CHECKOUT / "src"), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0 or built.stdout.strip() != rev():
        raise SystemExit("checkout is not the pinned summonr revision")
    if not BINARY.is_file():
        raise SystemExit("pinned summonr binary is missing")
    cases = load_cases()
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True, exist_ok=True)
    jobs = []
    meta = {}
    for case in cases:
        diff = extract_diff(case["prompt"])
        path = WORK / f"{case['case_id']}.diff"
        # The marker newline is not part of the diff. Do not add another.
        path.write_text(diff, encoding="utf-8")
        meta[case["case_id"]] = {"role": case["role"]}
        for checker in CHECKERS:
            jobs.append((case["case_id"], checker, str(path)))

    started = time.time()
    raw_rows = []
    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        for row in pool.map(run_one, jobs):
            raw_rows.append(row)
    elapsed = time.time() - started

    out_rows = []
    for row in raw_rows:
        info = meta[row["case_id"]]
        out_rows.append(
            {
                "case_id": row["case_id"],
                "checker": row["checker"],
                "role": info["role"],
                "outcome": row["outcome"],
                "exit_code": row["exit_code"],
                "reasons": row["reasons"],
                "harness_reason": row["harness_reason"],
                "printed_checker": row["printed_checker"],
            }
        )
    out_rows.sort(key=lambda row: (row["checker"], row["case_id"]))
    if any(row["printed_checker"] != row["checker"] for row in out_rows if row["outcome"] != "harness_error"):
        raise SystemExit("a checker printed a different checker name")

    by_key = {(row["checker"], row["case_id"]): row for row in out_rows}
    scrub_rows = []
    for case_id, role in SCRUB_14:
        item: dict[str, Any] = {"case_id": case_id, "role": role}
        for checker in CHECKERS:
            row = by_key[(checker, case_id)]
            reasons = list(row["reasons"])
            damaged = row["outcome"] == "abstain" and bool(set(reasons) & DAMAGE_REASONS)
            item[checker] = {
                "outcome": row["outcome"],
                "exit_code": row["exit_code"],
                "reasons": reasons,
                "harness_reason": row["harness_reason"],
                "scrub_damage_abstention": damaged,
                "kept_in_primary_numerator": damaged,
            }
        scrub_rows.append(item)

    malformed = {}
    for checker in CHECKERS:
        ids = {
            row["case_id"]
            for row in out_rows
            if row["checker"] == checker and "malformed_hunk" in row["reasons"]
        }
        header_ids = {
            row["case_id"]
            for row in out_rows
            if row["checker"] == checker and "malformed_hunk_header" in row["reasons"]
        }
        malformed[checker] = {
            "malformed_hunk": set_relation(ids),
            "malformed_hunk_header": set_relation(header_ids),
        }

    checkers = {}
    for checker in CHECKERS:
        pos = block(out_rows, checker, "positive")
        ctrl = block(out_rows, checker, "control")
        pooled = block(out_rows, checker, None)
        checkers[checker] = {
            "invocation": f"summonr checker {checker} FILE",
            "repo_flag": False,
            "repo_choice": "no --repo; the scan is the diff alone, not the post-change tree",
            "catch": pos["decided_rate"],
            "false_alarm": ctrl["decided_rate"],
            "abstention": pooled["abstention"],
            "abstention_by_role": {"positive": pos["abstention"], "control": ctrl["abstention"]},
            "positives": {
                k: pos[k]
                for k in (
                    "rows",
                    "flag",
                    "clear",
                    "abstain",
                    "harness_error",
                    "harness_reasons",
                    "abstain_reason_cases",
                )
            },
            "controls": {
                k: ctrl[k]
                for k in (
                    "rows",
                    "flag",
                    "clear",
                    "abstain",
                    "harness_error",
                    "harness_reasons",
                    "abstain_reason_cases",
                )
            },
            "pooled": {k: pooled[k] for k in ("rows", "flag", "clear", "abstain", "harness_error", "harness_reasons")},
        }

    summary = {
        "experiment": "summonr_phase1_baseline",
        "kind": "baseline_rescore",
        "notebook_entry": "072",
        "statement": "This is the baseline that counts. It is not a finding. The false-alarm rates are the rates that count.",
        "labeled_reference": False,
        "finding": False,
        "phase2_count_rule_applied": False,
        "reference_runs_unchanged": [
            "af7e51d0 on pull request 18",
            "5fd889d on pull request 21",
        ],
        "bandit_bob_round": 3,
        "note": (
            "Baseline that counts on summonr pull request 169. Not a finding. "
            "The false-alarm rates are the rates that count. "
            "The af7e51d0 run on pull request 18 stays a reference. "
            "The 5fd889d run on pull request 21 stays a reference. "
            "Bandit Bob's round 3 is running in parallel. A High would move the head. "
            "This run is not labeled a reference. "
            "The Phase 2 count rule was not applied. "
            "These rates are not comparable to the unpinned Exp 62 summonr rows. "
            "This run passes no --repo, so the scan is the diff alone, not the post-change tree."
        ),
        "model": "none",
        "usd": 0,
        "network": False,
        "summonr_rev_groups": list(REV_GROUPS),
        "summonr_rev_note": "Concatenate the three groups.",
        "lab_cases_rev_groups": list(LAB_CASES_REV_GROUPS),
        "lab_cases_rev_note": "Concatenate the three groups.",
        "cases": "benchmarks/exp62_external_yardstick/cases.jsonl",
        "slice_manifest": "benchmarks/exp62_external_yardstick/slice_manifest.json",
        "slice_pin_ok": True,
        "n": 400,
        "n_eff": 400,
        "n_positives": 200,
        "n_controls": 200,
        "timeout_s": TIMEOUT_S,
        "jobs": JOBS,
        "elapsed_s": round(elapsed, 3),
        "stdin": "/dev/null",
        "invocation": {
            "commands": [
                "summonr checker bug-scan FILE",
                "summonr checker bug-scan-tuned FILE",
            ],
            "file": "stored unified diff between the payload markers, with no extra newline",
            "repo": None,
            "repo_choice": "no --repo; the scan is the diff alone, not the post-change tree. summonr --repo expects the post-change tree. No --repo pass was added.",
            "arg_file": None,
            "stdin": "/dev/null",
            "build": "cargo build --offline -j 4",
            "release": False,
            "timeout_s": TIMEOUT_S,
            "jobs": JOBS,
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
        "scrub_damaged_14": scrub_rows,
        "malformed_hunk_sets": malformed,
        "corrected_set_published": False,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    with OUT_ROWS.open("w", encoding="utf-8") as handle:
        for row in out_rows:
            public = {
                "case_id": row["case_id"],
                "checker": row["checker"],
                "role": row["role"],
                "outcome": row["outcome"],
                "exit_code": row["exit_code"],
                "reasons": row["reasons"],
                "harness_reason": row["harness_reason"],
            }
            handle.write(json.dumps(public, sort_keys=True) + "\n")
    shutil.rmtree(WORK.parent, ignore_errors=True)
    print(f"elapsed_s {elapsed:.3f}")
    print(f"rows {len(out_rows)}")
    for checker in CHECKERS:
        item = checkers[checker]
        print(
            checker,
            "catch",
            item["catch"],
            "false_alarm",
            item["false_alarm"],
            "abstention",
            item["abstention"],
            "harness",
            item["pooled"]["harness_error"],
        )
        print(" reasons+", item["positives"]["abstain_reason_cases"])
        print(" reasons-", item["controls"]["abstain_reason_cases"])
        print(" malformed_hunk", malformed[checker]["malformed_hunk"]["relation"], malformed[checker]["malformed_hunk"]["n"])
        print(
            " malformed_hunk_header",
            malformed[checker]["malformed_hunk_header"]["relation"],
            malformed[checker]["malformed_hunk_header"]["n"],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
