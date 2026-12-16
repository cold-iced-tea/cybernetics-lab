"""No provider calls. Exercise one simulated assignment with a virtual clock."""
import contextlib
import io
import os
import time
import unittest
from unittest.mock import Mock, patch

import colab_foundry as foundry
import foundry_capacity as capacity
from test_colab_foundry import spec


class WatchTests(unittest.TestCase):
    def test_windows_pinned(self):
        normal = foundry.plan(spec())
        for key in ("capacity_seconds", "queue_seconds"):
            self.assertNotEqual(normal["digest"], foundry.plan(spec() | {key: 1200})["digest"])
            for invalid in (-1, 1201, True):
                with self.assertRaises(ValueError):
                    foundry.plan(spec() | {key: invalid})

    def test_wait_then_claim(self):
        lock = Mock()
        lock.status.side_effect = [dict(active=[1], stale=[]), dict(active=[], stale=[])]
        report = foundry.plan(spec() | dict(queue_seconds=60))
        with patch.object(time, "sleep") as sleep:
            foundry.watch.await_claim(lock, report, time.monotonic()+300)
        self.assertEqual([v["decision"] for v in report["watch"]], ["WAIT", "CLAIM"])
        sleep.assert_called_once()

    def test_hold_stale_and_expired(self):
        for obs, remaining in (("stale", 180), ("idle", 47), ("busy", 300)):
            response = foundry.watch.decide(foundry.plan(spec()), "queue", obs, time.monotonic()+remaining)
            self.assertEqual(response["decision"], "HOLD")

    def simulate(self, code, success=None, end=600, precheck=False):
        self.enterContext(patch.dict(os.environ))
        clock = [0]
        self.calls = []
        self.lookups = []

        class Assigned:
            pass

        def fail():
            exc = RuntimeError("private provider response")
            exc.status_code = code
            raise exc

        class Client:
            def list_assignments(client):
                return []

            def assign(client, *args):
                if precheck:
                    fail()
                return client._post_assignment(*args)

            def _post_assignment(client, *args):
                self.calls.append(float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"]))
                fail()

            def _get_assignment(client, *args):
                self.assertEqual(args, ("original", "gpu", "L4", None))
                self.lookups.append(clock[0])
                return Assigned() if clock[0] == success else None

        def advance(delay):
            clock[0] += delay

        policy = dict(reconciliation_seconds=300, poll_delays=[15,30,45,60,90,50])
        capacity.install(Client, Assigned, lambda e: e.status_code, end, policy,
                         lambda: clock[0], advance)
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            try:
                self.assertIsInstance(Client().assign("original", "gpu", "L4"), Assigned)
                self.exit = 0
            except SystemExit as exc:
                self.exit = exc.code
            with self.assertRaisesRegex(RuntimeError, "duplicate"):
                Client().assign("original")
        self.assertNotIn("private", output.getvalue())
        allocator = foundry.broker.ColabAllocator(10)
        allocator._events(output.getvalue() + "FOUNDRY private 403 100\n")
        self.events = allocator.events
        self.assertNotIn("private", str(self.events))

    def test_late_assignment(self):
        self.simulate(503, success=240)
        self.assertEqual(self.calls, [300])
        self.assertEqual(self.exit, 0)
        self.assertEqual(self.events[1]["http"], 503)
        self.assertEqual(self.events[-1]["event"], "reconciled")

    def test_capacity_deadline(self):
        self.simulate(None, end=40)
        self.assertEqual(self.exit, 77)
        self.assertEqual(self.calls, [40])
        self.assertEqual(self.lookups, [15])
        self.assertEqual(self.events[-1]["event"], "unconfirmed")

    def test_refusal(self):
        for status in (412, 429, 403):
            self.simulate(status)
            self.assertEqual(self.exit, 76)
            self.assertEqual(len(self.calls), 1)
            self.assertFalse(self.lookups)
            self.assertEqual(self.events[-1]["http"], status)

    def test_precheck(self):
        self.simulate(503, precheck=True)
        self.assertEqual(self.exit, 76)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.lookups)
        self.assertEqual(self.events[-1]["event"], "precheck")

    def test_broker_only_clears_confirmed_refusal(self):
        for rc, marker, held in ((76, "refused", False), (77, "unconfirmed", True),
                                 (1, "refused", True), (76, "ambiguous", True)):
            broker = foundry.broker
            allocator = broker.ColabAllocator(10)
            allocator.watch = {"capacity_seconds": 20}
            proc = Mock(returncode=rc)
            proc.communicate.return_value = ("", f"FOUNDRY {marker} 412 8\n")
            with patch.object(broker.subprocess, "Popen") as spawn:
                spawn.return_value.__enter__.return_value = proc
                with self.assertRaises(RuntimeError if held else broker.NoCapacity):
                    allocator.allocate("original", "l4", None, lambda: 60)
                spawn.assert_called_once()
            self.assertEqual("original" in allocator.uncertain, held)
            self.assertEqual(allocator.events[-1]["http"], 412)
