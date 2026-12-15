#!/usr/bin/env python3
"""Automatic drift check for summonr-lab-data.

Verifies consistency across:
1. Corpus counts: benchmarks/bug_corpus/corpus.jsonl (total + status breakdown)
   and tune/holdout splits vs. the newest MANIFEST.jsonl row with corpus_* fields.
   With --check-report, also checks OVERNIGHT-BUG-CAMPAIGN-REPORT.md quotes the
   current corpus_version and fixed_reverified count.
2. Checksums: every path -> sha256 mapping in the newest MANIFEST.jsonl row per
   checksum field (sha256, corpus_sha256, split_sha256s, <prefix>_sha256 +
   <prefix>_path, and repo-path *_sha256s dicts), reporting missing files
   separately from mismatches.
3. Notebook numbering: duplicate "## Entry NNN" numbers (respecting an optional
   allowlist for known historical duplicates) and backwards entry numbers in
   benchmarks/LAB-NOTEBOOK.md.

Exits 0 when clean, or 1 with one line per problem on stdout.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import posixpath
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

CORPUS_REL = "benchmarks/bug_corpus/corpus.jsonl"
TUNE_REL = "benchmarks/bug_corpus/splits/tune.jsonl"
HOLDOUT_REL = "benchmarks/bug_corpus/splits/holdout.jsonl"
MANIFEST_REL = "benchmarks/MANIFEST.jsonl"
NOTEBOOK_REL = "benchmarks/LAB-NOTEBOOK.md"
REPORT_REL = "benchmarks/OVERNIGHT-BUG-CAMPAIGN-REPORT.md"
DEFAULT_ALLOWLIST_REL = "benchmarks/tools/drift_check_allowlist.txt"

CORPUS_STATUSES = (
    "fixed_reverified",
    "catalogued",
    "open",
    "wontfix_documented",
)

CORPUS_COUNT_FIELDS = (
    "corpus_total_clean",
    "corpus_fixed_reverified",
    "corpus_open",
    "corpus_wontfix_documented",
    "corpus_catalogued",
    "corpus_tune_count",
    "corpus_holdout_count",
)

ENTRY_HEADING_RE = re.compile(r"^##\s+Entry\s+(\d+)\b")


@dataclasses.dataclass(frozen=True)
class ChecksumTarget:
    row_line: int
    field: str
    rel_path: str
    expected: str


@dataclasses.dataclass
class DriftReport:
    problems: list[str] = dataclasses.field(default_factory=list)
    corpus_checked: bool = False
    corpus_manifest_row: int | None = None
    report_checked: bool = False
    checksums_checked: int = 0
    notebook_entries_checked: int = 0


def _norm_rel(path_str: str) -> str:
    return posixpath.normpath(path_str.replace("\\", "/"))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_nonempty_lines(path: Path) -> int:
    count = 0
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                count += 1
    return count


def load_manifest(manifest_path: Path) -> tuple[list[tuple[int, dict[str, Any]]], list[str]]:
    problems: list[str] = []
    rows: list[tuple[int, dict[str, Any]]] = []
    if not manifest_path.is_file():
        problems.append(f"manifest_missing: {manifest_path}")
        return rows, problems
    with manifest_path.open("r", encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, 1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                problems.append(f"manifest_invalid_json: line {lineno}: {exc.msg}")
                continue
            if not isinstance(obj, dict):
                problems.append(f"manifest_invalid_row: line {lineno}: expected JSON object")
                continue
            rows.append((lineno, obj))
    return rows, problems


def check_corpus_counts(
    repo_root: Path,
    manifest_rows: list[tuple[int, dict[str, Any]]],
    *,
    check_report: bool = False,
) -> tuple[list[str], int | None]:
    problems: list[str] = []

    corpus_row_info: tuple[int, dict[str, Any]] | None = None
    for lineno, row in manifest_rows:
        if any(k in row for k in CORPUS_COUNT_FIELDS):
            corpus_row_info = (lineno, row)

    if corpus_row_info is None:
        problems.append("corpus_manifest_missing: no MANIFEST.jsonl row contains corpus_* count fields")
        return problems, None

    row_line, manifest_row = corpus_row_info

    corpus_path = repo_root / CORPUS_REL
    actual_total: int | None = None
    status_counts: Counter[str] = Counter()
    if not corpus_path.is_file():
        problems.append(f"corpus_missing: {CORPUS_REL}")
    else:
        total = 0
        with corpus_path.open("r", encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, 1):
                stripped = raw.strip()
                if not stripped:
                    continue
                total += 1
                try:
                    rec = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    problems.append(f"corpus_invalid_json: {CORPUS_REL}:{lineno}: {exc.msg}")
                    continue
                if isinstance(rec, dict):
                    status = rec.get("status")
                    if isinstance(status, str):
                        status_counts[status] += 1
        actual_total = total

    tune_path = repo_root / TUNE_REL
    actual_tune: int | None = None
    if not tune_path.is_file():
        problems.append(f"corpus_split_missing: {TUNE_REL}")
    else:
        actual_tune = _count_nonempty_lines(tune_path)

    holdout_path = repo_root / HOLDOUT_REL
    actual_holdout: int | None = None
    if not holdout_path.is_file():
        problems.append(f"corpus_split_missing: {HOLDOUT_REL}")
    else:
        actual_holdout = _count_nonempty_lines(holdout_path)

    actual_map: dict[str, int | None] = {
        "corpus_total_clean": actual_total,
        "corpus_fixed_reverified": status_counts["fixed_reverified"] if actual_total is not None else None,
        "corpus_open": status_counts["open"] if actual_total is not None else None,
        "corpus_wontfix_documented": status_counts["wontfix_documented"] if actual_total is not None else None,
        "corpus_catalogued": status_counts["catalogued"] if actual_total is not None else None,
        "corpus_tune_count": actual_tune,
        "corpus_holdout_count": actual_holdout,
    }

    for field in CORPUS_COUNT_FIELDS:
        if field not in manifest_row:
            problems.append(f"corpus_manifest_field_missing: {field} missing in MANIFEST row {row_line}")
            continue
        expected = manifest_row[field]
        actual = actual_map[field]
        if actual is None:
            continue
        if expected != actual:
            problems.append(
                f"corpus_count_mismatch: {field} manifest={expected} actual={actual} (row {row_line})"
            )

    if check_report:
        report_path = repo_root / REPORT_REL
        if not report_path.is_file():
            problems.append(f"report_missing: {REPORT_REL}")
        else:
            report_text = report_path.read_text(encoding="utf-8")
            corpus_version = manifest_row.get("corpus_version")
            if corpus_version is None:
                problems.append(
                    f"report_check_missing_version: corpus_version missing in MANIFEST row {row_line}"
                )
            else:
                ver_str = str(corpus_version)
                if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(ver_str)}(?![A-Za-z0-9_])", report_text, re.IGNORECASE):
                    problems.append(
                        f"report_version_mismatch: {REPORT_REL} does not quote corpus_version={ver_str} (row {row_line})"
                    )
            expected_fixed = manifest_row.get("corpus_fixed_reverified")
            if expected_fixed is None:
                problems.append(
                    f"report_check_missing_fixed: corpus_fixed_reverified missing in MANIFEST row {row_line}"
                )
            else:
                raw_num = str(expected_fixed)
                comma_num = f"{int(expected_fixed):,}" if isinstance(expected_fixed, int) else raw_num
                num_alt = f"{re.escape(comma_num)}|{re.escape(raw_num)}" if comma_num != raw_num else re.escape(raw_num)
                if not re.search(rf"(?<![0-9,])(?:{num_alt})(?![0-9,])", report_text):
                    problems.append(
                        f"report_fixed_count_mismatch: {REPORT_REL} does not quote fixed_reverified={expected_fixed} (row {row_line})"
                    )

    return problems, row_line


def _extract_row_checksums(row_line: int, row: dict[str, Any]) -> list[ChecksumTarget]:
    """Extract repo-relative (field, path, sha256) mappings from a single MANIFEST row."""
    targets: list[ChecksumTarget] = []

    if isinstance(row.get("sha256"), str) and row["sha256"].strip():
        p = row.get("result_path") or row.get("path")
        if isinstance(p, str) and p.strip():
            targets.append(ChecksumTarget(row_line, "sha256", _norm_rel(p.strip()), row["sha256"].strip().lower()))

    for key, val in row.items():
        if key == "sha256":
            continue
        if key.endswith("_sha256") and isinstance(val, str) and val.strip():
            prefix = key[: -len("_sha256")]
            p = row.get(f"{prefix}_path")
            if not isinstance(p, str) or not p.strip():
                if key == "corpus_sha256":
                    p = CORPUS_REL
                else:
                    continue
            targets.append(ChecksumTarget(row_line, key, _norm_rel(p.strip()), val.strip().lower()))
        elif key.endswith("_sha256s") and isinstance(val, dict):
            # split_sha256s always maps repo paths; other *_sha256s dicts (e.g.
            # live_ritual_sha256s) may list bare external filenames rather than
            # repo-relative paths, so only treat keys containing '/' as repo paths.
            for dp, dsha in val.items():
                if not isinstance(dp, str) or not dp.strip() or not isinstance(dsha, str) or not dsha.strip():
                    continue
                if key != "split_sha256s" and "/" not in dp:
                    continue
                targets.append(ChecksumTarget(row_line, key, _norm_rel(dp.strip()), dsha.strip().lower()))

    return targets


def check_checksums(
    repo_root: Path,
    manifest_rows: list[tuple[int, dict[str, Any]]],
    *,
    all_rows: bool = False,
) -> tuple[list[str], int]:
    problems: list[str] = []

    if all_rows:
        # Keep the newest row(s) per unique normalized path across all rows.
        by_path: dict[str, list[ChecksumTarget]] = {}
        for row_line, row in manifest_rows:
            for target in _extract_row_checksums(row_line, row):
                existing = by_path.get(target.rel_path)
                if not existing or target.row_line > existing[0].row_line:
                    by_path[target.rel_path] = [target]
                elif target.row_line == existing[0].row_line:
                    existing.append(target)
        targets = [t for group in by_path.values() for t in group]
    else:
        # Default: keep the newest row per checksum field, then if a newer row
        # updated the same path via a different field (e.g. split_sha256s
        # superseding an older corpus_sha256), keep the newer row's digest.
        newest_per_field: dict[str, list[ChecksumTarget]] = {}
        for row_line, row in manifest_rows:
            row_targets = _extract_row_checksums(row_line, row)
            grouped: dict[str, list[ChecksumTarget]] = {}
            for t in row_targets:
                grouped.setdefault(t.field, []).append(t)
            for field, group in grouped.items():
                newest_per_field[field] = group

        by_path_latest: dict[str, list[ChecksumTarget]] = {}
        for group in newest_per_field.values():
            for target in group:
                existing = by_path_latest.get(target.rel_path)
                if not existing or target.row_line > existing[0].row_line:
                    by_path_latest[target.rel_path] = [target]
                elif target.row_line == existing[0].row_line:
                    existing.append(target)
        targets = [t for group in by_path_latest.values() for t in group]

    targets.sort(key=lambda t: (t.rel_path, t.row_line, t.field))

    for target in targets:
        file_path = repo_root / target.rel_path
        if not file_path.is_file():
            problems.append(
                f"checksum_missing: {target.rel_path} (field={target.field}, row={target.row_line})"
            )
            continue
        actual = _sha256_file(file_path)
        if actual != target.expected:
            problems.append(
                f"checksum_mismatch: {target.rel_path} expected={target.expected} actual={actual} "
                f"(field={target.field}, row={target.row_line})"
            )

    return problems, len(targets)


def load_allowlist(path: Path) -> tuple[dict[int, int | None], list[str]]:
    """Load notebook duplicate allowlist: '<entry_number> [<max_occurrences>]'."""
    allowlist: dict[int, int | None] = {}
    problems: list[str] = []
    if not path.is_file():
        problems.append(f"allowlist_missing: {path}")
        return allowlist, problems
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) not in (1, 2):
            problems.append(f"allowlist_invalid: {path}:{lineno}: expected '<entry_num> [<max_occurrences>]'")
            continue
        try:
            entry_num = int(parts[0])
            max_occ = int(parts[1]) if len(parts) == 2 else None
        except ValueError:
            problems.append(f"allowlist_invalid: {path}:{lineno}: non-integer value")
            continue
        if max_occ is not None and max_occ < 1:
            problems.append(f"allowlist_invalid: {path}:{lineno}: max_occurrences must be >= 1")
            continue
        allowlist[entry_num] = max_occ
    return allowlist, problems


def check_notebook(
    repo_root: Path,
    allowlist: dict[int, int | None],
) -> tuple[list[str], int]:
    problems: list[str] = []
    notebook_path = repo_root / NOTEBOOK_REL
    if not notebook_path.is_file():
        problems.append(f"notebook_missing: {NOTEBOOK_REL}")
        return problems, 0

    entries: list[tuple[int, int, str]] = []
    in_fence = False
    with notebook_path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.lstrip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = ENTRY_HEADING_RE.match(line)
            if m:
                raw_num = m.group(1)
                entries.append((lineno, int(raw_num), raw_num))

    first_seen: dict[int, tuple[int, str]] = {}
    counts: Counter[int] = Counter()
    prev: tuple[int, int, str] | None = None

    for lineno, num, raw_num in entries:
        counts[num] += 1
        occ = counts[num]
        if num in first_seen:
            first_line, first_raw = first_seen[num]
            allowed = allowlist.get(num, 1)
            if allowed is not None and occ > allowed:
                problems.append(
                    f"notebook_duplicate: line {lineno}: Entry {raw_num} duplicates Entry {first_raw} "
                    f"(first at line {first_line}, occurrence {occ}, allowed={allowed})"
                )
        else:
            first_seen[num] = (lineno, raw_num)

        if prev is not None and num < prev[1]:
            problems.append(
                f"notebook_backwards: line {lineno}: Entry {raw_num} follows Entry {prev[2]} (line {prev[0]})"
            )
        prev = (lineno, num, raw_num)

    return problems, len(entries)


def run_checks(
    repo_root: Path,
    *,
    check_report: bool = False,
    allowlist_path: Path | None = None,
    use_allowlist: bool = True,
    all_checksum_rows: bool = False,
) -> DriftReport:
    report = DriftReport(report_checked=check_report)

    manifest_rows, manifest_problems = load_manifest(repo_root / MANIFEST_REL)
    report.problems.extend(manifest_problems)

    if manifest_rows:
        corpus_problems, corpus_row = check_corpus_counts(
            repo_root, manifest_rows, check_report=check_report
        )
        report.corpus_checked = True
        report.corpus_manifest_row = corpus_row
        report.problems.extend(corpus_problems)

        checksum_problems, checksum_count = check_checksums(
            repo_root, manifest_rows, all_rows=all_checksum_rows
        )
        report.checksums_checked = checksum_count
        report.problems.extend(checksum_problems)

    allowlist: dict[int, int | None] = {}
    if use_allowlist:
        if allowlist_path is not None:
            al, al_problems = load_allowlist(allowlist_path)
            allowlist = al
            report.problems.extend(al_problems)
        else:
            default_al = repo_root / DEFAULT_ALLOWLIST_REL
            if default_al.is_file():
                al, al_problems = load_allowlist(default_al)
                allowlist = al
                report.problems.extend(al_problems)

    nb_problems, nb_count = check_notebook(repo_root, allowlist)
    report.notebook_entries_checked = nb_count
    report.problems.extend(nb_problems)

    return report


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check summonr-lab-data for internal drift.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=_default_repo_root(),
        help="Path to the summonr-lab-data repository root (default: auto-detected).",
    )
    parser.add_argument(
        "--check-report",
        action="store_true",
        help="Also verify OVERNIGHT-BUG-CAMPAIGN-REPORT.md quotes current corpus_version and fixed_reverified.",
    )
    parser.add_argument(
        "--allowlist",
        type=Path,
        default=None,
        help="Path to notebook duplicate allowlist file (default: benchmarks/tools/drift_check_allowlist.txt if present).",
    )
    parser.add_argument(
        "--no-allowlist",
        action="store_true",
        help="Ignore any notebook duplicate allowlist file.",
    )
    parser.add_argument(
        "--all-checksum-rows",
        action="store_true",
        help="Check newest checksum per unique path across all MANIFEST rows (default: newest row per field).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print a summary line when no problems are found.",
    )
    args = parser.parse_args(argv)

    report = run_checks(
        args.repo_root.resolve(),
        check_report=args.check_report,
        allowlist_path=args.allowlist,
        use_allowlist=not args.no_allowlist,
        all_checksum_rows=args.all_checksum_rows,
    )

    if report.problems:
        for line in report.problems:
            print(line)
        return 1

    if args.verbose:
        print(
            f"OK: corpus_row={report.corpus_manifest_row} "
            f"report_checked={report.report_checked} "
            f"checksums_checked={report.checksums_checked} "
            f"notebook_entries={report.notebook_entries_checked}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
