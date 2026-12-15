"""Tests for benchmarks/tools/drift_check.py. Small local fixture trees only."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "drift_check", REPO / "benchmarks" / "tools" / "drift_check.py"
)
dc = importlib.util.module_from_spec(_spec)
sys.modules["drift_check"] = dc
_spec.loader.exec_module(dc)  # type: ignore[union-attr]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = text.encode("utf-8")
    path.write_bytes(raw)
    return _sha256_bytes(raw)


def _write_jsonl(path: Path, rows: list[dict]) -> str:
    text = "".join(json.dumps(r) + "\n" for r in rows)
    return _write(path, text)


class DriftCheckFixtureCase(unittest.TestCase):
    """Builds a small, self-consistent lab-data fixture tree per test."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="drift-check-test-"))
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self._build_clean_tree()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build_clean_tree(self) -> None:
        corpus_rows = [
            {"id": "b1", "status": "fixed_reverified"},
            {"id": "b2", "status": "fixed_reverified"},
            {"id": "b3", "status": "catalogued"},
            {"id": "b4", "status": "open"},
            {"id": "b5", "status": "wontfix_documented"},
        ]
        tune_rows = corpus_rows[:3]
        holdout_rows = corpus_rows[3:]

        corpus_sha = _write_jsonl(self.root / dc.CORPUS_REL, corpus_rows)
        tune_sha = _write_jsonl(self.root / dc.TUNE_REL, tune_rows)
        holdout_sha = _write_jsonl(self.root / dc.HOLDOUT_REL, holdout_rows)

        result_sha = _write(self.root / "benchmarks/results/exp99.json", '{"ok": true}\n')
        rows_sha = _write(self.root / "benchmarks/results/exp99_rows.jsonl", '{"r": 1}\n')

        self.manifest_rows = [
            # Older corpus row with stale counts & corpus_sha256 (should be superseded)
            {
                "experiment": "corpus_v1",
                "corpus_version": "v1",
                "corpus_total_clean": 1,
                "corpus_fixed_reverified": 1,
                "corpus_open": 0,
                "corpus_wontfix_documented": 0,
                "corpus_catalogued": 0,
                "corpus_tune_count": 1,
                "corpus_holdout_count": 0,
                "corpus_sha256": "0" * 64,
                "result_path": "benchmarks/results/old_gone.json",
                "sha256": "1" * 64,
                "live_ritual_sha256s": {"external-ritual.yaml": "2" * 64},
                "leyline_binary_sha256": "3" * 64,
            },
            # Current corpus row
            {
                "experiment": "corpus_v2",
                "corpus_version": "v2",
                "corpus_total_clean": 5,
                "corpus_fixed_reverified": 2,
                "corpus_open": 1,
                "corpus_wontfix_documented": 1,
                "corpus_catalogued": 1,
                "corpus_tune_count": 3,
                "corpus_holdout_count": 2,
                "split_sha256s": {
                    dc.CORPUS_REL: corpus_sha,
                    dc.TUNE_REL: tune_sha,
                    dc.HOLDOUT_REL: holdout_sha,
                },
            },
            # Current result row
            {
                "experiment": "exp99",
                "path": "benchmarks/results/exp99.json",
                "sha256": result_sha,
                "rows_path": "benchmarks/results/exp99_rows.jsonl",
                "rows_sha256": rows_sha,
            },
        ]
        self._save_manifest()

        _write(
            self.root / dc.NOTEBOOK_REL,
            "\n".join(
                [
                    "# Lab Notebook",
                    "## Entry 001 — First",
                    "## Entry 002 — Second",
                    "## Entry 003 — Historical A",
                    "## Entry 003 — Historical B",
                    "## Entry 003 — Historical C",
                    "## Entry 004 — Fourth",
                    "```markdown",
                    "## Entry 001 — Quoted inside fence",
                    "```",
                    "## Entry 010 — Gap is fine",
                    "",
                ]
            ),
        )
        _write(self.root / dc.DEFAULT_ALLOWLIST_REL, "# Known triple\n003 3\n")
        _write(
            self.root / dc.REPORT_REL,
            "# Report\nBug Corpus v2 has 5 clean records (2 fixed_reverified).\n",
        )

    def _save_manifest(self) -> None:
        _write_jsonl(self.root / dc.MANIFEST_REL, self.manifest_rows)

    def _run_cli(self, *extra_args: str) -> tuple[int, list[str]]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = dc.main(["--repo-root", str(self.root), *extra_args])
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        return code, lines

    # ---- pass cases --------------------------------------------------------

    def test_clean_tree_passes(self) -> None:
        code, lines = self._run_cli("--check-report")
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [])

    def test_verbose_prints_summary_on_pass(self) -> None:
        code, lines = self._run_cli("--check-report", "--verbose")
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn("OK:", lines[0])
        self.assertIn("checksums_checked=5", lines[0])
        self.assertIn("notebook_entries=7", lines[0])

    # ---- corpus count failures --------------------------------------------

    def test_corpus_status_and_total_mismatch(self) -> None:
        # Change one 'open' record to 'fixed_reverified' and drop one 'catalogued'
        rows = [
            {"id": "b1", "status": "fixed_reverified"},
            {"id": "b2", "status": "fixed_reverified"},
            {"id": "b4", "status": "fixed_reverified"},
            {"id": "b5", "status": "wontfix_documented"},
        ]
        new_sha = _write_jsonl(self.root / dc.CORPUS_REL, rows)
        self.manifest_rows[1]["split_sha256s"][dc.CORPUS_REL] = new_sha
        self._save_manifest()

        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        joined = "\n".join(lines)
        self.assertIn("corpus_count_mismatch: corpus_total_clean manifest=5 actual=4", joined)
        self.assertIn("corpus_count_mismatch: corpus_fixed_reverified manifest=2 actual=3", joined)
        self.assertIn("corpus_count_mismatch: corpus_open manifest=1 actual=0", joined)
        self.assertIn("corpus_count_mismatch: corpus_catalogued manifest=1 actual=0", joined)
        self.assertEqual(len(lines), 4)

    def test_split_line_count_mismatch(self) -> None:
        new_tune_sha = _write_jsonl(
            self.root / dc.TUNE_REL,
            [{"id": "b1"}, {"id": "b2"}],
        )
        self.manifest_rows[1]["split_sha256s"][dc.TUNE_REL] = new_tune_sha
        self._save_manifest()

        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertIn("corpus_count_mismatch: corpus_tune_count manifest=3 actual=2", lines[0])

    def test_report_flag_detects_stale_version_and_count(self) -> None:
        _write(
            self.root / dc.REPORT_REL,
            "# Report\nBug Corpus v1 has 99 fixed_reverified.\n",
        )
        # Without --check-report it passes
        code_no_flag, _ = self._run_cli()
        self.assertEqual(code_no_flag, 0)

        # With --check-report it reports both version and fixed_reverified
        code, lines = self._run_cli("--check-report")
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 2)
        self.assertTrue(any("report_version_mismatch:" in ln for ln in lines))
        self.assertTrue(any("report_fixed_count_mismatch:" in ln for ln in lines))

    def test_report_flag_accepts_comma_formatted_count(self) -> None:
        self.manifest_rows[1]["corpus_fixed_reverified"] = 2149
        self._save_manifest()
        _write(
            self.root / dc.REPORT_REL,
            "# Report\nCorpus v2 (`2,149` `fixed_reverified`).\n",
        )
        report = dc.run_checks(self.root, check_report=True)
        # Only corpus_fixed_reverified count mismatch against the 5-row fixture, NOT a report mismatch
        self.assertFalse(any("report_" in p for p in report.problems))

    # ---- checksum failures -------------------------------------------------

    def test_checksum_mismatch_vs_missing_reported_separately(self) -> None:
        # Corrupt exp99.json and delete exp99_rows.jsonl
        _write(self.root / "benchmarks/results/exp99.json", '{"ok": false}\n')
        (self.root / "benchmarks/results/exp99_rows.jsonl").unlink()

        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 2)
        self.assertTrue(
            any(ln.startswith("checksum_mismatch: benchmarks/results/exp99.json ") for ln in lines)
        )
        self.assertTrue(
            any(ln.startswith("checksum_missing: benchmarks/results/exp99_rows.jsonl ") for ln in lines)
        )

    def test_split_sha256s_mismatch_and_missing(self) -> None:
        # Modify holdout.jsonl content without changing line count
        _write_jsonl(self.root / dc.HOLDOUT_REL, [{"id": "b4-edited"}, {"id": "b5"}])
        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(f"checksum_mismatch: {dc.HOLDOUT_REL} "))
        self.assertIn("field=split_sha256s", lines[0])

    def test_corpus_sha256_checked_when_newest(self) -> None:
        # Remove split_sha256s from row 2 and add a newest row with bad corpus_sha256
        del self.manifest_rows[1]["split_sha256s"]
        self.manifest_rows[1]["corpus_sha256"] = "f" * 64
        self._save_manifest()

        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(f"checksum_mismatch: {dc.CORPUS_REL} "))
        self.assertIn("field=corpus_sha256", lines[0])

    # ---- notebook numbering failures --------------------------------------

    def test_notebook_duplicate_fails_without_allowlist(self) -> None:
        code, lines = self._run_cli("--no-allowlist")
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(ln.startswith("notebook_duplicate:") for ln in lines))

    def test_notebook_allowlist_catches_fourth_003_and_new_duplicate(self) -> None:
        nb = (self.root / dc.NOTEBOOK_REL).read_text(encoding="utf-8")
        nb += "## Entry 003 — Fourth 003\n## Entry 010 — Duplicate 010\n"
        _write(self.root / dc.NOTEBOOK_REL, nb)

        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        # Expect: fourth Entry 003 (duplicate + backwards after 010) and duplicate Entry 010
        self.assertTrue(any("notebook_duplicate:" in ln and "Entry 003" in ln for ln in lines))
        self.assertTrue(any("notebook_backwards:" in ln and "Entry 003" in ln for ln in lines))
        self.assertTrue(any("notebook_duplicate:" in ln and "Entry 010" in ln for ln in lines))

    def test_notebook_backwards_entry_detected(self) -> None:
        _write(
            self.root / dc.NOTEBOOK_REL,
            "## Entry 001 — A\n## Entry 005 — B\n## Entry 004 — C\n",
        )
        code, lines = self._run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("notebook_backwards:"))
        self.assertIn("Entry 004 follows Entry 005", lines[0])


if __name__ == "__main__":
    unittest.main()
