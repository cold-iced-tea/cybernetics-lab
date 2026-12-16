"""Foundry's one-POST Colab wrapper and its sanitized diagnostic protocol."""
import contextlib
import http.client
import logging
import os
import re
import socket
import sys
import time

from foundry_capacity import POLL_DELAYS, POLL_TIMEOUT, POST_TIMEOUT, request_timeout

PHASES = ("assign", "poll_reconcile", "ssh_ready", "vram_probe", "teardown", "usage")
CATEGORIES = (
    "RemoteDisconnected", "HTTPError", "TimeoutError", "ColabRequestError",
    "ConnectionError", "TooManyAssignmentsError", "CommandError", "UnverifiedState",
)
CAPACITY_CODES = (412, 429, 503)
DIAGNOSTIC = re.compile(
    rf"FOUNDRY_COLAB ({'|'.join(PHASES)}) ({'|'.join(CATEGORIES)}) (none|[1-5][0-9]{{2}})"
)
REFUSAL = "FOUNDRY_COLAB_CAPACITY_REFUSED"
NO_POST = "FOUNDRY_COLAB_NO_POST"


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
                deadline=float("inf"), now=time.monotonic, event=lambda *_: None):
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
    try:
        result = client._post_assignment(args[0], ticket, *args[1:])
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
    empty = True
    for delay in POLL_DELAYS:
        if now() + delay >= deadline:
            empty = False
            break
        sleep(delay)
        try:
            request_timeout(deadline, POLL_TIMEOUT, now)
            found = client._get_assignment(*args)
            if now() >= deadline:
                raise TimeoutError("capacity window expired")
            if isinstance(found, assignment_type):
                event("reconciled")
                return found
            request_timeout(deadline, POLL_TIMEOUT, now)
            # Account-wide state can disprove emptiness but cannot identify the notebook.
            empty = not client.list_assignments() and empty and now() < deadline
            event("pending")
        except Exception as error:
            empty = False
            failure = classify(error, "poll_reconcile")
            emit(failure)
            event("lookup_error", failure["http_status"])
    if empty and status in CAPACITY_CODES:
        event("refused", status)
        mark(REFUSAL)
    else:
        event("unconfirmed")
    raise AllocationStopped()


def main():
    import urllib3.util.connection

    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET
    from colab_cli import auto_update
    from colab_cli.cli import main as cli
    from colab_cli.client import Assignment, Client

    auto_update.run_background_check = lambda: None
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    phase = {"new": "assign", "exec": "vram_probe", "ssh": "ssh_ready",
             "usage": "usage", "stop": "teardown"}.get(command, "poll_reconcile")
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
    if command == "new":
        deadline = float(os.environ.get("FOUNDRY_DEADLINE", "inf"))

        def assign(client, notebook_hash, variant=None, accelerator=None, shape=None):
            nonlocal entered
            if entered:
                raise AllocationStopped()
            entered = True
            return assign_once(client, (notebook_hash, variant, accelerator, shape),
                               Assignment, emit, mark, deadline=deadline, event=event)

        Client.assign = assign

    issue_request = Client._issue_request

    def request(client, endpoint, method="GET", *args, **kwargs):
        try:
            if command != "new" or method.upper() != "POST":
                return issue_request(client, endpoint, method, *args, **kwargs)
            # AuthorizedSession can replay a request on 401. Also block redirects.
            refresh_attempts = client.session._max_refresh_attempts
            client.session._max_refresh_attempts = 0
            kwargs["allow_redirects"] = False
            try:
                return issue_request(client, endpoint, method, *args, **kwargs)
            finally:
                client.session._max_refresh_attempts = refresh_attempts
        except Exception as error:
            if command != "new":
                emit(classify(error, phase))
            raise

    Client._issue_request = request

    # Upstream's debug logger and rich exceptions can expose provider data.
    logging.disable(logging.CRITICAL)
    with open(os.devnull, "w") as sink, contextlib.redirect_stderr(sink):
        try:
            cli()
        except AllocationStopped:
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
