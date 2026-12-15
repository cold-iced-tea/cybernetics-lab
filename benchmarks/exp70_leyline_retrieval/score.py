#!/usr/bin/env python3
"""Re-score a leyline binary on the pinned Entry 070 set.

One command, from the repository root. It reads the pinned manifest and does
not edit the set:

    python3 benchmarks/exp70_leyline_retrieval/score.py --binary PATH
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import protocol as P

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def wilson_ci(k: int, n: int):
    path = ROOT / "benchmarks" / "common" / "stats.py"
    spec = importlib.util.spec_from_file_location("lab_stats", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Wilson function missing: benchmarks/common/stats.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.wilson_ci(k, n)


def cache_root() -> Path:
    return Path.home() / ".cache" / "agent-targets" / f"leyline-retrieval-{P.PIN8}"


def ensure_repo(spec: dict) -> Path:
    dest = cache_root() / "repos" / spec["slug"]
    full = P.join_rev(spec["rev"])
    if not dest.exists():
        yard = Path.home() / ".cache" / "agent-targets" / "yardstick-src" / spec["slug"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if yard.is_dir():
            subprocess.check_call(["git", "clone", "--local", str(yard), str(dest)])
        else:
            subprocess.check_call(["git", "clone", f"https://github.com/{spec['repo']}.git", str(dest)])
    head = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], text=True).strip()
    if head != full:
        subprocess.check_call(
            ["git", "-C", str(dest), "-c", "advice.detachedHead=false", "checkout", "--detach", full]
        )
    return dest


def load_cases() -> list[dict]:
    rows = []
    for line in (HERE / "cases.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def command_for(case: dict, repo: Path, db: Path, binary: str) -> list[str]:
    base = [binary, "--root", str(repo), "--db", str(db)]
    if case["question_kind"] == "callers":
        return base + [
            "deps",
            case["symbol_id"],
            "--direction",
            "in",
            "--edge-kinds",
            "CALLS",
            "--format",
            "json",
        ]
    return base + [
        "find",
        case["query"],
        "--limit",
        str(P.FIND_LIMIT),
        "--detail",
        "preview",
        "--format",
        "json",
    ]


def src_identity(symbol_id: str) -> tuple[str, str]:
    if ":" not in symbol_id:
        return symbol_id, symbol_id.rsplit("/", 1)[-1]
    file, rest = symbol_id.split(":", 1)
    return file, rest.split("::")[-1]


def score_find(case: dict, result: dict) -> dict:
    matches = result.get("matches") if isinstance(result.get("matches"), list) else []
    status = result.get("status")
    abstain = status == "not_found" or not matches
    exact = []
    correct_flags = []
    for hit in matches:
        ok = hit.get("symbol_id") == case["symbol_id"]
        correct_flags.append(ok)
        if hit.get("match_kind") not in {"body", "relaxed"}:
            exact.append(ok)
    return pack(abstain, correct_flags, exact, status, len(matches), matches[0].get("match_kind") if matches else None)


def score_deps(case: dict, result: dict) -> dict:
    edges = result.get("edges") if isinstance(result.get("edges"), list) else []
    edges = [e for e in edges if e.get("kind") == "CALLS"]
    status = result.get("status")
    abstain = status == "not_found" or not edges
    gold = {(c["file"], c["name"]) for c in case.get("gold_callers") or []}
    exact = []
    correct_flags = []
    for edge in edges:
        ok = src_identity(str(edge.get("src_id", ""))) in gold
        correct_flags.append(ok)
        if edge.get("confidence") == "static_exact":
            exact.append(ok)
    first = edges[0].get("confidence") if edges else None
    return pack(abstain, correct_flags, exact, status, len(edges), first)


def pack(abstain, correct_flags, exact, status, n_hits, mark) -> dict:
    top = correct_flags[: P.FIND_LIMIT]
    return {
        "abstain": bool(abstain),
        "top1": (bool(top[0]) if top else None),
        "top5": (any(top) if top else None),
        "exact_n": len(exact),
        "exact_wrong": sum(1 for ok in exact if not ok),
        "status": status,
        "n_hits": n_hits,
        "mark": mark,
    }


def rate(k: int, n: int) -> dict:
    if n == 0:
        return {"k": 0, "n": 0, "text": "null", "rate": None, "wilson95": None}
    p, lo, hi = wilson_ci(k, n)
    return {
        "k": k,
        "n": n,
        "text": f"{k}/{n}",
        "rate": p,
        "wilson95": [lo, hi],
    }


def summarize(rows: list[dict]) -> dict:
    usable = [r for r in rows if not r["harness_error"]]
    answered = [r for r in usable if not r["abstain"]]
    top1_k = sum(1 for r in answered if r["top1"])
    top5_k = sum(1 for r in answered if r["top5"])
    abstain_k = sum(1 for r in usable if r["abstain"])
    exact_n = sum(r["exact_n"] for r in usable)
    exact_wrong = sum(r["exact_wrong"] for r in usable)
    return {
        "questions": len(rows),
        "harness_errors": sum(1 for r in rows if r["harness_error"]),
        "top1_accuracy": rate(top1_k, len(answered)),
        "top5_accuracy": rate(top5_k, len(answered)),
        "honest_abstain_rate": rate(abstain_k, len(usable)),
        "exact_edge_error_rate": rate(exact_wrong, exact_n),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Re-score the pinned leyline retrieval set.")
    ap.add_argument("--binary", required=True)
    args = ap.parse_args()
    binary = str(Path(args.binary).resolve())
    prereg = json.loads((HERE / "prereg.json").read_text(encoding="utf-8"))
    cases = load_cases()
    if len(cases) != prereg["n"]:
        raise SystemExit(f"case count {len(cases)} != prereg n {prereg['n']}")
    by_slug = {spec["repo"]: spec for spec in P.REPOS}
    repos = {}
    rows = []
    for i, case in enumerate(cases, 1):
        spec = by_slug[case["repo"]]
        if spec["repo"] not in repos:
            repos[spec["repo"]] = ensure_repo(spec)
        repo = repos[spec["repo"]]
        db = cache_root() / "index" / f"{spec['slug']}.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        cmd = command_for(case, repo, db, binary)
        command_name = "deps" if case["question_kind"] == "callers" else "find"
        row = {
            "case_id": case["case_id"],
            "question_kind": case["question_kind"],
            "command": command_name,
            "repo": case["repo"],
            "harness_error": False,
        }
        try:
            proc = subprocess.run(cmd, text=True, capture_output=True, timeout=180, check=False)
            if proc.returncode != 0 or not proc.stdout.strip():
                row["harness_error"] = True
                row["error"] = f"exit_{proc.returncode}"
            else:
                result = json.loads(proc.stdout)
                scored = score_deps(case, result) if command_name == "deps" else score_find(case, result)
                row.update(scored)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
            row["harness_error"] = True
            row["error"] = type(exc).__name__
        rows.append(row)
        if i % 40 == 0:
            print(f"scored {i}/{len(cases)}", flush=True)

    find_rows = [r for r in rows if r["command"] == "find"]
    deps_rows = [r for r in rows if r["command"] == "deps"]
    by_kind = {}
    for kind in P.QUESTION_KINDS:
        by_kind[kind] = summarize([r for r in rows if r["question_kind"] == kind])
    summary = {
        "experiment": P.RUN_ID,
        "entry": P.ENTRY,
        "baseline": True,
        "finding": False,
        "leyline_rev": P.LEYLINE_REV_GROUPS,
        "n": prereg["n"],
        "n_eff": prereg["n_eff"],
        "holdout_overlap": 0,
        "commands": prereg["commands"],
        "tune_repos_excluded": list(P.TUNE_REPOS),
        "repos": sorted({c["repo"] for c in cases}),
        "find": summarize(find_rows),
        "deps": summarize(deps_rows),
        "by_kind": by_kind,
        "fallback": "find exposes no fallback switch; none was added",
    }
    out = ROOT / "benchmarks" / "results" / "exp70_leyline_retrieval.json"
    rows_path = ROOT / "benchmarks" / "results" / "exp70_leyline_retrieval_rows.jsonl"
    out.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    rows_path.write_text(
        "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    print(json.dumps({"find": summary["find"], "deps": summary["deps"], "by_kind": by_kind}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
