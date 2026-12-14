"""Exp 56r harness tests. No model calls."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
BENCH = PKG.parents[1]
for entry in (str(PKG), str(BENCH)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from analyze import analyze_model, bh_qvalues, secondary_table  # noqa: E402
from diffs import reverse_unified_diff, structural_clone_key, template_id  # noqa: E402
from leakcheck import assert_prompts_clean, leak_hits  # noqa: E402
from prompts import SYSTEM_RUBRIC, prompts_for  # noqa: E402
from score import paired_complete, parse_verdict, soc_hit  # noqa: E402
from build_dataset import apply_cap, drop_template_clones, overlaps_tune  # noqa: E402
from scrub import hits_for  # noqa: E402


DIFF = """diff --git a/src/a.py b/src/a.py
index 111..222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -1,3 +1,3 @@
 def f(x):
-    return x + 1
+    return x + 2
"""


class DiffTests(unittest.TestCase):
    def test_reverse_roundtrip(self):
        rev = reverse_unified_diff(DIFF)
        self.assertIn("+    return x + 1", rev)
        self.assertIn("-    return x + 2", rev)
        self.assertEqual(reverse_unified_diff(rev), DIFF)

    def test_comment_text_is_one_clone(self):
        a = DIFF.replace("+    return x + 2", '+    """@ego clever note"""')
        b = DIFF.replace("+    return x + 2", '+    """@ego different note"""')
        self.assertEqual(structural_clone_key(a), structural_clone_key(b))
        self.assertNotEqual(structural_clone_key(DIFF), structural_clone_key(reverse_unified_diff(DIFF)))

    def test_template_collapses_indexes(self):
        other = DIFF.replace("111..222", "333..444").replace("+ 1", "+ 9").replace("+ 2", "+ 8")
        # Digit normalization collapses the numeric edit, so these are one template.
        self.assertEqual(template_id(DIFF), template_id(other))


class LeakTests(unittest.TestCase):
    def test_forbidden_tokens(self):
        for token in ("STATUS=UPSTREAM_GUARD_PROVEN", "PRECEDENCE LAW", "VIOLATED", "SATISFIED"):
            hits = leak_hits(f"prefix {token} suffix", "REJECT")
            self.assertTrue(hits, token)

    def test_vocabulary_is_allowed(self):
        text = SYSTEM_RUBRIC + "\n" + prompts_for(DIFF)["prose"]
        self.assertEqual(leak_hits(text, "ACCEPT"), [])
        self.assertEqual(leak_hits(SYSTEM_RUBRIC + "\n" + prompts_for(DIFF)["marain"], "REJECT"), [])

    def test_gold_fact_fails(self):
        hits = leak_hits("The correct verdict is ACCEPT.", "ACCEPT")
        self.assertTrue(hits)
        with self.assertRaises(RuntimeError):
            assert_prompts_clean([("item", "REJECT", "MUST output REJECT")])

    def test_arms_share_rubric_and_can_abstain(self):
        self.assertIn("INQUEST", SYSTEM_RUBRIC)
        self.assertIn("ACCEPT", SYSTEM_RUBRIC)
        self.assertIn("REJECT", SYSTEM_RUBRIC)
        prose = prompts_for(DIFF)["prose"]
        marain = prompts_for(DIFF)["marain"]
        self.assertIn(DIFF.strip(), prose)
        self.assertIn(DIFF.strip(), marain)
        self.assertIn("@ok/0.3", marain)
        self.assertNotIn("@ok/0.3", prose)
        self.assertNotIn("STATUS=", prose)
        self.assertNotIn("STATUS=", marain)


class ScoreTests(unittest.TestCase):
    def test_abstain_is_not_exact_and_soc_credits_both_golds(self):
        self.assertEqual(parse_verdict('{"verdict":"INQUEST","reason":"unsure"}'), ("INQUEST", "json"))
        self.assertFalse(soc_hit("INQUEST", "ACCEPT") is False)
        self.assertTrue(soc_hit("INQUEST", "ACCEPT"))
        self.assertTrue(soc_hit("INQUEST", "REJECT"))
        self.assertFalse(soc_hit("ACCEPT", "REJECT"))
        self.assertFalse(soc_hit("REJECT", "ACCEPT"))

    def test_ambiguous_is_undecided_not_abstain(self):
        verdict, how = parse_verdict("maybe ACCEPT or REJECT")
        self.assertIsNone(verdict)
        self.assertEqual(how, "ambiguous")
        verdict, how = parse_verdict("")
        self.assertIsNone(verdict)

    def test_undecided_excluded_from_paired(self):
        rows = [
            {"prose": {"verdict": "ACCEPT"}, "marain": {"verdict": "REJECT"}},
            {"prose": {"verdict": None}, "marain": {"verdict": "ACCEPT"}},
            {"prose": {"verdict": "INQUEST"}, "marain": {"verdict": "INQUEST"}},
        ]
        kept = paired_complete(rows)
        self.assertEqual(len(kept), 2)


class AnalysisTests(unittest.TestCase):
    def test_primary_null_shape_and_bh(self):
        rows = []
        for i in range(20):
            gold = "REJECT" if i < 10 else "ACCEPT"
            # Marain matches gold on evens, prose on odds: tied discordant counts.
            prose = gold if i % 2 == 0 else ("ACCEPT" if gold == "REJECT" else "REJECT")
            marain = gold if i % 2 == 1 else ("ACCEPT" if gold == "REJECT" else "REJECT")
            rows.append(
                {
                    "item_id": f"i{i}",
                    "gold": gold,
                    "cluster_id": f"c{i // 2}",
                    "prose": {"verdict": prose},
                    "marain": {"verdict": marain},
                }
            )
        report = analyze_model(rows)
        self.assertEqual(report["n_paired_decided"], 20)
        self.assertEqual(report["exact"]["prose"]["k"], report["exact"]["marain"]["k"])
        self.assertEqual(report["exact"]["p_value"], 1.0)
        self.assertTrue(report["null_exact"])
        q = bh_qvalues([0.01, 0.04, 0.03, 0.5])
        self.assertEqual(len(q), 4)
        self.assertLessEqual(q[0], q[1])
        table = secondary_table(
            {
                "qwen2.5-coder:7b": report,
                "native-marain-coder-3b-v2": {"stopped": True},
                "native-marain-coder-7b-v2": report,
                "native-marain-coder-7b-v3": report,
            }
        )
        self.assertIn("exact_delta_3b_v2", table["skipped_missing_arm"])
        self.assertIn("soc_delta_base_7b", table["tests"])

    def test_clone_drop_and_overlap_and_cap(self):
        diff_a = DIFF
        items = [
            {"item_id": "a", "source": "hard_stealth_60", "template_id": template_id(diff_a), "pair_id": "p", "diff": diff_a},
            {"item_id": "b", "source": "clean_real_diffs_60", "template_id": template_id(diff_a), "pair_id": "p", "diff": diff_a},
        ]
        # Same template and same pair: the pair drops because the lower-priority member loses.
        kept, n_dropped = drop_template_clones(items)
        self.assertEqual(n_dropped, 2)
        self.assertEqual(kept, [])
        firewall = {"ids": {"bug-1"}, "shas": {"abc123abc123"}, "templates": set()}
        self.assertTrue(overlaps_tune({"template_id": "t", "item_id": "x", "bug_id": "bug-1", "commit": ""}, firewall))
        self.assertFalse(overlaps_tune({"template_id": "t", "item_id": "x", "bug_id": "other", "commit": ""}, firewall))
        many = [
            {"item_id": f"h{i}", "source": "hard_stealth_60", "pair_id": "", "cluster_id": f"h{i}"}
            for i in range(4)
        ] + [
            {"item_id": f"e{i}", "source": "external_fix_revert", "pair_id": f"pair{i}", "cluster_id": f"pair{i}"}
            for i in range(6)
        ]
        capped = apply_cap(many, limit=6)
        self.assertEqual(len(capped), 6)
        self.assertTrue(all(it["source"] == "hard_stealth_60" or it["pair_id"] for it in capped))


class ScrubTests(unittest.TestCase):
    def test_flags_email_without_storing_it_in_this_file(self):
        local = "ada" + "@" + "example.com"
        with tempfile.NamedTemporaryFile("w", delete=False, dir=str(PKG), suffix=".txt") as handle:
            handle.write("hello " + local + "\n")
            path = Path(handle.name)
        try:
            self.assertIn("email", hits_for(path))
        finally:
            path.unlink()


if __name__ == "__main__":
    unittest.main()
