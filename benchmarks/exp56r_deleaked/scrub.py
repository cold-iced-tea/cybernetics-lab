#!/usr/bin/env python3
"""Privacy scrub for lab-data repositories and Exp 56r artifacts.

In full-tree mode (the default), audits every file returned by `git ls-files`
and prints `scrub_status=CLEAN` only when the entire tracked tree is clean.
Also supports unified-diff mode (`--diff` / `--diff-file`) and explicit file
paths. Reports findings as `path:line: rule` without printing file contents,
and exits non-zero on any finding.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Sequence

HOME_PATH_RE = re.compile(r"/home/[A-Za-z0-9._-]+")
# Fragmented so this file does not contain the literal prefix it searches for.
TILDE_PATH_RE = re.compile(r"(?<![A-Za-z0-9_./])" + "~" + "/")
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])"
)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_GENERIC_USERNAMES = frozenset({"root", "user", "runner", "ubuntu", "nobody"})


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}"


@dataclass(frozen=True)
class AllowlistEntry:
    path: str
    rules: frozenset[str]
    reason: str


# Explicit, auditable allowlist for full-tree mode. Entries only suppress the
# listed rule(s) for the exact repo-relative path; any other rule violation on
# the same file (for example a newly introduced local_username or live secret)
# still fails the scrub.
ALLOWLIST: tuple[AllowlistEntry, ...] = (
    # Frozen / SHA-256-pinned benchmark slices (immutable; hashes verified by
    # slice_manifest*.json, dataset_manifest*.json, or exp61 datasets.py).
    AllowlistEntry(
        path="benchmarks/exp62_external_yardstick/cases.jsonl",
        rules=frozenset({"tilde_path"}),
        reason=(
            "Pinned in benchmarks/exp62_external_yardstick/slice_manifest.json; "
            "mined third-party OSS diffs containing generic home-tilde code examples."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/exp62_external_yardstick/cases.marker-repair.jsonl",
        rules=frozenset({"tilde_path"}),
        reason=(
            "Pinned in benchmarks/exp62_external_yardstick/slice_manifest.marker-repair.json; "
            "mined third-party OSS diffs containing generic home-tilde code examples."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/bug_corpus/shards/exp55_redteam_32b_holdout.jsonl",
        rules=frozenset({"email", "home_path"}),
        reason=(
            "SHA-256 pinned in benchmarks/exp61_reasoning_levels/datasets.py; "
            "synthetic /home/<user> fixture and Flask route-decorator diff false positive."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/bug_corpus/shards/exp55_redteam_32b_tune.jsonl",
        rules=frozenset({"home_path"}),
        reason=(
            "Referenced tune slice in clean-slice prereg.json files; "
            "synthetic /home/<user> JS fixture."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/bug_corpus/splits/holdout.jsonl",
        rules=frozenset({"home_path", "tilde_path"}),
        reason=(
            "Frozen calibration holdout split; contains generic cache-dir doc "
            "example and synthetic /home/<user> privacy-test fixtures."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/exp57_native_marain/bench3_holdout_200.json",
        rules=frozenset({"home_path"}),
        reason=(
            "SHA-256 pinned in benchmarks/exp57_native_marain/dataset_manifest.json "
            "and exp61_reasoning_levels/datasets.py; synthetic /home/<user> placeholder."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/exp57_native_marain/train_sft_tune.jsonl",
        rules=frozenset({"home_path"}),
        reason=(
            "SHA-256 pinned in benchmarks/exp57_native_marain/dataset_manifest.json; "
            "synthetic /home/<user> JS fixture."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/exp58_antibody_grpo/train_sft_exp58_tune.jsonl",
        rules=frozenset({"home_path"}),
        reason=(
            "SHA-256 pinned in benchmarks/exp58_antibody_grpo/dataset_manifest_exp58.json; "
            "synthetic /home/<user> JS fixture."
        ),
    ),
    AllowlistEntry(
        path="benchmarks/exp58_antibody_grpo/clean_real_diffs_60.jsonl",
        rules=frozenset({"secret_marker"}),
        reason=(
            "Frozen mined real-diff slice referenced by exp56r/exp59 dataset manifests; "
            "audited: line 19 only mentions the GEMINI API env-var name (no credential)."
        ),
    ),
    # Verified placeholder secret-name docs, CLI/backend defaults, and unit tests
    # (audited: zero live credentials; only env-var name and synthetic FAKE_KEY).
    AllowlistEntry(
        path="benchmarks/exp61_reasoning_levels/README.md",
        rules=frozenset({"secret_marker"}),
        reason="Audited docs: CLI --api-key-env example naming the Gemini API env var only.",
    ),
    AllowlistEntry(
        path="benchmarks/exp61_reasoning_levels/backends.py",
        rules=frozenset({"secret_marker"}),
        reason="Audited code: docstring and default env-var name parameter only (no credential).",
    ),
    AllowlistEntry(
        path="benchmarks/exp61_reasoning_levels/cli.py",
        rules=frozenset({"secret_marker"}),
        reason="Audited code: --api-key-env argparse default env-var name only (no credential).",
    ),
    AllowlistEntry(
        path="benchmarks/exp61_reasoning_levels/tests/test_exp61_reasoning_levels.py",
        rules=frozenset({"secret_marker"}),
        reason="Audited tests: synthetic FAKE_KEY and missing-env-var assertion only.",
    ),
    # Verbatim upstream third-party benchmark documentation.
    AllowlistEntry(
        path="external/tatqa/README.upstream.md",
        rules=frozenset({"email"}),
        reason="Verbatim upstream TAT-QA README containing public academic author contact.",
    ),
)

ALLOWLIST_MAP: dict[str, frozenset[str]] = {
    entry.path: entry.rules for entry in ALLOWLIST
}


def is_allowlisted(
    path: str,
    rule: str,
    allowlist: dict[str, frozenset[str]] | None = None,
) -> bool:
    """Return True if (repo-relative path, rule) is explicitly allowlisted."""
    table = ALLOWLIST_MAP if allowlist is None else allowlist
    normalized = path.replace("\\", "/")
    rules = table.get(normalized)
    return bool(rules and rule in rules)


def _secret_re() -> re.Pattern[str]:
    # Fragments, so this file does not contain the markers it searches for.
    parts = [
        "GEMINI_" + "API_KEY",
        "-----BEGIN " + "PRIVATE KEY-----",
        "-----BEGIN " + "RSA PRIVATE KEY-----",
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    ]
    akia = "AKIA" + r"[0-9A-Z]{16}"
    return re.compile("|".join(re.escape(p) for p in parts) + "|" + akia)


SECRET_RE = _secret_re()


def default_local_usernames() -> list[str]:
    """Return deduplicated local account names detected from the environment."""
    candidates: list[str] = []
    home_name = Path.home().name
    if home_name:
        candidates.append(home_name)
    for var in ("USER", "LOGNAME"):
        val = os.environ.get(var, "").strip()
        if val:
            candidates.append(val)
    try:
        user = getpass.getuser().strip()
        if user:
            candidates.append(user)
    except Exception:
        pass

    seen: set[str] = set()
    out: list[str] = []
    for name in candidates:
        low = name.lower()
        if len(name) < 3 or low in _GENERIC_USERNAMES or low in seen:
            continue
        seen.add(low)
        out.append(name)
    return out


def _compile_username_res(usernames: Sequence[str]) -> list[re.Pattern[str]]:
    patterns: list[re.Pattern[str]] = []
    seen: set[str] = set()
    for name in usernames:
        cleaned = name.strip()
        if not cleaned or cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        patterns.append(re.compile(rf"\b{re.escape(cleaned)}\b", re.IGNORECASE))
    return patterns


def scan_line(
    line: str,
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
    _username_res: Sequence[re.Pattern[str]] | None = None,
) -> list[str]:
    """Return rule names triggered by a single line of file content."""
    resolved_home = str(Path.home()) if home_dir is None else home_dir
    user_res = (
        _username_res
        if _username_res is not None
        else _compile_username_res(
            default_local_usernames() if usernames is None else usernames
        )
    )

    found: list[str] = []
    if HOME_PATH_RE.search(line) or (
        resolved_home and resolved_home != "/" and resolved_home in line
    ):
        found.append("home_path")
    if TILDE_PATH_RE.search(line):
        found.append("tilde_path")
    if any(pat.search(line) for pat in user_res):
        found.append("local_username")
    if EMAIL_RE.search(line):
        found.append("email")
    if SECRET_RE.search(line):
        found.append("secret_marker")
    return found


def scan_text(
    path: str,
    text: str,
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
) -> list[Finding]:
    """Scan full text (without diff markers) and return line-numbered findings."""
    resolved_home = str(Path.home()) if home_dir is None else home_dir
    user_res = _compile_username_res(
        default_local_usernames() if usernames is None else usernames
    )
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule in scan_line(
            line, home_dir=resolved_home, _username_res=user_res
        ):
            findings.append(Finding(path=path, line=lineno, rule=rule))
    return findings


def _is_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:8192]


def scan_file(
    path: Path,
    *,
    display_path: str | None = None,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
) -> list[Finding]:
    """Scan a single file on disk, skipping binary files."""
    raw = path.read_bytes()
    if _is_binary(raw):
        return []
    text = raw.decode("utf-8", errors="ignore")
    return scan_text(
        display_path or str(path),
        text,
        home_dir=home_dir,
        usernames=usernames,
    )


def hits_for(
    path: Path,
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
) -> list[str]:
    """Return unique rule names triggered by a file (backwards-compatible API)."""
    findings = scan_file(path, home_dir=home_dir, usernames=usernames)
    return list(dict.fromkeys(f.rule for f in findings))


def _parse_diff_header_path(raw_path: str) -> str | None:
    token = raw_path.split("\t", 1)[0].strip()
    if token == "/dev/null":
        return None
    if token.startswith('"') and token.endswith('"') and len(token) >= 2:
        token = token[1:-1]
    if token.startswith("b/"):
        token = token[2:]
    return token


def scan_diff_text(
    diff_text: str,
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
) -> list[Finding]:
    """Scan a unified diff, stripping column-0 diff markers (+, -, space).

    Headers (`diff --git`, `---`, `+++`, `@@`) are parsed for file path and
    line numbers rather than scanned as content. Removed lines (`-`) are
    skipped so deletions do not fail a diff scrub, while added (`+`) and
    context (` `) lines have their column-0 marker stripped before scanning.
    """
    resolved_home = str(Path.home()) if home_dir is None else home_dir
    user_res = _compile_username_res(
        default_local_usernames() if usernames is None else usernames
    )

    findings: list[Finding] = []
    current_path: str | None = None
    in_hunk = False
    old_rem = 0
    new_rem = 0
    new_line = 0

    for raw_line in diff_text.splitlines():
        if not in_hunk:
            if raw_line.startswith("diff --git "):
                current_path = None
                continue
            if raw_line.startswith("+++ "):
                current_path = _parse_diff_header_path(raw_line[4:])
                continue
            if raw_line.startswith("--- "):
                continue
            match = HUNK_RE.match(raw_line)
            if match:
                old_rem = int(match.group(2)) if match.group(2) is not None else 1
                new_line = int(match.group(3))
                new_rem = int(match.group(4)) if match.group(4) is not None else 1
                in_hunk = old_rem > 0 or new_rem > 0
            continue

        if raw_line.startswith("\\ "):
            continue

        if raw_line == "":
            old_rem -= 1
            new_rem -= 1
            new_line += 1
        else:
            marker = raw_line[0]
            content = raw_line[1:]
            if marker == "+":
                if current_path is not None:
                    for rule in scan_line(
                        content, home_dir=resolved_home, _username_res=user_res
                    ):
                        findings.append(
                            Finding(path=current_path, line=new_line, rule=rule)
                        )
                new_line += 1
                new_rem -= 1
            elif marker == " ":
                if current_path is not None:
                    for rule in scan_line(
                        content, home_dir=resolved_home, _username_res=user_res
                    ):
                        findings.append(
                            Finding(path=current_path, line=new_line, rule=rule)
                        )
                old_rem -= 1
                new_rem -= 1
                new_line += 1
            elif marker == "-":
                old_rem -= 1
            else:
                in_hunk = False
                continue

        if old_rem <= 0 and new_rem <= 0:
            in_hunk = False

    return findings


def tracked_files(repo: Path) -> list[str]:
    """Return every tracked file path from `git ls-files -z`."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z"],
        check=True,
        capture_output=True,
    )
    raw = proc.stdout.decode("utf-8", errors="surrogateescape")
    return [entry for entry in raw.split("\0") if entry]


def scan_tracked_tree(
    repo: Path,
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
    use_allowlist: bool = True,
    allowlist: dict[str, frozenset[str]] | None = None,
) -> list[Finding]:
    """Audit every tracked file returned by `git ls-files` in `repo`."""
    findings: list[Finding] = []
    for rel in tracked_files(repo):
        full = repo / rel
        if full.is_symlink() or not full.is_file():
            continue
        file_findings = scan_file(
            full,
            display_path=rel,
            home_dir=home_dir,
            usernames=usernames,
        )
        if use_allowlist:
            file_findings = [
                f for f in file_findings if not is_allowlisted(f.path, f.rule, allowlist)
            ]
        findings.extend(file_findings)
    return findings


def scan_git_diff(
    repo: Path,
    diff_spec: str = "",
    *,
    home_dir: str | None = None,
    usernames: Sequence[str] | None = None,
) -> list[Finding]:
    """Run `git diff` in `repo` and audit the resulting unified diff."""
    cmd = [
        "git",
        "-C",
        str(repo),
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-prefix",
        "--unified=3",
    ]
    if diff_spec:
        cmd.append(diff_spec)
    proc = subprocess.run(cmd, check=True, capture_output=True)
    diff_text = proc.stdout.decode("utf-8", errors="ignore")
    return scan_diff_text(diff_text, home_dir=home_dir, usernames=usernames)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Audit tracked files (default) or a unified diff for private paths, "
            "local usernames, unredacted emails, and secret markers."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--full-tree",
        action="store_true",
        help="Audit every file from `git ls-files` (default when no files/diff given).",
    )
    mode.add_argument(
        "--diff",
        nargs="?",
        const="",
        default=None,
        metavar="SPEC",
        help="Audit `git diff [SPEC]` output instead of the full tracked tree.",
    )
    mode.add_argument(
        "--diff-file",
        default=None,
        metavar="PATH",
        help="Audit a unified diff from PATH (or '-' for stdin).",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="Git repository root for full-tree and --diff modes (default: cwd).",
    )
    parser.add_argument(
        "--username",
        action="append",
        default=None,
        help="Additional local username to flag (repeatable).",
    )
    parser.add_argument(
        "--no-allowlist",
        action="store_true",
        help="Disable the built-in allowlist in full-tree mode.",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Explicit file paths to scan (does not emit scrub_status=CLEAN).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv[1:])

    usernames: list[str] | None = None
    if args.username:
        usernames = default_local_usernames() + list(args.username)

    if args.files and (args.full_tree or args.diff is not None or args.diff_file is not None):
        parser.error("positional files cannot be combined with --full-tree, --diff, or --diff-file")

    if args.diff is not None:
        try:
            findings = scan_git_diff(args.repo, args.diff, usernames=usernames)
        except subprocess.CalledProcessError as exc:
            print(f"error: git diff failed: {exc}", file=sys.stderr)
            return 2
        status_key = "scrub_diff_status"
    elif args.diff_file is not None:
        if args.diff_file == "-":
            diff_text = sys.stdin.read()
        else:
            diff_path = Path(args.diff_file)
            if not diff_path.is_file():
                print(f"{args.diff_file}:0: missing")
                print("scrub_diff_status=DIRTY")
                return 1
            diff_text = diff_path.read_text(encoding="utf-8", errors="ignore")
        findings = scan_diff_text(diff_text, usernames=usernames)
        status_key = "scrub_diff_status"
    elif args.files:
        findings = []
        for raw in args.files:
            path = Path(raw)
            if not path.is_file():
                findings.append(Finding(path=raw, line=0, rule="missing"))
                continue
            findings.extend(scan_file(path, display_path=raw, usernames=usernames))
        status_key = "scrub_files_status"
    else:
        try:
            findings = scan_tracked_tree(
                args.repo,
                usernames=usernames,
                use_allowlist=not args.no_allowlist,
            )
        except subprocess.CalledProcessError as exc:
            print(f"error: git ls-files failed: {exc}", file=sys.stderr)
            return 2
        status_key = "scrub_status"

    for finding in findings:
        print(finding.format())
    if findings:
        print(f"{status_key}=DIRTY")
        return 1
    print(f"{status_key}=CLEAN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
