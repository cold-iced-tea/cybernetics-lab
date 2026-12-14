"""$0 tests for the Exp 61 live Pilot report wrapper (no network)."""
from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BENCH_ROOT = Path(__file__).resolve().parents[2]
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))

from exp61_reasoning_levels import pilot_live_report as plr  # noqa: E402


def _row(slice_, arm, tier, iid, correct, verdict="REJECT", conf=0.9, group="Q1_direct_bug", tid=None):
    return {"slice": slice_, "model": "gemini:x", "arm": arm, "tier": tier, "item_id": iid, "correct": correct,
            "verdict": verdict, "confidence": conf, "group": group, "template_id": tid or iid, "scorable": True,
            "est_usd": 0.001, "est_cu": 0.0, "wall_ms": 100.0, "thinking_tokens": 0, "prompt_tokens": 10,
            "parse_ok": True, "error": None, "cell_expected_n": 4, "backend": "gemini", "projected_usd": 0.001}


class SignFlipTest(unittest.TestCase):
    def test_all_zero_is_one(self):
        self.assertEqual(plr.sign_flip([0.0, 0.0, 0.0]), 1.0)

    def test_exact_small(self):
        # 4 equal positive diffs: only the all-plus and all-minus masks reach |sum| = 4 -> 2/16
        self.assertAlmostEqual(plr.sign_flip([1.0, 1.0, 1.0, 1.0]), 2 / 16)

    def test_monte_carlo_deterministic(self):
        d = [0.1 * (i % 3) for i in range(30)]
        self.assertEqual(plr.sign_flip(d), plr.sign_flip(d))


class PrimaryFamilyTest(unittest.TestCase):
    def test_bh_and_contrasts(self):
        rows = []
        for i in range(4):
            rows.append(_row("exp56", "raw_prose", "off", f"i{i}", i < 2))
            rows.append(_row("exp56", "marain_scry", "off", f"i{i}", True))
        fam = plr.primary_family(rows, 0.75)["gemini:x"]
        kinds = {t["contrast"] for t in fam}
        self.assertIn("P1_accuracy", kinds)
        self.assertIn("P2_tbr_tau075", kinds)
        p1 = next(t for t in fam if t["contrast"] == "P1_accuracy")
        self.assertEqual((p1["n01"], p1["n10"]), (2, 0))
        self.assertTrue(all("p_bh" in t for t in fam))


class NotebookEntryTest(unittest.TestCase):
    def test_entry_is_061(self):
        self.assertEqual(plr.NOTEBOOK_ENTRY, "061")
        md = plr.render({"ledger": {"gemini_usd": 0.0, "gemini_requests": 0, "aborted_requests": 0,
                                    "qwen_cu_modelled": 0.0, "qwen_requests": 0, "qwen_http_calls": 0},
                         "identity": {"identical_to_preset": True, "expected_items_per_tier": 0, "duplicate_keys": 0},
                         "errors": 0, "parse_failures": 0, "svgs": []}, {}, "")
        self.assertIn("Entry 061", md)
        self.assertNotIn("Entry 060", md)


class SvgTest(unittest.TestCase):
    def test_svg_parses(self):
        cells = {"a": {"slice": "exp56", "model": "gemini:gemini-3-flash-preview", "arm": "raw_prose", "tier": "off",
                       "incomplete": False, "accuracy": {"p": 0.5}, "usd_per_item": 0.001},
                 "b": {"slice": "exp56", "model": "vllm_open:Qwen/Qwen3-8B", "arm": "marain_scry", "tier": "high",
                       "incomplete": False, "accuracy": {"p": 0.7}, "usd_per_item": 0.01}}
        ET.fromstring(plr.pareto_svg(cells, "exp56", "usd_per_item", "$ per item"))


if __name__ == "__main__":
    unittest.main()
