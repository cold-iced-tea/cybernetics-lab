"""No provider calls. Exercise one simulated assignment with a virtual clock."""
import http.client
import os
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import colab_foundry as foundry
import colab_provider as provider
from test_colab_foundry import spec


class WatchTests(unittest.TestCase):
    def test_attempt_budget_is_pinned_and_validated(self):
        single = foundry.plan(spec())
        self.assertEqual(single["max_assign_attempts"], 1)
        self.assertEqual(single, foundry.plan(spec() | dict(max_assign_attempts=1)))
        self.assertNotEqual(single["digest"], foundry.plan(spec() | dict(max_assign_attempts=4))["digest"])
        for invalid in (0, -1, 5, True, False, 2.0, "2"):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "max_assign_attempts"):
                    foundry.prepare(spec() | dict(max_assign_attempts=invalid))
                with self.assertRaisesRegex(ValueError, "max_assign_attempts"):
                    foundry.watch.decide(single | dict(max_assign_attempts=invalid), "retry",
                                         "idle", time.monotonic() + 600)

    def test_retry_policy_requires_empty_views_time_and_attempt_headroom(self):
        report = foundry.plan(spec() | dict(max_assign_attempts=3))
        cases = [(600, 600, 1, "idle", "RETRY"), (600, 600, 3, "idle", "HOLD"),
                 (390, 600, 1, "idle", "HOLD"), (600, 390, 1, "idle", "HOLD"),
                 (600, 600, 1, "uncertain", "HOLD"), (600, 600, 0, "idle", "HOLD")]
        for seconds, capacity, used, observation, expected in cases:
            with self.subTest(seconds=seconds, capacity=capacity, used=used, observation=observation):
                result = foundry.watch.decide(report | dict(capacity_seconds=capacity), "retry",
                                              observation, time.monotonic() + seconds,
                                              assign_attempts_used=used)
                self.assertEqual(result["decision"], expected)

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

        def event(name, http_status, attempt):
            events.append((name, http_status))

        try:
            result = provider.assign_bounded(Client(), args, Assigned, emit, markers.append, advance,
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
        self.assertEqual(allocator.events[-1], dict(event="interrupted", attempt=1))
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


class RetryTests(unittest.TestCase):
    class Assignment(SimpleNamespace):
        pass

    class Ticket(SimpleNamespace):
        pass

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        self.now = 0
        self.notebook = uuid.UUID("00000000-0000-4000-a000-000000000000")
        self.assigned = self.Assignment(endpoint="owned-endpoint", notebook_hash=self.notebook)
        self.client = Mock()
        self.client.list_assignments.return_value = []
        self.client._get_assignment.side_effect = self.ticket
        self.client._post_assignment.side_effect = self.error(503)
        self.events = []
        self.lookups = []
        self.marks = []
        self.emit = Mock()
        self.admit = Mock(return_value=True)

    def error(self, code):
        error = RuntimeError("synthetic secret")
        error.status_code = code
        return error

    def ticket(self, notebook):
        self.assertIs(notebook, self.notebook)
        self.lookups.append((self.now, float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"])))
        return self.Ticket(nbh="encoded", token=f"synthetic-ticket-{len(self.lookups)}")

    def sleep(self, delay):
        self.now += delay

    def allocate(self, deadline=600, attempts=3):
        return provider.assign_bounded(
            self.client, (self.notebook,), self.Assignment, self.emit, self.marks.append, self.sleep,
            deadline=deadline, now=lambda: self.now, event=lambda *args: self.events.append(args),
            max_assign_attempts=attempts, ticket_type=self.Ticket, admit_retry=self.admit, expected_nbh="encoded",
        )

    def test_explicit_list_required(self):
        for field in ("runtimes", "assignments"):
            for reply in (None, SimpleNamespace(), SimpleNamespace(**{field: None})):
                with self.assertRaises(ValueError):
                    provider.verified_list(reply, field)
            reply = SimpleNamespace(**{field: []})
            self.assertIs(provider.verified_list(reply, field), reply)

    def test_wrong_ticket_never_admitted(self):
        for first in (True, False):
            self.client.reset_mock()
            wrong = self.Ticket(nbh="other", token="next")
            self.client._get_assignment.side_effect = ([wrong] if first else
                [self.Ticket(nbh="encoded", token="start"), wrong] + [wrong]*7)
            with self.assertRaises(provider.AllocationStopped):
                self.allocate()
            self.assertEqual(self.client._post_assignment.call_count, 0 if first else 1)
            self.admit.assert_not_called()

    def test_timeout_still_checks_second_view(self):
        def timeout(_):
            self.now += float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"])
            raise TimeoutError()
        self.client._get_assignment.side_effect = timeout
        candidate = provider.retry_poll(self.client, (self.notebook,), self.Assignment, self.Ticket,
                                        9, lambda: self.now, self.emit, lambda *_: None, "encoded")
        self.assertIsNone(candidate)
        self.client.list_assignments.assert_called_once()
        self.assertEqual(self.now, 3)
        self.assertEqual(float(os.environ["COLAB_CLI_REQUEST_TIMEOUT"]), 3)

    def test_503_then_success_on_same_uuid_with_last_fresh_ticket(self):
        self.client._post_assignment.side_effect = [self.error(503), self.assigned]
        self.assertIs(self.allocate(), self.assigned)
        self.assertEqual(self.client._post_assignment.call_args_list,
                         [call(self.notebook, "synthetic-ticket-1"),
                          call(self.notebook, "synthetic-ticket-4")])
        self.assertEqual([c[0] for c in self.client.mock_calls], [
            "list_assignments", "_get_assignment", "_post_assignment",
            "_get_assignment", "list_assignments", "_get_assignment", "list_assignments",
            "_get_assignment", "list_assignments", "_post_assignment",
        ])
        self.admit.assert_called_once_with(1)
        self.assertEqual(self.events[-1], ("assigned", None, 2))

    def test_late_assignment_from_either_view_skips_another_post(self):
        for view in ("notebook", "list"):
            with self.subTest(view=view):
                self.client.reset_mock()
                self.client._get_assignment.side_effect = [
                    self.Ticket(nbh="encoded", token="first"), self.Ticket(nbh="encoded", token="next"),
                    self.assigned if view == "notebook" else self.Ticket(nbh="encoded", token="last"), self.assigned,
                ]
                self.client.list_assignments.side_effect = [[], [], [SimpleNamespace(endpoint="owned-endpoint")] if view == "list" else []]
                self.assertIs(self.allocate(), self.assigned)
                self.client._post_assignment.assert_called_once()
                self.assertEqual(self.client.list_assignments.call_count, 3)
                self.assertEqual(self.client._get_assignment.call_count, 4 if view == "list" else 3)
                self.assertEqual(self.events[-1], ("reconciled", None, 1))
                self.admit.assert_not_called()

    def test_refusal_and_too_many_assignments_stop_on_first_attempt(self):
        class TooManyAssignmentsError(Exception):
            pass

        for error, marker in ((self.error(412), provider.REFUSAL),
                              (TooManyAssignmentsError("synthetic secret"), provider.NO_POST)):
            with self.subTest(error=type(error).__name__):
                self.marks.clear()
                self.client.reset_mock()
                self.client._post_assignment.side_effect = error
                with self.assertRaises(provider.AllocationStopped):
                    self.allocate()
                self.client._post_assignment.assert_called_once()
                self.client._get_assignment.assert_called_once_with(self.notebook)
                self.admit.assert_not_called()
                self.assertEqual(self.marks, [marker])

    def test_second_attempt_refusal_keeps_first_attempt_ambiguous(self):
        self.client._post_assignment.side_effect = [self.error(503), self.error(412)]
        with self.assertRaises(provider.AllocationStopped):
            self.allocate()
        self.assertEqual(self.client._post_assignment.call_count, 2)
        self.assertEqual(self.events[-1], ("unconfirmed", None, 2))
        self.assertNotIn(provider.REFUSAL, self.marks)

    def test_only_allowed_post_failures_retry(self):
        cases = [
            (self.error(502), True), (self.error(504), True),
            (http.client.RemoteDisconnected(), True), (ConnectionResetError(), True),
            (TimeoutError(), True), (self.error(429), False), (self.error(500), False),
        ]
        for error, allowed in cases:
            with self.subTest(error=type(error).__name__, status=getattr(error, "status_code", None)):
                self.client.reset_mock()
                self.now = 0
                self.client._post_assignment.side_effect = [error, self.assigned]
                if allowed:
                    self.assertIs(self.allocate(), self.assigned)
                else:
                    with self.assertRaises(provider.AllocationStopped):
                        self.allocate()
                self.assertEqual(self.client._post_assignment.call_count, 2 if allowed else 1)

    def test_lookup_error_or_unexpected_assignment_halts_retries_and_reconciles(self):
        cases = [(TimeoutError("synthetic secret"), [], "lookup_error"),
                 (self.Ticket(nbh="encoded", token="next"), ConnectionError("synthetic secret"), "lookup_error"),
                 (self.Ticket(nbh="encoded", token="next"), [self.Assignment(endpoint="unknown")], "unexpected_assignment")]
        for found, listed, event in cases:
            with self.subTest(event=event, listed=type(listed).__name__):
                self.client.reset_mock()
                self.now = 0
                self.events.clear()
                self.client._get_assignment.side_effect = [
                    self.Ticket(nbh="encoded", token="first"), found,
                    *[self.Ticket(nbh="encoded", token="last")] * len(provider.POLL_DELAYS),
                ]
                self.client.list_assignments.side_effect = [[], listed]
                with self.assertRaises(provider.AllocationStopped):
                    self.allocate()
                self.client._post_assignment.assert_called_once()
                self.assertEqual(self.client.list_assignments.call_count, 2)
                self.assertIn((event, None, 1), self.events)
                self.assertEqual(self.events[-1], ("unconfirmed", None, 1))
                self.admit.assert_not_called()

    def test_short_budget_falls_back_to_final_lookup_with_original_deadline(self):
        with self.assertRaises(provider.AllocationStopped):
            self.allocate(deadline=15)
        self.client._post_assignment.assert_called_once()
        self.client.list_assignments.assert_called_once()
        self.admit.assert_not_called()
        self.assertEqual(self.lookups, [(0, 15), (3, 10)])
        self.assertEqual(self.events[-1], ("unconfirmed", None, 1))

    def test_policy_denial_or_expiry_after_decision_stops_before_post(self):
        for wait, verdict in ((0, False), (13, True)):
            with self.subTest(wait=wait, verdict=verdict):
                self.now = 0
                self.client.reset_mock()
                self.admit.reset_mock()
                self.admit.side_effect = lambda _: self.sleep(wait) or verdict
                with self.assertRaises(provider.AllocationStopped):
                    self.allocate(deadline=351)
                self.client._post_assignment.assert_called_once()
                self.admit.assert_called_once_with(1)
                self.assertEqual(self.events[-1], ("unconfirmed", None, 1))

    def test_exhausted_attempts_leave_full_final_lookup_and_wakeup_cushion(self):
        for attempts in (3, 4):
            with self.subTest(attempts=attempts):
                self.now = 0
                self.lookups.clear()
                self.client.reset_mock()
                self.admit.reset_mock()
                with self.assertRaises(provider.AllocationStopped):
                    self.allocate(deadline=600, attempts=attempts)
                self.assertEqual(self.client._post_assignment.call_count, attempts)
                self.assertEqual(self.admit.call_args_list, [call(n) for n in range(1, attempts)])
                final_started = 30 * (attempts - 1)
                self.assertEqual(self.lookups[-1], (final_started + 241, 10))
                self.assertEqual(self.events[-1], ("unconfirmed", None, attempts))


class TransportTests(unittest.TestCase):
    def test_fresh_adapter_and_sanitized_transport_on_each_attempt(self):
        lines, order = [], []
        session = Mock(_max_refresh_attempts=2)
        prepared = SimpleNamespace(url="https://provider.invalid", headers={"XSRF": "private"})
        session.get_adapter.return_value.close.side_effect = lambda: order.append("close")

        def send(_):
            order.append("post")
            return SimpleNamespace(status_code=503 if order.count("post") == 1 else 200)

        def request(*, allow_redirects):
            self.assertFalse(allow_redirects)
            response = session.send(prepared)
            if response.status_code == 503:
                error = RuntimeError("private")
                error.response = response
                raise error
            return response

        session.send.side_effect = send
        for attempt in (1, 2):
            send_once = lambda: provider.allocation_request(
                session, request, lines.append, fresh_connection=True, now=lambda: 0, attempt=attempt,
            )
            if attempt == 1:
                with self.assertRaises(RuntimeError):
                    send_once()
            else:
                self.assertEqual(send_once().status_code, 200)
        self.assertEqual(order, ["close", "post", "close", "post"])
        self.assertEqual(provider.parse_transport_diagnostics("\n".join(lines)), [
            dict(phase="assign", attempt=1, stage="http_post", category="CommandError",
                 http_status=503, fresh_connection=True, elapsed_ms=0),
            dict(phase="assign", attempt=2, stage="http_post", category="Success",
                 http_status=200, fresh_connection=True, elapsed_ms=0),
        ])
        self.assertNotIn("private", "\n".join(lines))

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
            return provider.assign_bounded(client, (notebook,), Assignment, diagnostics.append,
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
