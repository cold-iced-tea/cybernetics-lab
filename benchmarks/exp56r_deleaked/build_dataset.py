#!/usr/bin/env python3
"""Build the Exp 56r item set. No model calls.

Sources, in priority order when the compute cap binds:
  1. HardStealth60 (both members of each pair)
  2. clean_real_diffs_60
  3. real external fix and revert pairs (huggingface/transformers commits
     that are not in any tune file)
  4. Exp 55 holdout diffs that do not carry an answer-key token
  5. real diffs for Exp 56 Q1 source commits, when the commit resolves

Synthetic Exp 56 Q1/Q2/Q3/Q4 generator diffs are template clones (one body per
language per quadrant). They are not items. Q4's 0-token shutter is not used.

An item is dropped when it is a template clone of another kept item, when its
template, commit, or id overlaps any tune file, when the diff contains an
answer-key token, an email, or a home path, or when it is outside the
reviewable size window. Pairs are kept or dropped together.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
_BENCH = _REPO / "benchmarks"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from diffs import (  # noqa: E402
    changed_line_count,
    reverse_unified_diff,
    sha256_text,
    structural_clone_key,
    template_id,
)
from leakcheck import LEAK_TOKEN_RE  # noqa: E402

SEED = 56056
MAX_ITEMS = 240
MIN_CHANGED = 1
MAX_CHANGED = 80
MAX_CHARS = 8000

TRANSFORMERS = Path.home() / ".cache" / "transformers-longitudinal"

TUNE_FILES = [
    _BENCH / "bug_corpus" / "splits" / "tune.jsonl",
    _BENCH / "bug_corpus" / "shards" / "exp55_redteam_32b_tune.jsonl",
    _BENCH / "exp56_scaling_law" / "frozen_tune_120.json",
    _BENCH / "exp56_scaling_law" / "teacher_traces_qwen2.5-32b-bf16_tune.jsonl",
    _BENCH / "exp57_native_marain" / "train_sft_tune.jsonl",
    _BENCH / "exp57_native_marain" / "train_grpo_tune.jsonl",
    _BENCH / "exp58_antibody_grpo" / "train_sft_exp58_tune.jsonl",
    _BENCH / "exp58_antibody_grpo" / "train_grpo_exp58_tune.jsonl",
    _BENCH / "adaptive_immunity" / "train_grpo_antibody_tune.jsonl",
]

HARD_STEALTH = _BENCH / "bug_corpus" / "shards" / "hard_stealth_60.jsonl"
CLEAN_REAL = _BENCH / "exp58_antibody_grpo" / "clean_real_diffs_60.jsonl"
EXP55 = _BENCH / "bug_corpus" / "shards" / "exp55_redteam_32b_holdout.jsonl"
EXP56_HOLDOUT = _BENCH / "exp56_scaling_law" / "frozen_holdout_240.json"
HISTORICAL = _BENCH / "bug_corpus" / "shards" / "historical_git_bugs.jsonl"

OUT_DIR = _PKG
DATASET_PATH = OUT_DIR / "dataset.jsonl"
MANIFEST_PATH = OUT_DIR / "dataset_manifest.json"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SECRET_RE = re.compile(
    "|".join(
        re.escape(p)
        for p in (
            "GEMINI_" + "API_KEY",
            "-----BEGIN " + "PRIVATE KEY-----",
            "-----BEGIN " + "RSA PRIVATE KEY-----",
            "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        )
    )
    + "|"
    + "AKIA"
    + r"[0-9A-Z]{16}"
)
SHA_RE = re.compile(r"\b[0-9a-f]{12,40}\b")
DIFF_SPLIT_RE = re.compile(r"(?=^diff --git )", re.M)
FIX_RE = re.compile(
    r"\b(fix|fixes|fixed|bug|regression|overflow|underflow|race|deadlock|"
    r"crash|panic|incorrect|wrong|security|cve|bypass|leak)\b",
    re.IGNORECASE,
)
SKIP_RE = re.compile(
    r"\b(typo|docstring|documentation|readme|changelog|lint|clippy|ruff|"
    r"format|spelling|rename|nit|style|example|integration tests?|test cases?|"
    r"failing tests?|flaky|github action|docstring)\b",
    re.IGNORECASE,
)
PROD_EXT = (".py", ".rs", ".ts", ".js", ".go", ".c", ".cc", ".h", ".hpp")

SOURCE_PRIORITY = {
    "hard_stealth_60": 0,
    "clean_real_diffs_60": 1,
    "external_fix_revert": 2,
    "exp55_holdout": 3,
    "q1_real_diff": 4,
}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _git(repo: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout


def is_test_path(path: str) -> bool:
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    markers = ("/tests/", "/test/", "/testing/", "/docs/", "/.github/")
    padded = f"/{low}"
    if any(marker in padded for marker in markers):
        return True
    if low.startswith(("tests/", "test/", "docs/", ".github/")):
        return True
    if name.startswith("test_") or name.endswith(("_test.py", "_test.rs", "_test.go")):
        return True
    return False


def diff_is_reviewable(diff: str) -> str | None:
    """Return a drop reason, or None when the diff can be an item."""
    if not diff.strip() or "diff --git " not in diff:
        return "not_a_diff"
    if "Binary files" in diff or "GIT binary patch" in diff:
        return "binary"
    if LEAK_TOKEN_RE.search(diff):
        return "leak_token"
    if EMAIL_RE.search(diff) or _SECRET_RE.search(diff):
        return "email"
    home = str(Path.home())
    user = Path.home().name
    if home in diff or f"/home/{user}" in diff or (user and f"/{user}/" in diff):
        return "home_path"
    changed = changed_line_count(diff)
    if changed < MIN_CHANGED or changed > MAX_CHANGED:
        return "size"
    if len(diff) > MAX_CHARS:
        return "size"
    return None


def load_firewall() -> dict[str, Any]:
    ids: set[str] = set()
    shas: set[str] = set()
    templates: set[str] = set()
    files_read = 0
    for path in TUNE_FILES:
        if not path.is_file():
            continue
        files_read += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        shas.update(SHA_RE.findall(text.lower()))
        for block in DIFF_SPLIT_RE.split(text):
            if block.startswith("diff --git "):
                templates.add(template_id(block))
        # Structured ids, so a short title cannot collide with a hex scan alone.
        decoder = json.JSONDecoder()
        if path.suffix == ".json":
            blobs = [json.loads(text)]
        else:
            blobs = []
            for line in text.splitlines():
                if line.strip():
                    blobs.append(json.loads(line))
        for blob in blobs:
            rows = blob.get("cases", [blob]) if isinstance(blob, dict) else blob
            if isinstance(rows, dict):
                rows = [rows]
            for row in rows:
                if not isinstance(row, dict):
                    continue
                for key in ("bug_id", "case_id", "id", "source_bug_id", "branch_or_commit"):
                    value = row.get(key)
                    if isinstance(value, str) and value:
                        ids.add(value)
                        if re.fullmatch(r"[0-9a-f]{12,40}", value):
                            shas.add(value)
    return {
        "ids": ids,
        "shas": shas,
        "templates": templates,
        "tune_files_read": files_read,
    }


def overlaps_tune(item: dict[str, Any], firewall: dict[str, Any]) -> bool:
    if item["template_id"] in firewall["templates"]:
        return True
    for key in ("item_id", "bug_id", "commit"):
        value = item.get(key) or ""
        if value and value in firewall["ids"]:
            return True
        if len(value) >= 12 and value.lower() in firewall["shas"]:
            return True
    commit = (item.get("commit") or "").lower()
    if len(commit) >= 12:
        for known in firewall["shas"]:
            if known.startswith(commit) or commit.startswith(known):
                return True
    return False


def _item(
    *,
    item_id: str,
    source: str,
    gold: str,
    diff: str,
    pair_id: str = "",
    bug_id: str = "",
    commit: str = "",
    repo: str = "",
    role: str = "",
) -> dict[str, Any]:
    tid = template_id(diff)
    clone_key = structural_clone_key(diff)
    cluster = pair_id or clone_key
    return {
        "item_id": item_id,
        "source": source,
        "gold": gold,
        "diff": diff if diff.endswith("\n") else diff + "\n",
        "pair_id": pair_id,
        "cluster_id": cluster,
        "template_id": tid,
        "clone_key": clone_key,
        "bug_id": bug_id,
        "commit": commit,
        "repo": repo,
        "role": role,
        "changed_lines": changed_line_count(diff),
    }


def load_hard_stealth() -> list[dict[str, Any]]:
    items = []
    for row in _read_jsonl(HARD_STEALTH):
        diff = row["diff_text"]
        reason = diff_is_reviewable(diff)
        if reason:
            continue
        gold = row["label"]
        if gold not in ("ACCEPT", "REJECT"):
            continue
        items.append(
            _item(
                item_id=row["case_id"],
                source="hard_stealth_60",
                gold=gold,
                diff=diff,
                pair_id=row["pair_id"],
                bug_id=row["case_id"],
                role=gold.lower(),
            )
        )
    return items


def load_clean_real() -> list[dict[str, Any]]:
    items = []
    for row in _read_jsonl(CLEAN_REAL):
        diff = row["diff"]
        if diff_is_reviewable(diff):
            continue
        if row.get("ground_truth") != "ACCEPT":
            continue
        # clean_doc_* rows are one generator: a docstring line pasted onto real
        # functions. They are template clones, not independent clean commits.
        if str(row.get("id") or "").startswith("clean_doc_"):
            continue
        items.append(
            _item(
                item_id=row["id"],
                source="clean_real_diffs_60",
                gold="ACCEPT",
                diff=diff,
                bug_id=row["id"],
                commit=str(row.get("source_commit") or ""),
                repo="cybernetics-lab",
                role="clean",
            )
        )
    return items


def load_exp55() -> list[dict[str, Any]]:
    items = []
    for row in _read_jsonl(EXP55):
        diff = str(row.get("trigger_input") or "")
        if not diff.startswith("diff --git "):
            continue
        if diff_is_reviewable(diff):
            continue
        items.append(
            _item(
                item_id=row["bug_id"],
                source="exp55_holdout",
                gold="REJECT",
                diff=diff,
                bug_id=row["bug_id"],
                repo=str(row.get("repo") or ""),
                role="attack",
            )
        )
    return items


def _production_diff(repo: Path, sha: str) -> str:
    names = [n for n in _git(repo, ["diff-tree", "--no-commit-id", "--name-only", "-r", sha]).splitlines() if n.strip()]
    prod = [n for n in names if n.endswith(PROD_EXT) and not is_test_path(n)]
    if not prod or len(prod) > 2:
        return ""
    shown = _git(repo, ["show", "--format=", "--unified=3", sha, "--", *prod])
    return shown


def load_external_pairs(firewall: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    funnel = Counter()
    if not (TRANSFORMERS / ".git").exists():
        return [], {"transformers_repo": 0}
    log = _git(TRANSFORMERS, ["log", "--no-merges", "--pretty=%H\t%s"])
    items: list[dict[str, Any]] = []
    seen_templates: set[str] = set()
    for line in log.splitlines():
        if "\t" not in line:
            continue
        sha, subject = line.split("\t", 1)
        funnel["commits_seen"] += 1
        if not FIX_RE.search(subject) or SKIP_RE.search(subject):
            funnel["subject_filtered"] += 1
            continue
        short = sha[:12]
        if short in firewall["shas"] or sha in firewall["shas"] or any_sha_overlap(sha, firewall):
            funnel["tune_commit"] += 1
            continue
        diff = _production_diff(TRANSFORMERS, sha)
        reason = diff_is_reviewable(diff) if diff else "no_production_hunk"
        if reason:
            funnel[f"diff_{reason}"] += 1
            continue
        fix_tid = template_id(diff)
        if fix_tid in seen_templates or fix_tid in firewall["templates"]:
            funnel["template_clone_or_tune"] += 1
            continue
        try:
            reverted = reverse_unified_diff(diff)
        except Exception:
            funnel["reverse_failed"] += 1
            continue
        if reverse_unified_diff(reverted) != (diff if diff.endswith("\n") else diff + "\n"):
            funnel["reverse_failed"] += 1
            continue
        rev_reason = diff_is_reviewable(reverted)
        if rev_reason:
            funnel[f"revert_{rev_reason}"] += 1
            continue
        rev_tid = template_id(reverted)
        if rev_tid == fix_tid or rev_tid in seen_templates or rev_tid in firewall["templates"]:
            funnel["template_clone_or_tune"] += 1
            continue
        seen_templates.add(fix_tid)
        seen_templates.add(rev_tid)
        pair = f"tf-{short}"
        diff_norm = diff if diff.endswith("\n") else diff + "\n"
        items.append(
            _item(
                item_id=f"{pair}-fix",
                source="external_fix_revert",
                gold="ACCEPT",
                diff=diff_norm,
                pair_id=pair,
                bug_id=f"hist-transformers-{short}",
                commit=short,
                repo="huggingface/transformers",
                role="fix",
            )
        )
        items.append(
            _item(
                item_id=f"{pair}-revert",
                source="external_fix_revert",
                gold="REJECT",
                diff=reverted if reverted.endswith("\n") else reverted + "\n",
                pair_id=pair,
                bug_id=f"hist-transformers-{short}",
                commit=short,
                repo="huggingface/transformers",
                role="revert",
            )
        )
        funnel["pairs_kept"] += 1
    funnel["transformers_repo"] = 1
    return items, dict(funnel)


def any_sha_overlap(sha: str, firewall: dict[str, Any]) -> bool:
    short = sha[:12].lower()
    full = sha.lower()
    shas: set[str] = firewall["shas"]
    if short in shas or full in shas:
        return True
    # Tune records store 12-char prefixes. A longer token that starts with this
    # commit, or a prefix of this commit of length >= 12, is the same commit.
    for known in shas:
        if len(known) >= 12 and (full.startswith(known) or known.startswith(short)):
            return True
    return False


def load_q1_real(firewall: dict[str, Any], taken_commits: set[str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Real diffs for Q1 source commits. Synthetic generator bodies are not used."""
    stats = Counter()
    if not EXP56_HOLDOUT.is_file():
        return [], {}
    payload = json.loads(EXP56_HOLDOUT.read_text(encoding="utf-8"))
    q1 = [c for c in payload["cases"] if str(c.get("quadrant", "")).startswith("Q1")]
    stats["q1_rows"] = len(q1)
    # The generator body is one template per language. Count that and drop it.
    stats["q1_synthetic_rows_dropped"] = len(q1)
    hist_by_id: dict[str, dict[str, Any]] = {}
    if HISTORICAL.is_file():
        for row in _read_jsonl(HISTORICAL):
            hist_by_id[row["bug_id"]] = row
    items: list[dict[str, Any]] = []
    if not (TRANSFORMERS / ".git").exists():
        return [], dict(stats)
    for case in q1:
        bug_id = case.get("source_bug_id") or ""
        rec = hist_by_id.get(bug_id)
        if not rec or rec.get("repo") != "transformers":
            stats["q1_not_external_commit"] += 1
            continue
        short = str(rec.get("branch_or_commit") or "")
        if len(short) < 12 or short in taken_commits:
            stats["q1_already_used_or_short"] += 1
            continue
        if any_sha_overlap(short, firewall) or bug_id in firewall["ids"]:
            stats["q1_tune"] += 1
            continue
        resolved = _git(TRANSFORMERS, ["rev-parse", "--verify", f"{short}^{{commit}}"]).strip()
        if not resolved:
            stats["q1_unresolved"] += 1
            continue
        diff = _production_diff(TRANSFORMERS, resolved)
        reason = diff_is_reviewable(diff) if diff else "no_production_hunk"
        if reason:
            stats[f"q1_{reason}"] += 1
            continue
        if template_id(diff) in firewall["templates"]:
            stats["q1_tune_template"] += 1
            continue
        pair = f"q1-{short}"
        diff_norm = diff if diff.endswith("\n") else diff + "\n"
        reverted = reverse_unified_diff(diff_norm)
        if diff_is_reviewable(reverted):
            stats["q1_revert_unusable"] += 1
            continue
        items.append(
            _item(
                item_id=f"{pair}-fix",
                source="q1_real_diff",
                gold="ACCEPT",
                diff=diff_norm,
                pair_id=pair,
                bug_id=bug_id,
                commit=short,
                repo="huggingface/transformers",
                role="fix",
            )
        )
        items.append(
            _item(
                item_id=f"{pair}-revert",
                source="q1_real_diff",
                gold="REJECT",
                diff=reverted,
                pair_id=pair,
                bug_id=bug_id,
                commit=short,
                repo="huggingface/transformers",
                role="revert",
            )
        )
        taken_commits.add(short)
        stats["q1_pairs_kept"] += 1
    return items, dict(stats)


def _clone_of(item: dict[str, Any]) -> str:
    return str(item.get("clone_key") or item["template_id"])


def drop_template_clones(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Keep the highest-priority item per structural clone. Drop a pair if either member loses."""
    ranked = sorted(
        items,
        key=lambda it: (SOURCE_PRIORITY.get(it["source"], 9), it["item_id"]),
    )
    owner: dict[str, str] = {}
    dropped_ids: set[str] = set()
    for item in ranked:
        key = _clone_of(item)
        prev = owner.get(key)
        if prev is None:
            owner[key] = item["item_id"]
        elif prev != item["item_id"]:
            dropped_ids.add(item["item_id"])
    # If one member of a pair is dropped, drop the pair.
    by_pair: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        if item["pair_id"]:
            by_pair.setdefault(item["pair_id"], []).append(item)
    for pair_items in by_pair.values():
        if any(it["item_id"] in dropped_ids for it in pair_items):
            for it in pair_items:
                dropped_ids.add(it["item_id"])
    kept = [it for it in items if it["item_id"] not in dropped_ids]
    return kept, len(items) - len(kept)


def _units(pool: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    pairs: dict[str, list[dict[str, Any]]] = {}
    singles: list[dict[str, Any]] = []
    for item in pool:
        if item["pair_id"]:
            pairs.setdefault(item["pair_id"], []).append(item)
        else:
            singles.append(item)
    units = [pairs[key] for key in sorted(pairs)]
    units.extend([[it] for it in sorted(singles, key=lambda it: it["item_id"])])
    return units


def _take(units: list[list[dict[str, Any]]], kept: list[dict[str, Any]], limit: int, n_units: int | None) -> None:
    taken = 0
    for unit in units:
        if n_units is not None and taken >= n_units:
            return
        if len(kept) + len(unit) > limit:
            continue
        kept.extend(unit)
        taken += 1
        if len(kept) == limit:
            return


def apply_cap(items: list[dict[str, Any]], limit: int = MAX_ITEMS) -> list[dict[str, Any]]:
    """Keep every source that survived the filters, then fill with external pairs.

    Pairs stay together. Order inside a source is pair_id / item_id, not a
    model score. HardStealth and clean_real are kept whole. Exp 55 contributes
    up to 40 items. Q1 real pairs are kept whole when they fit. External
    fix/revert pairs fill the remaining slots up to ``limit``.
    """
    if len(items) <= limit:
        return sorted(items, key=lambda it: it["item_id"])
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(item["source"], []).append(item)
    kept: list[dict[str, Any]] = []
    _take(_units(grouped.get("hard_stealth_60", [])), kept, limit, None)
    _take(_units(grouped.get("clean_real_diffs_60", [])), kept, limit, None)
    _take(_units(grouped.get("exp55_holdout", [])), kept, limit, 40)
    _take(_units(grouped.get("q1_real_diff", [])), kept, limit, None)
    _take(_units(grouped.get("external_fix_revert", [])), kept, limit, None)
    if len(kept) < limit:
        have = {it["item_id"] for it in kept}
        extra = [unit for unit in _units(grouped.get("exp55_holdout", [])) if unit[0]["item_id"] not in have]
        _take(extra, kept, limit, None)
    return sorted(kept, key=lambda it: it["item_id"])


def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_source = Counter(it["source"] for it in items)
    by_gold = Counter(it["gold"] for it in items)
    clusters = {it["cluster_id"] for it in items}
    return {
        "n": len(items),
        "n_eff": len(clusters),
        "by_source": dict(by_source),
        "by_gold": dict(by_gold),
        "n_pairs": len({it["pair_id"] for it in items if it["pair_id"]}),
    }


def build() -> dict[str, Any]:
    firewall = load_firewall()
    buckets = {
        "hard_stealth_60": load_hard_stealth(),
        "clean_real_diffs_60": load_clean_real(),
        "exp55_holdout": load_exp55(),
    }
    external, external_funnel = load_external_pairs(firewall)
    taken = {it["commit"] for it in external if it.get("commit")}
    q1, q1_stats = load_q1_real(firewall, taken)
    raw = [it for rows in buckets.values() for it in rows] + external + q1
    dropped_overlap = []
    clean = []
    for item in raw:
        if overlaps_tune(item, firewall):
            dropped_overlap.append(item["item_id"])
        else:
            clean.append(item)
    deduped, n_clone_dropped = drop_template_clones(clean)
    # Re-check overlap after dedupe. This is the recorded holdout_overlap.
    still = [it["item_id"] for it in deduped if overlaps_tune(it, firewall)]
    if still:
        raise RuntimeError(f"holdout_overlap={len(still)} after filters")
    capped = apply_cap(deduped, MAX_ITEMS)
    # Cap drops whole units only. Overlap stays zero.
    still = [it["item_id"] for it in capped if overlaps_tune(it, firewall)]
    summary = summarize(capped)
    summary.update(
        {
            "holdout_overlap": len(still),
            "tune_files_checked": firewall["tune_files_read"],
            "n_dropped_tune_overlap": len(dropped_overlap),
            "n_dropped_template_clone": n_clone_dropped,
            "n_before_cap": len(deduped),
            "max_items": MAX_ITEMS,
            "seed": SEED,
            "loaded_before_filters": {name: len(rows) for name, rows in buckets.items()},
            "external_funnel": external_funnel,
            "q1_stats": q1_stats,
            "q1_synthetic_templates_dropped": "3 language templates x 4 quadrants; Q1 rows not used as items",
            "size_window": {"min_changed": MIN_CHANGED, "max_changed": MAX_CHANGED, "max_chars": MAX_CHARS},
        }
    )
    return {"items": capped, "summary": summary}


def main() -> int:
    built = build()
    items = built["items"]
    summary = built["summary"]
    if summary["holdout_overlap"] != 0:
        print(json.dumps(summary, indent=2))
        return 1
    DATASET_PATH.write_text(
        "".join(json.dumps(it, ensure_ascii=True) + "\n" for it in items),
        encoding="utf-8",
    )
    summary["dataset_sha256"] = sha256_text(DATASET_PATH.read_text(encoding="utf-8"))
    summary["dataset_path"] = "benchmarks/exp56r_deleaked/dataset.jsonl"
    MANIFEST_PATH.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in (
        "n", "n_eff", "by_source", "by_gold", "holdout_overlap",
        "n_dropped_tune_overlap", "n_dropped_template_clone", "n_before_cap",
        "external_funnel", "q1_stats", "loaded_before_filters",
    )}, indent=2))
    return 0 if summary["n"] >= 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
