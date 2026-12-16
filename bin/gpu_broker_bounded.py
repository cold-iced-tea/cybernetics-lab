"""Lease-bound Colab allocation, metering, and OpenAI-compatible proxying."""
from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, field
import hmac
import http.client
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid

from colab_provider import (
    ATTEMPTS_ENV, CAPACITY_ENV, ENDPOINT, ENDPOINT_ID, FRESH_CONNECTION_ENV, NO_POST, NOTEBOOK, POST, REFUSAL,
    diagnostic, parse_diagnostics, parse_transport_diagnostics,
)
from foundry_capacity import OWNERSHIP_GRACE
from foundry_policy import ADMISSION_RESERVE_SECONDS

COLAB_WRAPPER = str(Path(__file__).with_name("foundry-colab4").resolve())

TIERS = {"a100": 40960, "l4": 23034}  # minimum clear fit is also checked on the VM
# Local admission limits (CU/hr), rounded up from the measured 11.77 / 4.82.
# A provider rate above these bounds invalidates the local spending estimate.
RATE_UPPER_BOUNDS = {"a100": 12.0, "l4": 5.0}
GUARANTEES = {
    "enforced_locally": ["request_deadline", "approved_gpu_tiers", "concurrent_leases",
                         "broker_inference_cutoff"],
    "best_effort_bounded": ["provider_cu_consumption"],
    "provider_cu_consumption": "best_effort_bounded",
}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")
LEASE_ID = re.compile(r"[a-f0-9]{12}")


class LeaseError(Exception):
    def __init__(self, code, message, kind="lease_rejected"):
        super().__init__(message)
        self.code = code
        self.kind = kind


class ProviderError(RuntimeError):
    def __init__(self, message, diagnostics=(), kind="provider_error"):
        super().__init__(message)
        self.diagnostics = list(diagnostics)
        self.kind = kind


def provider_errors(error):
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ProviderError):
            yield current
        pending.extend((current.__context__, current.__cause__))


def provider_diagnostics(error):
    entries = []
    for current in provider_errors(error):
        entries.extend(row for row in current.diagnostics if row not in entries)
    return entries


class NoCapacity(ProviderError):
    """Allocation explicitly refused before an assignment was created."""

class NoFit(RuntimeError):
    """Allocated GPU did not fit the pinned model."""


def positive(value, label):
    if type(value) not in (int, float) or not 0 < value < math.inf:
        raise ValueError(f"{label} must be a positive finite number")
    return value


@dataclass(frozen=True)
class Model:
    tiers: tuple[str, ...]
    vram_mib: int
    argv: tuple[str, ...]
    port: int


@dataclass(frozen=True)
class Approval:
    owner: str
    models: dict[str, Model]
    max_cu: float
    max_minutes: float
    override: str = ""

    @classmethod
    def from_file(cls, path):
        config = json.loads(Path(path).read_text())
        if not isinstance(config, dict):
            raise ValueError("approval must be a JSON object")
        owner = config.get("owner")
        override = config.get("owner_override", "")
        if not isinstance(owner, str) or not owner.strip() or not isinstance(override, str):
            raise ValueError("approval requires an owner and a string owner_override")
        max_cu = positive(config.get("max_cu"), "approval max_cu")
        minutes = positive(config.get("max_minutes"), "approval max_minutes")
        if minutes > 180 or (max_cu > 15 and not override.strip()):
            raise ValueError("approval exceeds preflight bounds or lacks an override reference")
        models = {}
        entries = config.get("models")
        if not isinstance(entries, dict) or not entries:
            raise ValueError("approval requires a model allowlist")
        for name, entry in entries.items():
            if not isinstance(entry, dict) or not MODEL_ID.fullmatch(name):
                raise ValueError(f"invalid approved model: {name}")
            tiers, argv = entry.get("gpu"), entry.get("argv")
            vram, port = entry.get("vram_mib"), entry.get("port")
            if (not isinstance(tiers, list) or not tiers or
                    any(not isinstance(tier, str) or tier not in TIERS for tier in tiers)
                    or len(set(tiers)) != len(tiers)):
                raise ValueError(f"{name}: expected approved A100/L4 tiers")
            if (type(vram) is not int or vram <= 0 or any(vram >= TIERS[tier] for tier in tiers)
                    or entry.get("context_tokens") != 16384 or entry.get("output_tokens") != 4096):
                raise ValueError(f"{name}: expected a verified GPU footprint at 16384/4096 tokens")
            if (type(port) is not int or not 0 < port <= 65535 or not isinstance(argv, list)
                    or not argv or any(not isinstance(arg, str) or not arg or "\0" in arg for arg in argv)):
                raise ValueError(f"{name}: expected a pinned server command and port")
            models[name] = Model(tuple(tiers), vram, tuple(argv), port)
        return cls(owner, models, max_cu, minutes, override)


@dataclass(frozen=True)
class ProviderUsage:
    balance: float
    rate: float
    count: int
    sampled_at: float


@dataclass(frozen=True)
class Assignment:
    gpu: str
    address: str | tuple[str, int]  # private Unix tunnel in production

    def connect(self, timeout):
        if isinstance(self.address, tuple):
            return socket.create_connection(self.address, timeout)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(self.address)
        except OSError:
            sock.close()
            raise
        return sock


class ColabAllocator:
    """Allocate one exact named session, then expose only its private SSH tunnel.

    The broker supplies a known name, remaining time, and a pinned launch configuration.
    Teardown targets only the requested session or its verified provider endpoint.
    """

    def __init__(self, stop_timeout, *, now=time.monotonic, fresh_connection: bool = False):
        self.binary = os.environ.get("COLAB_BIN") or COLAB_WRAPPER
        self.stop_timeout = stop_timeout
        self.now = now
        self.settlement_reserve = 0
        self.endpoints = {}
        self.notebooks = {}
        self.tunnels = {}
        self.uncertain = set()
        self.watch = None
        self.events = []
        self.diagnostics = []
        self.transport_diagnostics = []
        self.assign_attempts_used = 0
        self.fresh_connection = fresh_connection

    @property
    def teardown_reserve(self):
        return 4 * self.stop_timeout + 2 + self.settlement_reserve

    def _allocation_telemetry(self, stderr):
        self.transport_diagnostics.extend(parse_transport_diagnostics(stderr))
        self.assign_attempts_used = max(
            (int(attempt) for attempt in re.findall(rf"^{POST} ([1-4])$", stderr, re.M)),
            default=0,
        )
        if not self.watch:
            return
        for name, status, ms, attempt in re.findall(
                r"^FOUNDRY (busy|precheck|creating|refused|ambiguous|assigned|pending|lookup_error|"
                r"reconciled|unconfirmed|retry_held|unexpected_assignment) "
                r"(0|[45][0-9]{2}) ([0-9]{1,9})(?: ([1-4]))?$", stderr, re.M):
            self.events.append(dict(event=name, http=int(status) or None, elapsed_ms=int(ms),
                                    attempt=int(attempt or 1)))

    @staticmethod
    def _endpoint(stderr):
        endpoints = {value for line in stderr.splitlines()
                     if line.startswith(ENDPOINT + " ")
                     and ENDPOINT_ID.fullmatch(value := line.removeprefix(ENDPOINT + " "))}
        return next(iter(endpoints)) if len(endpoints) == 1 else None

    def _ownership(self, session, tier, stderr):
        if endpoint := self._endpoint(stderr):
            self.endpoints[session] = endpoint
        match = re.search(rf"^{NOTEBOOK} ([0-9a-f-]{{36}})$", stderr, re.M)
        if match:
            self.notebooks[session] = match[1], tier

    def _allocation_kind(self, stderr):
        lines = stderr.splitlines()
        if REFUSAL in lines and any(entry["phase"] == "assign" and entry["http_status"] == 412
                                    for entry in parse_diagnostics(stderr)):
            return "capacity_refused"
        if NO_POST in lines and not self._endpoint(stderr):
            return "allocation_not_submitted"
        if (POST not in lines and not re.search(rf"^{POST} [1-4]$", stderr, re.M)
                and not self._endpoint(stderr) and self.binary == COLAB_WRAPPER):
            return "allocation_not_submitted"
        return "allocation_uncertain"

    def _run(self, *args, timeout, code=None, phase=None):
        phase = phase or {"new": "assign", "exec": "vram_probe", "usage": "usage",
                          "stop": "teardown", "stop-endpoint": "teardown"}.get(args[0], "poll_reconcile")
        allocating = args[0] == "new"
        watched = allocating and self.watch
        started = False
        try:
            started_at = time.monotonic()
            left = timeout() if callable(timeout) else timeout
            env = {**os.environ, "COLAB_CLI_ASSIGN_RETRIES": "0"}
            for key in (FRESH_CONNECTION_ENV, ATTEMPTS_ENV, CAPACITY_ENV):
                env.pop(key, None)
            if allocating:
                env["FOUNDRY_DEADLINE"] = str(started_at + max(0, left - OWNERSHIP_GRACE))
                if self.binary == COLAB_WRAPPER:
                    if self.fresh_connection:
                        env[FRESH_CONNECTION_ENV] = "1"
                    if watched:
                        env[ATTEMPTS_ENV] = str(watched.get("max_assign_attempts", 1))
                        env[CAPACITY_ENV] = str(watched["capacity_seconds"])
            with subprocess.Popen(
                [self.binary, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True,
                env=env,
            ) as proc:
                started = True
                try:
                    if callable(timeout):
                        try:
                            stdout, stderr = proc.communicate(code or "", timeout=min(0.1, timeout()))
                        except subprocess.TimeoutExpired:
                            while True:
                                try:
                                    stdout, stderr = proc.communicate(timeout=min(0.1, timeout()))
                                    break
                                except subprocess.TimeoutExpired:
                                    pass
                    else:
                        stdout, stderr = proc.communicate(code or "", timeout=timeout)
                except BaseException as exc:
                    finished = False
                    if allocating:
                        # A match may be getting written to the local store or pipe.
                        try:
                            stdout, stderr = proc.communicate(timeout=0.5)
                            finished = True
                        except subprocess.TimeoutExpired:
                            with suppress(ProcessLookupError):
                                os.killpg(proc.pid, signal.SIGTERM)
                            with suppress(subprocess.TimeoutExpired):
                                stdout, stderr = proc.communicate(timeout=0.5)
                                finished = True
                    if not finished:
                        with suppress(ProcessLookupError):
                            os.killpg(proc.pid, signal.SIGKILL)
                        stdout, stderr = proc.communicate()
                    if allocating:
                        self._ownership(args[2], args[4], stderr)
                        self._allocation_telemetry(stderr)
                    if watched:
                        self.events.append(dict(event="interrupted",
                                                attempt=self.events[-1]["attempt"] if self.events else 1))
                    if isinstance(exc, (subprocess.TimeoutExpired, LeaseError)):
                        entries = parse_diagnostics(stderr)
                        entries.append(diagnostic(phase, "TimeoutError"))
                        kind = self._allocation_kind(stderr) if allocating else "provider_error"
                        raise ProviderError(f"colab {args[0]} timed out or was cancelled",
                                            entries, kind) from exc
                    raise
                return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
        except (OSError, subprocess.TimeoutExpired, LeaseError) as exc:
            category = "CommandError" if isinstance(exc, OSError) else "TimeoutError"
            kind = "provider_error"
            if allocating:
                kind = "allocation_uncertain" if started else "allocation_not_submitted"
            raise ProviderError(f"colab {args[0]} failed or timed out",
                                [diagnostic(phase, category)], kind) from exc

    @staticmethod
    def _lines(result, command, phase):
        if result.returncode:
            entries = parse_diagnostics(result.stderr) or [diagnostic(phase, "CommandError")]
            if phase == "teardown":
                entries = [row | {"phase": phase} for row in entries]
            raise ProviderError(f"colab {command} returned exit {result.returncode}", entries)
        return result.stdout.splitlines()

    def usage(self, timeout, *, phase="usage"):
        sampled_at = self.now()
        lines = self._lines(self._run("usage", timeout=timeout, phase=phase), "usage", phase)
        fields = []
        number = r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
        for pattern in (rf"Current balance: {number} compute units",
                        rf"Usage rate: {number}/hr",
                        r"Active assignments: (\d+)"):
            matches = [match[1] for line in lines if (match := re.fullmatch(pattern, line.strip()))]
            if len(matches) != 1:
                raise ProviderError("could not verify Colab usage (balance, rate, and Active assignments)",
                                    [diagnostic(phase, "UnverifiedState")])
            fields.append(matches[0])
        balance, rate = map(float, fields[:2])
        if not math.isfinite(balance) or not math.isfinite(rate):
            raise RuntimeError("Colab usage contains a non-finite balance or rate")
        return ProviderUsage(balance, rate, int(fields[2]), sampled_at)

    def sessions(self, timeout, *, phase="poll_reconcile"):
        lines = self._lines(self._run("sessions", timeout=timeout, phase=phase), "sessions", phase)
        rows = {}
        for line in lines:
            match = re.fullmatch(r"\[([^\]]+)\] (\S+) \| Hardware: ([^|]+) \| .+", line.strip())
            if match:
                name, endpoint, tier = match.groups()
                if endpoint in rows:
                    raise RuntimeError("duplicate endpoint in Colab sessions")
                rows[endpoint] = (name, tier.strip().lower())
        if not rows and "[colab] No active sessions found on server." not in lines:
            raise RuntimeError("could not verify Colab sessions")
        return rows

    def allocate(self, session, tier, model, remaining):
        # Reconcile ambiguous creation failures during teardown, even before new returns.
        timeout = remaining
        self.assign_attempts_used = 0
        if self.watch:
            self.events.clear()
            reserve = self.teardown_reserve
            if self.watch.get("max_assign_attempts", 1) > 1:
                if self.binary != COLAB_WRAPPER:
                    raise ProviderError("bounded retries require the Foundry wrapper",
                                        [diagnostic("assign", "UnverifiedState")],
                                        "allocation_not_submitted")
                reserve = max(reserve, ADMISSION_RESERVE_SECONDS)
            capacity_end = self.now() + self.watch["capacity_seconds"] - reserve

            def timeout():
                left = min(remaining(), capacity_end - self.now())
                if left <= 0:
                    raise LeaseError(410, "capacity window expired")
                return left

        self.uncertain.add(session)
        try:
            result = self._run("new", "-s", session, "--gpu", tier.upper(), timeout=timeout)
        except ProviderError as exc:
            if exc.kind in ("allocation_not_submitted", "capacity_refused"):
                self.uncertain.discard(session)
            raise
        self._ownership(session, tier.upper(), result.stderr)
        self._allocation_telemetry(result.stderr)
        provider_entries = parse_diagnostics(result.stderr)
        if self.watch:
            self.diagnostics.extend(row for row in provider_entries if row not in self.diagnostics)
        if result.returncode:
            diagnostics = provider_entries or [diagnostic("assign", "CommandError")]
            logging.warning("Colab new failed for %s (exit %s, diagnostics %s)",
                            session, result.returncode, diagnostics)
            kind = self._allocation_kind(result.stderr)
            if kind == "capacity_refused":
                self.uncertain.discard(session)
                raise ProviderError("Colab refused capacity", diagnostics, kind)
            if kind == "allocation_not_submitted":
                self.uncertain.discard(session)
                raise ProviderError("Colab allocation stopped before POST", diagnostics, kind)
            raise ProviderError("Colab allocation outcome is uncertain", diagnostics, "allocation_uncertain")
        if self.watch:
            self.provisioned_at = self.now()
        try:
            rows = self.sessions(remaining)
        except (RuntimeError, LeaseError) as exc:
            entries = provider_diagnostics(exc) or [diagnostic("poll_reconcile", "UnverifiedState")]
            raise ProviderError("could not verify the allocated Colab session", entries,
                                "allocation_uncertain") from exc
        matches = [(endpoint, actual) for endpoint, (name, actual) in rows.items() if name == session]
        if len(matches) != 1 or self.endpoints.get(session, matches[0][0]) != matches[0][0]:
            raise ProviderError("could not identify the allocated Colab session",
                                [diagnostic("poll_reconcile", "UnverifiedState")], "allocation_uncertain")
        endpoint, actual = matches[0]
        self.endpoints[session] = endpoint
        self.uncertain.discard(session)
        if actual != tier or len(rows) != 1:
            raise ProviderError("could not verify dedicated Colab GPU tier and account isolation",
                                [diagnostic("poll_reconcile", "UnverifiedState")])

        probe = (
            "import subprocess\n"
            "rows = subprocess.check_output(['nvidia-smi', '--query-gpu=name,memory.free', "
            "'--format=csv,noheader,nounits'], text=True).strip().splitlines()\n"
            "for row in rows: print('GPU_BROKER_GPU ' + row)\n"
        )
        lines = self._lines(self._run("exec", "-s", session, "--timeout", "10",
                                     timeout=remaining, code=probe), "exec", "vram_probe")
        hardware = [m.groups() for line in lines if
                    (m := re.fullmatch(r"GPU_BROKER_GPU ([^,]+),\s*(\d+)", line.strip()))]
        if (len(hardware) != 1 or not re.search(rf"\b{tier}\b", hardware[0][0], re.I)
                or int(hardware[0][1]) <= model.vram_mib):
            raise NoFit("VM GPU tier or free VRAM failed the pinned-model fit check")

        # Plain --proxy-mode can create a VM when a session disappears.
        proxy = shlex.join([self.binary, "ssh", "--proxy-mode", "--colab-internal-mode", "cmd",
                            "-s", session]).replace("%", "%%")
        command = shlex.join(["timeout", "--signal=KILL", str(remaining()), *model.argv])
        runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache"))
        runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="gpu-", dir=runtime_dir)
        address = str(Path(directory.name) / "sock")
        try:
            process = subprocess.Popen(
                ["ssh", "-F", os.devnull, "-T", "-o", f"ProxyCommand={proxy}",
                 "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={os.devnull}",
                 "-o", "ExitOnForwardFailure=yes", "-L", f"{address}:127.0.0.1:{model.port}",
                 "root@colab-runtime", command],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            directory.cleanup()
            raise ProviderError("could not launch Colab SSH tunnel",
                                [diagnostic("ssh_ready", "CommandError")]) from exc
        if self.watch:
            self.bootstrap_at = self.now()
        self.tunnels[session] = process, directory
        return Assignment(actual, address)

    def stop(self, session):
        tunnel = self.tunnels.pop(session, None)
        if tunnel:
            process, directory = tunnel
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=1)
            directory.cleanup()
        # A known endpoint requires a successful stop and two empty provider views.
        stop_errors = []
        if session in self.uncertain and session not in self.endpoints:
            try:
                if session in self.notebooks:
                    result = self._run("reconcile", *self.notebooks[session], timeout=self.stop_timeout)
                    self._lines(result, "reconcile", "teardown")
                    if endpoint := self._endpoint(result.stderr):
                        self.endpoints[session] = endpoint
                else:
                    before = self.sessions(self.stop_timeout, phase="teardown")
                    matches = [key for key, (name, _) in before.items() if name == session]
                    if len(matches) == 1:
                        self.endpoints[session] = matches[0]
            except ProviderError as exc:
                stop_errors.extend(exc.diagnostics)

        endpoint = self.endpoints.get(session)
        stopped = False
        if endpoint:
            self.uncertain.add(session)
            # Custom binaries keep their existing name-based stop interface.
            target = ("stop-endpoint", endpoint) if self.binary == COLAB_WRAPPER else ("stop", "-s", session)
            try:
                self._lines(self._run(*target, timeout=self.stop_timeout), target[0], "teardown")
                stopped = True
            except ProviderError as exc:
                stop_errors.extend(exc.diagnostics)
        try:
            rows = self.sessions(self.stop_timeout, phase="teardown")
            usage = self.usage(self.stop_timeout, phase="teardown")
        except ProviderError as exc:
            raise ProviderError(str(exc), stop_errors + exc.diagnostics) from exc
        if (rows or usage.count != 0 or usage.rate != 0
                or (session in self.uncertain and not stopped)):
            # A timed-out allocation may appear later, even when the first snapshot is empty.
            raise ProviderError(f"cannot confirm teardown of {session} (Active assignments: {usage.count})",
                                stop_errors + [diagnostic("teardown", "UnverifiedState")])
        self.endpoints.pop(session, None)
        self.notebooks.pop(session, None)
        self.uncertain.discard(session)
        return usage


@dataclass
class Lease:
    lease_id: str
    lease_token: str
    session: str
    model: str
    gpu: str
    max_cu: float
    max_minutes: float
    initial_balance: float
    started_at: float
    deadline: float
    rate: float
    sem: threading.BoundedSemaphore
    assignment: Assignment | None = None
    observed: float = 0.0
    sampled_at: float | None = None
    healthy: bool = False
    ready: bool = False
    cancelled: threading.Event = field(default_factory=threading.Event)
    sockets: set[socket.socket] = field(default_factory=set)
    lifecycle: threading.RLock = field(default_factory=threading.RLock)
    gone: bool = False
    in_flight: int = 0
    overshoot_cu: float = 0.0


class BoundedBroker:
    def __init__(self, approval, allocator, max_cu, max_minutes, rates, *, now,
                 max_concurrent=8, retry_attempts=3, retry_backoff=0.5, upstream_timeout=600,
                 idle_minutes=15, teardown_buffer_cu=0.05, monitoring_buffer_secs=5,
                 max_telemetry_age_secs=10, retry_teardown=True):
        self.approval, self.allocator, self.rates = approval, allocator, rates
        if set(rates) - RATE_UPPER_BOUNDS.keys():
            raise ValueError("bounded rates contain an unapproved GPU tier")
        self.max_cu = positive(max_cu, "serve max_cu")
        self.max_minutes = positive(max_minutes, "serve max_minutes")
        if self.max_cu > approval.max_cu or self.max_minutes > approval.max_minutes:
            raise ValueError("serve ceilings exceed the owner approval")
        self.now, self.max_concurrent = now, max(1, max_concurrent)
        self.retry_attempts = max(1, retry_attempts)
        self.retry_backoff = max(0, retry_backoff)
        self.upstream_timeout = positive(upstream_timeout, "upstream timeout")
        self.idle_seconds = positive(idle_minutes, "idle minutes") * 60
        self.teardown_buffer_cu = positive(teardown_buffer_cu, "teardown_buffer_cu")
        self.monitoring_buffer_secs = positive(monitoring_buffer_secs, "monitoring_buffer_secs")
        self.max_telemetry_age_secs = positive(max_telemetry_age_secs, "max_telemetry_age_secs")
        self.retry_teardown = retry_teardown
        self.lock = threading.RLock()
        self.admission = threading.Lock()
        self.halt = threading.Event()
        self.lease = None
        self.spent_cu = self.spent_seconds = 0.0
        self.last_proxy = 0.0
        self.next_stop_retry = 0.0
        self.last_error = None
        self.overshoot_events = []

    def _fresh(self, sampled_at):
        return 0 <= self.now() - sampled_at <= self.max_telemetry_age_secs

    def _check_usage(self, usage):
        if not self._fresh(usage.sampled_at):
            raise LeaseError(503, "stale Colab usage telemetry")
        if not 0 <= usage.balance < math.inf:
            raise LeaseError(503, "invalid Colab usage balance")

    @property
    def _time_reserve(self):
        return self.allocator.teardown_reserve + self.monitoring_buffer_secs

    def _usage(self, lease):
        elapsed = max(0, self.now() - lease.started_at)
        return elapsed, max(lease.observed, elapsed * lease.rate / 3600)

    def _remaining(self, lease):
        _, spent = self._usage(lease)
        cu = min(lease.max_cu, lease.initial_balance) - spent - self.teardown_buffer_cu
        seconds = min(lease.deadline - self.now(), cu * 3600 / lease.rate)
        return seconds - self._time_reserve, cu

    def _operating(self, lease):
        return (self.lease is lease and not self.halt.is_set() and not lease.cancelled.is_set()
                and (lease.sampled_at is None or self._fresh(lease.sampled_at))
                and self._remaining(lease)[0] > 0)

    def _time_left(self, lease):
        with self.lock:
            if not self._operating(lease):
                raise LeaseError(410, "lease expired, released, or out of budget")
            return self._remaining(lease)[0]

    def _entry(self, lease):
        seconds, cu = self._remaining(lease)
        return {"lease_id": lease.lease_id, "session": lease.session, "model": lease.model,
                "gpu": lease.gpu, "backend": lease.session, "authorized": True,
                "max_cu": lease.max_cu, "max_minutes": lease.max_minutes,
                "ttl_remaining_secs": max(0, seconds), "remaining_cu": max(0, cu),
                "overshoot_cu": lease.overshoot_cu}

    def status(self):
        with self.lock:
            lease = self.lease
            usable = bool(lease and self._operating(lease))
            active = bool(usable and lease.ready)
            backends = []
            if lease and lease.assignment:
                healthy = bool(active and lease.healthy)
                backends.append({"name": lease.session, "kind": "colab", "healthy": healthy,
                                 "loaded_models": [lease.model] if healthy else [],
                                 "in_flight": lease.in_flight})
            return {"lease_policy": "bounded-v1", "stopped": self.halt.is_set(),
                    "guarantees": GUARANTEES,
                    "active_leases": [self._entry(lease)] if active else [],
                    "queued_leases": [], "backends": backends,
                    "provisioning_session": lease.session if usable and not active else None,
                    "in_flight": lease.in_flight if lease else 0,
                    "overshoot_events": list(self.overshoot_events),
                    "teardown_error": self.last_error,
                    "teardown_pending": lease.session if lease and lease.cancelled.is_set() else None}

    def _request(self, payload):
        owner, model = payload.get("owner"), payload.get("model")
        if owner != self.approval.owner:
            raise LeaseError(403, "owner is outside the Colab approval")
        if not isinstance(model, str) or model not in self.approval.models:
            raise LeaseError(403, "no verified pinned model for this lease")
        if payload.get("backend"):
            raise LeaseError(400, "bounded leases select a dedicated backend")
        cu = positive(payload.get("max_cu"), "max_cu")
        minutes = positive(payload.get("max_minutes"), "max_minutes")
        if cu > self.max_cu or minutes > self.max_minutes:
            raise LeaseError(403, "lease caps exceed broker approval")
        override = payload.get("owner_override", "")
        hard_cap = payload.get("require_hard_provider_cap", False)
        if type(hard_cap) is not bool:
            raise LeaseError(400, "require_hard_provider_cap must be a boolean")
        if hard_cap:
            raise LeaseError(422, "provider cannot supply a hardware-enforced CU cutoff")
        if (not isinstance(override, str) or
                (cu > 15 or override) and (not self.approval.override or
                 not hmac.compare_digest(override.encode(), self.approval.override.encode()))):
            raise LeaseError(403, "missing or unverified owner override")
        gpu = payload.get("gpu")
        tiers = [part.strip().lower() for part in gpu.split(",")] if isinstance(gpu, str) else gpu
        if (not isinstance(tiers, list) or not tiers
                or any(not isinstance(tier, str) or tier not in TIERS for tier in tiers)
                or len(set(tiers)) != len(tiers)):
            raise LeaseError(400, "gpu must list distinct a100/l4 tiers in preference order")
        return model, tiers, cu, minutes

    def acquire(self, payload, *, deadline=None):
        request_start = self.now()
        model, tiers, cu, minutes = self._request(payload)
        request_deadline = request_start + minutes * 60
        if deadline is not None:
            request_deadline = min(request_deadline, deadline)
        pin = self.approval.models[model]
        if not self.admission.acquire(blocking=False):
            raise LeaseError(409, "Colab allocation or shutdown in progress")
        try:
            # release() settles both counters and removes the active lease
            # under this same lock. Admission serializes all new allocations.
            with self.lock:
                if self.halt.is_set() or self.lease:
                    raise LeaseError(409, "another Colab assignment is active or awaiting teardown")
                approval_cu_start = self.spent_cu
                approval_seconds_left = self.max_minutes * 60 - self.spent_seconds
                if minutes * 60 > approval_seconds_left or cu > self.max_cu - approval_cu_start:
                    raise LeaseError(403, "lease caps exceed remaining broker approval")

            def request_left():
                remaining = request_deadline - self.now()
                if remaining <= 0:
                    raise LeaseError(410, "cumulative request deadline reached")
                return remaining

            for tier in tiers:
                request_left()
                if tier not in pin.tiers or pin.vram_mib >= TIERS[tier]:
                    continue
                rate = RATE_UPPER_BOUNDS[tier]
                configured_rate = self.rates.get(tier)
                if type(configured_rate) not in (int, float) or not 0 < configured_rate <= rate:
                    raise LeaseError(503, "unvalidated conservative GPU rate; refusing admission")
                with self.lock:
                    if self.halt.is_set() or self.lease:
                        raise LeaseError(409, "another Colab assignment is active or awaiting teardown")
                    remaining_cu = cu - (self.spent_cu - approval_cu_start)
                    if (remaining_cu > self.max_cu - self.spent_cu or
                            remaining_cu <= self.teardown_buffer_cu or request_left() <= self._time_reserve):
                        raise LeaseError(403, "lease caps exceed remaining broker approval")
                try:
                    usage = self.allocator.usage(min(9, self.max_telemetry_age_secs, self.allocator.stop_timeout, request_left()))
                finally:
                    request_left()
                self._check_usage(usage)
                if usage.count or usage.rate != 0:
                    raise LeaseError(409, "Colab account already has unmetered activity")
                started_at = self.now()
                remaining_secs = request_deadline - started_at
                if remaining_secs <= 0:
                    request_left()
                if (remaining_cu > usage.balance or
                        min(remaining_secs, (remaining_cu - self.teardown_buffer_cu) * 3600 / rate)
                        <= self._time_reserve):
                    continue
                lid = uuid.uuid4().hex[:12]
                lease = Lease(lid, secrets.token_urlsafe(32), "gpu-broker-" + lid, model, tier,
                              remaining_cu, remaining_secs / 60, usage.balance, started_at,
                              request_deadline, rate, threading.BoundedSemaphore(self.max_concurrent))
                try:
                    with lease.lifecycle:
                        with self.lock:
                            if self.halt.is_set():
                                raise LeaseError(503, "broker is shutting down")
                            self.lease = lease
                            self.last_error = None
                            self.next_stop_retry = 0
                            self.last_proxy = lease.started_at
                        assignment = self.allocator.allocate(lease.session, tier, pin, lambda: self._time_left(lease))
                        self._time_left(lease)
                        if assignment.gpu != tier:
                            raise RuntimeError("allocator did not verify the requested GPU tier")
                        with self.lock:
                            self.lease.assignment = assignment
                        self.sample_usage(lease)
                        try:
                            while not self.probe(lease):
                                if isinstance(self.allocator, ColabAllocator):
                                    tunnel = self.allocator.tunnels.get(lease.session)
                                    if tunnel and tunnel[0].poll() is not None:
                                        raise ProviderError("model bootstrap exited before readiness",
                                                            [diagnostic("ssh_ready", "CommandError")])
                                lease.cancelled.wait(min(0.25, self._time_left(lease)))
                        except LeaseError as exc:
                            raise ProviderError("Colab SSH or model readiness deadline reached",
                                                [diagnostic("ssh_ready", "TimeoutError")]) from exc
                        with self.lock:
                            self._time_left(lease)
                            lease.ready = True
                            self.last_proxy = self.now()
                            return self._entry(lease) | {"lease_token": lease.lease_token, "status": "active",
                                                         "owner": self.approval.owner, "loaded_models": [model],
                                                         "guarantees": GUARANTEES}
                except Exception as exc:
                    cleanup_error = None
                    try:
                        self.release(lid)
                    except LeaseError as error:
                        if not isinstance(exc, ProviderError) or exc.kind != "allocation_uncertain":
                            raise
                        cleanup_error = error
                    if isinstance(exc, ProviderError):
                        cause = exc.__cause__
                        code = cause.code if isinstance(cause, LeaseError) else 503
                        raise LeaseError(code, str(exc), exc.kind) from (cleanup_error or exc)
                    request_left()
                    if isinstance(exc, NoFit):
                        raise LeaseError(503, str(exc), "model_does_not_fit") from exc
                    if isinstance(exc, LeaseError):
                        raise
                    raise LeaseError(503, "Colab allocation or verification failed") from exc
            request_left()
            raise LeaseError(503, "no preferred tier with verified rate, fit, capacity and budget")
        except RuntimeError as exc:
            raise LeaseError(503, str(exc)) from exc
        finally:
            self.admission.release()

    def sample_usage(self, lease, *, provisioning=False):
        timeout = min(5, self._time_left(lease))
        usage = self.allocator.usage(timeout)
        self._time_left(lease)
        self._check_usage(usage)
        if provisioning and usage.count == 0 and usage.rate == 0:
            return
        if usage.count != 1 or not 0 < usage.rate <= lease.rate:
            raise RuntimeError("could not verify sole assignment and bounded billing rate")
        with self.lock:
            lease.sampled_at = max(lease.sampled_at or usage.sampled_at, usage.sampled_at)
            # CLI rounds balances to two decimal places.
            delta = lease.initial_balance - usage.balance
            lease.observed = max(lease.observed, delta + 0.01 if delta > 0 else 0)

    def probe(self, lease):
        healthy = False
        sock = None
        conn = http.client.HTTPConnection("localhost")
        try:
            sock = self.connect(lease, timeout=2)
            conn.sock = sock
            conn.request("GET", "/v1/models")
            with conn.getresponse() as response:
                if response.status == 200:
                    listing = json.loads(response.read(1024 * 1024 + 1))
                    healthy = any(isinstance(row, dict) and row.get("id") == lease.model
                                  for row in listing["data"])
        except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError):
            pass
        finally:
            conn.close()
            self.unregister(lease, sock)
        with self.lock:
            lease.healthy = healthy and self._operating(lease)
            return lease.healthy

    def validate(self, lid, token, model, backend, *, healthy=True):
        if not isinstance(lid, str) or not LEASE_ID.fullmatch(lid):
            raise LeaseError(401, "X-Gpu-Lease must contain one lease ID")
        with self.lock:
            lease = self.lease
            if not lease or lease.lease_id != lid or not lease.ready or not isinstance(token, str) or not hmac.compare_digest(lease.lease_token, token):
                raise LeaseError(403, "no authorized lease for X-Gpu-Lease")
            self._time_left(lease)
            if (model is not None and model != lease.model) or (backend and backend != lease.session):
                raise LeaseError(403, "model or backend does not match the lease")
            if healthy and not lease.healthy:
                raise LeaseError(503, "the leased Colab backend is unhealthy")
            return lease

    def connect(self, lease, timeout):
        sock = lease.assignment.connect(min(timeout, self._time_left(lease)))
        with self.lock:
            try:
                self._time_left(lease)
            except LeaseError:
                sock.close()
                raise
            lease.sockets.add(sock)
        return sock

    def unregister(self, lease, sock):
        if sock is not None:
            with self.lock:
                lease.sockets.discard(sock)
            sock.close()

    def release(self, lid):
        with self.lock:
            lease = self.lease
            if not lease or lease.lease_id != lid:
                return False
            lease.cancelled.set()
            for sock in lease.sockets:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
        with lease.lifecycle:
            if lease.gone:
                return True
            if not self.retry_teardown and self.last_error:
                raise LeaseError(503, self.last_error, "teardown_unconfirmed")
            try:
                usage = self.allocator.stop(lease.session)
                self._check_usage(usage)
            except Exception as exc:
                error = f"Colab teardown unconfirmed for {lease.session}"
                if isinstance(exc, ProviderError) or re.fullmatch(r"Active assignments: \d+", str(exc)):
                    error += f": {exc}"
                with self.lock:
                    self.last_error = error
                    self.next_stop_retry = self.now() + 2
                raise LeaseError(503, error, "teardown_unconfirmed") from exc
            with self.lock:
                elapsed, spent = self._usage(lease)
                delta = lease.initial_balance - usage.balance
                actual = max(spent, delta + 0.01 if delta > 0 else 0)
                lease.overshoot_cu = max(0.0, actual - lease.max_cu)
                if lease.overshoot_cu > 0:
                    event = {"lease_id": lid, "overshoot_cu": lease.overshoot_cu}
                    self.overshoot_events.append(event)
                    logging.warning("GPU lease %s teardown overshoot: %.6f CU", lid, lease.overshoot_cu)
                self.spent_cu += actual
                self.spent_seconds += elapsed
                self.lease = None
                self.last_error = None
                lease.gone = True
            return True

    def reap(self):
        with self.lock:
            lease = self.lease
            if (not lease or self.now() < self.next_stop_retry
                    or (not self.retry_teardown and self.last_error)):
                return
            idle = lease.ready and not lease.in_flight and self.now() - self.last_proxy >= self.idle_seconds
            if self._operating(lease) and not idle:
                return
        with suppress(LeaseError):
            self.release(lease.lease_id)

    def monitor(self):
        while not self.halt.wait(0.1):
            self.reap()

    def refresh(self):
        while not self.halt.wait(1):
            with self.lock:
                lease = self.lease
                if not lease or not self._operating(lease):
                    continue
                ready = lease.ready
            try:
                self.sample_usage(lease, provisioning=not ready)
                if ready:
                    self.probe(lease)
            except (RuntimeError, LeaseError):
                with suppress(LeaseError):
                    self.release(lease.lease_id)

    def shutdown(self):
        self.halt.set()
        with self.admission:
            with self.lock:
                lease = self.lease
            if lease:
                self.release(lease.lease_id)


def make_handler(state, base, length_required, body_limit, control_bytes, proxy_bytes, transient_codes):
    class Handler(base):
        def _error(self, exc):
            payload = {"error": str(exc), "error_kind": exc.kind}
            entries = provider_diagnostics(exc)
            if entries:
                payload["provider_diagnostics"] = entries
            self._send_json(exc.code, payload)

        def _lease_header(self):
            values = self.headers.get_all("X-Gpu-Lease", [])
            return values[0] if len(values) == 1 else None

        def _token_header(self):
            values = self.headers.get_all("X-Gpu-Lease-Token", [])
            return values[0] if len(values) == 1 else None

        def _backend_header(self):
            values = self.headers.get_all("X-Gpu-Backend", [])
            if len(values) > 1:
                raise LeaseError(400, "expected one X-Gpu-Backend header")
            return values[0] if values else ""

        def do_GET(self):
            path = self._route_path()
            if path in {"/status", "/health"}:
                self._send_json(200, state.status())
                return
            try:
                if not path.startswith("/v1/"):
                    raise LeaseError(404, "not found")
                lease = state.validate(self._lease_header(), self._token_header(), None, self._backend_header())
                row = {"id": lease.model, "object": "model", "owned_by": "gpu-broker"}
                if path == "/v1/models":
                    self._send_json(200, {"object": "list", "data": [row]})
                elif path.startswith("/v1/models/") and urllib.parse.unquote(path[11:]) == lease.model:
                    self._send_json(200, row)
                else:
                    raise LeaseError(404, "no such route or model on this lease")
            except LeaseError as exc:
                self._error(exc)

        def do_POST(self):
            path = self._route_path()
            try:
                if path.startswith("/v1/"):
                    state.validate(self._lease_header(), self._token_header(), None, self._backend_header())
                body = self._read_body(proxy_bytes if path.startswith("/v1/") else control_bytes)
                if path == "/lease":
                    self._send_json(200, state.acquire(self._json(body)))
                elif re.fullmatch(r"/lease/[a-f0-9]{12}/heartbeat", path):
                    with state.lock:
                        lease = state.validate(path.split("/")[2], self._token_header(), None, "", healthy=False)
                        entry = state._entry(lease)
                    self._send_json(200, entry | {"status": "active"})
                elif path.startswith("/v1/"):
                    if not re.fullmatch(r"/v1/[a-z]+(?:/[a-z]+)*", path):
                        raise LeaseError(400, "invalid OpenAI API path")
                    if path == "/v1/route" or path.startswith("/v1/homeostat/"):
                        raise LeaseError(404, "not found")
                    payload = self._json(body)
                    model = payload.get("model")
                    if not isinstance(model, str) or not model:
                        raise LeaseError(400, "request must name the leased model")
                    # Forward the same parsed model that was validated, including with duplicate JSON keys.
                    self._proxy(json.dumps(payload).encode(), model)
                else:
                    raise LeaseError(404, "not found")
            except length_required as exc:
                self.close_connection = True
                self._error(LeaseError(411, str(exc)))
            except body_limit as exc:
                self.close_connection = True
                self._error(LeaseError(413, str(exc)))
            except ValueError as exc:
                self.close_connection = True
                self._error(LeaseError(400, str(exc)))
            except LeaseError as exc:
                self.close_connection = True
                self._error(exc)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        @staticmethod
        def _json(body):
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("expected a JSON object")
            return payload

        def do_DELETE(self):
            path = self._route_path()
            if not re.fullmatch(r"/lease/[a-f0-9]{12}", path):
                self._send_json(404, {"error": "unknown lease"})
                return
            lid = path.split("/")[2]
            try:
                released = state.release(lid)
                self._send_json(200 if released else 404, {"released": released, "lease_id": lid})
            except LeaseError as exc:
                self._error(exc)

        def _proxy(self, body, model):
            lid, backend = self._lease_header(), self._backend_header()
            lease = state.validate(lid, self._token_header(), model, backend)
            while not lease.sem.acquire(timeout=min(0.1, state._time_left(lease))):
                state.validate(lid, self._token_header(), model, backend)
            counted = False
            try:
                with state.lock:
                    state.validate(lid, self._token_header(), model, backend)
                    lease.in_flight += 1
                    counted = True
                    state.last_proxy = state.now()
                self._exchange(lease, lid, backend, body, model)
            finally:
                with state.lock:
                    if counted:
                        lease.in_flight -= 1
                        state.last_proxy = state.now()
                lease.sem.release()

        def _exchange(self, lease, lid, backend, body, model):
            headers = {key: self.headers[key] for key in ("Content-Type", "Accept", "Authorization")
                       if key in self.headers}
            headers = {k: v for k, v in headers.items() if k.lower() not in {"x-gpu-lease", "x-gpu-lease-token"}}
            for attempt in range(state.retry_attempts):
                if attempt:
                    # Cap retry backoff at the actual remaining time and wake it on release.
                    lease.cancelled.wait(min(state.retry_backoff * 2 ** min(attempt - 1, 20),
                                             state._time_left(lease)))
                state.validate(lid, self._token_header(), model, backend)
                conn = http.client.HTTPConnection("localhost")
                sock = None
                started = False
                try:
                    sock = state.connect(lease, state.upstream_timeout)
                    conn.sock = sock
                    state.validate(lid, self._token_header(), model, backend)
                    conn.request("POST", self.path, body=body, headers=headers)
                    with conn.getresponse() as response:
                        state.validate(lid, self._token_header(), model, backend)
                        if response.status in transient_codes and attempt + 1 < state.retry_attempts:
                            continue
                        content_type = response.getheader("Content-Type", "application/json")
                        streaming = content_type.split(";", 1)[0].strip().lower() == "text/event-stream"
                        if streaming:
                            data = None
                        else:
                            data = response.read(proxy_bytes + 1)
                            if len(data) > proxy_bytes or (response.length is not None and response.length > 0):
                                raise LeaseError(502, "upstream response exceeded the size limit or was incomplete")
                        state.validate(lid, self._token_header(), model, backend)
                        started = True
                        self.send_response(response.status)
                        self.send_header("Content-Type", content_type)
                        self.send_header("X-Gpu-Backend", lease.session)
                        if streaming:
                            self.send_header("Transfer-Encoding", "chunked")
                            self.send_header("Connection", "close")
                            self.close_connection = True
                        else:
                            self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        if streaming:
                            self._stream(lease, response)
                        else:
                            self.wfile.write(data)
                        return
                except (OSError, http.client.HTTPException, LeaseError) as exc:
                    if started:
                        self.close_connection = True
                        return
                    state.validate(lid, self._token_header(), model, backend)
                    if isinstance(exc, LeaseError):
                        raise
                    if attempt + 1 == state.retry_attempts:
                        with state.lock:
                            lease.healthy = False
                        raise LeaseError(502, "leased Colab upstream failed", "upstream_error") from exc
                finally:
                    conn.close()
                    state.unregister(lease, sock)

        def _stream(self, lease, response):
            previous_timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(min(1, state._time_left(lease)))
                while data := response.read1(16384):
                    state._time_left(lease)
                    self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                state._time_left(lease)
                self.wfile.write(b"0\r\n\r\n")
            finally:
                self.connection.settimeout(previous_timeout)

    return Handler
