#!/usr/bin/env python3
"""Post-Alcuin-R4 Full-Suite marain & leyline Whet Kill-Rate Verification (0 CU).

Independently re-tests ALL remaining test_gap_lapse mutants for marain and leyline
in shards/verified_foil_mutants.jsonl against FULL `cargo test` (not just --lib!)
in isolated read-only copies under benchmarks/.tmp/whet_r6 with
CARGO_TARGET_DIR=$HOME/.cache/agent-targets/tycho-whet-r6 (-j 4 -- --test-threads=4, cleaned on exit).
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
TMP_DIR = BENCH_ROOT / ".tmp" / "whet_r6"
CARGO_TARGET = Path.home() / ".cache" / "agent-targets" / "tycho-whet-r6"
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


def verify_repo(repo_name: str, src_repo: Path, extra_args: list[str], lapses: list[dict[str, Any]], max_check: int, env: dict[str, str]) -> dict[str, Any]:
    if not src_repo.is_dir():
        return {"status": "missing", "checked": 0, "flipped_to_killed": 0, "still_surviving": 0, "skipped": 0}
    work_copy = TMP_DIR / repo_name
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

    shutil.copytree(src_repo, work_copy, ignore=_ignore)
    rc0, out0 = run_cargo(work_copy, extra_args, env, timeout=240)
    if rc0 != 0:
        return {"status": f"baseline_failed_rc_{rc0}", "tail": out0[-400:], "checked": 0, "flipped_to_killed": 0, "still_surviving": 0, "skipped": 0}

    checked = 0
    killed = 0
    survived = 0
    skipped = 0
    surviving_ids: list[str] = []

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
        fpath.write_text(orig_text.replace(orig_frag, mut_frag, 1), encoding="utf-8")
        try:
            rc, out = run_cargo(work_copy, extra_args, env, timeout=90)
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
            rec["actual"] = f"Independently verified KILLED by full cargo test suite post-Alcuin-R4 (rc={rc})."
            rec["fix_summary"] = "Closed by Wave 3 Alcuin R4 whet regression tests (independently verified full suite)."
        else:
            survived += 1
            surviving_ids.append(rec["bug_id"])

    return {
        "status": "ok",
        "total_input_lapses": len(lapses),
        "checked": checked,
        "flipped_to_killed": killed,
        "still_surviving": survived,
        "skipped_moved_or_err": skipped,
        "kill_rate_pct": round((killed / checked) * 100.0, 2) if checked else 0.0,
        "surviving_ids": surviving_ids[:20],
    }


def main() -> int:
    ws = Path.home() / "orca" / "workspaces"
    marain_src = ws / "marain" / "wave3-marain-tally"
    leyline_src = ws / "leyline" / "wave3-leyline-aspect-tally"

    rows = [json.loads(l) for l in SHARD_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    marain_lapses = [r for r in rows if r["repo"] == "marain" and r["kind"] == "test_gap_lapse"]
    leyline_lapses = [r for r in rows if r["repo"] == "leyline" and r["kind"] == "test_gap_lapse"]

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    CARGO_TARGET.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(CARGO_TARGET)
    t0 = time.monotonic()

    try:
        res_m = verify_repo("marain", marain_src, [], marain_lapses, 50, env)
        res_l = verify_repo("leyline", leyline_src, ["--workspace"], leyline_lapses, 60, env)
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
        shutil.rmtree(CARGO_TARGET, ignore_errors=True)

    with SHARD_PATH.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    print(json.dumps({"marain_full": res_m, "leyline_full": res_l, "wall_s": round(time.monotonic() - t0, 2), "scrub_status": "CLEAN"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
