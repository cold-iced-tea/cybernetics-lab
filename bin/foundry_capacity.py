"""Timing and attempt bounds for Foundry allocation and reconciliation."""

import os

POST_TIMEOUT = 55
MAX_ASSIGN_ATTEMPTS = 4
# Reconciliation sleeps yield to this full lookup window at the deadline.
POLL_TIMEOUT = 10
WAKEUP_CUSHION = 2
RECONCILIATION_SECONDS = 253
POLL_DELAYS = (3, 10, 15, 30, 45, 60, 80)
RETRY_POLL_DELAYS = (5, 10, 15)
RETRY_WINDOW_SECONDS = POST_TIMEOUT + RECONCILIATION_SECONDS
OWNERSHIP_GRACE = 2


def validate_max_assign_attempts(value):
    if type(value) is not int or not 1 <= value <= MAX_ASSIGN_ATTEMPTS:
        raise ValueError("max_assign_attempts must be an integer from 1 to 4")
    return value


def request_timeout(deadline, limit, now):
    start = now()
    end = min(deadline, start + limit)
    if end <= start:
        raise TimeoutError("capacity window expired")
    os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = str(end - start)
    os.environ["FOUNDRY_REQUEST_DEADLINE"] = str(end)
