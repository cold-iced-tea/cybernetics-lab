"""No provider calls. Exercise one simulated assignment with a virtual clock."""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import colab_foundry as foundry
import colab_provider as provider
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
            self.assertEqual(response["poll_delays"], list(provider.POLL_DELAYS))
            self.assertEqual(response["reconciliation_seconds"], sum(provider.POLL_DELAYS))

    def simulate(self, code, success=None, end=600, precheck=False, other_notebook=False):
        self.enterContext(patch.dict(os.environ))
        clock = [0]
        calls, lookups, events, markers = [], [], [], []
        args = ("original", "gpu", "L4", None)

        class Assigned:
            pass

        def fail():
            exc = RuntimeError("private provider response")
            exc.status_code = code
            raise exc

        class Client:
            snapshots = 0

            def list_assignments(client):
                client.snapshots += 1
                if precheck:
                    fail()
                if other_notebook and client.snapshots > 1:
                    return [SimpleNamespace(accelerator="L4", endpoint="other",
                                            runtime_proxy_info=SimpleNamespace(url="other"))]
                return []

            def _post_assignment(client, notebook, ticket, *options):
                self.assertEqual((notebook, *options), args)
                calls.append(float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"]))
                fail()

            def _get_assignment(client, *actual):
                self.assertEqual(actual, args)
                lookups.append((clock[0], float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"])))
                return Assigned() if clock[0] == success else SimpleNamespace(token="ticket")

        def advance(delay):
            clock[0] += delay

        def emit(entry):
            self.assertNotIn("private", str(entry))

        def event(name, http_status=None):
            events.append((name, http_status))

        try:
            result = provider.assign_once(Client(), args, Assigned, emit, markers.append, advance,
                                          deadline=end, now=lambda: clock[0], event=event)
            self.assertIsInstance(result, Assigned)
        except provider.AllocationStopped:
            pass
        return calls, lookups, events, markers

    def test_late_assignment(self):
        calls, lookups, events, markers = self.simulate(503, success=253)
        self.assertEqual(calls, [55])
        self.assertEqual(lookups, [(0, 55), (3, 10), (13, 10), (28, 10), (58, 10),
                                   (103, 10), (163, 10), (253, 10)])
        self.assertIn(("ambiguous", 503), events)
        self.assertEqual(events[-1], ("reconciled", None))
        self.assertFalse(markers)

    def test_capacity_deadline(self):
        calls, lookups, events, markers = self.simulate(503, end=15)
        self.assertEqual(calls, [15])
        self.assertEqual(lookups, [(0, 15), (3, 10), (13, 2)])
        self.assertEqual(events[-1], ("unconfirmed", None))
        self.assertFalse(markers)

    def test_other_notebook_is_never_adopted(self):
        calls, lookups, events, markers = self.simulate(503, other_notebook=True)
        self.assertEqual(calls, [55])
        self.assertEqual(lookups[-1][0], 253)
        self.assertEqual(events[-1], ("unconfirmed", None))
        self.assertFalse(markers)

    def test_refusal(self):
        calls, lookups, events, markers = self.simulate(412)
        self.assertEqual(calls, [55])
        self.assertEqual(lookups, [(0, 55)])
        self.assertEqual(events[-1], ("refused", 412))
        self.assertEqual(markers, [provider.REFUSAL])

    def test_precheck(self):
        calls, lookups, events, markers = self.simulate(503, precheck=True)
        self.assertFalse(calls)
        self.assertFalse(lookups)
        self.assertEqual(events[-1], ("precheck", 503))
        self.assertEqual(markers, [provider.NO_POST])

    def test_capacity_window_caps_broker_and_keeps_uncertain_on_interruption(self):
        broker = foundry.broker
        allocator = broker.ColabAllocator(10, now=lambda: 0)
        allocator.watch = {"capacity_seconds": 20}
        remaining = Mock(side_effect=[45, broker.LeaseError(410, "expired")])
        proc = Mock(pid=1)
        proc.communicate.return_value = ("", "FOUNDRY creating 0 8\n")
        with patch.object(broker.subprocess, "Popen") as spawn, \
                patch.object(broker.os, "killpg") as kill, \
                patch.object(broker.time, "monotonic", return_value=100):
            spawn.return_value.__enter__.return_value = proc
            with self.assertRaises(broker.ProviderError) as raised:
                allocator.allocate("original", "l4", None, remaining)
            spawn.assert_called_once()
            kill.assert_called_once()
        self.assertEqual(spawn.call_args.kwargs["env"]["FOUNDRY_DEADLINE"], "120")
        self.assertEqual(raised.exception.kind, "allocation_uncertain")
        self.assertIn("original", allocator.uncertain)
        self.assertEqual(allocator.events[-1], dict(event="interrupted"))
