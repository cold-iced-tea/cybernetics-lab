#!/usr/bin/env python3
"""Unit tests for hardened benchmarks/bug_corpus/merge_corpus.py (Diogenes R80 0007)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import merge_corpus


def _sample_record(bug_id: str, title: str) -> dict[str, str]:
    return {
        "bug_id": bug_id,
        "kind": "live_bug",
        "repo": "summonr-lab-data",
        "branch_or_commit": "wave3",
        "component": "benchmarks/bug_corpus/merge_corpus.py",
        "severity": "P2",
        "category": "corpus_hygiene",
        "title": title,
        "trigger_input": "sample",
        "repro_cmd": "python3 benchmarks/bug_corpus/merge_corpus.py",
        "expected": "fail closed on unsafe shards and preserve BOM+CRLF",
        "actual": "ok",
        "root_cause": "unit test fixture",
        "status": "fixed_reverified",
        "fix_summary": "test fixture",
        "scrub_status": "CLEAN",
    }


class TestMergeCorpusHardening(unittest.TestCase):
    def test_rejects_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tycho-mc-sym-") as td:
            root = Path(td)
            shards = root / "shards"
            shards.mkdir()
            outside = root / "outside.jsonl"
            outside.write_text(json.dumps(_sample_record("b1", "outside")) + "\n", encoding="utf-8")
            link = shards / "escape.jsonl"
            link.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "symlink"):
                merge_corpus.merge_corpus(root)

    def test_rejects_fifo_non_regular_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tycho-mc-fifo-") as td:
            root = Path(td)
            shards = root / "shards"
            shards.mkdir()
            fifo = shards / "pipe.jsonl"
            os.mkfifo(fifo)
            with self.assertRaisesRegex(ValueError, "non-regular"):
                merge_corpus.merge_corpus(root)

    def test_preserves_utf8_bom_and_crlf(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tycho-mc-bom-") as td:
            root = Path(td)
            shards = root / "shards"
            shards.mkdir()
            r1 = json.dumps(_sample_record("bom-1", "first bom record"))
            r2 = json.dumps(_sample_record("bom-2", "second crlf record"))
            payload = ("\ufeff" + r1 + "\r\n" + r2 + "\r\n").encode("utf-8")
            (shards / "bom_crlf.jsonl").write_bytes(payload)
            rc, summary = merge_corpus.merge_corpus(root)
            self.assertEqual(rc, 0)
            self.assertEqual(summary["total_merged"], 2)
            self.assertEqual(summary["skipped_invalid"], 0)
            self.assertEqual(summary["scrub_status"], "CLEAN")

    def test_validate_shard_file_rejects_resolved_escape(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tycho-mc-esc-") as td:
            root = Path(td)
            shards = root / "shards"
            shards.mkdir()
            outside = root / "outside.jsonl"
            outside.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escaping"):
                merge_corpus.validate_shard_file(outside, shards.resolve())

    def test_excludes_standalone_experiment_slices(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tycho-mc-excl-") as td:
            root = Path(td)
            shards = root / "shards"
            shards.mkdir()
            (shards / "valid.jsonl").write_text(
                json.dumps(_sample_record("v1", "valid record")) + "\n", encoding="utf-8"
            )
            (shards / "hard_stealth_60.jsonl").write_text(
                json.dumps({"case_id": "hs_01", "label": "REJECT"}) + "\n", encoding="utf-8"
            )
            rc, summary = merge_corpus.merge_corpus(root)
            self.assertEqual(rc, 0)
            self.assertEqual(summary["total_merged"], 1)
            self.assertEqual(summary["skipped_invalid"], 0)
            self.assertEqual(summary["scrub_status"], "CLEAN")


if __name__ == "__main__":
    unittest.main()
