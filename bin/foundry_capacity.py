"""IPv4 Colab adapter. Exactly one create attempt, followed only by notebook lookups."""
import json
import os
import socket
import sys
import time


def install(client, assignment, status_code, deadline, policy, now=time.monotonic, sleep=time.sleep):
    started = now()
    original = client.assign
    post = client._post_assignment
    entered = posted = False
    status = 0
    os.environ["COLAB_CLI_ASSIGN_RETRIES"] = "0"

    def event(name, code=0):
        code = code if type(code) is int and 400 <= code <= 599 else 0
        print(f"FOUNDRY {name} {code} {int(1000*(now()-started))}", file=sys.stderr, flush=True)

    def timeout(end, creating=False):
        left = end - now()
        if left <= 0:
            raise TimeoutError()
        # Give a slow POST the available time beyond the read-only recovery reserve.
        limit = max(90, left-policy["reconciliation_seconds"]) if creating else 90
        os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = str(min(limit, left))

    def once(self, *args, **kwargs):
        nonlocal posted, status
        if posted:
            raise RuntimeError("duplicate create blocked")
        timeout(deadline, creating=True)
        posted = True
        event("creating")
        try:
            return post(self, *args, **kwargs)
        except Exception as exc:
            status = status_code(exc)
            raise

    def assign(self, notebook_hash, variant=None, accelerator=None, shape=None):
        nonlocal entered
        if entered:
            raise RuntimeError("duplicate assignment blocked")
        entered = True
        args = (notebook_hash, variant, accelerator, shape)
        try:
            timeout(deadline)
            if self.list_assignments():
                event("busy")
                raise SystemExit(76)
            timeout(deadline)
            result = original(self, *args)
            event("assigned")
            return result
        except Exception as exc:
            if not posted:
                event("precheck", status_code(exc))
                raise SystemExit(76) from None
            if status in (400, 401, 403, 412, 429):
                event("refused", status)
                raise SystemExit(76) from None
            event("ambiguous", status)
            end = min(deadline, now() + policy["reconciliation_seconds"])
            for delay in policy["poll_delays"]:
                if now() + delay >= end:
                    break
                sleep(delay)
                try:
                    timeout(end)
                    found = self._get_assignment(*args)
                    if isinstance(found, assignment) and now() < end:
                        event("reconciled")
                        return found
                    event("pending")
                except Exception as error:
                    event("lookup_error", status_code(error))
            event("unconfirmed")
            raise SystemExit(77) from None

    client._post_assignment = once
    client.assign = assign


if __name__ == "__main__":
    import urllib3.util.connection
    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET
    from colab_cli.cli import main
    if sys.argv[1:2] == ["new"]:
        from colab_cli.client import Client, Assignment
        from colab_cli.utils import get_status_code
        install(Client, Assignment, get_status_code, float(os.environ["FOUNDRY_DEADLINE"]),
                json.loads(os.environ["FOUNDRY_POLICY"]))
    main()
