#!/usr/bin/env python3
"""Re-score Exp 62 scry_residual and largest_file_fallback on the pinned binary.

Does not rerun the other checkers and does not read their rows. The forecast
rule and the exit mapping are the ones frozen in run_yardstick.py. The pinned
residual command has no -j flag; jobs 4 is this harness pool.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parents[1]
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_REPO / "benchmarks"))

import analyze  # noqa: E402
from run_yardstick import (  # noqa: E402
    _score_residual_output,
    forecast_files,
    largest_changed_file,
    run_cmd,
)

PINNED_REV = "d2641588c7679bee3f65c9d44d75c484d9c1d2da"
SCRY_SRC = Path.home() / ".cache" / "agent-targets" / "scry-residual-d2641588"
DEFAULT_BIN = SCRY_SRC / "target" / "release" / "scry"
YARDSTICK_SRC = Path.home() / ".cache" / "agent-targets" / "yardstick-src"
SUMMONR_SRC = Path.home() / "Work" / "summonr"
FORECAST_DIR = SCRY_SRC / "forecasts"
RESULTS = _REPO / "benchmarks" / "results"
JOBS = 4
RESIDUAL_HARNESS_S = 60
RESCAN_CMD_S = 300
COMMITS_INDEXED = 120

_lock = threading.Lock()
_print_lock = threading.Lock()


def log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return env


def scry_env() -> dict[str, str]:
    env = git_env()
    env["RUST_BACKTRACE"] = "0"
    return env


def module_for_path(rel_path: str) -> str:
    """Same segment rules as scry-core repo::module_for_path at the pinned rev."""
    parts = [p for p in rel_path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "crates":
        return f"crates/{parts[1]}"
    if len(parts) >= 2 and parts[0] == "panels" and parts[1] not in ("Cargo.toml", "Cargo.lock"):
        return f"panels/{parts[1]}"
    if len(parts) >= 3 and parts[0] == "src":
        return f"src/{parts[1]}"
    if parts and parts[0] == "src":
        return "src"
    if parts and parts[0] in ("desktop", "book", "examples", "tests", "scripts"):
        return parts[0]
    if len(parts) >= 2:
        return parts[0]
    return "(root)"


def percentile_nearest_rank(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def median(values: list[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_rev(repo: Path) -> str:
    code, out, _err = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], 20)
    if code != 0:
        raise SystemExit(f"rev-parse failed in {repo.name}")
    return out.strip()


def checkout(repo: Path, sha: str) -> bool:
    code, _out, _err = run_cmd(
        ["git", "-C", str(repo), "-c", "advice.detachedHead=false", "checkout", "-f", "--detach", sha],
        180,
        env=git_env(),
    )
    return code == 0


def changed_files(repo: Path, parent: str, commit: str) -> list[str]:
    code, out, _err = run_cmd(
        ["git", "-C", str(repo), "diff", "--no-renames", "--name-only", "-z", parent, commit],
        60,
        env=git_env(),
    )
    if code != 0:
        return []
    names = []
    for raw in out.split("\0"):
        if raw:
            names.append(raw)
    return names


def read_changed_file(repo: Path, parent: str, commit: str, name: str) -> None:
    root = repo.resolve()
    target = (repo / name).resolve()
    if target == root or root in target.parents:
        if target.is_file():
            target.read_bytes()
            return
    for rev in (commit, parent):
        code, _out, _err = run_cmd(
            ["git", "-C", str(repo), "cat-file", "blob", f"{rev}:{name}"],
            60,
            env=git_env(),
        )
        if code == 0:
            return


def blind_diff_ms(repo: Path, parent: str, commit: str) -> tuple[float, int]:
    started = time.perf_counter()
    code, _out, _err = run_cmd(
        ["git", "-C", str(repo), "diff", "--no-renames", parent, commit],
        120,
        env=git_env(),
    )
    names = changed_files(repo, parent, commit) if code == 0 else []
    for name in names:
        read_changed_file(repo, parent, commit, name)
    return (time.perf_counter() - started) * 1000.0, len(names)


def run_scry(args: list[str], timeout: int, cwd: Path, keep_stdout: bool) -> tuple[int | None, str]:
    proc = subprocess.Popen(
        args,
        cwd=str(cwd),
        env=scry_env(),
        stdout=subprocess.PIPE if keep_stdout else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=keep_stdout,
        start_new_session=True,
    )
    try:
        out, _err = proc.communicate(timeout=timeout)
        return proc.returncode, out or ""
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, 9)
        proc.communicate()
        return None, ""


def full_rescan_ms(binary: Path, repo: Path, names: list[str]) -> tuple[float, int, int]:
    """Fresh whole-repo index, then blast-radius on every changed file."""
    started = time.perf_counter()
    timeouts = 0
    commands = 1
    code, _out = run_scry(
        [str(binary), "digest", "repo", str(repo), "--commits", str(COMMITS_INDEXED)],
        RESCAN_CMD_S,
        repo,
        keep_stdout=False,
    )
    if code is None:
        timeouts += 1
    for name in names:
        commands += 1
        code, _out = run_scry(
            [
                str(binary), "query", "blast-radius", str(repo),
                "--source", module_for_path(name),
                "--commits", str(COMMITS_INDEXED),
            ],
            RESCAN_CMD_S,
            repo,
            keep_stdout=False,
        )
        if code is None:
            timeouts += 1
    return (time.perf_counter() - started) * 1000.0, commands, timeouts


def write_forecast(case_id: str, checker: str, parent: str, files: list[str]) -> Path:
    FORECAST_DIR.mkdir(parents=True, exist_ok=True)
    path = FORECAST_DIR / f"{case_id}-{checker}.json"
    path.write_text(
        json.dumps({
            "schema_version": "efference-forecast/1",
            "base": parent,
            "files": files,
            "invariants": [],
        }),
        encoding="utf-8",
    )
    return path


def invoke(binary: Path, repo: Path, record: dict[str, Any], files: list[str], checker: str) -> dict[str, Any]:
    path = write_forecast(record["case_id"], checker, record["parent"], files)
    try:
        code, out = run_scry(
            [str(binary), "residual", "--forecast", str(path), "--head", record["commit"]],
            RESIDUAL_HARNESS_S,
            repo,
            keep_stdout=True,
        )
    finally:
        path.unlink(missing_ok=True)
    item = _score_residual_output(record, checker, code, out)
    item["exit_code"] = code
    if out.strip():
        try:
            payload = json.loads(out)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("slack"), list):
            item["slack_n"] = len(payload["slack"])
    return item


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(item, sort_keys=True) + "\n"
    with _lock:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            rows.append(json.loads(ln))
    return rows


def last_rows(rows: list[dict[str, Any]], key_fields: tuple[str, ...]) -> dict[tuple, dict[str, Any]]:
    out: dict[tuple, dict[str, Any]] = {}
    for item in rows:
        out[tuple(item[k] for k in key_fields)] = item
    return out


def score_record(
    binary: Path,
    repo: Path,
    record: dict[str, Any],
    time_all: bool,
    rows_path: Path,
    timing_path: Path,
    done: dict[tuple[str, str], dict[str, Any]],
    timed: set[str],
) -> None:
    case_id = record["case_id"]
    need = [name for name in ("scry_residual", "largest_file_fallback") if (case_id, name) not in done]
    primary = done.get((case_id, "scry_residual"))
    if need:
        if not checkout(repo, record["commit"]):
            for name in need:
                item = {
                    "case_id": case_id,
                    "role": record["role"],
                    "pair_id": record["pair_id"],
                    "checker": name,
                    "flagged": False,
                    "cannot_run": False,
                    "abstain": False,
                    "harness_error": True,
                    "reason": "checkout_failed",
                }
                append_jsonl(rows_path, item)
                done[(case_id, name)] = item
            log(f"checkout_failed {case_id}")
            return
        if "scry_residual" in need:
            files, why = forecast_files(repo, record)
            if why in ("message_unreadable", "names_unreadable"):
                primary = _residual_harness(record, "scry_residual", why)
            elif files is None:
                primary = _residual_abstain(record, "scry_residual", why)
            else:
                primary = invoke(binary, repo, record, files, "scry_residual")
            append_jsonl(rows_path, primary)
            done[(case_id, "scry_residual")] = primary
        if "largest_file_fallback" in need:
            largest = largest_changed_file(repo, record)
            if largest is None:
                fallback = _residual_abstain(record, "largest_file_fallback", "no_changed_file")
            else:
                fallback = invoke(binary, repo, record, [largest], "largest_file_fallback")
            append_jsonl(rows_path, fallback)
            done[(case_id, "largest_file_fallback")] = fallback
        log(
            f"scored {case_id} {record['role']} {record['repo']} "
            f"residual={primary.get('reason') if primary else 'cached'}"
        )
    if case_id in timed or primary is None:
        return
    invoked = primary.get("timing_ms_total") is not None
    if not invoked and not time_all:
        return
    if not checkout(repo, record["commit"]):
        return
    names = changed_files(repo, record["parent"], record["commit"])
    blind_ms, nfiles = blind_diff_ms(repo, record["parent"], record["commit"])
    rescan_ms, commands, timeouts = full_rescan_ms(binary, repo, names)
    sample = {
        "sample": "yardstick_invoked" if invoked else "yardstick_uninvoked",
        "case_id": case_id,
        "role": record["role"],
        "repo": record["repo"],
        "residual_ms": primary.get("timing_ms_total"),
        "blind_ms": blind_ms,
        "rescan_ms": rescan_ms,
        "changed_files": nfiles,
        "rescan_commands": commands,
        "rescan_timeouts": timeouts,
    }
    append_jsonl(timing_path, sample)
    timed.add(case_id)
    log(
        f"timed {case_id} residual_ms={sample['residual_ms']} "
        f"blind_ms={blind_ms:.1f} rescan_ms={rescan_ms:.1f} files={nfiles}"
    )


def _residual_abstain(record: dict[str, Any], checker: str, reason: str) -> dict[str, Any]:
    return {
        "case_id": record["case_id"],
        "role": record["role"],
        "pair_id": record["pair_id"],
        "checker": checker,
        "flagged": False,
        "cannot_run": False,
        "abstain": True,
        "harness_error": False,
        "reason": reason,
    }


def _residual_harness(record: dict[str, Any], checker: str, reason: str) -> dict[str, Any]:
    return {
        "case_id": record["case_id"],
        "role": record["role"],
        "pair_id": record["pair_id"],
        "checker": checker,
        "flagged": False,
        "cannot_run": False,
        "abstain": False,
        "harness_error": True,
        "reason": reason,
    }


def work_repo(
    binary: Path,
    spec: str,
    group: list[dict[str, Any]],
    time_all: bool,
    rows_path: Path,
    timing_path: Path,
    done: dict[tuple[str, str], dict[str, Any]],
    timed: set[str],
) -> None:
    repo = YARDSTICK_SRC / spec.replace("/", "__")
    code, out, _err = run_cmd(["git", "-C", str(repo), "rev-parse", "HEAD"], 20)
    original = out.strip() if code == 0 else ""
    try:
        for record in group:
            try:
                score_record(binary, repo, record, time_all, rows_path, timing_path, done, timed)
            except Exception as exc:
                log(f"CASE_FAIL {record['case_id']} {type(exc).__name__}: {exc}")
                raise
    finally:
        if original:
            checkout(repo, original)


def _nums(rows: list[dict[str, Any]], key: str) -> list[float]:
    return [float(r[key]) for r in rows if isinstance(r.get(key), (int, float))]


def sample_block(rows: list[dict[str, Any]], residual_key: str = "residual_ms") -> dict[str, Any]:
    residual = _nums(rows, residual_key)
    blind = _nums(rows, "blind_ms")
    rescan = _nums(rows, "rescan_ms")
    # Pair on rows that have all three, so the medians describe the same commits.
    # blind_ms and rescan_ms are the repeat. The verdict reads those fields.
    paired = [
        r for r in rows
        if isinstance(r.get(residual_key), (int, float))
        and isinstance(r.get("blind_ms"), (int, float))
        and isinstance(r.get("rescan_ms"), (int, float))
    ]
    pr = [float(r[residual_key]) for r in paired]
    pb = [float(r["blind_ms"]) for r in paired]
    ps = [float(r["rescan_ms"]) for r in paired]
    first = [
        r for r in rows
        if isinstance(r.get(residual_key), (int, float))
        and isinstance(r.get("blind_ms_first_touch"), (int, float))
        and isinstance(r.get("rescan_ms_first_touch"), (int, float))
    ]
    fb = [float(r["blind_ms_first_touch"]) for r in first]
    fs = [float(r["rescan_ms_first_touch"]) for r in first]
    return {
        "n": len(paired),
        "n_residual": len(residual),
        "n_blind": len(blind),
        "n_rescan": len(rescan),
        "residual_median": median(pr),
        "residual_p95": percentile_nearest_rank(pr, 95),
        "blind_median": median(pb),
        "blind_p95": percentile_nearest_rank(pb, 95),
        "rescan_median": median(ps),
        "rescan_p95": percentile_nearest_rank(ps, 95),
        "rescan_timeouts": sum(int(r.get("rescan_timeouts") or 0) for r in paired),
        "n_first_touch": len(first),
        "blind_median_first_touch": median(fb),
        "blind_p95_first_touch": percentile_nearest_rank(fb, 95),
        "rescan_median_first_touch": median(fs),
        "rescan_p95_first_touch": percentile_nearest_rank(fs, 95),
    }


def reason_counts(rows: list[dict[str, Any]], checker: str) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if row["checker"] == checker:
            counts[str(row.get("reason") or "")] += 1
    return dict(counts)


def summarize(rows: list[dict[str, Any]], timings: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    yard = [t for t in timings if t.get("sample") == "yardstick_invoked"]
    summonr = [t for t in timings if t.get("sample") == "summonr_master_50"]
    summonr_block = sample_block(summonr)
    # Paired medians above are the commits that returned timing_ms.total.
    # Blind and re-scan were also run on every one of the 50.
    all_blind = [float(r["blind_ms"]) for r in summonr if isinstance(r.get("blind_ms"), (int, float))]
    all_rescan = [float(r["rescan_ms"]) for r in summonr if isinstance(r.get("rescan_ms"), (int, float))]
    summonr_block["n_commits"] = len(summonr)
    summonr_block["n_invoked"] = sum(1 for r in summonr if r.get("invoked"))
    summonr_block["blind_median_all"] = median(all_blind)
    summonr_block["blind_p95_all"] = percentile_nearest_rank(all_blind, 95)
    summonr_block["rescan_median_all"] = median(all_rescan)
    summonr_block["rescan_p95_all"] = percentile_nearest_rank(all_rescan, 95)
    all_blind_first = _nums(summonr, "blind_ms_first_touch")
    all_rescan_first = _nums(summonr, "rescan_ms_first_touch")
    summonr_block["blind_median_all_first_touch"] = median(all_blind_first)
    summonr_block["blind_p95_all_first_touch"] = percentile_nearest_rank(all_blind_first, 95)
    summonr_block["rescan_median_all_first_touch"] = median(all_rescan_first)
    summonr_block["rescan_p95_all_first_touch"] = percentile_nearest_rank(all_rescan_first, 95)
    timing = {
        "binary": meta["binary_rev"],
        "jobs": JOBS,
        "p95": "nearest-rank ceil(0.95*n)",
        "median": "statistics.median",
        "wall_clock": "repeat",
        "residual_timer": "timing_ms.total from the original invocation",
        "first_touch_note": (
            "blind_ms and rescan_ms are a second pass of the same commands. "
            "The first jobs-4 pass is stored as *_first_touch. "
            "That pass read cold git history and did not repeat. "
            "The verdict uses the repeat. "
            "A fresh re-scan is a new process that re-indexes. It is not a dropped page cache."
        ),
        "samples": {
            "yardstick_invoked": sample_block(yard),
            "summonr_master_50": summonr_block,
        },
    }
    catch = analyze.residual_rate(rows, "scry_residual", "positive")
    far = analyze.residual_rate(rows, "scry_residual", "control")
    disposition = analyze.residual_disposition(catch, far, timing)
    return {
        "experiment": "exp62_residual_rescore",
        "model": "none",
        "usd": 0,
        "n_cases": len({r["case_id"] for r in rows if r["checker"] == "scry_residual"}),
        "binary_rev": meta["binary_rev"],
        "binary_path": meta["binary_path"],
        "binary_sha256": meta["binary_sha256"],
        "invocation": "scry residual --forecast FORECAST.json --head COMMIT",
        "jobs": JOBS,
        "index_commits": COMMITS_INDEXED,
        "summonr_master": meta.get("summonr_master"),
        "scry_residual": {
            "catch": catch,
            "false_alarm": far,
            "abstention_positive": catch["abstention"],
            "abstention_control": far["abstention"],
            "reasons": reason_counts(rows, "scry_residual"),
        },
        "largest_file_fallback": {
            "in_primary_rates": False,
            "catch": analyze.residual_rate(rows, "largest_file_fallback", "positive"),
            "false_alarm": analyze.residual_rate(rows, "largest_file_fallback", "control"),
            "reasons": reason_counts(rows, "largest_file_fallback"),
        },
        "timing": timing,
        "verdict": disposition,
        "family_recomputed": False,
        "note": (
            "Catch, false alarm, and abstention only. Not compared with the Exp 62 "
            "scry_verify or scry_gate_diff rows. Those used an unpinned binary."
        ),
    }


def summonr_commits(n: int) -> list[tuple[str, str]]:
    code, out, err = run_cmd(
        ["git", "-C", str(SUMMONR_SRC), "rev-list", "--first-parent", "-n", str(n), "master"],
        30,
    )
    if code != 0 or not out.strip():
        raise SystemExit(f"summonr master rev-list failed: {err.strip()}")
    commits = [ln.strip() for ln in out.splitlines() if ln.strip()]
    pairs = []
    for sha in commits:
        code, parent, _err = run_cmd(
            ["git", "-C", str(SUMMONR_SRC), "rev-parse", f"{sha}^"],
            20,
        )
        if code != 0 or not parent.strip():
            raise SystemExit(f"no parent for {sha}")
        pairs.append((sha, parent.strip()))
    return pairs


def score_summonr(
    binary: Path,
    timing_path: Path,
    done_shas: set[str],
) -> None:
    pairs = summonr_commits(50)
    worktrees = []
    base = SCRY_SRC / "summonr-wt"
    for i in range(JOBS):
        path = base / str(i)
        if path.exists():
            run_cmd(
                ["git", "-C", str(SUMMONR_SRC), "worktree", "remove", "--force", str(path)],
                60,
                env=git_env(),
            )
        code, _out, err = run_cmd(
            ["git", "-C", str(SUMMONR_SRC), "worktree", "add", "--detach", str(path), "master"],
            180,
            env=git_env(),
        )
        if code != 0:
            raise SystemExit(f"worktree add failed: {err.strip()}")
        worktrees.append(path)

    queue: list[tuple[str, str]] = [p for p in pairs if p[0] not in done_shas]
    lock = threading.Lock()

    def worker(repo: Path) -> None:
        while True:
            with lock:
                if not queue:
                    return
                sha, parent = queue.pop()
            record = {
                "case_id": sha,
                "role": "timing",
                "pair_id": sha,
                "parent": parent,
                "commit": sha,
                "repo": "summonr",
            }
            if not checkout(repo, sha):
                append_jsonl(timing_path, {
                    "sample": "summonr_master_50",
                    "commit": sha,
                    "parent": parent,
                    "invoked": False,
                    "reason": "checkout_failed",
                })
                log(f"summonr checkout_failed {sha[:12]}")
                continue
            files, why = forecast_files(repo, record)
            residual_ms = None
            invoked = False
            if files:
                item = invoke(binary, repo, record, files, "scry_residual")
                residual_ms = item.get("timing_ms_total")
                invoked = residual_ms is not None
                reason = item.get("reason")
            else:
                reason = why
            names = changed_files(repo, parent, sha)
            blind_ms, nfiles = blind_diff_ms(repo, parent, sha)
            rescan_ms, commands, timeouts = full_rescan_ms(binary, repo, names)
            append_jsonl(timing_path, {
                "sample": "summonr_master_50",
                "commit": sha,
                "parent": parent,
                "invoked": invoked,
                "reason": reason,
                "residual_ms": residual_ms,
                "blind_ms": blind_ms,
                "rescan_ms": rescan_ms,
                "changed_files": nfiles,
                "rescan_commands": commands,
                "rescan_timeouts": timeouts,
            })
            log(
                f"summonr {sha[:12]} invoked={invoked} reason={reason} "
                f"residual_ms={residual_ms} blind_ms={blind_ms:.1f} rescan_ms={rescan_ms:.1f}"
            )

    threads = [threading.Thread(target=worker, args=(path,), daemon=True) for path in worktrees]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        for path in worktrees:
            run_cmd(
                ["git", "-C", str(SUMMONR_SRC), "worktree", "remove", "--force", str(path)],
                60,
                env=git_env(),
            )


def self_check() -> None:
    assert module_for_path("crates/scry-core/src/lib.rs") == "crates/scry-core"
    assert module_for_path("src/lib.rs") == "src"
    assert module_for_path("src/bin/main.rs") == "src/bin"
    assert module_for_path("README.md") == "(root)"
    assert module_for_path("flask/app.py") == "flask"
    assert percentile_nearest_rank([1, 2, 3, 4, 5], 95) == 5
    assert median([1, 2, 3, 4]) == 2.5


def main() -> int:
    self_check()
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, default=DEFAULT_BIN)
    parser.add_argument("--out-dir", type=Path, default=RESULTS)
    parser.add_argument("--repo", default="")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--time-all", action="store_true")
    parser.add_argument("--skip-summonr", action="store_true")
    parser.add_argument("--summonr-only", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()
    binary = args.binary
    if not binary.is_file():
        raise SystemExit(f"binary missing: {binary}")
    rev = git_rev(SCRY_SRC)
    if rev != PINNED_REV:
        raise SystemExit(f"scry tree is {rev}, pinned {PINNED_REV}")
    meta = {
        "binary_rev": rev,
        "binary_path": "$HOME/.cache/agent-targets/scry-residual-d2641588/target/release/scry",
        "binary_sha256": sha256_file(binary),
        "summonr_master": git_rev(SUMMONR_SRC) if (SUMMONR_SRC / ".git").exists() else None,
    }
    # git_rev on summonr returns the current branch HEAD, not master.
    code, master, _err = run_cmd(["git", "-C", str(SUMMONR_SRC), "rev-parse", "master"], 20)
    if code == 0:
        meta["summonr_master"] = master.strip()

    out = args.out_dir
    rows_path = out / "exp62_residual_rescore_rows.jsonl"
    timing_path = out / "exp62_residual_rescore_timing.jsonl"
    summary_path = out / "exp62_residual_rescore.json"

    if not args.summarize_only and not args.summonr_only:
        records = [
            json.loads(ln)
            for ln in (_PKG / "cases.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if args.repo:
            records = [r for r in records if r["repo"] == args.repo]
        if args.limit:
            records = records[: args.limit]
        done = last_rows(load_jsonl(rows_path), ("case_id", "checker"))
        timed = {
            t["case_id"]
            for t in load_jsonl(timing_path)
            if t.get("sample") in ("yardstick_invoked", "yardstick_uninvoked") and t.get("case_id")
        }
        by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in records:
            by_repo[record["repo"]].append(record)
        specs = sorted(by_repo)
        log(f"cases={len(records)} repos={len(specs)} jobs={JOBS} binary={rev[:12]}")
        index = 0
        threads: list[threading.Thread] = []
        while index < len(specs) or threads:
            threads = [t for t in threads if t.is_alive()]
            while index < len(specs) and len(threads) < JOBS:
                spec = specs[index]
                index += 1
                thread = threading.Thread(
                    target=work_repo,
                    args=(binary, spec, by_repo[spec], args.time_all, rows_path, timing_path, done, timed),
                    daemon=True,
                )
                thread.start()
                threads.append(thread)
            if threads:
                threads[0].join(5)
        log("YARDSTICK_RESCORE_DONE")

    if not args.summarize_only and not args.skip_summonr and args.limit == 0 and not args.repo:
        done_shas = {
            t["commit"]
            for t in load_jsonl(timing_path)
            if t.get("sample") == "summonr_master_50" and t.get("commit")
        }
        score_summonr(binary, timing_path, done_shas)
        log("SUMMONR_TIMING_DONE")

    rows = list(last_rows(load_jsonl(rows_path), ("case_id", "checker")).values())
    timings = load_jsonl(timing_path)
    summary = summarize(rows, timings, meta)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    verdict = summary["verdict"]["verdict"]
    log(f"RESCORE_DONE verdict={verdict} rows={len(rows)}")
    print(json.dumps({
        "verdict": verdict,
        "scry_residual": {
            "catch": summary["scry_residual"]["catch"],
            "false_alarm": summary["scry_residual"]["false_alarm"],
        },
        "largest_file_fallback": {
            "catch": summary["largest_file_fallback"]["catch"],
            "false_alarm": summary["largest_file_fallback"]["false_alarm"],
        },
        "timing": summary["timing"]["samples"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
