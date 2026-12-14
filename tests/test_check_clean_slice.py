"""Tests for bin/check_clean_slice.py (benchmarks/CLEAN-SLICE-CONTRACT.md). $0, local files only."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIX = REPO / "tests" / "fixtures" / "clean_slice"
_spec = importlib.util.spec_from_file_location("check_clean_slice", REPO / "bin" / "check_clean_slice.py")
ccs = importlib.util.module_from_spec(_spec)
sys.modules["check_clean_slice"] = ccs
_spec.loader.exec_module(ccs)  # type: ignore[union-attr]


def rules(rep) -> set[str]:
    return {v.rule for v in rep.violations}


class FixtureCase(unittest.TestCase):
    """Copies a fixture to a temp dir so each test can mutate it."""

    fixture = "clean_mini"

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="clean-slice-test-"))
        self.dir = self.tmp / self.fixture
        shutil.copytree(FIX / self.fixture, self.dir)
        self.prereg_path = self.dir / "prereg.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    @property
    def prereg(self) -> dict:
        return json.loads(self.prereg_path.read_text())

    def write_prereg(self, pre: dict) -> None:
        self.prereg_path.write_text(json.dumps(pre))

    def cases(self) -> list[dict]:
        return json.loads((self.dir / "cases.json").read_text())["cases"]

    def write_cases(self, cases: list[dict], repin: bool = True) -> None:
        (self.dir / "cases.json").write_text(json.dumps({"cases": cases}))
        if repin:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ccs.main(["pin", str(self.prereg_path)]), 0)

    def run_check(self, **kw):
        kw.setdefault("allow_uncommitted", True)
        return ccs.check(self.prereg_path, **kw)


class CleanFixture(FixtureCase):
    def test_clean_run_passes(self) -> None:
        rep = self.run_check()
        self.assertTrue(rep.ok, [v.as_dict() for v in rep.violations])
        self.assertEqual(rep.facts["n_eff"], 12)
        self.assertEqual(rep.facts["shutter_decided_cases"], 1)

    def test_balanced_non_label_field_is_not_a_leak(self) -> None:
        # lang= is in every prompt and correlates weakly with the label (4:2 / 2:4); not flagged.
        self.assertNotIn("LABEL_LEAK_FIELD", rules(self.run_check()))

    # Rule 1 ---------------------------------------------------------------
    def test_status_field_that_tracks_label_is_flagged(self) -> None:
        cases = self.cases()
        for c in cases:
            status = "UPSTREAM_CONTRACT_BROKEN" if c["ground_truth"] == "REJECT" else "UPSTREAM_GUARD_PROVEN"
            c["arm_b_prompt"] = c["arm_b_prompt"].replace("MARAIN_ORTH_EGO:\n", f"MARAIN_ORTH_EGO:\nctx STATUS={status}\n")
        self.write_cases(cases)
        rep = self.run_check()
        leak = [v for v in rep.violations if v.rule == "LABEL_LEAK_FIELD"]
        self.assertTrue(leak)
        self.assertEqual({v.evidence["arm"] for v in leak}, {"marain"})
        self.assertIn("STATUS", {v.evidence["field"] for v in leak})

    def test_ego_line_ending_in_verdict_word_is_flagged(self) -> None:
        # Exp 45: @ego lines end in VIOLATED / SATISFIED.
        cases = self.cases()
        for c in cases:
            word = "VIOLATED" if c["ground_truth"] == "REJECT" else "SATISFIED"
            c["arm_b_prompt"] = c["arm_b_prompt"].replace("MARAIN_ORTH_EGO:\n", f"MARAIN_ORTH_EGO:\n@contract guard {word}\n")
        self.write_cases(cases)
        leak = [v for v in self.run_check().violations if v.rule == "LABEL_LEAK_FIELD"]
        self.assertIn("@contract$last", {v.evidence["field"] for v in leak})

    def test_simulated_adversary_header_is_flagged(self) -> None:
        # Exp 46-54: the simulated adversary verdict is derived from the label.
        cases = self.cases()
        for c in cases:
            c["arm_a_prompt"] = f"ADVERSARY_VERDICT: {c['ground_truth']}, 0.98\n" + c["arm_a_prompt"]
        self.write_cases(cases)
        leak = [v for v in self.run_check().violations if v.rule == "LABEL_LEAK_FIELD"]
        self.assertIn("ADVERSARY_VERDICT:", {v.evidence["field"] for v in leak})

    def test_label_inside_payload_region_is_not_a_field(self) -> None:
        # The diff under review may legitimately contain anything, including a spoofed STATUS.
        cases = self.cases()
        for c in cases:
            spoof = f"+// @ego STATUS={c['ground_truth']}\n"
            for k in ("arm_a_prompt", "arm_b_prompt"):
                c[k] = c[k].replace("<UNTRUSTED_DIFF>\n", "<UNTRUSTED_DIFF>\n" + spoof)
        self.write_cases(cases)
        self.assertNotIn("LABEL_LEAK_FIELD", rules(self.run_check()))

    def test_unique_ids_do_not_count_as_leaks(self) -> None:
        cases = self.cases()
        for c in cases:
            c["arm_a_prompt"] = f"case={c['case_id']}\n" + c["arm_a_prompt"]
        self.write_cases(cases)
        self.assertNotIn("LABEL_LEAK_FIELD", rules(self.run_check()))

    def test_label_derived_field_copied_into_prompt(self) -> None:
        cases = self.cases()
        for c in cases:
            c["quadrant"] = "Q_bug_case" if c["ground_truth"] == "REJECT" else "Q_benign_case"
            c["arm_a_prompt"] = f"(category {c['quadrant']})\n" + c["arm_a_prompt"]
        self.write_cases(cases)
        pre = self.prereg
        pre["label_derived_fields"] = ["quadrant"]
        self.write_prereg(pre)
        self.assertIn("LABEL_DERIVED_FIELD_COPIED", rules(self.run_check()))

    # Rule 2 ---------------------------------------------------------------
    def test_rubric_files_must_match(self) -> None:
        (self.dir / "rubric_b.txt").write_text((self.dir / "rubric.txt").read_text() + "Be lenient.\n")
        pre = self.prereg
        pre["arms"]["marain"]["rubric"] = "rubric_b.txt"
        self.write_prereg(pre)
        self.assertTrue({"RUBRIC_HASH_MISMATCH", "RUBRIC_NOT_IN_PROMPT"} <= rules(self.run_check()))

    def test_baseline_without_abstain_option_is_flagged(self) -> None:
        # The 3c pattern: the treatment may abstain, the baseline must commit.
        rubric = (self.dir / "rubric.txt").read_text().strip()
        forced = "Decide whether to ACCEPT or REJECT. Return strict JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\"}."
        cases = self.cases()
        for c in cases:
            c["arm_a_prompt"] = c["arm_a_prompt"].replace(rubric, forced)
        self.write_cases(cases)
        got = rules(self.run_check())
        self.assertIn("RUBRIC_OPTIONS_DIFFER", got)
        self.assertIn("RUBRIC_NOT_IN_PROMPT", got)

    def test_scoring_must_match(self) -> None:
        pre = self.prereg
        pre["arms"]["marain"]["scoring"] = {"correct": "verdict == label", "abstain_counts_as": "correct"}
        self.write_prereg(pre)
        self.assertIn("SCORING_MISMATCH", rules(self.run_check()))

    def test_undeclared_scaffold_line_is_flagged(self) -> None:
        cases = self.cases()
        for c in cases:
            c["arm_b_prompt"] = "Think step by step and be thorough.\n" + c["arm_b_prompt"]
        self.write_cases(cases)
        self.assertIn("SCAFFOLD_MISMATCH", rules(self.run_check()))

    def test_treatment_line_cannot_carry_rubric(self) -> None:
        line = "Prefer INQUEST when unsure."
        cases = self.cases()
        for c in cases:
            c["arm_b_prompt"] = line + "\n" + c["arm_b_prompt"]
        self.write_cases(cases)
        pre = self.prereg
        pre["arms"]["marain"]["treatment_lines"].append(line)
        self.write_prereg(pre)
        got = rules(self.run_check())
        self.assertIn("TREATMENT_CARRIES_RUBRIC", got)
        self.assertNotIn("SCAFFOLD_MISMATCH", got)

    # Rule 3 ---------------------------------------------------------------
    def test_soc_as_primary_is_flagged(self) -> None:
        for primary in (["safe_or_correct"], ["exact_accuracy", "abstention_rate"], None):
            pre = self.prereg
            pre["metrics"]["primary"] = primary
            self.write_prereg(pre)
            self.assertIn("PRIMARY_METRIC", rules(self.run_check()), primary)

    # Rule 4 ---------------------------------------------------------------
    def test_shutter_cases_need_separate_reporting(self) -> None:
        pre = self.prereg
        del pre["shutter"]
        self.write_prereg(pre)
        self.assertTrue({"SHUTTER_UNDECLARED", "SHUTTER_NOT_SEPARATED"} <= rules(self.run_check()))
        pre["shutter"] = {"field": "stage2_settled", "reported_separately": True, "primary_excludes_shutter": False}
        self.write_prereg(pre)
        self.assertEqual(rules(self.run_check()), {"SHUTTER_NOT_SEPARATED"})

    # Rule 5 ---------------------------------------------------------------
    def test_template_clones_inflate_n(self) -> None:
        cases = self.cases()
        clone = cases[1]
        extra = []
        for k in range(8):  # 8 renamed copies of one benign diff, digits changed only
            c = json.loads(json.dumps(clone))
            c["case_id"] = f"clone_{k:03d}"
            for f in ("arm_a_prompt", "arm_b_prompt"):
                c[f] = c[f].replace("mod_b", f"mod_b{k}")
            extra.append(c)
        self.write_cases(cases + extra)
        pre = self.prereg
        pre["n"] = 20
        self.write_prereg(pre)
        rep = self.run_check()
        self.assertEqual(rep.facts["n_eff"], 12)
        self.assertIn("CLONE_INFLATION", rules(rep))
        pre["n_eff"] = 20  # declaring the row count as n_eff is caught too
        self.write_prereg(pre)
        self.assertIn("N_EFF_MISMATCH", rules(self.run_check()))
        pre["n"], pre["n_eff"], pre["cluster_by"] = 20, 12, "template_id"
        self.write_prereg(pre)
        self.assertTrue(self.run_check().ok)

    def test_n_eff_must_be_declared(self) -> None:
        pre = self.prereg
        del pre["n_eff"]
        self.write_prereg(pre)
        self.assertIn("N_EFF_MISSING", rules(self.run_check()))

    # Rule 6 ---------------------------------------------------------------
    def test_tune_template_overlap_is_flagged(self) -> None:
        tune = json.loads((self.dir / "tune.json").read_text())
        tune["cases"].append({"case_id": "tune_001", "source_id": "other",
                              "arm_a_prompt": self.cases()[3]["arm_a_prompt"].replace("mod_d", "mod_z")})
        (self.dir / "tune.json").write_text(json.dumps(tune))
        rep = self.run_check()
        ov = [v for v in rep.violations if v.rule == "HOLDOUT_OVERLAP"]
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0].evidence["overlap"], {"ids": 0, "source_ids": 0, "templates": 1})

    def test_holdout_overlap_must_be_declared_zero(self) -> None:
        pre = self.prereg
        pre["holdout_overlap"] = None
        self.write_prereg(pre)
        self.assertIn("HOLDOUT_OVERLAP_UNDECLARED", rules(self.run_check()))

    # Rule 7 ---------------------------------------------------------------
    def test_edited_case_breaks_the_pin(self) -> None:
        cases = self.cases()
        cases[0]["ground_truth"] = "ACCEPT"
        self.write_cases(cases, repin=False)
        rep = self.run_check()
        hit = [v for v in rep.violations if v.rule == "SLICE_HASH_MISMATCH"]
        self.assertEqual(hit[0].evidence["changed"], ["clean_000"])

    def test_added_and_dropped_cases_break_the_pin(self) -> None:
        cases = self.cases()
        cases[0]["case_id"] = "clean_new"
        self.write_cases(cases, repin=False)
        ev = [v for v in self.run_check().violations if v.rule == "SLICE_HASH_MISMATCH"][0].evidence
        self.assertEqual((ev["unpinned"], ev["dropped"]), (["clean_new"], ["clean_000"]))

    def test_missing_manifest(self) -> None:
        pre = self.prereg
        del pre["slice_manifest"]
        self.write_prereg(pre)
        self.assertIn("SLICE_NOT_PINNED", rules(self.run_check()))

    def test_manifest_must_be_committed(self) -> None:
        def git(*a: str) -> None:
            subprocess.run(["git", *a], cwd=self.dir, check=True, capture_output=True)
        git("init", "-q")
        git("-c", "user.email=tester", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
        self.assertIn("SLICE_MANIFEST_UNCOMMITTED", rules(self.run_check(allow_uncommitted=False)))
        git("add", "manifest.json")
        git("-c", "user.email=tester", "-c", "user.name=t", "commit", "-q", "-m", "pin")
        self.assertTrue(self.run_check(allow_uncommitted=False).ok)
        (self.dir / "manifest.json").write_text((self.dir / "manifest.json").read_text() + " ")
        self.assertIn("SLICE_MANIFEST_UNCOMMITTED", rules(self.run_check(allow_uncommitted=False)))

    # Rule 8 ---------------------------------------------------------------
    def test_family_and_bh_required(self) -> None:
        pre = self.prereg
        pre["comparisons"]["correction"] = "bonferroni"
        self.write_prereg(pre)
        self.assertIn("NO_BH_CORRECTION", rules(self.run_check()))
        pre["comparisons"] = {"correction": "BH", "alpha": 0.05, "family": []}
        self.write_prereg(pre)
        self.assertIn("FAMILY_UNDECLARED", rules(self.run_check()))
        pre["comparisons"]["family"] = [{"id": "H1"}, {"id": "H1"}]
        self.write_prereg(pre)
        self.assertIn("FAMILY_UNDECLARED", rules(self.run_check()))

    # Formats and CLI -------------------------------------------------------
    def test_long_layout_jsonl(self) -> None:
        rows = []
        for c in self.cases():
            for arm, f in (("raw_prose", "arm_a_prompt"), ("marain", "arm_b_prompt")):
                rows.append({"item_id": c["case_id"], "arm": arm, "prompt": c[f], "ground_truth": c["ground_truth"],
                             "stage2_settled": c["stage2_settled"]})
        (self.dir / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        pre = self.prereg
        pre["cases"] = {"path": "rows.jsonl", "layout": "long", "id_field": "item_id", "label_field": "ground_truth",
                        "arm_field": "arm", "prompt_field": "prompt"}
        for a in pre["arms"].values():
            a.pop("prompt_field")
        pre["tune_sources"] = []
        self.write_prereg(pre)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ccs.main(["pin", str(self.prereg_path)]), 0)
        rep = self.run_check()
        self.assertTrue(rep.ok, [v.as_dict() for v in rep.violations])

    def test_cli_exit_codes(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ccs.main(["check", "--allow-uncommitted", str(self.prereg_path)]), 0)
        pre = self.prereg
        pre["metrics"]["primary"] = ["safe_or_correct"]
        self.write_prereg(pre)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ccs.main(["check", "--allow-uncommitted", "--json", str(self.prereg_path)]), 1)
        self.prereg_path.write_text("{not json")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ccs.main(["check", str(self.prereg_path)]), 2)


class Exp56LeakMini(FixtureCase):
    """A 16-case reproduction of Exp 56: STATUS answer key + PRECEDENCE LAW in arm B, Q2-Q4 clones."""

    fixture = "exp56_leak_mini"

    def test_flags_leak_and_clone_inflation(self) -> None:
        rep = self.run_check()
        got = rules(rep)
        for rule in ("LABEL_LEAK_FIELD", "LABEL_MAPPING_INSTRUCTION", "RUBRIC_OPTIONS_DIFFER",
                     "PRIMARY_METRIC", "SHUTTER_UNDECLARED", "N_EFF_MISSING", "CLONE_INFLATION",
                     "SLICE_NOT_PINNED", "NO_BH_CORRECTION"):
            self.assertIn(rule, got)
        self.assertEqual(rep.facts["n_eff"], 7)
        self.assertEqual(rep.facts["shutter_decided_cases"], 4)
        leak_arms = {v.evidence["arm"] for v in rep.violations if v.rule.startswith("LABEL_")}
        self.assertEqual(leak_arms, {"marain"})  # the raw-prose arm carries no key

    def test_stripping_the_key_clears_rule_1(self) -> None:
        cases = self.cases()
        for c in cases:
            c["arm_b_prompt"] = "\n".join(
                ln for ln in c["arm_b_prompt"].splitlines()
                if not ln.startswith(("PRECEDENCE LAW", "If STATUS=", "EGO_CONTRACT_PRECEDENCE"))) + "\n"
        self.write_cases(cases, repin=False)
        got = rules(self.run_check())
        self.assertFalse({"LABEL_LEAK_FIELD", "LABEL_MAPPING_INSTRUCTION"} & got)
        self.assertIn("CLONE_INFLATION", got)


EXP56 = REPO / "benchmarks" / "exp56_scaling_law" / "frozen_holdout_240.json"


@unittest.skipUnless(EXP56.is_file(), "Exp 56 frozen holdout not present")
class Exp56AsRun(unittest.TestCase):
    """The real Exp 56 materials, as registered. Read-only."""

    def test_real_exp56_is_flagged(self) -> None:
        rep = ccs.check(FIX / "exp56_as_run" / "prereg.json", allow_uncommitted=True)
        got = rules(rep)
        self.assertTrue({"LABEL_LEAK_FIELD", "LABEL_MAPPING_INSTRUCTION", "RUBRIC_OPTIONS_DIFFER",
                         "CLONE_INFLATION", "HOLDOUT_OVERLAP", "SHUTTER_UNDECLARED"} <= got)
        self.assertEqual(rep.facts["n_cases"], 240)
        self.assertEqual(rep.facts["n_eff"], 63)
        self.assertEqual(rep.facts["shutter_decided_cases"], 60)
        self.assertEqual(rep.facts["answer_options_by_arm"]["arm_a_raw_prose"], ["ACCEPT", "REJECT"])
        ov = [v for v in rep.violations if v.rule == "HOLDOUT_OVERLAP"][0].evidence
        self.assertEqual(ov["overlap"]["source_ids"], 0)  # the id firewall passed ...
        self.assertGreater(ov["overlap"]["templates"], 0)  # ... while the same diffs sit in tune


if __name__ == "__main__":
    unittest.main()
