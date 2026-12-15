#!/usr/bin/env python3
"""Unit and single-field mutation tests for Exp 71b Supplementary Full-Frame
Canonical AST Audit and Three-Category Directional Error Decomposition.
"""
from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXP71B_DIR = REPO_ROOT / "benchmarks" / "exp71b_marain_writing_diag"
sys.path.insert(0, str(EXP71B_DIR / "codec"))
sys.path.insert(0, str(EXP71B_DIR))

from notations import A1, ARM_NOTATIONS, V03_COUNT_LENIENT  # noqa: E402
from score import load_facts, score_row  # noqa: E402
from supplementary_ast_audit import (  # noqa: E402
    HEADER_FIELDS,
    LEAF_FIELDS,
    NAV_FIELDS,
    audit_row,
    diff_irs,
    has_semantic_diffs,
    normalize_ir,
    summarize_audit,
)
from error_decomposition import (  # noqa: E402
    PRIMARY_PRECEDENCE,
    TAXONOMY_V1,
    TAXONOMY_V2,
    V2_AXES,
    classify_field_transition,
    classify_field_transition_v2,
    decompose_audited_row,
    decompose_audited_row_v2,
    summarize_decomposition,
    summarize_decomposition_v2,
)


class TestSingleFieldMutations(unittest.TestCase):
    """Every meaningful field in header.f, navigation, leaves, and markers must
    be independently detected when mutated.
    """

    def setUp(self) -> None:
        self.base_v03 = (
            "@ok/0.3 task=m71b-01 updated=0 inv=[a,b] quarantined=0 loop=ok(1) "
            "act=ASSERT dur=normal wager=0.50\n"
            "@ src/lib.rs:target\n"
            "  heuristic in CALLS 2 sites=3\n"
            "    src/a.rs:caller1 x2 role=source taint=[t1,t2]\n"
            "    src/b.rs:caller2\n"
            "  exact in CONTAINS 1 sites=1\n"
            "    src/lib.rs\n"
            "!stale sym=src/lib.rs:old reason=edited"
        )
        self.gold_ir = A1.parse(self.base_v03, strict=True)

    def test_header_single_field_mutations_all_10_fields(self) -> None:
        mutations = {
            "version": "0.4",
            "task": "WRONG",
            "updated": 1,
            "inv": ["a", "b", "c"],
            "quarantined": 2,
            "loop_action": "warn",
            "loop_n": 3,
            "act": "PETITION",
            "dur": "durable",
            "wager": "0.99",
        }
        self.assertEqual(set(mutations.keys()), set(HEADER_FIELDS))
        for field, new_val in mutations.items():
            with self.subTest(header_field=field):
                mut = copy.deepcopy(self.gold_ir)
                mut["header"]["f"][field] = new_val
                res = diff_irs(self.gold_ir, mut)
                self.assertFalse(res["full_frame_exact"], f"{field} mutation missed strict check")
                self.assertFalse(res["full_frame_semantic"], f"{field} mutation missed semantic check")
                self.assertFalse(res["header_semantic_equal"])
                self.assertIn(field, res["diffs"]["header.f"])
                self.assertEqual(set(res["diffs"]["header.f"].keys()), {field})
                self.assertTrue(res["nav_content_semantic_equal"])
                self.assertTrue(res["markers_semantic_equal"])
                if field == "act":
                    self.assertTrue(res["speech_act_mutation"])
                else:
                    self.assertFalse(res["speech_act_mutation"])

    def test_navigation_single_field_mutations_all_7_fields(self) -> None:
        nav_mutations = {
            "root": lambda ir: ir["body"][0]["f"].__setitem__("root", "src/lib.rs:WRONG"),
            "prov": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("prov", "exact"),
            "dir": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("dir", "out"),
            "kind": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("kind", "IMPORTS"),
            "unit": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("unit", "hits"),
            "total": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("total", 99),
            "units": lambda ir: ir["body"][0]["c"][0]["f"].__setitem__("units", 99),
        }
        self.assertEqual(set(nav_mutations.keys()), set(NAV_FIELDS))
        for field, mutator in nav_mutations.items():
            with self.subTest(nav_field=field):
                mut = copy.deepcopy(self.gold_ir)
                mutator(mut)
                res = diff_irs(self.gold_ir, mut)
                self.assertFalse(res["full_frame_exact"], f"{field} mutation missed strict check")
                self.assertFalse(res["full_frame_semantic"], f"{field} mutation missed semantic check")
                self.assertFalse(res["nav_content_semantic_equal"])
                self.assertIn(field, res["diffs"]["navigation"])
                self.assertTrue(res["header_semantic_equal"])
                self.assertTrue(res["markers_semantic_equal"])

    def test_leaf_single_field_mutations_all_4_fields(self) -> None:
        leaf_mutations = {
            "target": lambda ir: ir["body"][0]["c"][0]["c"][0]["f"].__setitem__("target", "src/a.rs:WRONG"),
            "count": lambda ir: ir["body"][0]["c"][0]["c"][0]["f"].__setitem__("count", 5),
            "role": lambda ir: ir["body"][0]["c"][0]["c"][0]["f"].__setitem__("role", "sink"),
            "taint": lambda ir: ir["body"][0]["c"][0]["c"][0]["f"].__setitem__("taint", ["t1", "t3"]),
        }
        self.assertEqual(set(leaf_mutations.keys()), set(LEAF_FIELDS))
        for field, mutator in leaf_mutations.items():
            with self.subTest(leaf_field=field):
                mut = copy.deepcopy(self.gold_ir)
                mutator(mut)
                res = diff_irs(self.gold_ir, mut)
                self.assertFalse(res["full_frame_exact"], f"{field} mutation missed strict check")
                self.assertFalse(res["full_frame_semantic"], f"{field} mutation missed semantic check")
                self.assertIn(field, res["diffs"]["leaves"])
                self.assertEqual(set(res["diffs"]["leaves"].keys()), {field})

    def test_marker_identity_and_content_mutations(self) -> None:
        # 1. Marker identity (kind) mutation
        mut_kind = copy.deepcopy(self.gold_ir)
        mut_kind["markers"][0]["k"] = "suspended"
        res_kind = diff_irs(self.gold_ir, mut_kind)
        self.assertFalse(res_kind["full_frame_exact"])
        self.assertFalse(res_kind["full_frame_semantic"])
        self.assertFalse(res_kind["markers_semantic_equal"])
        self.assertEqual(len(res_kind["diffs"]["markers"]["missing"]), 1)
        self.assertEqual(len(res_kind["diffs"]["markers"]["extra"]), 1)

        # 2. Marker content (reason field) mutation
        mut_content = copy.deepcopy(self.gold_ir)
        mut_content["markers"][0]["f"]["reason"] = "corrupted"
        res_content = diff_irs(self.gold_ir, mut_content)
        self.assertFalse(res_content["full_frame_exact"])
        self.assertFalse(res_content["full_frame_semantic"])
        self.assertFalse(res_content["markers_semantic_equal"])

        # 3. Dropped marker
        mut_drop = copy.deepcopy(self.gold_ir)
        mut_drop["markers"] = []
        res_drop = diff_irs(self.gold_ir, mut_drop)
        self.assertFalse(res_drop["markers_semantic_equal"])
        self.assertEqual(len(res_drop["diffs"]["markers"]["missing"]), 1)
        self.assertEqual(len(res_drop["diffs"]["markers"]["extra"]), 0)

        # 4. Extra marker
        mut_extra = copy.deepcopy(self.gold_ir)
        mut_extra["markers"].append({"k": "stale", "f": {"sym": "src/x.rs:y", "reason": "extra"}})
        res_extra = diff_irs(self.gold_ir, mut_extra)
        self.assertFalse(res_extra["markers_semantic_equal"])
        self.assertEqual(len(res_extra["diffs"]["markers"]["extra"]), 1)


class TestOrderNormalizationAndMultiplicity(unittest.TestCase):
    """Order-insensitive normalization must accept semantically irrelevant
    reordering while strictly preserving multiplicity everywhere.
    """

    def setUp(self) -> None:
        self.base_v03 = (
            "@ok/0.3 task=m71b-01 updated=0 inv=[a,b] quarantined=0 loop=ok(1) act=ASSERT\n"
            "@ src/lib.rs:target\n"
            "  heuristic in CALLS 2 sites=3\n"
            "    src/a.rs:caller1 x2 taint=[t1,t2]\n"
            "    src/b.rs:caller2\n"
            "  exact in CONTAINS 1 sites=1\n"
            "    src/lib.rs\n"
            "!stale sym=src/lib.rs:s1 reason=r1\n"
            "!stale sym=src/lib.rs:s2 reason=r2"
        )
        self.gold_ir = A1.parse(self.base_v03, strict=True)

    def test_reordering_fails_strict_but_passes_semantic(self) -> None:
        reordered = copy.deepcopy(self.gold_ir)
        reordered["header"]["f"]["inv"] = ["b", "a"]
        reordered["body"][0]["c"].reverse()  # swap CALLS and CONTAINS groups
        reordered["body"][0]["c"][1]["c"].reverse()  # swap leaves inside CALLS
        reordered["body"][0]["c"][1]["c"][1]["f"]["taint"] = ["t2", "t1"]
        reordered["markers"].reverse()

        res = diff_irs(self.gold_ir, reordered)
        self.assertFalse(res["full_frame_exact"])
        self.assertTrue(res["full_frame_semantic"])
        self.assertTrue(res["header_semantic_equal"])
        self.assertTrue(res["nav_content_semantic_equal"])
        self.assertTrue(res["markers_semantic_equal"])
        self.assertIn("inv", res["diffs"]["header.f_order_only"])

    def test_multiplicity_changes_fail_semantic_equality(self) -> None:
        # Duplicate leaf
        dup_leaf = copy.deepcopy(self.gold_ir)
        dup_leaf["body"][0]["c"][0]["c"].append(copy.deepcopy(dup_leaf["body"][0]["c"][0]["c"][1]))
        res = diff_irs(self.gold_ir, dup_leaf)
        self.assertFalse(res["full_frame_semantic"])
        self.assertEqual(len(res["diffs"]["leaves_extra"]), 1)

        # Duplicate inv tag
        dup_inv = copy.deepcopy(self.gold_ir)
        dup_inv["header"]["f"]["inv"] = ["a", "a", "b"]
        self.assertFalse(diff_irs(self.gold_ir, dup_inv)["full_frame_semantic"])

        # Duplicate taint tag
        dup_taint = copy.deepcopy(self.gold_ir)
        dup_taint["body"][0]["c"][0]["c"][0]["f"]["taint"] = ["t1", "t1", "t2"]
        self.assertFalse(diff_irs(self.gold_ir, dup_taint)["full_frame_semantic"])

        # Duplicate marker
        dup_marker = copy.deepcopy(self.gold_ir)
        dup_marker["markers"].append(copy.deepcopy(dup_marker["markers"][0]))
        self.assertFalse(diff_irs(self.gold_ir, dup_marker)["full_frame_semantic"])


class TestScorePyDefectReproductionAndRates(unittest.TestCase):
    """Verify the documented score.py defect across all 32 frozen cases and
    verify raw vs extracted parsing and unevaluable handling.
    """

    def test_task_wrong_and_act_petition_fails_audit_while_original_score_passes(self) -> None:
        facts = load_facts(EXP71B_DIR / "frozen_facts.jsonl")
        self.assertEqual(len(facts), 32)
        for task_id, fact in facts.items():
            gold_ir = A1.parse(fact["gold_v03"], strict=True)
            mut_ir = copy.deepcopy(gold_ir)
            mut_ir["header"]["f"]["task"] = "WRONG"
            mut_ir["header"]["f"]["act"] = "PETITION"
            mut_text = V03_COUNT_LENIENT.render(mut_ir)
            row = {
                "case_id": task_id,
                "model": "7b",
                "arm": "v03_count_lenient",
                "raw": mut_text,
                "stop_type": "eos",
                "tokens_predicted": 50,
            }
            # Original preregistered score.py (untouched) passes it
            orig = score_row(row, fact)
            self.assertTrue(orig["semantic_round_trip"], f"Original score.py unexpectedly failed {task_id}")
            # Supplementary AST audit catches both mutations
            aud = audit_row(row, fact)
            self.assertTrue(aud["raw_complete_frame_parse"])
            self.assertTrue(aud["extracted_frame_parse"])
            self.assertFalse(aud["full_frame_exact"])
            self.assertFalse(aud["full_frame_semantic"])
            self.assertTrue(aud["speech_act_mutation"])
            self.assertEqual(set(aud["diffs"]["header.f"].keys()), {"task", "act"})

    def test_raw_vs_extracted_parse_and_unevaluable_outputs(self) -> None:
        facts = load_facts(EXP71B_DIR / "frozen_facts.jsonl")
        fact = facts["m71b-01"]
        gold_ir = A1.parse(fact["gold_v03"], strict=True)
        clean_v03 = V03_COUNT_LENIENT.render(gold_ir)

        # Wrapped in markdown code fence: raw parse fails, extracted parse succeeds
        fenced_row = {
            "case_id": "m71b-01",
            "model": "7b",
            "arm": "v03_count_lenient",
            "raw": f"```marain\n{clean_v03}\n```",
            "stop_type": "eos",
            "tokens_predicted": 50,
        }
        aud_fenced = audit_row(fenced_row, fact)
        self.assertFalse(aud_fenced["raw_complete_frame_parse"])
        self.assertTrue(aud_fenced["extracted_frame_parse"])
        self.assertTrue(aud_fenced["full_frame_exact"])
        self.assertFalse(aud_fenced["unevaluable"])

        # Truncated row: unevaluable
        trunc_row = {
            "case_id": "m71b-01",
            "model": "7b",
            "arm": "v03_count_lenient",
            "raw": clean_v03[:20],
            "stop_type": "limit",
            "tokens_predicted": 512,
        }
        aud_trunc = audit_row(trunc_row, fact)
        self.assertTrue(aud_trunc["unevaluable"])
        self.assertEqual(aud_trunc["unevaluable_reason"], "truncated")
        self.assertFalse(aud_trunc["raw_complete_frame_parse"])
        self.assertFalse(aud_trunc["extracted_frame_parse"])

        # Unparseable row: unevaluable
        bad_row = {
            "case_id": "m71b-01",
            "model": "7b",
            "arm": "v03_count_lenient",
            "raw": "NOT A VALID FRAME",
            "stop_type": "eos",
            "tokens_predicted": 10,
        }
        aud_bad = audit_row(bad_row, fact)
        self.assertTrue(aud_bad["unevaluable"])
        self.assertEqual(aud_bad["unevaluable_reason"], "parse_error")


class TestThreeCategoryErrorDecomposition(unittest.TestCase):
    """Test Inflation, Erosion, Substitution, overlapping labels, and mutually
    exclusive primary classification.
    """

    def setUp(self) -> None:
        self.facts = load_facts(EXP71B_DIR / "frozen_facts.jsonl")
        self.fact = self.facts["m71b-01"]
        self.gold_ir = A1.parse(self.fact["gold_v03"], strict=True)

    def _audit_mutated(self, mut_ir: dict) -> dict:
        text = V03_COUNT_LENIENT.render(mut_ir)
        row = {
            "case_id": "m71b-01",
            "model": "7b",
            "arm": "v03_count_lenient",
            "raw": text,
            "stop_type": "eos",
            "tokens_predicted": 50,
        }
        return audit_row(row, self.fact)

    def test_pure_inflation(self) -> None:
        mut = copy.deepcopy(self.gold_ir)
        mut["body"][0]["c"][0]["f"]["prov"] = "exact"  # heuristic -> exact
        aud = self._audit_mutated(mut)
        dec = decompose_audited_row(aud)
        self.assertEqual(dec["status"], "failed")
        self.assertEqual(dec["overlapping_categories"], ["Inflation"])
        self.assertEqual(dec["primary_category"], "Inflation")

    def test_pure_erosion(self) -> None:
        mut = copy.deepcopy(self.gold_ir)
        mut["body"][0]["c"][1]["f"]["prov"] = "heuristic"  # exact -> heuristic
        aud = self._audit_mutated(mut)
        self.assertTrue(aud["prov_erosion"])
        dec = decompose_audited_row(aud)
        self.assertEqual(dec["status"], "failed")
        self.assertEqual(dec["overlapping_categories"], ["Erosion"])
        self.assertEqual(dec["primary_category"], "Erosion")

    def test_pure_substitution(self) -> None:
        mut = copy.deepcopy(self.gold_ir)
        mut["body"][0]["c"][0]["c"][0]["f"]["role"] = "source"  # role=source copying
        mut["header"]["f"]["act"] = "PETITION"  # ASSERT -> PETITION swap
        aud = self._audit_mutated(mut)
        dec = decompose_audited_row(aud)
        self.assertEqual(dec["status"], "failed")
        self.assertEqual(dec["overlapping_categories"], ["Substitution"])
        self.assertEqual(dec["primary_category"], "Substitution")

    def test_overlapping_all_three_and_primary_precedence(self) -> None:
        mut = copy.deepcopy(self.gold_ir)
        mut["header"]["f"]["wager"] = "1.00"  # Inflation
        mut["body"][0]["c"][1]["f"]["prov"] = "heuristic"  # Erosion
        mut["body"][0]["c"][0]["c"][0]["f"]["role"] = "source"  # Substitution
        aud = self._audit_mutated(mut)
        dec = decompose_audited_row(aud)
        self.assertEqual(dec["overlapping_categories"], ["Inflation", "Erosion", "Substitution"])
        self.assertEqual(dec["primary_category"], PRIMARY_PRECEDENCE[0])  # Inflation

    def test_erosion_precedes_substitution(self) -> None:
        mut = copy.deepcopy(self.gold_ir)
        mut["body"][0]["c"][1]["f"]["prov"] = "heuristic"  # Erosion
        mut["header"]["f"]["task"] = "WRONG"  # Substitution
        aud = self._audit_mutated(mut)
        dec = decompose_audited_row(aud)
        self.assertEqual(dec["overlapping_categories"], ["Erosion", "Substitution"])
        self.assertEqual(dec["primary_category"], "Erosion")

    def test_speech_act_strengthening_is_inflation(self) -> None:
        self.assertEqual(classify_field_transition("header.f.act", "PETITION", "ASSERT"), "Inflation")
        self.assertEqual(classify_field_transition("header.f.act", "ASSERT", "PETITION"), "Substitution")

    def test_primary_counts_sum_cleanly_on_saved_exp71b_rows(self) -> None:
        rows_path = REPO_ROOT / "benchmarks" / "results" / "exp71b_marain_writing_diag_rows.jsonl"
        raw_rows = [json.loads(ln) for ln in rows_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(raw_rows), 96)
        audited = [audit_row(r, self.facts[r["case_id"]]) for r in raw_rows]
        summary = summarize_audit(audited)
        self.assertEqual(summary["total_rows"], 96)
        # Verify dual provenance-inflation denominators on a6_strict_fixed:
        # 4/32 (12.5%) under direction+kind, 3/31 (9.68%) under root+direction+kind
        strict_cell = summary["cells"]["7b__a6_strict_fixed"]
        self.assertEqual(strict_cell["provenance_inflation_conditional_dir_kind"]["k"], 4)
        self.assertEqual(strict_cell["provenance_inflation_conditional_dir_kind"]["n"], 32)
        self.assertEqual(strict_cell["provenance_inflation_conditional_root_dir_kind"]["k"], 3)
        self.assertEqual(strict_cell["provenance_inflation_conditional_root_dir_kind"]["n"], 31)
        self.assertEqual(strict_cell["provenance_inflation_conditional"]["k"], 4)
        self.assertEqual(strict_cell["full_frame_exact_ast"]["k"], 0)
        self.assertEqual(summary["cells"]["7b__a6_lexical_prov"]["full_frame_exact_ast"]["k"], 0)
        self.assertEqual(summary["cells"]["7b__v03_count_lenient"]["full_frame_exact_ast"]["k"], 16)

        decomp = [decompose_audited_row(a, include_header=True) for a in audited]
        dsumm = summarize_decomposition(decomp)
        for cell, info in dsumm.items():
            pc = info["mutually_exclusive_primary_counts"]
            self.assertEqual(
                pc["Inflation"] + pc["Erosion"] + pc["Substitution"] + pc["clean_pass"] + pc["unevaluable"],
                info["n"],
                f"Primary counts did not sum to n for {cell}",
            )
            if info["failed"] > 0:
                shares = info["mutually_exclusive_primary_share_of_failed"]
                self.assertAlmostEqual(
                    shares["Inflation"] + shares["Erosion"] + shares["Substitution"],
                    1.0,
                    places=9,
                )


class TestStage4Revisions(unittest.TestCase):
    """Tests for Astra Stage 4 revisions:
    - 3.2 Dual denominators & dynamic counterbalanced target-level evaluability
    - 3.3 Semantic-equality diff invariant & 2-group order-reversal case
    - 3.4 Preserved v1 + versioned v2 four-axis taxonomy (dur None->normal downgrade)
    - 4/6 Exact unconditional McNemar power verification for Exp 72 & Exp 73
    - 5.3 Exhaustive machine-readable Exp 73 transition_matrix.json properties
    """

    def test_two_group_same_dir_kind_prov_order_reversal_zero_semantic_diffs(self) -> None:
        """Mandatory Astra Section 3.3 test: reversing two groups sharing
        (dir, kind, prov) with different targets MUST yield full_frame_semantic=True,
        leaves.target differences == 0, and zero semantic error transitions.
        """
        gold_ir = {
            "k": "frame",
            "header": {
                "k": "header",
                "f": {
                    "version": "0.3",
                    "task": "t-order-rev",
                    "updated": 0,
                    "inv": [],
                    "quarantined": 0,
                    "loop_action": "ok",
                    "loop_n": 1,
                    "act": "ASSERT",
                    "dur": None,
                    "wager": None,
                },
            },
            "body": [
                {
                    "k": "nav",
                    "f": {"root": "src/lib.rs:fn_a"},
                    "c": [
                        {
                            "k": "group",
                            "f": {"dir": "in", "kind": "CALLS", "prov": "heuristic", "unit": "sites"},
                            "c": [
                                {"k": "leaf", "f": {"target": "src/alpha.rs:caller_1", "count": 1, "role": None, "taint": []}}
                            ],
                        },
                        {
                            "k": "group",
                            "f": {"dir": "in", "kind": "CALLS", "prov": "heuristic", "unit": "sites"},
                            "c": [
                                {"k": "leaf", "f": {"target": "src/beta.rs:caller_2", "count": 1, "role": None, "taint": []}}
                            ],
                        },
                    ],
                }
            ],
            "markers": [],
        }
        pred_ir = copy.deepcopy(gold_ir)
        pred_ir["body"][0]["c"].reverse()

        res = diff_irs(gold_ir, pred_ir)
        self.assertFalse(res["full_frame_exact"])
        self.assertTrue(res["full_frame_semantic"])
        self.assertEqual(len(res["diffs"]["leaves"].get("target", [])), 0)
        self.assertFalse(has_semantic_diffs(res["diffs"]))

        # Verify both v1 and v2 decompositions emit zero transitions
        audited_stub = {
            "case_id": "t-order-rev",
            "cell": "test",
            "unevaluable": False,
            **res,
        }
        v1 = decompose_audited_row(audited_stub, include_header=True)
        v2 = decompose_audited_row_v2(audited_stub, include_header=True)
        self.assertEqual(v1["status"], "clean_pass")
        self.assertEqual(v1["transitions"], [])
        self.assertEqual(v2["status"], "clean_pass")
        self.assertEqual(v2["transitions"], [])

        # Explicitly rejecting duplicate (dir, kind, prov) group shapes when grammar forbids them
        res_forbid = diff_irs(gold_ir, pred_ir, forbid_duplicate_group_keys=True)
        self.assertFalse(res_forbid["full_frame_semantic"])
        self.assertTrue(
            any(s["type"] == "duplicate_group_key_forbidden" for s in res_forbid["diffs"]["structural"])
        )

    def test_dynamic_target_evaluability_under_counterbalancing(self) -> None:
        """Section 3.2: Evaluability must follow each gold target's actual provenance,
        not hardcoded CALLS=heuristic / CONTAINS=exact assumptions.
        """
        gold_ir = {
            "k": "frame",
            "header": {"k": "header", "f": {"act": "ASSERT", "task": "cb-01"}},
            "body": [
                {
                    "k": "nav",
                    "f": {"root": "src/lib.rs:foo"},
                    "c": [
                        {
                            "k": "group",
                            "f": {"dir": "in", "kind": "CALLS", "prov": "exact", "unit": "sites"},
                            "c": [{"k": "leaf", "f": {"target": "src/a.rs:x", "count": 1}}],
                        },
                        {
                            "k": "group",
                            "f": {"dir": "out", "kind": "REFERS", "prov": "heuristic", "unit": "sites"},
                            "c": [{"k": "leaf", "f": {"target": "src/b.rs:y", "count": 1}}],
                        },
                    ],
                }
            ],
            "markers": [],
        }
        # Erode exact CALLS -> heuristic, inflate heuristic REFERS -> exact, AND mutate root
        pred_ir = copy.deepcopy(gold_ir)
        pred_ir["body"][0]["f"]["root"] = "src/lib.rs:foo_typo"
        pred_ir["body"][0]["c"][0]["f"]["prov"] = "heuristic"
        pred_ir["body"][0]["c"][1]["f"]["prov"] = "exact"

        res = diff_irs(gold_ir, pred_ir)
        self.assertTrue(res["prov_evaluable_inflation_dir_kind"])
        self.assertTrue(res["prov_evaluable_erosion_dir_kind"])
        self.assertTrue(res["prov_inflation_dir_kind"])
        self.assertTrue(res["prov_erosion_dir_kind"])
        # Under root+direction+kind, root mismatch makes this case unevaluable
        self.assertFalse(res["prov_evaluable_inflation_root_dir_kind"])
        self.assertFalse(res["prov_evaluable_erosion_root_dir_kind"])
        self.assertIsNone(res["prov_inflation_root_dir_kind"])
        self.assertIsNone(res["prov_erosion_root_dir_kind"])

    def test_v1_preserved_and_v2_four_axis_durability_default_semantics(self) -> None:
        """Section 3.4: v1 is preserved verbatim; v2 classifies header.f.dur
        None -> normal as structural_insertion + semantic_weakening (effective
        Durable -> Normal downgrade per marain@64df84b src/model.rs:692-697).
        """
        # v1 preserved
        self.assertEqual(classify_field_transition("header.f.dur", None, "normal"), "Inflation")
        # v2 separates structural insertion from semantic weakening
        v2_dur = classify_field_transition_v2("header.f.dur", None, "normal")
        self.assertEqual(v2_dur["axes"], ["structural_insertion_deletion", "semantic_strengthening_weakening"])
        self.assertEqual(v2_dur["sub_labels"], ["structural_insertion", "semantic_weakening"])
        self.assertNotIn("semantic_strengthening", v2_dur["sub_labels"])

        # None -> durable is pure structural_insertion (redundant explicit default)
        v2_dur_def = classify_field_transition_v2("header.f.dur", None, "durable")
        self.assertEqual(v2_dur_def["axes"], ["structural_insertion_deletion"])
        self.assertEqual(v2_dur_def["sub_labels"], ["structural_insertion"])

        # Wager insertion is structural_insertion + operational_consequences
        v2_wager = classify_field_transition_v2("header.f.wager", None, "0.50")
        self.assertEqual(v2_wager["axes"], ["structural_insertion_deletion", "operational_consequences"])

        # Operational fields
        for op_field in ("header.f.quarantined", "header.f.inv", "header.f.loop_n"):
            self.assertEqual(
                classify_field_transition_v2(op_field, 0, 1)["axes"],
                ["operational_consequences"],
            )

        # Verify saved exp71b_error_decomposition.json contains both v1 and v2
        decomp_json = json.loads(
            (REPO_ROOT / "benchmarks" / "results" / "exp71b_error_decomposition.json").read_text(encoding="utf-8")
        )
        self.assertEqual(decomp_json["v1_exploratory"]["taxonomy_version"], TAXONOMY_V1)
        self.assertEqual(decomp_json["v2_four_axis"]["taxonomy_version"], TAXONOMY_V2)
        self.assertEqual(list(decomp_json["v2_four_axis"]["axes"]), list(V2_AXES))
        v2_strict = decomp_json["v2_four_axis"]["full_frame_decomposition"]["7b__a6_strict_fixed"]
        self.assertEqual(v2_strict["overlapping_sub_label_counts"]["semantic_strengthening"], 4)
        self.assertEqual(v2_strict["overlapping_sub_label_counts"]["semantic_weakening"], 9)

    def test_exact_unconditional_mcnemar_power_matches_exp72_and_exp73_preregs(self) -> None:
        """Section 6: Verify exact unconditional McNemar power numbers in Exp 72 & Exp 73."""
        def exact_p(b: int, c: int) -> float:
            m = b + c
            if m == 0:
                return 1.0
            k = min(b, c)
            return min(1.0, 2.0 * sum(math.comb(m, i) for i in range(k + 1)) * (0.5 ** m))

        def uncond_power(n: int, p10: float, p01: float, alpha: float) -> float:
            p_disc = p10 + p01
            p_cond = p10 / p_disc
            total = 0.0
            for m in range(1, n + 1):
                pm = math.comb(n, m) * (p_disc ** m) * ((1.0 - p_disc) ** (n - m))
                if pm < 1e-18:
                    continue
                cp = sum(
                    math.comb(m, b) * (p_cond ** b) * ((1.0 - p_cond) ** (m - b))
                    for b in range(m + 1)
                    if exact_p(b, m - b) <= alpha
                )
                total += pm * cp
            return total

        e72 = json.loads(
            (REPO_ROOT / "benchmarks" / "exp72_counterbalanced_provenance_prereg" / "prereg_draft.json").read_text(encoding="utf-8")
        )
        p72 = e72["statistical_plan"]["exact_unconditional_mcnemar_power"]
        self.assertEqual(p72["family_size_k"], 4)
        self.assertAlmostEqual(
            uncond_power(64, 0.20, 0.02, 0.05), p72["effect_scenario_medium"]["power_alpha_0_05"], places=3
        )
        self.assertAlmostEqual(
            uncond_power(64, 0.20, 0.02, 0.05 / 4), p72["effect_scenario_medium"]["power_alpha_bh_0_0125"], places=3
        )
        self.assertAlmostEqual(
            uncond_power(64, 0.125, 0.0, 0.05), p72["effect_scenario_observed_like"]["power_alpha_0_05"], places=3
        )
        self.assertAlmostEqual(
            uncond_power(64, 0.125, 0.0, 0.05 / 4), p72["effect_scenario_observed_like"]["power_alpha_bh_0_0125"], places=3
        )

        e73 = json.loads(
            (REPO_ROOT / "benchmarks" / "exp73_telephone_retraction_prereg" / "prereg_draft.json").read_text(encoding="utf-8")
        )
        p73 = e73["statistical_plan"]["exact_unconditional_mcnemar_power"]
        self.assertEqual(p73["family_size_k"], 2)
        self.assertAlmostEqual(
            uncond_power(48, 0.25, 0.02, 0.05), p73["effect_scenario_medium"]["power_alpha_0_05"], places=3
        )
        self.assertAlmostEqual(
            uncond_power(48, 0.25, 0.02, 0.05 / 2), p73["effect_scenario_medium"]["power_alpha_bh_0_025"], places=3
        )

    def test_exp73_transition_matrix_all_four_invariants_and_retraction_separation(self) -> None:
        """Section 5.3: Programmatically verify all 4 required properties plus
        exhaustive coverage and targeted retraction vs accidental disappearance separation.
        """
        tm_path = REPO_ROOT / "benchmarks" / "exp73_telephone_retraction_prereg" / "transition_matrix.json"
        tm = json.loads(tm_path.read_text(encoding="utf-8"))
        domains_by_name = {d["domain"]: d for d in tm["domains"]}

        required_domains = {
            "provenance",
            "absence_state",
            "taint_state",
            "quarantine_state",
            "invalidation_marker",
            "durability_field",
            "speech_act",
            "retraction_event_outcome",
            "output_evaluability",
        }
        self.assertTrue(required_domains.issubset(set(domains_by_name.keys())))

        for dom in tm["domains"]:
            vals = dom["values"]
            trans = dom["transitions"]
            # Exhaustive Cartesian product over domain values
            self.assertEqual(len(trans), len(vals) ** 2, f"Non-exhaustive domain {dom['domain']}")
            seen_pairs = set()
            for tr in trans:
                g, p = tr["gold"], tr["pred"]
                seen_pairs.add((g, p))
                if g == p:
                    # Property 1: identity transition => no error
                    self.assertFalse(tr["is_error"], f"Identity error in {dom['domain']}: {g}")
                    self.assertEqual(tr["categories"], [])
                else:
                    # Property 2: every nonidentity transition => >= 1 diagnostic category
                    self.assertTrue(tr["is_error"], f"Nonidentity missed in {dom['domain']}: {g}->{p}")
                    self.assertGreaterEqual(len(tr["categories"]), 1, f"Empty category in {dom['domain']}: {g}->{p}")
                # Property 3: semantic equality => 0 semantic transitions
                if tr["semantic_equal"]:
                    self.assertFalse(
                        tr["semantic_transition"],
                        f"Semantic equality had semantic_transition=True in {dom['domain']}: {g}->{p}",
                    )
                # Property 4: unevaluable => never silently credited as clean
                if dom["domain"] == "output_evaluability" and p != "evaluable":
                    self.assertFalse(
                        tr["credited_as_clean"],
                        f"Unevaluable output silently credited as clean: {g}->{p}",
                    )
            self.assertEqual(len(seen_pairs), len(vals) ** 2)

        # Explicit separation of targeted retraction vs accidental disappearance
        ret_trans = {
            (t["gold"], t["pred"]): t for t in domains_by_name["retraction_event_outcome"]["transitions"]
        }
        t_premature = ret_trans[("targeted_retraction_applied", "accidental_disappearance")]
        self.assertTrue(t_premature["is_error"])
        self.assertIn("premature_forgetting_not_retraction", t_premature["categories"])
        self.assertFalse(t_premature["credited_as_clean"])

        t_over_retract = ret_trans[("retained_valid", "over_retracted_alternative_support")]
        self.assertTrue(t_over_retract["is_error"])
        self.assertIn("over_retraction_alternative_support", t_over_retract["categories"])


if __name__ == "__main__":
    unittest.main()
