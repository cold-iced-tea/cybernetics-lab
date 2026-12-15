#!/usr/bin/env python3
"""Deduplicating Merger & Splits Builder -> corpus.jsonl, splits/tune.jsonl, splits/holdout.jsonl.

Merges all shards/*.jsonl, validates canonical schema & scrub_status=CLEAN,
deduplicates strictly by (bug_id) and (repo, component, title), builds deterministic
repo- & kind-stratified 50/50 tune/holdout splits, and prints summary + SHA-256s.
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import stat
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).resolve().parent
SHARDS_DIR = CORPUS_DIR / "shards"
SPLITS_DIR = CORPUS_DIR / "splits"
MERGED_PATH = CORPUS_DIR / "corpus.jsonl"
TUNE_PATH = SPLITS_DIR / "tune.jsonl"
HOLDOUT_PATH = SPLITS_DIR / "holdout.jsonl"

REQUIRED_FIELDS = {
    "bug_id", "kind", "repo", "branch_or_commit", "component", "severity",
    "category", "title", "trigger_input", "repro_cmd", "expected", "actual",
    "root_cause", "status", "fix_summary", "scrub_status",
}
ALLOWED_KINDS = {"live_bug", "test_gap_lapse", "historical_commit_bug", "verified_foil_case"}
# Standalone experiment slices vendored under shards/ that are not canonical bug_corpus shards
# (hard_stealth_60 uses a diff-pair schema; exp55_redteam_32b_* are frozen Exp 55 tune/holdout slices).
EXCLUDED_SHARDS = frozenset({
    "hard_stealth_60.jsonl",
    "exp55_redteam_32b_holdout.jsonl",
    "exp55_redteam_32b_tune.jsonl",
})
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def validate_shard_file(shard_file: Path, shards_root: Path) -> Path:
    """Fail-closed validation for shard files before reading.

    Rejects symlinks, non-regular files (e.g. FIFOs/sockets/devices), and any
    resolved path escaping shards_root.
    """
    if shard_file.is_symlink():
        raise ValueError(f"Refusing symlink shard: {shard_file}")
    lstat_res = shard_file.lstat()
    if not stat.S_ISREG(lstat_res.st_mode):
        raise ValueError(f"Refusing non-regular shard file (mode={oct(lstat_res.st_mode)}): {shard_file}")
    resolved = shard_file.resolve()
    if not resolved.is_relative_to(shards_root):
        raise ValueError(f"Refusing shard escaping {shards_root}: {shard_file} -> {resolved}")
    return resolved


def merge_corpus(corpus_dir: Path | None = None) -> tuple[int, dict[str, Any]]:
    base_dir = (corpus_dir or CORPUS_DIR).resolve()
    shards_dir = base_dir / "shards"
    splits_dir = base_dir / "splits"
    merged_path = base_dir / "corpus.jsonl"
    tune_path = splits_dir / "tune.jsonl"
    holdout_path = splits_dir / "holdout.jsonl"
    shards_root = shards_dir.resolve()

    home_str = str(Path.home())
    user_name = Path.home().name

    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()
    merged: list[dict[str, Any]] = []
    shard_counts: dict[str, int] = {}
    skipped_invalid = 0
    skipped_dup = 0
    scrub_hits: list[str] = []

    for shard_file in sorted(shards_dir.glob("*.jsonl")):
        if shard_file.name in EXCLUDED_SHARDS:
            continue
        safe_path = validate_shard_file(shard_file, shards_root)
        added = 0
        for lineno, line in enumerate(safe_path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                skipped_invalid += 1
                continue
            if not isinstance(obj, dict) or not REQUIRED_FIELDS.issubset(obj.keys()):
                skipped_invalid += 1
                continue
            if obj.get("kind") not in ALLOWED_KINDS:
                skipped_invalid += 1
                continue
            raw_line = json.dumps(obj, ensure_ascii=True)
            if home_str in raw_line or f"/home/{user_name}" in raw_line or f"/{user_name}/" in raw_line or EMAIL_RE.search(raw_line):
                scrub_hits.append(f"{shard_file.name}:{lineno}")
                continue
            bid = str(obj["bug_id"])
            dedup_key = (str(obj["repo"]), str(obj["component"]), str(obj["title"]).lower())
            if bid in seen_ids or dedup_key in seen_keys:
                skipped_dup += 1
                continue
            seen_ids.add(bid)
            seen_keys.add(dedup_key)
            merged.append(obj)
            added += 1
        shard_counts[shard_file.name] = added

    # Deterministic sort by (kind, repo, bug_id)
    merged.sort(key=lambda r: (r["kind"], r["repo"], r["bug_id"]))
    merged_path.write_text("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in merged), encoding="utf-8")

    # Deterministic stratified 50/50 tune/holdout split by (kind, repo)
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for r in merged:
        buckets[(r["kind"], r["repo"])].append(r)

    tune: list[dict[str, Any]] = []
    holdout: list[dict[str, Any]] = []
    for key in sorted(buckets.keys()):
        items = buckets[key]
        for i, item in enumerate(items):
            if i % 2 == 0:
                tune.append(item)
            else:
                holdout.append(item)

    splits_dir.mkdir(parents=True, exist_ok=True)
    tune_path.write_text("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in tune), encoding="utf-8")
    holdout_path.write_text("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in holdout), encoding="utf-8")

    by_kind = dict(sorted(collections.Counter(r["kind"] for r in merged).items()))
    by_status = dict(sorted(collections.Counter(r["status"] for r in merged).items()))
    by_repo = dict(sorted(collections.Counter(r["repo"] for r in merged).items()))

    def sha_of(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    summary = {
        "total_merged": len(merged),
        "tune_count": len(tune),
        "holdout_count": len(holdout),
        "by_kind": by_kind,
        "by_status": by_status,
        "by_repo": by_repo,
        "shard_counts": shard_counts,
        "skipped_duplicates": skipped_dup,
        "skipped_invalid": skipped_invalid,
        "scrub_status": "CLEAN" if not scrub_hits else "DIRTY",
        "scrub_hits": scrub_hits[:10],
        "sha256": {
            "corpus.jsonl": sha_of(merged_path),
            "splits/tune.jsonl": sha_of(tune_path),
            "splits/holdout.jsonl": sha_of(holdout_path),
        },
    }
    return (1 if scrub_hits else 0), summary


def main() -> int:
    rc, summary = merge_corpus()
    print(json.dumps(summary, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
