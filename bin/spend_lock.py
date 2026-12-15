#!/usr/bin/env python3
"""Spend lock for paid lab resources (benchmarks/SPEND-LOCK.md).

One claim per resource at a time. A claim records who holds it, for which run,
which resource (colab, gemini or both), the CU and USD caps, the start time and
the expected end. Caps are recorded, never changed: there is no command that
raises them.

    python3 bin/spend_lock.py claim --holder NAME --kind bot|worker --run-id ID \
        --resource colab|gemini|both [--cu-cap N] [--usd-cap N] (--expected-end ISO | --duration 90m)
    python3 bin/spend_lock.py release --run-id ID --holder NAME [--stale --reason TEXT]
    python3 bin/spend_lock.py status [--resource R] [--json]

Exit codes: 0 ok; 1 refused (an unexpired claim holds the resource, or no such
claim to release); 2 bad arguments or unreadable lock file; 3 refused because a
*stale* claim holds the resource (it is reported, never taken over: release it
explicitly with ``release --stale``).

Lock file: ``$LAB_SPEND_LOCK`` if set, else ``$HOME/.cache/cybernetics-lab/spend-lock.json``.
Every change happens under an exclusive ``flock`` on ``<lock file>.flock`` and is
written with a temp file + fsync + rename. Standard library only, $0.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import socket
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = "spend-lock/v1"
RESOURCES = ("colab", "gemini")
RESOURCE_CHOICES = RESOURCES + ("both",)
KINDS = ("bot", "worker")
HISTORY_KEEP = 200

EXIT_OK, EXIT_REFUSED, EXIT_USAGE, EXIT_STALE = 0, 1, 2, 3


class LockError(Exception):
    """Bad arguments or an unreadable lock file."""


def default_lock_path() -> Path:
    env = os.environ.get("LAB_SPEND_LOCK")
    return Path(env) if env else Path.home() / ".cache" / "cybernetics-lab" / "spend-lock.json"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(s: str) -> datetime:
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise LockError(f"not an ISO-8601 time: {s!r}") from None
    if dt.tzinfo is None:
        raise LockError(f"time needs a timezone (e.g. 2026-12-14T18:00:00Z): {s!r}")
    return dt.astimezone(timezone.utc)


def parse_duration(s: str) -> timedelta:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd])\s*", s)
    if not m:
        raise LockError(f"duration must look like 45m, 2h or 1d: {s!r}")
    n = float(m.group(1))
    unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
    return timedelta(**{unit: n})


def covers(resource: str) -> set[str]:
    return set(RESOURCES) if resource == "both" else {resource}


def is_stale(claim: dict[str, Any], at: datetime) -> bool:
    return parse_time(claim["expected_end"]) <= at


class SpendLock:
    def __init__(self, path: Path | None = None, clock=now_utc) -> None:
        self.path = Path(path) if path else default_lock_path()
        self.clock = clock

    # -- storage ---------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self) -> Iterator[dict[str, Any]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(self.path) + ".flock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                state = self._read()
                before = json.dumps(state, sort_keys=True)
                yield state
                if json.dumps(state, sort_keys=True) != before:
                    self._write(state)
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema": SCHEMA, "claims": [], "history": []}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as exc:
            # Fail closed: a corrupt lock file is not an empty one.
            raise LockError(f"lock file {self.path} is not valid JSON ({exc}); fix or move it by hand") from None
        if state.get("schema") != SCHEMA or not isinstance(state.get("claims"), list):
            raise LockError(f"lock file {self.path} has an unknown schema; refusing to touch it")
        state.setdefault("history", [])
        return state

    def _write(self, state: dict[str, Any]) -> None:
        state["history"] = state["history"][-HISTORY_KEEP:]
        fd, tmp = tempfile.mkstemp(prefix=".spend-lock-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, indent=1, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise

    # -- operations ------------------------------------------------------------
    def claim(self, *, holder: str, kind: str, run_id: str, resource: str,
              cu_cap: float | None, usd_cap: float | None, expected_end: datetime) -> tuple[int, dict[str, Any]]:
        if not holder.strip() or not run_id.strip():
            raise LockError("holder and run id must be non-empty")
        if kind not in KINDS:
            raise LockError(f"kind must be one of {KINDS}")
        if resource not in RESOURCE_CHOICES:
            raise LockError(f"resource must be one of {RESOURCE_CHOICES}")
        need = covers(resource)
        if "colab" in need and cu_cap is None:
            raise LockError("a colab claim needs --cu-cap")
        if "gemini" in need and usd_cap is None:
            raise LockError("a gemini claim needs --usd-cap")
        for name, cap in (("cu cap", cu_cap), ("usd cap", usd_cap)):
            if cap is not None and not (cap >= 0 and cap == cap and cap != float("inf")):
                raise LockError(f"{name} must be a finite number >= 0")
        start = self.clock()
        if expected_end <= start:
            raise LockError("expected end must be in the future")
        with self._locked() as state:
            blocking = [c for c in state["claims"] if covers(c["resource"]) & need]
            if blocking:
                stale = [c for c in blocking if is_stale(c, start)]
                live = [c for c in blocking if not is_stale(c, start)]
                code = EXIT_REFUSED if live else EXIT_STALE
                return code, {"refused": True, "stale": not live,
                              "held_by": [self._describe(c, start) for c in live + stale]}
            claim = {"claim_id": uuid.uuid4().hex[:12], "holder": holder, "kind": kind, "run_id": run_id,
                     "resource": resource, "cu_cap": cu_cap, "usd_cap": usd_cap,
                     "started_at": iso(start), "expected_end": iso(expected_end),
                     "host": socket.gethostname(), "pid": os.getpid()}
            state["claims"].append(claim)
            state["history"].append({"event": "claim", "at": iso(start), **claim})
            return EXIT_OK, {"refused": False, "claim": claim}

    def release(self, *, run_id: str, holder: str, stale: bool = False,
                reason: str | None = None) -> tuple[int, dict[str, Any]]:
        at = self.clock()
        with self._locked() as state:
            mine = [c for c in state["claims"] if c["run_id"] == run_id]
            if not mine:
                return EXIT_REFUSED, {"released": [], "error": f"no claim for run id {run_id!r}"}
            out, errors = [], []
            for c in mine:
                if c["holder"] == holder:
                    pass
                elif not stale:
                    errors.append(f"claim {c['claim_id']} is held by {c['holder']!r}, not {holder!r}")
                    continue
                elif not is_stale(c, at):
                    errors.append(f"claim {c['claim_id']} by {c['holder']!r} has not expired "
                                  f"(expected end {c['expected_end']}); only its holder may release it")
                    continue
                elif not (reason or "").strip():
                    errors.append("releasing someone else's stale claim needs --reason")
                    continue
                state["claims"].remove(c)
                ev = {"event": "release" if c["holder"] == holder else "release_stale", "at": iso(at),
                      "released_by": holder, "reason": reason, **c}
                state["history"].append(ev)
                out.append(ev)
            return (EXIT_OK if out and not errors else EXIT_REFUSED), {"released": out, "errors": errors}

    def status(self, resource: str | None = None) -> dict[str, Any]:
        at = self.clock()
        with self._locked() as state:
            claims = [c for c in state["claims"]
                      if resource is None or covers(c["resource"]) & covers(resource)]
            described = [self._describe(c, at) for c in claims]
        return {"lock_file": str(self.path), "now": iso(at),
                "active": [d for d in described if not d["stale"]],
                "stale": [d for d in described if d["stale"]]}

    @staticmethod
    def _describe(c: dict[str, Any], at: datetime) -> dict[str, Any]:
        end = parse_time(c["expected_end"])
        return {**c, "stale": end <= at,
                "overdue_minutes": round(max(0.0, (at - end).total_seconds() / 60), 1)}


def _fmt(d: dict[str, Any]) -> str:
    caps = ", ".join(x for x in (f"cu_cap={d['cu_cap']}" if d.get("cu_cap") is not None else "",
                                 f"usd_cap={d['usd_cap']}" if d.get("usd_cap") is not None else "") if x)
    tail = f" STALE (overdue {d['overdue_minutes']} min)" if d.get("stale") else ""
    return (f"{d['resource']}: {d['holder']} ({d['kind']}) run={d['run_id']} {caps} "
            f"started={d['started_at']} expected_end={d['expected_end']} claim={d['claim_id']}{tail}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Claim, release or inspect the lab spend lock.")
    ap.add_argument("--lock-file", type=Path, default=None, help="default: $LAB_SPEND_LOCK or $HOME/.cache/cybernetics-lab/spend-lock.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("claim")
    c.add_argument("--holder", required=True)
    c.add_argument("--kind", required=True, choices=KINDS)
    c.add_argument("--run-id", required=True)
    c.add_argument("--resource", required=True, choices=RESOURCE_CHOICES)
    c.add_argument("--cu-cap", type=float)
    c.add_argument("--usd-cap", type=float)
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--expected-end", help="ISO-8601 with timezone")
    g.add_argument("--duration", help="e.g. 45m, 2h")
    c.add_argument("--json", action="store_true")
    r = sub.add_parser("release")
    r.add_argument("--run-id", required=True)
    r.add_argument("--holder", required=True, help="who is releasing")
    r.add_argument("--stale", action="store_true", help="release another holder's expired claim (needs --reason)")
    r.add_argument("--reason")
    r.add_argument("--json", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--resource", choices=RESOURCE_CHOICES)
    s.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    lock = SpendLock(args.lock_file)
    try:
        if args.cmd == "claim":
            end = parse_time(args.expected_end) if args.expected_end else lock.clock() + parse_duration(args.duration)
            code, res = lock.claim(holder=args.holder, kind=args.kind, run_id=args.run_id, resource=args.resource,
                                   cu_cap=args.cu_cap, usd_cap=args.usd_cap, expected_end=end)
            if args.json:
                print(json.dumps(res, indent=1))
            elif code == EXIT_OK:
                print("claimed " + _fmt({**res["claim"], "stale": False}))
            else:
                what = "a STALE claim (release it explicitly; it is never taken over)" if res["stale"] else "an active claim"
                print(f"refused: {args.resource} is held by {what}:", file=sys.stderr)
                for d in res["held_by"]:
                    print("  " + _fmt(d), file=sys.stderr)
            return code
        if args.cmd == "release":
            code, res = lock.release(run_id=args.run_id, holder=args.holder, stale=args.stale, reason=args.reason)
            if args.json:
                print(json.dumps(res, indent=1))
            else:
                for ev in res["released"]:
                    print(f"released {ev['resource']} claim {ev['claim_id']} (run {ev['run_id']}, holder {ev['holder']})")
                for e in res.get("errors", []) + ([res["error"]] if "error" in res else []):
                    print("refused: " + e, file=sys.stderr)
            return code
        st = lock.status(args.resource)
        if args.json:
            print(json.dumps(st, indent=1))
        else:
            print(f"lock file: {st['lock_file']}  now: {st['now']}")
            if not st["active"] and not st["stale"]:
                print("  free")
            for d in st["active"] + st["stale"]:
                print("  " + _fmt(d))
        return EXIT_STALE if st["stale"] else EXIT_OK
    except LockError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
