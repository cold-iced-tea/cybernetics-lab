"""Exp 62 scrub keeps a diff marker when an address match would start at column 0.

Addresses in this file are built at runtime. The source does not contain one.
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "exp62_mine_pairs",
    REPO / "benchmarks" / "exp62_external_yardstick" / "mine_pairs.py",
)
mine_pairs = importlib.util.module_from_spec(_spec)
sys.modules["exp62_mine_pairs"] = mine_pairs
_spec.loader.exec_module(mine_pairs)  # type: ignore[union-attr]

PH = "[redacted-email]"


def mailbox(local: str, domain: str = "example.com") -> str:
    return local + "@" + domain


class EmailScrubTest(unittest.TestCase):
    def test_added_line_keeps_the_marker(self) -> None:
        self.assertEqual(mine_pairs.scrub("+" + mailbox("ada") + "\n"), "+" + PH + "\n")

    def test_added_line_with_plus_in_the_local_part_keeps_one_marker(self) -> None:
        self.assertEqual(mine_pairs.scrub("+" + mailbox("ada+list") + "\n"), "+" + PH + "\n")

    def test_context_line_keeps_the_space(self) -> None:
        self.assertEqual(mine_pairs.scrub(" " + mailbox("ada") + "\n"), " " + PH + "\n")

    def test_removed_line_keeps_the_minus(self) -> None:
        self.assertEqual(mine_pairs.scrub("-" + mailbox("ada") + "\n"), "-" + PH + "\n")

    def test_column_zero_address_keeps_its_first_character(self) -> None:
        # A header with no diff marker still must not let the match start at column 0.
        self.assertEqual(mine_pairs.scrub(mailbox("ada") + " wrote\n"), "a" + PH + " wrote\n")

    def test_header_address_after_column_zero_is_scrubbed(self) -> None:
        self.assertEqual(
            mine_pairs.scrub("From: " + mailbox("ada") + "\n"),
            "From: " + PH + "\n",
        )

    def test_marker_plus_at_address_becomes_marker_plus_placeholder(self) -> None:
        # "+" is the whole local part, which is how an added line of "+" plus
        # an "@host" address is matched from column 0.
        line = "+@" + "lists.example" + "()"
        self.assertEqual(mine_pairs.scrub(line + "\n"), "+" + PH + "()\n")

    def test_address_later_on_an_added_line_keeps_the_marker_and_the_words(self) -> None:
        self.assertEqual(
            mine_pairs.scrub("+ see " + mailbox("ada") + " today\n"),
            "+ see " + PH + " today\n",
        )

    def test_empty_lines_stay_empty_and_the_diff_is_kept(self) -> None:
        diff = (
            "diff --git a/x b/x\n"
            "--- a/x\n"
            "+++ b/x\n"
            "@@ -1,3 +1,3 @@\n"
            "-" + mailbox("ada") + "\n"
            " " + mailbox("bea") + "\n"
            "\n"
            "+" + mailbox("cy") + "\n"
        )
        got = mine_pairs.scrub(diff)
        self.assertIsNotNone(got)
        self.assertEqual(
            got,
            "diff --git a/x b/x\n"
            "--- a/x\n"
            "+++ b/x\n"
            "@@ -1,3 +1,3 @@\n"
            "-" + PH + "\n"
            " " + PH + "\n"
            "\n"
            "+" + PH + "\n",
        )

    def test_empty_string_stays_empty(self) -> None:
        self.assertEqual(mine_pairs.scrub(""), "")


if __name__ == "__main__":
    unittest.main()
