"""Offline tests for the paper-trading control plane.

Run from the repository root::

    python3 -m unittest benchmarks/paper_trader/test_paper_trader.py
"""

from __future__ import annotations

from datetime import date
import json
import os
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from benchmarks.paper_trader.alpaca_paper import AlpacaPaperClient, PaperCredentialsMissing
from benchmarks.paper_trader.cli import ollama_smoke
from benchmarks.paper_trader.control_plane import (
    BRIER_TAU,
    DAILY_FREEZE_RETURN,
    KILL_DRAWDOWN,
    MAX_ASSET_WEIGHT,
    PAPER_BASE,
    PAPER_HOST,
    ControlPlane,
    EfferenceCopy,
    OwnerPolicyBook,
    ShadowSwitcher,
    SomaticMarker,
    clip_single_asset,
    homeostat,
    validate_paper_endpoint,
)
from benchmarks.paper_trader.market_data import (
    MIN_HISTORY_DAYS,
    STARTING_EQUITY,
    SYMBOLS,
    Account,
    AccountingError,
    _align_frames,
    _parse_stooq_csv,
    generate_bars,
    load_market,
)
from benchmarks.paper_trader.simulator import (
    ARM_ORDER,
    BOOTSTRAP_DRAWS,
    paired_bootstrap,
    run_experiment,
    simulate,
)

REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "benchmarks" / "results" / "paper_trader_baseline.json"


def _opens(price: float = 100.0) -> dict[str, float]:
    return {symbol: price for symbol in SYMBOLS}


def _flat_history(price: float = 100.0) -> dict[str, list[float]]:
    return {symbol: [price] for symbol in SYMBOLS}


def _zero_returns() -> dict[str, float]:
    return {symbol: 0.0 for symbol in SYMBOLS}


class MarketTests(unittest.TestCase):
    def test_seed_reproducible_and_distinct(self):
        first = generate_bars(11)
        second = generate_bars(11)
        other = generate_bars(12)
        self.assertEqual(first.digest16(), second.digest16())
        self.assertEqual(len(first.digest16()), 16)
        self.assertNotEqual(first.digest16(), other.digest16())
        self.assertEqual(first.sessions[0].bars["SPY"].close, second.sessions[0].bars["SPY"].close)

    def test_calendar_regimes_and_symbols(self):
        data = generate_bars(7)
        self.assertGreaterEqual(len(data.sessions), MIN_HISTORY_DAYS)
        self.assertGreaterEqual(len(data.sessions), 500)
        regimes = {session.regime for session in data.sessions}
        self.assertEqual(regimes, {"bull_trend", "drawdown_shock", "high_vol_chop", "recovery"})
        for session in data.sessions:
            self.assertEqual(set(session.bars), set(SYMBOLS))
            self.assertLess(date.fromisoformat(session.day).weekday(), 5)
        self.assertEqual(len(SYMBOLS), 8)

    def test_ohlc_bounds(self):
        data = generate_bars(7)
        for session in data.sessions:
            for bar in session.bars.values():
                self.assertGreater(bar.low, 0.0)
                self.assertLessEqual(bar.low, min(bar.open, bar.close))
                self.assertGreaterEqual(bar.high, max(bar.open, bar.close))
                self.assertGreaterEqual(bar.volume, 1000)
                self.assertLess(bar.volume, 10000)

    def test_stooq_parser_and_short_panel_rejected(self):
        raw = b"Date,Open,High,Low,Close,Volume\n2016-01-04,10,11,9,10.5,1500\n"
        rows = _parse_stooq_csv(raw)
        self.assertEqual(rows[0][0], "2016-01-04")
        self.assertAlmostEqual(rows[0][1].close, 10.5)
        self.assertEqual(_parse_stooq_csv(b"not,a,csv\n"), [])
        data = generate_bars(3)
        frames = {
            symbol: [(session.day, session.bars[symbol]) for session in data.sessions]
            for symbol in SYMBOLS
        }
        aligned = _align_frames(frames)
        self.assertIsNotNone(aligned)
        assert aligned is not None
        self.assertGreaterEqual(len(aligned.sessions), 500)
        short = {symbol: rows[:3] for symbol, rows in frames.items()}
        self.assertIsNone(_align_frames(short))

    def test_offline_load_and_stooq_fallback(self):
        with mock.patch("benchmarks.paper_trader.market_data.urllib.request.urlopen") as opener:
            data, meta = load_market(seed=7, fetch_stooq=False)
            opener.assert_not_called()
        self.assertEqual(meta["source"], "deterministic")
        self.assertFalse(meta["fallback"])
        self.assertEqual(data.digest16(), generate_bars(7).digest16())
        with mock.patch(
            "benchmarks.paper_trader.market_data.urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            fallback, meta = load_market(seed=7, fetch_stooq=True)
        self.assertTrue(meta["fallback"])
        self.assertEqual(fallback.digest16(), data.digest16())


class AccountingTests(unittest.TestCase):
    def test_slippage_round_trip_and_fractional_shares(self):
        book = Account(STARTING_EQUITY)
        self.assertEqual(book.cash, 1000.0)
        buys = book.rebalance({"SPY": 0.5, "TLT": 0.5}, _opens(100.0))
        self.assertTrue(buys)
        self.assertTrue(all(fill.fill_price > fill.open_price for fill in buys))
        self.assertGreaterEqual(book.cash, -1e-8)
        sells = book.rebalance({}, _opens(100.0))
        self.assertTrue(all(fill.side == "sell" and fill.fill_price < fill.open_price for fill in sells))
        self.assertLess(book.cash, STARTING_EQUITY)
        self.assertAlmostEqual(sum(book.shares.values()), 0.0, places=6)

        fractional = Account(STARTING_EQUITY)
        opens = _opens(100.0)
        opens["SPY"] = 300.0
        fractional.rebalance({"SPY": 0.2}, opens)
        self.assertGreater(fractional.shares["SPY"], 0.0)
        self.assertNotEqual(fractional.shares["SPY"], round(fractional.shares["SPY"]))
        self.assertGreaterEqual(fractional.cash, -1e-8)

    def test_no_short_and_no_negative_cash(self):
        book = Account(STARTING_EQUITY)
        with self.assertRaises(AccountingError):
            book.rebalance({"SPY": -0.2}, _opens())
        book.rebalance({symbol: 1.0 / len(SYMBOLS) for symbol in SYMBOLS}, _opens(40.0))
        self.assertGreaterEqual(book.cash, -1e-8)
        self.assertTrue(all(shares >= -1e-8 for shares in book.shares.values()))


class GovernanceTests(unittest.TestCase):
    def test_single_asset_cap(self):
        clipped = clip_single_asset({"SPY": 1.0})
        self.assertAlmostEqual(clipped["SPY"], MAX_ASSET_WEIGHT)
        self.assertEqual(MAX_ASSET_WEIGHT, 0.20)
        both = clip_single_asset({"SPY": 0.95, "QQQ": 0.55})
        self.assertLessEqual(both["SPY"], 0.20)
        self.assertLessEqual(both["QQQ"], 0.20)
        self.assertLessEqual(sum(both.values()), 1.0 + 1e-12)

    def test_daily_freeze_and_boundary(self):
        self.assertEqual(DAILY_FREEZE_RETURN, -0.02)
        frozen = ControlPlane()
        decision = frozen.step(
            day="2016-01-05",
            regime="drawdown_shock",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=-0.02,
            drawdown=-0.02,
        )
        self.assertEqual(decision.reason, "daily_freeze")
        self.assertEqual(decision.outcome, "Outcome::Held")
        self.assertEqual(decision.act, "PETITION")
        self.assertEqual(decision.weights, {})
        self.assertNotIn("\n", decision.marain)
        near = ControlPlane()
        other = near.step(
            day="2016-01-05",
            regime="drawdown_shock",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=-0.0199,
            drawdown=-0.0199,
        )
        self.assertNotEqual(other.reason, "daily_freeze")
        self.assertFalse(near.halted)

    def test_kill_switch_latches_until_reset(self):
        self.assertEqual(KILL_DRAWDOWN, -0.10)
        plane = ControlPlane()
        killed = plane.step(
            day="2016-02-01",
            regime="drawdown_shock",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=-0.005,
            drawdown=-0.10,
        )
        self.assertEqual(killed.reason, "kill_switch")
        self.assertEqual(killed.weights, {})
        self.assertTrue(plane.halted)
        still = plane.step(
            day="2016-02-02",
            regime="recovery",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=0.01,
            drawdown=-0.04,
        )
        self.assertEqual(still.reason, "kill_switch")
        self.assertTrue(plane.halted)
        plane.reset_halt()
        released = plane.step(
            day="2016-02-03",
            regime="recovery",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=0.0,
            drawdown=-0.04,
        )
        self.assertNotEqual(released.reason, "kill_switch")
        self.assertFalse(plane.halted)
        shallow = ControlPlane()
        missed = shallow.step(
            day="2016-02-01",
            regime="drawdown_shock",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=-0.005,
            drawdown=-0.099,
        )
        self.assertNotEqual(missed.reason, "kill_switch")
        self.assertFalse(shallow.halted)

    def test_hearsay_rejected_by_both_sinks(self):
        book = OwnerPolicyBook()
        hs = homeostat()
        with self.assertRaises(hs.IntegrityViolation) as limit_error:
            book.update_limits("@hearsay", {"max_asset": 0.1}, text="untrusted commentary")
        self.assertEqual(limit_error.exception.code, "E_INTEGRITY_VIOLATION")
        with self.assertRaises(hs.IntegrityViolation) as order_error:
            book.authorize_order(
                "untrusted_prose",
                {"symbol": "SPY", "qty": 1, "side": "buy"},
                text="a rumor said to buy",
            )
        self.assertEqual(order_error.exception.code, "E_INTEGRITY_VIOLATION")
        self.assertEqual(book.orders, [])
        book.update_limits("owner_policy", {"max_asset": 0.1})
        self.assertEqual(book.max_asset, 0.1)
        clean = book.authorize_order("owner_policy", {"symbol": "TLT", "qty": 0.5, "side": "buy"})
        self.assertEqual(clean["symbol"], "TLT")

    def test_live_broker_urls_rejected_and_paper_accepted(self):
        hs = homeostat()
        for url in (
            "https://api.alpaca.markets/v2/orders",
            "https://broker-api.alpaca.markets/v2",
            "http://paper-api.alpaca.markets/v2",
        ):
            with self.assertRaises(hs.IntegrityViolation) as ctx:
                validate_paper_endpoint(url)
            self.assertEqual(ctx.exception.code, "E_INTEGRITY_VIOLATION")
        userinfo = "https://" + "user" + ":" + "nope" + "@" + PAPER_HOST + "/v2"
        with self.assertRaises(hs.IntegrityViolation):
            validate_paper_endpoint(userinfo)
        self.assertEqual(validate_paper_endpoint(PAPER_BASE + "/account"), PAPER_BASE + "/account")
        self.assertEqual(PAPER_HOST, "paper-api.alpaca.markets")

    def test_conformal_cold_start_and_brier_abstention(self):
        self.assertEqual(BRIER_TAU, 0.75)
        plane = ControlPlane()
        gate = plane.gate()
        self.assertTrue(gate.always_escalates())
        self.assertEqual(gate.decide(0.99), homeostat().ESCALATE_TO_HELD)
        act, outcome, reason, weights, _dread, _voi = plane.decide_allocation(
            0.99, {"SPY": 0.2}, 0.0, {"score": 0.0, "alert": False}
        )
        self.assertEqual(reason, "conformal_cold_start")
        self.assertEqual(outcome, "Outcome::Held")
        self.assertEqual(act, "PETITION")
        self.assertEqual(weights, {})
        plane.samples = [(0.4, 0.0)] * 25
        act, outcome, reason, weights, _dread, _voi = plane.decide_allocation(
            0.75, {"SPY": 0.2}, 0.0, {"score": 0.0, "alert": False}
        )
        self.assertEqual(reason, "brier_abstain")
        self.assertEqual(weights, {})
        act, outcome, reason, weights, _dread, _voi = plane.decide_allocation(
            0.95, {"SPY": 0.9}, 0.0, {"score": 0.0, "alert": False}
        )
        self.assertEqual(reason, "allocate")
        self.assertEqual(outcome, "Outcome::Clear")
        self.assertAlmostEqual(weights["SPY"], 0.20)
        self.assertLessEqual(max(weights.values()), 0.20)

    def test_strain_throttles_exposure(self):
        plane = ControlPlane()
        plane.samples = [(0.4, 0.0)] * 25
        for _ in range(6):
            plane.monitor.observe_tremor(True, "surprisal_variance")
        strain = plane.monitor.to_strain()
        self.assertTrue(strain["alert"])
        self.assertIn("score", strain)
        _act, _outcome, reason, weights, _dread, _voi = plane.decide_allocation(
            0.95, {"SPY": 0.2, "TLT": 0.2}, 0.0, strain
        )
        self.assertEqual(reason, "allocate")
        self.assertLess(sum(weights.values()), 0.2)
        self.assertGreater(sum(weights.values()), 0.0)

    def test_efference_residual_alerts(self):
        eff = EfferenceCopy()
        eff.record("SPY", 100.0, 0.01)
        self.assertFalse(eff.observe({"SPY": (100.2, 0.01)}))
        self.assertFalse(eff.review_due)
        eff.record("SPY", 100.0, 0.01)
        self.assertTrue(eff.observe({"SPY": (102.0, 0.01)}))
        self.assertTrue(eff.review_due)
        self.assertGreaterEqual(abs(eff.residuals[-1]["price_residual"]), 0.015)
        self.assertGreaterEqual(eff.stats()["alert_count"], 1)
        plane = ControlPlane()
        plane.efference.review_due = True
        decision = plane.step(
            day="2016-03-02",
            regime="high_vol_chop",
            history=_flat_history(),
            asset_returns=_zero_returns(),
            day_return=0.0,
            drawdown=0.0,
        )
        self.assertEqual(decision.reason, "efference_drift")
        self.assertEqual(decision.outcome, "Outcome::Held")
        self.assertEqual(decision.weights, {})

    def test_somatic_prunes_high_confidence_concentration(self):
        marker = SomaticMarker()
        dread, voi = marker.measure(-0.08, {name: 0.25 for name in ("momentum", "mean_reversion", "vol_target", "cash_defensive")})
        self.assertGreater(dread, 0.7)
        pruned = marker.prune({"SPY": 0.20}, dread, voi, 0.95)
        self.assertLess(pruned["SPY"], 0.15)
        calm = marker.prune({"SPY": 0.20}, 0.0, voi, 0.95)
        self.assertAlmostEqual(calm["SPY"], 0.20)

    def test_shadow_wealth_is_never_reset(self):
        shadow = ShadowSwitcher()
        weights = {name: {} for name in shadow.nav}
        weights["momentum"] = {"SPY": 1.0}
        shadow.remember(weights)
        navs = []
        for _ in range(5):
            shadow.score({"SPY": 0.01, **{symbol: 0.0 for symbol in SYMBOLS if symbol != "SPY"}})
            navs.append(shadow.nav["momentum"])
            shadow.remember(weights)
        self.assertTrue(all(later > earlier for earlier, later in zip(navs, navs[1:])))
        self.assertGreater(navs[-1], 1.0)
        self.assertGreater(shadow.superiority()["momentum"], 1.0)
        self.assertNotEqual(shadow.nav["momentum"], 1.0)


class ArmTests(unittest.TestCase):
    def test_three_arms_share_bars_and_obey_their_rules(self):
        data = generate_bars(7)
        digest = data.digest16()
        arms = {name: simulate(data, name) for name in ARM_ORDER}
        self.assertEqual(arms["buy_and_hold"].equity[0], 1000.0)
        for arm in arms.values():
            self.assertEqual(len(arm.equity), len(data.sessions))
            self.assertTrue(all(value > 0.0 for value in arm.equity))
            self.assertGreaterEqual(arm.min_cash, -1e-6)
            self.assertGreaterEqual(arm.min_shares, -1e-8)
        self.assertEqual(digest, generate_bars(7).digest16())
        again = simulate(generate_bars(7), "ungoverned_static")
        self.assertEqual(again.equity, arms["ungoverned_static"].equity)
        governed_peak = 0.0
        static_peak = 0.0
        for target in arms["full_control_plane"].targets:
            if target:
                governed_peak = max(governed_peak, max(target.values()))
        for target in arms["ungoverned_static"].targets:
            if target:
                static_peak = max(static_peak, max(target.values()))
        self.assertLessEqual(governed_peak, 0.20 + 1e-9)
        self.assertGreater(static_peak, 0.20)
        records = arms["full_control_plane"].records
        self.assertEqual(len(records), len(data.sessions))
        self.assertIn("conformal_cold_start", records[0])
        for line in records:
            self.assertTrue(line.startswith("@ok/0.3 "))
            self.assertNotIn("\n", line)
            self.assertIn(" act=", line)
        self.assertEqual(arms["buy_and_hold"].strain_alert_days, 0)
        self.assertGreaterEqual(arms["full_control_plane"].strain_alert_days, 0)

    def test_bootstrap_contract(self):
        out = paired_bootstrap([0.01, -0.02, 0.004, 0.003], [0.0, 0.0, 0.0, 0.0], resamples=BOOTSTRAP_DRAWS, seed=1)
        self.assertEqual(out["resamples"], 10000)
        self.assertLessEqual(out["ci95_low"], out["ci95_high"])
        self.assertGreaterEqual(out["p_value"], 0.0)
        self.assertLessEqual(out["p_value"], 1.0)
        flat = paired_bootstrap([0.01, -0.01], [0.01, -0.01], resamples=10000, seed=1)
        self.assertEqual(flat["point"], 0.0)
        self.assertEqual(flat["p_value"], 1.0)
        self.assertTrue(flat["identical_series_short_circuit"])


class ClientTests(unittest.TestCase):
    def test_missing_env_fails_closed_without_network(self):
        client = AlpacaPaperClient()
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch("urllib.request.urlopen") as opener:
                with self.assertRaises(PaperCredentialsMissing) as ctx:
                    client.get_account()
                opener.assert_not_called()
        self.assertEqual(ctx.exception.code, "E_PAPER_CREDENTIALS_MISSING")
        sentinel = "not-a-real-credential"
        with mock.patch.dict(os.environ, {"ALPACA_API_KEY": sentinel}, clear=True):
            with self.assertRaises(PaperCredentialsMissing) as hidden:
                client.get_account()
        self.assertNotIn(sentinel, str(hidden.exception))

    def test_live_url_rejected_before_network(self):
        with mock.patch("urllib.request.urlopen") as opener:
            with self.assertRaises(homeostat().IntegrityViolation) as ctx:
                AlpacaPaperClient("https://api.alpaca.markets/v2")
            opener.assert_not_called()
        self.assertEqual(ctx.exception.code, "E_INTEGRITY_VIOLATION")
        pinned = AlpacaPaperClient(PAPER_BASE)
        self.assertEqual(pinned.base_url, PAPER_BASE)

    def test_ollama_smoke_skips_when_down(self):
        with mock.patch(
            "benchmarks.paper_trader.cli.urllib.request.urlopen",
            side_effect=urllib.error.URLError("down"),
        ):
            result = ollama_smoke()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["compute_units"], "0.00")

    def test_sources_stay_on_the_stdlib(self):
        root = Path(__file__).resolve().parent
        for path in root.glob("*.py"):
            if path.name == "test_paper_trader.py":
                continue
            text = path.read_text(encoding="utf-8")
            for banned in ("import numpy", "import pandas", "import requests", "pip install"):
                self.assertNotIn(banned, text, path.name)


class BaselineArtifactTests(unittest.TestCase):
    def test_committed_baseline_matches_fresh_run(self):
        fresh = run_experiment(seed=7, fetch_stooq=False)
        self.assertEqual(fresh["compute_units"], "0.00")
        self.assertEqual(fresh["ollama_smoke"]["status"], "not_requested")
        self.assertEqual(fresh["data_source"], "deterministic")
        self.assertGreaterEqual(fresh["trading_days"], 500)
        self.assertIn("not a Stooq file", fresh["disclosure"])
        for name in ARM_ORDER:
            arm = fresh["arms"][name]
            self.assertEqual(arm["rel_v3"]["resamples"], 10000)
            self.assertLessEqual(arm["rel_v3"]["ci95_low"], arm["rel_v3"]["ci95_high"])
        self.assertEqual(fresh["arms"]["buy_and_hold"]["rel_v3"]["point"], 0.0)
        on_disk = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, fresh)


if __name__ == "__main__":
    unittest.main()
