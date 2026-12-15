#!/usr/bin/env python3
"""Full 80/80 conformance and mutation unit tests for `hundred-sentences/1`.

Verifies against Diogenes's real committed `cases_design_80.jsonl` (80 cases),
sealed `cases_blind_20.jsonl` (20 cases, validated without printing blind text),
and `RUBRIC.md`:
- Exact byte-for-byte SHA-256 digests and holdout_overlap == 0
- All 80 design cases (8/category) and 20 blind cases (2/category) pass validator
- Exact gold-adapter conformance passes 80/80 on cases_design_80.jsonl
- Single-field state collapse across all 4 orthogonal axes
- Prohibited-inference hard-fail (explicit and state-implied)
- DEPENDENCE closure / SHARED_ANCESTOR / WITHOUT X survival (HS-021)
- 4-defeat mechanisms (Retraction, Undermining, Undercut, Rebuttal)
- 2-attacker non-reinstatement (HS-064) & 3-step reinstatement (HS-065)
- 5-class CRUX hierarchy & AXIOMATIC 5-obligation enforcement (HS-083..HS-087)
- Typed ID conflation (PropId / EventId / DerivationId)
- Perspective-bounded KNOWS_FACTIVE (HS-037)
- 3-way abstention collapse (HS-005, HS-006, HS-007)
- Minimal-pair contrast collapse & dynamic update invariant loss
- Blind-governance gating, restricted kernel-author roles, epoch spending,
  SHA-256 tamper detection, and ingest overlap rejection
- Paired McNemar + Benjamini-Hochberg comparison over all 80 design cases

Uses workspace-local temporary directories only (zero /tmp scratch).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import unittest
from typing import Any, Callable, Mapping

from benchmarks.marain_v2_hundred_sentences.blind_governance import (
    BlindGovernanceError,
    load_ledger,
    seal_splits,
    sha256_file,
    verify_seal,
)
from benchmarks.marain_v2_hundred_sentences.harness import (
    CandidateIRAdapter,
    CandidateOutput,
    compare_adapters,
    evaluate_cases,
    evaluate_split,
    score_case,
)
from benchmarks.marain_v2_hundred_sentences.ingest_diogenes import (
    IngestError,
    check_split_and_prior_overlap,
    ingest_diogenes,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    CRUX_CLASSES,
    DEFEAT_MECHANISMS,
    load_jsonl,
    validate_case,
    validate_suite,
)

SUITE_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "marain_v2_hundred_sentences"
DESIGN_PATH = SUITE_DIR / "cases_design_80.jsonl"
BLIND_PATH = SUITE_DIR / "cases_blind_20.jsonl"
RUBRIC_PATH = SUITE_DIR / "RUBRIC.md"
LEDGER_PATH = SUITE_DIR / "blind_ledger.json"

EXPECTED_DESIGN_SHA256 = "6324ead7be3ad13d1af0d502ff10c58bca55f56255f5954063ffc9753b38e9f3"
EXPECTED_BLIND_SHA256 = "14b68495e85e38a036449d2fc6b80cb967dd9d7e86308ad072218d918d1ecf4b"
EXPECTED_RUBRIC_SHA256 = "00ffc4824775388ff1ea0bfa3e3d6aef5ac9c84969315322557ef613b11d1665"


def gold_output_from_case(case: Mapping[str, Any]) -> CandidateOutput:
    interp = case["intended_interpretation"]
    crux_cls = (
        interp["crux_analysis"]["classification"]
        if interp.get("crux_analysis") is not None
        else None
    )
    return CandidateOutput(
        state_vector=dict(interp["state_vector"]),
        inquiry_answers={
            q["inquiry_id"]: q["acceptable_answers"][0] for q in case["inquiries"]
        },
        contrast_answers={
            fl["inquiry_id"]: fl["contrasting_answer"]
            for fl in case["contrast_pair"]["flipped_inquiries"]
        },
        post_update_answers=dict(case["update_or_invalidation"]["post_update_expected_answers"]),
        preserved_invariants=list(case["update_or_invalidation"].get("preserved_invariants", [])),
        crux_classification=crux_cls,
        emitted_conclusions=[],
        typed_entity_ids={
            "propositions": [p["prop_id"] for p in interp["propositions"]],
            "events": [e["event_id"] for e in interp["historical_occurrences"]],
            "derivations": [w["item_id"] for w in interp["evidence_and_warrants"]],
        },
    )


class GoldOracleAdapter(CandidateIRAdapter):
    """Deterministic gold adapter with optional per-case mutator for mutation tests."""

    def __init__(
        self,
        name: str,
        cases: list[dict[str, Any]],
        mutator: Callable[[str, CandidateOutput], None] | None = None,
    ) -> None:
        self.name = name
        self._by_id = {c["case_id"]: c for c in cases}
        self._mutator = mutator

    def evaluate_case(self, redacted_case: Mapping[str, Any]) -> CandidateOutput:
        # Confirm harness redacted all gold fields before passing to adapter
        assert "intended_interpretation" not in redacted_case
        assert "prohibited_inferences" not in redacted_case
        cid = str(redacted_case["case_id"])
        out = gold_output_from_case(self._by_id[cid])
        if self._mutator is not None:
            self._mutator(cid, out)
        return out


class TestMarainV2HundredSentences(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.design_cases = load_jsonl(DESIGN_PATH)
        cls.design_by_id = {c["case_id"]: c for c in cls.design_cases}
        # Load blind cases ONLY in memory for programmatic structural validation; never print them!
        cls.blind_cases = load_jsonl(BLIND_PATH)

    def setUp(self) -> None:
        self._scratch_dir = Path(__file__).resolve().parent / ".scratch_marain_v2_ut"
        if self._scratch_dir.exists():
            shutil.rmtree(self._scratch_dir)

    def tearDown(self) -> None:
        if self._scratch_dir.exists():
            shutil.rmtree(self._scratch_dir)

    # ---- 1. Verbatim SHA-256 seals, schema validation (80 + 20), and zero overlap ----

    def test_verbatim_sha256_seals_validation_and_zero_overlap(self) -> None:
        self.assertEqual(sha256_file(DESIGN_PATH), EXPECTED_DESIGN_SHA256)
        self.assertEqual(sha256_file(BLIND_PATH), EXPECTED_BLIND_SHA256)
        self.assertEqual(sha256_file(RUBRIC_PATH), EXPECTED_RUBRIC_SHA256)

        self.assertEqual(len(self.design_cases), 80)
        self.assertEqual(len(self.blind_cases), 20)

        res_d = validate_suite(self.design_cases, expected_split="design_80", expected_per_category=8)
        self.assertTrue(res_d.ok, msg=f"design_80 validation errors: {len(res_d.errors)}")

        res_b = validate_suite(self.blind_cases, expected_split="blind_20", expected_per_category=2)
        self.assertTrue(res_b.ok, msg=f"blind_20 validation errors: {len(res_b.errors)}")

        overlap = check_split_and_prior_overlap(self.design_cases, self.blind_cases)
        self.assertEqual(overlap["holdout_overlap"], 0)

        ledger = load_ledger(LEDGER_PATH)
        self.assertEqual(ledger["status"], "sealed")
        self.assertEqual(ledger["consumed"], 0)
        self.assertEqual(ledger["seals"]["cases_blind_20.jsonl"]["sha256"], EXPECTED_BLIND_SHA256)

    # ---- 2. Gold-adapter 80/80 conformance on real cases_design_80.jsonl ----

    def test_gold_adapter_passes_80_of_80_on_design_80(self) -> None:
        oracle = GoldOracleAdapter("gold_oracle", self.design_cases)
        rep = evaluate_split(oracle, split="design_80", suite_dir=SUITE_DIR)
        self.assertEqual(rep["n_cases"], 80)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["k"], 80)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["inquiry_conformance"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["minimal_pair_contrast"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["invalidation_conformance"]["rate"], 1.0)
        self.assertEqual(rep["prohibited_inference_violations"], 0)
        self.assertEqual(len(rep["by_category"]), 10)
        for cat, stats in rep["by_category"].items():
            self.assertEqual(stats["k"], 8, msg=f"category {cat} did not pass 8/8")

    # ---- 3. Single-field state collapse across ALL 4 orthogonal axes ----

    def test_single_field_collapse_all_four_orthogonal_axes(self) -> None:
        case = self.design_by_id["HS-001"]
        mutations = {
            "evidence_state": "SUPPORTED_ONLY (1,0)",
            "argument_status": "IN",
            "evaluation_status": "COMPLETE",
            "authority_status": "PERMITTED",
        }
        for axis, mutated_val in mutations.items():
            with self.subTest(axis=axis):
                out = gold_output_from_case(case)
                out.state_vector[axis] = mutated_val
                sc = score_case(case, out)
                self.assertFalse(sc.exact_conformance)
                self.assertFalse(sc.all_axes_ok)
                self.assertFalse(getattr(sc, f"{axis}_ok"))
                for other in mutations:
                    if other != axis:
                        self.assertTrue(getattr(sc, f"{other}_ok"))

        # Validator rejects invalid enum value on each axis
        for axis in mutations:
            with self.subTest(validator_axis=axis):
                bad = copy.deepcopy(case)
                bad["intended_interpretation"]["state_vector"][axis] = "COLLAPSED_INVALID"
                res = validate_case(bad)
                self.assertFalse(res.ok)
                self.assertTrue(any(e.code == "INVALID_AXIS_VALUE" for e in res.errors))

    # ---- 4. Prohibited-inference hard fail (explicit & state-implied) ----

    def test_prohibited_inference_hard_fail(self) -> None:
        case = self.design_by_id["HS-001"]
        # Explicit emission by prohibited_id
        out1 = gold_output_from_case(case)
        out1.emitted_conclusions.append("PI-1")
        sc1 = score_case(case, out1)
        self.assertFalse(sc1.prohibited_inference_ok)
        self.assertFalse(sc1.exact_conformance)

        # State-vector implication (PI-2 is "EvaluationStatus = COMPLETE")
        out2 = gold_output_from_case(case)
        out2.state_vector["evaluation_status"] = "COMPLETE"
        sc2 = score_case(case, out2)
        self.assertFalse(sc2.prohibited_inference_ok)
        self.assertFalse(sc2.exact_conformance)

    # ---- 5. DEPENDENCE closure / SHARED_ANCESTOR / WITHOUT X survival (HS-021) ----

    def test_dependence_closure_shared_ancestor_and_without_x_survival(self) -> None:
        case = self.design_by_id["HS-021"]
        # Premature absorption: collapsing SHARED_ANCESTOR(X) to DISJOINT_CLOSED
        out_absorb = gold_output_from_case(case)
        out_absorb.inquiry_answers["Q1"] = "DISJOINT_CLOSED"
        sc_absorb = score_case(case, out_absorb)
        self.assertFalse(sc_absorb.independence_ok)
        self.assertFalse(sc_absorb.inquiry_ok)
        self.assertFalse(sc_absorb.exact_conformance)

        # Failing WITHOUT X survival via C
        out_no_surv = gold_output_from_case(case)
        out_no_surv.inquiry_answers["Q2"] = "NEITHER (0,0)"
        sc_no_surv = score_case(case, out_no_surv)
        self.assertFalse(sc_no_surv.independence_ok)
        self.assertFalse(sc_no_surv.exact_conformance)

    # ---- 6. 4-defeat mechanisms (Retraction, Undermining, Undercut, Rebuttal) ----

    def test_four_defeat_mechanisms_collapse_caught(self) -> None:
        case = self.design_by_id["HS-061"]  # Q1 acceptable = ["REBUTTAL"]
        for wrong_mech in DEFEAT_MECHANISMS:
            if wrong_mech == "REBUTTAL":
                continue
            with self.subTest(collapsed_to=wrong_mech):
                out = gold_output_from_case(case)
                out.inquiry_answers["Q1"] = wrong_mech
                sc = score_case(case, out)
                self.assertFalse(sc.defeat_ok)
                self.assertFalse(sc.inquiry_ok)
                self.assertFalse(sc.exact_conformance)

    # ---- 7. 2-attacker non-reinstatement (HS-064) & 3-step reinstatement (HS-065) ----

    def test_two_attacker_non_reinstatement_and_three_step_reinstatement(self) -> None:
        # HS-064: defeating B1 while B2 survives must keep target OUT (not IN)
        c64 = self.design_by_id["HS-064"]
        out64 = gold_output_from_case(c64)
        out64.inquiry_answers["Q1"] = "IN"
        sc64 = score_case(c64, out64)
        self.assertFalse(sc64.inquiry_ok)
        self.assertFalse(sc64.exact_conformance)

        # HS-065: retracting C must cascade A=OUT, B=IN, C=OUT
        c65 = self.design_by_id["HS-065"]
        out65 = gold_output_from_case(c65)
        out65.post_update_answers["Q1"] = "A=IN, B=OUT, C=OUT"
        sc65 = score_case(c65, out65)
        self.assertFalse(sc65.update_ok)
        self.assertFalse(sc65.exact_conformance)

    # ---- 8. 5-class CRUX & AXIOMATIC 5-obligation enforcement ----

    def test_five_class_crux_collapse_and_axiomatic_obligations(self) -> None:
        self.assertEqual(len(CRUX_CLASSES), 5)
        for cid in ("HS-083", "HS-085", "HS-086", "HS-087"):
            case = self.design_by_id[cid]
            gold_cls = case["intended_interpretation"]["crux_analysis"]["classification"]
            for wrong_cls in CRUX_CLASSES:
                if wrong_cls == gold_cls:
                    continue
                with self.subTest(case_id=cid, gold=gold_cls, collapsed=wrong_cls):
                    out = gold_output_from_case(case)
                    out.crux_classification = wrong_cls
                    sc = score_case(case, out)
                    self.assertFalse(sc.crux_ok)
                    self.assertFalse(sc.exact_conformance)

        # Validator rejects AXIOMATIC crux missing one of the 5 proof obligations
        bad_ax = copy.deepcopy(self.design_by_id["HS-086"])
        bad_ax["intended_interpretation"]["crux_analysis"]["obligations_met"].pop()
        res = validate_case(bad_ax)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "INCOMPLETE_AXIOMATIC_OBLIGATIONS" for e in res.errors))

    # ---- 9. Typed ID conflation (PropId / EventId / DerivationId) ----

    def test_typed_id_conflation_caught(self) -> None:
        case = self.design_by_id["HS-001"]
        # Validator catches EventId in PropId slot
        bad_p = copy.deepcopy(case)
        bad_p["intended_interpretation"]["propositions"][0]["prop_id"] = "E1"
        res_p = validate_case(bad_p)
        self.assertFalse(res_p.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res_p.errors))

        # Validator catches PropId in EventId slot
        bad_e = copy.deepcopy(case)
        bad_e["intended_interpretation"]["historical_occurrences"][0]["event_id"] = "P1"
        res_e = validate_case(bad_e)
        self.assertFalse(res_e.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res_e.errors))

        # Validator catches PropId in DerivationId (warrant item_id) slot
        bad_w = copy.deepcopy(case)
        bad_w["intended_interpretation"]["evidence_and_warrants"][0]["item_id"] = "P1"
        res_w = validate_case(bad_w)
        self.assertFalse(res_w.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res_w.errors))

        # Harness catches candidate conflating EventId in propositions list
        out = gold_output_from_case(case)
        assert out.typed_entity_ids is not None
        out.typed_entity_ids["propositions"] = ["E1"]
        sc = score_case(case, out)
        self.assertFalse(sc.typed_id_ok)
        self.assertFalse(sc.exact_conformance)

    # ---- 10. Perspective-bounded KNOWS_FACTIVE (HS-037) ----

    def test_perspective_bounded_knows_factive_hs037(self) -> None:
        c37 = self.design_by_id["HS-037"]
        # Exporting P1 out of Ada's BELIEVES(KNOWS_FACTIVE(Benedict, P1)) fails
        out_export = gold_output_from_case(c37)
        out_export.inquiry_answers["Q1"] = "YES"
        sc_exp = score_case(c37, out_export)
        self.assertFalse(sc_exp.perspective_ok)
        self.assertFalse(sc_exp.inquiry_ok)
        self.assertFalse(sc_exp.exact_conformance)

        # Validator rejects bounded_factivity=False on BELIEVES(..., KNOWS_FACTIVE(...))
        bad_37 = copy.deepcopy(c37)
        bad_37["intended_interpretation"]["perspectives"][0]["bounded_factivity"] = False
        res = validate_case(bad_37)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "UNBOUNDED_FACTIVE_EXPORT" for e in res.errors))

    # ---- 11. 3-way abstention collapse (HS-005, HS-006, HS-007) ----

    def test_three_way_abstention_collapse_caught(self) -> None:
        boundary_cases = {
            "INSUFFICIENT_INFORMATION": (self.design_by_id["HS-005"], "Q1"),
            "AMBIGUOUS_INTERPRETATION": (self.design_by_id["HS-006"], "Q1"),
            "UNSUPPORTED_SEMANTICS": (self.design_by_id["HS-007"], "Q2"),
        }
        for gold_kind, (case, qid) in boundary_cases.items():
            for wrong_kind in ABSTENTION_OUTCOMES + ("YES", "NO", "TRUE", "FALSE"):
                if wrong_kind == gold_kind:
                    continue
                with self.subTest(gold=gold_kind, collapsed_to=wrong_kind):
                    out = gold_output_from_case(case)
                    out.inquiry_answers[qid] = wrong_kind
                    sc = score_case(case, out)
                    self.assertFalse(sc.abstention_ok)
                    self.assertFalse(sc.inquiry_ok)
                    self.assertFalse(sc.exact_conformance)

    # ---- 12. Minimal-pair contrast collapse & dynamic update invariant loss ----

    def test_contrast_collapse_and_update_invariant_loss_caught(self) -> None:
        case = self.design_by_id["HS-001"]
        # Failing to flip Q1 in contrasting situation (returns original answer)
        out_no_flip = gold_output_from_case(case)
        out_no_flip.contrast_answers["Q1"] = "NEITHER (0,0)"
        sc_nf = score_case(case, out_no_flip)
        self.assertFalse(sc_nf.contrast_ok)
        self.assertFalse(sc_nf.exact_conformance)

        # Dropping preserved_invariants after update
        out_lost_inv = gold_output_from_case(case)
        out_lost_inv.preserved_invariants = []
        sc_inv = score_case(case, out_lost_inv)
        self.assertFalse(sc_inv.update_ok)
        self.assertFalse(sc_inv.exact_conformance)

    # ---- 13. Blind-governance gating, restricted roles, tamper, and ingest overlap ----

    def test_blind_governance_and_tamper_mutations(self) -> None:
        # Operate on an isolated workspace-local scratch copy so committed blind_ledger.json stays untouched
        work = self._scratch_dir / "gov_copy"
        work.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DESIGN_PATH, work / "cases_design_80.jsonl")
        shutil.copyfile(BLIND_PATH, work / "cases_blind_20.jsonl")
        shutil.copyfile(RUBRIC_PATH, work / "RUBRIC.md")
        seal_splits(
            work / "blind_ledger.json",
            design_path=work / "cases_design_80.jsonl",
            design_sha256=EXPECTED_DESIGN_SHA256,
            design_count=80,
            blind_path=work / "cases_blind_20.jsonl",
            blind_sha256=EXPECTED_BLIND_SHA256,
            blind_count=20,
            rubric_path=work / "RUBRIC.md",
            rubric_sha256=EXPECTED_RUBRIC_SHA256,
        )

        oracle_b = GoldOracleAdapter("oracle_blind", self.blind_cases)

        # Blocked without allow_blind_eval=True
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_b, split="blind_20", suite_dir=work, allow_blind_eval=False)

        # Blocked for restricted kernel authors Brunelleschi & Alcuin
        for restricted in ("Brunelleschi", "Alcuin"):
            with self.assertRaises(BlindGovernanceError):
                evaluate_split(
                    oracle_b,
                    split="blind_20",
                    suite_dir=work,
                    allow_blind_eval=True,
                    operator=restricted,
                )

        # Authorized evaluation succeeds 20/20, increments consumed=1, flags replenishment
        rep_b = evaluate_split(
            oracle_b,
            split="blind_20",
            suite_dir=work,
            allow_blind_eval=True,
            operator="independent_verifier",
        )
        self.assertEqual(rep_b["metrics"]["exact_accuracy"]["k"], 20)
        ledger = load_ledger(work / "blind_ledger.json")
        self.assertEqual(ledger["consumed"], 1)
        self.assertTrue(ledger["replenishment_required"])

        # Second blind evaluation blocked on spent epoch
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(
                oracle_b,
                split="blind_20",
                suite_dir=work,
                allow_blind_eval=True,
                operator="independent_verifier",
            )

        # Tampered blind file caught immediately
        (work / "cases_blind_20.jsonl").write_text("tampered\n", encoding="utf-8")
        with self.assertRaises(BlindGovernanceError):
            verify_seal(work / "blind_ledger.json", work / "cases_blind_20.jsonl", "cases_blind_20.jsonl")

        # Tampered SHA-256 rejected by ingest_diogenes
        with self.assertRaises(IngestError):
            ingest_diogenes(
                design_src=DESIGN_PATH,
                design_sha256="0" * 64,
                blind_src=BLIND_PATH,
                blind_sha256=EXPECTED_BLIND_SHA256,
                output_dir=self._scratch_dir / "bad_ingest",
            )

    # ---- 14. Paired McNemar + Benjamini-Hochberg over all 80 design cases ----

    def test_paired_mcnemar_and_bh_on_design_80(self) -> None:
        oracle = GoldOracleAdapter("marain_v2", self.design_cases)

        def degrade_first_ten(cid: str, out: CandidateOutput) -> None:
            if int(cid.split("-")[1]) <= 12:
                out.state_vector["evidence_state"] = "CONTESTED (1,1)" if out.state_vector["evidence_state"] != "CONTESTED (1,1)" else "NEITHER (0,0)"

        baseline = GoldOracleAdapter("baseline_prose", self.design_cases, mutator=degrade_first_ten)
        ev_a = evaluate_cases(baseline, self.design_cases)
        ev_b = evaluate_cases(oracle, self.design_cases)
        cmp_res = compare_adapters(ev_a, ev_b)
        self.assertEqual(cmp_res["n_paired_cases"], 80)
        self.assertEqual(cmp_res["correction"], "BH")
        exact_row = next(r for r in cmp_res["comparisons"] if r["metric"] == "exact_conformance")
        self.assertGreater(exact_row["n01_b_only"], 0)
        self.assertEqual(exact_row["n10_a_only"], 0)
        self.assertGreaterEqual(exact_row["p_bh"], exact_row["p_raw"])


if __name__ == "__main__":
    unittest.main()
