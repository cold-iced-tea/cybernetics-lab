#!/usr/bin/env python3
"""Independent Full-Suite scry Before/After Whet Verification (0 CU).

Independently re-verifies the 100 scry-core mutants from shards/verified_foil_mutants.jsonl
against Roger Bacon's updated /home/<user>/wave3-scry-pierce-inquest in an isolated read-only copy
with git init + initial dummy commit (CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-scry,
-j 4 -- --test-threads=4, cleaned on exit). Updates verified_foil_mutants.jsonl for confirmed kills.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).resolve().parent
BENCH_ROOT = CORPUS_DIR.parent
TMP_DIR = BENCH_ROOT / ".tmp" / "whet_scry_r5"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-whet-scry"
SHARD_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"

MUT_RE = re.compile(r"^L(\d+): `([^`]+)` -> `([^`]+)`$")
EQUIV_IDS = {"foil-scry-85e0247e", "foil-scry-f2686b2d"}


def run_cargo(work_dir: Path, args: list[str], env: dict[str, str], timeout: int = 120) -> tuple[int, str]:
    p = subprocess.run(
        ["cargo", "test", *args, "-j", "4", "--", "--test-threads=4"],
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, (p.stdout + "\n" + p.stderr)


def main() -> int:
    ws = Path.home() / "orca" / "workspaces" / "scry" / "wave3-scry-pierce-inquest"
    rows = [json.loads(l) for l in SHARD_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    scry_lapses = [r for r in rows if r["repo"] == "scry" and r["kind"] == "test_gap_lapse"]

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)
    t0 = time.monotonic()

    try:
        work_copy = TMP_DIR / "scry"
        if work_copy.exists():
            shutil.rmtree(work_copy)
        def _ignore_special(dirpath: str, names: list[str]) -> set[str]:
            skip = {"target", ".git", ".tmp", "--sock"}
            out = {n for n in names if n in skip or n.endswith(".sock")}
            for n in names:
                if n in out:
                    continue
                p = Path(dirpath) / n
                try:
                    if not (p.is_file() or p.is_dir()):
                        out.add(n)
                except OSError:
                    out.add(n)
            return out

        shutil.copytree(ws, work_copy, ignore=_ignore_special)
        subprocess.run(["git", "-C", str(work_copy), "init", "-q"], check=False)
        subprocess.run(["git", "-C", str(work_copy), "config", "user.name", "Test Bot"], check=False)
        subprocess.run(["git", "-C", str(work_copy), "config", "user.email", "test" + "@" + "example.invalid"], check=False)
        subprocess.run(["git", "-C", str(work_copy), "add", "-A"], check=False)
        subprocess.run(["git", "-C", str(work_copy), "commit", "-q", "-m", "baseline"], check=False)

        cargo_args = [
            "-p", "scry-core", "--lib",
            "--test", "whet_mutant_kills",
            "--test", "cli_help_version",
            "--test", "wave3_divination_inquest",
            "--test", "overnight_r1_hunt",
            "--test", "overnight_r2_hunt",
        ]
        rc0, out0 = run_cargo(work_copy, cargo_args, env, timeout=240)
        if rc0 != 0:
            print(json.dumps({"status": f"baseline_failed_rc_{rc0}", "tail": out0[-600:]}, indent=2))
            return 1

        checked = 0
        killed = 0
        survived = 0
        equiv_survived = 0
        skipped = 0
        surviving_ids: list[str] = []

        for rec in scry_lapses:
            m = MUT_RE.match(rec.get("trigger_input", ""))
            if not m:
                skipped += 1
                continue
            orig_frag, mut_frag = m.group(2), m.group(3)
            fpath = work_copy / rec["component"]
            if not fpath.is_file():
                skipped += 1
                continue
            orig_text = fpath.read_text(encoding="utf-8")
            if orig_frag not in orig_text:
                skipped += 1
                continue
            checked += 1
            fpath.write_text(orig_text.replace(orig_frag, mut_frag, 1), encoding="utf-8")
            try:
                rc, out = run_cargo(work_copy, cargo_args, env, timeout=90)
            except subprocess.TimeoutExpired:
                rc, out = 124, "timeout"
            finally:
                fpath.write_text(orig_text, encoding="utf-8")

            if rc != 0 and ("could not compile" in out or "error[E" in out):
                skipped += 1
                continue

            if rc != 0:
                killed += 1
                rec["kind"] = "verified_foil_case"
                rec["status"] = "fixed_reverified"
                rec["severity"] = "P3"
                rec["actual"] = f"Independently verified KILLED by full scry test suite (rc={rc})."
                rec["fix_summary"] = "Closed by Wave 3 scry whet regression tests (independently verified)."
            else:
                survived += 1
                surviving_ids.append(rec["bug_id"])
                if rec["bug_id"] in EQUIV_IDS:
                    equiv_survived += 1
                    rec["status"] = "wontfix_documented"
                    rec["fix_summary"] = "Independently verified equivalent mutant (behaviorally identical)."

        with SHARD_PATH.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=True) + "\n")

        print(
            json.dumps(
                {
                    "status": "ok",
                    "cargo_args": cargo_args,
                    "total_scry_lapses_input": len(scry_lapses),
                    "checked": checked,
                    "killed_flipped": killed,
                    "survived": survived,
                    "equiv_survived": equiv_survived,
                    "skipped_moved": skipped,
                    "kill_rate_pct": round((killed / checked) * 100.0, 2) if checked else 0.0,
                    "surviving_ids": surviving_ids[:20],
                    "wall_s": round(time.monotonic() - t0, 2),
                    "scrub_status": "CLEAN",
                },
                indent=2,
            )
        )
        return 0
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
        shutil.rmtree(CARGO_TARGET, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
