"""Foundry's one-POST Colab wrapper and its sanitized diagnostic protocol."""
import contextlib
import http.client
import logging
import math
import os
import re
import signal
import socket
import sys
import time
import uuid

from foundry_capacity import (
    POLL_DELAYS, POLL_TIMEOUT, POST_TIMEOUT, RECONCILIATION_SECONDS, request_timeout,
)

PHASES = ("assign", "poll_reconcile", "ssh_ready", "vram_probe", "teardown", "usage")
CATEGORIES = (
    "RemoteDisconnected", "HTTPError", "TimeoutError", "ColabRequestError",
    "ConnectionError", "TooManyAssignmentsError", "CommandError", "UnverifiedState",
)
DIAGNOSTIC = re.compile(
    rf"FOUNDRY_COLAB ({'|'.join(PHASES)}) ({'|'.join(CATEGORIES)}) (none|[1-5][0-9]{{2}})"
)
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
                "ReadTimeout", "ConnectTimeout", "ReadTimeoutError", "ConnectTimeoutError",
            ):
                category = "TimeoutError"
            elif kind in CATEGORIES:
                category = kind
        pending.extend(value for value in (*current.args, current.__cause__, current.__context__)
                       if isinstance(value, BaseException))
    return diagnostic(phase, category, status)


class AllocationStopped(Exception):
    """The wrapper already emitted its sanitized failure."""


def assign_once(client, args, assignment_type, emit, mark, sleep=time.sleep, *,
                deadline=float("inf"), now=time.monotonic, event=lambda *_: None,
                identify=lambda _: None, before_post=lambda: None):
    try:
        request_timeout(deadline, POST_TIMEOUT, now)
        if client.list_assignments():
            emit(diagnostic("assign", "TooManyAssignmentsError"))
            event("busy")
            mark(NO_POST)
            raise AllocationStopped()
        request_timeout(deadline, POST_TIMEOUT, now)
        assignment = client._get_assignment(*args)
        if isinstance(assignment, assignment_type):
            identify(assignment)
            event("assigned")
            return assignment
        ticket = assignment.token
        request_timeout(deadline, POST_TIMEOUT, now)
    except AllocationStopped:
        raise
    except Exception as error:
        failure = classify(error, "assign")
        emit(failure)
        event("precheck", failure["http_status"])
        mark(NO_POST)
        raise AllocationStopped() from None

    event("creating")
    before_post()
    try:
        result = client._post_assignment(args[0], ticket, *args[1:])
        identify(result)
        event("assigned")
        return result
    except Exception as error:
        failure = classify(error, "assign")
        emit(failure)
    status = failure["http_status"]
    if status == 412:
        event("refused", status)
        mark(REFUSAL)
        raise AllocationStopped()

    event("ambiguous", status)
    end = min(deadline, now() + RECONCILIATION_SECONDS)
    for delay in POLL_DELAYS:
        if now() + delay >= end:
            break
        sleep(delay)
        try:
            request_timeout(end, POLL_TIMEOUT, now)
            found = client._get_assignment(*args)
            if isinstance(found, assignment_type):
                identify(found)
                event("reconciled")
                return found
            event("pending")
        except Exception as error:
            failure = classify(error, "poll_reconcile")
            emit(failure)
            event("lookup_error", failure["http_status"])
    event("unconfirmed")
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


def main():
    import urllib3.util.connection

    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET
    from colab_cli import auto_update
    from colab_cli.cli import main as cli
    from colab_cli.client import Assignment, Client
    from colab_cli.commands import session, usage
    from colab_cli.common import State, state

    auto_update.run_background_check = lambda: None
    command = sys.argv[1] if len(sys.argv) > 1 else ""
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

    def event(name, status=None):
        code = status if status is not None and 400 <= status <= 599 else 0
        mark(f"FOUNDRY {name} {code} {int(1000 * (time.monotonic() - started))}")

    entered = False
    if command == "sessions":
        State.sync_sessions = strict_sessions
    if command == "usage":
        usage.format_consumption_status = raw_usage

    def identify(assignment):
        if ENDPOINT_ID.fullmatch(assignment.endpoint):
            mark(f"{ENDPOINT} {assignment.endpoint}")

    if command == "new":
        deadline = float(os.environ.get("FOUNDRY_DEADLINE", "inf"))
        if not math.isfinite(deadline):
            deadline = time.monotonic() + 3 * POST_TIMEOUT + RECONCILIATION_SECONDS

        def assign(client, notebook_hash, variant=None, accelerator=None, shape=None):
            nonlocal entered
            if entered:
                raise AllocationStopped()
            entered = True
            mark(f"{NOTEBOOK} {notebook_hash}")
            return assign_once(client, (notebook_hash, variant, accelerator, shape),
                               Assignment, emit, mark, deadline=deadline, event=event,
                               identify=identify, before_post=lambda: mark(POST))

        Client.assign = assign

    issue_request = Client._issue_request

    def request_expired(*_):
        raise TimeoutError("Colab request deadline expired")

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
                # AuthorizedSession can replay a request on 401. Also block redirects.
                refresh_attempts = client.session._max_refresh_attempts
                client.session._max_refresh_attempts = 0
                kwargs["allow_redirects"] = False
                try:
                    return issue_request(client, endpoint, method, *args, **kwargs)
                finally:
                    client.session._max_refresh_attempts = refresh_attempts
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
