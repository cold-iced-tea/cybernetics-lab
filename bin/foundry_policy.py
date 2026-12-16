"""Run the deterministic watch in a disposable Summonr home, with no provider tools."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

RITUAL = Path(__file__).with_name("foundry-watch.yaml")


def decide(report, phase, observation, deadline, queue_left=0):
    facts = dict(phase=phase, observation=observation, queue_left=max(0, int(queue_left)),
                 remaining=max(0, int(deadline-time.monotonic())), capacity=report["capacity_seconds"])
    target = Path.home()/".cache/agent-targets"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix="fw.") as home:
        env = dict(os.environ, SUMMONR_HOME=home)
        env.pop("SUMMONR_SOCKET", None)
        cmd = ["summonr", "run", str(RITUAL), "--wait", "--brief", "--json"]
        for key, value in facts.items():
            cmd.extend(["--arg", f"{key}={value}"])
        try:
            raw = subprocess.run(cmd, env=env, capture_output=True, check=True, timeout=10)
            data = json.loads(raw.stdout)["data"]
            if (data["outcome"] != "returned" or data["requests"] or data["tokens"]
                    or data["inputs"] != facts or data["ritual"] != "foundry-watch"):
                raise RuntimeError("invalid Summonr watch receipt")
            result = data["result"]
            report.setdefault("watch", []).append(dict(**facts, id=data["id"], hash=data["hash"],
                                                        decision=result["decision"]))
            return result
        except (subprocess.SubprocessError, KeyError, ValueError) as exc:
            raise RuntimeError("Summonr watch unavailable") from exc
        finally:
            subprocess.run(["summonr", "core", "stop"], env=env, capture_output=True, timeout=5)


def await_claim(lock, report, deadline):
    until = time.monotonic() + report["queue_seconds"]
    while True:
        claims = lock.status("colab")
        observed = "stale" if claims["stale"] else "busy" if claims["active"] else "idle"
        action = decide(report, "queue", observed, deadline, until-time.monotonic())["decision"]
        if time.monotonic() >= deadline-47 or (report["queue_seconds"] and time.monotonic() >= until):
            raise ValueError("queue approval expired")
        if action == "CLAIM":
            return
        if action != "WAIT":
            raise ValueError("lab spend lock occupied or stale")
        time.sleep(max(0, min(15, until-time.monotonic(), deadline-47-time.monotonic())))
