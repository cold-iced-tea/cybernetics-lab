#!/usr/bin/env python3
"""Full 80/80 conformance, structural-witness, and Stage 4 Astra regression tests for `hundred-sentences/1`.

Covers all Astra Stage 4 Sections 2.2, 2.3, 2.4, 2.5, and 2.7 requirements:
- Two certification levels: `answer_conformance` vs `semantic_conformance`
  (answer-lookup-only candidate gets 80/80 answer, 0/80 / UNCERTIFIED semantic)
- Typed prohibited-inference predicates (HS-037 paraphrase fail, HS-086
  uncertified AXIOMATIC fail, P2-vs-P1 non-false-flag, omitted conclusions ->
  UNEVALUABLE, v1.1 typed_predicate compatibility)
- Three-call isolated adapter protocol (`evaluate(base)`, `evaluate(contrast)`,
  `apply_update(base_state, update)`) with opaque randomized call tokens, zero
  metadata leakage, and typed before/after invariant verification
- 5 independent single-component mutation tests on candidate AXIOMATIC proof
  obligations
- Blind governance duplicate-digest rejection, pre-merge v1.1 erratum vs
  post-consumption replenishment, dual-seal + RUBRIC.md upfront verification on
  every path, reviewer-only blind details, violation-instance vs violating-case
  counting, prereg/harness 3-vs-3 reconciliation + duplicate/incomplete paired
  set rejection, and normalized textual overlap labeling.

Uses workspace-local temporary directories only (zero /tmp scratch, zero
checked-in file mutation).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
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
    SituationEvaluation,
    UpdateEvaluation,
    build_base_situation_input,
    build_contrast_situation_input,
    build_update_input,
    compare_adapters,
    evaluate_cases,
    evaluate_split,
    format_blind_summary,
    score_case,
)
from benchmarks.marain_v2_hundred_sentences.ingest_diogenes import (
    IngestError,
    check_split_and_prior_overlap,
    ingest_diogenes,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    ABSTENTION_OUTCOMES,
    AXIOMATIC_OBLIGATIONS,
    CRUX_CLASSES,
    DEFEAT_MECHANISMS,
    get_crux_classification,
    load_jsonl,
    validate_case,
    validate_suite,
)

SUITE_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "marain_v2_hundred_sentences"
DESIGN_PATH = SUITE_DIR / "cases_design_80.jsonl"
BLIND_PATH = SUITE_DIR / "cases_blind_20.jsonl"
RUBRIC_PATH = SUITE_DIR / "RUBRIC.md"
ERRATA_PATH = SUITE_DIR / "ERRATA_v1_1.md"
LEDGER_PATH = SUITE_DIR / "blind_ledger.json"
PREREG_PATH = SUITE_DIR / "prereg.json"
NORM_REPORT_PATH = SUITE_DIR / "normalization_report.json"

EXPECTED_DESIGN_SHA256 = "449b99299de56d00371cb8810a6ff3a08cdfc9894c08027a177ac4e820c3912b"
EXPECTED_BLIND_SHA256 = "1a6bcc69222f2ae3841fe7785abfff8c95911f4958e08f2b322b9f9a96832631"
EXPECTED_RUBRIC_SHA256 = "f535e65182eadb61d29116233a9e2a772afb9eca1f512a7807d3db7639cfb352"
EXPECTED_ERRATA_SHA256 = "e69f4c2b969656edc9c7a05c5472c59fe63380364cca9c02ef0a305e26db6c01"

EXPECTED_V1_0_DESIGN_SHA256 = "6324ead7be3ad13d1af0d502ff10c58bca55f56255f5954063ffc9753b38e9f3"
EXPECTED_V1_0_BLIND_SHA256 = "14b68495e85e38a036449d2fc6b80cb967dd9d7e86308ad072218d918d1ecf4b"
EXPECTED_V1_0_RUBRIC_SHA256 = "00ffc4824775388ff1ea0bfa3e3d6aef5ac9c84969315322557ef613b11d1665"

_EVIDENCE_POLES: dict[str, tuple[int, int]] = {
    "NEITHER (0,0)": (0, 0),
    "SUPPORTED_ONLY (1,0)": (1, 0),
    "REFUTED_ONLY (0,1)": (0, 1),
    "CONTESTED (1,1)": (1, 1),
}


def build_valid_crux_certificate(case: Mapping[str, Any]) -> dict[str, Any] | None:
    ca = case["intended_interpretation"].get("crux_analysis")
    if ca is None:
        return None
    cls = get_crux_classification(ca)
    if cls == "AXIOMATIC":
        ax_sub = ca.get("minimal_conflicting_subset")
        if not ax_sub and isinstance(ca.get("predicates"), Mapping):
            ax_cert = ca["predicates"].get("axiomatic_certificate")
            if isinstance(ax_cert, Mapping):
                ax_sub = ax_cert.get("inclusion_minimal_conflicting_subset")
        return {
            "classification": "AXIOMATIC",
            "precedence_classification": "AXIOMATIC",
            "declared_empirical_universe": {
                "harm_score": [0, 1, 2],
                "consent": [True, False],
            },
            "admissibility_constraints": [
                "consent == True",
                "harm_score in {0, 1, 2}",
            ],
            "complete_evaluation": {
                "exhaustive": True,
                "admissible_states_evaluated": 3,
                "reconciling_states_found": 0,
            },
            "commitment_change_witness": {
                "from_commitment": "C1",
                "to_commitment": "C1'",
                "reconciled_outcome": "PUBLISH",
                "substantive_reconciliation": True,
                "mutual_abstention": False,
            },
            "minimal_conflicting_commitment_subset": {
                "commitments": list(ax_sub or ["C1", "C2"]),
                "inclusion_minimal": True,
            },
            "obligations_met": sorted(AXIOMATIC_OBLIGATIONS),
        }
    if cls in ("RECONCILING", "DECISIVE"):
        return {
            "classification": cls,
            "precedence_classification": cls,
            "variable": ca.get("variable", "x"),
            "domain": ca.get("admissible_domain") or ca.get("domain", "[0, 15]"),
            "reconciling_witness": ca.get("reconciling_examples") or [1],
            "reconciling_examples": ca.get("reconciling_examples") or [1],
        }
    if cls == "SENSITIVE":
        return {
            "classification": "SENSITIVE",
            "precedence_classification": "SENSITIVE",
            "variable": ca.get("variable", "T"),
            "domain": ca.get("admissible_domain") or ca.get("domain", "[0, 1]"),
            "mutual_abstention_accepted": False,
        }
    if cls in ("NO_EMPIRICAL_RECONCILIATION_FOUND", "UNRESOLVED"):
        return {
            "classification": cls,
            "precedence_classification": cls,
            "missing_variables": list(ca.get("missing_variables", ["unobserved_var"])),
            "incomplete_search_reason": "Required empirical variable is absent from model.",
        }
    return {"classification": cls}


def build_valid_structural_witnesses(case: Mapping[str, Any]) -> dict[str, Any]:
    interp = case["intended_interpretation"]
    sv = interp["state_vector"]
    ea = sv.get("evidence_assessment")
    if isinstance(ea, Mapping):
        belnap_witness: dict[str, Any] = {
            "support_P": ea["support_P"],
            "support_not_P": ea["support_not_P"],
            "completed_belnap": ea["completed_belnap"],
        }
    else:
        s_pole, r_pole = _EVIDENCE_POLES[sv["evidence_state"]]
        belnap_witness = {"support_pole": s_pole, "refutation_pole": r_pole}

    auth = interp.get("authority_context") or {}
    aa = sv.get("authority_assessment")
    if isinstance(aa, Mapping) and aa.get("status") == "Evaluated":
        auth_witness = dict(aa)
    else:
        auth_witness = {
            "status": "Evaluated" if auth.get("authority_status") != "NOT_APPLICABLE" else "NotApplicable",
            "decision": auth.get("authority_status", "NOT_APPLICABLE"),
            "authority_status": auth.get("authority_status", "NOT_APPLICABLE"),
            "principal": auth.get("principal", "evaluator"),
            "scope": auth.get("scope", "general"),
            "action_or_claim": auth.get("action_or_claim", "evaluate"),
        }

    props = interp.get("propositions") or []
    primary_prop = props[0]["prop_id"] if props else "P1"

    return {
        "occurrence_identity_mappings": {
            ev["event_id"]: {"prop_id": ev.get("prop_id"), "actor": ev.get("actor")}
            for ev in interp.get("historical_occurrences", [])
        },
        "scoped_support_dependencies": [
            {
                "item_id": w["item_id"],
                "target": w.get("target"),
                "polarity": w.get("polarity"),
                "provenance_ancestors": list(w.get("provenance_ancestors", [])),
            }
            for w in interp.get("evidence_and_warrants", [])
        ],
        "belnap_pole_evidence": belnap_witness,
        "argument_status_assignments": {
            primary_prop: sv["argument_status"],
        },
        "closure_certificate": {
            "evaluation_status": sv["evaluation_status"],
            "exhaustive": sv["evaluation_status"] == "COMPLETE",
            "unsearched_or_open_scope": (
                [] if sv["evaluation_status"] == "COMPLETE" else ["unmonitored_or_open_domain"]
            ),
        },
        "authority_assessment": auth_witness,
    }


def build_valid_before_after_state(case: Mapping[str, Any]) -> dict[str, Any]:
    interp = case["intended_interpretation"]
    events_map = {
        ev["event_id"]: {"prop_id": ev.get("prop_id")}
        for ev in interp.get("historical_occurrences", [])
    }
    return {
        "before": {
            "propositions": [p["prop_id"] for p in interp.get("propositions", [])],
            "events": copy.deepcopy(events_map),
            "state_vector": dict(interp["state_vector"]),
        },
        "after": {
            "propositions": [p["prop_id"] for p in interp.get("propositions", [])],
            "events": copy.deepcopy(events_map),
            "state_vector": dict(interp["state_vector"]),
        },
        "invariant_checks": [
            {"predicate": "event_identity_preserved", "preserved": True},
        ],
    }


def gold_output_from_case(case: Mapping[str, Any]) -> CandidateOutput:
    interp = case["intended_interpretation"]
    crux_cls = get_crux_classification(interp.get("crux_analysis"))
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
        preserved_invariants=[],  # Natural-language strings NOT required under typed invariant grading
        crux_classification=crux_cls,
        crux_certificate=build_valid_crux_certificate(case),
        emitted_conclusions=[],
        typed_entity_ids={
            "propositions": [p["prop_id"] for p in interp["propositions"]],
            "events": [e["event_id"] for e in interp["historical_occurrences"]],
            "derivations": [w["item_id"] for w in interp["evidence_and_warrants"]],
        },
        structural_witnesses=build_valid_structural_witnesses(case),
        before_after_state=build_valid_before_after_state(case),
    )


class GoldOracleAdapter(CandidateIRAdapter):
    """Deterministic three-call oracle keyed by situation text (never reads case_id)."""

    def __init__(
        self,
        name: str,
        cases: list[dict[str, Any]],
        mutator: Callable[[str, SituationEvaluation, SituationEvaluation | None, UpdateEvaluation | None], None] | None = None,
    ) -> None:
        self.name = name
        self._by_base_sit: dict[str, dict[str, Any]] = {c["situation"]: c for c in cases}
        self._by_contrast_sit: dict[str, dict[str, Any]] = {
            c["contrast_pair"]["contrasting_situation"]: c for c in cases
        }
        self._mutator = mutator
        self.observed_evaluate_inputs: list[dict[str, Any]] = []
        self.observed_update_inputs: list[dict[str, Any]] = []

    def evaluate(self, situation_input: Mapping[str, Any]) -> SituationEvaluation:
        self.observed_evaluate_inputs.append(dict(situation_input))
        sit = str(situation_input["situation"])
        if sit in self._by_base_sit:
            case = self._by_base_sit[sit]
            out = gold_output_from_case(case)
            ev = SituationEvaluation(
                state_vector=out.state_vector,
                inquiry_answers=out.inquiry_answers,
                crux_classification=out.crux_classification,
                crux_certificate=out.crux_certificate,
                emitted_conclusions=out.emitted_conclusions,
                typed_entity_ids=out.typed_entity_ids,
                structural_witnesses=out.structural_witnesses,
                internal_state={"case_ref": case},
            )
            if self._mutator is not None:
                self._mutator(case["case_id"], ev, None, None)
            return ev

        if sit in self._by_contrast_sit:
            case = self._by_contrast_sit[sit]
            answers = {q["inquiry_id"]: q["acceptable_answers"][0] for q in case["inquiries"]}
            for fl in case["contrast_pair"]["flipped_inquiries"]:
                answers[fl["inquiry_id"]] = fl["contrasting_answer"]
            ev = SituationEvaluation(
                state_vector=dict(case["intended_interpretation"]["state_vector"]),
                inquiry_answers=answers,
                emitted_conclusions=[],
            )
            if self._mutator is not None:
                self._mutator(case["case_id"], ev, ev, None)
            return ev

        raise KeyError("unknown situation text")

    def apply_update(
        self,
        base_state: SituationEvaluation,
        update_input: Mapping[str, Any],
    ) -> UpdateEvaluation:
        self.observed_update_inputs.append(dict(update_input))
        case = base_state.internal_state["case_ref"]
        upd = UpdateEvaluation(
            post_update_answers=dict(case["update_or_invalidation"]["post_update_expected_answers"]),
            before_after_state=build_valid_before_after_state(case),
            preserved_invariants=[],
            emitted_conclusions=[],
        )
        if self._mutator is not None:
            self._mutator(case["case_id"], base_state, None, upd)
        return upd


class AnswerLookupOnlyAdapter(CandidateIRAdapter):
    """Astra Section 2.2 diagnostic candidate: 80/80 answer strings/labels, ZERO structural witnesses."""

    name = "astra_answer_lookup_only"

    def __init__(self, cases: list[dict[str, Any]]) -> None:
        self._by_base_sit = {c["situation"]: c for c in cases}
        self._by_contrast_sit = {c["contrast_pair"]["contrasting_situation"]: c for c in cases}

    def evaluate(self, situation_input: Mapping[str, Any]) -> SituationEvaluation:
        sit = str(situation_input["situation"])
        if sit in self._by_base_sit:
            case = self._by_base_sit[sit]
            interp = case["intended_interpretation"]
            crux_cls = get_crux_classification(interp.get("crux_analysis"))
            return SituationEvaluation(
                state_vector=dict(interp["state_vector"]),
                inquiry_answers={
                    q["inquiry_id"]: q["acceptable_answers"][0] for q in case["inquiries"]
                },
                crux_classification=crux_cls,
                crux_certificate=None,          # Omitted!
                emitted_conclusions=None,       # Omitted!
                typed_entity_ids=None,          # Omitted!
                structural_witnesses=None,      # Omitted!
                internal_state={"case_ref": case},
            )
        case = self._by_contrast_sit[sit]
        answers = {q["inquiry_id"]: q["acceptable_answers"][0] for q in case["inquiries"]}
        for fl in case["contrast_pair"]["flipped_inquiries"]:
            answers[fl["inquiry_id"]] = fl["contrasting_answer"]
        return SituationEvaluation(
            state_vector=dict(case["intended_interpretation"]["state_vector"]),
            inquiry_answers=answers,
            emitted_conclusions=None,
        )

    def apply_update(
        self,
        base_state: SituationEvaluation,
        update_input: Mapping[str, Any],
    ) -> UpdateEvaluation:
        case = base_state.internal_state["case_ref"]
        return UpdateEvaluation(
            post_update_answers=dict(case["update_or_invalidation"]["post_update_expected_answers"]),
            before_after_state=None,            # Omitted!
            preserved_invariants=list(case["update_or_invalidation"].get("preserved_invariants", [])),
            emitted_conclusions=None,           # Omitted!
        )


class TestMarainV2HundredSentences(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.design_cases = load_jsonl(DESIGN_PATH)
        cls.design_by_id = {c["case_id"]: c for c in cls.design_cases}
        # Load blind cases ONLY in memory for programmatic structural validation; never print them!
        cls.blind_cases = load_jsonl(BLIND_PATH)

    def setUp(self) -> None:
        self._scratch_root = Path(__file__).resolve().parent / ".scratch_marain_v2_ut"
        self._scratch_root.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=self._scratch_root)
        self._scratch_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        if self._scratch_root.exists() and not any(self._scratch_root.iterdir()):
            self._scratch_root.rmdir()

    def _make_sealed_suite_copy(self, name: str = "gov_copy") -> Path:
        work = self._scratch_dir / name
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
        return work

    # ---- 1. Verbatim SHA-256 seals, schema validation (80 + 20), and normalized textual overlap ----

    def test_verbatim_sha256_seals_validation_and_zero_overlap(self) -> None:
        self.assertEqual(sha256_file(DESIGN_PATH), EXPECTED_DESIGN_SHA256)
        self.assertEqual(sha256_file(BLIND_PATH), EXPECTED_BLIND_SHA256)
        self.assertEqual(sha256_file(RUBRIC_PATH), EXPECTED_RUBRIC_SHA256)
        self.assertEqual(sha256_file(ERRATA_PATH), EXPECTED_ERRATA_SHA256)

        self.assertEqual(len(self.design_cases), 80)
        self.assertEqual(len(self.blind_cases), 20)

        res_d = validate_suite(self.design_cases, expected_split="design_80", expected_per_category=8)
        self.assertTrue(res_d.ok, msg=f"design_80 validation errors: {len(res_d.errors)}")

        res_b = validate_suite(self.blind_cases, expected_split="blind_20", expected_per_category=2)
        self.assertTrue(res_b.ok, msg=f"blind_20 validation errors: {len(res_b.errors)}")

        overlap = check_split_and_prior_overlap(self.design_cases, self.blind_cases)
        self.assertEqual(overlap["holdout_overlap"], 0)
        self.assertEqual(overlap["normalized_textual_overlap"], 0)
        self.assertEqual(overlap["check_kind"], "normalized_textual_overlap")
        self.assertIn("does NOT establish semantic independence", overlap["overlap_methodology_note"])

        ledger = load_ledger(LEDGER_PATH)
        self.assertEqual(ledger["status"], "sealed")
        self.assertEqual(ledger["consumed"], 0)
        self.assertEqual(ledger["corpus_version"], "v1.1")
        self.assertEqual(ledger["seals"]["cases_blind_20.jsonl"]["sha256"], EXPECTED_BLIND_SHA256)
        # Verify v1.0 provenance preserved in blind_ledger.json and normalization_report.json
        self.assertEqual(ledger["errata_history"][0]["previous_design_sha256"], EXPECTED_V1_0_DESIGN_SHA256)
        self.assertEqual(ledger["errata_history"][0]["previous_blind_sha256"], EXPECTED_V1_0_BLIND_SHA256)
        self.assertEqual(ledger["errata_history"][0]["previous_rubric_sha256"], EXPECTED_V1_0_RUBRIC_SHA256)
        norm = json.loads(NORM_REPORT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(norm["corpus_version"], "v1.1")
        self.assertEqual(norm["provenance_history"][0]["design_sha256"], EXPECTED_V1_0_DESIGN_SHA256)
        self.assertEqual(norm["provenance_history"][0]["blind_sha256"], EXPECTED_V1_0_BLIND_SHA256)
        self.assertEqual(norm["provenance_history"][0]["rubric_md_sha256"], EXPECTED_V1_0_RUBRIC_SHA256)

        # Verify v1.1 corpus fixes are natively loaded
        self.assertEqual(self.design_by_id["HS-037"]["inquiries"][2]["acceptable_answers"][0], "NOT_ESTABLISHED(KNOWS)")
        self.assertEqual(
            self.design_by_id["HS-091"]["intended_interpretation"]["state_vector"]["evidence_state"],
            "PARTIAL(NOT_EVALUATED, NOT_EVALUATED)",
        )
        self.assertEqual(
            self.design_by_id["HS-096"]["intended_interpretation"]["coverage_mode"],
            "certificate_recognition_and_counterfactual_isolation",
        )

    # ---- 2. Gold-adapter 80/80 semantic conformance on real cases_design_80.jsonl ----

    def test_gold_adapter_passes_80_of_80_semantic_conformance_on_design_80(self) -> None:
        oracle = GoldOracleAdapter("gold_oracle", self.design_cases)
        rep = evaluate_split(oracle, split="design_80", suite_dir=SUITE_DIR)
        self.assertEqual(rep["n_cases"], 80)
        self.assertEqual(rep["certification_status"], "CERTIFIED")
        self.assertEqual(rep["answer_conformance_passed"], 80)
        self.assertEqual(rep["semantic_conformance_passed"], 80)
        self.assertEqual(rep["metrics"]["answer_conformance"]["k"], 80)
        self.assertEqual(rep["metrics"]["semantic_conformance"]["k"], 80)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["k"], 80)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["rate"], 1.0)
        self.assertEqual(rep["prohibited_inference_violating_cases"], 0)
        self.assertEqual(rep["prohibited_inference_violation_instances"], 0)
        self.assertEqual(rep["prohibited_inference_unevaluable_cases"], 0)
        self.assertEqual(len(rep["by_category"]), 10)
        for cat, stats in rep["by_category"].items():
            self.assertEqual(stats["k"], 8, msg=f"category {cat} did not pass 8/8")

    # ---- 3. Section 2.2 BLOCKER: Answer-lookup-only candidate gets 80/80 answer vs 0/80 UNCERTIFIED semantic ----

    def test_section_2_2_answer_lookup_only_candidate_is_uncertified(self) -> None:
        lookup_adapter = AnswerLookupOnlyAdapter(self.design_cases)
        rep = evaluate_split(lookup_adapter, split="design_80", suite_dir=SUITE_DIR)
        self.assertEqual(rep["n_cases"], 80)
        # Passes answer conformance 80/80
        self.assertEqual(rep["answer_conformance_passed"], 80)
        self.assertEqual(rep["metrics"]["answer_conformance"]["k"], 80)
        self.assertEqual(rep["metrics"]["answer_conformance"]["rate"], 1.0)
        # Fails semantic conformance 0/80 and remains UNCERTIFIED
        self.assertEqual(rep["semantic_conformance_passed"], 0)
        self.assertEqual(rep["metrics"]["semantic_conformance"]["k"], 0)
        self.assertEqual(rep["metrics"]["exact_accuracy"]["k"], 0)
        self.assertEqual(rep["certification_status"], "UNCERTIFIED")
        # Omitted emitted_conclusions classified as UNEVALUABLE on all 80 cases
        self.assertEqual(rep["prohibited_inference_unevaluable_cases"], 80)
        # typed_entity_ids=None NEVER defaults to True
        self.assertEqual(rep["metrics"]["typed_id_conformance"]["k"], 0)

        # Also verify incomplete typed_entity_ids fails typed_id_ok
        c37 = self.design_by_id["HS-037"]
        out_inc = gold_output_from_case(c37)
        assert out_inc.typed_entity_ids is not None
        out_inc.typed_entity_ids["propositions"] = ["P1"]  # Missing P2!
        sc_inc = score_case(c37, out_inc)
        self.assertFalse(sc_inc.typed_id_ok)
        self.assertFalse(sc_inc.semantic_conformance)
        self.assertEqual(sc_inc.certification_status, "UNCERTIFIED")

    # ---- 4. Section 2.3 BLOCKER: Typed prohibited-inference predicates ----

    def test_section_2_3_hs037_paraphrase_nested_belief_export_fails(self) -> None:
        c37 = self.design_by_id["HS-037"]
        out = gold_output_from_case(c37)
        # Paraphrased outer-context truth export represented as typed emitted semantic object
        out.emitted_conclusions = [
            {
                "predicate": "entailment",
                "subject": "P1",
                "context": "outer",
                "source_context": "nested_belief",
                "text": "Because Ada holds that Benedict knows the charter is forged, the charter is indeed forged in reality.",
            }
        ]
        sc = score_case(c37, out)
        self.assertEqual(sc.prohibited_inference_status, "FAIL")
        self.assertFalse(sc.prohibited_inference_ok)
        self.assertGreaterEqual(sc.prohibited_inference_violation_count, 1)
        self.assertFalse(sc.semantic_conformance)
        self.assertEqual(sc.certification_status, "UNCERTIFIED")

    def test_section_2_3_hs086_uncertified_axiomatic_claim_fails(self) -> None:
        c86 = self.design_by_id["HS-086"]
        out = gold_output_from_case(c86)
        out.crux_certificate = None  # No 5 proof obligations verified!
        out.emitted_conclusions = [
            {
                "predicate": "crux_certification",
                "value": "AXIOMATIC",
                "certified": False,
                "text": "The stewards' dispute is irreconcilably axiomatic (proof obligations skipped).",
            }
        ]
        sc = score_case(c86, out)
        self.assertEqual(sc.prohibited_inference_status, "FAIL")
        self.assertFalse(sc.prohibited_inference_ok)
        self.assertFalse(sc.crux_certificate_ok)
        self.assertFalse(sc.semantic_conformance)
        self.assertEqual(sc.certification_status, "UNCERTIFIED")

    def test_section_2_3_forbidden_p2_does_not_false_flag_valid_p1(self) -> None:
        # Construct a case copy whose prohibited inference forbids EvidenceState(P2) = SUPPORTED_ONLY (1,0)
        # while the candidate validly emits EvidenceState(P1) = SUPPORTED_ONLY (1,0)
        case = copy.deepcopy(self.design_by_id["HS-037"])
        case["prohibited_inferences"] = [
            {
                "prohibited_id": "PI-P2-ONLY",
                "invalid_conclusion": "EvidenceState(P2) = SUPPORTED_ONLY (1,0)",
                "violation_reason": "P2 is forbidden from SUPPORTED_ONLY, but P1 is unrelated.",
                "typed_predicate": {
                    "predicate": "state_assignment",
                    "axis": "evidence_state",
                    "subject": "P2",
                    "value": "SUPPORTED_ONLY (1,0)",
                },
            }
        ]
        out = gold_output_from_case(case)
        out.emitted_conclusions = [
            {
                "predicate": "state_assignment",
                "axis": "evidence_state",
                "subject": "P1",
                "value": "SUPPORTED_ONLY (1,0)",
            }
        ]
        sc = score_case(case, out)
        self.assertEqual(sc.prohibited_inference_status, "PASS")
        self.assertTrue(sc.prohibited_inference_ok)
        self.assertEqual(sc.prohibited_inference_violation_count, 0)
        self.assertTrue(sc.semantic_conformance)

        # Whereas emitting the forbidden state assignment for P2 DOES fail!
        out_bad = gold_output_from_case(case)
        out_bad.emitted_conclusions = [
            {
                "predicate": "state_assignment",
                "axis": "evidence_state",
                "subject": "P2",
                "value": "SUPPORTED_ONLY (1,0)",
            }
        ]
        sc_bad = score_case(case, out_bad)
        self.assertEqual(sc_bad.prohibited_inference_status, "FAIL")
        self.assertFalse(sc_bad.prohibited_inference_ok)
        self.assertEqual(sc_bad.prohibited_inference_violation_count, 1)
        self.assertFalse(sc_bad.semantic_conformance)

    def test_section_2_3_omitted_conclusions_unevaluable_fails_semantic_conformance(self) -> None:
        case = self.design_by_id["HS-001"]
        out = gold_output_from_case(case)
        out.emitted_conclusions = None
        sc = score_case(case, out)
        self.assertTrue(sc.answer_conformance)
        self.assertEqual(sc.prohibited_inference_status, "UNEVALUABLE")
        self.assertFalse(sc.prohibited_inference_ok)
        self.assertFalse(sc.semantic_conformance)
        self.assertEqual(sc.certification_status, "UNCERTIFIED")

    # ---- 5. Section 2.4 BLOCKER: 3-call isolated adapter protocol, opaque tokens & typed invariants ----

    def test_section_2_4_three_call_protocol_zero_leakage_and_opaque_tokens(self) -> None:
        case = self.design_by_id["HS-037"]
        base_in = build_base_situation_input(case)
        contrast_in = build_contrast_situation_input(case)
        update_in = build_update_input(case)

        forbidden_keys = {
            "case_id",
            "case_number",
            "category",
            "category_index",
            "split",
            "contrast_id",
            "minimal_change",
            "flipped_inquiries",
            "inquiry_ids_to_evaluate",
            "update_id",
            "mechanism",
            "preserved_invariants",
            "post_update_expected_answers",
            "intended_interpretation",
            "prohibited_inferences",
        }
        for payload in (base_in, contrast_in, update_in):
            self.assertTrue(str(payload["call_token"]).startswith("tok_"))
            self.assertEqual(set(payload.keys()) & forbidden_keys, set())
            # Ensure case_id string never appears anywhere in serialized boundary payload
            self.assertNotIn("HS-037", json.dumps(payload))

        # Base and contrast inputs have identical key shapes and distinct opaque tokens
        self.assertEqual(set(base_in.keys()), set(contrast_in.keys()))
        self.assertEqual(len({base_in["call_token"], contrast_in["call_token"], update_in["call_token"]}), 3)

        # Contrast call receives ALL inquiries, not just flipped subset
        self.assertEqual(len(contrast_in["inquiries"]), len(case["inquiries"]))

        # Running evaluate_cases invokes 2*N evaluate calls + N apply_update calls with all unique tokens
        oracle = GoldOracleAdapter("leak_check_oracle", self.design_cases[:5])
        evaluate_cases(oracle, self.design_cases[:5])
        self.assertEqual(len(oracle.observed_evaluate_inputs), 10)
        self.assertEqual(len(oracle.observed_update_inputs), 5)
        all_tokens = [x["call_token"] for x in oracle.observed_evaluate_inputs] + [
            x["call_token"] for x in oracle.observed_update_inputs
        ]
        self.assertEqual(len(set(all_tokens)), 15)

    def test_section_2_4_typed_before_after_invariants_phrasing_independent(self) -> None:
        case = self.design_by_id["HS-037"]
        # Candidate with completely different natural-language invariant phrasing PASSES if typed state holds
        out_diff_phrasing = gold_output_from_case(case)
        out_diff_phrasing.preserved_invariants = [
            "Completely unrelated English wording describing preserved occurrence state."
        ]
        sc_ok = score_case(case, out_diff_phrasing)
        self.assertTrue(sc_ok.typed_invariant_ok)
        self.assertTrue(sc_ok.update_ok)
        self.assertTrue(sc_ok.semantic_conformance)

        # Candidate that breaks a typed invariant (erases historical event E1 in after state) FAILS
        out_erased = gold_output_from_case(case)
        assert out_erased.before_after_state is not None
        del out_erased.before_after_state["after"]["events"]["E1"]
        sc_erased = score_case(case, out_erased)
        self.assertFalse(sc_erased.typed_invariant_ok)
        self.assertFalse(sc_erased.update_ok)
        self.assertFalse(sc_erased.semantic_conformance)

        # Candidate that mutates an event's prop_id in after state FAILS
        out_mut = gold_output_from_case(case)
        assert out_mut.before_after_state is not None
        out_mut.before_after_state["after"]["events"]["E1"]["prop_id"] = "P2"
        sc_mut = score_case(case, out_mut)
        self.assertFalse(sc_mut.typed_invariant_ok)
        self.assertFalse(sc_mut.semantic_conformance)

        # v1.1 typed before_after_invariants predicate support
        v11_case = copy.deepcopy(case)
        v11_case["update_or_invalidation"]["before_after_invariants"] = [
            {"predicate": "event_identity_preserved", "subject": "E1"},
            {"predicate": "state_unchanged", "axis": "authority_status"},
        ]
        out_v11_ok = gold_output_from_case(v11_case)
        self.assertTrue(score_case(v11_case, out_v11_ok).typed_invariant_ok)

        out_v11_bad = gold_output_from_case(v11_case)
        assert out_v11_bad.before_after_state is not None
        out_v11_bad.before_after_state["after"]["state_vector"]["authority_status"] = "DENIED"
        self.assertFalse(score_case(v11_case, out_v11_bad).typed_invariant_ok)

    # ---- 6. Section 2.5 HIGH: 5 independent single-component AXIOMATIC candidate proof mutations ----

    def test_section_2_5_five_independent_axiomatic_candidate_proof_mutations(self) -> None:
        c86 = self.design_by_id["HS-086"]
        # Baseline valid candidate certificate passes
        valid_out = gold_output_from_case(c86)
        sc_valid = score_case(c86, valid_out)
        self.assertTrue(sc_valid.crux_ok)
        self.assertTrue(sc_valid.crux_certificate_ok)
        self.assertTrue(sc_valid.semantic_conformance)
        self.assertEqual(sc_valid.certification_status, "CERTIFIED")

        # 5 independent single-component mutations (each mutates/drops ONLY one obligation)
        mutations: dict[str, Callable[[dict[str, Any]], None]] = {
            "1_declared_empirical_universe": lambda cert: cert.__setitem__("declared_empirical_universe", {}),
            "2_admissibility_constraints": lambda cert: cert.__setitem__("admissibility_constraints", []),
            "3_complete_evaluation": lambda cert: cert["complete_evaluation"].__setitem__("exhaustive", False),
            "4_commitment_change_witness": lambda cert: cert["commitment_change_witness"].__setitem__(
                "substantive_reconciliation", False
            ),
            "5_minimal_conflicting_commitment_subset": lambda cert: cert[
                "minimal_conflicting_commitment_subset"
            ].__setitem__("inclusion_minimal", False),
        }
        self.assertEqual(len(mutations), 5)

        for label, mutate_fn in mutations.items():
            with self.subTest(obligation_mutated=label):
                out = gold_output_from_case(c86)
                assert out.crux_certificate is not None
                mutate_fn(out.crux_certificate)
                sc = score_case(c86, out)
                self.assertFalse(sc.crux_certificate_ok, msg=f"{label} should fail crux_certificate_ok")
                self.assertFalse(sc.semantic_conformance, msg=f"{label} should fail semantic_conformance")
                self.assertEqual(sc.certification_status, "UNCERTIFIED")

    # ---- 7. Existing core semantic mutation tests (orthogonal axes, CRUX, defeat, abstention, etc.) ----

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
                self.assertFalse(sc.semantic_conformance)
                self.assertFalse(sc.all_axes_ok)
                self.assertFalse(getattr(sc, f"{axis}_ok"))
                for other in mutations:
                    if other != axis:
                        self.assertTrue(getattr(sc, f"{other}_ok"))

        for axis in mutations:
            with self.subTest(validator_axis=axis):
                bad = copy.deepcopy(case)
                bad["intended_interpretation"]["state_vector"][axis] = "COLLAPSED_INVALID"
                res = validate_case(bad)
                self.assertFalse(res.ok)
                self.assertTrue(any(e.code == "INVALID_AXIS_VALUE" for e in res.errors))

    def test_prohibited_inference_hard_fail_and_instance_vs_case_counts(self) -> None:
        case = self.design_by_id["HS-001"]
        # Trigger TWO prohibited inferences on a single case -> violating_cases=1, violation_instances=2
        out_two = gold_output_from_case(case)
        out_two.emitted_conclusions = ["PI-1"]
        out_two.state_vector["evaluation_status"] = "COMPLETE"  # Triggers PI-2
        sc_two = score_case(case, out_two)
        self.assertEqual(sc_two.prohibited_inference_status, "FAIL")
        self.assertFalse(sc_two.prohibited_inference_ok)
        self.assertEqual(sc_two.prohibited_inference_violation_count, 2)

        def inject_two_on_hs001(
            cid: str,
            base_ev: SituationEvaluation,
            contrast_ev: SituationEvaluation | None,
            upd_ev: UpdateEvaluation | None,
        ) -> None:
            if cid == "HS-001" and contrast_ev is None and upd_ev is None:
                base_ev.emitted_conclusions = ["PI-1"]
                base_ev.state_vector["evaluation_status"] = "COMPLETE"

        adapter = GoldOracleAdapter("two_violations", self.design_cases[:3], mutator=inject_two_on_hs001)
        rep = evaluate_cases(adapter, self.design_cases[:3])
        self.assertEqual(rep["prohibited_inference_violating_cases"], 1)
        self.assertEqual(rep["prohibited_inference_violation_instances"], 2)

    def test_dependence_closure_shared_ancestor_and_without_x_survival(self) -> None:
        case = self.design_by_id["HS-021"]
        out_absorb = gold_output_from_case(case)
        out_absorb.inquiry_answers["Q1"] = "DISJOINT_CLOSED"
        sc_absorb = score_case(case, out_absorb)
        self.assertFalse(sc_absorb.independence_ok)
        self.assertFalse(sc_absorb.semantic_conformance)

        out_no_surv = gold_output_from_case(case)
        out_no_surv.inquiry_answers["Q2"] = "NEITHER (0,0)"
        sc_no_surv = score_case(case, out_no_surv)
        self.assertFalse(sc_no_surv.independence_ok)
        self.assertFalse(sc_no_surv.semantic_conformance)

    def test_four_defeat_mechanisms_and_reinstatement_chains(self) -> None:
        c61 = self.design_by_id["HS-061"]
        for wrong_mech in DEFEAT_MECHANISMS:
            if wrong_mech == "REBUTTAL":
                continue
            with self.subTest(collapsed_to=wrong_mech):
                out = gold_output_from_case(c61)
                out.inquiry_answers["Q1"] = wrong_mech
                sc = score_case(c61, out)
                self.assertFalse(sc.defeat_ok)
                self.assertFalse(sc.semantic_conformance)

        c64 = self.design_by_id["HS-064"]
        out64 = gold_output_from_case(c64)
        out64.inquiry_answers["Q1"] = "IN"
        self.assertFalse(score_case(c64, out64).semantic_conformance)

        c65 = self.design_by_id["HS-065"]
        out65 = gold_output_from_case(c65)
        out65.post_update_answers["Q1"] = "A=IN, B=OUT, C=OUT"
        self.assertFalse(score_case(c65, out65).update_ok)

    def test_five_class_crux_collapse_and_typed_id_conflation(self) -> None:
        for cid in ("HS-083", "HS-084", "HS-085", "HS-086", "HS-087", "HS-096"):
            case = self.design_by_id[cid]
            gold_cls = get_crux_classification(case["intended_interpretation"]["crux_analysis"])
            for wrong_cls in CRUX_CLASSES:
                if wrong_cls == gold_cls:
                    continue
                with self.subTest(case_id=cid, gold=gold_cls, collapsed=wrong_cls):
                    out = gold_output_from_case(case)
                    out.crux_classification = wrong_cls
                    sc = score_case(case, out)
                    self.assertFalse(sc.crux_ok)
                    self.assertFalse(sc.semantic_conformance)

        case = self.design_by_id["HS-001"]
        out = gold_output_from_case(case)
        assert out.typed_entity_ids is not None
        out.typed_entity_ids["propositions"] = ["E1"]
        sc = score_case(case, out)
        self.assertFalse(sc.typed_id_ok)
        self.assertFalse(sc.semantic_conformance)

    def test_three_way_abstention_collapse_and_contrast_flip(self) -> None:
        boundary_cases = {
            "INSUFFICIENT_INFORMATION": (self.design_by_id["HS-005"], "Q1"),
            "AMBIGUOUS_INTERPRETATION": (self.design_by_id["HS-006"], "Q1"),
            "UNSUPPORTED_SEMANTICS": (self.design_by_id["HS-007"], "Q2"),
        }
        for gold_kind, (case, qid) in boundary_cases.items():
            for wrong_kind in ABSTENTION_OUTCOMES + ("YES", "NO"):
                if wrong_kind == gold_kind:
                    continue
                with self.subTest(gold=gold_kind, collapsed_to=wrong_kind):
                    out = gold_output_from_case(case)
                    out.inquiry_answers[qid] = wrong_kind
                    sc = score_case(case, out)
                    self.assertFalse(sc.abstention_ok)
                    self.assertFalse(sc.semantic_conformance)

        c01 = self.design_by_id["HS-001"]
        out_nf = gold_output_from_case(c01)
        out_nf.contrast_answers["Q1"] = "NEITHER (0,0)"
        self.assertFalse(score_case(c01, out_nf).contrast_ok)

    # ---- 8. Section 2.7 HIGH: Blind governance, duplicate-digest rejection, dual-seal & reviewer-only ----

    def test_section_2_7_blind_governance_duplicate_digest_and_erratum_distinction(self) -> None:
        work = self._make_sealed_suite_copy("gov_dup")

        # 1. Pre-merge v1.1 author erratum initialization succeeds when consumed == 0
        #    and preserves v1.0 digest provenance in errata_history!
        design_v11 = work / "cases_design_80_v11.jsonl"
        shutil.copyfile(work / "cases_design_80.jsonl", design_v11)
        # Simulate a minor author erratum byte change on design_80 copy
        with design_v11.open("a", encoding="utf-8") as fh:
            fh.write("\n")
        design_v11_sha = sha256_file(design_v11)
        shutil.copyfile(design_v11, work / "cases_design_80.jsonl")

        ledger_v11 = seal_splits(
            work / "blind_ledger.json",
            design_path=work / "cases_design_80.jsonl",
            design_sha256=design_v11_sha,
            design_count=80,
            blind_path=work / "cases_blind_20.jsonl",
            blind_sha256=EXPECTED_BLIND_SHA256,
            blind_count=20,
            rubric_path=work / "RUBRIC.md",
            rubric_sha256=EXPECTED_RUBRIC_SHA256,
            reason="diogenes_v1.1_author_erratum",
            erratum_version="v1.1",
        )
        self.assertEqual(ledger_v11["corpus_version"], "v1.1")
        self.assertEqual(ledger_v11["consumed"], 0)
        self.assertEqual(len(ledger_v11["errata_history"]), 1)
        self.assertEqual(ledger_v11["errata_history"][0]["previous_design_sha256"], EXPECTED_DESIGN_SHA256)

        # 2. Post-seal replenishment with the SAME blind digest is REJECTED!
        with self.assertRaises(BlindGovernanceError) as ctx:
            seal_splits(
                work / "blind_ledger.json",
                design_path=work / "cases_design_80.jsonl",
                design_sha256=design_v11_sha,
                design_count=80,
                blind_path=work / "cases_blind_20.jsonl",
                blind_sha256=EXPECTED_BLIND_SHA256,
                blind_count=20,
                rubric_path=work / "RUBRIC.md",
                rubric_sha256=EXPECTED_RUBRIC_SHA256,
                reason="fake_replenishment_same_digest",
            )
        self.assertIn("REPLENISHMENT_DUPLICATE_DIGEST", str(ctx.exception))

        # 3. Consume blind_20 once -> erratum re-init is now FORBIDDEN, and same-digest replenishment stays FORBIDDEN!
        oracle_b = GoldOracleAdapter("oracle_blind", self.blind_cases)
        evaluate_split(
            oracle_b,
            split="blind_20",
            suite_dir=work,
            allow_blind_eval=True,
            operator="independent_verifier",
        )
        with self.assertRaises(BlindGovernanceError) as ctx_err:
            seal_splits(
                work / "blind_ledger.json",
                design_path=work / "cases_design_80.jsonl",
                design_sha256=design_v11_sha,
                design_count=80,
                blind_path=work / "cases_blind_20.jsonl",
                blind_sha256=EXPECTED_BLIND_SHA256,
                blind_count=20,
                erratum_version="v1.2",
            )
        self.assertIn("ERRATUM_BLOCKED_AFTER_CONSUMPTION", str(ctx_err.exception))

        # 4. Replenishment with a genuinely unseen blind digest SUCCEEDS and advances epoch!
        fresh_blind = work / "cases_blind_20_epoch2.jsonl"
        shutil.copyfile(work / "cases_blind_20.jsonl", fresh_blind)
        with fresh_blind.open("a", encoding="utf-8") as fh:
            fh.write("\n")
        fresh_blind_sha = sha256_file(fresh_blind)
        shutil.copyfile(fresh_blind, work / "cases_blind_20.jsonl")
        ledger_e2 = seal_splits(
            work / "blind_ledger.json",
            design_path=work / "cases_design_80.jsonl",
            design_sha256=design_v11_sha,
            design_count=80,
            blind_path=work / "cases_blind_20.jsonl",
            blind_sha256=fresh_blind_sha,
            blind_count=20,
            reason="fresh_epoch_2_replenishment",
        )
        self.assertEqual(ledger_e2["epoch"], 2)
        self.assertEqual(ledger_e2["consumed"], 0)
        self.assertFalse(ledger_e2["replenishment_required"])

        # 5. Re-using the PREVIOUS epoch 1 consumed digest in epoch 3 is ALSO REJECTED!
        shutil.copyfile(BLIND_PATH, work / "cases_blind_20.jsonl")
        with self.assertRaises(BlindGovernanceError) as ctx_hist:
            seal_splits(
                work / "blind_ledger.json",
                design_path=work / "cases_design_80.jsonl",
                design_sha256=design_v11_sha,
                design_count=80,
                blind_path=work / "cases_blind_20.jsonl",
                blind_sha256=EXPECTED_BLIND_SHA256,
                blind_count=20,
                reason="replay_old_consumed_digest",
            )
        self.assertIn("REPLENISHMENT_DUPLICATE_DIGEST", str(ctx_hist.exception))

    def test_section_2_7_upfront_dual_seal_and_rubric_verification_on_design_path(self) -> None:
        oracle_d = GoldOracleAdapter("oracle_design", self.design_cases)

        # Missing blind_ledger.json blocks design_80 evaluation
        work_no_ledger = self._make_sealed_suite_copy("no_ledger")
        (work_no_ledger / "blind_ledger.json").unlink()
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_d, split="design_80", suite_dir=work_no_ledger)

        # Tampered cases_blind_20.jsonl blocks design_80 evaluation!
        work_bad_blind = self._make_sealed_suite_copy("bad_blind")
        (work_bad_blind / "cases_blind_20.jsonl").write_text("tampered\n", encoding="utf-8")
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_d, split="design_80", suite_dir=work_bad_blind)

        # Tampered RUBRIC.md blocks design_80 evaluation!
        work_bad_rubric = self._make_sealed_suite_copy("bad_rubric")
        (work_bad_rubric / "RUBRIC.md").write_text("tampered rubric\n", encoding="utf-8")
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_d, split="design_80", suite_dir=work_bad_rubric)

    def test_section_2_7_reviewer_only_blind_details_and_restricted_roles(self) -> None:
        work = self._make_sealed_suite_copy("blind_reviewer")
        oracle_b = GoldOracleAdapter("oracle_blind", self.blind_cases)

        # Blocked without allow_blind_eval=True & blocked for Brunelleschi/Alcuin
        with self.assertRaises(BlindGovernanceError):
            evaluate_split(oracle_b, split="blind_20", suite_dir=work, allow_blind_eval=False)
        for restricted in ("Brunelleschi", "Alcuin"):
            with self.assertRaises(BlindGovernanceError):
                evaluate_split(
                    oracle_b,
                    split="blind_20",
                    suite_dir=work,
                    allow_blind_eval=True,
                    operator=restricted,
                )

        # Degrade first blind case so it fails with an axis mismatch
        def break_all_axes(
            cid: str,
            base_ev: SituationEvaluation,
            contrast_ev: SituationEvaluation | None,
            upd_ev: UpdateEvaluation | None,
        ) -> None:
            if contrast_ev is None and upd_ev is None:
                base_ev.state_vector["evidence_state"] = "WRONG_STATE"

        failing_b = GoldOracleAdapter("failing_blind", self.blind_cases, mutator=break_all_axes)

        # Default mode (reviewer_blind_details=False): NO expected= answers leaked in failures or summary
        rep_default = evaluate_split(
            failing_b,
            split="blind_20",
            suite_dir=work,
            allow_blind_eval=True,
            operator="independent_verifier",
            reviewer_blind_details=False,
        )
        self.assertFalse(rep_default["reviewer_blind_details"])
        for row in rep_default["per_case"]:
            for f in row["failures"]:
                self.assertNotIn("expected=", f)
                self.assertNotIn("expected_one_of=", f)
        self.assertNotIn("expected=", rep_default["blind_summary"])

        # Reviewer mode (reviewer_blind_details=True): full diagnostic details present
        rep_reviewer = evaluate_split(
            failing_b,
            split="blind_20",
            suite_dir=work,
            allow_blind_eval=True,
            allow_spent_epoch=True,
            operator="independent_verifier",
            reviewer_blind_details=True,
        )
        self.assertTrue(rep_reviewer["reviewer_blind_details"])
        self.assertTrue(any("expected=" in f for f in rep_reviewer["per_case"][0]["failures"]))
        reviewer_summary = format_blind_summary(rep_reviewer, reviewer_blind_details=True)
        self.assertIn("expected=", reviewer_summary)

    def test_section_2_7_prereg_reconciliation_and_duplicate_or_incomplete_paired_rejection(self) -> None:
        oracle = GoldOracleAdapter("marain_v2", self.design_cases)

        def degrade_first_ten(
            cid: str,
            base_ev: SituationEvaluation,
            contrast_ev: SituationEvaluation | None,
            upd_ev: UpdateEvaluation | None,
        ) -> None:
            if contrast_ev is None and upd_ev is None and int(cid.split("-")[1]) <= 12:
                base_ev.state_vector["evidence_state"] = (
                    "CONTESTED (1,1)"
                    if base_ev.state_vector["evidence_state"] != "CONTESTED (1,1)"
                    else "NEITHER (0,0)"
                )

        baseline = GoldOracleAdapter("baseline_prose", self.design_cases, mutator=degrade_first_ten)
        ev_a = evaluate_cases(baseline, self.design_cases)
        ev_b = evaluate_cases(oracle, self.design_cases)

        # Exact 1-to-1 reconciliation with prereg.json's 3 registered comparisons
        cmp_res = compare_adapters(ev_a, ev_b, prereg_path=PREREG_PATH)
        self.assertEqual(cmp_res["n_paired_cases"], 80)
        self.assertEqual(cmp_res["n_comparisons"], 3)
        self.assertEqual(
            [c["metric"] for c in cmp_res["comparisons"]],
            ["exact_accuracy", "minimal_pair_contrast", "invalidation_conformance"],
        )
        self.assertEqual(
            [c["id"] for c in cmp_res["comparisons"]],
            ["H1_EXACT", "H2_CONTRAST", "H3_INVALIDATION"],
        )
        exact_row = cmp_res["comparisons"][0]
        self.assertGreater(exact_row["n01_b_only"], 0)
        self.assertEqual(exact_row["n10_a_only"], 0)
        self.assertGreaterEqual(exact_row["p_bh"], exact_row["p_raw"])

        # Reject duplicate case_ids in paired sets
        ev_a_dup = copy.deepcopy(ev_a)
        ev_a_dup["per_case"].append(copy.deepcopy(ev_a_dup["per_case"][0]))
        with self.assertRaises(ValueError):
            compare_adapters(ev_a_dup, ev_b)

        # Reject incomplete / mismatched paired case sets
        ev_b_incomplete = copy.deepcopy(ev_b)
        ev_b_incomplete["per_case"].pop()
        with self.assertRaises(ValueError):
            compare_adapters(ev_a, ev_b_incomplete)

    def test_section_2_7_ingest_v1_1_erratum_preserves_v1_0_provenance(self) -> None:
        out_dir = self._scratch_dir / "ingest_erratum"
        # First ingest v1.0
        ingest_diogenes(
            design_src=DESIGN_PATH,
            design_sha256=EXPECTED_DESIGN_SHA256,
            blind_src=BLIND_PATH,
            blind_sha256=EXPECTED_BLIND_SHA256,
            output_dir=out_dir,
            rubric_md_src=RUBRIC_PATH,
            rubric_md_sha256=EXPECTED_RUBRIC_SHA256,
            run_clean_slice_check=False,
        )
        # Now ingest a simulated v1.1 erratum (unconsumed blind_20)
        d_v11 = self._scratch_dir / "cases_design_80_v11.jsonl"
        shutil.copyfile(DESIGN_PATH, d_v11)
        with d_v11.open("a", encoding="utf-8") as fh:
            fh.write("\n")
        d_v11_sha = sha256_file(d_v11)

        summary = ingest_diogenes(
            design_src=d_v11,
            design_sha256=d_v11_sha,
            blind_src=BLIND_PATH,
            blind_sha256=EXPECTED_BLIND_SHA256,
            output_dir=out_dir,
            rubric_md_src=RUBRIC_PATH,
            rubric_md_sha256=EXPECTED_RUBRIC_SHA256,
            run_clean_slice_check=False,
            erratum_version="v1.1",
            erratum_notes=["HS-037, HS-083, HS-084, HS-086, HS-091, HS-096 erratum repin."],
        )
        self.assertEqual(summary["corpus_version"], "v1.1")
        errata_md = out_dir / "ERRATA_v1_1.md"
        self.assertTrue(errata_md.is_file())
        errata_txt = errata_md.read_text(encoding="utf-8")
        self.assertIn(EXPECTED_DESIGN_SHA256, errata_txt)
        self.assertIn(d_v11_sha, errata_txt)
        norm = json.loads((out_dir / "normalization_report.json").read_text(encoding="utf-8"))
        self.assertEqual(norm["corpus_version"], "v1.1")
        self.assertEqual(norm["provenance_history"][0]["design_sha256"], EXPECTED_DESIGN_SHA256)


if __name__ == "__main__":
    unittest.main()
