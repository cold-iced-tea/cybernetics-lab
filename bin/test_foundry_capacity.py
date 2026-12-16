"""No provider calls. Exercise one simulated assignment with a virtual clock."""
import http.client
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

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
        for obs, remaining in (("stale", 180), ("idle", foundry.watch.ADMISSION_RESERVE_SECONDS), ("busy", 300)):
            response = foundry.watch.decide(foundry.plan(spec()), "queue", obs, time.monotonic()+remaining)
            self.assertEqual(response["decision"], "HOLD")
            self.assertEqual(response["poll_delays"], list(provider.POLL_DELAYS))
            self.assertEqual(response["reconciliation_seconds"], provider.RECONCILIATION_SECONDS)

    def simulate(self, code, success=None, end=600, precheck=False, poll_duration=0, *,
                 post_duration=0, oversleep=lambda _: 0, disconnect=False):
        self.enterContext(patch.dict(os.environ))
        clock = [0]
        calls, lookups, events, markers = [], [], [], []
        args = ("original", "gpu", "L4", None)

        class Assigned:
            pass

        def fail():
            if disconnect:
                raise http.client.RemoteDisconnected("private provider response")
            exc = RuntimeError("private provider response")
            exc.status_code = code
            raise exc

        class Client:
            snapshots = 0

            def list_assignments(client):
                client.snapshots += 1
                if precheck:
                    fail()
                return []

            def _post_assignment(client, notebook, ticket, *options):
                self.assertEqual((notebook, *options), args)
                calls.append(float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"]))
                clock[0] += post_duration
                fail()

            def _get_assignment(client, *actual):
                self.assertEqual(actual, args)
                budget = float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"])
                lookups.append((clock[0], budget))
                if len(lookups) > 1:
                    duration = poll_duration(clock[0]) if callable(poll_duration) else poll_duration
                    clock[0] += min(duration, budget)
                    if duration > budget:
                        raise TimeoutError("private provider response")
                return (Assigned() if success is not None and abs(clock[0] - success) < 1e-9
                        else SimpleNamespace(token="ticket"))

        def advance(delay):
            clock[0] += delay + oversleep(delay)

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

    def test_exact_assignment_returned_at_reconciliation_cutoff(self):
        calls, lookups, events, markers = self.simulate(
            503, success=253, poll_duration=lambda started: 10 if started == 243 else 0,
            oversleep=lambda delay: 2 if delay == 78 else 0)
        self.assertEqual(calls, [55])
        self.assertEqual(lookups, [(0, 55), (3, 10), (13, 10), (28, 10), (58, 10),
                                   (103, 10), (163, 10), (243, 10)])
        self.assertIn(("ambiguous", 503), events)
        self.assertEqual(events[-1], ("reconciled", None))
        self.assertFalse(markers)

    def test_capacity_deadline(self):
        calls, lookups, events, markers = self.simulate(503, end=15)
        self.assertEqual(calls, [15])
        self.assertEqual(lookups, [(0, 15), (3, 10)])
        self.assertEqual(events[-1], ("unconfirmed", None))
        self.assertFalse(markers)

    def test_slow_polls_consume_the_wall_clock_reconciliation_budget(self):
        calls, lookups, events, markers = self.simulate(503, poll_duration=10)
        self.assertEqual(calls, [55])
        self.assertEqual(lookups, [(0, 55), (3, 10), (23, 10), (48, 10), (88, 10),
                                   (143, 10), (213, 10), (241, 10)])
        self.assertEqual(events[-1], ("unconfirmed", None))
        self.assertFalse(markers)

    def item_627_replay(self, oversleep, *, success=None, final_duration=4):
        durations = iter((2.227, 1.605, .665, 1.665, .818, 1.692, final_duration))
        sleeps = []

        def wakeup_delay(delay):
            sleeps.append(delay)
            return oversleep if delay > 60 else 0

        calls, lookups, events, _ = self.simulate(
            None, success=success, post_duration=7.450, disconnect=True,
            oversleep=wakeup_delay, poll_duration=lambda _: next(durations),
        )
        self.assertEqual(calls, [55])
        self.assertEqual(sleeps[:-1], [3, 10, 15, 30, 45, 60])
        self.assertAlmostEqual(sleeps[-1], 69.328)
        self.assertGreaterEqual(len(lookups), 7)
        for (started, budget), expected in zip(lookups[1:7],
                (10.450, 22.677, 39.282, 69.947, 116.612, 177.430)):
            self.assertAlmostEqual(started, expected)
            self.assertAlmostEqual(budget, 10)
        return lookups[7:], events

    def test_item_627_ideal_wake_preserves_ten_second_lookup(self):
        [(started, budget)], events = self.item_627_replay(0, success=252.450)
        self.assertAlmostEqual(started, 248.450)
        self.assertAlmostEqual(260.450 - started, 12)
        self.assertAlmostEqual(budget, 10)
        self.assertLessEqual(started + budget, 260.450)
        self.assertEqual(events[-1], ("reconciled", None))

    def test_item_627_modest_oversleep_preserves_ten_second_lookup(self):
        [(started, budget)], events = self.item_627_replay(2, success=254.450)
        self.assertAlmostEqual(started, 250.450)
        self.assertAlmostEqual(budget, 10)
        self.assertAlmostEqual(started + budget, 260.450)
        self.assertEqual(events[-1], ("reconciled", None))

    def test_item_627_excessive_oversleep_caps_final_lookup_at_cutoff(self):
        [(started, budget)], events = self.item_627_replay(4, final_duration=9)
        self.assertAlmostEqual(started, 252.450)
        self.assertAlmostEqual(budget, 8)
        self.assertAlmostEqual(started + budget, 260.450)
        self.assertEqual(events[-2:], [("lookup_error", None), ("unconfirmed", None)])

    def test_item_627_exhausted_deadline_skips_final_lookup(self):
        lookups, events = self.item_627_replay(13)
        self.assertEqual(lookups, [])
        self.assertNotIn(("lookup_error", None), events)
        self.assertEqual(events[-2:], [("pending", None), ("unconfirmed", None)])

    def test_no_lookup_when_post_leaves_no_full_window(self):
        calls, lookups, events, _ = self.simulate(None, end=15, post_duration=5)
        self.assertEqual(calls, [15])
        self.assertEqual(lookups, [(0, 15)])
        self.assertEqual(events[-1], ("unconfirmed", None))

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

    def interruption(self, markers, settlement_reserve=0):
        broker = foundry.broker
        allocator = broker.ColabAllocator(10, now=lambda: 0)
        allocator.binary = broker.COLAB_WRAPPER
        allocator.settlement_reserve = settlement_reserve
        allocator.watch = {"capacity_seconds": 62 + settlement_reserve}
        remaining = Mock(side_effect=[45, broker.LeaseError(410, "expired")])
        proc = Mock(pid=1)
        proc.communicate.side_effect = [
            broker.subprocess.TimeoutExpired("new", 0.5), ("", markers)]
        with patch.object(broker.subprocess, "Popen") as spawn, \
                patch.object(broker.os, "killpg") as kill, \
                patch.object(broker.time, "monotonic", return_value=100):
            spawn.return_value.__enter__.return_value = proc
            with self.assertRaises(broker.ProviderError) as raised:
                allocator.allocate("original", "l4", None, remaining)
            spawn.assert_called_once()
            kill.assert_called_once_with(proc.pid, broker.signal.SIGTERM)
        self.assertEqual(spawn.call_args.kwargs["env"]["FOUNDRY_DEADLINE"], "118")
        self.assertEqual(allocator.events[-1], dict(event="interrupted"))
        return raised.exception.kind, allocator

    def test_capacity_reserves_teardown_and_parent_leaves_ownership_grace(self):
        kind, allocator = self.interruption(f"{provider.POST}\n{provider.ENDPOINT} cutoff-match\n")
        self.assertEqual(kind, "allocation_uncertain")
        self.assertEqual(allocator.endpoints["original"], "cutoff-match")
        self.assertIn("original", allocator.uncertain)

    def test_foundry_reserves_settlement_telemetry_and_policy(self):
        watch = foundry.watch
        settlement = (2 * watch.SETTLEMENT_TELEMETRY_TIMEOUT + watch.POLICY_TIMEOUT
                      + watch.POLICY_STOP_TIMEOUT)
        self.assertEqual(watch.SETTLEMENT_RESERVE_SECONDS, settlement)
        _, allocator = self.interruption(provider.POST, watch.SETTLEMENT_RESERVE_SECONDS)
        _, _, approval = foundry.config(spec())
        broker = foundry.broker.BoundedBroker(approval, allocator, approval.max_cu, approval.max_minutes,
                                              foundry.broker.RATE_UPPER_BOUNDS, now=lambda: 0)
        self.assertEqual(broker._time_reserve, 42 + 5 + settlement)
        self.assertEqual(watch.ADMISSION_RESERVE_SECONDS, broker._time_reserve)

    def test_killed_read_only_precheck_did_not_submit(self):
        kind, allocator = self.interruption(f"{provider.NOTEBOOK} 00000000-0000-4000-a000-000000000000\n")
        self.assertEqual(kind, "allocation_not_submitted")
        self.assertNotIn("original", allocator.uncertain)


class TransportTests(unittest.TestCase):
    def test_auth_vs_post_failure_and_single_post_reconciliation(self):
        self.enterContext(patch.dict(os.environ))
        class ProtocolError(Exception):
            """The nesting and exception arguments mirror urllib3's disconnect."""

        private = "https://private.invalid/?nbh=private Authorization: secret Cookie: secret"
        failure = ConnectionError(ProtocolError(private, http.client.RemoteDisconnected(private)))
        for error, category in ((failure, "RemoteDisconnected"), (TimeoutError(private), "TimeoutError")):
            for stage in ("auth_prepare", "http_post"):
                for fresh in (False, True):
                    with self.subTest(stage=stage, fresh=fresh, category=category):
                        self.check_failure(stage, fresh, error, category)

    def check_failure(self, stage, fresh, error, category):
        clock = [0]
        order, lines, diagnostics = [], [], []
        notebook, ticket = "original-notebook", "xsrf-secret"
        url = f"https://private.invalid/assign?nbh={notebook}"
        class Assignment:
            pass

        assigned = Assignment()
        assignments = {}
        client = Mock()
        client.list_assignments.return_value = []
        client._get_assignment.side_effect = lambda key: assignments.get(key, SimpleNamespace(token=ticket))
        session = Mock(_max_refresh_attempts=2)
        send = session.send
        session.get_adapter.return_value.close.side_effect = lambda: order.append("close")
        prepared = SimpleNamespace(url=url, headers={"X-Goog-Colab-Token": ticket,
                                                   "Authorization": "Bearer secret", "Cookie": "secret"})

        def transport(actual):
            self.assertIs(actual, prepared)
            order.append("post")
            assignments[notebook] = assigned
            clock[0] += .5
            raise error

        def request(*, allow_redirects):
            self.assertFalse(allow_redirects)
            self.assertEqual(session._max_refresh_attempts, 0)
            order.append("auth")
            clock[0] += .25
            if stage == "auth_prepare":
                raise error
            return session.send(prepared)

        def post(*args):
            self.assertEqual(args, (notebook, ticket))
            return provider.allocation_request(session, request, lines.append,
                                               fresh_connection=fresh, now=lambda: clock[0])

        send.side_effect = transport
        client._post_assignment.side_effect = post
        def sleep(delay):
            clock[0] += delay

        def assign():
            return provider.assign_once(client, (notebook,), Assignment, diagnostics.append,
                                        lines.append, sleep, deadline=13, now=lambda: clock[0])

        if stage == "auth_prepare":
            with self.assertRaises(provider.AllocationStopped):
                assign()
            self.assertEqual(order, ["auth"])
        else:
            self.assertIs(assign(), assigned)
            self.assertEqual(order, ["auth", "close", "post"] if fresh else ["auth", "post"])
        client._post_assignment.assert_called_once_with(notebook, ticket)
        self.assertEqual(client._get_assignment.call_args_list, [call(notebook)] * 2)
        self.assertEqual(send.call_count, int(stage == "http_post"))
        if fresh and stage == "http_post":
            session.get_adapter.assert_called_once_with(url)
        else:
            session.get_adapter.assert_not_called()
        self.assertIs(session.send, send)
        self.assertEqual(session._max_refresh_attempts, 2)
        self.assertEqual(diagnostics, [provider.diagnostic("assign", category)])
        expected = f"FOUNDRY_COLAB_TRANSPORT assign {stage} {category} none {int(fresh)} "
        self.assertEqual(lines, [expected + ("250" if stage == "auth_prepare" else "500")])
