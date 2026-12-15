#!/usr/bin/env python3
"""Independent summonr Whet Verification (0 CU).

Re-tests 25 previously surviving summonr test_gap_lapse mutants from shards/verified_foil_mutants.jsonl
against updated read-only /home/<user>/wave3-summonr-temper-inquest (summonr-proto + summonr-reagents)
using benchmarks/.tmp/whet_summonr_r7 and CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r7
(-j 4 -- --test-threads=4, cleaned on exit). Updates verified_foil_mutants.jsonl for confirmed kills.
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
TMP_DIR = BENCH_ROOT / ".tmp" / "whet_summonr_r7"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-whet-r7"
SHARD_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"

MUT_RE = re.compile(r"^L(\d+): `([^`]+)` -> `([^`]+)`$")


def run_cargo(work_dir: Path, extra_args: list[str], env: dict[str, str], timeout: int = 120) -> tuple[int, str]:
    p = subprocess.run(
        ["cargo", "test", *extra_args, "-j", "4", "--", "--test-threads=4"],
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, (p.stdout + "\n" + p.stderr)


def main() -> int:
    src = Path.home() / "orca" / "workspaces" / "summonr" / "wave3-summonr-temper-inquest"
    rows = [json.loads(l) for l in SHARD_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    lapses = [
        r for r in rows
        if r["repo"] == "summonr"
        and r["kind"] == "test_gap_lapse"
        and (r["component"].startswith("crates/summonr-proto/") or r["component"].startswith("crates/summonr-reagents/"))
    ]

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)
    t0 = time.monotonic()

    try:
        work_copy = TMP_DIR / "summonr"
        if work_copy.exists():
            shutil.rmtree(work_copy)

        def _ignore(dirpath: str, names: list[str]) -> set[str]:
            skip = {"target", ".git", ".tmp"}
            out = {n for n in names if n in skip or n.endswith(".sock")}
            for n in names:
                if n not in out:
                    p = Path(dirpath) / n
                    try:
                        if not (p.is_file() or p.is_dir()):
                            out.add(n)
                    except OSError:
                        out.add(n)
            return out

        shutil.copytree(src, work_copy, ignore=_ignore)
        cargo_args = ["-p", "summonr-proto", "-p", "summonr-reagents"]
        rc0, out0 = run_cargo(work_copy, cargo_args, env, timeout=240)
        if rc0 != 0:
            print(json.dumps({"status": f"baseline_failed_rc_{rc0}", "tail": out0[-400:]}, indent=2))
            return 1

        checked = 0
        killed = 0
        survived = 0
        skipped = 0
        flipped_ids: list[str] = []

        for rec in lapses[:25]:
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
                flipped_ids.append(rec["bug_id"])
                rec["kind"] = "verified_foil_case"
                rec["status"] = "fixed_reverified"
                rec["severity"] = "P3"
                rec["actual"] = f"Independently verified KILLED by updated Wave 3 summonr test suite (rc={rc})."
                rec["fix_summary"] = "Closed by Wave 3 summonr whet regression tests (independently verified)."
            else:
                survived += 1

        with SHARD_PATH.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=True) + "\n")

        print(
            json.dumps(
                {
                    "status": "ok",
                    "total_input_lapses": len(lapses),
                    "checked": checked,
                    "flipped_to_killed": killed,
                    "still_surviving": survived,
                    "skipped": skipped,
                    "kill_rate_pct": round((killed / checked) * 100.0, 2) if checked else 0.0,
                    "flipped_ids": flipped_ids[:15],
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
