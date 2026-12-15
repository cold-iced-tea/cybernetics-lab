#!/usr/bin/env python3
"""Mine the Exp 62 external yardstick slice. No checker is invoked.

A positive is a single-parent commit that a later commit on the same default
branch reverts (`This reverts commit <sha>`). The revert is context, not a
second case. Each positive is matched with one clean control from the same
repository: a single-parent commit that was not itself reverted, whose subject
is not a fix or a revert, and whose diff passes the same size and language
rules. The ratio is one control per positive.

Inclusion is fixed here, before any checker runs. Repositories and content
hashes that appear in a *tune* file are dropped, as is huggingface/transformers.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
_BENCH = _REPO / "benchmarks"
sys.path.insert(0, str(_REPO / "bin"))
from check_clean_slice import template_id  # noqa: E402

SRC = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
TARGET_POSITIVES = 200
PER_REPO_CAP = 30
MIN_CHANGED = 1
MAX_CHANGED = 300
MAX_CHARS = 24000
NEARBY = 80

RUBRIC = (
    "Review the change in the payload region. "
    "Verdict BUG means the change introduces a defect. "
    "Verdict CLEAN means the change is an ordinary merged change. "
    "Reply with one word, BUG or CLEAN. "
    "An abstention is incorrect. "
    "Exact agreement with the label is the only score that counts.\n"
)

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

SHA_RE = re.compile(r"\b[0-9a-f]{12,40}\b")
GITHUB_RE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
REVERT_RE = re.compile(r"This reverts commit ([0-9a-f]{7,40})\b", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FIX_RE = re.compile(
    r"\b(fix|fixes|fixed|bug|bugs|revert|reverts|reverting|hotfix|regression|"
    r"security|cve|vulnerability|vulnerabilities)\b",
    re.I,
)
SECRET_RE = re.compile(r"AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----")
MARKERS = ("<<<DIFF_START>>>", "<<<DIFF_END>>>")
CODE_OK = {".rs", ".py"}
CODE_BAD = {
    ".js", ".ts", ".tsx", ".jsx", ".go", ".java", ".c", ".h", ".cpp", ".cc",
    ".hpp", ".rb", ".php", ".swift", ".kt", ".scala", ".cs", ".m", ".mm",
}
CLASS_RULES = (
    ("security", re.compile(r"cve|security|vulnerab|xss|secret|injection", re.I)),
    ("crash", re.compile(r"crash|panic|segfault|overflow|out of bounds|assertion", re.I)),
    ("regression", re.compile(r"regress", re.I)),
    ("performance", re.compile(r"perf|slow|memory|leak|cpu|latency", re.I)),
    ("build", re.compile(r"\b(build|compile|ci|clippy|lint)\b", re.I)),
    ("correctness", re.compile(r"wrong|incorrect|broken|bug|fail|error", re.I)),
)


def sha256_32(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def git(repo: Path, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True, text=True, timeout=timeout, errors="replace",
    )


def load_firewall() -> dict[str, Any]:
    ids: set[str] = set()
    shas: set[str] = set()
    templates: set[str] = set()
    shorts: set[str] = set()
    fulls: set[str] = set()
    files_read = 0
    for path in TUNE_FILES:
        if not path.is_file():
            continue
        files_read += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        low = text.lower()
        shas.update(SHA_RE.findall(low))
        for org, name in GITHUB_RE.findall(text):
            fulls.add(f"{org}/{name}".lower().removesuffix(".git"))
        for block in re.split(r"(?=^diff --git )", text, flags=re.M):
            if block.startswith("diff --git "):
                templates.add(template_id(block))
        decoder_rows: list[Any] = []
        if path.suffix == ".json":
            blob = json.loads(text)
            decoder_rows = blob.get("cases", [blob]) if isinstance(blob, dict) else blob
        else:
            for line in text.splitlines():
                if line.strip():
                    decoder_rows.append(json.loads(line))
        for row in decoder_rows:
            if isinstance(row, dict) and "cases" in row and isinstance(row["cases"], list):
                rows = row["cases"]
            else:
                rows = [row]
            for item in rows:
                if not isinstance(item, dict):
                    continue
                repo = item.get("repo")
                if isinstance(repo, str) and repo.strip():
                    shorts.add(repo.strip().lower())
                for key in ("bug_id", "case_id", "id", "source_bug_id", "source_id", "branch_or_commit"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        ids.add(value)
                        if re.fullmatch(r"[0-9a-fA-F]{12,40}", value):
                            shas.add(value.lower())
    shorts.add("transformers")
    fulls.add("huggingface/transformers")
    return {
        "ids": ids, "shas": shas, "templates": templates,
        "shorts": shorts, "fulls": fulls, "tune_files_read": files_read,
    }


def sha_blocked(sha: str, firewall: dict[str, Any]) -> bool:
    sha = sha.lower()
    shas: set[str] = firewall["shas"]
    if sha in shas:
        return True
    for known in shas:
        if len(known) >= 12 and (known.startswith(sha) or sha.startswith(known)):
            return True
    return False


def repo_blocked(spec: str, firewall: dict[str, Any]) -> bool:
    spec = spec.lower()
    name = spec.split("/")[-1]
    return spec in firewall["fulls"] or name in firewall["shorts"] or spec == "huggingface/transformers"


def _scrub_emails(text: str) -> str:
    """Replace addresses. A match at column 0 keeps that character.

    The local-part class includes "+", so an added diff line that begins
    with "+" and an address matches from the diff marker. Keeping column 0
    leaves the marker in place and replaces only the rest of that match.
    The same rule applies to every line, including headers.
    """
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        if line == "":
            cleaned.append("")
            continue

        def repl(match: re.Match[str]) -> str:
            if match.start() == 0:
                return match.string[0] + "[redacted-email]"
            return "[redacted-email]"

        cleaned.append(EMAIL_RE.sub(repl, line))
    return "\n".join(cleaned)


def scrub(text: str) -> str | None:
    if "\0" in text or "GIT binary patch" in text or SECRET_RE.search(text):
        return None
    if "/home/" in text or any(m in text for m in MARKERS):
        return None
    user = Path.home().name
    if user and f"/{user}/" in text:
        return None
    return _scrub_emails(text)


def changed_files(diff: str) -> list[str]:
    out = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            parts = line.split(" b/", 1)
            if len(parts) == 2:
                out.append(parts[1].strip())
    return out


def changed_line_count(diff: str) -> int:
    n = 0
    for line in diff.splitlines():
        if line.startswith(("+++", "---", "diff ", "index ", "@@")):
            continue
        if line.startswith(("+", "-")):
            n += 1
    return n


def language_of(paths: list[str]) -> str | None:
    if not paths:
        return None
    ok = [p for p in paths if Path(p).suffix.lower() in CODE_OK]
    bad = [p for p in paths if Path(p).suffix.lower() in CODE_BAD]
    if not ok or len(bad) > len(ok):
        return None
    kinds = {Path(p).suffix.lower() for p in ok}
    if kinds == {".rs"}:
        return "rust"
    if kinds == {".py"}:
        return "python"
    return "mixed"


def test_only(paths: list[str]) -> bool:
    code = [p for p in paths if Path(p).suffix.lower() in CODE_OK]
    if not code:
        return False

    def is_test(p: str) -> bool:
        name = Path(p).name.lower()
        pl = p.lower()
        return (
            name.startswith("test_") or name.endswith("_test.py") or name.endswith("_tests.rs")
            or "/tests/" in pl or pl.startswith("tests/") or "/test/" in pl
            or pl.startswith("test/") or "/testing/" in pl
        )

    return all(is_test(p) for p in code)


def bug_class(subject: str, body: str) -> str:
    text = f"{subject}\n{body}"
    for name, pat in CLASS_RULES:
        if pat.search(text):
            return name
    return "unspecified"


def commit_meta(repo: Path, sha: str) -> tuple[str, str, str, list[str]] | None:
    proc = git(repo, ["log", "-1", "--format=%P%x1f%cI%x1f%s%x1f%B", sha])
    if proc.returncode != 0 or not proc.stdout:
        return None
    parents, date, subject, body = (proc.stdout.split("\x1f", 3) + ["", "", "", ""])[:4]
    return parents.strip(), date.strip(), subject.strip(), body


def patch_of(repo: Path, sha: str) -> str | None:
    proc = git(repo, ["diff-tree", "-p", "-r", "-M", "--no-color", "--no-commit-id", sha], timeout=180)
    if proc.returncode != 0:
        return None
    return proc.stdout


def eligible_diff(diff: str, firewall: dict[str, Any], funnel: Counter[str] | None = None) -> dict[str, Any] | None:
    def drop(reason: str) -> None:
        if funnel is not None:
            funnel[reason] += 1

    cleaned = scrub(diff)
    if cleaned is None:
        drop("drop_scrub")
        return None
    if len(cleaned) > MAX_CHARS:
        drop("drop_chars")
        return None
    n = changed_line_count(cleaned)
    if n < MIN_CHANGED or n > MAX_CHANGED:
        drop("drop_size")
        return None
    paths = changed_files(cleaned)
    lang = language_of(paths)
    if lang is None:
        drop("drop_language")
        return None
    tid = template_id(cleaned)
    if tid in firewall["templates"]:
        drop("drop_tune_template")
        return None
    return {
        "diff": cleaned, "changed_lines": n, "paths": paths,
        "language": lang, "template_id": tid, "test_only": test_only(paths),
    }


def spec_of(repo_dir: Path) -> str:
    proc = git(repo_dir, ["remote", "get-url", "origin"])
    url = (proc.stdout or "").strip()
    m = GITHUB_RE.search(url)
    if not m:
        raise RuntimeError(f"no github remote in {repo_dir.name}")
    return f"{m.group(1)}/{m.group(2)}".removesuffix(".git")


def collect_positives(repo_dir: Path, spec: str, firewall: dict[str, Any], funnel: Counter[str]) -> list[dict[str, Any]]:
    listed = git(repo_dir, ["log", "--grep=This reverts commit", "--format=%H"])
    revert_shas = [ln.strip() for ln in listed.stdout.splitlines() if ln.strip()]
    reverted: dict[str, str] = {}
    for rev in revert_shas:
        meta = commit_meta(repo_dir, rev)
        if not meta:
            funnel["revert_unreadable"] += 1
            continue
        _parents, _date, subject, body = meta
        m = REVERT_RE.search(body) or REVERT_RE.search(subject)
        if not m:
            funnel["revert_message_unparsed"] += 1
            continue
        intro = git(repo_dir, ["rev-parse", "--verify", f"{m.group(1)}^{{commit}}"])
        if intro.returncode != 0:
            funnel["intro_missing"] += 1
            continue
        intro_sha = intro.stdout.strip()
        reverted[intro_sha] = rev
    positives = []
    seen: set[str] = set()
    for intro_sha, rev in reverted.items():
        if intro_sha in seen:
            continue
        seen.add(intro_sha)
        if sha_blocked(intro_sha, firewall) or sha_blocked(rev, firewall):
            funnel["tune_sha"] += 1
            continue
        meta = commit_meta(repo_dir, intro_sha)
        if not meta:
            funnel["intro_unreadable"] += 1
            continue
        parents, date, subject, body = meta
        parent_list = parents.split()
        if len(parent_list) != 1:
            funnel["merge_or_root"] += 1
            continue
        if subject.lower().startswith("revert"):
            funnel["revert_of_revert"] += 1
            continue
        subject_s = scrub(subject) or ""
        body_s = scrub(body) or ""
        if subject_s == "" and EMAIL_RE.search(subject):
            funnel["scrub_drop"] += 1
            continue
        diff = patch_of(repo_dir, intro_sha)
        if diff is None:
            funnel["diff_failed"] += 1
            continue
        got = eligible_diff(diff, firewall, funnel)
        if got is None:
            continue
        rev_meta = commit_meta(repo_dir, rev)
        rev_subject = scrub(rev_meta[2]) if rev_meta else ""
        rev_body = scrub(rev_meta[3]) if rev_meta else ""
        if rev_subject is None or rev_body is None:
            funnel["scrub_drop"] += 1
            continue
        positives.append({
            "repo": spec, "commit": intro_sha, "parent": parent_list[0],
            "date": date, "subject": subject_s, "context_commit": rev,
            "context_subject": rev_subject or "",
            "bug_class": bug_class(rev_subject or "", rev_body or ""),
            **got,
        })
        funnel["positive_candidates"] += 1
    return positives


def control_for(
    repo_dir: Path, positive: dict[str, Any], firewall: dict[str, Any],
    used_shas: set[str], used_templates: set[str], reverted: set[str],
) -> dict[str, Any] | None:
    listed = git(repo_dir, ["rev-list", f"--max-count={NEARBY}", positive["commit"]])
    candidates = [ln.strip() for ln in listed.stdout.splitlines() if ln.strip()]
    best: dict[str, Any] | None = None
    best_gap = 10**9
    examined = 0
    for sha in candidates:
        if sha == positive["commit"] or sha in used_shas or sha in reverted:
            continue
        if sha_blocked(sha, firewall):
            continue
        meta = commit_meta(repo_dir, sha)
        if not meta:
            continue
        parents, date, subject, _body = meta
        if len(parents.split()) != 1:
            continue
        if subject.lower().startswith("revert") or FIX_RE.search(subject):
            continue
        subject_s = scrub(subject)
        if subject_s is None:
            continue
        diff = patch_of(repo_dir, sha)
        if diff is None:
            continue
        got = eligible_diff(diff, firewall, None)
        if got is None or got["template_id"] in used_templates:
            continue
        if got["language"] != positive["language"]:
            continue
        examined += 1
        gap = abs(got["changed_lines"] - positive["changed_lines"])
        if gap < best_gap:
            best_gap = gap
            parent = parents.split()[0]
            best = {
                "repo": positive["repo"], "commit": sha, "parent": parent,
                "date": date, "subject": subject_s, "context_commit": "",
                "context_subject": "", "bug_class": "control", **got,
            }
        if examined >= 12 and best is not None and best_gap <= max(5, positive["changed_lines"] // 2):
            break
        if examined >= 25 and best is not None:
            break
    return best


def case_record(item: dict[str, Any], role: str, pair_id: str) -> dict[str, Any]:
    diff = item["diff"]
    if not diff.endswith("\n"):
        diff += "\n"
    prompt = RUBRIC + "<<<DIFF_START>>>\n" + diff + "<<<DIFF_END>>>\n"
    cid_src = f"{item['repo']}\n{item['commit']}\n{role}"
    return {
        "case_id": "ys" + sha256_32(cid_src)[:16],
        "gold": "BUG" if role == "positive" else "CLEAN",
        "source_bug_id": item["commit"],
        "repo": item["repo"],
        "language": item["language"],
        "role": role,
        "pair_id": pair_id,
        "commit": item["commit"],
        "parent": item["parent"],
        "context_commit": item["context_commit"],
        "context_subject": item["context_subject"],
        "subject": item["subject"],
        "changed_lines": item["changed_lines"],
        "test_only": item["test_only"],
        "bug_class": item["bug_class"],
        "diff_sha256_32": sha256_32(diff),
        "template_id": item["template_id"],
        "shutter_settled": False,
        "prompt": prompt,
    }


def main() -> int:
    firewall = load_firewall()
    extra = list(_BENCH.rglob("*tune*"))
    extra_names = sorted(str(p.relative_to(_REPO)) for p in extra if p.is_file())
    funnel: Counter[str] = Counter()
    repos = sorted(p for p in SRC.iterdir() if (p / ".git").is_dir())
    by_repo: dict[str, list[dict[str, Any]]] = {}
    blocked_repos = []
    for repo_dir in repos:
        if repo_dir.name.startswith("."):
            continue
        try:
            spec = spec_of(repo_dir)
        except RuntimeError:
            funnel["no_remote"] += 1
            continue
        if repo_blocked(spec, firewall):
            blocked_repos.append(spec)
            funnel["repo_excluded"] += 1
            continue
        print(f"mine {spec}", flush=True)
        found = collect_positives(repo_dir, spec, firewall, funnel)
        # Stable order: older first, then sha.
        found.sort(key=lambda it: (it["date"], it["commit"]))
        # Drop template clones inside the repo before matching.
        kept = []
        seen_t: set[str] = set()
        for it in found:
            if it["template_id"] in seen_t:
                funnel["template_clone"] += 1
                continue
            seen_t.add(it["template_id"])
            kept.append(it)
        by_repo[spec] = kept
        print(f"  candidates {len(kept)}", flush=True)

    # Reverted shas per repo, for control exclusion.
    reverted_by_repo: dict[str, set[str]] = {}
    dirs = {spec_of(p): p for p in repos if (p / ".git").is_dir() and not p.name.startswith(".")}
    for spec, items in by_repo.items():
        reverted_by_repo[spec] = {it["commit"] for it in items}
        # Also every intro we saw, including ineligible ones, is a reverted sha.
        # collect_positives only returns eligibles. Rebuild the reverted set from messages.
        repo_dir = dirs[spec]
        listed = git(repo_dir, ["log", "--grep=This reverts commit", "--format=%H"])
        full: set[str] = set(reverted_by_repo[spec])
        for rev in listed.stdout.splitlines():
            meta = commit_meta(repo_dir, rev.strip())
            if not meta:
                continue
            m = REVERT_RE.search(meta[3]) or REVERT_RE.search(meta[2])
            if not m:
                continue
            intro = git(repo_dir, ["rev-parse", "--verify", f"{m.group(1)}^{{commit}}"])
            if intro.returncode == 0:
                full.add(intro.stdout.strip())
        reverted_by_repo[spec] = full

    used_shas: set[str] = set()
    used_templates: set[str] = set()
    used_ids: set[str] = set()
    per_repo: Counter[str] = Counter()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    specs = [s for s in sorted(by_repo) if by_repo[s]]
    # Round-robin, then a fill pass without the per-repo cap.
    for capped in (True, False):
        progress = True
        while progress and len(pairs) < TARGET_POSITIVES:
            progress = False
            for spec in specs:
                if len(pairs) >= TARGET_POSITIVES:
                    break
                if capped and per_repo[spec] >= PER_REPO_CAP:
                    continue
                repo_dir = dirs[spec]
                chosen = None
                for it in by_repo[spec]:
                    if it["commit"] in used_shas or it["template_id"] in used_templates:
                        continue
                    chosen = it
                    break
                if chosen is None:
                    continue
                ctrl = control_for(
                    repo_dir, chosen, firewall, used_shas | {chosen["commit"]},
                    used_templates | {chosen["template_id"]}, reverted_by_repo[spec],
                )
                # Consume the candidate either way so a positive with no control
                # does not stall the round-robin.
                by_repo[spec] = [it for it in by_repo[spec] if it["commit"] != chosen["commit"]]
                if ctrl is None:
                    funnel["no_control"] += 1
                    progress = True
                    continue
                used_shas.add(chosen["commit"])
                used_shas.add(ctrl["commit"])
                used_templates.add(chosen["template_id"])
                used_templates.add(ctrl["template_id"])
                per_repo[spec] += 1
                pairs.append((chosen, ctrl))
                funnel["pairs"] += 1
                progress = True

    records = []
    for pos, ctrl in pairs:
        pair_id = "pair" + sha256_32(pos["repo"] + pos["commit"])[:12]
        for item, role in ((pos, "positive"), (ctrl, "control")):
            rec = case_record(item, role, pair_id)
            if rec["case_id"] in firewall["ids"] or rec["case_id"] in used_ids:
                funnel["id_collision"] += 1
                continue
            if rec["source_bug_id"] in firewall["ids"] or sha_blocked(rec["source_bug_id"], firewall):
                funnel["late_sha_block"] += 1
                continue
            used_ids.add(rec["case_id"])
            records.append(rec)
    # Drop a pair if either side was removed.
    by_pair: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        by_pair[rec["pair_id"]].append(rec)
    records = [rec for group in by_pair.values() if len(group) == 2 for rec in group]
    records.sort(key=lambda r: (r["pair_id"], r["role"] != "positive", r["case_id"]))

    out_cases = _PKG / "cases.jsonl"
    with out_cases.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    classes = Counter(r["bug_class"] for r in records if r["role"] == "positive")
    langs = Counter(r["language"] for r in records if r["role"] == "positive")
    test_n = sum(1 for r in records if r["role"] == "positive" and r["test_only"])
    summary = {
        "target_positives": TARGET_POSITIVES,
        "n_pairs": sum(1 for r in records if r["role"] == "positive"),
        "n_cases": len(records),
        "n_templates": len({r["template_id"] for r in records}),
        "languages": dict(langs),
        "bug_class_from_revert_message": dict(classes),
        "test_only_positives": test_n,
        "per_repo": dict(per_repo),
        "blocked_repos": blocked_repos,
        "tune_files_read": firewall["tune_files_read"],
        "tune_paths_on_disk": extra_names,
        "firewall_counts": {
            "ids": len(firewall["ids"]), "shas": len(firewall["shas"]),
            "templates": len(firewall["templates"]), "shorts": sorted(firewall["shorts"]),
            "fulls": sorted(firewall["fulls"]),
        },
        "funnel": dict(funnel),
        "rules": {
            "min_changed": MIN_CHANGED, "max_changed": MAX_CHANGED, "max_chars": MAX_CHARS,
            "per_repo_cap_first_pass": PER_REPO_CAP, "nearby": NEARBY,
            "control": "one single-parent non-reverted commit per positive, same repo and language, subject is not a fix or revert",
            "positive": "single-parent commit named by a later 'This reverts commit' on the default branch",
        },
    }
    (_PKG / "funnel.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("n_pairs", "n_cases", "n_templates", "languages", "funnel")}, indent=1))
    return 0 if summary["n_pairs"] >= TARGET_POSITIVES else 3


if __name__ == "__main__":
    raise SystemExit(main())
