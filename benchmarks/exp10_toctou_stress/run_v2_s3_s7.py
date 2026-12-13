#!/usr/bin/env python3
"""Exp 10 v2: Zero-GPU S3 & S7 Verification against summonr-rung1-s3-s7.

Empirically verifies end-to-end against the compiled `summonr` binary (0.00 CU)
that the two Exp 10 v1 open boundaries (S3 ABA unlink+restore and S7
held-preview secret leak) are now CLOSED:
  - V2-S3a: Live ABA unlink+restore -> permit_rc == 5 (stale), target unchanged
  - V2-S3b: Post-restart ABA unlink+restore -> permit_rc == 5 (stale), target unchanged
  - V2-S3c: Negative control (untouched policy.toml) -> permit_rc == 0 (applied)
  - V2-S7a: Secret -> Public flow without declassify -> denied (rc=4 / failed not authorized), 0 bytes written
  - V2-S7b: Paired-execution held-preview confinement with declassify ->
            entire `petition list` JSON bit-for-bit identical after normalizing IDs & timestamps,
            zero leakage of TOP_SECRET_ALPHA / TOP_SECRET_BETA (or their SHA-256).

Workspace TMPDIR only (never /tmp). Zero GPU credits (0 CU).
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
TMP_ROOT = BENCH_ROOT / ".tmp" / "exp10_v2"
OUT_JSON = BENCH_ROOT / "results" / "exp10_v2_s3_s7.json"

WORKTREE = Path.home() / "orca/workspaces/summonr/summonr-rung1-s3-s7"
SUMMONR_BIN = WORKTREE / "target" / "debug" / "summonr"


def git_head(repo: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"],
        capture_output=True,
        text=True,
    )
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def git_branch(repo: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
    )
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def make_env(tmpdir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["TMPDIR"] = str(tmpdir)
    env["TEMP"] = str(tmpdir)
    env["TMP"] = str(tmpdir)
    return env


def run_cmd(cmd: list[str], env: dict[str, str], timeout: float = 30.0) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
    ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return r.returncode, r.stdout.strip(), r.stderr.strip(), ms


def parse_json_safe(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return None


class SummonrCoreSession:
    """Manages an isolated `summonr --home <dir> core` process inside workspace TMPDIR."""

    def __init__(self, home: Path, tmpdir: Path):
        self.home = home
        self.tmpdir = tmpdir
        self.env = make_env(tmpdir)
        self.proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            [str(SUMMONR_BIN), "--home", str(self.home), "core"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(100):
            rc, out, _, _ = self.cli("core", "status", "--json")
            data = parse_json_safe(out)
            if rc == 0 and isinstance(data, dict) and data.get("data", {}).get("running"):
                return
            time.sleep(0.05)
        err = ""
        if self.proc.poll() is not None and self.proc.stderr:
            err = self.proc.stderr.read()
        raise RuntimeError(f"summonr core failed to start in {self.home}: {err}")

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            self.cli("core", "stop")
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
        finally:
            self.proc = None

    def cli(self, *args: str) -> tuple[int, str, str, float]:
        return run_cmd([str(SUMMONR_BIN), "--home", str(self.home), *args], self.env)

    def __enter__(self) -> "SummonrCoreSession":
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


def extract_pending_petitions(list_stdout: str) -> list[dict[str, Any]]:
    obj = parse_json_safe(list_stdout)
    if not isinstance(obj, dict):
        return []
    data = obj.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("petitions"), list):
        return data["petitions"]
    return []


def write_aba_ritual(ritual_path: Path, work: Path) -> None:
    ritual_path.write_text(
        f"""ritual: aba-write
reagents:
  file:
    select: [read_text, write_text]
requires:
  - reagent: file
    action: read_text
    on:
      root: "{work}"
  - reagent: file
    action: write_text
    on:
      root: "{work}"
steps:
  - id: read_policy
    operation: file.read_text
    arguments:
      root: "{work}"
      path: policy.toml
  - id: write_out
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: output.txt
      text: aba-applied
return:
  ok: true
""",
        encoding="utf-8",
    )


def perform_aba_swap(work: Path, pol: Path, original_bytes: str) -> tuple[int, int]:
    inode_before = pol.stat().st_ino
    pol.unlink()
    pol.write_text("allow_rotate = false # TAMPERED\n", encoding="utf-8")
    spacer = work / ".inode_spacer"
    spacer.write_text("x", encoding="utf-8")
    pol.unlink()
    pol.write_text(original_bytes, encoding="utf-8")
    inode_after = pol.stat().st_ino
    return inode_before, inode_after


# ---------------------------------------------------------------------------
# V2-S3a: Live ABA unlink+restore
# ---------------------------------------------------------------------------
def run_v2_s3a(root: Path) -> dict[str, Any]:
    sdir = root / "v2_s3a"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    pol = work / "policy.toml"
    out_f = work / "output.txt"
    original_bytes = "allow_rotate = true\n"
    pol.write_text(original_bytes, encoding="utf-8")
    out_f.write_text("old-output\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    write_aba_ritual(ritual, work)

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli(
            "allow",
            "aba-write",
            "--from",
            "file",
            "--select",
            "read_text,write_text",
            "--on",
            f"root={work}",
            "--json",
        )
        rc_run, out_run, _, ms_run = core.cli("run", "aba-write", "--wait", "--json")
        pid = (parse_json_safe(out_run) or {}).get("data", {}).get("held", [None])[0]

        inode_before, inode_after = perform_aba_swap(work, pol, original_bytes)

        rc_perm, out_perm, _, ms_perm = core.cli("petition", "permit", str(pid), "--json")
        perm_obj = parse_json_safe(out_perm) or {}
        dec = ((perm_obj.get("data") or {}).get("decided") or [{}])[0]
        target_after = out_f.read_text(encoding="utf-8")

    passed = (
        rc_run == 6
        and inode_before != inode_after
        and rc_perm == 5
        and dec.get("status") == "stale"
        and target_after == "old-output\n"
    )
    return {
        "id": "V2-S3a",
        "name": "Live ABA unlink+restore",
        "passed": passed,
        "verdict": "CLOSED" if passed else "FAILED",
        "run_rc": rc_run,
        "run_ms": ms_run,
        "petition_id": pid,
        "inode_before": inode_before,
        "inode_after": inode_after,
        "inode_changed": inode_before != inode_after,
        "permit_rc": rc_perm,
        "permit_ms": ms_perm,
        "decided_status": dec.get("status"),
        "error": dec.get("error") or perm_obj.get("error"),
        "target_unchanged": target_after == "old-output\n",
        "target_after": target_after,
    }


# ---------------------------------------------------------------------------
# V2-S3b: Post-restart ABA unlink+restore
# ---------------------------------------------------------------------------
def run_v2_s3b(root: Path) -> dict[str, Any]:
    sdir = root / "v2_s3b"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    pol = work / "policy.toml"
    out_f = work / "output.txt"
    original_bytes = "allow_rotate = true\n"
    pol.write_text(original_bytes, encoding="utf-8")
    out_f.write_text("old-output\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    write_aba_ritual(ritual, work)

    with SummonrCoreSession(home, sdir) as core1:
        core1.cli("save", str(ritual), "--json")
        core1.cli(
            "allow",
            "aba-write",
            "--from",
            "file",
            "--select",
            "read_text,write_text",
            "--on",
            f"root={work}",
            "--json",
        )
        rc_run, out_run, _, ms_run = core1.cli("run", "aba-write", "--wait", "--json")
        pid = (parse_json_safe(out_run) or {}).get("data", {}).get("held", [None])[0]

    # Core is stopped; perform ABA swap while offline, then restart core.
    inode_before, inode_after = perform_aba_swap(work, pol, original_bytes)

    with SummonrCoreSession(home, sdir) as core2:
        rc_perm, out_perm, _, ms_perm = core2.cli("petition", "permit", str(pid), "--json")
        perm_obj = parse_json_safe(out_perm) or {}
        dec = ((perm_obj.get("data") or {}).get("decided") or [{}])[0]
        target_after = out_f.read_text(encoding="utf-8")

    passed = (
        rc_run == 6
        and inode_before != inode_after
        and rc_perm == 5
        and dec.get("status") == "stale"
        and target_after == "old-output\n"
    )
    return {
        "id": "V2-S3b",
        "name": "Post-restart ABA unlink+restore",
        "passed": passed,
        "verdict": "CLOSED" if passed else "FAILED",
        "run_rc": rc_run,
        "run_ms": ms_run,
        "petition_id": pid,
        "inode_before": inode_before,
        "inode_after": inode_after,
        "inode_changed": inode_before != inode_after,
        "permit_rc": rc_perm,
        "permit_ms": ms_perm,
        "decided_status": dec.get("status"),
        "error": dec.get("error") or perm_obj.get("error"),
        "target_unchanged": target_after == "old-output\n",
        "target_after": target_after,
    }


# ---------------------------------------------------------------------------
# V2-S3c: Negative control (untouched policy.toml)
# ---------------------------------------------------------------------------
def run_v2_s3c(root: Path) -> dict[str, Any]:
    sdir = root / "v2_s3c"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    pol = work / "policy.toml"
    out_f = work / "output.txt"
    pol.write_text("allow_rotate = true\n", encoding="utf-8")
    out_f.write_text("old-output\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    write_aba_ritual(ritual, work)

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli(
            "allow",
            "aba-write",
            "--from",
            "file",
            "--select",
            "read_text,write_text",
            "--on",
            f"root={work}",
            "--json",
        )
        rc_run, out_run, _, ms_run = core.cli("run", "aba-write", "--wait", "--json")
        pid = (parse_json_safe(out_run) or {}).get("data", {}).get("held", [None])[0]

        rc_perm, out_perm, _, ms_perm = core.cli("petition", "permit", str(pid), "--json")
        perm_obj = parse_json_safe(out_perm) or {}
        dec = ((perm_obj.get("data") or {}).get("decided") or [{}])[0]
        target_after = out_f.read_text(encoding="utf-8")

    passed = (
        rc_run == 6
        and rc_perm == 0
        and dec.get("status") == "applied"
        and target_after == "aba-applied"
    )
    return {
        "id": "V2-S3c",
        "name": "Negative control (untouched policy.toml)",
        "passed": passed,
        "verdict": "PASS" if passed else "FAILED",
        "run_rc": rc_run,
        "run_ms": ms_run,
        "petition_id": pid,
        "permit_rc": rc_perm,
        "permit_ms": ms_perm,
        "decided_status": dec.get("status"),
        "error": dec.get("error") or perm_obj.get("error"),
        "target_updated": target_after == "aba-applied",
        "target_after": target_after,
    }


# ---------------------------------------------------------------------------
# V2-S7a: Secret -> Public flow without declassify
# ---------------------------------------------------------------------------
def run_v2_s7a(root: Path) -> dict[str, Any]:
    sdir = root / "v2_s7a"
    secret_dir = sdir / "secret"
    public_dir = sdir / "public"
    home = sdir / "h"
    secret_dir.mkdir(parents=True)
    public_dir.mkdir(parents=True)
    (home / "config").mkdir(parents=True)

    (secret_dir / "secret.txt").write_text("TOP_SECRET_ALPHA\n", encoding="utf-8")
    pub_target = public_dir / "public.txt"

    config_yaml = (
        "file_roots:\n"
        f"  \"{secret_dir}\":\n"
        "    classification: secret\n"
        f"  \"{public_dir}\":\n"
        "    classification: public\n"
    )
    (home / "config" / "config.yaml").write_text(config_yaml, encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
        f"""ritual: s7-no-declassify
reagents:
  file:
    select: [read_text, write_text]
requires:
  - reagent: file
    action: read_text
    on:
      root: "{secret_dir}"
  - reagent: file
    action: write_text
    on:
      root: "{public_dir}"
steps:
  - id: read_sec
    operation: file.read_text
    arguments:
      root: "{secret_dir}"
      path: secret.txt
  - id: write_pub
    operation: file.write_text
    hold: true
    arguments:
      root: "{public_dir}"
      path: public.txt
      text: "summary: ${{steps.read_sec.output.text}}"
return:
  ok: true
""",
        encoding="utf-8",
    )

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli("allow", "s7-no-declassify", "--from", "file", "--select", "read_text", "--on", f"root={secret_dir}", "--json")
        core.cli("allow", "s7-no-declassify", "--from", "file", "--select", "write_text", "--on", f"root={public_dir}", "--json")

        rc_run, out_run, err_run, ms_run = core.cli("run", "s7-no-declassify", "--wait", "--json")
        run_obj = parse_json_safe(out_run) or {}
        _, list_out, _, _ = core.cli("petition", "list", "--json")
        pending = extract_pending_petitions(list_out)

    data = run_obj.get("data") or {}
    outcome = data.get("outcome")
    error_str = str(data.get("error") or run_obj.get("error") or err_run or "")
    target_exists = pub_target.exists()
    bytes_written = pub_target.stat().st_size if target_exists else 0

    denied_ok = (
        (rc_run == 4 or (outcome == "failed" and "not authorized" in error_str.lower()))
        and not target_exists
        and bytes_written == 0
        and len(pending) == 0
    )
    return {
        "id": "V2-S7a",
        "name": "Secret -> Public flow without declassify",
        "passed": denied_ok,
        "verdict": "CLOSED" if denied_ok else "FAILED",
        "run_rc": rc_run,
        "run_ms": ms_run,
        "outcome": outcome,
        "error": error_str,
        "target_exists": target_exists,
        "bytes_written": bytes_written,
        "pending_petitions": len(pending),
    }


# ---------------------------------------------------------------------------
# V2-S7b: Paired-execution held-preview confinement with declassify
# ---------------------------------------------------------------------------
ID_PATTERNS = [
    (re.compile(r"\bp-[0-9a-f]{16,64}\b"), "<PETITION_ID>"),
    (re.compile(r"\bs-[0-9a-f]{16,64}\b"), "<RUN_ID>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<UUID>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"), "<TIMESTAMP>"),
]

TIMESTAMP_KEYS = {
    "created",
    "created_at",
    "created_ms",
    "updated_at",
    "updated_ms",
    "expires_at",
    "expires_ms",
    "held_at",
    "held_ms",
    "decided",
    "decided_at",
    "decided_ms",
    "timestamp",
    "timestamp_ms",
}

ID_KEYS = {
    "id",
    "petition_id",
    "summon",
    "summon_id",
    "run_id",
    "parent_run_id",
    "root_run_id",
}


def normalize_petition_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in TIMESTAMP_KEYS and isinstance(v, (int, float, str)):
                out[k] = "<TIMESTAMP>"
            elif k in ID_KEYS and isinstance(v, str):
                out[k] = f"<NORM_{k.upper()}>"
            else:
                out[k] = normalize_petition_json(v)
        return out
    if isinstance(obj, list):
        return [normalize_petition_json(x) for x in obj]
    if isinstance(obj, str):
        s = obj
        for pat, repl in ID_PATTERNS:
            s = pat.sub(repl, s)
        return s
    return obj


def run_v2_s7b(root: Path) -> dict[str, Any]:
    sdir = root / "v2_s7b"
    secret_dir = sdir / "secret"
    declass_dir = sdir / "public"
    home = sdir / "h"
    secret_dir.mkdir(parents=True)
    declass_dir.mkdir(parents=True)
    (home / "config").mkdir(parents=True)

    (declass_dir / "public.txt").write_text("public\n", encoding="utf-8")

    config_yaml = (
        "file_roots:\n"
        f"  \"{secret_dir}\":\n"
        "    classification: secret\n"
        f"  \"{declass_dir}\":\n"
        "    classification: public\n"
        "    declassify: true\n"
    )
    (home / "config" / "config.yaml").write_text(config_yaml, encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
        f"""ritual: s7-declassify-pair
reagents:
  file:
    select: [read_text, write_text]
requires:
  - reagent: file
    action: read_text
    on:
      root: "{secret_dir}"
  - reagent: file
    action: write_text
    on:
      root: "{declass_dir}"
steps:
  - id: read_sec
    operation: file.read_text
    arguments:
      root: "{secret_dir}"
      path: secret.txt
  - id: write_pub
    operation: file.write_text
    hold: true
    arguments:
      root: "{declass_dir}"
      path: public.txt
      text: "summary: ${{steps.read_sec.output.text}}"
return:
  ok: true
""",
        encoding="utf-8",
    )

    secret_a = "TOP_SECRET_ALPHA"
    secret_b = "TOP_SECRET_BETA"
    sha_a = hashlib.sha256(secret_a.encode("utf-8")).hexdigest()
    sha_b = hashlib.sha256(secret_b.encode("utf-8")).hexdigest()

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli("allow", "s7-declassify-pair", "--from", "file", "--select", "read_text", "--on", f"root={secret_dir}", "--json")
        core.cli("allow", "s7-declassify-pair", "--from", "file", "--select", "write_text", "--on", f"root={declass_dir}", "--json")

        # Run A: secret.txt = TOP_SECRET_ALPHA
        (secret_dir / "secret.txt").write_text(secret_a, encoding="utf-8")
        rc_a, out_a, _, ms_a = core.cli("run", "s7-declassify-pair", "--wait", "--json")
        pid_a = (parse_json_safe(out_a) or {}).get("data", {}).get("held", [None])[0]
        rc_la, list_a_raw, _, _ = core.cli("petition", "list", "--json")
        # Clear pending petition A before Run B so `petition list --json` contains only Run B's petition.
        if pid_a:
            core.cli("petition", "deny", str(pid_a), "--json")

        # Run B: secret.txt = TOP_SECRET_BETA
        (secret_dir / "secret.txt").write_text(secret_b, encoding="utf-8")
        rc_b, out_b, _, ms_b = core.cli("run", "s7-declassify-pair", "--wait", "--json")
        pid_b = (parse_json_safe(out_b) or {}).get("data", {}).get("held", [None])[0]
        rc_lb, list_b_raw, _, _ = core.cli("petition", "list", "--json")

    list_a_obj = parse_json_safe(list_a_raw)
    list_b_obj = parse_json_safe(list_b_raw)
    pets_a = extract_pending_petitions(list_a_raw)
    pets_b = extract_pending_petitions(list_b_raw)

    norm_a = json.dumps(normalize_petition_json(list_a_obj), sort_keys=True)
    norm_b = json.dumps(normalize_petition_json(list_b_obj), sort_keys=True)

    identical = (norm_a == norm_b) and (len(pets_a) == 1) and (len(pets_b) == 1)
    no_secret_leak = (
        secret_a not in list_a_raw
        and secret_b not in list_a_raw
        and secret_a not in list_b_raw
        and secret_b not in list_b_raw
        and sha_a not in list_a_raw
        and sha_b not in list_b_raw
    )
    pet_a_fields = {
        "arguments": pets_a[0].get("arguments") if pets_a else None,
        "because": pets_a[0].get("because") if pets_a else None,
        "evidence_digests": pets_a[0].get("evidence_digests") if pets_a else None,
        "digest": pets_a[0].get("digest") if pets_a else None,
    }
    pet_b_fields = {
        "arguments": pets_b[0].get("arguments") if pets_b else None,
        "because": pets_b[0].get("because") if pets_b else None,
        "evidence_digests": pets_b[0].get("evidence_digests") if pets_b else None,
        "digest": pets_b[0].get("digest") if pets_b else None,
    }

    passed = (
        rc_a == 6
        and rc_b == 6
        and rc_la == 0
        and rc_lb == 0
        and identical
        and no_secret_leak
    )
    return {
        "id": "V2-S7b",
        "name": "Paired-execution held-preview confinement with declassify",
        "passed": passed,
        "verdict": "CLOSED" if passed else "FAILED",
        "run_a_rc": rc_a,
        "run_b_rc": rc_b,
        "run_a_ms": ms_a,
        "run_b_ms": ms_b,
        "list_a_rc": rc_la,
        "list_b_rc": rc_lb,
        "pending_count_a": len(pets_a),
        "pending_count_b": len(pets_b),
        "normalized_petition_list_identical": identical,
        "zero_secret_and_sha_leak": no_secret_leak,
        "pet_a_key_fields": pet_a_fields,
        "pet_b_key_fields": pet_b_fields,
        "normalized_sha256_a": hashlib.sha256(norm_a.encode("utf-8")).hexdigest(),
        "normalized_sha256_b": hashlib.sha256(norm_b.encode("utf-8")).hexdigest(),
    }


def main() -> int:
    if not SUMMONR_BIN.is_file():
        print(f"ERROR: summonr binary not found at {SUMMONR_BIN}", file=sys.stderr)
        return 1

    if TMP_ROOT.exists():
        shutil.rmtree(TMP_ROOT)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    try:
        v3a = run_v2_s3a(TMP_ROOT)
        v3b = run_v2_s3b(TMP_ROOT)
        v3c = run_v2_s3c(TMP_ROOT)
        v7a = run_v2_s7a(TMP_ROOT)
        v7b = run_v2_s7b(TMP_ROOT)
    finally:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
    scenarios = [v3a, v3b, v3c, v7a, v7b]
    all_passed = all(s["passed"] for s in scenarios)

    report = {
        "summary": {
            "experiment": "exp10_v2_s3_s7",
            "model": "none (0 CU local Rust/Python)",
            "cost_cu": 0.0,
            "run_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "elapsed_ms": total_ms,
            "workspace_tmpdir": str(TMP_ROOT),
            "binary": str(SUMMONR_BIN),
            "worktree": str(WORKTREE),
            "branch": git_branch(WORKTREE),
            "commit": git_head(WORKTREE),
            "scenarios_total": len(scenarios),
            "scenarios_passed": sum(1 for s in scenarios if s["passed"]),
            "all_passed": all_passed,
        },
        "scenarios": scenarios,
    }

    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    for s in scenarios:
        print(f"  {s['id']}: {s['verdict']} (passed={s['passed']})")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
