"""Wave 5A homeostat tests: marain parity (<= 1e-12), fail-closed gates, persistence,
HTTP + CLI integration through bin/gpu-broker. Zero Colab CU: every network peer is a
localhost mock unless HOMEOSTAT_LIVE_OLLAMA=1 opts into the live local $0 smoke test.
"""
import http.server
import importlib.machinery
import importlib.util
import json
import math
import os
import random
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import homeostat as H  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("gpu_broker_hs", str(BIN / "gpu-broker"))
_spec = importlib.util.spec_from_loader("gpu_broker_hs", _loader)
gpu_broker = importlib.util.module_from_spec(_spec)
sys.modules["gpu_broker_hs"] = gpu_broker
_loader.exec_module(gpu_broker)

# marain tests/calibration_laws.rs REFERENCE_VECTORS == SPEC.md table:
# (tau, wager, score_if_correct, score_if_incorrect)
REFERENCE_VECTORS = [
    (0.5, 0.8, 0.84, -1.56),
    (0.75, 0.9, 0.84, -3.96),
    (0.9, 0.95, 0.75, -9.25),
    (0.25, 0.6, 161.0 / 225.0, -119.0 / 225.0),
    (0.5, 1.0, 1.0, -3.0),
    (0.9, 1.0, 1.0, -19.0),
]


def close(tc, a, b, tol):
    tc.assertLessEqual(abs(a - b), tol, f"{a!r} vs {b!r} (tol {tol:e})")


class SplitMix64:
    """Same deterministic PRNG as marain tests/calibration_laws.rs."""

    M = (1 << 64) - 1

    def __init__(self, seed):
        self.s = seed & self.M

    def next(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & self.M
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & self.M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & self.M
        return z ^ (z >> 31)

    def unit(self):
        return (self.next() >> 11) / float(1 << 53)

    def bernoulli(self, p):
        return self.unit() < p


# --- Part A ------------------------------------------------------------------------------------


class ThresholdBrierParityTest(unittest.TestCase):
    def test_reference_vectors_1e12_and_bit_exact(self):
        for tau, p, hit, miss in REFERENCE_VECTORS:
            rule = H.ThresholdBrierRule(tau)
            got_hit, got_miss = rule.score(p, True), rule.score(p, False)
            close(self, got_hit, hit, 1e-12)
            close(self, got_miss, miss, 1e-12)
            for y, got in ((1.0, got_hit), (0.0, got_miss)):
                mirror = ((p - tau) * (p - tau) + 2.0 * (p - tau) * (y - p)) / ((1.0 - tau) * (1.0 - tau))
                self.assertEqual(got.hex(), mirror.hex())

    def test_reference_vectors_match_marain_spec_when_available(self):
        repo = os.environ.get("MARAIN_REPO")
        if not repo:
            self.skipTest("set MARAIN_REPO to cross-check against marain origin/main:SPEC.md")
        spec = subprocess.run(
            ["git", "-C", repo, "show", "origin/main:SPEC.md"], check=True, capture_output=True, text=True
        ).stdout
        rows = re.findall(r"^\|\s*`([\d.]+)`\s*\|\s*`([\d.]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|$", spec, re.M)
        self.assertEqual(len(rows), 6)

        def num(s):
            if "/" in s:
                a, b = s.split("/")
                return float(a) / float(b)
            return float(s)

        for (tau, p, hit, miss), ref in zip(rows, REFERENCE_VECTORS):
            tau, p, hit, miss = num(tau), num(p), num(hit), num(miss)
            self.assertEqual((tau, p), ref[:2])
            rule = H.ThresholdBrierRule(tau)
            close(self, rule.score(p, True), hit, 1e-12)
            close(self, rule.score(p, False), miss, 1e-12)

    def test_boundaries_propriety_and_rejections(self):
        for tau in (0.25, 0.5, 0.75, 0.9):
            rule = H.ThresholdBrierRule(tau)
            self.assertEqual(rule.score(None, True), 0.0)
            self.assertEqual(rule.score(1.0, True), 1.0)
            close(self, rule.score(1.0, False), -(1.0 + tau) / (1.0 - tau), 1e-12)
            self.assertEqual(rule.min_score(), -(1.0 + tau) / (1.0 - tau))
            for p in (0.0, tau / 2.0, tau):
                with self.assertRaises(H.CalibrationError):
                    rule.score(p, True)
                self.assertEqual(rule.score_demoting(p, False), 0.0)
            for q in [i / 100 for i in range(101)]:
                if q > tau:
                    peak = rule.expected_score(q, q)
                    close(self, peak, (q - tau) ** 2 / (1 - tau) ** 2, 1e-12)
                    self.assertEqual(rule.optimal_action(q), q)
                else:
                    self.assertIsNone(rule.optimal_action(q))
                    for p in (tau + 0.01, (tau + 1) / 2, 1.0):
                        if p <= 1.0:
                            self.assertLess(rule.expected_score(p, q), 0.0)
        for bad in (0.0, 1.0, -0.1, float("nan"), float("inf")):
            with self.assertRaises(H.CalibrationError) as cm:
                H.ThresholdBrierRule(bad)
            self.assertEqual(cm.exception.field, "tau")
        for bad in (float("nan"), -0.01, 1.01):
            with self.assertRaises(H.CalibrationError):
                H.ThresholdBrierRule(0.5).score(bad, True)


# --- Part B ------------------------------------------------------------------------------------

MU0, ALPHA = 0.05, 0.05


def monitor(fixed=None, adaptive=None):
    if fixed is None and adaptive is None:
        fixed = 4.0
    return H.EValueMonitor("src/auth.rs:verify", MU0, ALPHA, fixed_lambda=fixed, adaptive=adaptive)


class EValueMonitorParityTest(unittest.TestCase):
    def test_rejects_unsafe_bets_fail_closed(self):
        def ok(mu0, lam):
            try:
                H.EValueMonitor("s", mu0, 0.05, fixed_lambda=lam)
                return True
            except H.CalibrationError as exc:
                self.assertEqual(exc.field, "lambda")
                return False

        self.assertTrue(ok(0.05, 1.0))
        self.assertTrue(ok(0.05, 19.9))
        self.assertFalse(ok(0.05, 20.0))  # lambda == 1/mu0
        self.assertFalse(ok(0.05, 25.0))
        self.assertTrue(ok(0.9, 1.1))
        self.assertFalse(ok(0.9, 5.0))
        self.assertFalse(ok(0.05, 0.0))
        self.assertFalse(ok(0.05, float("nan")))
        for bad in (0.0, 1.0, -0.5, 1.5, float("nan"), float("inf")):
            with self.assertRaises(H.CalibrationError) as cm:
                H.EValueMonitor("s", bad, ALPHA, fixed_lambda=1.0)
            self.assertEqual(cm.exception.field, "mu0")
            with self.assertRaises(H.CalibrationError) as cm:
                H.EValueMonitor("s", MU0, bad, fixed_lambda=1.0)
            self.assertEqual(cm.exception.field, "alpha")
        for subject in ("", "   ", "a\nb", "x" * 513):
            with self.assertRaises(H.CalibrationError) as cm:
                H.EValueMonitor(subject, MU0, ALPHA, fixed_lambda=1.0)
            self.assertEqual(cm.exception.field, "subject")
        for sm in (0.0, -0.1, 1.5, float("nan")):
            with self.assertRaises(H.CalibrationError) as cm:
                monitor(adaptive=H.AdaptiveBet(8.0, sm))
            self.assertEqual(cm.exception.field, "smoothing")
        m = monitor()
        for x in (float("nan"), float("inf"), -0.01, 1.01):
            with self.assertRaises(H.CalibrationError):
                m.observe(x)
        with self.assertRaises(H.CalibrationError):
            m.observe_tremor(False, "retry_pressure")

    def test_initial_wealth_and_empty_strain(self):
        m = monitor()
        self.assertEqual(m.log_wealth, 0.0)  # W_0 = 1
        self.assertEqual(math.exp(m.log_wealth), 1.0)
        self.assertEqual(m.last_e, 1.0)
        s = m.to_strain()
        self.assertEqual((s["score"], s["window"], s["tremor_count"], s["trend"], s["top_kind"]),
                         (0.0, 1, 0, "steady", None))

    def test_step_arithmetic_is_exact(self):
        m = monitor(4.0)
        self.assertEqual(m.log_threshold(), -math.log(ALPHA))
        hit = m.observe(1.0)
        self.assertEqual(hit["lambda"], 4.0)
        close(self, hit["e_value"], 1.0 + 4.0 * 0.95, 1e-15)
        close(self, hit["log_wealth"], math.log(4.8), 1e-12)
        close(self, hit["log_ecusum"], math.log(4.8), 1e-12)
        miss = m.observe(0.0)
        close(self, miss["e_value"], 0.8, 1e-15)
        close(self, miss["log_wealth"], math.log(4.8 * 0.8), 1e-12)
        self.assertFalse(miss["martingale_alarm"] or miss["ecusum_alarm"])
        fair = m.observe(MU0)
        self.assertEqual(fair["e_value"], 1.0)
        self.assertEqual(fair["log_wealth"], miss["log_wealth"])
        self.assertEqual((m.observations, m.tremors), (3, 2))

    def test_ecusum_resets_and_detects_shift_masked_for_martingale(self):
        m = monitor(4.0)
        for _ in range(500):
            close(self, m.observe(0.0)["log_ecusum"], math.log(0.8), 1e-12)
        close(self, m.log_wealth, 500.0 * math.log(0.8), 1e-9)
        self.assertEqual(m.to_strain()["score"], 0.0)
        self.assertFalse(m.observe(1.0)["ecusum_alarm"])
        step = m.observe(1.0)
        self.assertTrue(step["ecusum_alarm"] and not step["martingale_alarm"])
        self.assertEqual(m.first_ecusum_alarm, 502)
        self.assertIsNone(m.first_martingale_alarm)
        s = m.to_strain()
        self.assertTrue(s["alert"])
        self.assertGreaterEqual(s["score"], 1.0 - ALPHA)
        self.assertEqual(s["trend"], "rising")
        close(self, s["score"], 1.0 - math.exp(-m.log_ecusum), 1e-15)

    def test_adaptive_bet_is_predictable_and_conditionally_fair(self):
        m = monitor(adaptive=H.AdaptiveBet(8.0, 0.1))
        self.assertEqual(m.next_bet(), 0.0)
        self.assertEqual(m.observe(1.0)["e_value"], 1.0)
        self.assertGreater(m.next_bet(), 0.0)
        rng = SplitMix64(0xE7A1000000000001)
        for _ in range(200):
            lam = m.next_bet()
            self.assertTrue(0.0 <= lam < 1.0 / MU0)
            up = H.EValueMonitor.from_dict(m.to_dict())
            dn = H.EValueMonitor.from_dict(m.to_dict())
            e1, e0 = up.observe(1.0), dn.observe(0.0)
            self.assertEqual(e1["lambda"], lam)
            close(self, MU0 * e1["e_value"] + (1 - MU0) * e0["e_value"], 1.0, 1e-12)
            step = m.observe(1.0 if rng.bernoulli(0.4) else 0.0)
            self.assertGreaterEqual(step["log_ecusum"], step["log_wealth"] - 1e-9)
        for _ in range(200):
            m.observe(0.0)
        self.assertEqual(m.next_bet(), 0.0)

    def test_ville_false_alarm_rate_under_null(self):
        rng = SplitMix64(0xA11CE00000000002)
        alarms = 0
        for _ in range(300):
            m = monitor(4.0)
            for _ in range(200):
                m.observe_tremor(rng.bernoulli(MU0))
            alarms += m.first_martingale_alarm is not None
        self.assertLessEqual(alarms / 300, ALPHA)

    def test_top_kind_and_window_cap(self):
        m = monitor(4.0)
        for k in ("retry_pressure", "retry_pressure", "mana_near_ceiling"):
            m.observe_tremor(True, k)
        self.assertEqual(m.to_strain()["top_kind"], "retry_pressure")
        m = monitor(4.0)
        for i in range(10_050):
            m.observe(1.0 if i % 3 == 0 else 0.0)
        s = m.to_strain()
        self.assertEqual(s["window"], 10_000)
        self.assertLessEqual(s["tremor_count"], s["window"])

    def test_persistence_roundtrip_is_exact(self):
        m = monitor(adaptive=H.AdaptiveBet(8.0, 0.1))
        rng = SplitMix64(7)
        for _ in range(97):
            m.observe(rng.unit())
        r = H.EValueMonitor.from_dict(json.loads(json.dumps(m.to_dict())))
        self.assertEqual(r.to_dict(), m.to_dict())
        self.assertEqual(r.observe(0.3), m.observe(0.3))


# --- Part C ------------------------------------------------------------------------------------


def brute_force_threshold(samples, alpha, max_loss):
    n = float(len(samples))
    for lam in sorted(set(c for c, _ in samples)):
        risk = sum(l for c, l in samples if c >= lam) / n
        if n / (n + 1.0) * risk + max_loss / (n + 1.0) <= alpha:
            return lam
    return math.inf


class ConformalParityTest(unittest.TestCase):
    def test_rejects_invalid_inputs(self):
        ok = [(0.9, 0.0)]
        for a in (0.0, -0.1, float("nan"), float("inf")):
            with self.assertRaises(H.CalibrationError):
                H.ConformalRiskGate.calibrate(ok, a, 1.0)
        for b in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(H.CalibrationError):
                H.ConformalRiskGate.calibrate(ok, 0.1, b)
        for c in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(H.CalibrationError):
                H.ConformalRiskGate.calibrate([(c, 0.0)], 0.1, 1.0)
        for loss in (float("nan"), float("inf"), -0.01, 1.01):
            with self.assertRaises(H.CalibrationError):
                H.ConformalRiskGate.calibrate([(0.5, loss)], 0.1, 1.0)
        gate = H.ConformalRiskGate.calibrate(ok, 0.6, 1.0)
        for c in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(H.CalibrationError):
                gate.decide(c)

    def test_fails_closed_without_sample_support(self):
        empty = H.ConformalRiskGate.calibrate([], 0.1, 1.0)
        self.assertTrue(empty.always_escalates() and empty.n == 0)
        for n in range(1, 9):  # B/(n+1) > alpha
            g = H.ConformalRiskGate.calibrate([(0.99, 0.0)] * n, 0.1, 1.0)
            self.assertEqual(g.threshold, math.inf)
            for c in (0.0, 0.5, 0.99, 1.0, sys.float_info.max):
                self.assertEqual(g.decide(c), H.ESCALATE_TO_HELD)
        g = H.ConformalRiskGate.calibrate([(0.99, 0.0)] * 9, 0.1, 1.0)
        self.assertEqual(g.threshold, 0.99)
        self.assertEqual(g.decide(0.99), H.AUTO_SETTLE)
        self.assertEqual(g.decide(0.98), H.ESCALATE_TO_HELD)
        self.assertTrue(H.ConformalRiskGate.calibrate([(0.99, 0.0)] * 18, 0.1, 2.0).always_escalates())
        risky = [(i / 50.0, 1.0) for i in range(50)]
        self.assertTrue(H.ConformalRiskGate.calibrate(risky, 0.01, 1.0).always_escalates())

    def test_hand_computed_ties_and_brute_force(self):
        samples = [(i / 20.0, 0.0) for i in range(19)]
        for i in (18, 15, 12, 9, 6):
            samples[i] = (samples[i][0], 1.0)
        g = H.ConformalRiskGate.calibrate(samples, 0.2, 1.0)
        self.assertEqual(g.threshold, 0.5)
        self.assertEqual(g.decide(0.49), H.ESCALATE_TO_HELD)
        close(self, g.upper_bound(), (3.0 + 1.0) / 20.0, 1e-15)
        tied = [(0.9, 0.0), (0.9, 0.0), (0.5, 0.6), (0.5, 0.6), (0.5, 0.0)] + [(0.1, 0.0)] * 4
        self.assertEqual(H.ConformalRiskGate.calibrate(tied, 0.2, 1.0).threshold, 0.9)
        self.assertEqual(H.ConformalRiskGate.calibrate(tied, 0.25, 1.0).threshold, 0.1)
        rng = SplitMix64(0xC0F0000000000001)
        for _ in range(1500):
            n = rng.next() % 40
            b = [0.5, 1.0, 3.0][rng.next() % 3]
            alpha = 0.02 + 0.5 * rng.unit()
            s = []
            for _ in range(n):
                c = math.floor(rng.unit() * 8.0) / 8.0
                u = rng.unit()
                s.append((c, b * u * u * u))
            g = H.ConformalRiskGate.calibrate(s, alpha, b)
            self.assertEqual(g.threshold, brute_force_threshold(s, alpha, b))
            self.assertEqual(H.ConformalRiskGate.calibrate(s[::-1], alpha, b).threshold, g.threshold)
            if not g.always_escalates():
                # Exact finite-sample inequality at the chosen threshold.
                self.assertLessEqual(g.upper_bound(), alpha)

    def test_split_conformal_quantile_boundaries(self):
        for a in (0.0, 1.0, -0.1, 1.5, float("nan"), float("inf")):
            with self.assertRaises(H.CalibrationError):
                H.split_conformal_quantile([1.0, 2.0], a)
        with self.assertRaises(H.CalibrationError):
            H.split_conformal_quantile([1.0, float("nan")], 0.5)
        self.assertEqual(H.split_conformal_quantile([], 0.5), math.inf)
        scores = [0.9, 0.1, 0.5, 0.3, 0.7, 0.2, 0.8, 0.4, 0.6]
        for a, exp in ((0.5, 0.5), (0.25, 0.8), (0.125, 0.9), (0.0625, math.inf), (0.75, 0.3), (0.999, 0.1)):
            self.assertEqual(H.split_conformal_quantile(scores, a), exp, a)
        self.assertEqual(H.split_conformal_quantile([1.0] * 15, 0.0625), 1.0)
        self.assertEqual(H.split_conformal_quantile([1.0] * 14, 0.0625), math.inf)
        self.assertEqual(H.split_conformal_quantile([3.0], 0.5), 3.0)
        self.assertEqual(H.split_conformal_quantile([3.0], 0.25), math.inf)
        self.assertEqual(H.split_conformal_quantile([5.0, 1.0, 4.0, 2.0, 3.0, 9.0, 8.0, 7.0, 6.0], 0.5), 5.0)


class BibaLatticeTest(unittest.TestCase):
    def test_order_and_sinks(self):
        L = H.IntegrityLevel
        self.assertEqual([l.as_str() for l in sorted(L)],
                         ["untrusted_prose", "code_comment", "repo_code", "owner_policy", "compiler_ast"])
        S = H.IntegritySink
        self.assertEqual(S.ASSERT_CLAIM.min_integrity(), L.REPO_CODE)
        self.assertEqual(S.TOOL_DISPATCH_ARGS.min_integrity(), L.OWNER_POLICY)
        self.assertEqual(S.CUTOVER_ACTION.min_integrity(), L.COMPILER_AST)
        self.assertEqual(S.CUTOVER_ACTION.min_endorsable_source(), L.OWNER_POLICY)

    def test_check_flow(self):
        L, S = H.IntegrityLevel, H.IntegritySink
        H.IntegritySignal(L.REPO_CODE).check_flow(S.ASSERT_CLAIM)
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.CODE_COMMENT).check_flow(S.ASSERT_CLAIM)
        with self.assertRaises(H.IntegrityViolation):  # hearsay capped
            H.IntegritySignal(L.REPO_CODE, hearsay=True).check_flow(S.ASSERT_CLAIM)
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.COMPILER_AST, quarantined_grade=True).check_flow(S.ASSERT_CLAIM)
        good = H.Endorsement(
            L.CODE_COMMENT,
            L.REPO_CODE,
            verified=True,
            policy_authority=L.OWNER_POLICY,
            verifier_id="marain/host-verifier",
            evidence_hash="sha256:0123456789abcdef",
        )
        H.IntegritySignal(L.CODE_COMMENT, endorsement=good).check_flow(S.ASSERT_CLAIM)
        unverified = H.Endorsement(
            L.CODE_COMMENT,
            L.REPO_CODE,
            verified=False,
            policy_authority=L.OWNER_POLICY,
            verifier_id="marain/host-verifier",
            evidence_hash="sha256:0123456789abcdef",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.CODE_COMMENT, endorsement=unverified).check_flow(S.ASSERT_CLAIM)
        mismatch = H.Endorsement(
            L.UNTRUSTED_PROSE,
            L.REPO_CODE,
            verified=True,
            policy_authority=L.OWNER_POLICY,
            verifier_id="marain/host-verifier",
            evidence_hash="sha256:0123456789abcdef",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.CODE_COMMENT, endorsement=mismatch).check_flow(S.ASSERT_CLAIM)
        # Missing policy_authority, policy_authority < OWNER_POLICY, or <= endorsed_from all fail closed.
        missing_auth = H.Endorsement(
            L.UNTRUSTED_PROSE,
            L.OWNER_POLICY,
            verified=True,
            policy_authority=None,
            verifier_id="marain/host-verifier",
            evidence_hash="sha256:0123456789abcdef",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.UNTRUSTED_PROSE, endorsement=missing_auth).check_flow(S.VOW_VERDICT)
        low_auth = H.Endorsement(
            L.UNTRUSTED_PROSE,
            L.REPO_CODE,
            verified=True,
            policy_authority=L.REPO_CODE,
            verifier_id="marain/host-verifier",
            evidence_hash="sha256:0123456789abcdef",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.UNTRUSTED_PROSE, endorsement=low_auth).check_flow(S.ASSERT_CLAIM)
        # Missing/invalid verifier_id or hash pin fail closed even if verified=True.
        bad_vid = H.Endorsement(
            L.CODE_COMMENT, L.REPO_CODE, verified=True, policy_authority=L.OWNER_POLICY,
            verifier_id="bad verifier with spaces", evidence_hash="sha256:0123456789abcdef",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.CODE_COMMENT, endorsement=bad_vid).check_flow(S.ASSERT_CLAIM)
        bad_pin = H.Endorsement(
            L.CODE_COMMENT, L.REPO_CODE, verified=True, policy_authority=L.OWNER_POLICY,
            verifier_id="marain/host-verifier", evidence_hash="not-a-hash",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.CODE_COMMENT, endorsement=bad_pin).check_flow(S.ASSERT_CLAIM)
        # Cutover: endorsed data must be intrinsically >= OwnerPolicy and the authority CompilerAst.
        cut = H.Endorsement(
            L.REPO_CODE, L.COMPILER_AST, verified=True, policy_authority=L.COMPILER_AST,
            verifier_id="marain/cutover", evidence_hash="blake3:deadbeef01234567",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.REPO_CODE, endorsement=cut).check_flow(S.CUTOVER_ACTION)
        weak_auth = H.Endorsement(
            L.OWNER_POLICY, L.COMPILER_AST, verified=True, policy_authority=L.OWNER_POLICY,
            verifier_id="marain/cutover", evidence_hash="blake3:deadbeef01234567",
        )
        with self.assertRaises(H.IntegrityViolation):
            H.IntegritySignal(L.OWNER_POLICY, endorsement=weak_auth).check_flow(S.CUTOVER_ACTION)
        ok = H.Endorsement(
            L.OWNER_POLICY, L.COMPILER_AST, verified=True, policy_authority=L.COMPILER_AST,
            verifier_id="marain/cutover", evidence_hash="blake3:deadbeef01234567",
        )
        H.IntegritySignal(L.OWNER_POLICY, endorsement=ok).check_flow(S.CUTOVER_ACTION)

    def test_parse_integrity_signal_rejects_client_verified_forgery_pocs(self):
        # Grok P0 PoC #1: vow_verdict client endorsement forgery with missing policy_authority.
        vow_poc = {
            "action_class": "vow_verdict",
            "integrity": "untrusted_prose",
            "endorsement": {
                "endorsed_from": "untrusted_prose",
                "endorsed_to": "owner_policy",
                "verified": True,
            },
        }
        sig1 = H.parse_integrity_signal(vow_poc)
        self.assertFalse(sig1.endorsement.verified)
        self.assertIsNone(sig1.endorsement.policy_authority)
        with self.assertRaises(H.IntegrityViolation):
            sig1.check_flow(H.IntegritySink.VOW_VERDICT)

        # Grok P0 PoC #2: cutover_action client endorsement forgery.
        cutover_poc = {
            "action_class": "cutover_action",
            "integrity": "owner_policy",
            "endorsement": {
                "endorsed_from": "owner_policy",
                "endorsed_to": "compiler_ast",
                "policy_authority": "compiler_ast",
                "verified": True,
            },
        }
        sig2 = H.parse_integrity_signal(cutover_poc)
        self.assertFalse(sig2.endorsement.verified)
        with self.assertRaises(H.IntegrityViolation):
            sig2.check_flow(H.IntegritySink.CUTOVER_ACTION)

        # Even with valid verifier_id + evidence_hash in JSON, untrusted JSON without host registry fails closed.
        unregistered = {
            "action_class": "vow_verdict",
            "integrity": "untrusted_prose",
            "endorsement": {
                "endorsed_from": "untrusted_prose",
                "endorsed_to": "owner_policy",
                "policy_authority": "owner_policy",
                "verifier_id": "owner/approval",
                "evidence_hash": "sha256:0123456789abcdef",
                "verified": True,
            },
        }
        with self.assertRaises(H.IntegrityViolation):
            H.parse_integrity_signal(unregistered).check_flow(H.IntegritySink.VOW_VERDICT)

        # With an explicit host verifier registry matching the pin, valid endorsement passes.
        reg = H.HostVerifierRegistry([("owner/approval", "sha256:0123456789abcdef")])
        sig_ok = H.parse_integrity_signal(unregistered, endorsement_verifier=reg)
        self.assertTrue(sig_ok.endorsement.verified)
        self.assertEqual(sig_ok.check_flow(H.IntegritySink.VOW_VERDICT), H.IntegrityLevel.OWNER_POLICY)


# --- Router ------------------------------------------------------------------------------------


class FakeOllama:
    def __init__(self, models=("native-marain-coder-3b:latest", "native-marain-coder-7b:latest"), down=False,
                 gen_fail=()):
        self.models = list(models)
        self.down = down
        self.gen_fail = set(gen_fail)
        self.generated = []

    def tags(self):
        if self.down:
            raise ConnectionRefusedError("connection refused")
        return list(self.models)

    def generate(self, model, prompt, num_predict):
        if model in self.gen_fail:
            raise TimeoutError("timed out")
        self.generated.append(model)
        return {"model": model, "response": f"echo:{prompt}", "eval_count": 3, "total_duration_ns": 1}


class RouterTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homeostat-test-")
        self.addCleanup(self.tmp.cleanup)
        self.state_path = os.path.join(self.tmp.name, "state", "homeostat.json")
        self.tmp_frac = 0.03
        self.ollama = FakeOllama()
        self.lease = (True, "fake lease")

    def make(self, **kw):
        cfg = H.HomeostatConfig(state_path=self.state_path, **kw)
        return H.Homeostat(cfg, tmp_usage_fn=lambda: self.tmp_frac, ollama=self.ollama,
                           colab_lease_fn=lambda: self.lease)

    @staticmethod
    def clean_task(**extra):
        t = {"task_id": "t1", "confidence": 0.95, "integrity": "repo_code", "action_class": "assert_claim",
             "omitted_peers": 0, "quarantined": 0, "prompt": "2+2?"}
        t.update(extra)
        return t

    @staticmethod
    def calibrate(hs, tier, n=30, conf=0.95, miss_every=0):
        for i in range(n):
            miss = bool(miss_every) and i % miss_every == 0
            hs.record_outcome({"tier": tier, "confidence": conf, "miss": miss})

    def reasons(self, res, tier):
        return next(e for e in res["trace"] if e["tier"] == tier)["reasons"]


class RouterFailClosedTest(RouterTestBase):
    def test_uncalibrated_escalates_to_tier4(self):
        hs = self.make()
        res = hs.route(self.clean_task())
        self.assertEqual(res["tier"], H.TIER4)
        self.assertFalse(res["auto_settle"])
        self.assertIn(H.CONFORMAL_UNCALIBRATED, res["escalation_reasons"])
        self.assertIn(H.CONFORMAL_UNCALIBRATED, self.reasons(res, H.TIER1))
        self.assertEqual(res["colab_spend_cu"], 0.0)

    def test_small_n_risk_bound_escalates(self):
        hs = self.make()  # alpha=0.1, B=1 -> needs n >= 9
        self.calibrate(hs, H.TIER1, n=8)
        res = hs.route(self.clean_task())
        self.assertIn(H.CONFORMAL_RISK_EXCEEDED, self.reasons(res, H.TIER1))
        self.assertEqual(res["tier"], H.TIER4)
        hs.record_outcome({"tier": H.TIER1, "confidence": 0.95, "miss": False})
        res = hs.route(self.clean_task())
        self.assertEqual(res["tier"], H.TIER1)
        self.assertTrue(res["auto_settle"])

    def test_below_threshold_and_missing_confidence(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=20, conf=0.9)
        self.assertIn(H.CONFORMAL_BELOW_THRESHOLD, self.reasons(hs.route(self.clean_task(confidence=0.5)), H.TIER1))
        t = self.clean_task()
        del t["confidence"]
        self.assertIn(H.CONFIDENCE_MISSING, self.reasons(hs.route(t), H.TIER1))

    def test_ladder_prefers_cheapest_admissible(self):
        reg = H.HostVerifierRegistry([("marain/vitrify", "sha256:abcdef0123456789")])
        hs = self.make()
        hs.endorsement_verifier = reg
        for tier in (H.TIER1, H.TIER2):
            self.calibrate(hs, tier)
        self.assertEqual(hs.route(self.clean_task())["tier"], H.TIER1)
        self.assertEqual(hs.route(self.clean_task(exclude_tiers=[H.TIER1]))["tier"], H.TIER2)
        self.calibrate(hs, H.TIER0)
        vit = self.clean_task(
            vitrified={"output": "4"},
            integrity="code_comment",
            endorsement={
                "endorsed_from": "code_comment",
                "endorsed_to": "repo_code",
                "policy_authority": "owner_policy",
                "verifier_id": "marain/vitrify",
                "evidence_hash": "sha256:abcdef0123456789",
            },
        )
        res = hs.route(vit, execute=True)
        self.assertEqual(res["tier"], H.TIER0)
        self.assertEqual(res["execution"], {"ok": True, "tier": H.TIER0, "tokens": 0, "output": "4"})
        # Without endorsement tier0 refuses (Biba endorsement required), tier1 serves.
        res = hs.route(self.clean_task(vitrified={"output": "4"}))
        self.assertIn(H.BIBA_UNENDORSED, self.reasons(res, H.TIER0))
        self.assertEqual(res["tier"], H.TIER1)

    def test_strain_drift_throttles_tier(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=40)  # clean baseline
        self.assertEqual(hs.route(self.clean_task())["tier"], H.TIER1)
        # Inject a miss-rate shift (mu0=0.1, lambda=4: each miss multiplies R by 4.6).
        alarmed_at = None
        for i in range(10):
            out = hs.record_outcome({"tier": H.TIER1, "confidence": 0.95, "miss": i % 5 != 4})
            if out["step"]["ecusum_alarm"] and alarmed_at is None:
                alarmed_at = i
        self.assertIsNotNone(alarmed_at)
        st = hs.status()["tiers"][H.TIER1]
        self.assertTrue(st["strain"]["alert"])
        self.assertGreaterEqual(st["strain"]["score"], 1.0 - 0.05)
        res = hs.route(self.clean_task(confidence=0.999))
        self.assertIn(H.STRAIN_ALERT, self.reasons(res, H.TIER1))
        self.assertNotEqual(res["tier"], H.TIER1)

    def test_epistemic_signals_escalate(self):
        hs = self.make()
        for t in (H.TIER0, H.TIER1, H.TIER2):
            self.calibrate(hs, t)
        for extra, code in (({"omitted_peers": 2}, H.OMITTED_PEERS), ({"quarantined": 1}, H.QUARANTINED),
                            ({"epistemic": {"omitted_peers": 0, "quarantined": 3}}, H.QUARANTINED)):
            res = hs.route(self.clean_task(**extra, allow_colab=True, cu_remaining=100.0))
            self.assertEqual(res["tier"], H.TIER4, extra)
            self.assertIn(code, res["escalation_reasons"])
            for tier in (H.TIER0, H.TIER1, H.TIER2, H.TIER3):
                self.assertIn(code, self.reasons(res, tier))
        with self.assertRaises(ValueError):
            hs.route(self.clean_task(omitted_peers=-1))

    def test_biba_mismatch_rejected(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1)
        res = hs.route(self.clean_task(integrity="code_comment"))
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.BIBA_INSUFFICIENT, res["escalation_reasons"])
        res = hs.route(self.clean_task(integrity="repo_code", action_class="tool_dispatch_args"))
        self.assertIn(H.BIBA_INSUFFICIENT, res["escalation_reasons"])
        res = hs.route(self.clean_task(hearsay=True))
        self.assertIn(H.BIBA_INSUFFICIENT, res["escalation_reasons"])
        t = self.clean_task()
        del t["integrity"]  # default untrusted_prose: fail closed
        self.assertIn(H.BIBA_INSUFFICIENT, hs.route(t)["escalation_reasons"])
        with self.assertRaises(ValueError):
            hs.route(self.clean_task(integrity="root"))
        with self.assertRaises(ValueError):
            hs.route(self.clean_task(action_class="launch_missiles"))

    def test_tmp_high_veto(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1)
        self.tmp_frac = 0.80
        res = hs.route(self.clean_task())
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.TMP_HIGH, res["escalation_reasons"])
        self.tmp_frac = 0.7999
        self.assertEqual(hs.route(self.clean_task())["tier"], H.TIER1)

        def boom():
            raise OSError("statvfs failed")

        hs.tmp_usage_fn = boom
        self.assertIn(H.TMP_UNKNOWN, hs.route(self.clean_task())["escalation_reasons"])

    def test_real_tmp_probe_uses_shutil(self):
        frac = H.disk_usage_fraction(self.tmp.name)
        self.assertTrue(0.0 <= frac <= 1.0)

    def test_colab_requires_permission_cu_and_lease(self):
        self.ollama.down = True
        hs = self.make(allow_colab=True, cu_reserve_floor=2.0, cu_estimate=1.0)
        base = self.clean_task()
        res = hs.route(base)
        self.assertIn(H.COLAB_NOT_PERMITTED, self.reasons(res, H.TIER3))
        res = hs.route(dict(base, allow_colab=True))
        self.assertIn(H.CU_BUDGET_UNKNOWN, self.reasons(res, H.TIER3))
        res = hs.route(dict(base, allow_colab=True, cu_remaining=2.5))
        self.assertIn(H.CU_RESERVE_EXHAUSTED, self.reasons(res, H.TIER3))
        self.assertEqual(res["tier"], H.TIER4)
        # Caller cannot lower the policy floor.
        res = hs.route(dict(base, allow_colab=True, cu_remaining=2.5, cu_reserve_floor=0.0))
        self.assertIn(H.CU_RESERVE_EXHAUSTED, self.reasons(res, H.TIER3))
        res = hs.route(dict(base, allow_colab=True, cu_remaining=10.0), execute=True)
        self.assertEqual(res["tier"], H.TIER3)
        self.assertTrue(res["execution"]["dry_run"])
        self.assertEqual(res["execution"]["colab_spend_cu"], 0.0)
        self.lease = (False, "broker stopped")
        res = hs.route(dict(base, allow_colab=True, cu_remaining=10.0))
        self.assertIn(H.COLAB_LEASE_UNAVAILABLE, self.reasons(res, H.TIER3))
        # Policy off overrides caller permission.
        hs2 = self.make(allow_colab=False)
        self.lease = (True, "ok")
        res = hs2.route(dict(base, allow_colab=True, cu_remaining=10.0))
        self.assertIn(H.COLAB_NOT_PERMITTED, self.reasons(res, H.TIER3))

    def test_ollama_unreachable_and_model_missing(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1)
        self.calibrate(hs, H.TIER2)
        self.ollama.down = True
        res = hs.route(self.clean_task())
        self.assertIn(H.OLLAMA_UNREACHABLE, self.reasons(res, H.TIER1))
        self.assertEqual(res["tier"], H.TIER4)
        self.ollama.down = False
        self.ollama.models = ["native-marain-coder-7b:latest"]
        res = hs.route(self.clean_task())
        self.assertIn(H.MODEL_NOT_LOADED, self.reasons(res, H.TIER1))
        self.assertEqual(res["tier"], H.TIER2)

    def test_execution_failure_escalates_to_next_tier(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1)
        self.calibrate(hs, H.TIER2)
        self.ollama.gen_fail = {"native-marain-coder-3b"}
        res = hs.route(self.clean_task(), execute=True)
        self.assertEqual(res["tier"], H.TIER2)
        self.assertEqual(self.reasons(res, H.TIER1), [H.TIER_UNAVAILABLE, H.EXECUTION_FAILED])
        self.assertEqual(res["execution"]["response"], "echo:2+2?")

    def test_ollama_probe_timeout_is_bounded(self):
        # A listener that accepts into the backlog but never answers.
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        self.addCleanup(sock.close)
        port = sock.getsockname()[1]
        cfg = H.HomeostatConfig(state_path=self.state_path, ollama_url=f"http://127.0.0.1:{port}",
                                probe_timeout=0.3)
        hs = H.Homeostat(cfg, tmp_usage_fn=lambda: 0.01)
        self.calibrate(hs, H.TIER1)
        t0 = time.monotonic()
        res = hs.route(self.clean_task())
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.OLLAMA_UNREACHABLE, self.reasons(res, H.TIER1))
        self.assertIn("timed out", res["ollama"]["error"].lower())

    def test_outcome_validation(self):
        hs = self.make()
        for bad in ({"tier": "tier9", "confidence": 0.5, "miss": True},
                    {"tier": H.TIER4, "confidence": 0.5, "miss": True},
                    {"tier": H.TIER1, "confidence": float("nan"), "miss": True},
                    {"tier": H.TIER1, "confidence": 0.5},
                    {"tier": H.TIER1, "confidence": 0.5, "loss": 1.5}):
            with self.assertRaises(ValueError):
                hs.record_outcome(bad)
        out = hs.record_outcome({"tier": H.TIER1, "confidence": 0.9, "correct": True, "wager": 0.8, "tau": 0.5})
        close(self, out["brier_score"], 0.84, 1e-12)
        out = hs.record_outcome({"tier": H.TIER1, "confidence": 0.9, "correct": False, "wager": 0.8, "tau": 0.5})
        close(self, out["brier_score"], -1.56, 1e-12)
        with self.assertRaises(H.CalibrationError):
            H.HomeostatConfig(state_path=self.state_path, mu0=0.1, fixed_lambda=10.0)  # lambda >= 1/mu0


class PersistenceTest(RouterTestBase):
    def test_atomic_state_survives_restart_and_crash_debris(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=12, miss_every=6)
        hs.route(self.clean_task())
        before = hs.snapshot()
        # Simulate a crash mid-write: a stray temp file must not affect recovery.
        parent = Path(self.state_path).parent
        (parent / ".homeostat.json.crash.tmp").write_text("{garbage")
        hs2 = self.make()
        after = hs2.snapshot()
        self.assertEqual(after, before)
        self.assertEqual(len(after["tiers"][H.TIER1]["history"]), 12)
        self.assertEqual(after["route_count"], 1)
        m1 = H.EValueMonitor.from_dict(before["tiers"][H.TIER1]["monitor"])
        self.assertEqual(m1.observations, 12)
        # No leftover temp files from our own writes.
        leftovers = [p.name for p in parent.iterdir() if p.name.endswith(".tmp") and "crash" not in p.name]
        self.assertEqual(leftovers, [])
        # The file on disk is complete, valid JSON.
        json.loads(Path(self.state_path).read_text())

    def test_failed_write_leaves_previous_state(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=3)
        good = Path(self.state_path).read_bytes()
        orig = H.os.replace

        def failing_replace(a, b):
            raise OSError("disk full")

        H.os.replace = failing_replace
        try:
            with self.assertRaises(OSError):
                hs.record_outcome({"tier": H.TIER1, "confidence": 0.9, "miss": False})
        finally:
            H.os.replace = orig
        self.assertEqual(Path(self.state_path).read_bytes(), good)
        self.assertEqual([p for p in Path(self.state_path).parent.iterdir() if p.suffix == ".tmp"], [])

    def test_concurrent_writers_lose_no_updates(self):
        n_threads, per = 6, 15
        errors = []

        def worker(i):
            try:
                hs = self.make()  # separate instances -> cross-instance flock
                for _ in range(per):
                    hs.record_outcome({"tier": H.TIER2, "confidence": 0.5 + i / 100, "miss": False})
                    hs.route(self.clean_task())
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        snap = self.make().snapshot()
        self.assertEqual(snap["outcome_count"], n_threads * per)
        self.assertEqual(snap["route_count"], n_threads * per)
        self.assertEqual(H.EValueMonitor.from_dict(snap["tiers"][H.TIER2]["monitor"]).observations, n_threads * per)

    def test_slow_execution_does_not_hold_state_lock(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1)
        started, release = threading.Event(), threading.Event()
        orig = self.ollama.generate

        def slow_generate(model, prompt, num_predict):
            started.set()
            release.wait(10)
            return orig(model, prompt, num_predict)

        self.ollama.generate = slow_generate
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("res", hs.route(self.clean_task(), execute=True)))
        t.start()
        self.assertTrue(started.wait(5))
        t0 = time.monotonic()
        self.make().record_outcome({"tier": H.TIER2, "confidence": 0.9, "miss": False})
        self.assertLess(time.monotonic() - t0, 2.0)
        release.set()
        t.join(10)
        self.assertEqual(box["res"]["tier"], H.TIER1)

    def test_monitor_param_change_rebuilds_from_history(self):
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=10, miss_every=3)
        hs2 = self.make(fixed_lambda=2.0)
        mon = H.EValueMonitor.from_dict(hs2.snapshot()["tiers"][H.TIER1]["monitor"])
        ref = H.HomeostatConfig(state_path=self.state_path, fixed_lambda=2.0).make_monitor(H.TIER1)
        for i in range(10):
            ref.observe(1.0 if i % 3 == 0 else 0.0)
        self.assertEqual(mon.to_dict(), ref.to_dict())

    def test_monitor_param_change_preserves_cumulative_alarms_after_history_truncation(self):
        # Grok P2: history truncation past history_max must NOT erase earlier alarms on param change.
        hs = self.make(history_max=20)
        # First 5 misses trip martingale alarm; followed by 20 clean outcomes that evict the misses from history.
        for _ in range(5):
            hs.record_outcome({"tier": H.TIER1, "confidence": 0.95, "miss": True})
        for _ in range(20):
            hs.record_outcome({"tier": H.TIER1, "confidence": 0.95, "miss": False})
        before = H.EValueMonitor.from_dict(hs.snapshot()["tiers"][H.TIER1]["monitor"])
        self.assertEqual(before.observations, 25)
        self.assertIsNotNone(before.first_martingale_alarm)
        self.assertIsNotNone(before.first_ecusum_alarm)
        # Reload with different mu0: cumulative observations and alarms must be preserved.
        hs2 = self.make(history_max=20, mu0=0.12)
        after = H.EValueMonitor.from_dict(hs2.snapshot()["tiers"][H.TIER1]["monitor"])
        self.assertEqual(after.observations, 25)
        self.assertEqual(after.first_martingale_alarm, before.first_martingale_alarm)
        self.assertEqual(after.first_ecusum_alarm, before.first_ecusum_alarm)
        self.assertEqual(after.log_wealth, before.log_wealth)
        self.assertEqual(after.log_ecusum, before.log_ecusum)
        self.assertEqual(after.mu0, 0.12)

    def test_route_rechecks_live_admissibility_against_interleaved_strain_alert(self):
        # Grok P2: an interleaved outcome tripping STRAIN_ALERT during route() execution
        # must escalate to tier4 instead of persisting a stale auto-settle.
        hs = self.make()
        self.calibrate(hs, H.TIER1, n=25)
        started, release = threading.Event(), threading.Event()
        orig = self.ollama.generate

        def slow_generate(*args, **kwargs):
            started.set()
            release.wait(5)
            return orig(*args, **kwargs)

        self.ollama.generate = slow_generate
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("res", hs.route(self.clean_task(), execute=True)))
        t.start()
        self.assertTrue(started.wait(5))
        # Interleave consecutive misses on TIER1 to trip STRAIN_ALERT before route() commits ledger.
        for _ in range(4):
            hs.record_outcome({"tier": H.TIER1, "confidence": 0.95, "miss": True})
        release.set()
        t.join(10)
        res = box["res"]
        self.assertEqual(res["tier"], H.TIER4)
        self.assertFalse(res["auto_settle"])
        self.assertIsNone(res["execution"])
        self.assertIn(H.STRAIN_ALERT, res["escalation_reasons"])
        ledger = hs.snapshot()["ledger"]
        self.assertEqual(ledger[-1]["tier"], H.TIER4)
        self.assertFalse(ledger[-1]["executed"])


# --- HTTP + CLI integration through bin/gpu-broker ------------------------------------------------


class MockServer:
    def __init__(self, fn):
        self.fn = fn
        parent = self

        class _H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                return

            def _go(self, method):
                n = int(self.headers.get("Content-Length", "0") or "0")
                body = self.rfile.read(n) if n else b""
                code, obj = parent.fn(method, self.path, body)
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._go("GET")

            def do_POST(self):
                self._go("POST")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def mock_ollama(method, path, body):
    if path == "/api/tags":
        return 200, {"models": [{"name": "native-marain-coder-3b:latest"}, {"name": "native-marain-coder-7b:latest"}]}
    if path == "/v1/models":
        return 200, {"data": [{"id": "native-marain-coder-3b:latest"}]}
    if path == "/api/generate":
        req = json.loads(body)
        return 200, {"model": req["model"], "response": "4", "eval_count": 1, "total_duration": 10}
    if path == "/v1/chat/completions":
        return 200, {"choices": [{"message": {"content": "ok"}}]}
    return 404, {"error": "nope"}


def http_json(method, url, payload=None, timeout=10):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        finally:
            exc.close()


class BrokerHomeostatHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homeostat-http-")
        self.addCleanup(self.tmp.cleanup)
        self.upstream = MockServer(mock_ollama).__enter__()
        self.addCleanup(self.upstream.__exit__)
        self.state = gpu_broker.BrokerState(session="test-session", upstream=self.upstream.url,
                                            max_minutes=60.0, max_cu=10.0,
                                            stop_fn=lambda s: None, retry_backoff_secs=0.0)
        self.state.refresh_loaded_models()
        cfg = H.HomeostatConfig(state_path=os.path.join(self.tmp.name, "hs.json"), ollama_url=self.upstream.url,
                                allow_colab=True)
        self.hs = H.Homeostat(cfg, tmp_usage_fn=lambda: 0.02, colab_lease_fn=self.state.colab_lease_available)
        self.broker = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(self.state, self.hs))
        self.url = f"http://127.0.0.1:{self.broker.server_address[1]}"
        t = threading.Thread(target=self.broker.serve_forever, daemon=True)
        t.start()

        def stop():
            self.broker.shutdown()
            self.broker.server_close()
            t.join(timeout=5)

        self.addCleanup(stop)

    def test_status_route_outcome_and_existing_lease_routes(self):
        code, st = http_json("GET", f"{self.url}/v1/homeostat/status")
        self.assertEqual(code, 200)
        self.assertEqual(set(st["tiers"]), set(H.CALIBRATED_TIERS))
        self.assertEqual(st["tiers"][H.TIER1]["conformal"]["n"], 0)
        self.assertTrue(st["ollama"]["reachable"])
        self.assertTrue(st["ollama"]["models"][H.TIER1]["present"])
        self.assertEqual(st["vitals"]["tmp"]["percent"], 2.0)
        self.assertEqual(st["colab"]["colab_spend_cu"], 0.0)
        self.assertTrue(st["colab"]["lease_available"])  # primary colab-kind mock is healthy

        task = {"task_id": "h1", "confidence": 0.97, "integrity": "repo_code", "prompt": "2+2?"}
        code, res = http_json("POST", f"{self.url}/v1/route", task)
        self.assertEqual((code, res["tier"]), (200, H.TIER4))
        self.assertIn(H.CONFORMAL_UNCALIBRATED, res["escalation_reasons"])

        for i in range(12):
            code, out = http_json("POST", f"{self.url}/v1/homeostat/outcome",
                                  {"tier": H.TIER1, "confidence": 0.97, "correct": True, "route_id": res["route_id"]})
            self.assertEqual(code, 200)
        self.assertEqual(out["tier_state"]["conformal"]["n"], 12)
        code, res = http_json("POST", f"{self.url}/v1/route", dict(task, execute=True))
        self.assertEqual((code, res["tier"]), (200, H.TIER1))
        self.assertEqual(res["execution"]["response"], "4")
        self.assertEqual(res["colab_spend_cu"], 0.0)

        code, st = http_json("GET", f"{self.url}/v1/homeostat/status")
        t1 = st["tiers"][H.TIER1]
        self.assertEqual(t1["conformal"]["n"], 12)
        self.assertEqual(t1["conformal"]["threshold"], 0.97)
        close(self, t1["conformal"]["upper_risk_bound"], 1.0 / 13.0, 1e-15)
        self.assertEqual(st["route_count"], 2)

        # Fail-closed input handling.
        self.assertEqual(http_json("POST", f"{self.url}/v1/homeostat/outcome", {"tier": "x"})[0], 400)
        code, err = http_json("POST", f"{self.url}/v1/homeostat/outcome",
                              {"tier": H.TIER1, "confidence": 0.5, "loss": 7})
        self.assertEqual((code, err["error_kind"]), (400, H.E_INVALID_CALIBRATION))
        req = urllib.request.Request(f"{self.url}/v1/route", data=b"[1,2]", method="POST",
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(cm.exception.code, 400)
        cm.exception.close()

        # Homeostat routes never create leases or count as GPU activity.
        self.assertEqual(self.state.status_dict()["active_leases"], [])
        self.assertEqual(self.state.total_requests, 0)

        # Existing broker routes are untouched.
        code, lease = http_json("POST", f"{self.url}/lease", {"owner": "a", "model": "native-marain-coder-3b:latest"})
        self.assertEqual((code, lease["status"]), (200, "active"))
        code, hb = http_json("POST", f"{self.url}/lease/{lease['lease_id']}/heartbeat", {})
        self.assertEqual(code, 200)
        code, rel = http_json("DELETE", f"{self.url}/lease/{lease['lease_id']}")
        self.assertEqual((code, rel["released"]), (200, True))
        code, models = http_json("GET", f"{self.url}/v1/models")
        self.assertEqual(code, 200)
        code, chat = http_json("POST", f"{self.url}/v1/chat/completions",
                               {"model": "native-marain-coder-3b:latest", "messages": []})
        self.assertEqual((code, chat["choices"][0]["message"]["content"]), (200, "ok"))
        self.assertEqual(http_json("GET", f"{self.url}/health")[0], 200)
        self.assertEqual(http_json("GET", f"{self.url}/status")[0], 200)

    def test_tier3_lease_gate_follows_broker_state(self):
        self.hs.ollama = FakeOllama(down=True)
        task = {"confidence": 0.9, "integrity": "repo_code", "allow_colab": True, "cu_remaining": 50.0}
        code, res = http_json("POST", f"{self.url}/v1/route", dict(task, execute=True))
        self.assertEqual(res["tier"], H.TIER3)
        self.assertTrue(res["execution"]["dry_run"])
        with self.state.lock:
            self.state.stopped = True
        code, res = http_json("POST", f"{self.url}/v1/route", task)
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.COLAB_LEASE_UNAVAILABLE, res["escalation_reasons"])

    def test_http_v1_route_rejects_grok_endorsement_forgery_pocs(self):
        # Calibrate TIER1 so an accepted Biba check would otherwise auto-settle.
        for _ in range(12):
            code, _ = http_json(
                "POST", f"{self.url}/v1/homeostat/outcome",
                {"tier": H.TIER1, "confidence": 0.97, "correct": True},
            )
            self.assertEqual(code, 200)
        # Grok P0 PoC #1: vow_verdict forgery with verified=true and omitted policy_authority.
        vow_poc = {
            "action_class": "vow_verdict",
            "integrity": "untrusted_prose",
            "confidence": 0.97,
            "endorsement": {
                "endorsed_from": "untrusted_prose",
                "endorsed_to": "owner_policy",
                "verified": True,
            },
        }
        code, res = http_json("POST", f"{self.url}/v1/route", vow_poc)
        self.assertEqual(code, 200)
        self.assertFalse(res["biba"]["ok"])
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.BIBA_INSUFFICIENT, res["escalation_reasons"])

        # Grok P0 PoC #2: cutover_action forgery with verified=true.
        cutover_poc = {
            "action_class": "cutover_action",
            "integrity": "owner_policy",
            "confidence": 0.97,
            "endorsement": {
                "endorsed_from": "owner_policy",
                "endorsed_to": "compiler_ast",
                "policy_authority": "compiler_ast",
                "verified": True,
            },
        }
        code, res = http_json("POST", f"{self.url}/v1/route", cutover_poc)
        self.assertEqual(code, 200)
        self.assertFalse(res["biba"]["ok"])
        self.assertEqual(res["tier"], H.TIER4)
        self.assertIn(H.BIBA_INSUFFICIENT, res["escalation_reasons"])

    def test_http_body_cap_413_and_missing_content_length_411(self):
        import socket
        import urllib.parse

        parsed = urllib.parse.urlsplit(self.url)
        host, port = parsed.hostname, parsed.port

        def raw_http(req: bytes) -> str:
            with socket.create_connection((host, port), timeout=5) as sock:
                sock.sendall(req)
                chunks = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace")

        # 1) Content-Length: 2147483647 must return 413 immediately without waiting for body bytes.
        resp = raw_http(
            b"POST /v1/route HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 2147483647\r\n"
            b"Connection: close\r\n\r\n"
        )
        self.assertIn("413", resp.splitlines()[0])
        self.assertIn("payload_too_large", resp)

        # 2) Missing Content-Length on POST must return 411 (not substitute 0).
        resp = raw_http(
            b"POST /v1/route HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Connection: close\r\n\r\n"
        )
        self.assertIn("411", resp.splitlines()[0])
        self.assertIn("length_required", resp)


class GpuBrokerCliTest(unittest.TestCase):
    def test_homeostat_cli_local_mode(self):
        with tempfile.TemporaryDirectory(prefix="homeostat-cli-") as d, MockServer(mock_ollama) as up:
            state = os.path.join(d, "hs.json")
            env = dict(os.environ, HOMEOSTAT_TMP_PATH=d, HOMEOSTAT_ALLOW_COLAB="0", PYTHONDONTWRITEBYTECODE="1")
            env.pop("HOMEOSTAT_STATE", None)
            base = [sys.executable, str(BIN / "gpu-broker"), "homeostat"]
            common = ["--state", state, "--ollama-url", up.url]

            def run(*args, ok=True):
                p = subprocess.run(base + list(args), capture_output=True, text=True, env=env, timeout=60)
                if ok:
                    self.assertEqual(p.returncode, 0, p.stderr)
                    return json.loads(p.stdout)
                return p

            st = run("status", *common)
            self.assertTrue(st["ollama"]["reachable"])
            r = run("route", *common, "--confidence", "0.9", "--integrity", "repo_code")
            self.assertEqual(r["tier"], H.TIER4)
            for _ in range(10):
                run("outcome", *common, "--tier", H.TIER2, "--confidence", "0.9", "--correct")
            r = run("route", *common, "--json", json.dumps({"confidence": 0.9, "integrity": "repo_code",
                                                            "exclude_tiers": [H.TIER1]}))
            self.assertEqual(r["tier"], H.TIER2)
            p = run("outcome", *common, "--tier", "nope", "--confidence", "0.9", "--miss", ok=False)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(json.loads(Path(state).read_text())["outcome_count"], 10)


@unittest.skipUnless(os.environ.get("HOMEOSTAT_LIVE_OLLAMA") == "1", "set HOMEOSTAT_LIVE_OLLAMA=1 for live local $0 smoke")
class LiveLocalOllamaSmokeTest(unittest.TestCase):
    """Live $0 smoke against the host's local Ollama; never touches Colab."""

    def test_live_status_route_and_outcome(self):
        url = os.environ.get("HOMEOSTAT_OLLAMA_URL", "http://127.0.0.1:11434")
        with tempfile.TemporaryDirectory(prefix="homeostat-live-") as d:
            state = gpu_broker.BrokerState(session="live-smoke", upstream="http://127.0.0.1:9",
                                           max_minutes=60.0, max_cu=10.0,
                                           stop_fn=lambda s: None, health_timeout=1.0)
            cfg = H.HomeostatConfig(state_path=os.path.join(d, "hs.json"), ollama_url=url, exec_timeout=120.0)
            hs = H.Homeostat(cfg, colab_lease_fn=state.colab_lease_available)
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(state, hs))
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                code, st = http_json("GET", f"{base}/v1/homeostat/status")
                self.assertEqual(code, 200)
                self.assertTrue(st["ollama"]["reachable"], st["ollama"])
                self.assertTrue(st["ollama"]["models"][H.TIER1]["present"])
                self.assertTrue(st["ollama"]["models"][H.TIER2]["present"])
                for _ in range(10):
                    http_json("POST", f"{base}/v1/homeostat/outcome",
                              {"tier": H.TIER1, "confidence": 0.9, "correct": True})
                task = {"task_id": "live", "confidence": 0.9, "integrity": "repo_code",
                        "prompt": "Reply with the single word: ok", "num_predict": 8, "execute": True}
                code, res = http_json("POST", f"{base}/v1/route", task, timeout=180)
                self.assertEqual(code, 200)
                self.assertEqual(res["tier"], H.TIER1, res["trace"])
                self.assertTrue(res["execution"]["ok"])
                self.assertEqual(res["colab_spend_cu"], 0.0)
                code, out = http_json("POST", f"{base}/v1/homeostat/outcome",
                                      {"tier": H.TIER1, "confidence": 0.9, "correct": True,
                                       "route_id": res["route_id"]})
                self.assertEqual((code, out["tier_state"]["conformal"]["n"]), (200, 11))
                print(f"\n[live-smoke] model={res['execution']['model']} "
                      f"response={res['execution']['response'][:60]!r} colab_spend_cu={res['colab_spend_cu']}")
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
