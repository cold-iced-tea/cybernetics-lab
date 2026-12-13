#!/usr/bin/env python3
"""End-to-end driver for the release-triage Summonr workflow."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

BIN = "/home/ozymandias/Work/summonr/target/debug/summonr"
ROOT = Path(__file__).resolve().parent
REPO = ROOT / "repo"


def run_json(args, env, check=True):
    p = subprocess.run([BIN] + args + ["--json"], env=env, text=True, capture_output=True)
    data = json.loads(p.stdout) if p.stdout.strip() else {"raw_stderr": p.stderr}
    if check and p.returncode != 0:
        raise RuntimeError(f"cmd {args} failed ({p.returncode}): {data}")
    return p.returncode, data


def main():
    tmp = tempfile.mkdtemp(prefix="summonr-rt-")
    env = dict(os.environ, SUMMONR_HOME=tmp)
    try:
        # 1. Offline compile
        rc, comp = run_json(["compile", str(ROOT / "release-triage.yaml")], env)
        print("1. compile:", comp["data"]["valid"], "hash:", comp["data"]["hash"][:12])

        # 2. Inscribe
        rc, ins = run_json(["inscribe", str(ROOT / "release-triage.yaml")], env)
        print("2. inscribe:", ins["data"]["ritual"], "v" + str(ins["data"]["version"]))

        # 3. Grant file permissions (via petition request + permit — only repo_root needed!)
        rc, pr = run_json([
            "petition", "request", "release-triage",
            "--arg", f"repo_root={REPO}",
        ], env)
        run_json(["petition", "permit"] + pr["data"]["petitions"], env)
        print("3. granted via petition request+permit:", pr["data"]["petitions"])

        # 4. Run drill suite (with repo_root substituted)
        drill_path = Path(tmp) / "release-triage.drill.yaml"
        drill_path.write_text((ROOT / "release-triage.drill.yaml").read_text().replace("__REPO__", str(REPO)))
        rc, dr = run_json(["drill", "release-triage", "--against", str(drill_path)], env)
        print("4. drill:", f"{dr['data']['passed']}/{dr['data']['passed'] + dr['data']['failed']} passed")

        # 5. Live run with apply=true (holds write_audit as a petition)
        rc, live = run_json(
            [
                "run", "release-triage",
                "--arg", f"repo_root={REPO}",
                "--arg", "version=0.4.2",
                "--arg", "notes=Fix timeout handling in worker pool",
                "--arg", "apply=true",
                "--model", "mock/keyword",
                "--wait",
            ],
            env,
            check=False,
        )
        print("5. live run:", rc, live.get("data", {}).get("outcome"), "error:", live.get("error"))

        # 6. Sweep/judge/weigh across deterministic pre-check cases
        sweep_path = Path(tmp) / "sweep.json"
        sweep_path.write_text(json.dumps({
            "ritual": "release-triage",
            "models": ["mock/keyword"],
            "settings": [{"temperature": "0.0"}, {"temperature": "0.2"}],
            "cases": [
                {"id": "bad-ver", "inputs": {"repo_root": str(REPO), "version": "9.9.9", "notes": "n"}},
                {"id": "good-ver", "inputs": {"repo_root": str(REPO), "version": "0.4.2", "notes": "Fix timeout handling in worker pool"}},
            ],
        }))
        rc, sw = run_json(["sweep", "release-triage", "--against", str(sweep_path)], env)
        rc, jd = run_json(["judge", sw["data"]["experiment"]], env)
        rc, wg = run_json(["weigh", sw["data"]["experiment"]], env)
        print("6. sweep/judge/weigh:", f"{jd['data']['passed']}/{jd['data']['total']} passed", "winner:", wg["data"]["winner"])
    finally:
        subprocess.run([BIN, "core", "stop"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
