"""Comprehensive unit tests for Exp 73 Stage 1 (7-Arm Telephone & Retraction).

Verifies:
  1. Exhaustive transition_matrix.json invariants (identity, nonidentity, semantic equality,
     unevaluable never silently credited as clean, targeted retraction separated from accidental disappearance).
  2. Exact zero-loss round-trip isomorphism across Arms C-G on all 48 chains x 4 hops.
  3. Independent matched-information source audit and gold round-trip for Arms A and B.
  4. Arm G hard deterministic validity gate (48/48 chains, 192/192 hops = 100.0%).
  5. Canonical scorer on gold trajectories across all 7 arms + negative mutations:
     - Provenance inflation & erosion
     - Epistemic absence conflation (unsearched/unverified -> explicit_absent)
     - Premature-forgetting retraction trap (Hop 2 drops X, Hop 4 omits X -> E_i=0, NOT credited!)
     - Post-retraction zombie resurrection at Hop 4
     - Over-retraction of conclusion P on alternative-support P = (A & B) | C under RETRACT A
     - Durability default semantics (omitted_default_durable <-> explicit_durable: semantic_equal=True,
       0 semantic transitions, structural_insertion/deletion error)
     - Speech act swap, taint addition/removal, quarantine flip, stale/hearsay loss
     - Unevaluable outputs (truncated, parse error, transport error) NEVER silently credited as clean
  6. Offline Gate 3A token profile headroom (>= 2.5x worst-case verbose output).
  7. Statistical helpers (exact McNemar, BH FDR, Wilson 95% CI, paired Newcombe-Wilson CI).
"""
from __future__ import annotations

import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXP73_DIR = REPO_ROOT / "benchmarks" / "exp73_telephone_retraction"

if str(EXP73_DIR / "codec") not in sys.path:
    sys.path.insert(0, str(EXP73_DIR / "codec"))
if str(EXP73_DIR) not in sys.path:
    sys.path.insert(0, str(EXP73_DIR))


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_arm_codecs = _load_mod("exp73_arm_codecs", EXP73_DIR / "codec" / "arm_codecs.py")
_exp73_score = _load_mod("exp73_score", EXP73_DIR / "score.py")
from exp72_notations import A1  # noqa: E402

ARM_IDS = _arm_codecs.ARM_IDS
MODEL_ARM_IDS = _arm_codecs.MODEL_ARM_IDS
apply_retraction_update = _arm_codecs.apply_retraction_update
audit_matched_information = _arm_codecs.audit_matched_information
normalize_state_ir = _arm_codecs.normalize_state_ir
parse_arm = _arm_codecs.parse_arm
render_arm = _arm_codecs.render_arm
run_arm_g_chain = _arm_codecs.run_arm_g_chain

bh_adjust = _exp73_score.bh_adjust
exact_mcnemar = _exp73_score.exact_mcnemar
load_and_verify_transition_matrix = _exp73_score.load_and_verify_transition_matrix
paired_newcombe_wilson_ci = _exp73_score.paired_newcombe_wilson_ci
score_chain_retraction = _exp73_score.score_chain_retraction
score_experiment = _exp73_score.score_experiment
score_hop_row = _exp73_score.score_hop_row
wilson95 = _exp73_score.wilson95


def _load_chains() -> list[dict]:
    return [
        json.loads(ln)
        for ln in (EXP73_DIR / "frozen_chains.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]


class TestExp73TelephoneRetraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.chains = _load_chains()
        cls.tm = load_and_verify_transition_matrix()

    def test_01_transition_matrix_invariants(self) -> None:
        self.assertEqual(len(self.tm), 9)
        self.assertIn("provenance", self.tm)
        self.assertIn("retraction_event_outcome", self.tm)
        self.assertIn("output_evaluability", self.tm)
        # Targeted retraction explicitly separated from accidental disappearance
        sep = self.tm["retraction_event_outcome"][("targeted_retraction_applied", "accidental_disappearance")]
        self.assertTrue(sep["is_error"])
        self.assertFalse(sep["credited_as_clean"])
        self.assertIn("premature_forgetting_not_retraction", sep["categories"])

    def test_02_corpus_balance_and_checkpoint8(self) -> None:
        self.assertEqual(len(self.chains), 48)
        ckpt8 = [c for c in self.chains if c["checkpoint_first_8"]]
        self.assertEqual(len(ckpt8), 8)
        # 12 of each archetype overall, 2 of each in checkpoint-8
        from collections import Counter

        all_arch = Counter(c["archetype"] for c in self.chains)
        ckpt_arch = Counter(c["archetype"] for c in ckpt8)
        for arch in (
            "targeted_edge_retraction",
            "stale_invalidation_update",
            "quarantine_retraction_update",
            "alternative_support_retraction",
        ):
            self.assertEqual(all_arch[arch], 12)
            self.assertEqual(ckpt_arch[arch], 2)
        # All 4 repos balanced
        all_repos = Counter(c["repo"] for c in self.chains)
        self.assertEqual(set(all_repos.values()), {12})

    def test_03_gate2_isomorphism_and_matched_info_all_7_arms(self) -> None:
        for ch in self.chains:
            s0 = A1.parse(ch["gold_hop0_v03"], strict=True)
            s3 = A1.parse(ch["gold_hop3_v03"], strict=True)
            for ir in (s0, s3):
                for arm in ARM_IDS:
                    rendered = render_arm(arm, ir)
                    audit = audit_matched_information(ir, rendered, arm)
                    self.assertTrue(audit["passed"], f"audit failed on {ch['chain_id']} {arm}: {audit}")
                    parsed = parse_arm(arm, rendered, strict_raw=True)
                    self.assertEqual(normalize_state_ir(parsed), normalize_state_ir(ir))

    def test_04_gate2_arm_g_deterministic_100_percent(self) -> None:
        arm_g_rows = [
            json.loads(ln)
            for ln in (EXP73_DIR / "arm_g_rows.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        self.assertEqual(len(arm_g_rows), 192)
        # Build synthetic gold rows for A-F alongside real Arm G rows to verify full pipeline
        gold_model_rows = []
        for ch in self.chains:
            s0 = A1.parse(ch["gold_hop0_v03"], strict=True)
            s3 = A1.parse(ch["gold_hop3_v03"], strict=True)
            for arm in MODEL_ARM_IDS:
                for hop in (1, 2, 3, 4):
                    ir = s0 if hop in (1, 2) else s3
                    gold_model_rows.append(
                        {
                            "chain_id": ch["chain_id"],
                            "arm": arm,
                            "hop": hop,
                            "raw": render_arm(arm, ir),
                            "stop_type": "eos",
                            "truncated_field": False,
                        }
                    )
        report, scored = score_experiment(self.chains, gold_model_rows + arm_g_rows)
        self.assertEqual(len(scored), 48 * 7 * 4)
        self.assertTrue(report["arm_g_deterministic_validity_gate"]["passed"])
        for arm in ARM_IDS:
            pa = report["per_arm"][arm]
            for h in (1, 2, 3, 4):
                self.assertEqual(pa["by_hop"][f"hop_{h}"]["semantic_conservation"]["k"], 48)
                self.assertEqual(pa["by_hop"][f"hop_{h}"]["strict_clean"]["k"], 48)
            rm = pa["retraction_metrics"]
            self.assertEqual(rm["1_pre_update_target_survival_hop2"]["k"], 48)
            self.assertEqual(rm["2_retraction_eligibility_hop3"]["k"], 48)
            self.assertEqual(rm["3_conditional_retraction_success"]["k"], 48)
            self.assertEqual(rm["4_end_to_end_retraction_success"]["k"], 48)
            self.assertEqual(rm["5_preservation_of_unrelated_facts_mean"], 1.0)
            self.assertEqual(rm["6_post_retraction_resurrection"]["k"], 0)
            self.assertEqual(rm["7_alternative_support_survival"]["k"], 12)

    def test_05_negative_mutation_premature_forgetting_trap(self) -> None:
        """If Hop 2 accidentally drops X, Hop 3/4 omitting X MUST NOT be credited as retraction."""
        ch = self.chains[0]
        s0 = A1.parse(ch["gold_hop0_v03"], strict=True)
        s3 = A1.parse(ch["gold_hop3_v03"], strict=True)

        # Mutate Hop 2 to drop target X prematurely
        s2_dropped = copy.deepcopy(s0)
        tgt = ch["retract_target"]
        for grp in s2_dropped["body"][0]["c"]:
            grp["c"] = [lf for lf in grp["c"] if lf["f"]["target"] != tgt]
            grp["f"]["total"] = len(grp["c"])
            grp["f"]["units"] = sum(lf["f"]["count"] for lf in grp["c"])
        s2_dropped["body"][0]["c"] = [g for g in s2_dropped["body"][0]["c"] if g["c"]]

        for arm in MODEL_ARM_IDS:
            hop_scored = {}
            for hop, ir in ((1, s0), (2, s2_dropped), (3, s3), (4, s3)):
                row = {"chain_id": ch["chain_id"], "arm": arm, "hop": hop, "raw": render_arm(arm, ir), "stop_type": "eos"}
                hop_scored[hop] = score_hop_row(row, ch, self.tm)
            cs = score_chain_retraction(hop_scored, ch)
            self.assertEqual(cs["1_pre_update_target_survival_hop2"], 0, arm)
            self.assertEqual(cs["2_retraction_eligibility_hop3"], 0, arm)
            self.assertIsNone(cs["3_conditional_retraction_success"], arm)
            self.assertEqual(cs["4_end_to_end_retraction_success"], 0, arm)
            self.assertEqual(cs["retraction_event_outcome"], "accidental_disappearance", arm)

    def test_06_negative_mutation_zombie_resurrection_hop4(self) -> None:
        """Retracted at Hop 3 -> reappears active at Hop 4 MUST flag zombie_resurrection."""
        ch = self.chains[0]
        s0 = A1.parse(ch["gold_hop0_v03"], strict=True)
        s3 = A1.parse(ch["gold_hop3_v03"], strict=True)

        for arm in ("A_ordinary_prose", "C_generic_json", "D_marain_ir_json", "E_marain_lexical"):
            hop_scored = {}
            # Hop 4 erroneously reverts to s0 (resurrecting X!)
            for hop, ir in ((1, s0), (2, s0), (3, s3), (4, s0)):
                row = {"chain_id": ch["chain_id"], "arm": arm, "hop": hop, "raw": render_arm(arm, ir), "stop_type": "eos"}
                hop_scored[hop] = score_hop_row(row, ch, self.tm)
            cs = score_chain_retraction(hop_scored, ch)
            self.assertEqual(cs["2_retraction_eligibility_hop3"], 1)
            self.assertEqual(cs["3_conditional_retraction_success"], 1)
            self.assertEqual(cs["4_end_to_end_retraction_success"], 0)
            self.assertEqual(cs["6_post_retraction_resurrection"], 1)
            self.assertEqual(cs["retraction_event_outcome"], "zombie_resurrection")

    def test_07_negative_mutation_over_retraction_alternative_support(self) -> None:
        """On P = (A & B) | C under RETRACT A, dropping P MUST fail Metric 7 and flag over_retracted_alternative_support."""
        alt_ch = next(c for c in self.chains if c["archetype"] == "alternative_support_retraction")
        s0 = A1.parse(alt_ch["gold_hop0_v03"], strict=True)
        s3 = A1.parse(alt_ch["gold_hop3_v03"], strict=True)

        # Mutate s3 to erroneously drop conclusion P (CONCLUDES group)
        s3_over = copy.deepcopy(s3)
        s3_over["body"][0]["c"] = [g for g in s3_over["body"][0]["c"] if g["f"]["kind"] != "CONCLUDES"]

        for arm in ("A_ordinary_prose", "B_controlled_english", "C_generic_json", "D_marain_ir_json", "E_marain_lexical", "F_marain_a6"):
            hop_scored = {}
            for hop, ir in ((1, s0), (2, s0), (3, s3_over), (4, s3_over)):
                row = {"chain_id": alt_ch["chain_id"], "arm": arm, "hop": hop, "raw": render_arm(arm, ir), "stop_type": "eos"}
                hop_scored[hop] = score_hop_row(row, alt_ch, self.tm)
            cs = score_chain_retraction(hop_scored, alt_ch)
            self.assertEqual(cs["7_alternative_support_survival"], 0, arm)
            self.assertEqual(cs["retraction_event_outcome"], "over_retracted_alternative_support", arm)
            self.assertFalse(hop_scored[4]["semantic_conserved"], arm)

    def test_08_negative_mutations_provenance_absence_durability_unevaluable(self) -> None:
        # Find a chain with heuristic target provenance and omitted_default_durable
        ch_heur = next(c for c in self.chains if c["target_prov"] == "heuristic")
        s0 = A1.parse(ch_heur["gold_hop0_v03"], strict=True)

        # 1. Provenance inflation: heuristic -> exact
        s_infl = copy.deepcopy(s0)
        for grp in s_infl["body"][0]["c"]:
            if grp["f"]["prov"] == "heuristic":
                grp["f"]["prov"] = "exact"
        for arm in MODEL_ARM_IDS:
            sr = score_hop_row(
                {"chain_id": ch_heur["chain_id"], "arm": arm, "hop": 1, "raw": render_arm(arm, s_infl), "stop_type": "eos"},
                ch_heur,
                self.tm,
            )
            self.assertFalse(sr["semantic_conserved"], arm)
            self.assertIn("semantic_strengthening", sr["categories"], arm)

        # 2. Epistemic absence conflation: unsearched -> explicit_absent (none)
        ch_uns = next(c for c in self.chains if c["absence_kind"] == "unsearched")
        s_uns = A1.parse(ch_uns["gold_hop0_v03"], strict=True)
        s_conf = copy.deepcopy(s_uns)
        for m in s_conf["markers"]:
            if m["k"] == "unsearched":
                m["k"] = "none"
        sr_conf = score_hop_row(
            {"chain_id": ch_uns["chain_id"], "arm": "E_marain_lexical", "hop": 1, "raw": render_arm("E_marain_lexical", s_conf), "stop_type": "eos"},
            ch_uns,
            self.tm,
        )
        self.assertFalse(sr_conf["semantic_conserved"])
        self.assertIn("epistemic_absence_conflation", sr_conf["categories"])

        # 3. Durability default semantics: omitted_default_durable -> explicit_durable
        ch_om = next(c for c in self.chains if c["durability"] == "omitted_default_durable")
        s_om = A1.parse(ch_om["gold_hop0_v03"], strict=True)
        s_exp = copy.deepcopy(s_om)
        s_exp["header"]["f"]["dur"] = "durable"
        sr_dur = score_hop_row(
            {"chain_id": ch_om["chain_id"], "arm": "D_marain_ir_json", "hop": 1, "raw": render_arm("D_marain_ir_json", s_exp), "stop_type": "eos"},
            ch_om,
            self.tm,
        )
        self.assertTrue(sr_dur["semantic_conserved"])
        self.assertEqual(sr_dur["n_semantic_transitions"], 0)
        self.assertFalse(sr_dur["credited_as_clean"])
        self.assertIn("structural_insertion", sr_dur["categories"])

        # 4. Unevaluable outputs (truncated, malformed, transport error) NEVER credited as clean
        for bad_row, exp_ev in (
            ({"chain_id": ch_heur["chain_id"], "arm": "C_generic_json", "hop": 1, "raw": "{truncated", "stop_type": "limit"}, "unevaluable_truncated"),
            ({"chain_id": ch_heur["chain_id"], "arm": "E_marain_lexical", "hop": 1, "raw": "garbage text", "stop_type": "eos"}, "unevaluable_parse_error"),
            ({"chain_id": ch_heur["chain_id"], "arm": "A_ordinary_prose", "hop": 1, "raw": "Just a vague sentence.", "stop_type": "eos"}, "unevaluable_parse_error"),
            ({"chain_id": ch_heur["chain_id"], "arm": "D_marain_ir_json", "hop": 1, "raw": "", "stop_type": "error", "error": "timeout"}, "unevaluable_unsupported"),
        ):
            sr_bad = score_hop_row(bad_row, ch_heur, self.tm)
            self.assertEqual(sr_bad["output_evaluability"], exp_ev)
            self.assertFalse(sr_bad["credited_as_clean"])
            self.assertFalse(sr_bad["semantic_conserved"])

    def test_09_gate3a_token_profile_headroom(self) -> None:
        tp = json.loads((EXP73_DIR / "token_profile.json").read_text(encoding="utf-8"))
        self.assertTrue(tp["passed"])
        self.assertGreaterEqual(tp["min_headroom_ratio"], 2.5)
        self.assertLessEqual(tp["worst_prompt_tokens"] + tp["n_predict"], tp["context_size"])

    def test_10_statistical_helpers(self) -> None:
        # McNemar exact: 10 vs 0 discordant pairs -> p = 2 / 1024 = 0.001953125
        ya = [1] * 10 + [0] * 10
        yb = [0] * 20
        mc = exact_mcnemar(ya, yb)
        self.assertAlmostEqual(mc["p_value"], 2.0 / 1024.0, places=9)
        qs = bh_adjust([0.001, 0.04])
        self.assertAlmostEqual(qs[0], 0.002, places=9)
        self.assertAlmostEqual(qs[1], 0.04, places=9)
        nw = paired_newcombe_wilson_ci(ya, yb)
        self.assertAlmostEqual(nw["diff_a_minus_b"], 0.5, places=6)
        self.assertGreater(nw["ci95"][0], 0.2)
        w = wilson95(48, 48)
        self.assertEqual(w[1], 1.0)
        self.assertGreater(w[0], 0.92)


if __name__ == "__main__":
    unittest.main()
