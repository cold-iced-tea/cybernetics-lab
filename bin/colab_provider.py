"""Foundry's one-POST Colab wrapper and its sanitized diagnostic protocol."""
import contextlib
import http.client
import logging
import os
import re
import socket
import sys
import time

PHASES = ("assign", "poll_reconcile", "ssh_ready", "vram_probe", "teardown", "usage")
CATEGORIES = (
    "RemoteDisconnected", "HTTPError", "TimeoutError", "ColabRequestError",
    "ConnectionError", "TooManyAssignmentsError", "CommandError", "UnverifiedState",
)
CAPACITY_CODES = (412, 429, 503)
POLL_DELAYS = (3, 10, 15, 30, 45, 60, 90)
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


def assign_once(client, args, assignment_type, emit, mark, sleep=time.sleep):
    try:
        if client.list_assignments():
            emit(diagnostic("assign", "TooManyAssignmentsError"))
            mark(NO_POST)
            raise AllocationStopped()
        assignment = client._get_assignment(*args)
    except AllocationStopped:
        raise
    except Exception as error:
        emit(classify(error, "assign"))
        mark(NO_POST)
        raise AllocationStopped() from None
    if isinstance(assignment, assignment_type):
        return assignment

    try:
        return client._post_assignment(args[0], assignment.token, *args[1:])
    except Exception as error:
        failure = classify(error, "assign")
        emit(failure)
    status = failure["http_status"]
    if status == 412:
        mark(REFUSAL)
        raise AllocationStopped()

    # Authorization, capacity and transport errors can all follow a POST.
    # Give late VMs time to appear without submitting another allocation.
    os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = "10"
    empty = True
    for delay in POLL_DELAYS:
        sleep(delay)
        try:
            found = client._get_assignment(*args)
            if isinstance(found, assignment_type):
                return found
            rows = client.list_assignments()
            empty = empty and not rows
            if len(rows) == 1 and rows[0].accelerator == args[2] and rows[0].runtime_proxy_info.url:
                sleep(1)
                again = client.list_assignments()
                if (len(again) == 1 and again[0].endpoint == rows[0].endpoint
                        and again[0].accelerator == args[2] and again[0].runtime_proxy_info.url):
                    return again[0]
        except Exception as error:
            empty = False
            emit(classify(error, "poll_reconcile"))
    if empty and status in CAPACITY_CODES:
        mark(REFUSAL)
    raise AllocationStopped()


def main():
    import urllib3.util.connection

    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET
    from colab_cli.cli import main as cli
    from colab_cli.client import Assignment, Client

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

    if command == "new":
        os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = "55"

        def assign(client, notebook_hash, variant=None, accelerator=None, shape=None):
            return assign_once(client, (notebook_hash, variant, accelerator, shape),
                               Assignment, emit, mark)

        Client.assign = assign
    else:
        issue_request = Client._issue_request

        def request(client, *args, **kwargs):
            try:
                return issue_request(client, *args, **kwargs)
            except Exception as error:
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
