"""Foundry's bounded Colab allocation wrapper and sanitized diagnostic protocol."""
import contextlib
import functools
import http.client
import logging
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
import uuid

from foundry_capacity import (
    POLL_DELAYS, POLL_TIMEOUT, POST_TIMEOUT, RECONCILIATION_SECONDS, RETRY_POLL_DELAYS,
    RETRY_WINDOW_SECONDS, WAKEUP_CUSHION, request_timeout, validate_max_assign_attempts,
)
import foundry_policy

PHASES = ("assign", "poll_reconcile", "ssh_ready", "vram_probe", "teardown", "usage")
CATEGORIES = (
    "RemoteDisconnected", "HTTPError", "TimeoutError", "ColabRequestError",
    "ConnectionError", "TooManyAssignmentsError", "CommandError", "UnverifiedState",
)
DIAGNOSTIC = re.compile(
    rf"FOUNDRY_COLAB ({'|'.join(PHASES)}) ({'|'.join(CATEGORIES)}) (none|[1-5][0-9]{{2}})"
)
TRANSPORT_STAGES = ("auth_prepare", "http_post")
TRANSPORT_DIAGNOSTIC = re.compile(
    rf"FOUNDRY_COLAB_TRANSPORT assign ({'|'.join(TRANSPORT_STAGES)}) "
    rf"({'|'.join(CATEGORIES)}|Success) (none|[1-5][0-9]{{2}}) ([01]) ([0-9]{{1,9}})(?: ([1-4]))?"
)
FRESH_CONNECTION_ENV = "FOUNDRY_FRESH_CONNECTION"
ATTEMPTS_ENV = "FOUNDRY_MAX_ASSIGN_ATTEMPTS"
CAPACITY_ENV = "FOUNDRY_CAPACITY_SECONDS"
REFUSAL = "FOUNDRY_COLAB_CAPACITY_REFUSED"
NO_POST = "FOUNDRY_COLAB_NO_POST"
POST = "FOUNDRY_COLAB_POST"
NOTEBOOK = "FOUNDRY_COLAB_NOTEBOOK"
ENDPOINT = "FOUNDRY_COLAB_ENDPOINT"
ENDPOINT_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.~-]{0,255}")


def diagnostic(phase, category, http_status=None):
    return dict(phase=phase, category=category, http_status=http_status)


def parse_diagnostics(stderr):
    return [
        diagnostic(phase, category, None if status == "none" else int(status))
        for line in stderr.splitlines() if (match := DIAGNOSTIC.fullmatch(line))
        for phase, category, status in [match.groups()]
    ]


def parse_transport_diagnostics(stderr):
    return [
        diagnostic("assign", category, None if status == "none" else int(status))
        | dict(stage=stage, fresh_connection=fresh == "1", elapsed_ms=int(elapsed),
               attempt=int(attempt or 1))
        for line in stderr.splitlines() if (match := TRANSPORT_DIAGNOSTIC.fullmatch(line))
        for stage, category, status, fresh, elapsed, attempt in [match.groups()]
    ]


def classify(error, phase):
    # requests and urllib3 can nest RemoteDisconnected in exception arguments.
    pending = [error]
    seen = set()
    category, status = "CommandError", None
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        response = getattr(current, "response", None)
        code = getattr(response, "status_code", getattr(current, "status_code", None))
        if type(code) is int and 100 <= code <= 599 and status is None:
            status = code
        kind = type(current).__name__
        if isinstance(current, http.client.RemoteDisconnected):
            category = "RemoteDisconnected"
        elif category == "CommandError":
            if isinstance(current, TimeoutError) or kind in (
                "Timeout", "ReadTimeout", "ConnectTimeout", "ReadTimeoutError", "ConnectTimeoutError",
            ):
                category = "TimeoutError"
            elif isinstance(current, ConnectionError):
                category = "ConnectionError"
            elif kind in CATEGORIES:
                category = kind
        pending.extend(value for value in (*current.args, current.__cause__, current.__context__)
                       if isinstance(value, BaseException))
    return diagnostic(phase, category, status)


class AllocationStopped(Exception):
    """The wrapper already emitted its sanitized failure."""


def verified_list(reply, field):
    # Check before upstream normalizes 204, missing and null to [].
    if not isinstance(getattr(reply, field, None), list):
        raise ValueError("missing explicit assignment list")
    return reply


def ticket_ok(ticket, ticket_type, nbh):
    return (isinstance(ticket, ticket_type) and getattr(ticket, "nbh", None) == nbh
            and isinstance(ticket.token, str) and bool(ticket.token.strip()))


def retry_poll(client, args, assignment_type, ticket_type, cutoff, now, emit, event, nbh):
    """Reserve independent views and a final exact lookup inside one poll."""
    start = now()
    end = min(cutoff, start + POLL_TIMEOUT)
    share = (end - start) / 3

    def read(lookup, limit):
        try:
            request_timeout(limit, POLL_TIMEOUT, now)
            result = lookup()
            if now() < limit:
                return result
            raise TimeoutError()
        except Exception as error:
            failure = classify(error, "poll_reconcile")
            emit(failure)
            event("lookup_error", failure["http_status"])
            return None

    def exact():
        return client._get_assignment(*args)

    found = read(exact, start + share)
    listed = read(client.list_assignments, start + 2 * share)
    if not isinstance(listed, list) or found is None or now() >= end:
        return None
    if not isinstance(found, assignment_type) and not ticket_ok(found, ticket_type, nbh):
        event("lookup_error")
        return None
    if listed:
        if len(listed) == 1 and isinstance(found, ticket_type):
            # ListedAssignment carries an endpoint but no notebook identity.
            found = read(exact, end)
        if (len(listed) != 1 or not isinstance(found, assignment_type)
                or not ENDPOINT_ID.fullmatch(getattr(found, "endpoint", "") or "")
                or getattr(listed[0], "endpoint", None) != found.endpoint):
            event("unexpected_assignment")
            return None
    if isinstance(found, assignment_type):
        return found
    event("pending")
    return found


def assign_bounded(client, args, assignment_type, emit, mark, sleep=time.sleep, *,
                   deadline=float("inf"), now=time.monotonic, event=lambda *_: None,
                   identify=lambda _: None, before_post=lambda _: None,
                   post_sent=lambda: True, max_assign_attempts=1, ticket_type=None,
                   admit_retry=lambda _: False, expected_nbh=None):
    validate_max_assign_attempts(max_assign_attempts)
    attempt = 1

    def record(name, status=None):
        event(name, status, attempt)

    try:
        request_timeout(deadline, POST_TIMEOUT, now)
        listed = client.list_assignments()
        if not isinstance(listed, list):
            raise ValueError("unverified assignment list")
        if listed:
            emit(diagnostic("assign", "TooManyAssignmentsError"))
            record("busy")
            mark(NO_POST)
            raise AllocationStopped()
        request_timeout(deadline, POST_TIMEOUT, now)
        assignment = client._get_assignment(*args)
        if isinstance(assignment, assignment_type):
            identify(assignment)
            record("assigned")
            return assignment
        if ticket_type is not None and (not expected_nbh or not ticket_ok(assignment, ticket_type, expected_nbh)):
            raise ValueError("unverified notebook ticket")
        ticket = assignment.token
        request_timeout(deadline, POST_TIMEOUT, now)
    except AllocationStopped:
        raise
    except Exception as error:
        failure = classify(error, "assign")
        emit(failure)
        record("precheck", failure["http_status"])
        mark(NO_POST)
        raise AllocationStopped() from None

    while True:
        record("creating")
        before_post(attempt)
        try:
            result = client._post_assignment(args[0], ticket, *args[1:])
            identify(result)
            record("assigned")
            return result
        except Exception as error:
            failure = classify(error, "assign")
            emit(failure)
        status, category = failure["http_status"], failure["category"]
        if category == "TooManyAssignmentsError" and attempt == 1:
            record("busy", status)
            mark(NO_POST)
            raise AllocationStopped()
        if status == 412 and attempt == 1 and post_sent():
            record("refused", status)
            mark(REFUSAL)
            raise AllocationStopped()

        record("ambiguous", status)
        if (attempt >= max_assign_attempts or not post_sent() or status == 412
                or category == "TooManyAssignmentsError"
                or not (status in (502, 503, 504) or (status is None and
                        category in ("RemoteDisconnected", "ConnectionError", "TimeoutError")))):
            break

        # Leave room for a complete POST and final reconciliation after the gate.
        cutoff = deadline - RETRY_WINDOW_SECONDS
        candidate = None
        for delay in RETRY_POLL_DELAYS:
            if now() + delay + POLL_TIMEOUT + WAKEUP_CUSHION >= cutoff:
                candidate = None
                break
            sleep(delay)
            if now() + POLL_TIMEOUT >= cutoff:
                candidate = None
                break
            candidate = retry_poll(client, args, assignment_type, ticket_type, cutoff, now, emit, record, expected_nbh)
            if candidate is None:
                break
            if not isinstance(candidate, ticket_type):
                identify(candidate)
                record("reconciled")
                return candidate
        if candidate is None:
            record("retry_held")
            break
        try:
            admitted = admit_retry(attempt)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            admitted = False
        if not admitted or now() >= cutoff:
            record("retry_held")
            break
        try:
            request_timeout(deadline, POST_TIMEOUT, now)
        except TimeoutError:
            record("retry_held")
            break
        ticket = candidate.token
        attempt += 1

    end = min(deadline, now() + RECONCILIATION_SECONDS)
    for delay in POLL_DELAYS:
        until_latest_start = end - POLL_TIMEOUT - WAKEUP_CUSHION - now()
        if until_latest_start <= 0:
            break
        sleep(min(delay, until_latest_start))
        remaining = end - now()
        if remaining <= 0:
            break
        # The cushion protects a full lookup. After a longer oversleep, use
        # any remaining time for the read-only lookup under the same cutoff.
        try:
            request_timeout(end, POLL_TIMEOUT, now)
        except TimeoutError:
            # The cutoff can pass between the wake check and timeout setup.
            break
        try:
            found = client._get_assignment(*args)
            if isinstance(found, assignment_type):
                identify(found)
                record("reconciled")
                return found
            record("pending")
        except Exception as error:
            failure = classify(error, "poll_reconcile")
            emit(failure)
            record("lookup_error", failure["http_status"])
        if delay >= until_latest_start:
            break
    record("unconfirmed")
    raise AllocationStopped()


def strict_sessions(state):
    # Upstream sync_sessions suppresses auth SystemExit when the local store is empty.
    try:
        return state.store.list(), state.client.list_assignments()
    except SystemExit:
        raise RuntimeError("could not authenticate Colab sessions") from None


def raw_usage(info):
    return (f"Current balance: {info.paid_compute_units_balance!r} compute units\n"
            f"Usage rate: {info.consumption_rate_hourly!r}/hr\n"
            f"Active assignments: {info.assignments_count}")


def allocation_request(session, request, mark, *, fresh_connection, now=time.monotonic,
                       attempt=None, on_send=lambda: None):
    # AuthorizedSession prepares credentials before requests calls send on the API session.
    # Credential refresh uses a separate session and leaves this boundary untouched.
    stage = "auth_prepare"
    started = now()
    status = None
    send = session.send
    refresh_attempts = session._max_refresh_attempts

    def send_post(prepared, **kwargs):
        nonlocal stage, started, status
        if fresh_connection:
            session.get_adapter(prepared.url).close()
        stage, started = "http_post", now()
        on_send()
        response = send(prepared, **kwargs)
        if type(response.status_code) is int and 100 <= response.status_code <= 599:
            status = response.status_code
        return response

    def transport(category, http_status):
        elapsed = int(1000 * (now() - started))
        suffix = "" if attempt is None else f" {attempt}"
        mark(f"FOUNDRY_COLAB_TRANSPORT assign {stage} {category} "
             f"{http_status or 'none'} {int(fresh_connection)} {elapsed}{suffix}")

    session.send = send_post
    session._max_refresh_attempts = 0
    try:
        result = request(allow_redirects=False)
    except Exception as error:
        failure = classify(error, "assign")
        transport(failure["category"], failure["http_status"] or status)
        raise
    else:
        if attempt is not None:
            transport("Success", status)
        return result
    finally:
        session.send = send
        session._max_refresh_attempts = refresh_attempts


def main():
    import urllib3.util.connection

    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET
    from colab_cli import auto_update
    from colab_cli.cli import main as cli
    from colab_cli.client import (Assignment, Client, GetAssignmentResponse, ListedAssignments,
                                  ListRuntimesResponse, uuid_to_web_safe_base64)
    from colab_cli.commands import session, usage
    from colab_cli.common import State, state

    auto_update.run_background_check = lambda: None
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    fresh_connection = os.environ.get(FRESH_CONNECTION_ENV) == "1"
    phase = {"new": "assign", "exec": "vram_probe", "ssh": "ssh_ready",
             "usage": "usage", "stop": "teardown", "reconcile": "teardown",
             "stop-endpoint": "teardown"}.get(command, "poll_reconcile")
    stderr = sys.stderr
    emitted = set()

    def mark(line):
        print(line, file=stderr, flush=True)

    def emit(value):
        line = "FOUNDRY_COLAB {phase} {category} {http_status}".format(
            **(value | {"http_status": value["http_status"] or "none"}))
        if line not in emitted:
            emitted.add(line)
            mark(line)

    started = time.monotonic()

    def event(name, status, attempt):
        code = status if status is not None and 400 <= status <= 599 else 0
        mark(f"FOUNDRY {name} {code} {int(1000 * (time.monotonic() - started))} {attempt}")

    entered = False
    active_attempt = 0
    sent = False
    if command == "sessions":
        State.sync_sessions = strict_sessions
    if command == "usage":
        usage.format_consumption_status = raw_usage

    def identify(assignment):
        if ENDPOINT_ID.fullmatch(assignment.endpoint):
            mark(f"{ENDPOINT} {assignment.endpoint}")

    if command == "new":
        max_attempts = validate_max_assign_attempts(int(os.environ.get(ATTEMPTS_ENV, "1")))
        capacity = int(os.environ.get(CAPACITY_ENV, "0"))
        deadline = float(os.environ.get("FOUNDRY_DEADLINE", "inf"))
        if not math.isfinite(deadline):
            deadline = time.monotonic() + 3 * POST_TIMEOUT + RECONCILIATION_SECONDS

        def before_post(attempt):
            nonlocal active_attempt, sent
            active_attempt, sent = attempt, False
            if max_attempts == 1:
                # Preserve the conservative single-attempt ownership marker.
                mark(POST)

        def assign(client, notebook_hash, variant=None, accelerator=None, shape=None):
            nonlocal entered
            if entered:
                raise AllocationStopped()
            entered = True
            mark(f"{NOTEBOOK} {notebook_hash}")
            return assign_bounded(
                client, (notebook_hash, variant, accelerator, shape), Assignment, emit, mark,
                deadline=deadline, event=event, identify=identify, before_post=before_post,
                post_sent=lambda: sent, max_assign_attempts=max_attempts, ticket_type=GetAssignmentResponse,
                expected_nbh=uuid_to_web_safe_base64(notebook_hash),
                admit_retry=lambda attempt: foundry_policy.admit_retry(capacity, max_attempts, attempt, deadline),
            )

        Client.assign = assign

    original_issue = Client._issue_request

    def issue_request(client, endpoint, method, *args, **kwargs):
        reply = original_issue(client, endpoint, method, *args, **kwargs)
        schema = kwargs.get("schema")
        if schema is ListedAssignments:
            return verified_list(reply, "assignments")
        if schema is ListRuntimesResponse:
            return verified_list(reply, "runtimes")
        return reply

    def request_expired(*_):
        raise TimeoutError("Colab request deadline expired")

    def mark_send():
        nonlocal sent
        if active_attempt == 0 or sent:
            raise AllocationStopped()
        sent = True
        mark(f"{POST} {active_attempt}")

    if command == "new":
        signal.signal(signal.SIGALRM, request_expired)

    def request(client, endpoint, method="GET", *args, **kwargs):
        try:
            if command != "new":
                return issue_request(client, endpoint, method, *args, **kwargs)
            # Socket timeouts do not bound a whole request, including credential refresh.
            left = float(os.environ["FOUNDRY_REQUEST_DEADLINE"]) - time.monotonic()
            if left <= 0:
                raise TimeoutError("Colab request deadline expired")
            signal.setitimer(signal.ITIMER_REAL, left)
            try:
                if method.upper() != "POST":
                    return issue_request(client, endpoint, method, *args, **kwargs)
                return allocation_request(
                    client.session, functools.partial(issue_request, client, endpoint, method, *args, **kwargs),
                    mark, fresh_connection=fresh_connection, attempt=active_attempt, on_send=mark_send,
                )
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
        except Exception as error:
            if command != "new":
                emit(classify(error, phase))
            raise

    Client._issue_request = request

    # Upstream's debug logger and rich exceptions can expose provider data.
    logging.disable(logging.CRITICAL)
    with open(os.devnull, "w") as sink, contextlib.redirect_stderr(sink):
        try:
            if command == "reconcile":
                notebook, tier = sys.argv[2:]
                variant, accelerator, shape = session.resolve_runtime_options(gpu=tier)
                found = state.client._get_assignment(uuid.UUID(notebook), variant, accelerator, shape)
                if isinstance(found, Assignment):
                    identify(found)
            elif command == "stop-endpoint":
                endpoint, = sys.argv[2:]
                if not ENDPOINT_ID.fullmatch(endpoint):
                    raise ValueError("invalid Colab endpoint")
                state.client.unassign(endpoint)
                for name, local in state.store.list().items():
                    if local.endpoint == endpoint:
                        state.store.remove(name)
            else:
                cli()
        except AllocationStopped:
            return 1
        except SystemExit as error:
            # Click exits with 0 on successful commands. Internal commands must return normally.
            if error.code != 0 or command in ("reconcile", "stop-endpoint"):
                emit(diagnostic(phase, "CommandError"))
                return 1
        except Exception as error:
            emit(classify(error, phase))
            return 1
        finally:
            if command == "new" and not entered:
                mark(NO_POST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
