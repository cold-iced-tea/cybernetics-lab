#!/usr/bin/env python3
"""Before/After Whet Kill-Rate Verification on updated Wave 3 marain & leyline (0 CU).

Re-tests previously surviving test_gap_lapse mutants from shards/verified_foil_mutants.jsonl
against the latest read-only Wave 3 wave3-marain-tally and wave3-leyline-aspect-tally test suites
(Alcuin R2/R4 whet tests!) using benchmarks/.tmp/whet_verify_r4 and
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r4 (-j 4 -- --test-threads=4, cleaned on exit).
Updates flipped lapses (test_gap_lapse -> verified_foil_case) in verified_foil_mutants.jsonl.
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
TMP_DIR = BENCH_ROOT / ".tmp" / "whet_verify_r4"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-whet-r4"
SHARD_PATH = CORPUS_DIR / "shards" / "verified_foil_mutants.jsonl"

MUT_RE = re.compile(r"^L(\d+): `([^`]+)` -> `([^`]+)`$")


def run_cargo(work_dir: Path, cargo_args: list[str], env: dict[str, str], timeout: int = 90) -> tuple[int, str]:
    p = subprocess.run(
        ["cargo", "test", *cargo_args, "-j", "4", "--", "--test-threads=4"],
        cwd=str(work_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, (p.stdout + "\n" + p.stderr)


def verify_repo(repo_name: str, src_repo: Path, cargo_args: list[str], lapses: list[dict[str, Any]], max_check: int, env: dict[str, str]) -> dict[str, Any]:
    if not src_repo.is_dir():
        return {"status": "missing", "checked": 0, "flipped_to_killed": 0, "still_surviving": 0, "skipped_moved": 0}
    work_copy = TMP_DIR / repo_name
    if work_copy.exists():
        shutil.rmtree(work_copy)
    shutil.copytree(src_repo, work_copy, ignore=shutil.ignore_patterns("target", ".git", ".tmp"))

    try:
        rc0, _ = run_cargo(work_copy, cargo_args, env, timeout=180)
    except subprocess.TimeoutExpired:
        return {"status": "baseline_timeout", "checked": 0, "flipped_to_killed": 0, "still_surviving": 0, "skipped_moved": 0}
    if rc0 != 0:
        return {"status": f"baseline_failed_rc_{rc0}", "checked": 0, "flipped_to_killed": 0, "still_surviving": 0, "skipped_moved": 0}

    checked = 0
    flipped = 0
    still_surv = 0
    skipped = 0
    flipped_ids: list[str] = []

    for rec in lapses[:max_check]:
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
        mutated_text = orig_text.replace(orig_frag, mut_frag, 1)
        fpath.write_text(mutated_text, encoding="utf-8")
        try:
            rc, out = run_cargo(work_copy, cargo_args, env, timeout=75)
        except subprocess.TimeoutExpired:
            rc, out = 124, "timeout"
        finally:
            fpath.write_text(orig_text, encoding="utf-8")

        if rc != 0 and ("could not compile" in out or "error[E" in out):
            skipped += 1
            continue
        if rc != 0:
            flipped += 1
            flipped_ids.append(rec["bug_id"])
            rec["kind"] = "verified_foil_case"
            rec["status"] = "fixed_reverified"
            rec["severity"] = "P3"
            rec["actual"] = f"Previously surviving lapse NOW KILLED by updated Wave 3 whet test suite (rc={rc})."
            rec["fix_summary"] = "Closed by Wave 3 whet regression tests (verified kill-rate flip)."
        else:
            still_surv += 1

    return {
        "status": "ok",
        "checked": checked,
        "flipped_to_killed": flipped,
        "still_surviving": still_surv,
        "skipped_moved": skipped,
        "kill_rate_on_retested_lapses_pct": round((flipped / checked) * 100.0, 2) if checked else 0.0,
        "flipped_ids": flipped_ids[:15],
    }


def main() -> int:
    ws = Path.home() / "orca" / "workspaces"
    work = Path.home() / "Work"
    marain_src = ws / "marain" / "wave3-marain-tally" if (ws / "marain" / "wave3-marain-tally").is_dir() else work / "marain"
    leyline_src = ws / "leyline" / "wave3-leyline-aspect-tally" if (ws / "leyline" / "wave3-leyline-aspect-tally").is_dir() else work / "leyline"

    rows = [json.loads(l) for l in SHARD_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    marain_lapses = [r for r in rows if r["repo"] == "marain" and r["kind"] == "test_gap_lapse"]
    leyline_lapses = [r for r in rows if r["repo"] == "leyline" and r["kind"] == "test_gap_lapse"]

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)
    t0 = time.monotonic()

    try:
        res_m = verify_repo("marain", marain_src, [], marain_lapses, 25, env)
        res_l = verify_repo("leyline", leyline_src, ["-p", "leyline-core", "--lib"], leyline_lapses, 25, env)
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
        shutil.rmtree(CARGO_TARGET, ignore_errors=True)

    with SHARD_PATH.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    print(json.dumps({"marain": res_m, "leyline": res_l, "wall_s": round(time.monotonic() - t0, 2), "scrub_status": "CLEAN"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
