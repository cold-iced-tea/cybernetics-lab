"""Timing bounds for one Foundry allocation and read-only reconciliation."""

import os

POST_TIMEOUT = 55
# Reconciliation sleeps yield to this full lookup window at the deadline.
POLL_TIMEOUT = 10
WAKEUP_CUSHION = 2
RECONCILIATION_SECONDS = 253
POLL_DELAYS = (3, 10, 15, 30, 45, 60, 80)
OWNERSHIP_GRACE = 2


def request_timeout(deadline, limit, now):
    start = now()
    end = min(deadline, start + limit)
    if end <= start:
        raise TimeoutError("capacity window expired")
    os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = str(end - start)
    os.environ["FOUNDRY_REQUEST_DEADLINE"] = str(end)
