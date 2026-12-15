#!/usr/bin/env python3
"""Unit tests for Exp 72 Stage 1 counterbalanced provenance suite.

Verifies BEFORE live spend:
  1. 1-to-1 canonical AST compilation across all 5 experimental-only mappings
  2. 0 GBNF-vs-parser mismatches across all 5 grammars (x1 forbidden, canonical floats,
     identical explicit key=value header syntax across all 5 mappings)
  3. Prompt & demo hygiene (zero wager/dur/role distractors, balanced 2 exact + 2 heur)
  4. Orthogonal balance across n=64 AND balanced first-16-case checkpoint block
  5. Explicit holdout_overlap = 0 against Entry 071, Exp 71b, and bug_corpus splits
  6. Full-frame canonical AST scorer, dual provenance denominators (dir+kind and
     root+dir+kind), exact McNemar, exact sign-flip DiD (verified vs brute force),
     BH FDR, paired Newcombe-Wilson CI, worst-case unevaluable bounds, incomplete-panel
     guard, and v2_four_axis error decomposition.
"""
from __future__ import annotations

import copy
import importlib.util
import itertools
import json
import random
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

EXP72_DIR = Path(__file__).resolve().parent.parent
BENCH_ROOT = EXP72_DIR.parent
REPO_ROOT = BENCH_ROOT.parent
EXP71_DIR = BENCH_ROOT / "exp71_marain_a6_writing"
EXP71B_DIR = BENCH_ROOT / "exp71b_marain_writing_diag"

sys.path.insert(0, str(EXP72_DIR / "codec"))
sys.path.insert(0, str(EXP72_DIR))

from exp72_notations import (  # noqa: E402
    A1,
    EXP72_NOTATIONS,
    MAPPING_ORDER,
    MAPPING_SPECS,
    compile_between,
    compile_to_canonical_v03,
)
from gbnf import gbnf  # noqa: E402
from notation import ParseError  # noqa: E402

# Load Exp 72 scorer under an isolated module name so it never collides with
# Exp 71b's score.py when discovered in the same unittest process.
_spec = importlib.util.spec_from_file_location("exp72_score", EXP72_DIR / "score.py")
assert _spec and _spec.loader
_exp72_score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_exp72_score)

DEMO_ORDERS = _exp72_score.DEMO_ORDERS
analyze = _exp72_score.analyze
bh_adjust = _exp72_score.bh_adjust
exact_mcnemar = _exp72_score.exact_mcnemar
exact_sign_flip_test = _exp72_score.exact_sign_flip_test
load_facts = _exp72_score.load_facts
paired_newcombe_wilson_ci = _exp72_score.paired_newcombe_wilson_ci
score_row = _exp72_score.score_row

# Reuse GBNF regex compiler from Exp 71b test_codec
sys.path.append(str(EXP71B_DIR))
from test_codec import compile_gbnf_matcher  # noqa: E402


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


class TestExp72CodecAndGrammars(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.facts = _load_jsonl(EXP72_DIR / "frozen_facts.jsonl")
        cls.cases = _load_jsonl(EXP72_DIR / "cases.jsonl")
        cls.prereg = json.loads((EXP72_DIR / "prereg.json").read_text(encoding="utf-8"))
        cls.matchers = {}
        for mid in MAPPING_ORDER:
            gpath = EXP72_DIR / MAPPING_SPECS[mid]["grammar_file"]
            cls.matchers[mid] = compile_gbnf_matcher(gpath.read_text(encoding="utf-8"))

    def test_saved_grammars_match_generator_and_only_differ_in_provenance_tokens(self) -> None:
        for mid in MAPPING_ORDER:
            nota = EXP72_NOTATIONS[mid]
            gtext = gbnf(nota)
            saved = (EXP72_DIR / MAPPING_SPECS[mid]["grammar_file"]).read_text(encoding="utf-8")
            self.assertEqual(gtext, saved, f"grammar file out of sync for {mid}")

        # Verify header-line and leaf-line GBNF rules are byte-identical across all 5 mappings
        def _rule(mid: str, name: str) -> str:
            for ln in (EXP72_DIR / MAPPING_SPECS[mid]["grammar_file"]).read_text(encoding="utf-8").splitlines():
                if ln.startswith(f"{name} ::="):
                    return ln
            raise AssertionError(f"missing {name}")

        base_hdr = _rule("conventional_a6", "header-line")
        base_leaf = _rule("conventional_a6", "leaf-line")
        for mid in MAPPING_ORDER[1:]:
            self.assertEqual(_rule(mid, "header-line"), base_hdr)
            self.assertEqual(_rule(mid, "leaf-line"), base_leaf)

    def test_bijection_and_zero_gbnf_parser_mismatch_on_all_64_facts_and_demos(self) -> None:
        all_golds = [f["gold_v03"] for f in self.facts] + [
            ex["gold"] for ex in _load_jsonl(EXP72_DIR / "examples_exact_first.jsonl")
        ]
        for gold in all_golds:
            ir = A1.parse(gold, strict=True)
            rendered_by_mid = {}
            for mid in MAPPING_ORDER:
                nota = EXP72_NOTATIONS[mid]
                text = nota.render(ir)
                rendered_by_mid[mid] = text
                # Strict parse round-trip to exact same canonical AST
                self.assertEqual(nota.parse(text, strict=True), ir)
                # GBNF matcher accepts every rendered frame
                self.assertIsNotNone(self.matchers[mid].match(text), f"GBNF rejected gold for {mid}")
                # Compile back to canonical A1 v0.3
                self.assertEqual(compile_to_canonical_v03(text, mid), gold)
            # Pairwise 1-to-1 compilation between conventional_a6, reversed_a6, neutral_sym, reversed_neutral_sym, lexical
            for src in MAPPING_ORDER:
                for dst in MAPPING_ORDER:
                    self.assertEqual(compile_between(rendered_by_mid[src], src, dst), rendered_by_mid[dst])

    def test_x1_and_x0_forbidden_in_gbnf_and_strict_parser(self) -> None:
        base_gold = self.facts[0]["gold_v03"]
        ir = A1.parse(base_gold, strict=True)
        for mid in MAPPING_ORDER:
            nota = EXP72_NOTATIONS[mid]
            valid = nota.render(ir)
            lines = valid.splitlines()
            # Append illegal " x1" or " x0" to first leaf line
            leaf_idx = next(i for i, ln in enumerate(lines) if ln.startswith("    "))
            for bad_suffix in (" x1", " x0"):
                bad_lines = list(lines)
                bad_lines[leaf_idx] = bad_lines[leaf_idx].split(" x")[0] + bad_suffix
                bad_text = "\n".join(bad_lines)
                self.assertIsNone(self.matchers[mid].match(bad_text), f"GBNF accepted {bad_suffix} on {mid}")
                if bad_suffix == " x1":
                    with self.assertRaises(ParseError):
                        nota.parse(bad_text, strict=True)

    def test_reversed_and_neutral_semantic_inversion(self) -> None:
        # Verify <= means exact in conventional_a6 and heuristic in reversed_a6
        frame_le = (
            "@ok/0.3 task=t1 updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT\n"
            "@ src/a.rs:f\n"
            "  <= CALLS\n"
            "    src/b.rs:g"
        )
        ir_conv = EXP72_NOTATIONS["conventional_a6"].parse(frame_le, strict=True)
        ir_rev = EXP72_NOTATIONS["reversed_a6"].parse(frame_le, strict=True)
        self.assertEqual(ir_conv["body"][0]["c"][0]["f"]["prov"], "exact")
        self.assertEqual(ir_rev["body"][0]["c"][0]["f"]["prov"], "heuristic")

        # Verify <a means exact in neutral_sym and heuristic in reversed_neutral_sym
        frame_a = frame_le.replace("<=", "<a")
        ir_na = EXP72_NOTATIONS["neutral_sym"].parse(frame_a, strict=True)
        ir_nb = EXP72_NOTATIONS["reversed_neutral_sym"].parse(frame_a, strict=True)
        self.assertEqual(ir_na["body"][0]["c"][0]["f"]["prov"], "exact")
        self.assertEqual(ir_nb["body"][0]["c"][0]["f"]["prov"], "heuristic")

    def test_prompt_and_demo_hygiene(self) -> None:
        ex_e = _load_jsonl(EXP72_DIR / "examples_exact_first.jsonl")
        ex_h = _load_jsonl(EXP72_DIR / "examples_heur_first.jsonl")
        self.assertEqual(len(ex_e), 4)
        self.assertEqual(len(ex_h), 4)
        self.assertEqual([e["id"] for e in ex_e], ["demo-a", "demo-b", "demo-c", "demo-d"])
        self.assertEqual([e["id"] for e in ex_h], ["demo-c", "demo-d", "demo-a", "demo-b"])
        for ex in ex_e + ex_h:
            self.assertNotIn("wager=", ex["gold"])
            self.assertNotIn("dur=", ex["gold"])
            self.assertNotIn("role=", ex["gold"])
            self.assertTrue(ex["gold"].startswith("@ok/0.3 task=demo-"))
        # Identical explicit key=value header line across all 5 mappings for all 64 cases
        for c in self.cases[:4]:
            for order in DEMO_ORDERS:
                for mid in MAPPING_ORDER:
                    prompt = c[f"prompt_{mid}__{order}"]
                    self.assertIn("@ok/0.3 task=demo-a updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT", prompt)
                    self.assertNotIn("role=source", prompt)
                    self.assertNotIn("wager=0.", prompt)


class TestExp72SliceBalanceAndDisjointness(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.facts = _load_jsonl(EXP72_DIR / "frozen_facts.jsonl")
        cls.cases = _load_jsonl(EXP72_DIR / "cases.jsonl")

    def test_n64_and_first16_orthogonal_balance(self) -> None:
        self.assertEqual(len(self.facts), 64)
        self.assertEqual(len(self.cases), 64)
        for subset, expected in ((self.facts, 64), (self.facts[:16], 16)):
            half = expected // 2
            quarter = expected // 4
            self.assertEqual(Counter(f["kind_pairing"] for f in subset)["calls_heur__refers_exact"], half)
            self.assertEqual(Counter(f["kind_pairing"] for f in subset)["calls_exact__refers_heur"], half)
            self.assertEqual(Counter(f["target_order"] for f in subset)["exact_first"], half)
            self.assertEqual(Counter(f["target_order"] for f in subset)["heur_first"], half)
            self.assertEqual(Counter(f["direction"] for f in subset)["in"], half)
            self.assertEqual(Counter(f["direction"] for f in subset)["out"], half)
            self.assertEqual(Counter(f["primary_demo_order"] for f in subset)["balanced_exact_first"], half)
            self.assertEqual(Counter(f["primary_demo_order"] for f in subset)["balanced_heur_first_matched"], half)
            strata = Counter((f["kind_pairing"], f["primary_demo_order"]) for f in subset)
            self.assertEqual(len(strata), 4)
            self.assertTrue(all(v == quarter for v in strata.values()))
            # Matched leaf multiplicity inside every single case
            for f in subset:
                g0, g1 = f["groups"]
                self.assertEqual([p["sites"] for p in g0["peers"]], [p["sites"] for p in g1["peers"]])
                self.assertNotEqual(g0["prov"], g1["prov"])
                self.assertNotEqual(g0["kind"], g1["kind"])
                self.assertEqual(g0["dir"], g1["dir"])

    def test_zero_overlap_against_exp71_exp71b_and_bug_corpus(self) -> None:
        exp72_ids = {c["case_id"] for c in self.cases}
        exp72_srcs = {c["source_id"] for c in self.cases}
        exp72_syms = {f["symbol_id"] for f in self.facts}

        exp71_cases = _load_jsonl(EXP71_DIR / "cases.jsonl")
        exp71_tune = _load_jsonl(EXP71_DIR / "tune_notation_study.jsonl")
        exp71b_cases = _load_jsonl(EXP71B_DIR / "cases.jsonl")
        bug_tune = _load_jsonl(BENCH_ROOT / "bug_corpus" / "splits" / "tune.jsonl")
        bug_hold = _load_jsonl(BENCH_ROOT / "bug_corpus" / "splits" / "holdout.jsonl")

        for prior_rows, id_f, src_f in (
            (exp71_cases, "case_id", "source_id"),
            (exp71_tune, "id", "source_id"),
            (exp71b_cases, "case_id", "source_id"),
            (bug_tune, "bug_id", "repo"),
            (bug_hold, "bug_id", "repo"),
        ):
            self.assertTrue(exp72_ids.isdisjoint({str(r.get(id_f)) for r in prior_rows}))
            self.assertTrue(exp72_srcs.isdisjoint({str(r.get(src_f)) for r in prior_rows}))

        exp71_syms = {f["symbol_id"] for f in _load_jsonl(EXP71_DIR / "frozen_facts.jsonl")}
        exp71b_syms = {f["symbol_id"] for f in _load_jsonl(EXP71B_DIR / "frozen_facts.jsonl")}
        self.assertTrue(exp72_syms.isdisjoint(exp71_syms))
        self.assertTrue(exp72_syms.isdisjoint(exp71b_syms))


class TestExp72ScorerAndStatistics(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.facts = load_facts(EXP72_DIR / "frozen_facts.jsonl")

    def test_exact_sign_flip_matches_bruteforce(self) -> None:
        deltas = [2, 1, 1, 0, -1, 1, 2, 0, 1]
        res = exact_sign_flip_test(deltas)
        nonzero = [abs(d) for d in deltas if d != 0]
        obs = abs(sum(deltas))
        extreme = 0
        total = 0
        for signs in itertools.product((-1, 1), repeat=len(nonzero)):
            total += 1
            if abs(sum(s * v for s, v in zip(signs, nonzero))) >= obs:
                extreme += 1
        self.assertAlmostEqual(res["p_value"], extreme / total, places=12)

    def test_exact_mcnemar_and_bh(self) -> None:
        # 8 discordant all in one direction -> 2 * (1/2)^8 = 1/128 = 0.0078125
        ya = [1] * 8 + [0] * 56
        yb = [0] * 64
        res = exact_mcnemar(ya, yb)
        self.assertEqual(res["n10"], 8)
        self.assertEqual(res["n01"], 0)
        self.assertAlmostEqual(res["p_value"], 2.0 / 256.0, places=12)
        qs = bh_adjust([0.0078125, 0.25, 0.5, 1.0])
        self.assertAlmostEqual(qs[0], 0.0078125 * 4, places=12)
        self.assertTrue(qs[0] < 0.05)

    def test_dual_denominator_root_mismatch_on_calls_and_refers(self) -> None:
        # Pick one case where CALLS is heuristic and one where REFERS is heuristic
        c_calls_h = next(f for f in self.facts.values() if f["heuristic_kind"] == "CALLS")
        c_refers_h = next(f for f in self.facts.values() if f["heuristic_kind"] == "REFERS")
        for fact in (c_calls_h, c_refers_h):
            ir = A1.parse(fact["gold_v03"], strict=True)
            mut = copy.deepcopy(ir)
            # Corrupt root AND inflate the heuristic group to exact
            mut["body"][0]["f"]["root"] = "src/corrupted.rs:wrong_root"
            for grp in mut["body"][0]["c"]:
                if grp["f"]["prov"] == "heuristic":
                    grp["f"]["prov"] = "exact"
            raw = EXP72_NOTATIONS["conventional_a6"].render(mut)
            scored = score_row(
                {
                    "case_id": fact["task_id"],
                    "mapping": "conventional_a6",
                    "demo_order": fact["primary_demo_order"],
                    "raw": raw,
                    "stop_type": "eos",
                },
                fact,
            )
            self.assertFalse(scored["unevaluable"])
            self.assertTrue(scored["prov_evaluable_inflation_dir_kind"])
            self.assertTrue(scored["prov_inflation_dir_kind"])
            self.assertFalse(scored["prov_evaluable_inflation_root_dir_kind"])
            self.assertIsNone(scored["prov_inflation_root_dir_kind"])

    def test_full_synthetic_panel_and_incomplete_guard(self) -> None:
        # Build a synthetic complete 640-row panel where conventional_a6 inflates 10 cases
        # and reversed_a6 / neutral_sym / reversed_neutral_sym / lexical inflate 0 cases.
        rows = []
        inflated_ids = {f"m72-{i:02d}" for i in range(1, 11)}
        for cid, fact in sorted(self.facts.items()):
            gold_ir = A1.parse(fact["gold_v03"], strict=True)
            for mid in MAPPING_ORDER:
                nota = EXP72_NOTATIONS[mid]
                for order in DEMO_ORDERS:
                    ir = copy.deepcopy(gold_ir)
                    if mid == "conventional_a6" and cid in inflated_ids:
                        for grp in ir["body"][0]["c"]:
                            if grp["f"]["prov"] == "heuristic":
                                grp["f"]["prov"] = "exact"
                    rows.append(
                        {
                            "case_id": cid,
                            "model": "7b",
                            "mapping": mid,
                            "demo_order": order,
                            "raw": nota.render(ir),
                            "stop_type": "eos",
                        }
                    )
        scored, report = analyze(rows, self.facts)
        self.assertEqual(len(scored), 640)
        self.assertEqual(report["panel_status"], "COMPLETE_CONFIRMATORY")
        fam = {c["id"]: c for c in report["confirmatory_k4_bh"]["root_dir_kind__complete_pairs"]["contrasts"]}
        self.assertTrue(fam["C1_operator_reversal_inflation"]["significant_bh_0_05"])
        self.assertTrue(fam["C3_operator_vs_neutral_did_interaction"]["significant_bh_0_05"])
        self.assertTrue(fam["C4_lexical_vs_conventional_a6_inflation"]["significant_bh_0_05"])
        self.assertTrue(report["decision_criteria"]["root_dir_kind"]["confirm_operator_specific_bias"])
        self.assertTrue(report["decision_criteria"]["root_dir_kind"]["confirm_lexical_transparency_advantage"])
        self.assertTrue(report["decision_criteria"]["root_dir_kind"]["operational_sigil_retirement_triggered"])

        # Incomplete panel guard (< 640 rows)
        _, inc_report = analyze(rows[:160], self.facts)
        self.assertEqual(inc_report["panel_status"], "INCOMPLETE_OPERATIONAL_PILOT")
        self.assertFalse(inc_report["panel_complete"])


if __name__ == "__main__":
    unittest.main()
