"""Run the deterministic watch in a disposable Summonr home, with no provider tools."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from foundry_capacity import RETRY_WINDOW_SECONDS, validate_max_assign_attempts

RITUAL = Path(__file__).with_name("foundry-watch.yaml")
POLICY_TIMEOUT = 10
POLICY_STOP_TIMEOUT = 5
SETTLEMENT_TELEMETRY_TIMEOUT = 10
POLICY_RESERVE_SECONDS = POLICY_TIMEOUT + POLICY_STOP_TIMEOUT
SETTLEMENT_RESERVE_SECONDS = 2 * SETTLEMENT_TELEMETRY_TIMEOUT + POLICY_RESERVE_SECONDS
# The broker reserves 47 seconds for a 10-second stop timeout and monitoring.
ADMISSION_RESERVE_SECONDS = 47 + SETTLEMENT_RESERVE_SECONDS


def decide(report, phase, observation, deadline, queue_left=0, *, assign_attempts_used=0):
    attempts = validate_max_assign_attempts(report.get("max_assign_attempts", 1))
    if type(assign_attempts_used) is not int or not 0 <= assign_attempts_used <= attempts:
        raise ValueError("invalid assign_attempts_used")
    facts = dict(phase=phase, observation=observation, queue_left=max(0, int(queue_left)),
                 remaining=max(0, int(deadline-time.monotonic())), capacity=report["capacity_seconds"],
                 max_assign_attempts=attempts, assign_attempts_used=assign_attempts_used)
    target = Path.home()/".cache/agent-targets"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix="fw.") as home:
        env = dict(os.environ, SUMMONR_HOME=home)
        env.pop("SUMMONR_SOCKET", None)
        cmd = ["summonr", "run", str(RITUAL), "--wait", "--brief", "--json"]
        for key, value in facts.items():
            cmd.extend(["--arg", f"{key}={value}"])
        try:
            raw = subprocess.run(cmd, env=env, capture_output=True, check=True, timeout=POLICY_TIMEOUT)
            data = json.loads(raw.stdout)["data"]
            if (data["outcome"] != "returned" or data["requests"] or data["tokens"]
                    or data["inputs"] != facts or data["ritual"] != "foundry-watch"):
                raise RuntimeError("invalid Summonr watch receipt")
            result = data["result"]
            if (result["max_assign_attempts"] != attempts or
                    result["retry_required_seconds"] != RETRY_WINDOW_SECONDS + ADMISSION_RESERVE_SECONDS):
                raise RuntimeError("invalid Summonr allocation bounds")
            report.setdefault("watch", []).append(dict(**facts, id=data["id"], hash=data["hash"],
                                                        decision=result["decision"]))
            return result
        except (subprocess.SubprocessError, KeyError, ValueError) as exc:
            raise RuntimeError("Summonr watch unavailable") from exc
        finally:
            subprocess.run(["summonr", "core", "stop"], env=env, capture_output=True,
                           timeout=POLICY_STOP_TIMEOUT)


def admit_retry(capacity_seconds, max_assign_attempts, attempt, allocation_deadline):
    # The broker already subtracted its teardown reserve from the allocation cutoff.
    report = dict(capacity_seconds=capacity_seconds, max_assign_attempts=max_assign_attempts)
    result = decide(report, "retry", "idle", allocation_deadline + ADMISSION_RESERVE_SECONDS,
                    assign_attempts_used=attempt)
    return result["decision"] == "RETRY"


def await_claim(lock, report, deadline):
    until = time.monotonic() + report["queue_seconds"]
    while True:
        claims = lock.status("colab")
        observed = "stale" if claims["stale"] else "busy" if claims["active"] else "idle"
        action = decide(report, "queue", observed, deadline, until-time.monotonic())["decision"]
        if (time.monotonic() >= deadline-ADMISSION_RESERVE_SECONDS
                or (report["queue_seconds"] and time.monotonic() >= until)):
            raise ValueError("queue approval expired")
        if action == "CLAIM":
            return
        if action != "WAIT":
            raise ValueError("lab spend lock occupied or stale")
        time.sleep(max(0, min(15, until-time.monotonic(),
                              deadline-ADMISSION_RESERVE_SECONDS-time.monotonic())))
