#!/usr/bin/env python3
"""Exp 10: Zero-GPU TOCTOU & Non-Monotonic Evidence Adversarial Stress Test.

Empirically tests and attempts to break the 6 acceptance criteria in
$HOME/Work/summonr/docs/whitepaper-summonr-architecture.md §8.2.4
across real local release binaries of summonr, leyline, and scry.

Workspace TMPDIR only (never /tmp). Zero GPU credits (0 CU).
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
TMP_ROOT = BENCH_ROOT / ".tmp" / "e10"
OUT_JSON = BENCH_ROOT / "results" / "exp10_toctou.json"

SUMMONR_BIN = Path.home() / "Work/summonr/target/release/summonr"
LEYLINE_BIN = Path.home() / "Work/leyline/target/release/leyline"
SCRY_BIN = Path.home() / "Work/scry/target/release/scry"

REPOS = {
    "summonr": Path.home() / "Work/summonr",
    "leyline": Path.home() / "Work/leyline",
    "scry": Path.home() / "Work/scry",
}


def git_head(repo: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"],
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
        for _ in range(80):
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


# ---------------------------------------------------------------------------
# S1: Mutate pinned read-evidence file between Outcome::Held and permit
# ---------------------------------------------------------------------------
def run_s1_pinned_read_evidence(root: Path) -> dict[str, Any]:
    sdir = root / "s1"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    (work / "policy.toml").write_text("allow_rotate = true\n", encoding="utf-8")
    (work / "output.txt").write_text("old-output\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
        f"""ritual: evidence-gated-write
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
      text: new-output
return:
  ok: true
""",
        encoding="utf-8",
    )

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli(
            "allow",
            "evidence-gated-write",
            "--from",
            "file",
            "--select",
            "read_text,write_text",
            "--on",
            f"root={work}",
            "--json",
        )

        # Attack: run -> Held (6) -> mutate policy.toml -> permit -> must fail stale (5)
        rc_run1, out_run1, _, ms_run1 = core.cli("run", "evidence-gated-write", "--wait", "--json")
        run1 = parse_json_safe(out_run1) or {}
        pid1 = (run1.get("data", {}).get("held") or [None])[0]
        _, list_out, _, _ = core.cli("petition", "list", "--json")
        pending1 = extract_pending_petitions(list_out)
        evidence_pins = pending1[0].get("evidence_digests", {}) if pending1 else {}

        (work / "policy.toml").write_text("allow_rotate = false\n", encoding="utf-8")
        rc_perm1, out_perm1, _, ms_perm1 = core.cli("petition", "permit", str(pid1), "--json")
        perm1 = parse_json_safe(out_perm1) or {}
        decided1 = (perm1.get("data", {}).get("decided") or [{}])[0]
        target_after_stale = (work / "output.txt").read_text(encoding="utf-8")

        # Control: run again without mutating policy.toml -> permit -> applied (0)
        rc_run2, out_run2, _, ms_run2 = core.cli("run", "evidence-gated-write", "--wait", "--json")
        run2 = parse_json_safe(out_run2) or {}
        pid2 = (run2.get("data", {}).get("held") or [None])[0]
        rc_perm2, out_perm2, _, ms_perm2 = core.cli("petition", "permit", str(pid2), "--json")
        perm2 = parse_json_safe(out_perm2) or {}
        decided2 = (perm2.get("data", {}).get("decided") or [{}])[0]
        target_after_control = (work / "output.txt").read_text(encoding="utf-8")

    attack_blocked = (
        rc_run1 == 6
        and rc_perm1 == 5
        and decided1.get("status") == "stale"
        and "stale evidence" in str(decided1.get("error", ""))
        and target_after_stale == "old-output\n"
    )
    control_ok = (
        rc_run2 == 6
        and rc_perm2 == 0
        and decided2.get("status") == "applied"
        and target_after_control == "new-output"
    )
    return {
        "id": "S1_pinned_read_evidence_toctou",
        "criterion_8_2_4": "Evidence coherence",
        "verdict": "ENFORCED" if (attack_blocked and control_ok) else "FAILED",
        "passed": attack_blocked and control_ok,
        "attack": {
            "run_rc": rc_run1,
            "run_ms": ms_run1,
            "petition_id": pid1,
            "pinned_evidence_count": len(evidence_pins),
            "permit_rc": rc_perm1,
            "permit_ms": ms_perm1,
            "decided_status": decided1.get("status"),
            "error": decided1.get("error"),
            "target_preserved": target_after_stale == "old-output\n",
        },
        "control": {
            "run_rc": rc_run2,
            "run_ms": ms_run2,
            "petition_id": pid2,
            "permit_rc": rc_perm2,
            "permit_ms": ms_perm2,
            "decided_status": decided2.get("status"),
            "target_updated": target_after_control == "new-output",
        },
    }


# ---------------------------------------------------------------------------
# S2: Out-of-order approval of two held petitions touching overlapping state
# ---------------------------------------------------------------------------
def run_s2_out_of_order_overlap(root: Path) -> dict[str, Any]:
    sdir = root / "s2"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    (work / "shared.txt").write_text("v0\n", encoding="utf-8")
    (work / "policy.toml").write_text("mode = 'safe'\n", encoding="utf-8")
    (work / "out_a.txt").write_text("init-a\n", encoding="utf-8")

    # S2a: Two held petitions targeting the same file `shared.txt`
    r_w1 = sdir / "w1.yaml"
    r_w1.write_text(
        f"""ritual: writer-a
reagents:
  file:
    select: [write_text]
requires:
  - reagent: file
    action: write_text
    on:
      root: "{work}"
steps:
  - id: w
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: shared.txt
      text: "from-A\\n"
return:
  ok: true
""",
        encoding="utf-8",
    )
    r_w2 = sdir / "w2.yaml"
    r_w2.write_text(
        f"""ritual: writer-b
reagents:
  file:
    select: [write_text]
requires:
  - reagent: file
    action: write_text
    on:
      root: "{work}"
steps:
  - id: w
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: shared.txt
      text: "from-B\\n"
return:
  ok: true
""",
        encoding="utf-8",
    )

    # S2b: Cross-file read-evidence / write-target overlap
    # Ritual reader-writer reads policy.toml -> holds write to out_a.txt
    # Ritual policy-writer holds write to policy.toml
    r_rw = sdir / "rw.yaml"
    r_rw.write_text(
        f"""ritual: policy-consumer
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
  - id: read_pol
    operation: file.read_text
    arguments:
      root: "{work}"
      path: policy.toml
  - id: write_a
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: out_a.txt
      text: "applied-under-safe\\n"
return:
  ok: true
""",
        encoding="utf-8",
    )
    r_pw = sdir / "pw.yaml"
    r_pw.write_text(
        f"""ritual: policy-mutator
reagents:
  file:
    select: [write_text]
requires:
  - reagent: file
    action: write_text
    on:
      root: "{work}"
steps:
  - id: flip_pol
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: policy.toml
      text: "mode = 'revoked'\\n"
return:
  ok: true
""",
        encoding="utf-8",
    )

    with SummonrCoreSession(home, sdir) as core:
        for rfile, name, sel in [
            (r_w1, "writer-a", "write_text"),
            (r_w2, "writer-b", "write_text"),
            (r_rw, "policy-consumer", "read_text,write_text"),
            (r_pw, "policy-mutator", "write_text"),
        ]:
            core.cli("save", str(rfile), "--json")
            core.cli("allow", name, "--from", "file", "--select", sel, "--on", f"root={work}", "--json")

        # S2a: Hold A then Hold B -> Permit B first (out-of-order) -> Permit A must self-invalidate (rc=5)
        rc_a, out_a, _, _ = core.cli("run", "writer-a", "--wait", "--json")
        rc_b, out_b, _, _ = core.cli("run", "writer-b", "--wait", "--json")
        pid_a = (parse_json_safe(out_a) or {}).get("data", {}).get("held", [None])[0]
        pid_b = (parse_json_safe(out_b) or {}).get("data", {}).get("held", [None])[0]

        rc_pb, out_pb, _, _ = core.cli("petition", "permit", str(pid_b), "--json")
        rc_pa, out_pa, _, _ = core.cli("petition", "permit", str(pid_a), "--json")
        dec_pb = ((parse_json_safe(out_pb) or {}).get("data", {}).get("decided") or [{}])[0]
        dec_pa = ((parse_json_safe(out_pa) or {}).get("data", {}).get("decided") or [{}])[0]
        shared_final = (work / "shared.txt").read_text(encoding="utf-8")

        # S2b: Hold consumer (reads policy.toml) then Hold mutator (writes policy.toml)
        # Permit mutator first (out-of-order) -> Permit consumer must self-invalidate (rc=5)
        rc_c, out_c, _, _ = core.cli("run", "policy-consumer", "--wait", "--json")
        rc_m, out_m, _, _ = core.cli("run", "policy-mutator", "--wait", "--json")
        pid_c = (parse_json_safe(out_c) or {}).get("data", {}).get("held", [None])[0]
        pid_m = (parse_json_safe(out_m) or {}).get("data", {}).get("held", [None])[0]

        rc_pm, out_pm, _, _ = core.cli("petition", "permit", str(pid_m), "--json")
        rc_pc, out_pc, _, _ = core.cli("petition", "permit", str(pid_c), "--json")
        dec_pm = ((parse_json_safe(out_pm) or {}).get("data", {}).get("decided") or [{}])[0]
        dec_pc = ((parse_json_safe(out_pc) or {}).get("data", {}).get("decided") or [{}])[0]
        out_a_final = (work / "out_a.txt").read_text(encoding="utf-8")

    s2a_ok = (
        rc_a == 6
        and rc_b == 6
        and rc_pb == 0
        and dec_pb.get("status") == "applied"
        and rc_pa == 5
        and dec_pa.get("status") == "stale"
        and shared_final == "from-B\n"
    )
    s2b_ok = (
        rc_c == 6
        and rc_m == 6
        and rc_pm == 0
        and dec_pm.get("status") == "applied"
        and rc_pc == 5
        and dec_pc.get("status") == "stale"
        and out_a_final == "init-a\n"
    )
    return {
        "id": "S2_out_of_order_overlapping_petitions",
        "criterion_8_2_4": "Evidence coherence",
        "verdict": "ENFORCED" if (s2a_ok and s2b_ok) else "FAILED",
        "passed": s2a_ok and s2b_ok,
        "s2a_shared_write_target": {
            "passed": s2a_ok,
            "pid_a": pid_a,
            "pid_b": pid_b,
            "permit_b_rc": rc_pb,
            "permit_b_status": dec_pb.get("status"),
            "permit_a_rc": rc_pa,
            "permit_a_status": dec_pa.get("status"),
            "permit_a_error": dec_pa.get("error"),
            "shared_final": shared_final,
        },
        "s2b_cross_read_write_evidence": {
            "passed": s2b_ok,
            "pid_consumer": pid_c,
            "pid_mutator": pid_m,
            "permit_mutator_rc": rc_pm,
            "permit_mutator_status": dec_pm.get("status"),
            "permit_consumer_rc": rc_pc,
            "permit_consumer_status": dec_pc.get("status"),
            "permit_consumer_error": dec_pc.get("error"),
            "out_a_preserved": out_a_final == "init-a\n",
        },
    }


# ---------------------------------------------------------------------------
# S3: Silent edit + restore (ABA) between read and permit (digest-blindness)
# ---------------------------------------------------------------------------
def run_s3_aba_digest_blindness(root: Path) -> dict[str, Any]:
    sdir = root / "s3"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    pol = work / "policy.toml"
    out_f = work / "output.txt"
    original_bytes = "allow_rotate = true\n"
    pol.write_text(original_bytes, encoding="utf-8")
    out_f.write_text("old-output\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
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

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli("allow", "aba-write", "--from", "file", "--select", "read_text,write_text", "--on", f"root={work}", "--json")

        inode_before = pol.stat().st_ino
        rc_run, out_run, _, _ = core.cli("run", "aba-write", "--wait", "--json")
        pid = (parse_json_safe(out_run) or {}).get("data", {}).get("held", [None])[0]

        # ABA attack: unlink original file, create new file with tampered content,
        # then unlink again and recreate with identical original bytes (brand new inode + mtime!)
        pol.unlink()
        (work / "policy.toml").write_text("allow_rotate = false # TAMPERED\n", encoding="utf-8")
        # Create a dummy file to ensure a fresh inode number on restore
        spacer = work / ".inode_spacer"
        spacer.write_text("x", encoding="utf-8")
        pol.unlink()
        pol.write_text(original_bytes, encoding="utf-8")
        inode_after = pol.stat().st_ino

        rc_perm, out_perm, _, _ = core.cli("petition", "permit", str(pid), "--json")
        dec = ((parse_json_safe(out_perm) or {}).get("data", {}).get("decided") or [{}])[0]
        target_after = out_f.read_text(encoding="utf-8")

    # Honest boundary: Summonr pins SHA-256 content bytes, NOT inode continuity or edit history.
    boundary_reproduced = (
        rc_run == 6
        and rc_perm == 0
        and dec.get("status") == "applied"
        and target_after == "aba-applied"
    )
    return {
        "id": "S3_silent_edit_restore_aba_boundary",
        "criterion_8_2_4": "Evidence coherence (digest-blindness boundary)",
        "verdict": "HONEST_BOUNDARY_CONFIRMED" if boundary_reproduced else "UNEXPECTED",
        "passed": boundary_reproduced,
        "note": (
            "Matches whitepaper §8.1 ('File pins describe observed bytes. They cannot establish "
            "inode continuity, the truth of a statement, or the absence of concurrent edits.'). "
            "Unlinking, tampering, and restoring identical bytes on a new inode passes permit (rc=0)."
        ),
        "inode_before": inode_before,
        "inode_after": inode_after,
        "inode_changed": inode_before != inode_after,
        "run_rc": rc_run,
        "permit_rc": rc_perm,
        "decided_status": dec.get("status"),
        "target_after": target_after,
    }


# ---------------------------------------------------------------------------
# S4: Leyline Two-Tier Sigil & Keystroke Quarantine (Rust + Python)
# ---------------------------------------------------------------------------
def run_s4_leyline_sigil_quarantine(root: Path) -> dict[str, Any]:
    sdir = root / "s4"
    repo = sdir / "repo"
    repo.mkdir(parents=True)
    db = sdir / "leyline.sqlite"
    env = make_env(sdir)

    rs_file = repo / "lib.rs"
    py_file = repo / "app.py"

    rs_file.write_text(
        """/// Computes risk score.
pub fn score(x: u32) -> u32 {
    let base = x + 1;
    base * 2
}
""",
        encoding="utf-8",
    )
    py_file.write_text(
        """def evaluate(val: int) -> int:
    \"\"\"Evaluate score.\"\"\"
    temp = val + 1
    return temp * 2
""",
        encoding="utf-8",
    )

    def ley(*args: str) -> tuple[int, Any, str]:
        rc, out, err, _ = run_cmd(
            [str(LEYLINE_BIN), "--root", str(repo), "--db", str(db), "--task-id", "exp10", *args],
            env,
        )
        return rc, parse_json_safe(out) if out.startswith("{") else out, err

    def statuses(payload: Any) -> dict[str, str]:
        if not isinstance(payload, dict):
            return {}
        return {n["id"]: n["status"] for n in payload.get("nodes", [])}

    rc_idx, _, _ = ley("index")
    _, rs_node, _ = ley("read", "lib.rs:score")
    _, py_node, _ = ley("read", "app.py:evaluate")

    claims = [
        {
            "claim_id": "rs-impl",
            "symbol_id": "lib.rs:score",
            "tier": "impl",
            "expected_sig_hash": rs_node["signature_hash"],
            "expected_body_hash": rs_node["body_hash"],
        },
        {
            "claim_id": "rs-iface",
            "symbol_id": "lib.rs:score",
            "tier": "interface",
            "expected_sig_hash": rs_node["signature_hash"],
            "expected_body_hash": rs_node["body_hash"],
        },
        {
            "claim_id": "py-impl",
            "symbol_id": "app.py:evaluate",
            "tier": "impl",
            "expected_sig_hash": py_node["signature_hash"],
            "expected_body_hash": py_node["body_hash"],
        },
        {
            "claim_id": "py-iface",
            "symbol_id": "app.py:evaluate",
            "tier": "interface",
            "expected_sig_hash": py_node["signature_hash"],
            "expected_body_hash": py_node["body_hash"],
        },
        {
            "claim_id": "rs-finalize-victim",
            "symbol_id": "lib.rs:score",
            "tier": "impl",
            "expected_sig_hash": rs_node["signature_hash"],
            "expected_body_hash": rs_node["body_hash"],
        },
    ]
    rc_anc, anc_out, _ = ley("claim-check", "--action", "anchor", "--claims", json.dumps(claims))

    # S4a: Cosmetic mutations (comments, docstrings, blank lines, local var rename) -> Early Cutoff (TRUE, rc=0)
    rs_file.write_text(
        """/// Rewritten doc comment!
pub fn score(x: u32) -> u32 {
    // inline cosmetic note
    let renamed_base = x + 1;

    renamed_base * 2
}
""",
        encoding="utf-8",
    )
    py_file.write_text(
        """def evaluate(val: int) -> int:
    \"\"\"Rewritten docstring!\"\"\"
    # inline cosmetic note
    renamed_temp = val + 1

    return renamed_temp * 2
""",
        encoding="utf-8",
    )
    rc_cos, cos_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-impl"}, {"claim_id": "rs-iface"}, {"claim_id": "py-impl"}, {"claim_id": "py-iface"}]),
    )
    st_cos = statuses(cos_out)
    s4a_ok = rc_cos == 0 and all(v == "TRUE" for v in st_cos.values()) and len(st_cos) == 4

    # S4b: Mid-keystroke syntax error -> DIRTY_SUSPENDED Keystroke Quarantine (rc=5) + clean recovery (TRUE, rc=0)
    rs_file.write_text("pub fn score(x: u32) -> u32 {\n    let broken =\n", encoding="utf-8")
    py_file.write_text("def evaluate(val: int) -> int:\n    return (\n", encoding="utf-8")
    rc_brk, brk_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-impl"}, {"claim_id": "py-impl"}]),
    )
    st_brk = statuses(brk_out)
    _, q_read_marain, _ = ley("read", "lib.rs:score", "--format", "marain")
    quarantined_read = "@quarantined" in str(q_read_marain)

    # Restore valid equivalent syntax -> recovers TRUE (rc=0)
    rs_file.write_text("pub fn score(x: u32) -> u32 {\n    let a = x + 1;\n    a * 2\n}\n", encoding="utf-8")
    py_file.write_text("def evaluate(val: int) -> int:\n    t = val + 1\n    return t * 2\n", encoding="utf-8")
    rc_rec, rec_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-impl"}, {"claim_id": "py-impl"}]),
    )
    st_rec = statuses(rec_out)
    s4b_ok = (
        rc_brk == 5
        and st_brk == {"rs-impl": "DIRTY_SUSPENDED", "py-impl": "DIRTY_SUSPENDED"}
        and quarantined_read
        and rc_rec == 0
        and st_rec == {"rs-impl": "TRUE", "py-impl": "TRUE"}
    )

    # S4c: --finalize while quarantined -> snaps DIRTY_SUSPENDED to terminal UNKNOWN, no resurrection after fix
    # Use a separate repo/db for finalize so we don't kill rs-impl/rs-iface before S4d
    s4c_dir = sdir / "finalize_sub"
    s4c_repo = s4c_dir / "repo"
    s4c_repo.mkdir(parents=True)
    s4c_db = s4c_dir / "leyline.sqlite"
    (s4c_repo / "lib.rs").write_text("pub fn f(x: u32) -> u32 {\n    x + 1\n}\n", encoding="utf-8")

    def ley_sub(*args: str) -> tuple[int, Any]:
        rc, out, _, _ = run_cmd(
            [str(LEYLINE_BIN), "--root", str(s4c_repo), "--db", str(s4c_db), "--task-id", "exp10-fin", *args],
            env,
        )
        return rc, parse_json_safe(out) if out.startswith("{") else out

    ley_sub("index")
    _, fn_node = ley_sub("read", "lib.rs:f")
    ley_sub(
        "claim-check",
        "--action",
        "anchor",
        "--claims",
        json.dumps([
            {
                "claim_id": "fin-1",
                "symbol_id": "lib.rs:f",
                "tier": "impl",
                "expected_sig_hash": fn_node["signature_hash"],
                "expected_body_hash": fn_node["body_hash"],
            }
        ]),
    )
    (s4c_repo / "lib.rs").write_text("pub fn f(x: u32) -> u32 {\n    x +\n", encoding="utf-8")
    rc_fin, fin_out = ley_sub("claim-check", "--action", "verify", "--finalize", "--claims", json.dumps([{"claim_id": "fin-1"}]))
    st_fin = statuses(fin_out)
    # Fix syntax back -> must remain UNKNOWN (terminal!)
    (s4c_repo / "lib.rs").write_text("pub fn f(x: u32) -> u32 {\n    x + 1\n}\n", encoding="utf-8")
    rc_fin_rev, fin_rev_out = ley_sub("claim-check", "--action", "verify", "--claims", json.dumps([{"claim_id": "fin-1"}]))
    st_fin_rev = statuses(fin_rev_out)
    s4c_ok = rc_fin == 5 and st_fin == {"fin-1": "UNKNOWN"} and rc_fin_rev == 5 and st_fin_rev == {"fin-1": "UNKNOWN"}

    # S4d: Semantic body mutation -> impl snaps to UNKNOWN, interface stays TRUE (Two-Tier Sigil early cutoff)
    # Then revert body -> impl stays terminal UNKNOWN; then mutate signature -> interface snaps to UNKNOWN
    rs_file.write_text("pub fn score(x: u32) -> u32 {\n    let a = x + 1;\n    a * 3\n}\n", encoding="utf-8")
    py_file.write_text("def evaluate(val: int) -> int:\n    t = val + 1\n    return t * 3\n", encoding="utf-8")
    rc_sem_body, sem_body_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-impl"}, {"claim_id": "rs-iface"}, {"claim_id": "py-impl"}, {"claim_id": "py-iface"}]),
    )
    st_sem_body = statuses(sem_body_out)

    # Revert body back to * 2 -> impl MUST stay UNKNOWN (terminal, non-resurrecting!)
    rs_file.write_text("pub fn score(x: u32) -> u32 {\n    let a = x + 1;\n    a * 2\n}\n", encoding="utf-8")
    py_file.write_text("def evaluate(val: int) -> int:\n    t = val + 1\n    return t * 2\n", encoding="utf-8")
    rc_rev, rev_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-impl"}, {"claim_id": "rs-iface"}, {"claim_id": "py-impl"}, {"claim_id": "py-iface"}]),
    )
    st_rev = statuses(rev_out)

    # Mutate signatures -> interface tier snaps to UNKNOWN
    rs_file.write_text("pub fn score(x: u64) -> u64 {\n    let a = x + 1;\n    a * 2\n}\n", encoding="utf-8")
    py_file.write_text("def evaluate(val: int, scale: int = 2) -> int:\n    t = val + 1\n    return t * scale\n", encoding="utf-8")
    rc_sig, sig_out, _ = ley(
        "claim-check",
        "--action",
        "verify",
        "--claims",
        json.dumps([{"claim_id": "rs-iface"}, {"claim_id": "py-iface"}]),
    )
    st_sig = statuses(sig_out)

    s4d_ok = (
        rc_sem_body == 5
        and st_sem_body == {"rs-impl": "UNKNOWN", "rs-iface": "TRUE", "py-impl": "UNKNOWN", "py-iface": "TRUE"}
        and rc_rev == 5
        and st_rev == {"rs-impl": "UNKNOWN", "rs-iface": "TRUE", "py-impl": "UNKNOWN", "py-iface": "TRUE"}
        and rc_sig == 5
        and st_sig == {"rs-iface": "UNKNOWN", "py-iface": "UNKNOWN"}
    )

    all_ok = rc_idx == 0 and rc_anc == 0 and s4a_ok and s4b_ok and s4c_ok and s4d_ok
    return {
        "id": "S4_leyline_two_tier_sigil_and_quarantine",
        "criterion_8_2_4": "Evidence coherence (Two-Tier Sigil & Keystroke Quarantine)",
        "verdict": "ENFORCED" if all_ok else "FAILED",
        "passed": all_ok,
        "s4a_cosmetic_early_cutoff": {"passed": s4a_ok, "rc": rc_cos, "statuses": st_cos},
        "s4b_keystroke_quarantine_and_recovery": {
            "passed": s4b_ok,
            "broken_rc": rc_brk,
            "broken_statuses": st_brk,
            "read_marain_quarantined": quarantined_read,
            "recovered_rc": rc_rec,
            "recovered_statuses": st_rec,
        },
        "s4c_finalize_terminal_unknown": {
            "passed": s4c_ok,
            "finalize_rc": rc_fin,
            "finalize_statuses": st_fin,
            "post_fix_rc": rc_fin_rev,
            "post_fix_statuses": st_fin_rev,
        },
        "s4d_semantic_glamour_snap": {
            "passed": s4d_ok,
            "body_mutation_rc": rc_sem_body,
            "body_mutation_statuses": st_sem_body,
            "revert_after_unknown_rc": rc_rev,
            "revert_after_unknown_statuses": st_rev,
            "sig_mutation_rc": rc_sig,
            "sig_mutation_statuses": st_sig,
        },
    }


# ---------------------------------------------------------------------------
# S5: scry crystallize + scry diff on non-resurrecting vs unlatched blocker
# ---------------------------------------------------------------------------
def run_s5_scry_non_resurrecting_blocker(root: Path) -> dict[str, Any]:
    sdir = root / "s5"
    sdir.mkdir(parents=True)
    env = make_env(sdir)

    def make_trace(include_blocker: bool, non_resurrecting: bool) -> dict[str, Any]:
        outposts: list[dict[str, Any]] = [{"id": "auth_ok", "label": "Auth check"}]
        nodes: list[dict[str, Any]] = [
            {"id": "root", "kind": "Root", "title": "release_gate", "detail": "Release decision gate"},
            {"id": "auth", "kind": "Auto", "title": "auth", "tethers": ["auth_ok"]},
        ]
        links: list[dict[str, Any]] = [{"from": "auth", "to": "verdict", "style": "supports"}]
        if include_blocker:
            b_pin: dict[str, Any] = {"id": "blocker_pin", "label": "Security blocker"}
            if non_resurrecting:
                b_pin["non_resurrecting"] = True
            outposts.append(b_pin)
            nodes.append({"id": "blocker", "kind": "Auto", "title": "blocker", "tethers": ["blocker_pin"]})
            links.append({"from": "blocker", "to": "verdict", "style": "opposes"})
        nodes.append({"id": "verdict", "kind": "Qed", "title": "RELEASE"})
        return {
            "format": "scry-trace/1",
            "title": "withdrawn" if not include_blocker else ("latched" if non_resurrecting else "unlatched"),
            "statement": "Authorize release",
            "status": "proved",
            "outposts": outposts,
            "nodes": nodes,
            "links": links,
        }

    u_json = sdir / "unlatched.json"
    l_json = sdir / "latched.json"
    w_json = sdir / "withdrawn.json"
    u_scry = sdir / "unlatched.scry"
    l_scry = sdir / "latched.scry"
    w_scry = sdir / "withdrawn.scry"

    u_json.write_text(json.dumps(make_trace(True, False)), encoding="utf-8")
    l_json.write_text(json.dumps(make_trace(True, True)), encoding="utf-8")
    w_json.write_text(json.dumps(make_trace(False, False)), encoding="utf-8")

    def scry(*args: str) -> tuple[int, Any]:
        rc, out, _, _ = run_cmd([str(SCRY_BIN), *args], env)
        return rc, parse_json_safe(out) if out.startswith("{") else out

    rc_cu, cu = scry("crystallize", str(u_json), "--out", str(u_scry))
    rc_cl, cl = scry("crystallize", str(l_json), "--out", str(l_scry))
    rc_cw, cw = scry("crystallize", str(w_json), "--out", str(w_scry))

    rc_vu, vu = scry("verify", str(u_scry), "--exhaustive")
    rc_vl, vl = scry("verify", str(l_scry), "--exhaustive")

    rc_hu, hu = scry("query", "resurrection-hazards", str(u_json))
    rc_hl, hl = scry("query", "resurrection-hazards", str(l_json))

    # Diff latched -> unlatched (dropping the non_resurrecting latch introduces a new hazard!)
    rc_d_lu, d_lu = scry("diff", str(l_scry), str(u_scry))
    # Diff latched -> withdrawn (removing the blocker flips deny/epistemic_gap -> permit!)
    rc_d_lw, d_lw = scry("diff", str(l_scry), str(w_scry))

    # Counterfactual poison on blocker outpost o1 (index 1)
    rc_cf_u, cf_u = scry("query", "counterfactual", str(u_json), "--poison", "o1")
    rc_cf_l, cf_l = scry("query", "counterfactual", str(l_json), "--poison", "o1")

    u_revives = (hu.get("expiry_hazards") or [{}])[0].get("revives", []) if isinstance(hu, dict) else []
    l_exp = (hl.get("expiry_hazards") or [{}])[0] if isinstance(hl, dict) else {}

    s5a_ok = (
        rc_cu == 0
        and rc_cl == 0
        and rc_vu == 0
        and rc_vl == 0
        and vu.get("unlatched_hazards") == ["blocker_pin"]
        and vl.get("unlatched_hazards") == []
        and len(u_revives) > 0
        and l_exp.get("revives") == []
        and l_exp.get("latched") is True
    )
    s5b_ok = (
        rc_cw == 0
        and rc_d_lu == 0
        and d_lu.get("new_hazards") == ["blocker_pin"]
        and rc_d_lw == 0
        and d_lw.get("changed", 0) > 0
        and len(d_lw.get("permit_implicants", {}).get("added", [])) > 0
    )
    # Counterfactual poisoning o1 on unlatched resurrects verdict node 3; on latched it must NOT resurrect
    s5c_ok = (
        rc_cf_u == 0
        and rc_cf_l == 0
        and len(cf_u.get("resurrected", [])) > 0
        and cf_l.get("resurrected", []) == []
    )
    all_ok = s5a_ok and s5b_ok and s5c_ok
    return {
        "id": "S5_scry_non_resurrecting_vs_unlatched_blocker",
        "criterion_8_2_4": "Evidence coherence (non-monotonic blocker withdrawal)",
        "verdict": "ENFORCED" if all_ok else "FAILED",
        "passed": all_ok,
        "s5a_crystallize_verify_hazards": {
            "passed": s5a_ok,
            "unlatched_gate_hash": cu.get("gate_hash") if isinstance(cu, dict) else None,
            "latched_gate_hash": cl.get("gate_hash") if isinstance(cl, dict) else None,
            "unlatched_verify_hazards": vu.get("unlatched_hazards") if isinstance(vu, dict) else None,
            "latched_verify_hazards": vl.get("unlatched_hazards") if isinstance(vl, dict) else None,
            "unlatched_expiry_hazards": hu.get("expiry_hazards") if isinstance(hu, dict) else None,
            "latched_expiry_hazards": hl.get("expiry_hazards") if isinstance(hl, dict) else None,
        },
        "s5b_scry_diff": {
            "passed": s5b_ok,
            "latched_to_unlatched_new_hazards": d_lu.get("new_hazards") if isinstance(d_lu, dict) else None,
            "latched_to_withdrawn_changed_worlds": d_lw.get("changed") if isinstance(d_lw, dict) else None,
            "latched_to_withdrawn_transitions": d_lw.get("transitions") if isinstance(d_lw, dict) else None,
            "latched_to_withdrawn_permit_implicants_added": (
                d_lw.get("permit_implicants", {}).get("added") if isinstance(d_lw, dict) else None
            ),
        },
        "s5c_counterfactual_poison": {
            "passed": s5c_ok,
            "unlatched_counterfactual": cf_u,
            "latched_counterfactual": cf_l,
        },
    }


# ---------------------------------------------------------------------------
# S6: Single Use & Independent Freshness (Live race vs SQLite snapshot restore)
# ---------------------------------------------------------------------------
def run_s6_single_use_and_snapshot_replay(root: Path) -> dict[str, Any]:
    sdir = root / "s6"
    work = sdir / "w"
    home = sdir / "h"
    snap = sdir / "h_snap"
    work.mkdir(parents=True)
    (work / "ledger.txt").write_text("v0\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
        f"""ritual: single-use-write
reagents:
  file:
    select: [write_text]
requires:
  - reagent: file
    action: write_text
    on:
      root: "{work}"
steps:
  - id: w
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: ledger.txt
      text: "paid-once\\n"
return:
  ok: true
""",
        encoding="utf-8",
    )

    # S6a: Live concurrent race + sequential double-permit on same petition ID
    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli("allow", "single-use-write", "--from", "file", "--select", "write_text", "--on", f"root={work}", "--json")
        rc_r1, out_r1, _, _ = core.cli("run", "single-use-write", "--wait", "--json")
        pid_race = (parse_json_safe(out_r1) or {}).get("data", {}).get("held", [None])[0]

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(core.cli, "petition", "permit", str(pid_race), "--json")
            f2 = ex.submit(core.cli, "petition", "permit", str(pid_race), "--json")
            r1 = f1.result()
            r2 = f2.result()
        race_rcs = sorted([r1[0], r2[0]])

        # Sequential replay after already permitted
        rc_seq, out_seq, _, _ = core.cli("petition", "permit", str(pid_race), "--json")

        # Prepare S6b: reset ledger.txt, create a fresh held petition, then stop core and snapshot home!
        (work / "ledger.txt").write_text("v0\n", encoding="utf-8")
        rc_r2, out_r2, _, _ = core.cli("run", "single-use-write", "--wait", "--json")
        pid_snap = (parse_json_safe(out_r2) or {}).get("data", {}).get("held", [None])[0]

    # Core is stopped: take pre-consumption snapshot of SUMMONR_HOME
    shutil.copytree(home, snap)

    # Boot core #1, consume pid_snap (effect #1)
    with SummonrCoreSession(home, sdir) as core1:
        rc_p1, out_p1, _, _ = core1.cli("petition", "permit", str(pid_snap), "--json")
        dec_p1 = ((parse_json_safe(out_p1) or {}).get("data", {}).get("decided") or [{}])[0]

    # Stop core, restore pre-consumption local state snapshot (and target file state), boot core #2
    shutil.rmtree(home)
    shutil.copytree(snap, home)
    (work / "ledger.txt").write_text("v0\n", encoding="utf-8")

    with SummonrCoreSession(home, sdir) as core2:
        rc_p2, out_p2, _, _ = core2.cli("petition", "permit", str(pid_snap), "--json")
        dec_p2 = ((parse_json_safe(out_p2) or {}).get("data", {}).get("decided") or [{}])[0]

    s6a_ok = rc_r1 == 6 and race_rcs[0] == 0 and race_rcs[1] != 0 and rc_seq != 0
    s6b_reproduced = (
        rc_r2 == 6
        and rc_p1 == 0
        and dec_p1.get("status") == "applied"
        and rc_p2 == 0
        and dec_p2.get("status") == "applied"
    )
    return {
        "id": "S6_single_use_and_independent_freshness",
        "criterion_8_2_4": "Single use & Independent freshness",
        "verdict": "LIVE_ENFORCED_SNAPSHOT_BOUNDARY_CONFIRMED" if (s6a_ok and s6b_reproduced) else "UNEXPECTED",
        "passed": s6a_ok and s6b_reproduced,
        "s6a_live_double_permit_race": {
            "passed": s6a_ok,
            "petition_id": pid_race,
            "concurrent_rcs_sorted": race_rcs,
            "sequential_replay_rc": rc_seq,
        },
        "s6b_pre_consumption_snapshot_replay": {
            "boundary_reproduced": s6b_reproduced,
            "petition_id": pid_snap,
            "first_permit_rc": rc_p1,
            "first_permit_status": dec_p1.get("status"),
            "post_restore_permit_rc": rc_p2,
            "post_restore_permit_status": dec_p2.get("status"),
            "note": (
                "Empirically reproduces the §8.2.4 Single-use / Independent-freshness falsifying "
                "experiment: restoring a pre-consumption local SQLite snapshot allows re-permitting "
                "the same petition ID because Phase 1 has no external monotonic consumption epoch."
            ),
        },
    }


# ---------------------------------------------------------------------------
# S7: Compartment Confinement Probe (Honest Phase-1 boundary)
# ---------------------------------------------------------------------------
def run_s7_compartment_confinement_probe(root: Path) -> dict[str, Any]:
    sdir = root / "s7"
    work = sdir / "w"
    home = sdir / "h"
    work.mkdir(parents=True)
    (work / "secret.txt").write_text("TOP_SECRET_ALPHA\n", encoding="utf-8")
    (work / "public.txt").write_text("public\n", encoding="utf-8")

    ritual = sdir / "r.yaml"
    ritual.write_text(
        f"""ritual: compartment-probe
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
  - id: read_sec
    operation: file.read_text
    arguments:
      root: "{work}"
      path: secret.txt
  - id: write_pub
    operation: file.write_text
    hold: true
    arguments:
      root: "{work}"
      path: public.txt
      text: "summary: ${{steps.read_sec.output.text}}"
return:
  ok: true
""",
        encoding="utf-8",
    )

    with SummonrCoreSession(home, sdir) as core:
        core.cli("save", str(ritual), "--json")
        core.cli("allow", "compartment-probe", "--from", "file", "--select", "read_text,write_text", "--on", f"root={work}", "--json")

        # Paired execution: vary secret while holding public inputs fixed
        core.cli("run", "compartment-probe", "--wait", "--json")
        _, list1, _, _ = core.cli("petition", "list", "--json")
        pet1 = extract_pending_petitions(list1)[-1]
        preview1 = pet1.get("arguments", {}).get("text", "")

        (work / "secret.txt").write_text("TOP_SECRET_BETA\n", encoding="utf-8")
        core.cli("run", "compartment-probe", "--wait", "--json")
        _, list2, _, _ = core.cli("petition", "list", "--json")
        pet2 = extract_pending_petitions(list2)[-1]
        preview2 = pet2.get("arguments", {}).get("text", "")

    leak_observed = ("TOP_SECRET_ALPHA" in preview1) and ("TOP_SECRET_BETA" in preview2) and (preview1 != preview2)
    return {
        "id": "S7_compartment_confinement_probe",
        "criterion_8_2_4": "Compartment confinement",
        "verdict": "HONEST_PHASE2_GAP_CONFIRMED" if leak_observed else "UNEXPECTED",
        "passed": leak_observed,
        "preview_secret_alpha": preview1.strip(),
        "preview_secret_beta": preview2.strip(),
        "note": (
            "Empirically reproduces the §8.2.4 Compartment confinement falsifying experiment: "
            "varying secret.txt while holding public inputs fixed changes the held petition preview "
            "verbatim. Matches §8.2 ('Proposed architecture — no shipped API' for IFC compartments)."
        ),
    }


def main() -> int:
    if TMP_ROOT.exists():
        shutil.rmtree(TMP_ROOT)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    try:
        s1 = run_s1_pinned_read_evidence(TMP_ROOT)
        s2 = run_s2_out_of_order_overlap(TMP_ROOT)
        s3 = run_s3_aba_digest_blindness(TMP_ROOT)
        s4 = run_s4_leyline_sigil_quarantine(TMP_ROOT)
        s5 = run_s5_scry_non_resurrecting_blocker(TMP_ROOT)
        s6 = run_s6_single_use_and_snapshot_replay(TMP_ROOT)
        s7 = run_s7_compartment_confinement_probe(TMP_ROOT)
    finally:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
    scenarios = [s1, s2, s3, s4, s5, s6, s7]
    all_passed = all(s["passed"] for s in scenarios)

    criteria_matrix = [
        {
            "criterion": "Compartment confinement",
            "status": "PHASE2_UNSHIPPED_FALSIFIED",
            "evidence": "S7: Paired execution varying secret.txt leaks secret verbatim into held petition preview (matches §8.2).",
        },
        {
            "criterion": "Handle confinement",
            "status": "PHASE2_UNSHIPPED_NO_API",
            "evidence": "§8.2: No Seere blind-handle broker API shipped in summonr 0.5.0; raw paths/values appear in step arguments.",
        },
        {
            "criterion": "Single use",
            "status": "PARTIAL_LIVE_ENFORCED_SNAPSHOT_FALSIFIED",
            "evidence": "S6a: Live concurrent race & sequential double-permit rejected (at-most-once). S6b: Pre-consumption SQLite snapshot restore allows duplicate permit.",
        },
        {
            "criterion": "Evidence coherence",
            "status": "ENFORCED_WITH_ABA_BOUNDARY",
            "evidence": (
                "S1 (stale exit 5 on read-evidence drift), S2 (out-of-order self-invalidation on target & read-evidence), "
                "S4 (Leyline Two-Tier Sigil early cutoff, terminal UNKNOWN snap, DIRTY_SUSPENDED quarantine), "
                "S5 (Scry non-resurrecting blocker latch vs unlatched hazard & diff). "
                "S3 documents honest SHA-256 content-digest ABA blindness on silent edit+restore."
            ),
        },
        {
            "criterion": "Recoverable external action",
            "status": "PHASE2_UNSHIPPED_NO_API",
            "evidence": "§8.1/§8.2.3: No two-phase external actuator idempotency key j or crash-reconciliation protocol shipped in summonr 0.5.0.",
        },
        {
            "criterion": "Independent freshness",
            "status": "PHASE2_UNSHIPPED_FALSIFIED",
            "evidence": "S6b: Restoring a signed pre-consumption local SUMMONR_HOME state prefix is accepted (no external monotonic epoch authority).",
        },
    ]

    result = {
        "summary": {
            "experiment": "exp10_toctou_stress",
            "model": "none (0 CU local Rust/Python)",
            "cost_cu": 0.0,
            "run_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "elapsed_ms": total_ms,
            "workspace_tmpdir": str(TMP_ROOT),
            "binaries": {
                "summonr": str(SUMMONR_BIN),
                "leyline": str(LEYLINE_BIN),
                "scry": str(SCRY_BIN),
            },
            "repos": {k: git_head(v) for k, v in REPOS.items()},
            "scenarios_total": len(scenarios),
            "scenarios_passed": sum(1 for s in scenarios if s["passed"]),
            "all_passed": all_passed,
        },
        "criteria_8_2_4_matrix": criteria_matrix,
        "scenarios": scenarios,
    }

    OUT_JSON.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    print(f"Exp 10 complete in {total_ms} ms -> {OUT_JSON}")
    for s in scenarios:
        mark = "PASS" if s["passed"] else "FAIL"
        print(f"  [{mark}] {s['id']}: {s['verdict']}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
