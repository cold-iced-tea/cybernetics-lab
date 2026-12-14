"""Tests for bin/spend_lock.py (benchmarks/SPEND-LOCK.md). $0, local temp files only."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import multiprocessing
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("spend_lock", REPO / "bin" / "spend_lock.py")
sl = importlib.util.module_from_spec(_spec)
sys.modules["spend_lock"] = sl
_spec.loader.exec_module(sl)  # type: ignore[union-attr]

T0 = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t: datetime = T0) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _race_claim(path: str, i: int, q) -> None:
    lock = sl.SpendLock(Path(path))
    code, _ = lock.claim(holder=f"w{i}", kind="worker", run_id=f"r{i}", resource="colab",
                         cu_cap=1.0, usd_cap=None, expected_end=datetime.now(timezone.utc) + timedelta(hours=1))
    q.put(code)


class SpendLockTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="spend-lock-test-"))
        self.path = self.tmp / "spend-lock.json"
        self.clock = Clock()
        self.lock = sl.SpendLock(self.path, clock=self.clock)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def claim(self, **kw):
        args = dict(holder="tycho", kind="bot", run_id="exp62-pilot", resource="colab",
                    cu_cap=5.0, usd_cap=None, expected_end=self.clock() + timedelta(hours=2))
        args.update(kw)
        return self.lock.claim(**args)

    def test_claim_records_every_field(self) -> None:
        code, res = self.claim(resource="both", usd_cap=12.0)
        self.assertEqual(code, sl.EXIT_OK)
        c = json.loads(self.path.read_text())["claims"][0]
        for k in ("holder", "kind", "run_id", "resource", "cu_cap", "usd_cap", "started_at", "expected_end", "claim_id"):
            self.assertIn(k, c)
        self.assertEqual((c["holder"], c["kind"], c["resource"], c["cu_cap"], c["usd_cap"]),
                         ("tycho", "bot", "both", 5.0, 12.0))
        self.assertEqual(c["started_at"], "2026-12-14T12:00:00Z")
        self.assertEqual(c["expected_end"], "2026-12-14T14:00:00Z")

    def test_second_claim_on_same_resource_is_refused(self) -> None:
        self.claim()
        code, res = self.claim(holder="erasmus", kind="worker", run_id="other")
        self.assertEqual(code, sl.EXIT_REFUSED)
        self.assertFalse(res["stale"])
        self.assertEqual(res["held_by"][0]["holder"], "tycho")
        self.assertEqual(len(json.loads(self.path.read_text())["claims"]), 1)

    def test_other_resource_is_free(self) -> None:
        self.claim(resource="colab")
        self.assertEqual(self.claim(holder="b", run_id="g", resource="gemini", usd_cap=2.0, cu_cap=None)[0], sl.EXIT_OK)

    def test_both_conflicts_with_either(self) -> None:
        self.claim(resource="gemini", usd_cap=2.0, cu_cap=None)
        self.assertEqual(self.claim(holder="b", run_id="x", resource="both", usd_cap=1.0)[0], sl.EXIT_REFUSED)
        self.assertEqual(self.claim(holder="b", run_id="x", resource="colab")[0], sl.EXIT_OK)

    def test_stale_claim_is_reported_not_taken_over(self) -> None:
        self.claim()
        self.clock.t = T0 + timedelta(hours=3)
        code, res = self.claim(holder="erasmus", kind="worker", run_id="next")
        self.assertEqual(code, sl.EXIT_STALE)
        self.assertTrue(res["stale"])
        self.assertEqual(res["held_by"][0]["overdue_minutes"], 60.0)
        claims = json.loads(self.path.read_text())["claims"]
        self.assertEqual([c["holder"] for c in claims], ["tycho"])  # untouched
        st = self.lock.status()
        self.assertEqual((len(st["active"]), len(st["stale"])), (0, 1))

    def test_stale_release_by_other_needs_flag_and_reason(self) -> None:
        self.claim()
        self.clock.t = T0 + timedelta(hours=3)
        self.assertEqual(self.lock.release(run_id="exp62-pilot", holder="erasmus")[0], sl.EXIT_REFUSED)
        self.assertEqual(self.lock.release(run_id="exp62-pilot", holder="erasmus", stale=True)[0], sl.EXIT_REFUSED)
        code, res = self.lock.release(run_id="exp62-pilot", holder="erasmus", stale=True, reason="colab VM gone")
        self.assertEqual(code, sl.EXIT_OK)
        hist = json.loads(self.path.read_text())["history"]
        self.assertEqual(hist[-1]["event"], "release_stale")
        self.assertEqual((hist[-1]["released_by"], hist[-1]["holder"]), ("erasmus", "tycho"))
        self.assertEqual(self.claim(holder="erasmus", run_id="next")[0], sl.EXIT_OK)

    def test_unexpired_claim_cannot_be_released_by_another(self) -> None:
        self.claim()
        code, res = self.lock.release(run_id="exp62-pilot", holder="erasmus", stale=True, reason="x")
        self.assertEqual(code, sl.EXIT_REFUSED)
        self.assertIn("has not expired", res["errors"][0])

    def test_holder_releases_own_claim(self) -> None:
        self.claim()
        self.assertEqual(self.lock.release(run_id="exp62-pilot", holder="tycho")[0], sl.EXIT_OK)
        self.assertEqual(self.lock.status()["active"], [])
        self.assertEqual(self.lock.release(run_id="exp62-pilot", holder="tycho")[0], sl.EXIT_REFUSED)

    def test_caps_are_required_and_validated(self) -> None:
        with self.assertRaises(sl.LockError):
            self.claim(cu_cap=None)
        with self.assertRaises(sl.LockError):
            self.claim(resource="gemini", usd_cap=None)
        with self.assertRaises(sl.LockError):
            self.claim(cu_cap=-1.0)
        with self.assertRaises(sl.LockError):
            self.claim(cu_cap=float("nan"))
        with self.assertRaises(sl.LockError):
            self.claim(expected_end=T0 - timedelta(minutes=1))
        self.assertFalse(self.path.exists() and json.loads(self.path.read_text())["claims"])

    def test_no_command_changes_caps(self) -> None:
        self.assertFalse([m for m in dir(sl.SpendLock) if "cap" in m.lower() or "raise" in m.lower()])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sl.main(["--lock-file", str(self.path), "raise-cap"])

    def test_corrupt_lock_file_fails_closed(self) -> None:
        self.path.write_text("{oops")
        with self.assertRaises(sl.LockError):
            self.claim()
        self.assertEqual(self.path.read_text(), "{oops")

    def test_cli_round_trip(self) -> None:
        base = ["--lock-file", str(self.path)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sl.main(base + ["claim", "--holder", "w1", "--kind", "worker", "--run-id", "r1",
                                             "--resource", "gemini", "--usd-cap", "3", "--duration", "30m"]), 0)
        self.assertIn("claimed gemini: w1", out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(sl.main(base + ["claim", "--holder", "w2", "--kind", "bot", "--run-id", "r2",
                                             "--resource", "both", "--usd-cap", "1", "--cu-cap", "1",
                                             "--expected-end", "2099-01-01T00:00:00Z"]), 1)
        self.assertIn("held by an active claim", err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as so:
            self.assertEqual(sl.main(base + ["status", "--json"]), 0)
        self.assertEqual(json.loads(so.getvalue())["active"][0]["usd_cap"], 3.0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sl.main(base + ["claim", "--holder", "w", "--kind", "bot", "--run-id", "r",
                                             "--resource", "colab", "--cu-cap", "1",
                                             "--expected-end", "2099-01-01T00:00:00"]), 2)  # no timezone
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sl.main(base + ["release", "--run-id", "r1", "--holder", "w1"]), 0)

    def test_concurrent_claims_yield_one_winner(self) -> None:
        ctx = multiprocessing.get_context("fork")
        q = ctx.Queue()
        procs = [ctx.Process(target=_race_claim, args=(str(self.path), i, q)) for i in range(8)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(30)
        codes = sorted(q.get(timeout=5) for _ in procs)
        self.assertEqual(codes.count(sl.EXIT_OK), 1)
        self.assertEqual(len(json.loads(self.path.read_text())["claims"]), 1)


if __name__ == "__main__":
    unittest.main()
