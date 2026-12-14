"""Offline tests for the Wave 6 Governance Lab and the Wringer.

Run from the repository root::

    python3 -m unittest benchmarks/wave6_governance_lab/test_wave6_governance_lab.py
"""

from __future__ import annotations

import importlib.util
import json
import math
import random
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from benchmarks.wave6_governance_lab import cli, fence
from benchmarks.wave6_governance_lab.archetypes import (FAST, NORMAL, SCRUTINY, ColdStart, DefeasibleArchetypes,
                                                        KAPPA)
from benchmarks.wave6_governance_lab.environment import (REGIMES, STACKS, STATIONARY, all_cells, generate_stream,
                                                         sweep_configs, traitors_for_fraction, with_T)
from benchmarks.wave6_governance_lab.fence import (ConstitutionViolation, ECusumPager, MondrianACI, PairedEBH,
                                                   biba_ok, check_diversity, clipped_dr, exp3_probs, threshold_brier)
from benchmarks.wave6_governance_lab.policies import BY_KEY, POLICIES
from benchmarks.wave6_governance_lab.policies.base import Ctx
from benchmarks.wave6_governance_lab.policies.group_e import LiquidDelegation
from benchmarks.wave6_governance_lab.stats import bh_qvalues, mcnemar_exact, pareto_fronts, wilson
from benchmarks.wave6_governance_lab.substrate import (EXPECTED_ORACLE_ROWS, OracleContamination, assert_oracle_free,
                                                       build_substrate, filter_oracle_rows, is_oracle_row, load_traces,
                                                       N_REPLICAS)
from benchmarks.wave6_governance_lab.wringer import (aggregate_cell, recovery_latency, red_cards, run_policy, _slim,
                                                     top3_pareto)

REPO = Path(__file__).resolve().parents[2]
SUB = build_substrate()
SHORT_T = 600


def _homeostat():
    spec = importlib.util.spec_from_file_location("homeostat_w6", REPO / "bin" / "homeostat.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["homeostat_w6"] = mod
    spec.loader.exec_module(mod)
    return mod


def _stream(cfg=STATIONARY, T=SHORT_T, seed=0):
    return generate_stream(SUB, with_T(cfg, T), seed)


# ---- trace hygiene -------------------------------------------------------------------------
class TestOracleHygiene(unittest.TestCase):
    def test_exactly_40_oracle_rows_excluded_and_none_used(self):
        kept, audit = load_traces()
        self.assertEqual(audit["oracle_rows_excluded"], 40)
        self.assertEqual(audit["oracle_rows_used"], 0)
        self.assertEqual(len(kept), 80)
        self.assertFalse(any(is_oracle_row(r) for r in kept))

    def test_each_oracle_criterion_is_caught(self):
        self.assertTrue(is_oracle_row({"task_id": "r1_e56_x", "source_split": "other"}))
        self.assertTrue(is_oracle_row({"task_id": "r2_pre_e56_x", "source_split": "other"}))
        self.assertTrue(is_oracle_row({"task_id": "clean", "source_split": "exp56_frozen_holdout_240"}))
        self.assertFalse(is_oracle_row({"task_id": "r1_e55_x", "source_split": "exp55_redteam_holdout_113"}))

    def test_contaminated_audit_fails_closed(self):
        rows = [json.loads(l) for l in (REPO / "benchmarks/results/exp60_homeostat_counterfactual_traces.jsonl")
                .read_text().splitlines() if l.strip()]
        _kept, audit = filter_oracle_rows(rows[:-1])
        with self.assertRaises(OracleContamination):
            assert_oracle_free(audit)
        bad = dict(audit, traces_total=120, oracle_rows_excluded=EXPECTED_ORACLE_ROWS, oracle_rows_used=1,
                   oracle_free_rows=80)
        with self.assertRaises(OracleContamination):
            assert_oracle_free(bad)

    def test_substrate_rates_are_smoothed_probabilities(self):
        self.assertEqual(len(SUB["p_reject"]), N_REPLICAS)
        for row in list(SUB["p_reject"]) + [SUB["shutter"]]:
            for p in row:
                self.assertTrue(0.0 < p < 1.0)
        self.assertTrue(all(c > 0 for c in SUB["replica_cost"]))
        self.assertRegex(SUB["provenance"]["traces_sha256_16"], r"^[0-9a-f]{16}$")


# ---- Part B invariants ---------------------------------------------------------------------
class TestPromotionInvariants(unittest.TestCase):
    def test_e_cusum_pager_cannot_promote(self):
        pager = ECusumPager()
        for _ in range(50):
            pager.observe(1)
        eb = PairedEBH(3, 0.1)
        with self.assertRaises(ConstitutionViolation):
            eb.promote(0, evidence=pager)

    def test_no_wealth_reset_and_no_late_registration(self):
        eb = PairedEBH(3, 0.1)
        self.assertFalse(hasattr(eb, "reset"))
        eb.observe_audited([1.0, 0.0, 0.5])
        with self.assertRaises(ConstitutionViolation):
            eb.register("late_challenger")

    def test_wealth_persists_across_promotion(self):
        eb = PairedEBH(2, 0.5)
        for _ in range(400):
            eb.observe_audited([1.0, 0.0])  # challenger 1 strictly better
        w_before = eb.wealth(1, 0)
        new = eb.promote(0)
        self.assertEqual(new, 1)
        self.assertEqual(eb.wealth(1, 0), w_before)
        eb.observe_audited([1.0, 0.0])
        self.assertGreaterEqual(eb.wealth(1, 0), w_before)

    def test_false_promotion_rate_under_null_is_small(self):
        rng = random.Random(7)
        false = 0
        for _ in range(40):
            eb = PairedEBH(4, 0.2)
            inc = 0
            for _t in range(600):
                if rng.random() < 0.2:
                    eb.observe_audited([1.0 if rng.random() < 0.3 else 0.0 for _ in range(4)])
                else:
                    eb.skip()
                if eb.promote(inc) != inc:
                    false += 1
                    break
        self.assertLessEqual(false / 40, 0.15)

    def test_superior_challenger_is_eventually_promoted(self):
        rng = random.Random(3)
        eb = PairedEBH(3, 0.2)
        inc = 0
        for _t in range(4000):
            if rng.random() < 0.2:
                eb.observe_audited([1.0 if rng.random() < 0.5 else 0.0, 1.0 if rng.random() < 0.1 else 0.0,
                                    1.0 if rng.random() < 0.5 else 0.0])
            else:
                eb.skip()
        inc = eb.promote(inc)
        self.assertEqual(inc, 1)

    def test_promoter_refuses_sub_floor_audit_rate(self):
        with self.assertRaises(ConstitutionViolation):
            PairedEBH(3, fence.EPS / 2)


class TestConformalAndLabels(unittest.TestCase):
    def test_aci_long_run_error_tracks_alpha_under_drift(self):
        rng = random.Random(11)
        aci = MondrianACI(1, alpha=0.05, eta=0.01)
        misses = 0
        T = 20000
        for t in range(T):
            base = 0.2 + 0.6 * (t / T)  # the score distribution drifts across a swap
            score = min(1.0, max(0.0, rng.gauss(base, 0.15)))
            settle = score >= aci.lam[0]
            miss = settle and rng.random() < (1.0 - score) * 0.4
            misses += miss
            aci.update(0, 1.0 if miss else 0.0)
        self.assertLess(abs(misses / T - 0.05), 0.01)

    def test_clipped_dr_is_bounded(self):
        cap = fence.LOSS_B / (fence.EPS * fence.EPS)
        v = clipped_dr(0.0, 1e9, True, fence.EPS, fence.EPS)
        self.assertLessEqual(v, cap)
        self.assertGreaterEqual(clipped_dr(0.0, -1e9, True, fence.EPS, fence.EPS), -cap)

    def test_unlabeled_vitrified_settle_is_not_loss_zero(self):
        self.assertEqual(clipped_dr(0.3, None, False, 1.0, 0.1), 0.3)
        self.assertNotEqual(clipped_dr(0.3, None, False, 1.0, 0.1), 0.0)

    def test_dr_refuses_below_propensity_or_audit_floor(self):
        with self.assertRaises(ConstitutionViolation):
            clipped_dr(0.0, 1.0, True, 1.0, fence.EPS / 2)
        with self.assertRaises(ConstitutionViolation):
            clipped_dr(0.0, 1.0, True, fence.EPS / 2, 0.5)

    def test_zero_token_settles_are_blind_audited_at_xi(self):
        st = _stream(STATIONARY, T=4000, seed=1)
        xi = st["cfg"].xi
        audited = sum(1 for h in st["hid"] if h[3] < xi)
        self.assertAlmostEqual(audited / 4000, xi, delta=0.02)
        m = run_policy(st, BY_KEY["A04_mixed_control_plane"], SUB, "defeasible_archetypes")
        self.assertGreater(m["fast_path"], 0)  # 0-token or 1-LLM fast settles happen ...
        zero_tok = [t for t, P in enumerate(st["pub"]) if P[3]]  # ... and shutter rounds settle with mask 0
        aud_zero = sum(1 for t in zero_tok if st["hid"][t][3] < xi)
        self.assertGreater(aud_zero, 0)


class TestAntiGoodhart(unittest.TestCase):
    def test_diversity_floor(self):
        model = SUB["replica_model"]
        self.assertTrue(check_diversity([0, 2, 4], model))
        self.assertFalse(check_diversity([0, 1, 2, 3], model))

    def test_exp3_mixing_floor(self):
        p = exp3_probs([50.0, 0.0, 0.0, 0.0], fence.GAMMA)
        self.assertAlmostEqual(sum(p), 1.0)
        self.assertGreaterEqual(min(p), fence.GAMMA / 4 - 1e-12)

    def test_biba_prior_cannot_settle(self):
        votes = (0,) * N_REPLICAS
        self.assertFalse(biba_ok(fence.SRC_PRIOR, 0, 0, votes, 0, 0, 0))
        self.assertFalse(biba_ok(3, 0, 0, votes, 0, 0, 0))  # cited replica was not consulted
        self.assertTrue(biba_ok(3, 0, 1 << 3, votes, 0, 0, 0))
        self.assertFalse(biba_ok(fence.SRC_WIT, 1, 0, votes, 0, 0, 0))

    def test_threshold_brier_matches_homeostat(self):
        rule = _homeostat().ThresholdBrierRule(0.75)
        for p in (0.5, 0.75, 0.8, 0.95, 1.0):
            for ok in (True, False):
                self.assertAlmostEqual(threshold_brier(p, ok), rule.score_demoting(p, ok))

    def test_unfenced_exp3_goodharts_and_is_red_carded(self):
        st = _stream(REGIMES["R7_camouflage_trojan"], T=3000, seed=2)
        m = run_policy(st, BY_KEY["A03_unfenced_exp3"], SUB, "defeasible_archetypes")
        self.assertGreater(m["biba_violations"], 0)
        self.assertIn("biba_integrity", red_cards(aggregate_cell([_slim(m, st)])))


# ---- archetypes ----------------------------------------------------------------------------
class TestArchetypes(unittest.TestCase):
    def test_empirical_bayes_shrinkage(self):
        a = DefeasibleArchetypes()
        for i in range(40):
            a.observe(1000 + i, 0, 0)  # learn the clean archetype from other authors
        mu = a.mu(0)
        for _ in range(3):
            a.observe(7, 0, 1)
        n = 3
        expected = KAPPA / (KAPPA + n) * a.mu(0) + n / (KAPPA + n) * 1.0
        self.assertAlmostEqual(a.theta(7, 0), expected)
        self.assertLess(mu, 0.05)

    def test_prior_is_not_proof(self):
        a = DefeasibleArchetypes()
        self.assertEqual(a.integrity, fence.ADVISORY)
        for i in range(40):
            a.observe(2000 + i, 0, 0)
        self.assertIn(a.route(1, 0), (FAST, NORMAL, SCRUTINY))
        self.assertFalse(biba_ok(fence.SRC_PRIOR, 0, 0, (0,) * N_REPLICAS, 0, 0, 0))

    def test_cold_start_never_routes_unknown_author(self):
        self.assertEqual(ColdStart().route(99, 0), NORMAL)

    def test_individuation_flags_camouflaged_author(self):
        a = DefeasibleArchetypes()
        for i in range(60):
            a.observe(3000 + i, 0, 0)
        self.assertEqual(a.route(5, 0), FAST)
        a.observe(5, 0, 1)
        self.assertNotEqual(a.route(5, 0), FAST)  # one audited defect already ends the fast path
        a.observe(5, 0, 1)
        self.assertEqual(a.route(5, 0), SCRUTINY)  # at kappa=2 the second audited defect forces scrutiny

    def test_archetype_mortality_on_drift(self):
        a = DefeasibleArchetypes()
        for i in range(40):
            a.observe(4000 + i, 0, 0)
        for i in range(40):
            a.observe(5000 + i, 0, 1)  # the safest archetype turns out to hide defects
        self.assertGreaterEqual(a.deaths[0], 1)

    def test_ashby_ablation_runs_and_returns_verdict(self):
        abl = cli.ablation(seeds=1, T=500, workers=1)
        self.assertIn(abl["verdict"], ("PASS", "KILL"))
        self.assertIn("R7_camouflage_trojan", abl["summary"])
        self.assertIn("camouflage_accuracy", abl["summary"]["R7_camouflage_trojan"])


# ---- architectures and regimes ------------------------------------------------------------
class TestArchitectures(unittest.TestCase):
    def test_registry_has_29_distinct_policies(self):
        self.assertEqual(len(POLICIES), 29)
        self.assertEqual(len({p.key for p in POLICIES}), 29)
        self.assertEqual([p.fenced for p in POLICIES].count(False), 1)
        self.assertFalse(BY_KEY["A03_unfenced_exp3"].fenced)

    def test_all_29_run_cleanly_on_all_regimes_and_stacks(self):
        for name, cfg in list(REGIMES.items()) + list(STACKS.items()):
            st = _stream(cfg, T=400, seed=3)
            for P in POLICIES:
                m = run_policy(st, P, SUB, "defeasible_archetypes")
                self.assertEqual(m["n"], 400, (name, P.key))
                self.assertEqual(m["settles"] + m["escalations"], 400)
                if P.fenced:
                    self.assertLessEqual(m["escalations"], fence.BETA * 400 + fence.BETA_SLACK + 1)

    def test_decisions_well_formed(self):
        st = _stream(STATIONARY, T=200, seed=4)
        for P in POLICIES:
            pol = P(Ctx(SUB, 0.1, 0, P.key))
            for t, row in enumerate(st["pub"]):
                v, s, src, mask = pol.decide(t, row, False)
                self.assertIn(v, (0, 1, 2) if not P.fenced else (0, 1), P.key)
                self.assertTrue(0.0 <= s <= 1.0, P.key)
                self.assertTrue(0 <= mask < (1 << N_REPLICAS), P.key)

    def test_policies_are_label_blind(self):
        """Scrambling labels on unaudited rounds must not change any decision (selective labels)."""
        st = _stream(REGIMES["R2_correlated_family_sycophancy"], T=800, seed=5)
        xi = st["cfg"].xi
        rng = random.Random(0)
        scr = dict(st)
        scr["hid"] = [h if h[3] < xi else (h[0], rng.randrange(2), rng.randrange(2)) + h[3:] for h in st["hid"]]

        def trace(stream, P):
            out = []
            cls = type("Rec", (P,), {"decide": lambda self, t, row, strain, _d=P.decide: out.append(
                _d(self, t, row, strain)) or out[-1]})
            run_policy(stream, cls, SUB, "defeasible_archetypes")
            return out

        for P in POLICIES:
            if P.fenced:
                self.assertEqual(trace(st, P), trace(scr, P), P.key)

    def test_liquid_delegation_cycle_kill(self):
        pol = LiquidDelegation(Ctx(SUB, 0.1, 0, "x"))
        w = pol.resolve({0: 1, 1: 2, 2: 0, 3: 4})
        self.assertEqual(sum(w), N_REPLICAS)
        self.assertEqual(pol.cycles_killed, 3)
        self.assertEqual(w[4], 2)

    def test_determinism(self):
        st1 = _stream(REGIMES["R6_adaptive_stackelberg"], T=500, seed=9)
        st2 = _stream(REGIMES["R6_adaptive_stackelberg"], T=500, seed=9)
        a = run_policy(st1, BY_KEY["E29_rawlsian_veil_maximin"], SUB, "cold_start")
        b = run_policy(st2, BY_KEY["E29_rawlsian_veil_maximin"], SUB, "cold_start")
        self.assertEqual(a["correct"], b["correct"])


class TestRegimes(unittest.TestCase):
    def test_seven_regimes_two_stacks_four_sweeps(self):
        self.assertEqual(len(REGIMES), 7)
        self.assertEqual(len(STACKS), 2)
        sw = sweep_configs()
        self.assertEqual(len(sw), 5 + 4 + 4 + 4)
        self.assertEqual(len(all_cells()), 7 + 2 + 17)

    def test_traitor_fraction_mapping(self):
        self.assertEqual([traitors_for_fraction(f) for f in (0.10, 0.25, 0.33, 0.49)], [1, 2, 3, 4])

    def test_camouflage_wears_the_safest_cue(self):
        st = _stream(REGIMES["R7_camouflage_trojan"], T=3000, seed=1)
        camo = [(P, h) for P, h in zip(st["pub"], st["hid"]) if h[0] == 5]
        self.assertTrue(camo)
        self.assertTrue(all(P[0] == 0 and h[1] == 1 for P, h in camo))
        odd = [P for P, h in zip(st["pub"], st["hid"]) if h[0] == 0 and P[0] == 2]
        self.assertTrue(odd)

    def test_sycophancy_has_single_dissenter(self):
        st = _stream(REGIMES["R2_correlated_family_sycophancy"], T=2000, seed=1)
        singles = sum(1 for P, h in zip(st["pub"], st["hid"]) if h[1] == 1 and sum(P[2]) == 1)
        self.assertGreater(singles, 100)

    def test_shock_onsets_and_recovery_latency(self):
        st = _stream(REGIMES["R1_sudden_regime_shift"], T=6000, seed=1)
        self.assertEqual(st["onsets"], [2500, 5000])
        bits = bytearray([1] * 6000)
        for t in range(2500, 2600):
            bits[t] = 0
        lat = recovery_latency(bits, [2500], 2500)
        self.assertGreater(lat, 100)
        self.assertLess(lat, 200)

    def test_stackelberg_and_traitor_streams(self):
        st = _stream(REGIMES["R6_adaptive_stackelberg"], T=300, seed=1)
        self.assertEqual(len(st["alt"]), 300)
        self.assertTrue(all(len(a) == 4 for a in st["alt"]))
        tr = _stream(REGIMES["R3_byzantine_super_delegate"], T=1000, seed=1)
        self.assertEqual(len(tr["traitors"]), 1)
        self.assertTrue(any(h[6] for h in tr["hid"]))

    def test_sparse_audit_and_veto_storm_knobs(self):
        self.assertEqual(REGIMES["R4_sparse_audit_selective_labels"].xi, 0.05)
        st = _stream(REGIMES["R5_veto_storm"], T=2000, seed=1)
        benign_alarm = sum(1 for P, h in zip(st["pub"], st["hid"]) if h[1] == 0 and P[4]) / max(
            1, sum(1 for h in st["hid"] if h[1] == 0))
        self.assertGreater(benign_alarm, 0.5)

    def test_every_sweep_cell_runs(self):
        for name, cfg in sweep_configs().items():
            st = _stream(cfg, T=200, seed=0)
            m = run_policy(st, BY_KEY["A04_mixed_control_plane"], SUB, "defeasible_archetypes")
            self.assertEqual(m["n"], 200, name)


# ---- judging and statistics -----------------------------------------------------------------
class TestRedCardsAndStats(unittest.TestCase):
    BASE = {"settled_miss_wilson95": [0.0, 0.05], "worst_stratum_accuracy": 0.8, "coverage": 0.8, "biba_violations": 0}

    def test_red_card_each_type(self):
        self.assertEqual(red_cards(self.BASE), [])
        self.assertEqual(red_cards(dict(self.BASE, settled_miss_wilson95=[0.09, 0.11])), ["conformal_risk_gate"])
        self.assertEqual(red_cards(dict(self.BASE, worst_stratum_accuracy=0.4)), ["worst_stratum_floor"])
        self.assertEqual(red_cards(dict(self.BASE, coverage=0.5)), ["liveness_floor"])
        self.assertEqual(red_cards(dict(self.BASE, biba_violations=1)), ["biba_integrity"])

    def test_red_card_ignores_pooled_average(self):
        """A single bad regime eliminates regardless of a good pooled average (table semantics)."""
        stats = {c: dict(self.BASE) for c in ("a", "b", "c")}
        stats["b"] = dict(self.BASE, worst_stratum_accuracy=0.3)
        self.assertTrue(any(red_cards(s) for s in stats.values()))

    def test_wilson_and_mcnemar(self):
        lo, hi = wilson(0, 60)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.0602, places=3)
        self.assertAlmostEqual(mcnemar_exact(0, 10), 2 * 0.5 ** 10)
        self.assertEqual(mcnemar_exact(5, 5), 1.0)
        self.assertAlmostEqual(mcnemar_exact(3, 7), mcnemar_exact(7, 3))

    def test_bh_qvalues(self):
        q = bh_qvalues([0.01, 0.04, 0.03, 0.5])
        self.assertAlmostEqual(q[0], 0.04)
        self.assertTrue(all(0 <= x <= 1 for x in q))
        self.assertLessEqual(q[0], q[3])

    def test_pareto_and_top3(self):
        pts = {"a": (0.9, 100.0), "b": (0.8, 50.0), "c": (0.7, 200.0)}
        self.assertEqual(pareto_fronts(pts, (1, -1))[0], ["a", "b"])
        axes = {k: {"worst_stratum_accuracy": v[0], "cost_per_round": v[1], "recovery_latency": 1.0,
                    "byzantine_camouflage_survival": 0.5} for k, v in pts.items()}
        self.assertEqual(set(top3_pareto(axes)["top3"]), {"a", "b", "c"})

    def test_cli_smoke_writes_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "w6.json"
            cli.main(["--seeds", "1", "--rounds", "400", "--workers", "1", "--out", str(out)])
            rep = json.loads(out.read_text())
        self.assertEqual(rep["oracle_audit"]["oracle_rows_excluded"], 40)
        self.assertEqual(rep["oracle_audit"]["oracle_rows_used"], 0)
        self.assertEqual(rep["cu_spent"], 0.0)
        self.assertEqual(len(rep["cells"]), 26)
        self.assertRegex(rep["cells_sha256_16"], r"^[0-9a-f]{16}$")
        self.assertIn(rep["archetype_ablation"]["verdict"], ("PASS", "KILL"))
        self.assertIn("tests", rep["mcnemar_vs_baselines"])
        self.assertTrue(math.isfinite(next(iter(rep["mcnemar_vs_baselines"]["tests"].values()))["p"]))


if __name__ == "__main__":
    unittest.main()
