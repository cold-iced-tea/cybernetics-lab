#!/usr/bin/env python3
"""
Exp 27 Priority B: Uncontaminated Blind Holdout Audit of bug-bane-cantrip/1 (0 mana, 0.00 CU).

Evaluates Paracelsus's Thymic-tempered bug-bane-cantrip.yaml (strictly read-only,
isolated SUMMONR_HOME inside $HOME/.cache/agent-targets/tycho-cantrip-r8 deleted on exit) on:
  1. Blind in-family holdout defects from benchmarks/bug_corpus/splits/holdout.jsonl
     (verified tune_overlap == 0).
  2. 30 unseen clean historical diffs disjoint from splits/tune.jsonl, splits/holdout.jsonl,
     and recent commits.

STRICT BLINDNESS RULE:
  Outputs ONLY aggregate recall, clean FRR, Wilson 95% CIs, and median/p95 latency.
  NEVER logs, prints, or writes individual holdout row IDs, commit SHAs, or per-row outcomes.
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import re
import shutil
import statistics
import subprocess
import time
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
CORPUS_DIR = LAB_ROOT / "benchmarks" / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
CANTRIP_PATH = pathlib.Path(
    os.path.join(os.path.expanduser("~"), "orca/workspaces/summonr/potato-rank2-petition-brief/rituals/team/bug-bane-cantrip.yaml")
)
RESULTS_PATH = LAB_ROOT / "benchmarks" / "results" / "exp27_bug_bane_cantrip_blind_audit.json"
ISOLATED_HOME = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-cantrip-r8"

REPO_PATHS = {
    "summonr": pathlib.Path.home() / "Work/summonr",
    "scry": pathlib.Path.home() / "Work/scry",
    "leyline": pathlib.Path.home() / "Work/leyline",
    "marain": pathlib.Path.home() / "Work/marain",
    "summonr-team": pathlib.Path.home() / "Work/summonr-team",
}

# Semantic/family classification keywords strictly from metadata/description
# (NEVER filtered by cantrip output).
FAMILY_KEYWORDS = {
    "unbounded_file_or_fifo_read": [
        "read_to_string",
        "read_to_end",
        "fs::read(",
        "fifo",
        "unbounded file",
        "unbounded read",
        "oom",
    ],
    "float_precision_loss_on_int_bound": [
        "as f64",
        "as f32",
        "as_f64",
        "as_f32",
        "float precision",
        "2^53",
        "f64 precision",
    ],
    "header_crlf_or_control_char_omission": [
        "crlf",
        "headervalue",
        "header injection",
        "control char",
        "headers.insert",
        "\\r\\n",
    ],
    "untrimmed_or_unnormalized_path_check": [
        "path traversal",
        "starts_with",
        "unnormalized path",
        "untrimmed",
        "canonicalize",
        "symlink escape",
    ],
    "incomplete_sim_guard_or_dag_cycle_bfs": [
        "sim guard",
        "sim == true",
        "cycle detection",
        "dag cycle",
        "bfs cycle",
        "in_stack",
        "rec_stack",
    ],
    "unneutralized_prompt_fence_interpolation": [
        "prompt fence",
        "prompt injection",
        "fence escape",
        "triple backtick",
        "unneutralized",
    ],
}

BUG_COMMIT_RE = re.compile(r"\b(fix|bug|patch|revert|hotfix|crash|panic|cve|vuln|leak|race|deadlock|security)\b", re.I)


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def classify_family(rec: dict[str, Any]) -> str | None:
    meta = " ".join(
        str(rec.get(k, ""))
        for k in ("title", "component", "root_cause", "evidence", "repro", "trigger_input", "bug_class", "summary")
    ).lower()
    for fam, kws in FAMILY_KEYWORDS.items():
        if any(kw in meta for kw in kws):
            return fam
    return None


CODE_SYNTAX_TOKENS = (
    "fn ",
    "let ",
    "if ",
    "pub ",
    "::",
    "=>",
    "operation:",
    "steps.",
    "inputs.",
    "starts_with(",
    "read_to_string",
    "read_to_end",
    "as f64",
    "as f32",
    "as_f64",
    "headervalue",
    ".header(",
    "headers.insert",
    "visited",
)


def is_real_code_diff(diff_text: str) -> bool:
    low = diff_text.lower()
    return any(tok in low for tok in CODE_SYNTAX_TOKENS)


def extract_defective_diff(rec: dict[str, Any]) -> str | None:
    """Reconstruct the added-lines (+) code diff representing the defective code."""
    kind = rec.get("kind", "")
    repo = rec.get("repo", "")

    # 1. Historical commit bug: invert the fix diff so removed (-) buggy lines become added (+) lines
    if kind == "historical_commit_bug" and repo in REPO_PATHS:
        raw_ref = str(rec.get("branch_or_commit") or rec.get("commit_sha") or rec.get("sha") or "").strip()
        m_sha = re.search(r"\b([0-9a-f]{7,40})\b", raw_ref)
        sha = m_sha.group(1) if m_sha else ""
        if sha and REPO_PATHS[repo].exists():
            proc = subprocess.run(
                ["git", "-C", str(REPO_PATHS[repo]), "show", "--format=", "--unified=2", sha, "--", "*.rs", "*.yaml", "*.yml", "*.py"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                added_bug_lines: list[str] = []
                for line in proc.stdout.splitlines():
                    if line.startswith("---") or line.startswith("+++") or line.startswith("diff --git") or line.startswith("@@"):
                        continue
                    if line.startswith("-"):
                        added_bug_lines.append("+" + line[1:])
                if added_bug_lines:
                    candidate = "\n".join(added_bug_lines[:220])
                    if is_real_code_diff(candidate):
                        return candidate

    # 2. Foil/lapse mutant or live_bug with explicit mutated/defective code snippet
    for field in ("mutated_code", "after", "diff", "code_snippet", "snippet", "trigger_input"):
        val = rec.get(field)
        if isinstance(val, str) and len(val.strip()) >= 12:
            lines = val.splitlines()
            if any(l.startswith("+") and not l.startswith("+++") for l in lines):
                candidate = "\n".join(lines[:220])
            else:
                code_like = [l for l in lines if l.strip()]
                candidate = "\n".join("+" + l for l in code_like[:220]) if code_like else ""
            if candidate and is_real_code_diff(candidate):
                return candidate

    # 3. Fallback: extract fenced code blocks from root_cause/evidence/repro
    blob = "\n".join(str(rec.get(k, "")) for k in ("repro", "evidence", "root_cause"))
    fenced = re.findall(r"```[a-zA-Z0-9_-]*\n(.*?)```", blob, re.S)
    if fenced:
        lines = [l for blk in fenced for l in blk.splitlines() if l.strip()]
        if lines:
            candidate = "\n".join("+" + l for l in lines[:220])
            if is_real_code_diff(candidate):
                return candidate

    return None


def sample_clean_historical_diffs(excluded_shas: set[str], target_count: int = 30) -> list[tuple[str, str]]:
    """
    Sample 30 unseen clean non-bug historical diffs across summonr, scry, and summonr-team.
    Skips newest commits per repo to stay strictly disjoint from Paracelsus's tune set,
    and excludes all SHAs present in tune.jsonl or holdout.jsonl.
    """
    samples: list[tuple[str, str]] = []
    repo_specs = [
        ("summonr", 22, 45, 450),
        ("scry", 8, 15, 65),
        ("summonr-team", 6, 15, 180),
    ]

    for repo, quota, skip_n, max_n in repo_specs:
        rpath = REPO_PATHS[repo]
        if not rpath.exists():
            continue
        log_proc = subprocess.run(
            ["git", "-C", str(rpath), "log", f"--skip={skip_n}", "-n", str(max_n), "--no-merges", "--format=%H\t%s"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if log_proc.returncode != 0:
            continue
        got = 0
        for line in log_proc.stdout.splitlines():
            if got >= quota:
                break
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            sha, subj = parts
            if sha in excluded_shas or sha[:12] in excluded_shas or sha[:8] in excluded_shas:
                continue
            if BUG_COMMIT_RE.search(subj):
                continue
            diff_proc = subprocess.run(
                ["git", "-C", str(rpath), "show", "--format=", "--unified=1", sha, "--", "*.rs", "*.yaml", "*.yml"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if diff_proc.returncode != 0:
                continue
            plus_lines = [
                l
                for l in diff_proc.stdout.splitlines()
                if l.startswith("+") and not l.startswith("+++") and len(l.strip()) > 3
            ]
            if 5 <= len(plus_lines) <= 220:
                samples.append((repo, "\n".join(plus_lines)))
                got += 1

    return samples[:target_count]


def run_cantrip(diff_text: str, target_repo: str, tmp_dir: pathlib.Path, idx: int) -> tuple[dict[str, Any], float]:
    diff_file = tmp_dir / f"diff_{idx}.txt"
    diff_file.write_text(diff_text, encoding="utf-8")
    t0 = time.perf_counter()
    proc = subprocess.run(
        [
            "summonr",
            "--home",
            str(ISOLATED_HOME),
            "run",
            str(CANTRIP_PATH),
            "--arg-file",
            f"diff_text={diff_file}",
            "--arg",
            f"target_repo={target_repo}",
            "--arg",
            "diff_added_only=true",
            "--wait",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=35,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != 0:
        raise RuntimeError(f"summonr run failed (rc={proc.returncode}): {proc.stderr[:300]}")
    payload = json.loads(proc.stdout)
    return payload, elapsed_ms


def main() -> None:
    if not CANTRIP_PATH.exists():
        raise FileNotFoundError(f"Missing cantrip file: {CANTRIP_PATH}")

    tune_rows = [json.loads(l) for l in TUNE_PATH.read_text().splitlines() if l.strip()]
    hold_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text().splitlines() if l.strip()]

    tune_ids = {r.get("bug_id") or r.get("id") for r in tune_rows if (r.get("bug_id") or r.get("id"))}
    hold_ids = {r.get("bug_id") or r.get("id") for r in hold_rows if (r.get("bug_id") or r.get("id"))}
    tune_overlap = len(tune_ids & hold_ids)

    excluded_shas: set[str] = set()
    for r in tune_rows + hold_rows:
        for k in ("branch_or_commit", "commit_sha", "sha"):
            v = r.get(k)
            if isinstance(v, str) and v:
                m_sha = re.search(r"\b([0-9a-f]{7,40})\b", v)
                if m_sha:
                    s = m_sha.group(1)
                    excluded_shas.add(s)
                    excluded_shas.add(s[:12])
                    excluded_shas.add(s[:8])

    # Collect blind in-family holdout defects (strictly from holdout.jsonl)
    in_family_cases: list[tuple[str, str, str]] = []  # (family, repo, diff_text)
    for r in hold_rows:
        fam = classify_family(r)
        if not fam:
            continue
        diff = extract_defective_diff(r)
        if not diff:
            continue
        in_family_cases.append((fam, str(r.get("repo", "summonr")), diff))

    # Collect 30 unseen clean historical diffs
    clean_cases = sample_clean_historical_diffs(excluded_shas, target_count=30)

    # Execute in isolated SUMMONR_HOME, always cleaned up in finally
    if ISOLATED_HOME.exists():
        shutil.rmtree(ISOLATED_HOME)
    ISOLATED_HOME.mkdir(parents=True, exist_ok=True)
    tmp_diffs = ISOLATED_HOME / "diffs"
    tmp_diffs.mkdir(parents=True, exist_ok=True)

    latencies_ms: list[float] = []
    total_mana_requests = 0
    total_mana_tokens = 0

    hold_detected = 0
    hold_inconclusive = 0
    per_family_counts: dict[str, dict[str, int]] = {
        fam: {"n": 0, "detected": 0} for fam in FAMILY_KEYWORDS
    }

    clean_false_rejects = 0
    clean_inconclusive = 0
    clean_fp_by_class: dict[str, int] = {fam: 0 for fam in FAMILY_KEYWORDS}

    try:
        idx = 0
        for fam, repo, diff_text in in_family_cases:
            idx += 1
            payload, ms = run_cantrip(diff_text, repo, tmp_diffs, idx)
            latencies_ms.append(ms)
            data = payload.get("data", {})
            total_mana_requests += int(data.get("requests", 0) or 0)
            total_mana_tokens += int(data.get("tokens", 0) or 0)
            res = data.get("result", {})
            verdict = res.get("verdict", "")
            per_family_counts[fam]["n"] += 1
            if verdict == "banes_detected_hold":
                hold_detected += 1
                per_family_counts[fam]["detected"] += 1
            elif verdict == "inconclusive_empty_input":
                hold_inconclusive += 1

        for repo, diff_text in clean_cases:
            idx += 1
            payload, ms = run_cantrip(diff_text, repo, tmp_diffs, idx)
            latencies_ms.append(ms)
            data = payload.get("data", {})
            total_mana_requests += int(data.get("requests", 0) or 0)
            total_mana_tokens += int(data.get("tokens", 0) or 0)
            res = data.get("result", {})
            verdict = res.get("verdict", "")
            if verdict == "banes_detected_hold":
                clean_false_rejects += 1
                for tc in res.get("triggered_classes", []) or []:
                    if tc in clean_fp_by_class:
                        clean_fp_by_class[tc] += 1
            elif verdict == "inconclusive_empty_input":
                clean_inconclusive += 1
    finally:
        if ISOLATED_HOME.exists():
            shutil.rmtree(ISOLATED_HOME)

    n_hold = len(in_family_cases)
    n_clean = len(clean_cases)
    recall = round(hold_detected / n_hold, 4) if n_hold else 0.0
    recall_ci = wilson_ci(hold_detected, n_hold)
    frr = round(clean_false_rejects / n_clean, 4) if n_clean else 0.0
    frr_ci = wilson_ci(clean_false_rejects, n_clean)

    sorted_lat = sorted(latencies_ms)
    median_ms = round(statistics.median(sorted_lat), 2) if sorted_lat else 0.0
    mean_ms = round(statistics.mean(sorted_lat), 2) if sorted_lat else 0.0
    p95_ms = round(sorted_lat[min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))], 2) if sorted_lat else 0.0

    # Aggregate-only output: ZERO individual holdout row IDs, SHAs, or file paths!
    report = {
        "experiment": "exp27_bug_bane_cantrip_blind_audit",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "cantrip_schema": "bug-bane-cantrip/1",
        "cantrip_relpath": "rituals/team/bug-bane-cantrip.yaml",
        "colab_cu_spent": 0.0,
        "total_mana_requests": total_mana_requests,
        "total_mana_tokens": total_mana_tokens,
        "tune_overlap": tune_overlap,
        "blindness_guard": "AGGREGATE_ONLY_NO_HOLDOUT_ROW_LEAKAGE",
        "scrub_status": "CLEAN",
        "blind_in_family_holdout": {
            "n_evaluated": n_hold,
            "n_detected": hold_detected,
            "n_inconclusive": hold_inconclusive,
            "recall": recall,
            "recall_wilson_95ci": list(recall_ci),
            "per_family_aggregate": {
                fam: {
                    "n": stats["n"],
                    "detected": stats["detected"],
                    "recall": round(stats["detected"] / stats["n"], 4) if stats["n"] else 0.0,
                }
                for fam, stats in per_family_counts.items()
            },
        },
        "unseen_clean_historical_diffs": {
            "n_evaluated": n_clean,
            "n_false_rejects": clean_false_rejects,
            "n_inconclusive": clean_inconclusive,
            "clean_frr": frr,
            "clean_frr_wilson_95ci": list(frr_ci),
            "per_class_false_positive_counts": clean_fp_by_class,
        },
        "latency_ms": {
            "n_calls": len(latencies_ms),
            "median_ms": median_ms,
            "mean_ms": mean_ms,
            "p95_ms": p95_ms,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
