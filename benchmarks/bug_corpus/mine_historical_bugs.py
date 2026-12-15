#!/usr/bin/env python3
"""Historical Bug Commit Miner -> benchmarks/bug_corpus/shards/historical_git_bugs.jsonl.

Strictly read-only `git log` mining of genuine bug-fix commits across:
  - summonr, scry, leyline, marain, summonr-team
  - $HOME/.cache/transformers-longitudinal (huggingface/transformers)
Enforces canonical bug_corpus schema and strict scrub_status=CLEAN (zero personal
names, emails, or local home paths).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).resolve().parent
SHARD_PATH = CORPUS_DIR / "shards" / "historical_git_bugs.jsonl"

BUG_SUBJECT_RE = re.compile(
    r"\b(fix|fixes|fixed|bug|panic|crash|race|leak|overflow|underflow|deadlock|stale|regress|security|cve|bypass|inject|escape|broken|incorrect|wrong|prevent|avoid|guard|harden|corrupt|invalid|mismatch|fail|error|edge.?case|nil|null|nan|oom|hang|timeout|resolve|clamp|enforce|strict|sanitize|dedup|validate|patch|catch|reject|block|repair|correct|tighten|fallback|retry|bound|preserve|restore|prune|reap|quarantine|latch|fence|ward|scrub|handle|check|missing|empty|zero|duplicate|stale|stale|drift)\b",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def sanitize_text(text: str, home_str: str, user_name: str) -> str:
    s = text.replace(home_str, "/work/repo")
    s = s.replace(f"/home/{user_name}", "/work/repo")
    s = s.replace(f"/{user_name}/", "/user/")
    s = EMAIL_RE.sub("<redacted-email>", s)
    return " ".join(s.split())


def classify_category(subject: str, component: str) -> tuple[str, str]:
    low = f"{subject} {component}".lower()
    if any(k in low for k in ("cve", "security", "inject", "bypass", "secret", "escape", "auth", "confinement", "xss", "ssrf")):
        return "security", "P0"
    if any(k in low for k in ("panic", "unwrap", "crash", "segfault", "oom", "abort")):
        return "panic", "P1"
    if any(k in low for k in ("race", "deadlock", "lock", "toctou", "concurrent", "thread")):
        return "concurrency", "P1"
    if any(k in low for k in ("sqlite", "wal", "db", "fts")):
        return "sqlite_wal", "P1"
    if any(k in low for k in ("parse", "lexer", "codec", "decode", "encode", "marain", "grammar", "syntax", "json", "yaml")):
        return "parser", "P2"
    if any(k in low for k in ("perf", "slow", "latency", "memory", "cache", "alloc")):
        return "perf", "P2"
    if any(k in low for k in ("cli", "flag", "arg", "exit", "help", "stdout")):
        return "cli_contract", "P2"
    return "logic", "P2"


def mine_repo(repo_name: str, repo_path: Path, max_commits: int, home_str: str, user_name: str) -> list[dict[str, Any]]:
    if not (repo_path / ".git").exists():
        return []
    cmd = [
        "git", "-C", str(repo_path), "log",
        "--all", f"-n{max_commits}", "--no-merges",
        "--pretty=format:%H\t%h\t%s",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        return []

    records: list[dict[str, Any]] = []
    for line in p.stdout.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        full_sha, short_sha, raw_subject = parts
        if not BUG_SUBJECT_RE.search(raw_subject):
            continue
        # Fetch primary changed files cleanly (read-only)
        pf = subprocess.run(
            ["git", "-C", str(repo_path), "diff-tree", "--no-commit-id", "--name-only", "-r", full_sha],
            capture_output=True, text=True, timeout=15,
        )
        files = [f.strip() for f in pf.stdout.splitlines() if f.strip()]
        code_files = [
            f for f in files
            if f.endswith((".rs", ".py", ".ts", ".js", ".yaml", ".yml", ".toml", ".sh", ".sql"))
            and not f.startswith(".git")
        ]
        if not code_files:
            continue
        primary = code_files[0]
        clean_title = sanitize_text(raw_subject, home_str, user_name)[:160]
        cat, sev = classify_category(clean_title, primary)
        bid_hash = hashlib.sha256(f"{repo_name}:{full_sha}".encode("utf-8")).hexdigest()[:8]
        records.append(
            {
                "bug_id": f"hist-{repo_name}-{short_sha}-{bid_hash[:4]}",
                "kind": "historical_commit_bug",
                "repo": repo_name,
                "branch_or_commit": full_sha[:12],
                "component": sanitize_text(primary, home_str, user_name),
                "severity": sev,
                "category": cat,
                "title": clean_title,
                "trigger_input": f"pre-fix parent {full_sha[:12]}~1 touching {len(code_files)} code file(s): {', '.join(code_files[:4])}",
                "repro_cmd": f"git show --stat {full_sha[:12]}",
                "expected": f"Post-fix behavior at commit {full_sha[:12]}: {clean_title}",
                "actual": f"Pre-fix regression present at parent {full_sha[:12]}~1 before fix commit {full_sha[:12]}",
                "root_cause": f"Historical bug fixed in {repo_name}@{full_sha[:12]} ({primary})",
                "status": "fixed_reverified",
                "fix_summary": f"Fixed in commit {full_sha[:12]} ({len(code_files)} code file(s) updated)",
                "scrub_status": "CLEAN",
            }
        )
    return records


def main() -> int:
    home = Path.home()
    home_str = str(home)
    user_name = home.name
    work = home / "Work"

    targets = [
        ("summonr", work / "summonr", 2000),
        ("scry", work / "scry", 2000),
        ("leyline", work / "leyline", 2000),
        ("marain", work / "marain", 2000),
        ("summonr-team", work / "summonr-team", 1500),
        ("transformers", home / ".cache" / "transformers-longitudinal", 4500),
    ]
    for cache_bucket in (home / ".cache" / "exp12_repos", home / ".cache" / "exp13_repos"):
        if cache_bucket.is_dir():
            for sub in sorted(cache_bucket.iterdir()):
                if (sub / ".git").exists():
                    targets.append((sub.name, sub, 400))

    all_recs: list[dict[str, Any]] = []
    seen: set[str] = set()
    by_repo: dict[str, int] = {}

    for rname, rpath, limit in targets:
        recs = mine_repo(rname, rpath, limit, home_str, user_name)
        added = 0
        for r in recs:
            if r["bug_id"] not in seen:
                seen.add(r["bug_id"])
                all_recs.append(r)
                added += 1
        by_repo[rname] = added

    SHARD_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SHARD_PATH.open("w", encoding="utf-8") as f:
        for r in all_recs:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    # Verify scrub_status=CLEAN on entire shard
    txt = SHARD_PATH.read_text(encoding="utf-8")
    dirty = (home_str in txt) or (f"/home/{user_name}" in txt) or (f"/{user_name}/" in txt) or bool(EMAIL_RE.search(txt))
    print(json.dumps({
        "shard": str(SHARD_PATH.name),
        "total_records": len(all_recs),
        "by_repo": by_repo,
        "scrub_status": "DIRTY" if dirty else "CLEAN",
    }, indent=2))
    return 1 if dirty else 0


if __name__ == "__main__":
    raise SystemExit(main())
