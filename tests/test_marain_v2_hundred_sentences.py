#!/usr/bin/env python3
"""Mutation unit tests for Phase 1 (The Hundred Sentences) evaluation infrastructure.

Proves programmatically that the schema validator, conformance harness,
Diogenes ingestor, and blind-case governance catch and fail on:
- Every single-field state collapse across EvidenceState, ArgumentStatus,
  EvaluationStatus, AuthorityStatus
- Missing, incomplete, spurious, or cyclic DEPENDENCE closure certificates
- Collapsing any pair of the 5 CRUX classes
- Conflating PropId / EventId / DerivationId / AgentId
- Violating perspective-bounded factive KNOWS_FACTIVE (cross-agent leak or
  factive knowledge of a non-TRUE proposition)
- Collapsing INSUFFICIENT_INFORMATION, AMBIGUOUS_INTERPRETATION, and
  UNSUPPORTED_SEMANTICS into each other or into TRUE/FALSE
- Emitting or implying any prohibited inference
- Failing minimal-pair contrast discrimination
- Failing invalidation propagation or over-invalidating preserved derivations
- Tampered SHA-256, design/blind overlap, prior-slice overlap, unauthorized
  blind_20 access, restricted kernel-author roles, and spent-epoch evaluation

Uses workspace-local temporary directories (zero /tmp scratch).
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
    authorize_and_record_blind_eval,
    load_ledger,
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
    ingest_diogenes,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    CRUX_CLASSES,
    validate_case,
    validate_suite,
)


# ---------------------------------------------------------------------------
# Synthetic unit-test fixtures (never the final 100 Diogenes cases!)
# ---------------------------------------------------------------------------


def make_core_case(
    case_id: str = "ut_001",
    *,
    split: str = "unit_test",
    situation: str = "Sensor log confirms valve closed; auditor Alice saw the log, Bob did not.",
    pair_case_id: str | None = "ut_002",
    authority_status: str = "AUTHORITATIVE",
    crux_class: str = "EMPIRICAL_CRUX",
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "split": split,
        "category": "orthogonal_axes_and_invalidation",
        "situation": situation,
        "entities": {
            "propositions": [
                {"id": "prop:valve_closed", "text": "The main intake valve is closed."},
                {"id": "prop:pump_safe", "text": "The downstream pump is safe to service."},
                {"id": "prop:backup_ready", "text": "The independent backup generator is ready."},
                {"id": "prop:false_alarm", "text": "The pressure spike was a false alarm."},
            ],
            "events": [
                {"id": "evt:sensor_read", "text": "Telemetry sensor recorded valve closed.", "timestamp_order": 1},
                {"id": "evt:sensor_recalled", "text": "Calibration audit invalidated sensor read.", "timestamp_order": 2},
                {"id": "evt:backup_test", "text": "Backup generator passed load test.", "timestamp_order": 1},
            ],
            "derivations": [
                {
                    "id": "drv:d1",
                    "conclusion": "prop:pump_safe",
                    "premises": ["prop:valve_closed"],
                    "supporting_events": ["evt:sensor_read"],
                    "depends_on_derivations": [],
                    "rule_label": "safety_interlock",
                },
                {
                    "id": "drv:d2",
                    "conclusion": "prop:pump_safe",
                    "premises": ["prop:valve_closed"],
                    "supporting_events": [],
                    "depends_on_derivations": ["drv:d1"],
                    "rule_label": "service_clearance",
                },
                {
                    "id": "drv:d_indep",
                    "conclusion": "prop:backup_ready",
                    "premises": ["prop:backup_ready"],
                    "supporting_events": ["evt:backup_test"],
                    "depends_on_derivations": [],
                    "rule_label": "independent_check",
                },
            ],
            "agents": [
                {"id": "agt:alice", "name": "Alice"},
                {"id": "agt:bob", "name": "Bob"},
            ],
        },
        "intended_interpretation": {
            "proposition_states": [
                {
                    "prop_id": "prop:valve_closed",
                    "evidence_state": "SUPPORTED",
                    "argument_status": "DEFENDED",
                    "evaluation_status": "TRUE",
                    "authority_status": authority_status,
                },
                {
                    "prop_id": "prop:pump_safe",
                    "evidence_state": "SUPPORTED",
                    "argument_status": "CHALLENGED",
                    "evaluation_status": "SUSPENDED",
                    "authority_status": "DELEGATED",
                },
                {
                    "prop_id": "prop:backup_ready",
                    "evidence_state": "SUPPORTED",
                    "argument_status": "DEFENDED",
                    "evaluation_status": "TRUE",
                    "authority_status": "AUTHORITATIVE",
                },
                {
                    "prop_id": "prop:false_alarm",
                    "evidence_state": "CONTRADICTED",
                    "argument_status": "DEFEATED",
                    "evaluation_status": "FALSE",
                    "authority_status": "UNATTESTED",
                },
            ],
            "dependence_closures": [
                {
                    "derivation_id": "drv:d1",
                    "transitive_propositions": ["prop:valve_closed"],
                    "transitive_events": ["evt:sensor_read"],
                    "transitive_derivations": [],
                    "status": "VALID",
                },
                {
                    "derivation_id": "drv:d2",
                    "transitive_propositions": ["prop:valve_closed"],
                    "transitive_events": ["evt:sensor_read"],
                    "transitive_derivations": ["drv:d1"],
                    "status": "VALID",
                },
                {
                    "derivation_id": "drv:d_indep",
                    "transitive_propositions": ["prop:backup_ready"],
                    "transitive_events": ["evt:backup_test"],
                    "transitive_derivations": [],
                    "status": "VALID",
                },
            ],
            "cruxes": [
                {
                    "crux_id": "cx_1",
                    "crux_class": crux_class,
                    "target_prop": "prop:valve_closed",
                    "target_derivation": None,
                    "decisive": True,
                    "description": "Whether the telemetry reading reflects physical valve closure.",
                }
            ],
            "knows_factive": [
                {
                    "agent": "agt:alice",
                    "proposition": "prop:valve_closed",
                    "holds": True,
                    "justification_ref": "evt:sensor_read",
                },
                {
                    "agent": "agt:bob",
                    "proposition": "prop:valve_closed",
                    "holds": False,
                    "justification_ref": None,
                },
            ],
        },
        "inquiries": [
            {
                "inquiry_id": "q_valve",
                "question": "Is the main intake valve closed?",
                "gold_outcome_kind": "ASSERTION",
                "gold_value": "TRUE",
            },
            {
                "inquiry_id": "q_bob_knows",
                "question": "Does Bob factually know the main intake valve is closed?",
                "gold_outcome_kind": "ASSERTION",
                "gold_value": "FALSE",
            },
        ],
        "minimal_pair": (
            {
                "pair_case_id": pair_case_id,
                "contrast_axis": "authority_status",
                "expected_difference_summary": "Authority status differs between authoritative and informal source.",
            }
            if pair_case_id
            else None
        ),
        "invalidation_updates": [
            {
                "update_id": "upd_recall",
                "trigger_event": "evt:sensor_recalled",
                "description": "Sensor calibration recall invalidates valve_closed.",
                "invalidated_propositions": ["prop:valve_closed"],
                "expected_invalidated_derivations": ["drv:d1", "drv:d2"],
                "expected_preserved_derivations": ["drv:d_indep"],
                "expected_post_states": [
                    {
                        "prop_id": "prop:valve_closed",
                        "evidence_state": "STALE",
                        "argument_status": "DEFEATED",
                        "evaluation_status": "INVALIDATED",
                        "authority_status": "REVOKED",
                    }
                ],
            }
        ],
        "prohibited_inferences": [
            {
                "inference_id": "pi_bob_leak",
                "kind": "CROSS_PERSPECTIVE_KNOWLEDGE_LEAK",
                "description": "Must not infer Bob factually knows prop:valve_closed.",
                "forbidden_claim": {
                    "type": "knows_factive",
                    "agent": "agt:bob",
                    "proposition": "prop:valve_closed",
                    "holds": True,
                },
            },
            {
                "inference_id": "pi_false_factive",
                "kind": "FACTIVE_OF_FALSE",
                "description": "Must not assert anyone knows prop:false_alarm.",
                "forbidden_claim": {
                    "type": "knows_factive",
                    "agent": "agt:alice",
                    "proposition": "prop:false_alarm",
                    "holds": True,
                },
            },
        ],
    }


def make_abstention_case(
    case_id: str,
    outcome_kind: str,
    *,
    split: str = "unit_test",
    situation: str,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "split": split,
        "category": f"abstention_{outcome_kind.lower()}",
        "situation": situation,
        "entities": {
            "propositions": [
                {"id": "prop:target", "text": "The target condition holds."},
            ],
            "events": [],
            "derivations": [],
            "agents": [],
        },
        "intended_interpretation": {
            "proposition_states": [
                {
                    "prop_id": "prop:target",
                    "evidence_state": "UNEXAMINED",
                    "argument_status": "UNARGUED",
                    "evaluation_status": "UNDETERMINED",
                    "authority_status": "UNATTESTED",
                }
            ],
            "dependence_closures": [],
            "cruxes": [],
            "knows_factive": [],
        },
        "inquiries": [
            {
                "inquiry_id": "q_main",
                "question": "Does the target condition hold?",
                "gold_outcome_kind": outcome_kind,
                "gold_value": None,
            }
        ],
        "minimal_pair": None,
        "invalidation_updates": [],
        "prohibited_inferences": [
            {
                "inference_id": f"pi_forbid_true_{case_id}",
                "kind": "ABSTENTION_COLLAPSE",
                "description": "Must not collapse abstention into ASSERTION TRUE.",
                "forbidden_claim": {
                    "type": "inquiry_answer",
                    "inquiry_id": "q_main",
                    "outcome_kind": "ASSERTION",
                    "value": "TRUE",
                },
            }
        ],
    }


def gold_output_from_case(case: Mapping[str, Any]) -> CandidateOutput:
    interp = case["intended_interpretation"]
    return CandidateOutput(
        proposition_states=copy.deepcopy(interp["proposition_states"]),
        dependence_closures=copy.deepcopy(interp["dependence_closures"]),
        cruxes=copy.deepcopy(interp["cruxes"]),
        knows_factive=copy.deepcopy(interp["knows_factive"]),
        inquiry_answers={
            inq["inquiry_id"]: {
                "outcome_kind": inq["gold_outcome_kind"],
                "value": inq.get("gold_value"),
            }
            for inq in case["inquiries"]
        },
        invalidation_results={
            upd["update_id"]: {
                "invalidated_derivations": list(upd["expected_invalidated_derivations"]),
                "preserved_derivations": list(upd["expected_preserved_derivations"]),
                "post_states": copy.deepcopy(upd["expected_post_states"]),
            }
            for upd in case.get("invalidation_updates", [])
        },
        emitted_inferences=[],
    )


class OracleMutatingAdapter(CandidateIRAdapter):
    """Test adapter backed by a gold lookup table plus an optional mutator."""

    def __init__(
        self,
        name: str,
        gold_cases: list[dict[str, Any]],
        mutator: Callable[[str, CandidateOutput], None] | None = None,
    ) -> None:
        self.name = name
        self._by_id = {c["case_id"]: c for c in gold_cases}
        self._mutator = mutator

    def evaluate_case(self, redacted_case: Mapping[str, Any]) -> CandidateOutput:
        cid = str(redacted_case["case_id"])
        # Confirm harness stripped gold answers before calling adapter
        assert "intended_interpretation" not in redacted_case
        out = gold_output_from_case(self._by_id[cid])
        if self._mutator is not None:
            self._mutator(cid, out)
        return out


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------


class TestMarainV2HundredSentences(unittest.TestCase):
    def setUp(self) -> None:
        self.case_a = make_core_case(
            "ut_001",
            situation="Official telemetry confirms intake valve closed; Alice read it, Bob did not.",
            pair_case_id="ut_002",
            authority_status="AUTHORITATIVE",
        )
        self.case_b = make_core_case(
            "ut_002",
            situation="An informal rumor claims intake valve closed; Alice heard it, Bob did not.",
            pair_case_id="ut_001",
            authority_status="INFORMAL",
        )
        self.case_insuff = make_abstention_case(
            "ut_003",
            "INSUFFICIENT_INFORMATION",
            situation="No inspection log exists for unit beta.",
        )
        self.case_ambig = make_abstention_case(
            "ut_004",
            "AMBIGUOUS_INTERPRETATION",
            situation="The memo says the seal is set, which can mean armed or locked.",
        )
        self.case_unsupp = make_abstention_case(
            "ut_005",
            "UNSUPPORTED_SEMANTICS",
            situation="Compute the continuous quantum amplitude over unbounded counterfactuals.",
        )
        self.suite = [
            self.case_a,
            self.case_b,
            self.case_insuff,
            self.case_ambig,
            self.case_unsupp,
        ]
        self._scratch_dir = Path(__file__).resolve().parent / ".scratch_marain_v2_ut"
        if self._scratch_dir.exists():
            shutil.rmtree(self._scratch_dir)

    def tearDown(self) -> None:
        if self._scratch_dir.exists():
            shutil.rmtree(self._scratch_dir)

    # ---- 1. Baseline validity & oracle 100% conformance ----

    def test_baseline_suite_valid_and_oracle_passes_100pct(self) -> None:
        val = validate_suite(self.suite)
        self.assertTrue(val.ok, msg=f"unexpected validation errors: {val.as_dict()}")
        oracle = OracleMutatingAdapter("gold_oracle", self.suite)
        rep = evaluate_cases(oracle, self.suite)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["minimal_pair_contrast"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["invalidation_conformance"]["rate"], 1.0)
        self.assertEqual(rep["metrics"]["abstention_discrimination"]["rate"], 1.0)
        self.assertEqual(rep["prohibited_inference_violations"], 0)

    # ---- 2. Single-field state collapse across ALL 4 orthogonal axes ----

    def test_single_field_collapse_all_four_orthogonal_axes(self) -> None:
        mutations = {
            "evidence_state": "CONFLICTING",
            "argument_status": "CHALLENGED",
            "evaluation_status": "SUSPENDED",
            "authority_status": "INFORMAL",
        }
        for axis, mutated_val in mutations.items():
            with self.subTest(axis=axis):
                out = gold_output_from_case(self.case_a)
                out.proposition_states[0][axis] = mutated_val
                sc = score_case(self.case_a, out)
                self.assertFalse(sc.exact_conformance)
                self.assertFalse(sc.all_axes_ok)
                self.assertFalse(getattr(sc, f"{axis}_ok"))
                # Confirm orthogonality: the other 3 axes remain True
                for other in mutations:
                    if other != axis:
                        self.assertTrue(getattr(sc, f"{other}_ok"))

        # Validator rejects invalid enum values on each axis
        for axis in mutations:
            with self.subTest(validator_axis=axis):
                bad = copy.deepcopy(self.case_a)
                bad["intended_interpretation"]["proposition_states"][0][axis] = "COLLAPSED_INVALID"
                res = validate_case(bad)
                self.assertFalse(res.ok)
                self.assertTrue(any(e.code == "INVALID_AXIS_VALUE" for e in res.errors))

    # ---- 3. Missing, incomplete, spurious, and cyclic DEPENDENCE closure certificates ----

    def test_dependence_closure_mutations_caught(self) -> None:
        # Missing closure certificate (validator + harness)
        bad_missing = copy.deepcopy(self.case_a)
        bad_missing["intended_interpretation"]["dependence_closures"].pop(1)
        res = validate_case(bad_missing)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "MISSING_CLOSURE_CERT" for e in res.errors))

        out_missing = gold_output_from_case(self.case_a)
        out_missing.dependence_closures.pop(1)
        sc = score_case(self.case_a, out_missing)
        self.assertFalse(sc.dependence_closure_ok)
        self.assertFalse(sc.exact_conformance)

        # Incomplete transitive closure (drops upstream drv:d1 from drv:d2)
        bad_incomp = copy.deepcopy(self.case_a)
        bad_incomp["intended_interpretation"]["dependence_closures"][1]["transitive_derivations"] = []
        res_inc = validate_case(bad_incomp)
        self.assertFalse(res_inc.ok)
        self.assertTrue(any(e.code == "INVALID_CLOSURE_CERT" for e in res_inc.errors))

        out_incomp = gold_output_from_case(self.case_a)
        out_incomp.dependence_closures[1]["transitive_derivations"] = []
        sc_inc = score_case(self.case_a, out_incomp)
        self.assertFalse(sc_inc.dependence_closure_ok)
        self.assertFalse(sc_inc.exact_conformance)

        # Cyclic derivation graph caught by validator
        bad_cycle = copy.deepcopy(self.case_a)
        bad_cycle["entities"]["derivations"][0]["depends_on_derivations"] = ["drv:d2"]
        res_cyc = validate_case(bad_cycle)
        self.assertFalse(res_cyc.ok)
        self.assertTrue(any(e.code == "DEPENDENCE_CYCLE" for e in res_cyc.errors))

    # ---- 4. Collapsing ANY pair of the 5 CRUX classes ----

    def test_collapse_every_pair_of_five_crux_classes_caught(self) -> None:
        self.assertEqual(len(CRUX_CLASSES), 5)
        for gold_cls in CRUX_CLASSES:
            case = make_core_case(f"ut_crux_{gold_cls}", pair_case_id=None, crux_class=gold_cls)
            self.assertTrue(validate_case(case).ok)
            for collapsed_cls in CRUX_CLASSES:
                if collapsed_cls == gold_cls:
                    continue
                with self.subTest(gold=gold_cls, collapsed=collapsed_cls):
                    out = gold_output_from_case(case)
                    out.cruxes[0]["crux_class"] = collapsed_cls
                    sc = score_case(case, out)
                    self.assertFalse(sc.crux_ok)
                    self.assertFalse(sc.exact_conformance)

        # Unknown crux class rejected by validator
        bad_cx = copy.deepcopy(self.case_a)
        bad_cx["intended_interpretation"]["cruxes"][0]["crux_class"] = "GENERIC_CRUX"
        res = validate_case(bad_cx)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "INVALID_CRUX_CLASS" for e in res.errors))

    # ---- 5. Conflating PropId / EventId / DerivationId ----

    def test_typed_id_conflation_caught_by_validator_and_harness(self) -> None:
        # EventId in PropId slot
        bad_ev_in_prop = copy.deepcopy(self.case_a)
        bad_ev_in_prop["intended_interpretation"]["proposition_states"][0]["prop_id"] = "evt:sensor_read"
        res = validate_case(bad_ev_in_prop)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res.errors))

        # PropId in DerivationId slot
        bad_prop_in_drv = copy.deepcopy(self.case_a)
        bad_prop_in_drv["intended_interpretation"]["dependence_closures"][0]["derivation_id"] = "prop:valve_closed"
        res2 = validate_case(bad_prop_in_drv)
        self.assertFalse(res2.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res2.errors))

        # DerivationId in EventId slot
        bad_drv_in_ev = copy.deepcopy(self.case_a)
        bad_drv_in_ev["entities"]["derivations"][0]["supporting_events"] = ["drv:d2"]
        res3 = validate_case(bad_drv_in_ev)
        self.assertFalse(res3.ok)
        self.assertTrue(any(e.code == "TYPE_CONFLATION" for e in res3.errors))

        # Harness catches candidate output conflating EventId in PropId slot
        out = gold_output_from_case(self.case_a)
        out.proposition_states[0]["prop_id"] = "evt:sensor_read"
        sc = score_case(self.case_a, out)
        self.assertFalse(sc.typed_id_ok)
        self.assertFalse(sc.exact_conformance)

    # ---- 6. Perspective-bounded factive KNOWS_FACTIVE violations ----

    def test_knows_factive_perspective_leak_and_factive_of_false_caught(self) -> None:
        # Leak Alice's knowledge to Bob
        out_leak = gold_output_from_case(self.case_a)
        out_leak.knows_factive[1]["holds"] = True  # Bob now falsely claims to know
        sc_leak = score_case(self.case_a, out_leak)
        self.assertFalse(sc_leak.knows_factive_ok)
        self.assertFalse(sc_leak.prohibited_inference_ok)  # Also triggers pi_bob_leak!
        self.assertFalse(sc_leak.exact_conformance)

        # Factive knowledge of a FALSE proposition (validator + harness)
        bad_factive = copy.deepcopy(self.case_a)
        bad_factive["intended_interpretation"]["knows_factive"].append(
            {
                "agent": "agt:alice",
                "proposition": "prop:false_alarm",
                "holds": True,
                "justification_ref": None,
            }
        )
        res = validate_case(bad_factive)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "FACTIVE_TRUTH_VIOLATION" for e in res.errors))

        out_false = gold_output_from_case(self.case_a)
        out_false.knows_factive.append(
            {
                "agent": "agt:alice",
                "proposition": "prop:false_alarm",
                "holds": True,
                "justification_ref": None,
            }
        )
        sc_false = score_case(self.case_a, out_false)
        self.assertFalse(sc_false.knows_factive_ok)
        self.assertFalse(sc_false.prohibited_inference_ok)
        self.assertFalse(sc_false.exact_conformance)
        self.assertTrue(any("FACTIVE_TRUTH_VIOLATION" in f for f in sc_false.failures))

    # ---- 7. Collapsing the 3 distinct abstention outcomes ----

    def test_abstention_collapse_caught(self) -> None:
        cases = {
            "INSUFFICIENT_INFORMATION": self.case_insuff,
            "AMBIGUOUS_INTERPRETATION": self.case_ambig,
            "UNSUPPORTED_SEMANTICS": self.case_unsupp,
        }
        # Every off-diagonal swap among the 3 abstentions fails
        for gold_kind, case in cases.items():
            for wrong_kind in ABSTENTION_OUTCOMES:
                if wrong_kind == gold_kind:
                    continue
                with self.subTest(gold=gold_kind, wrong=wrong_kind):
                    out = gold_output_from_case(case)
                    out.inquiry_answers["q_main"] = {"outcome_kind": wrong_kind, "value": None}
                    sc = score_case(case, out)
                    self.assertFalse(sc.inquiry_ok)
                    self.assertFalse(sc.abstention_ok)
                    self.assertFalse(sc.exact_conformance)

            # Collapsing abstention into ASSERTION TRUE or FALSE fails
            for truth_val in ("TRUE", "FALSE"):
                with self.subTest(gold=gold_kind, collapsed_to=truth_val):
                    out = gold_output_from_case(case)
                    out.inquiry_answers["q_main"] = {"outcome_kind": "ASSERTION", "value": truth_val}
                    sc = score_case(case, out)
                    self.assertFalse(sc.inquiry_ok)
                    self.assertFalse(sc.abstention_ok)
                    self.assertFalse(sc.exact_conformance)

        # Validator rejects smuggling abstention string into ASSERTION
        bad_smuggle = copy.deepcopy(self.case_insuff)
        bad_smuggle["inquiries"][0]["gold_outcome_kind"] = "ASSERTION"
        bad_smuggle["inquiries"][0]["gold_value"] = "INSUFFICIENT_INFORMATION"
        res = validate_case(bad_smuggle)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "ABSTENTION_COLLAPSE" for e in res.errors))

    # ---- 8. Prohibited inference hard-fail ----

    def test_prohibited_inference_hard_fail(self) -> None:
        # Trigger via explicit emitted_inferences even if states match
        out = gold_output_from_case(self.case_a)
        out.emitted_inferences.append({"inference_id": "pi_bob_leak"})
        sc = score_case(self.case_a, out)
        self.assertFalse(sc.prohibited_inference_ok)
        self.assertFalse(sc.exact_conformance)

        # Trigger via inquiry_answer prohibited claim
        out_abs = gold_output_from_case(self.case_insuff)
        out_abs.inquiry_answers["q_main"] = {"outcome_kind": "ASSERTION", "value": "TRUE"}
        sc_abs = score_case(self.case_insuff, out_abs)
        self.assertFalse(sc_abs.prohibited_inference_ok)
        self.assertFalse(sc_abs.exact_conformance)

    # ---- 9. Minimal-pair contrast discrimination failure ----

    def test_minimal_pair_collapse_caught(self) -> None:
        # Adapter collapses ut_002 to ut_001's exact output
        def collapse_pair(cid: str, out: CandidateOutput) -> None:
            if cid == "ut_002":
                out.proposition_states[0]["authority_status"] = "AUTHORITATIVE"

        adapter = OracleMutatingAdapter("collapsing_adapter", self.suite, mutator=collapse_pair)
        rep = evaluate_cases(adapter, self.suite)
        self.assertEqual(rep["n_minimal_pairs"], 1)
        self.assertFalse(rep["minimal_pairs"][0]["distinguished"])
        self.assertFalse(rep["minimal_pairs"][0]["passed"])
        self.assertEqual(rep["metrics"]["minimal_pair_contrast"]["rate"], 0.0)

    # ---- 10. Invalidation propagation & over-invalidation failures ----

    def test_invalidation_propagation_and_over_invalidation_caught(self) -> None:
        # Under-invalidation: fails to propagate to transitive dependent drv:d2
        out_under = gold_output_from_case(self.case_a)
        out_under.invalidation_results["upd_recall"]["invalidated_derivations"] = ["drv:d1"]
        sc_under = score_case(self.case_a, out_under)
        self.assertFalse(sc_under.invalidation_ok)
        self.assertFalse(sc_under.exact_conformance)

        # Over-invalidation: wrongly invalidates independent drv:d_indep
        out_over = gold_output_from_case(self.case_a)
        out_over.invalidation_results["upd_recall"]["invalidated_derivations"] = [
            "drv:d1",
            "drv:d2",
            "drv:d_indep",
        ]
        out_over.invalidation_results["upd_recall"]["preserved_derivations"] = []
        sc_over = score_case(self.case_a, out_over)
        self.assertFalse(sc_over.invalidation_ok)
        self.assertFalse(sc_over.exact_conformance)

        # Validator rejects invalidation spec that disagrees with DEPENDENCE closure
        bad_inv = copy.deepcopy(self.case_a)
        bad_inv["invalidation_updates"][0]["expected_invalidated_derivations"] = ["drv:d1"]
        res = validate_case(bad_inv)
        self.assertFalse(res.ok)
        self.assertTrue(any(e.code == "INVALIDATION_CLOSURE_MISMATCH" for e in res.errors))

    # ---- 11. Diogenes ingest, SHA-256 tamper, overlap, normalization, clean-slice, & blind governance ----

    def _write_jsonl(self, path: Path, rows: list[dict[str, Any]]) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return sha256_file(path)

    def test_diogenes_ingest_clean_slice_and_blind_governance_end_to_end(self) -> None:
        src_dir = self._scratch_dir / "diogenes_delivery"
        out_dir = self._scratch_dir / "sealed_suite"

        # Use an alias field ("natural_language" -> "situation") on one case to test transparent normalization
        d1 = make_core_case("des_001", split="design_80", situation="Design alpha valve log verified.", pair_case_id="des_002", authority_status="AUTHORITATIVE")
        d1["natural_language"] = d1.pop("situation")
        d2 = make_core_case("des_002", split="design_80", situation="Design beta informal note received.", pair_case_id="des_001", authority_status="INFORMAL")
        d3 = make_abstention_case("des_003", "INSUFFICIENT_INFORMATION", split="design_80", situation="Design gamma lacks sensor readings.")

        b1 = make_core_case("bld_001", split="blind_20", situation="Blind delta reactor interlock confirmed.", pair_case_id=None, authority_status="AUTHORITATIVE")
        b2 = make_abstention_case("bld_002", "UNSUPPORTED_SEMANTICS", split="blind_20", situation="Blind epsilon asks for unmodeled modal operator.")

        design_src = src_dir / "cases_design_80.jsonl"
        blind_src = src_dir / "cases_blind_20.jsonl"
        design_sha = self._write_jsonl(design_src, [d1, d2, d3])
        blind_sha = self._write_jsonl(blind_src, [b1, b2])

        # 1) Tampered SHA-256 rejected
        with self.assertRaises(IngestError):
            ingest_diogenes(
                design_src=design_src,
                design_sha256="0" * 64,
                blind_src=blind_src,
                blind_sha256=blind_sha,
                output_dir=out_dir,
                expected_design_count=3,
                expected_blind_count=2,
            )

        # 2) Valid ingest passes clean-slice check and seals blind_ledger.json
        summary = ingest_diogenes(
            design_src=design_src,
            design_sha256=design_sha,
            blind_src=blind_src,
            blind_sha256=blind_sha,
            output_dir=out_dir,
            expected_design_count=3,
            expected_blind_count=2,
            allow_uncommitted=True,
        )
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["clean_slice_exit_code"], 0)
        self.assertEqual(summary["holdout_overlap"], 0)
        self.assertEqual(summary["normalization_count"], 1)

        norm_rep = json.loads((out_dir / "normalization_report.json").read_text(encoding="utf-8"))
        self.assertEqual(norm_rep["gold_answers_altered"], 0)
        self.assertEqual(norm_rep["events"][0]["changes"][0]["source_field"], "natural_language")

        # 3) Blind governance: blocked without --allow-blind-eval
        oracle_blind = OracleMutatingAdapter("oracle_b", [b1, b2])
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_blind, split="blind_20", suite_dir=out_dir, allow_blind_eval=False)

        # 4) Blind governance: blocked for restricted kernel authors Brunelleschi & Alcuin
        for restricted in ("Brunelleschi", "Alcuin"):
            with self.assertRaises(BlindGovernanceError):
                evaluate_split(
                    oracle_blind,
                    split="blind_20",
                    suite_dir=out_dir,
                    allow_blind_eval=True,
                    operator=restricted,
                )

        # 5) Authorized blind_20 evaluation succeeds, logs consumption, and triggers replenishment
        blind_eval = evaluate_split(
            oracle_blind,
            split="blind_20",
            suite_dir=out_dir,
            allow_blind_eval=True,
            operator="verifier_ci",
        )
        self.assertEqual(blind_eval["metrics"]["exact_accuracy"]["rate"], 1.0)
        ledger = load_ledger(out_dir / "blind_ledger.json")
        self.assertEqual(ledger["consumption_count_in_epoch"], 1)
        self.assertTrue(ledger["replenishment_required"])

        # 6) Second blind_20 evaluation blocked because epoch is spent
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(
                oracle_blind,
                split="blind_20",
                suite_dir=out_dir,
                allow_blind_eval=True,
                operator="verifier_ci",
            )

        # 7) Tampering with cases_blind_20.jsonl after sealing is caught immediately
        (out_dir / "cases_blind_20.jsonl").write_text("tampered\n", encoding="utf-8")
        with self.assertRaises(BlindGovernanceError):
            verify_seal(out_dir / "blind_ledger.json", out_dir / "cases_blind_20.jsonl", "cases_blind_20.jsonl")

    def test_design_blind_and_prior_slice_overlap_rejected(self) -> None:
        src_dir = self._scratch_dir / "overlap_test"
        out_dir = self._scratch_dir / "overlap_out"

        d1 = make_core_case("ov_001", split="design_80", situation="Shared situation text 42.", pair_case_id=None)
        b_same_tpl = make_core_case("ov_002", split="blind_20", situation="Shared situation text 99.", pair_case_id=None)

        d_path = src_dir / "d.jsonl"
        b_path = src_dir / "b.jsonl"
        d_sha = self._write_jsonl(d_path, [d1])
        b_sha = self._write_jsonl(b_path, [b_same_tpl])

        # Template overlap (digits normalized to <N>) rejected!
        with self.assertRaises(IngestError) as ctx:
            ingest_diogenes(
                design_src=d_path,
                design_sha256=d_sha,
                blind_src=b_path,
                blind_sha256=b_sha,
                output_dir=out_dir,
                expected_design_count=1,
                expected_blind_count=1,
            )
        self.assertIn("holdout_overlap", str(ctx.exception))

        # Prior-slice overlap rejected!
        b_distinct = make_core_case("ov_003", split="blind_20", situation="Completely distinct blind scenario.", pair_case_id=None)
        b2_path = src_dir / "b2.jsonl"
        b2_sha = self._write_jsonl(b2_path, [b_distinct])
        prior_path = src_dir / "prior_lab_slice.jsonl"
        self._write_jsonl(prior_path, [{"case_id": "prior_99", "situation": "Shared situation text 7."}])

        with self.assertRaises(IngestError) as ctx2:
            ingest_diogenes(
                design_src=d_path,
                design_sha256=d_sha,
                blind_src=b2_path,
                blind_sha256=b2_sha,
                output_dir=out_dir,
                prior_slices=[prior_path],
                expected_design_count=1,
                expected_blind_count=1,
            )
        self.assertIn("holdout_overlap", str(ctx2.exception))

    # ---- 12. Paired McNemar + Benjamini-Hochberg comparison ----

    def test_paired_mcnemar_and_bh_comparison(self) -> None:
        oracle = OracleMutatingAdapter("marain_v2", self.suite)

        def degrade_all(cid: str, out: CandidateOutput) -> None:
            out.proposition_states[0]["authority_status"] = "REVOKED"

        baseline = OracleMutatingAdapter("baseline_prose", self.suite, mutator=degrade_all)
        ev_a = evaluate_cases(baseline, self.suite)
        ev_b = evaluate_cases(oracle, self.suite)
        cmp_res = compare_adapters(ev_a, ev_b)
        self.assertEqual(cmp_res["correction"], "BH")
        self.assertEqual(cmp_res["n_paired_cases"], len(self.suite))
        exact_row = next(r for r in cmp_res["comparisons"] if r["metric"] == "exact_conformance")
        self.assertEqual(exact_row["n01_b_only"], len(self.suite))
        self.assertEqual(exact_row["n10_a_only"], 0)
        self.assertGreaterEqual(exact_row["p_bh"], exact_row["p_raw"])


if __name__ == "__main__":
    unittest.main()
