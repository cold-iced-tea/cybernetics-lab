"""Timing bounds for one Foundry allocation and read-only reconciliation."""

import os

POST_TIMEOUT = 55
POLL_TIMEOUT = 10
POLL_DELAYS = (3, 10, 15, 30, 45, 60, 90)


def request_timeout(deadline, limit, now):
    left = deadline - now()
    if left <= 0:
        raise TimeoutError("capacity window expired")
    os.environ["COLAB_CLI_REQUEST_TIMEOUT"] = str(min(limit, left))
