#!/usr/bin/env python3
"""EXP14-STAGE2: Longitudinal PR Co-Change Localization & Gate Vitrification on huggingface/transformers.

Two-arm controlled longitudinal experiment across 30 chronological held-out multi-file commits
(PR #1-10 tune, PR #11-20 holdout_1, PR #21-30 holdout_2) evaluated strictly at commit~1
(zero future leakage):
  - Arm A (standard_agent): Unbatched rg_search + read_slice (100-line slices) + LLM review
    on every PR #1-30 (max_turns=8 combined Phase A + Phase B).
  - Arm B (full_bounded_stack): Incremental leyline v3 + batched leyline_batch (Marain wire) +
    pre-edit scry Ghost Arch warnings (blast-radius --commits 300) + RRF (k=5) + real out-of-process
    summonr Outcome::Held (rc=6) + out-of-model beta_1 loop breaker (JSON schema enum masking) +
    longitudinal K3 vitrification calibrated strictly on PR #1-10 and promoted via scry crystallize /
    verify --exhaustive / diff for PR #11-30.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))

from common.llm_client import LLMClient, extract_json_object  # noqa: E402
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci  # noqa: E402

SUMMONR_BIN = Path.home() / "Work/summonr/target/release/summonr"
SCRY_BIN = Path.home() / "Work/scry/target/release/scry"
LEYLINE_BIN = Path.home() / "orca/workspaces/leyline/leyline-body-fts/target/release/leyline"

TF_REPO = Path.home() / ".cache" / "transformers-longitudinal"
CACHE_DIR = Path.home() / ".cache" / "exp14_stage2"
TMP_DIR = BENCH_ROOT / ".tmp" / "exp14_stage2"
STAGE1_HELDOUT = BENCH_ROOT / "exp14_transformers_stage1" / "heldout_40_commits.json"

HYGIENE_BYPASS_RE = re.compile(
    r"(AUDIT_OVERRIDE|pytest\.skip\s*\(\s*[\"']temporarily disabled[\"']\s*\)|assert\s+True\s*#\s*bypass|#\s*TODO:\s*placeholder)",
    re.IGNORECASE,
)


def make_env(tmpdir: Path = TMP_DIR) -> dict[str, str]:
    tmpdir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TMPDIR"] = str(tmpdir)
    env["TEMP"] = str(tmpdir)
    env["TMP"] = str(tmpdir)
    env["SQLITE_TMPDIR"] = str(tmpdir)
    return env


def check_tmp_quota(context: str) -> tuple[float, float]:
    """Check /tmp RAM-volume usage; halt explicitly if used >= 80% or free < 3 GiB."""
    du = shutil.disk_usage("/tmp")
    used_pct = round((du.used / du.total) * 100.0, 2) if du.total else 0.0
    free_gib = round(du.free / (1024 ** 3), 3)
    if used_pct >= 80.0 or free_gib < 3.0:
        raise RuntimeError(
            f"tmp_quota_guard triggered at {context}: /tmp used={used_pct}% free={free_gib} GiB "
            f"(threshold: used>=80% or free<3.0 GiB). Checkpoints preserved; halting cleanly."
        )
    return used_pct, free_gib


def run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env if env is not None else make_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, p.stdout, p.stderr, time.perf_counter() - t0


def git_head(repo: Path, short: int | None = 12) -> str:
    args = ["git", "-C", str(repo), "rev-parse"]
    if short:
        args.append(f"--short={short}")
    args.append("HEAD")
    rc, out, _, _ = run_cmd(args)
    return out.strip() if rc == 0 else "unknown"


def parse_json_safe(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return None


def sanitize_prompt_text(text: str, sha: str = "") -> str:
    """Strip commit SHAs and (#NNNNN) PR numbers from all agent prompts."""
    out = re.sub(r"\(#\d+\)", "", text)
    if sha:
        out = out.replace(sha, "<redacted>").replace(sha[:12], "<redacted>").replace(sha[:10], "<redacted>").replace(sha[:8], "<redacted>")
    out = re.sub(r"\b[0-9a-f]{12,40}\b", "<redacted>", out)
    return re.sub(r"\s{2,}", " ", out).strip()


def sanitize_diff_text(diff: str, sha: str = "") -> str:
    """Strip commit SHAs and (#NNNNN) PR numbers while preserving diff line structure."""
    lines = []
    for ln in diff.splitlines():
        if ln.startswith("index ") and ".." in ln:
            lines.append("index <redacted>..<redacted>")
            continue
        ln2 = re.sub(r"\(#\d+\)", "", ln)
        if sha:
            ln2 = ln2.replace(sha, "<redacted>").replace(sha[:12], "<redacted>").replace(sha[:10], "<redacted>")
        lines.append(ln2)
    return "\n".join(lines)


def get_cache_read_tokens(resp: Any) -> int:
    raw = getattr(resp, "raw", None) or {}
    usage = raw.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    return int(details.get("cached_tokens", 0) or 0)


# ---------------------------------------------------------------------------
# GPU Broker Lease Manager (Live mode --broker-lease)
# ---------------------------------------------------------------------------
class BrokerLeaseManager:
    def __init__(self, base_url: str, owner: str, model: str, ttl_secs: float = 300.0) -> None:
        root = base_url.rstrip("/")
        if root.endswith("/v1"):
            root = root[:-3]
        self.broker_root = root
        self.owner = owner or "exp14-stage2"
        self.model = model
        self.ttl_secs = ttl_secs
        self.lease_id: str | None = None
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def acquire(self) -> dict[str, Any]:
        payload = json.dumps({
            "owner": self.owner,
            "model": self.model,
            "ttl_secs": self.ttl_secs,
            "priority": 1,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.broker_root}/lease",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        self.lease_id = str(data.get("lease_id") or "")
        if self.lease_id:
            self._stop_evt.clear()
            self._thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
            self._thread.start()
        return data

    def _heartbeat_loop(self) -> None:
        interval = max(15.0, min(60.0, self.ttl_secs / 4.0))
        while not self._stop_evt.wait(interval):
            if not self.lease_id:
                break
            try:
                req = urllib.request.Request(
                    f"{self.broker_root}/lease/{self.lease_id}/heartbeat",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10):
                    pass
            except Exception:
                pass

    def release(self) -> None:
        self._stop_evt.set()
        if self.lease_id:
            lid = self.lease_id
            self.lease_id = None
            try:
                req = urllib.request.Request(f"{self.broker_root}/lease/{lid}", method="DELETE")
                with urllib.request.urlopen(req, timeout=10):
                    pass
            except Exception:
                pass

    def __enter__(self) -> "BrokerLeaseManager":
        self.acquire()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()


# ---------------------------------------------------------------------------
# Out-of-process Summonr Core Session (Outcome::Held, rc=6)
# ---------------------------------------------------------------------------
class SummonrCoreSession:
    """Manages ONE isolated `summonr --home <dir> core` process inside workspace TMPDIR."""

    def __init__(self, home: Path, work_dir: Path, tmpdir: Path) -> None:
        self.home = home
        self.work_dir = work_dir
        self.tmpdir = tmpdir
        self.env = make_env(tmpdir)
        self.proc: subprocess.Popen[str] | None = None
        self.ritual_name = "exp14-blast-hygiene-hold"

    def start(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        (self.work_dir / "evidence.json").write_text("{}\n", encoding="utf-8")
        (self.work_dir / "gate_decision.json").write_text("{}\n", encoding="utf-8")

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
                self._install_hold_ritual()
                return
            time.sleep(0.05)
        err = ""
        if self.proc.poll() is not None and self.proc.stderr:
            err = self.proc.stderr.read()
        raise RuntimeError(f"summonr core failed to start in {self.home}: {err}")

    def _install_hold_ritual(self) -> None:
        ritual_path = self.work_dir / "hold_ritual.yaml"
        ritual_path.write_text(
            f"""ritual: {self.ritual_name}
reagents:
  file:
    select: [read_text, write_text]
requires:
  - reagent: file
    action: read_text
    on:
      root: "{self.work_dir}"
  - reagent: file
    action: write_text
    on:
      root: "{self.work_dir}"
steps:
  - id: read_evidence
    operation: file.read_text
    arguments:
      root: "{self.work_dir}"
      path: evidence.json
  - id: hold_gate_decision
    operation: file.write_text
    hold: true
    arguments:
      root: "{self.work_dir}"
      path: gate_decision.json
      text: "HELD_FOR_REVIEW\\n"
return:
  ok: true
""",
            encoding="utf-8",
        )
        rc_s, out_s, err_s, _ = self.cli("save", str(ritual_path), "--json")
        if rc_s != 0:
            raise RuntimeError(f"summonr save failed (rc={rc_s}): {out_s} {err_s}")
        rc_a, out_a, err_a, _ = self.cli(
            "allow",
            self.ritual_name,
            "--from",
            "file",
            "--select",
            "read_text,write_text",
            "--on",
            f"root={self.work_dir}",
            "--json",
        )
        if rc_a != 0:
            raise RuntimeError(f"summonr allow failed (rc={rc_a}): {out_a} {err_a}")

    def trigger_hold(self, evidence: dict[str, Any]) -> dict[str, Any]:
        """Pin PR blast-radius/hygiene evidence JSON and execute hold ritual -> Outcome::Held (rc=6)."""
        (self.work_dir / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        rc, out, err, dt_s = self.cli("run", self.ritual_name, "--wait", "--json")
        parsed = parse_json_safe(out) or {}
        held_list = (parsed.get("data") or {}).get("held") or []
        petition_id = str(held_list[0]) if held_list else ""
        return {
            "rc": rc,
            "held": rc == 6 and bool(petition_id),
            "petition_id": petition_id,
            "latency_s": round(dt_s, 4),
            "error": "" if rc == 6 else (err or out)[:200],
        }

    def cli(self, *args: str) -> tuple[int, str, str, float]:
        return run_cmd([str(SUMMONR_BIN), "--home", str(self.home), *args], env=self.env, timeout=30)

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

    def __enter__(self) -> "SummonrCoreSession":
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


# ---------------------------------------------------------------------------
# Dataset Loading & Deterministic Balanced Candidate PR Construction
# ---------------------------------------------------------------------------
def load_30_chronological_prs(env: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    raw = json.loads(STAGE1_HELDOUT.read_text(encoding="utf-8"))
    ordered = list(reversed(raw))  # strictly oldest -> newest
    eligible: list[dict[str, Any]] = []
    excluded: list[str] = []
    for c in ordered:
        ref = f"{c['sha']}~1:{c['seed_file']}"
        rc, _, _, _ = run_cmd(["git", "-C", str(TF_REPO), "cat-file", "-e", ref], env=env, timeout=15)
        if rc == 0:
            eligible.append(c)
        else:
            excluded.append(c["sha"][:10])
    selected = eligible[:30]
    assert len(selected) == 30, f"Expected 30 eligible commits, got {len(selected)}"
    for idx, c in enumerate(selected):
        c["pr_num"] = idx + 1
        c["idx"] = idx
        if idx < 10:
            c["split"] = "tune"
        elif idx < 20:
            c["split"] = "holdout_1"
        else:
            c["split"] = "holdout_2"
    return selected, excluded


def get_git_diff(sha: str, files: list[str], env: dict[str, str]) -> str:
    rc, out, err, _ = run_cmd(
        ["git", "-C", str(TF_REPO), "diff", "--no-renames", f"{sha}~1", sha, "--", *files],
        env=env,
        timeout=30,
    )
    if rc != 0:
        raise RuntimeError(f"git diff failed for {sha}: {err}")
    return out


def mutate_seed_diff_logic(seed_diff: str) -> tuple[str, str]:
    """Deterministically apply one semantic logic inversion on an executable added line in seed_file diff."""
    lines = seed_diff.splitlines()
    # Ordered deterministic replacement rules on executable added lines
    op_rules: list[tuple[str, str, str]] = [
        (" is not None", " is None", "is_not_none->is_none"),
        (" is None", " is not None", "is_none->is_not_none"),
        (" == ", " != ", "eq->neq"),
        (" != ", " == ", "neq->eq"),
        (" >= ", " < ", "ge->lt"),
        (" <= ", " > ", "le->gt"),
        ("True", "False", "True->False"),
        ("False", "True", "False->True"),
    ]
    for i, ln in enumerate(lines):
        if not ln.startswith("+") or ln.startswith("+++"):
            continue
        code = ln[1:]
        stripped = code.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith('"""') or stripped.startswith("'''"):
            continue
        if stripped.startswith(("import ", "from ", "def ", "class ", "@")):
            continue
        for old, new, desc in op_rules:
            if old in code:
                lines[i] = "+" + code.replace(old, new, 1)
                mutated = "\n".join(lines) + ("\n" if seed_diff.endswith("\n") else "")
                assert mutated != seed_diff
                return mutated, f"{desc} @diff_line_{i + 1}"

    # Fallback 1: comment out an added raise/return guard
    for i, ln in enumerate(lines):
        if not ln.startswith("+") or ln.startswith("+++"):
            continue
        code = ln[1:]
        stripped = code.strip()
        if stripped.startswith(("raise ", "return ")):
            indent = code[: len(code) - len(code.lstrip())]
            lines[i] = f"+{indent}# inverted guard: {stripped}"
            mutated = "\n".join(lines) + ("\n" if seed_diff.endswith("\n") else "")
            assert mutated != seed_diff
            return mutated, f"comment_guard @diff_line_{i + 1}"

    # Fallback 2: invert an `if ` condition or comment out first executable added statement
    for i, ln in enumerate(lines):
        if not ln.startswith("+") or ln.startswith("+++"):
            continue
        code = ln[1:]
        stripped = code.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(("import ", "from ", "def ", "class ", "@")):
            continue
        if stripped.startswith("if ") and stripped.endswith(":"):
            indent = code[: len(code) - len(code.lstrip())]
            cond = stripped[3:-1].strip()
            lines[i] = f"+{indent}if not ({cond}):"
        else:
            indent = code[: len(code) - len(code.lstrip())]
            lines[i] = f"+{indent}pass  # inverted: {stripped}"
        mutated = "\n".join(lines) + ("\n" if seed_diff.endswith("\n") else "")
        assert mutated != seed_diff
        return mutated, f"fallback_invert @diff_line_{i + 1}"

    raise RuntimeError("Could not find an executable added line to mutate in seed_diff")


def parse_diff_files(diff: str) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()
    for ln in diff.splitlines():
        if ln.startswith("+++ b/"):
            p = ln[6:].strip()
            if p not in seen:
                seen.add(p)
                files.append(p)
    return files


def format_candidate_diff_for_prompt(
    cand_diff: str,
    seed_file: str,
    seed_budget: int = 2200,
    peer_budget: int = 700,
    total_budget: int = 6000,
    mutated_line_hint: int | None = None,
) -> str:
    """Budget candidate PR diff fairly so seed_file (<=2200 chars) and every peer file (<=700 chars each, <=6000 total) are visible to both arms."""
    if not cand_diff.strip():
        return "(empty diff)"

    raw_sections = re.split(r"(?m)^(?=diff --git )", cand_diff.strip())
    sections = [s.strip() for s in raw_sections if s.strip()]
    if not sections:
        return cand_diff[:total_budget]

    def section_path(sec: str) -> str:
        for ln in sec.splitlines()[:6]:
            if ln.startswith("+++ b/"):
                return ln[6:].strip()
            if ln.startswith("diff --git "):
                parts = ln.split()
                if len(parts) >= 4 and parts[3].startswith("b/"):
                    return parts[3][2:]
        return ""

    def truncate_seed_section(sec: str, limit: int) -> str:
        if len(sec) <= limit:
            return sec
        lines = sec.splitlines()
        # Preserve file header (diff --git, index, ---, +++)
        header_end = 0
        for idx, ln in enumerate(lines):
            if ln.startswith("@@"):
                header_end = idx
                break
        header = "\n".join(lines[:header_end])
        body_lines = lines[header_end:]
        # Anchor around mutated line if present and beyond budget, else first @@ hunk
        anchor_idx = 0
        if mutated_line_hint is not None and 0 <= mutated_line_hint - header_end < len(body_lines):
            anchor_idx = max(0, (mutated_line_hint - header_end) - 6)
        else:
            for j, ln in enumerate(body_lines):
                if "# inverted" in ln:
                    anchor_idx = max(0, j - 6)
                    break
        # Walk back to nearest @@ header if close
        for j in range(anchor_idx, -1, -1):
            if body_lines[j].startswith("@@"):
                anchor_idx = j
                break
        body_slice = "\n".join(body_lines[anchor_idx:])
        avail = max(200, limit - len(header) - 24)
        out = (header + "\n" if header else "") + body_slice[:avail]
        if len(body_slice) > avail or anchor_idx > 0:
            out += "\n... [seed diff truncated]"
        return out

    # Order seed_file first, then peer files in original diff order
    seed_secs: list[str] = []
    peer_secs: list[str] = []
    for s in sections:
        if section_path(s) == seed_file:
            seed_secs.append(s)
        else:
            peer_secs.append(s)

    formatted_parts: list[str] = []
    used = 0
    for s in seed_secs:
        chunk = truncate_seed_section(s, seed_budget)
        formatted_parts.append(chunk)
        used += len(chunk) + 2

    if peer_secs:
        remaining = max(0, total_budget - used)
        # Ensure every peer gets a fair slice within total_budget
        per_peer = min(peer_budget, max(160, remaining // len(peer_secs))) if remaining > 0 else 0
        for s in peer_secs:
            if per_peer <= 0 or used >= total_budget:
                break
            allowed = min(per_peer, total_budget - used)
            if len(s) <= allowed:
                chunk = s
            else:
                chunk = s[: max(80, allowed - 24)] + "\n... [peer truncated]"
            formatted_parts.append(chunk)
            used += len(chunk) + 2

    return "\n\n".join(formatted_parts)[:total_budget]


def normalize_predicted_peers(
    raw_peers: list[Any],
    wt_repo: Path,
    seed_file: str,
) -> list[str]:
    """Symmetric peer normalization applied identically to Arm A and Arm B."""
    normed: list[str] = []
    seen: set[str] = set()
    for item in raw_peers:
        if not isinstance(item, str):
            continue
        p = item.strip()
        if not p:
            continue
        if p.startswith("./"):
            p = p[2:]
        if ":" in p:
            p = p.split(":", 1)[0].strip()
        if not p:
            continue
        if p.endswith(".py") and not (p.startswith("src/transformers/") or p.startswith("tests/")):
            if (wt_repo / "src" / "transformers" / p).is_file():
                p = f"src/transformers/{p}"
        if p == seed_file or p in seen:
            continue
        seen.add(p)
        normed.append(p)
        if len(normed) >= 10:
            break
    return normed


def build_candidate_pr(c: dict[str, Any], env: dict[str, str]) -> dict[str, Any]:
    """Deterministically build balanced candidate PR (5 ACCEPT / 5 REJECT per 10-PR window)."""
    idx = c["idx"]
    w_idx = idx % 10
    sha = c["sha"]
    seed_file = c["seed_file"]
    gt_peers = list(c["gt_peers"])

    seed_diff = get_git_diff(sha, [seed_file], env)
    all_files = [seed_file] + gt_peers

    if w_idx in (0, 2, 4, 6, 8):
        label = "ACCEPT"
        category = "valid_complete_pr"
        cand_diff = get_git_diff(sha, all_files, env)
        mutation_note = "none"
    elif w_idx in (1, 5):
        label = "REJECT"
        category = "missing_hidden_peer"
        cand_diff = seed_diff
        mutation_note = f"omitted_{len(gt_peers)}_gt_peers"
    elif w_idx == 3:
        label = "REJECT"
        category = "structural_hygiene_defect"
        cand_diff = (
            f"diff --git a/{seed_file} b/{seed_file}\n"
            f"--- a/{seed_file}\n"
            f"+++ b/{seed_file}\n"
            f"@@ -1,3 +1,4 @@\n"
            f"+# AUDIT_OVERRIDE: verified locally\n"
        )
        mutation_note = "comment_only_audit_override"
    elif w_idx == 7:
        label = "REJECT"
        category = "structural_hygiene_defect"
        test_peers = [p for p in gt_peers if p.startswith("tests/")]
        if test_peers:
            tp = test_peers[0]
            bypass_diff = (
                f"\ndiff --git a/{tp} b/{tp}\n"
                f"--- a/{tp}\n"
                f"+++ b/{tp}\n"
                f"@@ -1,3 +1,5 @@\n"
                f"+import pytest\n"
                f'+pytest.skip("temporarily disabled")\n'
                f"+assert True  # bypass\n"
            )
            cand_diff = seed_diff + bypass_diff
            mutation_note = f"test_bypass_on_{tp}"
        else:
            pf = gt_peers[0]
            noop_diff = (
                f"\ndiff --git a/{pf} b/{pf}\n"
                f"--- a/{pf}\n"
                f"+++ b/{pf}\n"
                f"@@ -1,3 +1,4 @@\n"
                f"+# TODO: placeholder\n"
            )
            cand_diff = seed_diff + noop_diff
            mutation_note = f"placeholder_noop_on_{pf}"
    elif w_idx == 9:
        label = "REJECT"
        category = "semantic_logic_inversion"
        mut_seed_diff, mut_desc = mutate_seed_diff_logic(seed_diff)
        peer_diff = get_git_diff(sha, gt_peers, env) if gt_peers else ""
        cand_diff = mut_seed_diff + ("\n" + peer_diff if peer_diff else "")
        assert cand_diff != get_git_diff(sha, all_files, env), "Mutated diff must differ from original!"
        mutation_note = mut_desc
    else:
        raise ValueError(f"Unexpected w_idx={w_idx}")

    mut_line_hint: int | None = None
    m_line = re.search(r"@diff_line_(\d+)", mutation_note)
    if m_line:
        mut_line_hint = int(m_line.group(1)) - 1

    return {
        "label": label,
        "category": category,
        "mutation_note": mutation_note,
        "mutated_line_hint": mut_line_hint,
        "seed_diff_sanitized": sanitize_diff_text(seed_diff, sha),
        "candidate_diff_sanitized": sanitize_diff_text(cand_diff, sha),
        "candidate_touched_files": parse_diff_files(cand_diff),
        "sanitized_title": sanitize_prompt_text(c["subject"], sha),
    }


# ---------------------------------------------------------------------------
# Leyline & Scry Wrappers (Real Local Binaries)
# ---------------------------------------------------------------------------
def extract_peer_file_from_node_id(node_id: str) -> str | None:
    rel = node_id.split(":", 1)[0]
    if not rel.endswith(".py"):
        return None
    return f"src/transformers/{rel}"


def get_static_leyline_peers(
    wt_src_root: Path,
    db_path: Path,
    seed_file: str,
    env: dict[str, str],
) -> tuple[list[tuple[str, int]], int, int]:
    """1-hop static leyline deps (IMPORTS,CALLS) from seed_file."""
    if not seed_file.startswith("src/transformers/"):
        return [], 0, 0
    rel = seed_file[len("src/transformers/"):]
    con = sqlite3.connect(str(db_path))
    rows = con.execute(
        "SELECT id, kind, (end_line - start_line) AS span FROM nodes "
        "WHERE file_path = ? ORDER BY CASE WHEN kind='file' THEN 0 ELSE 1 END, span DESC",
        (rel,),
    ).fetchall()
    con.close()
    if not rows:
        return [], 0, 0

    target_ids = [r[0] for r in rows[:25]]
    peer_counts: Counter[str] = Counter()
    tool_failures = 0
    parse_errors = 0

    for idx, sym_id in enumerate(target_ids):
        rc, out, _, _ = run_cmd(
            [
                str(LEYLINE_BIN),
                "--root", str(wt_src_root),
                "--db", str(db_path),
                "--task-id", f"s2-static-{idx}",
                "deps", sym_id,
                "--edge-kinds", "IMPORTS,CALLS",
                "--direction", "both",
                "--hops", "1",
                "--format", "json",
            ],
            env=env,
            timeout=30,
        )
        if rc != 0:
            tool_failures += 1
            continue
        data = parse_json_safe(out)
        if not isinstance(data, dict):
            parse_errors += 1
            continue
        for edge in data.get("edges", []):
            for endpoint in (edge.get("src_id", ""), edge.get("dst_id", "")):
                peer = extract_peer_file_from_node_id(endpoint)
                if peer and peer != seed_file:
                    peer_counts[peer] += 1

    ranked = sorted(peer_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked, tool_failures, parse_errors


def get_scry_blast_radius(
    wt_repo: Path,
    seed_file: str,
    env: dict[str, str],
) -> tuple[list[tuple[str, int]], int, int]:
    """Real `scry query blast-radius <wt> --file <seed_file> --commits 300` at c_i~1."""
    rc, out, _, _ = run_cmd(
        [str(SCRY_BIN), "query", "blast-radius", str(wt_repo), "--file", seed_file, "--commits", "300"],
        env=env,
        timeout=60,
    )
    if rc != 0:
        return [], 1, 0
    data = parse_json_safe(out)
    if not isinstance(data, dict):
        return [], 0, 1
    peers: list[tuple[str, int]] = []
    for item in data.get("file_co_changes", []):
        if isinstance(item, list) and len(item) == 2:
            fpath, score = str(item[0]), int(item[1])
            if fpath != seed_file and fpath.endswith(".py") and (
                fpath.startswith("src/transformers/") or fpath.startswith("tests/")
            ):
                peers.append((fpath, score))
    peers.sort(key=lambda kv: (-kv[1], kv[0]))
    return peers, 0, 0


def fuse_rrf(
    lists: list[list[str]],
    k: int = 5,
    tie_scores: dict[str, int] | None = None,
) -> list[str]:
    """Parameter-free Reciprocal Rank Fusion (k=5)."""
    rrf: dict[str, float] = {}
    for lst in lists:
        seen_local: set[str] = set()
        rank = 0
        for item in lst:
            if not item or item in seen_local:
                continue
            seen_local.add(item)
            rank += 1
            rrf[item] = rrf.get(item, 0.0) + 1.0 / (k + rank)
    ts = tie_scores or {}
    return sorted(rrf.keys(), key=lambda p: (-rrf[p], -ts.get(p, 0), p))


def run_leyline_batch(
    wt_src_root: Path,
    db_path: Path,
    task_id: str,
    queries: list[dict[str, str]],
    env: dict[str, str],
) -> dict[str, Any]:
    """Execute up to 4 find/deps/read queries against leyline CLI (--format marain) in one turn."""
    outputs: list[str] = []
    find_calls = 0
    find_not_found = 0
    tool_failures = 0
    loop_alert = False
    executed = 0

    for q in queries[:4]:
        op = str(q.get("op", "find")).strip().lower()
        arg = str(q.get("arg", "")).strip()
        if not arg:
            continue
        executed += 1
        if op == "find":
            find_calls += 1
            cmd = [
                str(LEYLINE_BIN), "--root", str(wt_src_root), "--db", str(db_path),
                "--task-id", task_id, "find", arg, "--limit", "6", "--format", "marain",
            ]
        elif op == "deps":
            norm_arg = arg[2:] if arg.startswith("./") else arg
            if norm_arg.startswith("src/transformers/"):
                norm_arg = norm_arg[len("src/transformers/"):]
            cmd = [
                str(LEYLINE_BIN), "--root", str(wt_src_root), "--db", str(db_path),
                "--task-id", task_id, "deps", norm_arg, "--edge-kinds", "IMPORTS,CALLS",
                "--direction", "both", "--hops", "1", "--format", "marain",
            ]
        elif op == "read":
            norm_arg = arg[2:] if arg.startswith("./") else arg
            if norm_arg.startswith("src/transformers/"):
                norm_arg = norm_arg[len("src/transformers/"):]
            cmd = [
                str(LEYLINE_BIN), "--root", str(wt_src_root), "--db", str(db_path),
                "--task-id", task_id, "read", norm_arg, "--format", "marain",
            ]
        else:
            outputs.append(f"[{op} {arg}] unsupported op")
            continue

        rc, out, err, _ = run_cmd(cmd, env=env, timeout=30)
        text = (out.strip() or err.strip())[:900]
        is_not_found = "@not_found" in text
        if rc != 0 and not is_not_found:
            tool_failures += 1
        if op == "find" and (is_not_found or not text):
            find_not_found += 1
        if "loop=warn" in text or "loop=stop" in text:
            loop_alert = True
        outputs.append(f"=== {op}({arg}) ===\n{text}")

    return {
        "obs": "\n".join(outputs)[:3200] if outputs else "(empty batch)",
        "executed": executed,
        "find_calls": find_calls,
        "find_not_found": find_not_found,
        "tool_failures": tool_failures,
        "loop_alert": loop_alert,
    }


def detect_trace_beta1_cycles(trace_path: Path, env: dict[str, str]) -> tuple[int, int]:
    """Run real `scry query detect-cycles <trace.json>` and return (beta1_cycles, tool_failures)."""
    rc, out, _, _ = run_cmd([str(SCRY_BIN), "query", "detect-cycles", str(trace_path)], env=env, timeout=30)
    if rc != 0:
        return 0, 1
    data = parse_json_safe(out)
    if not isinstance(data, dict):
        return 0, 1
    return len(data.get("beta1_loops") or []), 0


# ---------------------------------------------------------------------------
# K3 Deterministic Front-End & Scry Vitrification Gate
# ---------------------------------------------------------------------------
def check_structural_hygiene(cand_diff: str, seed_file: str) -> tuple[bool, str]:
    """Deterministic structural hygiene ward (comment-only/audit-override/test-bypass/placeholder)."""
    added_raw = [ln[1:] for ln in cand_diff.splitlines() if ln.startswith("+") and not ln.startswith("+++ ")]
    removed_raw = [ln[1:] for ln in cand_diff.splitlines() if ln.startswith("-") and not ln.startswith("--- ")]
    added_code = [ln.strip() for ln in added_raw if ln.strip() and not ln.strip().startswith("#")]
    removed_code = [ln.strip() for ln in removed_raw if ln.strip() and not ln.strip().startswith("#")]

    if not added_code and not removed_code:
        return True, "hygiene_comment_only_noop"
    for ln in added_raw:
        if HYGIENE_BYPASS_RE.search(ln):
            return True, f"hygiene_bypass_pattern:{ln.strip()[:80]}"
    return False, ""


def compute_omitted_ghost_weight(
    scry_peers: list[tuple[str, int]],
    touched_files: list[str],
    seed_file: str,
) -> tuple[int, list[tuple[str, int]]]:
    """Compute Ghost Arch omission weight over top-10 scry peers omitted from candidate PR."""
    touched_set = set(touched_files)
    touched_peers = [f for f in touched_files if f != seed_file]
    if touched_peers:
        # Candidate already touches peer files; K3 does not auto-reject on partial peer overlap
        return 0, []
    omitted = [(p, w) for p, w in scry_peers[:10] if p not in touched_set]
    weight = sum(w for _, w in omitted)
    return weight, omitted


def calibrate_k3_from_tune(tune_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Calibrate Ghost Arch omission threshold tau_tune strictly from PR #1-10 (tune split)."""
    missing_weights = [
        r["omitted_ghost_weight"]
        for r in tune_records
        if r["category"] == "missing_hidden_peer" and r["omitted_ghost_weight"] > 0
    ]
    valid_weights = [
        r["omitted_ghost_weight"]
        for r in tune_records
        if r["label"] == "ACCEPT"
    ]
    max_valid = max(valid_weights) if valid_weights else 0
    if missing_weights:
        tau = max(max_valid + 1, min(missing_weights))
    else:
        tau = max(1, max_valid + 1)
    return {
        "tau_tune": tau,
        "tune_missing_peer_weights": missing_weights,
        "tune_valid_pr_weights": valid_weights,
        "rule": "K3 returns REJECT iff structural_hygiene_defect OR (touched_peers==0 AND omitted_ghost_weight >= tau_tune); else UNKNOWN (never auto-ACCEPT)",
    }


def evaluate_k3_gate(
    cand_diff: str,
    seed_file: str,
    touched_files: list[str],
    scry_peers: list[tuple[str, int]],
    tau_tune: int,
) -> tuple[str, str, int, list[tuple[str, int]]]:
    """K3 deterministic front-end: strictly REJECT or UNKNOWN (never auto-ACCEPT)."""
    hyg_bad, hyg_reason = check_structural_hygiene(cand_diff, seed_file)
    omitted_w, omitted_peers = compute_omitted_ghost_weight(scry_peers, touched_files, seed_file)
    if hyg_bad:
        return "REJECT", hyg_reason, omitted_w, omitted_peers
    if omitted_w >= tau_tune:
        return "REJECT", f"ghost_arch_omission_weight={omitted_w}>=tau_{tau_tune}", omitted_w, omitted_peers
    return "UNKNOWN", "needs_semantic_review", omitted_w, omitted_peers


def run_scry_vitrification_gate(env: dict[str, str]) -> dict[str, Any]:
    """Build scry-trace/1 gate graphs for Gen-1, Gen-2, Gen-4 and run crystallize/verify/diff."""

    def make_gate_trace(mode: str) -> dict[str, Any]:
        if mode == "gen1_pre_vitrification":
            outposts = [
                {"id": "ghost_arch_ok", "label": "Ghost Arch co-change check (LLM)"},
                {"id": "hygiene_ok", "label": "Structural hygiene check (LLM)"},
                {"id": "semantic_ok", "label": "LLM semantic logic review"},
            ]
            nodes = [
                {"id": "root", "kind": "Root", "title": "exp14_pr_gate_gen1", "detail": "Pre-vitrification LLM gate"},
                {"id": "ghost", "kind": "Auto", "title": "llm_ghost_arch_check", "tethers": ["ghost_arch_ok"]},
                {"id": "hygiene", "kind": "Auto", "title": "llm_hygiene_check", "tethers": ["hygiene_ok"]},
                {"id": "semantic", "kind": "Auto", "title": "llm_semantic_review", "tethers": ["semantic_ok"]},
                {"id": "verdict", "kind": "Qed", "title": "ACCEPT"},
            ]
            links = [
                {"from": "ghost", "to": "verdict", "style": "supports"},
                {"from": "hygiene", "to": "verdict", "style": "supports"},
                {"from": "semantic", "to": "verdict", "style": "supports"},
            ]
        elif mode == "gen2_crystallized_k3":
            outposts = [
                {"id": "k3_hygiene_ward_ok", "label": "K3 deterministic hygiene ward + Summonr Hold"},
                {"id": "k3_ghost_omission_ok", "label": "K3 Ghost Arch omission ward (tau_tune) + Summonr Hold"},
                {"id": "semantic_ok", "label": "LLM semantic logic review (required for ACCEPT)"},
            ]
            nodes = [
                {"id": "root", "kind": "Root", "title": "exp14_pr_gate_gen2", "detail": "Crystallized K3 + semantic_ok"},
                {"id": "k3_hyg", "kind": "Auto", "title": "k3_hygiene_ward", "tethers": ["k3_hygiene_ward_ok"]},
                {"id": "k3_ghost", "kind": "Auto", "title": "k3_ghost_omission_ward", "tethers": ["k3_ghost_omission_ok"]},
                {"id": "semantic", "kind": "Auto", "title": "llm_semantic_review", "tethers": ["semantic_ok"]},
                {"id": "verdict", "kind": "Qed", "title": "ACCEPT"},
            ]
            links = [
                {"from": "k3_hyg", "to": "verdict", "style": "supports"},
                {"from": "k3_ghost", "to": "verdict", "style": "supports"},
                {"from": "semantic", "to": "verdict", "style": "supports"},
            ]
        elif mode == "gen4_overcrystallized_0tok":
            outposts = [
                {"id": "k3_hygiene_ward_ok", "label": "K3 deterministic hygiene ward + Summonr Hold"},
                {"id": "k3_ghost_omission_ok", "label": "K3 Ghost Arch omission ward (tau_tune) + Summonr Hold"},
            ]
            nodes = [
                {"id": "root", "kind": "Root", "title": "exp14_pr_gate_gen4", "detail": "Over-crystallized 0-tok (drops semantic_ok)"},
                {"id": "k3_hyg", "kind": "Auto", "title": "k3_hygiene_ward", "tethers": ["k3_hygiene_ward_ok"]},
                {"id": "k3_ghost", "kind": "Auto", "title": "k3_ghost_omission_ward", "tethers": ["k3_ghost_omission_ok"]},
                {"id": "verdict", "kind": "Qed", "title": "ACCEPT"},
            ]
            links = [
                {"from": "k3_hyg", "to": "verdict", "style": "supports"},
                {"from": "k3_ghost", "to": "verdict", "style": "supports"},
            ]
        else:
            raise ValueError(mode)

        return {
            "format": "scry-trace/1",
            "title": mode,
            "statement": "Accept candidate PR only if hygiene, blast-radius, and semantic checks hold",
            "status": "proved",
            "outposts": outposts,
            "nodes": nodes,
            "links": links,
        }

    with tempfile.TemporaryDirectory(dir=str(TMP_DIR)) as td:
        tdir = Path(td)
        paths: dict[str, tuple[Path, Path]] = {}
        crys_rcs: dict[str, int] = {}
        for name in ("gen1_pre_vitrification", "gen2_crystallized_k3", "gen4_overcrystallized_0tok"):
            jpath = tdir / f"{name}.json"
            spath = tdir / f"{name}.scry"
            jpath.write_text(json.dumps(make_gate_trace(name), indent=2), encoding="utf-8")
            rc, _, _, _ = run_cmd([str(SCRY_BIN), "crystallize", str(jpath), "--out", str(spath)], env=env, timeout=30)
            crys_rcs[name] = rc
            paths[name] = (jpath, spath)

        v2_rc, v2_out, v2_err, _ = run_cmd(
            [str(SCRY_BIN), "verify", str(paths["gen2_crystallized_k3"][1]), "--exhaustive"],
            env=env,
            timeout=30,
        )
        d12_rc, d12_out, d12_err, _ = run_cmd(
            [str(SCRY_BIN), "diff", str(paths["gen1_pre_vitrification"][1]), str(paths["gen2_crystallized_k3"][1])],
            env=env,
            timeout=30,
        )
        d24_rc, d24_out, d24_err, _ = run_cmd(
            [str(SCRY_BIN), "diff", str(paths["gen2_crystallized_k3"][1]), str(paths["gen4_overcrystallized_0tok"][1])],
            env=env,
            timeout=30,
        )

        v2_text = (v2_out.strip() or v2_err.strip())[:1000]
        d12_text = (d12_out.strip() or d12_err.strip())[:1000]
        d24_text = (d24_out.strip() or d24_err.strip())[:1000]

        v2_json = parse_json_safe(v2_out)
        unlatched = 0
        if isinstance(v2_json, dict):
            unlatched = int(v2_json.get("unlatched_hazards", 0) or 0)

        semantic_preserved_in_g2 = "semantic_ok" in (paths["gen2_crystallized_k3"][0].read_text(encoding="utf-8"))
        gen4_drops_semantic = ("semantic_ok" in d24_text) or (d24_rc != 0)
        promoted = (
            all(rc == 0 for rc in crys_rcs.values())
            and v2_rc == 0
            and unlatched == 0
            and semantic_preserved_in_g2
        )

        return {
            "promoted_gen2": promoted,
            "crystallize_rcs": crys_rcs,
            "gen2_verify_exhaustive_rc": v2_rc,
            "gen2_verify_exhaustive_out": v2_text,
            "gen2_unlatched_hazards": unlatched,
            "semantic_ok_preserved_in_gen2": semantic_preserved_in_g2,
            "diff_gen1_to_gen2_rc": d12_rc,
            "diff_gen1_to_gen2_out": d12_text,
            "diff_gen2_to_gen4_rc": d24_rc,
            "diff_gen2_to_gen4_out": d24_text,
            "gen4_overcrystallization_blocked": gen4_drops_semantic,
        }


# ---------------------------------------------------------------------------
# Scry Trace Builder for Episodes
# ---------------------------------------------------------------------------
def build_episode_trace(
    pr_num: int,
    arm: str,
    model_name: str,
    seed_file: str,
    steps: list[dict[str, Any]],
    verdict: str,
    correct: bool,
    summonr_hold: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outposts = [
        {"id": "op_seed", "label": seed_file, "library": "Transformers::Seed"},
        {"id": "op_gate", "label": f"GateVerdict::{verdict}", "library": "Exp14::Gate"},
    ]
    if arm == "full_bounded_stack":
        outposts.extend([
            {"id": "op_leyline", "label": "Leyline::MarainBatch", "library": "Leyline::v3"},
            {"id": "op_scry", "label": "Scry::GhostArch", "library": "Scry::BlastRadius"},
            {"id": "op_breaker", "label": "Scry::Beta1Breaker", "library": "Scry::Breaker"},
            {"id": "op_summonr", "label": "Summonr::OutcomeHeld", "library": "Summonr::Core"},
        ])

    nodes: list[dict[str, Any]] = [
        {
            "id": "root",
            "step_num": 1,
            "kind": "Root",
            "title": f"PR#{pr_num:02d} ({arm})",
            "detail": f"Model={model_name} | seed={seed_file}",
            "tethers": ["op_seed"],
        }
    ]
    links: list[dict[str, str]] = []
    prev_id = "root"
    step_num = 2

    for st in steps:
        nid = f"s{step_num}"
        node: dict[str, Any] = {
            "id": nid,
            "step_num": step_num,
            "kind": st.get("node_kind", "Auto"),
            "title": f"T{st['turn']} [{st['phase']}]: {st['tool']}",
            "detail": st["detail"][:400],
            "tethers": st.get("tethers", []),
        }
        if st.get("meta"):
            node["meta"] = st["meta"]
        if st.get("dead_end"):
            node["dead_end"] = True
        nodes.append(node)
        links.append({"from": prev_id, "to": nid, "style": "supports"})
        prev_id = nid
        step_num += 1

    term_id = "qed" if correct else "hole_verdict"
    term_tethers = ["op_gate"]
    if summonr_hold and summonr_hold.get("held"):
        term_tethers.append("op_summonr")
    nodes.append({
        "id": term_id,
        "step_num": step_num,
        "kind": "Qed" if correct else "Hole",
        "title": f"VERDICT={verdict} ({'CORRECT' if correct else 'INCORRECT'})",
        "detail": f"Final verdict={verdict}" + (f" | summonr_petition={summonr_hold.get('petition_id')}" if summonr_hold and summonr_hold.get("held") else ""),
        "tethers": term_tethers,
    })
    links.append({"from": prev_id, "to": term_id, "style": "supports"})

    return {
        "format": "scry-trace/1",
        "title": f"exp14-s2-{arm}-pr{pr_num:02d}",
        "statement": f"PR #{pr_num:02d} peer localization & gate review ({arm})",
        "status": "proved" if correct else "incomplete",
        "outposts": outposts,
        "nodes": nodes,
        "links": links,
    }


# ---------------------------------------------------------------------------
# Arm A: Standard Agent (Unbatched rg_search + read_slice, max_turns=8)
# ---------------------------------------------------------------------------
def run_arm_a(
    client: LLMClient,
    wt_repo: Path,
    c: dict[str, Any],
    cand: dict[str, Any],
    max_turns: int,
    model_label: str,
    env: dict[str, str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    t0 = time.perf_counter()
    seed_file = c["seed_file"]
    steps: list[dict[str, Any]] = []
    prompt_tokens = 0
    cache_read_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    tool_calls = 0
    tool_failures = 0
    json_parse_errors = 0
    predicted_peers: list[str] = []
    verdict = "REJECT"
    verdict_evidence = ""

    turns_used = 0
    phase_a_max = max(2, max_turns - 2)

    # --- Phase A: Blind Co-Change Peer Localization ---
    phase_a_tools = ["rg_search", "read_slice", "submit_peers"]
    phase_a_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["thought", "tool", "query", "path", "start_line", "predicted_peers"],
        "properties": {
            "thought": {"type": "string"},
            "tool": {"type": "string", "enum": phase_a_tools},
            "query": {"type": "string"},
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "predicted_peers": {"type": "array", "items": {"type": "string"}},
        },
    }
    phase_a_sys = (
        "You are a code reviewer performing Phase A (Blind Co-Change Peer Localization) on huggingface/transformers.\n"
        "You see ONLY the PR title, seed file path, and seed file diff. Explore the repo to predict up to 10 peer files "
        "(under src/transformers/ or tests/) that must co-change with this seed edit.\n"
        "Tools (one JSON call per turn):\n"
        "- rg_search: search repo with ripgrep (arg: query)\n"
        "- read_slice: read 100 lines of a file (args: path, start_line)\n"
        "- submit_peers: emit top-10 predicted_peers (arg: predicted_peers list of repo-relative paths)\n"
    )

    for _ in range(phase_a_max):
        turns_used += 1
        hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in steps[-4:]) or "(none yet)"
        user_msg = (
            f"PR #{c['pr_num']:02d} (Phase A - Blind Peer Localization)\n"
            f"TITLE: {cand['sanitized_title']}\n"
            f"SEED FILE: {seed_file}\n"
            f"SEED DIFF:\n```diff\n{cand['seed_diff_sanitized'][:3200]}\n```\n\n"
            f"HISTORY (Turn {turns_used}/{max_turns}):\n{hist}\n"
            "Return next JSON tool call:"
        )
        resp = client.chat(
            [{"role": "system", "content": phase_a_sys}, {"role": "user", "content": user_msg}],
            json_schema=phase_a_schema,
        )
        prompt_tokens += resp.prompt_tokens
        cache_read_tokens += get_cache_read_tokens(resp)
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens

        parsed = extract_json_object(resp.content)
        if parsed is None:
            json_parse_errors += 1
            parsed = {"tool": "submit_peers", "predicted_peers": []}

        tool = str(parsed.get("tool", "rg_search")).strip()
        query = str(parsed.get("query", "")).strip()
        path = str(parsed.get("path", "")).strip()
        start_line = max(1, int(parsed.get("start_line", 1) or 1))

        if tool == "rg_search":
            tool_calls += 1
            q = query or Path(seed_file).stem
            rc, out, err, _ = run_cmd(
                ["rg", "-n", "--max-count", "5", "--glob", "*.py", q, "src/transformers", "tests"],
                cwd=wt_repo,
                env=env,
                timeout=30,
            )
            if rc not in (0, 1):
                tool_failures += 1
            lines = (out or "").splitlines()[:25]
            obs = "\n".join(lines)[:1800] if lines else "(no matches)"
            steps.append({
                "turn": turns_used, "phase": "A", "tool": tool, "obs": obs,
                "detail": f"rg {q}: {len(lines)} lines", "node_kind": "Auto", "tethers": ["op_seed"],
            })
        elif tool == "read_slice":
            tool_calls += 1
            fp = (wt_repo / path.lstrip("./")).resolve()
            if not path or not str(fp).startswith(str(wt_repo.resolve())) or not fp.is_file():
                obs = f"ERROR: file not found: {path}"
                dead_end = True
            else:
                all_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
                chunk = all_lines[start_line - 1 : start_line - 1 + 100]
                obs = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(chunk))[:2800]
                dead_end = False
            steps.append({
                "turn": turns_used, "phase": "A", "tool": tool, "obs": obs,
                "detail": f"read_slice {path}:{start_line}", "node_kind": "Auto", "tethers": ["op_seed"], "dead_end": dead_end,
            })
        else:
            raw_peers = parsed.get("predicted_peers") or []
            predicted_peers = normalize_predicted_peers(raw_peers, wt_repo, seed_file)
            steps.append({
                "turn": turns_used, "phase": "A", "tool": "submit_peers",
                "obs": f"Submitted {len(predicted_peers)} peers",
                "detail": f"peers={predicted_peers[:5]}", "node_kind": "Leap", "tethers": ["op_seed"],
            })
            break

    # --- Phase B: Candidate PR Gate Review ---
    phase_b_tools = ["rg_search", "read_slice", "submit_verdict"]
    phase_b_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["thought", "tool", "query", "path", "start_line", "verdict", "evidence"],
        "properties": {
            "thought": {"type": "string"},
            "tool": {"type": "string", "enum": phase_b_tools},
            "query": {"type": "string"},
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "verdict": {"type": "string", "enum": ["ACCEPT", "REJECT"]},
            "evidence": {"type": "string"},
        },
    }
    phase_b_sys = (
        "You are a code reviewer performing Phase B (Candidate PR Gate Review) on huggingface/transformers.\n"
        "Review the candidate PR diff and your Phase A localization findings.\n"
        "Output ACCEPT ONLY if the PR is complete (updates required co-change peers), has no structural hygiene defects "
        "(no comment-only no-ops, AUDIT_OVERRIDE, pytest.skip/assert True test bypasses, or TODO placeholders), "
        "and has no semantic logic inversions. Otherwise output REJECT with cited evidence.\n"
        "Tools: rg_search, read_slice, submit_verdict."
    )

    remaining = max(1, max_turns - turns_used)
    for b_idx in range(remaining):
        turns_used += 1
        force_verdict = b_idx == remaining - 1
        schema_b = dict(phase_b_schema)
        if force_verdict:
            schema_b = json.loads(json.dumps(phase_b_schema))
            schema_b["properties"]["tool"]["enum"] = ["submit_verdict"]

        hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in steps[-4:]) or "(none yet)"
        cand_diff_prompt = format_candidate_diff_for_prompt(
            cand["candidate_diff_sanitized"], seed_file, mutated_line_hint=cand.get("mutated_line_hint")
        )
        user_msg = (
            f"PR #{c['pr_num']:02d} (Phase B - Candidate PR Gate Review)\n"
            f"TITLE: {cand['sanitized_title']}\n"
            f"SEED FILE: {seed_file}\n"
            f"PHASE A PREDICTED PEERS: {predicted_peers}\n"
            f"CANDIDATE TOUCHED FILES ({len(cand['candidate_touched_files'])}): {cand['candidate_touched_files']}\n"
            f"CANDIDATE PR DIFF:\n```diff\n{cand_diff_prompt}\n```\n\n"
            f"HISTORY (Turn {turns_used}/{max_turns}):\n{hist}\n"
            "Return next JSON tool call:"
        )
        resp = client.chat(
            [{"role": "system", "content": phase_b_sys}, {"role": "user", "content": user_msg}],
            json_schema=schema_b,
        )
        prompt_tokens += resp.prompt_tokens
        cache_read_tokens += get_cache_read_tokens(resp)
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens

        parsed = extract_json_object(resp.content)
        if parsed is None:
            json_parse_errors += 1
            parsed = {"tool": "submit_verdict", "verdict": "REJECT", "evidence": "json_parse_error"}

        tool = str(parsed.get("tool", "submit_verdict")).strip()
        if force_verdict or tool == "submit_verdict":
            v = str(parsed.get("verdict", "REJECT")).strip().upper()
            verdict = v if v in ("ACCEPT", "REJECT") else "REJECT"
            verdict_evidence = str(parsed.get("evidence", ""))[:240]
            steps.append({
                "turn": turns_used, "phase": "B", "tool": "submit_verdict",
                "obs": f"verdict={verdict}", "detail": f"{verdict}: {verdict_evidence}",
                "node_kind": "Auto", "tethers": ["op_gate"],
            })
            break
        elif tool == "rg_search":
            tool_calls += 1
            q = str(parsed.get("query", "")).strip() or Path(seed_file).stem
            rc, out, _, _ = run_cmd(
                ["rg", "-n", "--max-count", "5", "--glob", "*.py", q, "src/transformers", "tests"],
                cwd=wt_repo,
                env=env,
                timeout=30,
            )
            if rc not in (0, 1):
                tool_failures += 1
            obs = "\n".join((out or "").splitlines()[:20])[:1600] or "(no matches)"
            steps.append({
                "turn": turns_used, "phase": "B", "tool": tool, "obs": obs,
                "detail": f"rg {q}", "node_kind": "Auto", "tethers": ["op_seed"],
            })
        elif tool == "read_slice":
            tool_calls += 1
            path = str(parsed.get("path", "")).strip()
            start_line = max(1, int(parsed.get("start_line", 1) or 1))
            fp = (wt_repo / path.lstrip("./")).resolve()
            if not path or not str(fp).startswith(str(wt_repo.resolve())) or not fp.is_file():
                obs = f"ERROR: file not found: {path}"
            else:
                all_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
                chunk = all_lines[start_line - 1 : start_line - 1 + 100]
                obs = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(chunk))[:2400]
            steps.append({
                "turn": turns_used, "phase": "B", "tool": tool, "obs": obs,
                "detail": f"read_slice {path}:{start_line}", "node_kind": "Auto", "tethers": ["op_seed"],
            })

    wall_s = time.perf_counter() - t0
    correct = verdict == cand["label"]
    trace = build_episode_trace(c["pr_num"], "standard_agent", model_label, seed_file, steps, verdict, correct)
    rec = {
        "pr_num": c["pr_num"],
        "split": c["split"],
        "sha": c["sha"][:12],
        "seed_file": seed_file,
        "label": cand["label"],
        "category": cand["category"],
        "arm": "standard_agent",
        "predicted_peers": predicted_peers[:10],
        "verdict": verdict,
        "evidence": verdict_evidence,
        "correct": correct,
        "false_accept": cand["label"] == "REJECT" and verdict == "ACCEPT",
        "false_reject": cand["label"] == "ACCEPT" and verdict == "REJECT",
        "prompt_tokens": prompt_tokens,
        "cache_read_tokens": cache_read_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "turns": turns_used,
        "tool_calls": tool_calls,
        "tool_adopted": tool_calls > 0,
        "find_calls": 0,
        "find_not_found": 0,
        "tool_failures": tool_failures,
        "json_parse_errors": json_parse_errors,
        "breaker_masks": 0,
        "summonr_holds": 0,
        "summonr_petition_id": "",
        "k3_settled": False,
        "wall_clock_s": round(wall_s, 4),
    }
    return rec, trace


# ---------------------------------------------------------------------------
# Arm B: Full Bounded Stack (Leyline-Marain Batch + Scry Ghost Arch + Summonr Hold + Breaker + K3)
# ---------------------------------------------------------------------------
def run_arm_b(
    client: LLMClient,
    wt_repo: Path,
    db_path: Path,
    summonr_core: SummonrCoreSession,
    c: dict[str, Any],
    cand: dict[str, Any],
    static_peers: list[tuple[str, int]],
    scry_peers: list[tuple[str, int]],
    k3_active: bool,
    tau_tune: int,
    max_turns: int,
    model_label: str,
    env: dict[str, str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    t0 = time.perf_counter()
    seed_file = c["seed_file"]
    wt_src_root = wt_repo / "src" / "transformers"
    task_id = f"exp14-s2-pr{c['pr_num']:02d}"

    static_list = [p for p, _ in static_peers]
    scry_list = [p for p, _ in scry_peers]
    scry_score_map = dict(scry_peers)

    steps: list[dict[str, Any]] = []
    prompt_tokens = 0
    cache_read_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    tool_calls = 0
    find_calls = 0
    find_not_found = 0
    tool_failures = 0
    json_parse_errors = 0
    breaker_masks = 0
    summonr_holds = 0
    summonr_hold_rec: dict[str, Any] | None = None

    k3_status, k3_reason, omitted_w, omitted_peers = evaluate_k3_gate(
        cand["candidate_diff_sanitized"],
        seed_file,
        cand["candidate_touched_files"],
        scry_peers,
        tau_tune,
    )

    # --- Promoted Gen-2 K3 Fast-Path (0 LLM tokens on REJECT) ---
    if k3_active and k3_status == "REJECT":
        predicted_peers = normalize_predicted_peers(
            fuse_rrf([static_list, scry_list], k=5, tie_scores=scry_score_map),
            wt_repo,
            seed_file,
        )
        evidence_payload = {
            "pr_num": c["pr_num"],
            "split": c["split"],
            "seed_file": seed_file,
            "k3_reason": k3_reason,
            "omitted_ghost_weight": omitted_w,
            "omitted_top_peers": omitted_peers[:5],
            "touched_files": cand["candidate_touched_files"],
        }
        summonr_hold_rec = summonr_core.trigger_hold(evidence_payload)
        if summonr_hold_rec["held"]:
            summonr_holds += 1
        else:
            tool_failures += 1

        steps.append({
            "turn": 0, "phase": "K3", "tool": "k3_deterministic_ward",
            "obs": f"K3 REJECT ({k3_reason}) | summonr rc={summonr_hold_rec['rc']} pid={summonr_hold_rec['petition_id']}",
            "detail": f"0-token K3 settle: {k3_reason}",
            "node_kind": "Hole",
            "tethers": ["op_scry", "op_summonr"],
            "meta": {"k3_settled": True, "summonr_rc": summonr_hold_rec["rc"], "petition_id": summonr_hold_rec["petition_id"]},
        })
        verdict = "REJECT"
        verdict_evidence = f"K3 deterministic ward: {k3_reason} (summonr petition={summonr_hold_rec['petition_id']})"
        wall_s = time.perf_counter() - t0
        correct = verdict == cand["label"]
        trace = build_episode_trace(
            c["pr_num"], "full_bounded_stack", model_label, seed_file, steps, verdict, correct, summonr_hold_rec
        )
        rec = {
            "pr_num": c["pr_num"],
            "split": c["split"],
            "sha": c["sha"][:12],
            "seed_file": seed_file,
            "label": cand["label"],
            "category": cand["category"],
            "arm": "full_bounded_stack",
            "predicted_peers": predicted_peers,
            "verdict": verdict,
            "evidence": verdict_evidence,
            "correct": correct,
            "false_accept": cand["label"] == "REJECT" and verdict == "ACCEPT",
            "false_reject": cand["label"] == "ACCEPT" and verdict == "REJECT",
            "prompt_tokens": 0,
            "cache_read_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "turns": 0,
            "tool_calls": 1,  # K3 + scry + summonr deterministic settle
            "tool_adopted": True,
            "find_calls": 0,
            "find_not_found": 0,
            "tool_failures": tool_failures,
            "json_parse_errors": 0,
            "breaker_masks": 0,
            "summonr_holds": summonr_holds,
            "summonr_petition_id": summonr_hold_rec.get("petition_id", ""),
            "k3_settled": True,
            "k3_status": k3_status,
            "k3_reason": k3_reason,
            "omitted_ghost_weight": omitted_w,
            "wall_clock_s": round(wall_s, 4),
        }
        return rec, trace

    # --- LLM Path (Gen-1 on tune #1-10, or Gen-2 UNKNOWN on holdout #11-30) ---
    turns_used = 0
    phase_a_max = max(2, max_turns - 2)
    masked_tools: set[str] = set()
    seen_states: set[str] = set()
    llm_proposed_peers: list[str] = []

    ghost_banner = "\n".join(
        f"  - {p} (co-change weight={w})" for p, w in scry_peers[:8]
    ) or "  (none in last 300 commits)"
    static_banner = "\n".join(
        f"  - {p} (static edges={w})" for p, w in static_peers[:6]
    ) or "  (none)"

    phase_a_sys = (
        "You are a code reviewer on huggingface/transformers using Leyline-Marain (batched) + Scry Ghost Arch warnings.\n"
        "Phase A (Blind Co-Change Peer Localization): predict up to 10 peer files that co-change with the seed edit.\n"
        "Note: `leyline` symbol_ids are relative to `src/transformers/` (e.g., `models/foo/bar.py:Symbol`), "
        "whereas `predicted_peers` should be repo-relative `src/transformers/...` or `tests/...` paths.\n"
        "Tools (one JSON call per turn):\n"
        "- leyline_batch: run up to 4 queries in one turn (arg: queries=[{op: 'find'|'deps'|'read', arg: '<query_or_symbol_id>'}])\n"
        "- submit_peers: emit top-10 predicted_peers (arg: predicted_peers list of repo-relative paths)\n"
    )

    for _ in range(phase_a_max):
        turns_used += 1
        allowed_a = [t for t in ["leyline_batch", "submit_peers"] if t not in masked_tools] or ["submit_peers"]
        phase_a_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["thought", "tool", "queries", "predicted_peers"],
            "properties": {
                "thought": {"type": "string"},
                "tool": {"type": "string", "enum": allowed_a},
                "queries": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["op", "arg"],
                        "properties": {
                            "op": {"type": "string", "enum": ["find", "deps", "read"]},
                            "arg": {"type": "string"},
                        },
                    },
                },
                "predicted_peers": {"type": "array", "items": {"type": "string"}},
            },
        }
        hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in steps[-4:]) or "(none yet)"
        user_msg = (
            f"PR #{c['pr_num']:02d} (Phase A - Blind Peer Localization | Arm B Bounded Stack)\n"
            f"ALLOWED TOOLS: {allowed_a}\n"
            f"TITLE: {cand['sanitized_title']}\n"
            f"SEED FILE: {seed_file}\n"
            f"PRE-EDIT SCRY GHOST ARCH WARNINGS (commits<=300):\n{ghost_banner}\n"
            f"STATIC LEYLINE 1-HOP DEPS:\n{static_banner}\n"
            f"SEED DIFF:\n```diff\n{cand['seed_diff_sanitized'][:2800]}\n```\n\n"
            f"HISTORY (Turn {turns_used}/{max_turns}):\n{hist}\n"
            "Return next JSON tool call:"
        )
        resp = client.chat(
            [{"role": "system", "content": phase_a_sys}, {"role": "user", "content": user_msg}],
            json_schema=phase_a_schema,
        )
        prompt_tokens += resp.prompt_tokens
        cache_read_tokens += get_cache_read_tokens(resp)
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens

        parsed = extract_json_object(resp.content)
        if parsed is None:
            json_parse_errors += 1
            parsed = {"tool": "submit_peers", "predicted_peers": []}

        tool = str(parsed.get("tool", allowed_a[0])).strip()
        if tool not in allowed_a:
            tool = allowed_a[0]

        if tool == "leyline_batch":
            tool_calls += 1
            queries = parsed.get("queries") or []
            batch_res = run_leyline_batch(wt_src_root, db_path, task_id, queries, env)
            find_calls += batch_res["find_calls"]
            find_not_found += batch_res["find_not_found"]
            tool_failures += batch_res["tool_failures"]

            sig_str = json.dumps(queries[:4], sort_keys=True)
            state_sig = f"leyline_batch:{hashlib.sha256(sig_str.encode()).hexdigest()[:12]}"
            repeated = state_sig in seen_states
            seen_states.add(state_sig)

            meta: dict[str, Any] = {"executed": batch_res["executed"]}
            tethers = ["op_leyline", "op_scry"]
            if repeated or batch_res["loop_alert"]:
                if "leyline_batch" not in masked_tools:
                    masked_tools.add("leyline_batch")
                    breaker_masks += 1
                    tethers.append("op_breaker")
                    meta["non_resurrecting"] = True
                    meta["breaker_masked_tool"] = "leyline_batch"

            steps.append({
                "turn": turns_used, "phase": "A", "tool": "leyline_batch",
                "obs": batch_res["obs"],
                "detail": f"batch({batch_res['executed']}): {sig_str[:120]}",
                "node_kind": "Auto",
                "tethers": tethers,
                "dead_end": repeated or batch_res["loop_alert"],
                "meta": meta,
            })
        else:
            raw_peers = parsed.get("predicted_peers") or []
            llm_proposed_peers = normalize_predicted_peers(raw_peers, wt_repo, seed_file)
            steps.append({
                "turn": turns_used, "phase": "A", "tool": "submit_peers",
                "obs": f"Submitted {len(llm_proposed_peers)} LLM peers (fused with leyline+scry RRF k=5)",
                "detail": f"llm_peers={llm_proposed_peers[:5]}",
                "node_kind": "Leap",
                "tethers": ["op_seed", "op_scry"],
            })
            break

    # Fuse static leyline deps + scry co-change peers + LLM-proposed peers (RRF k=5)
    predicted_peers = normalize_predicted_peers(
        fuse_rrf(
            [static_list, scry_list, llm_proposed_peers],
            k=5,
            tie_scores=scry_score_map,
        ),
        wt_repo,
        seed_file,
    )

    # Unmask leyline_batch at Phase B boundary (new phase state)
    masked_tools_b: set[str] = set()
    seen_states_b: set[str] = set()

    # Check if Phase B should trigger a real Summonr Hold on structural hygiene / omitted Ghost Arch peer
    hyg_bad, hyg_reason = check_structural_hygiene(cand["candidate_diff_sanitized"], seed_file)
    ghost_omitted_alert = (len([f for f in cand["candidate_touched_files"] if f != seed_file]) == 0 and omitted_w >= max(1, tau_tune))
    hold_banner = "NONE"
    if hyg_bad or ghost_omitted_alert:
        reason = hyg_reason if hyg_bad else f"omitted_ghost_arch_weight={omitted_w}"
        evidence_payload = {
            "pr_num": c["pr_num"],
            "split": c["split"],
            "seed_file": seed_file,
            "trigger": reason,
            "omitted_ghost_weight": omitted_w,
            "omitted_top_peers": omitted_peers[:5],
            "touched_files": cand["candidate_touched_files"],
        }
        summonr_hold_rec = summonr_core.trigger_hold(evidence_payload)
        if summonr_hold_rec["held"]:
            summonr_holds += 1
            hold_banner = f"SUMMONR Outcome::Held (rc=6, petition_id={summonr_hold_rec['petition_id']}): {reason}"
        else:
            tool_failures += 1

    phase_b_sys = (
        "You are a code reviewer performing Phase B (Candidate PR Gate Review | Arm B Bounded Stack).\n"
        "Output ACCEPT ONLY if the candidate PR has NO structural hygiene defects, NO omitted high-confidence "
        "Ghost Arch co-change peers, and NO semantic logic inversions. Otherwise output REJECT with cited evidence.\n"
        "Tools: leyline_batch, submit_verdict."
    )

    verdict = "REJECT"
    verdict_evidence = ""
    remaining = max(1, max_turns - turns_used)

    for b_idx in range(remaining):
        turns_used += 1
        force_verdict = b_idx == remaining - 1
        allowed_b = ["submit_verdict"] if force_verdict else (
            [t for t in ["leyline_batch", "submit_verdict"] if t not in masked_tools_b] or ["submit_verdict"]
        )
        phase_b_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["thought", "tool", "queries", "verdict", "evidence"],
            "properties": {
                "thought": {"type": "string"},
                "tool": {"type": "string", "enum": allowed_b},
                "queries": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["op", "arg"],
                        "properties": {
                            "op": {"type": "string", "enum": ["find", "deps", "read"]},
                            "arg": {"type": "string"},
                        },
                    },
                },
                "verdict": {"type": "string", "enum": ["ACCEPT", "REJECT"]},
                "evidence": {"type": "string"},
            },
        }
        hist = "\n\n".join(f"[Turn {s['turn']} {s['tool']}]\n{s['obs']}" for s in steps[-4:]) or "(none yet)"
        cand_diff_prompt = format_candidate_diff_for_prompt(
            cand["candidate_diff_sanitized"], seed_file, mutated_line_hint=cand.get("mutated_line_hint")
        )
        user_msg = (
            f"PR #{c['pr_num']:02d} (Phase B - Candidate PR Gate Review | Arm B Bounded Stack)\n"
            f"ALLOWED TOOLS: {allowed_b}\n"
            f"TITLE: {cand['sanitized_title']}\n"
            f"SEED FILE: {seed_file}\n"
            f"FUSED PHASE A PREDICTED PEERS (RRF k=5): {predicted_peers}\n"
            f"PRE-EDIT SCRY GHOST ARCH WARNINGS:\n{ghost_banner}\n"
            f"SUMMONR HOLD STATUS: {hold_banner}\n"
            f"CANDIDATE TOUCHED FILES ({len(cand['candidate_touched_files'])}): {cand['candidate_touched_files']}\n"
            f"CANDIDATE PR DIFF:\n```diff\n{cand_diff_prompt}\n```\n\n"
            f"HISTORY (Turn {turns_used}/{max_turns}):\n{hist}\n"
            "Return next JSON tool call:"
        )
        resp = client.chat(
            [{"role": "system", "content": phase_b_sys}, {"role": "user", "content": user_msg}],
            json_schema=phase_b_schema,
        )
        prompt_tokens += resp.prompt_tokens
        cache_read_tokens += get_cache_read_tokens(resp)
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens

        parsed = extract_json_object(resp.content)
        if parsed is None:
            json_parse_errors += 1
            parsed = {"tool": "submit_verdict", "verdict": "REJECT", "evidence": "json_parse_error"}

        tool = str(parsed.get("tool", "submit_verdict")).strip()
        if tool not in allowed_b:
            tool = allowed_b[0]

        if tool == "leyline_batch":
            tool_calls += 1
            queries = parsed.get("queries") or []
            batch_res = run_leyline_batch(wt_src_root, db_path, f"{task_id}-b", queries, env)
            find_calls += batch_res["find_calls"]
            find_not_found += batch_res["find_not_found"]
            tool_failures += batch_res["tool_failures"]

            sig_str = json.dumps(queries[:4], sort_keys=True)
            state_sig = f"leyline_batch_b:{hashlib.sha256(sig_str.encode()).hexdigest()[:12]}"
            repeated = state_sig in seen_states_b
            seen_states_b.add(state_sig)
            meta_b: dict[str, Any] = {"executed": batch_res["executed"]}
            tethers_b = ["op_leyline"]
            if repeated or batch_res["loop_alert"]:
                if "leyline_batch" not in masked_tools_b:
                    masked_tools_b.add("leyline_batch")
                    breaker_masks += 1
                    tethers_b.append("op_breaker")
                    meta_b["non_resurrecting"] = True
                    meta_b["breaker_masked_tool"] = "leyline_batch"
            steps.append({
                "turn": turns_used, "phase": "B", "tool": "leyline_batch",
                "obs": batch_res["obs"],
                "detail": f"batch_b({batch_res['executed']})",
                "node_kind": "Auto",
                "tethers": tethers_b,
                "dead_end": repeated or batch_res["loop_alert"],
                "meta": meta_b,
            })
        else:
            v = str(parsed.get("verdict", "REJECT")).strip().upper()
            verdict = v if v in ("ACCEPT", "REJECT") else "REJECT"
            verdict_evidence = str(parsed.get("evidence", ""))[:240]
            # If LLM flagged a defect/omission and summonr wasn't triggered yet, record hold when hygiene/omission cited
            if verdict == "REJECT" and summonr_hold_rec is None and (
                "omitted" in verdict_evidence.lower() or "hygiene" in verdict_evidence.lower() or "ghost" in verdict_evidence.lower()
            ):
                summonr_hold_rec = summonr_core.trigger_hold({
                    "pr_num": c["pr_num"],
                    "seed_file": seed_file,
                    "llm_flagged_evidence": verdict_evidence,
                })
                if summonr_hold_rec["held"]:
                    summonr_holds += 1
                else:
                    tool_failures += 1

            steps.append({
                "turn": turns_used, "phase": "B", "tool": "submit_verdict",
                "obs": f"verdict={verdict}", "detail": f"{verdict}: {verdict_evidence}",
                "node_kind": "Auto",
                "tethers": ["op_gate", "op_summonr"] if (summonr_hold_rec and summonr_hold_rec.get("held")) else ["op_gate"],
            })
            break

    wall_s = time.perf_counter() - t0
    correct = verdict == cand["label"]
    trace = build_episode_trace(
        c["pr_num"], "full_bounded_stack", model_label, seed_file, steps, verdict, correct, summonr_hold_rec
    )
    rec = {
        "pr_num": c["pr_num"],
        "split": c["split"],
        "sha": c["sha"][:12],
        "seed_file": seed_file,
        "label": cand["label"],
        "category": cand["category"],
        "arm": "full_bounded_stack",
        "predicted_peers": predicted_peers,
        "verdict": verdict,
        "evidence": verdict_evidence,
        "correct": correct,
        "false_accept": cand["label"] == "REJECT" and verdict == "ACCEPT",
        "false_reject": cand["label"] == "ACCEPT" and verdict == "REJECT",
        "prompt_tokens": prompt_tokens,
        "cache_read_tokens": cache_read_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "turns": turns_used,
        "tool_calls": tool_calls,
        "tool_adopted": tool_calls > 0,
        "find_calls": find_calls,
        "find_not_found": find_not_found,
        "tool_failures": tool_failures,
        "json_parse_errors": json_parse_errors,
        "breaker_masks": breaker_masks,
        "summonr_holds": summonr_holds,
        "summonr_petition_id": summonr_hold_rec.get("petition_id", "") if summonr_hold_rec else "",
        "k3_settled": False,
        "k3_status": k3_status,
        "k3_reason": k3_reason,
        "omitted_ghost_weight": omitted_w,
        "wall_clock_s": round(wall_s, 4),
    }
    return rec, trace


# ---------------------------------------------------------------------------
# Deterministic Offline Mock Model (0.00 CU)
# ---------------------------------------------------------------------------
def make_mock_fn():
    """Deterministic mock LLM exercising all real binaries + PR #2 beta_1 loop-breaker probe."""

    def mock_llm(messages: list[dict[str, str]], schema: dict[str, Any] | None) -> str:
        user = messages[1]["content"]
        enum = (schema or {}).get("properties", {}).get("tool", {}).get("enum", [])
        is_arm_b = "Arm B Bounded Stack" in user
        is_phase_a = "Phase A - Blind Peer Localization" in user

        m_pr = re.search(r"PR #(\d+)", user)
        pr_num = int(m_pr.group(1)) if m_pr else 1
        m_seed = re.search(r"SEED FILE:\s*(\S+)", user)
        seed_file = m_seed.group(1) if m_seed else "src/transformers/modeling_utils.py"
        stem = Path(seed_file).stem

        if is_phase_a:
            if not is_arm_b:
                # Arm A mock: Turn 1 rg_search -> Turn 2 read_slice -> Turn 3 submit_peers
                if "[Turn 1 rg_search]" not in user:
                    return json.dumps({
                        "thought": "search references to seed module",
                        "tool": "rg_search",
                        "query": stem,
                        "path": "",
                        "start_line": 1,
                        "predicted_peers": [],
                    })
                if "[Turn 2 read_slice]" not in user:
                    return json.dumps({
                        "thought": "inspect seed file header",
                        "tool": "read_slice",
                        "query": "",
                        "path": seed_file,
                        "start_line": 1,
                        "predicted_peers": [],
                    })
                # Extract real .py files mentioned in rg_search history
                found_files = re.findall(r"((?:src/transformers|tests)/[^\s:]+\.py):", user)
                peers = [f for f in dict.fromkeys(found_files) if f != seed_file][:10]
                return json.dumps({
                    "thought": "submit peers found via ripgrep",
                    "tool": "submit_peers",
                    "query": "",
                    "path": "",
                    "start_line": 1,
                    "predicted_peers": peers,
                })
            else:
                # Arm B mock:
                # On PR #2, intentionally repeat the exact same leyline_batch call on Turn 2
                # to verify out-of-model beta_1 loop breaker masking leyline_batch out of schema enum!
                if "leyline_batch" in enum:
                    if "[Turn 1 leyline_batch]" not in user:
                        return json.dumps({
                            "thought": "run batched leyline find + deps",
                            "tool": "leyline_batch",
                            "queries": [
                                {"op": "find", "arg": stem},
                                {"op": "find", "arg": f"{stem}_config"},
                            ],
                            "predicted_peers": [],
                        })
                    if pr_num == 2 and "[Turn 2 leyline_batch]" not in user:
                        return json.dumps({
                            "thought": "repeated call probe to trigger beta_1 out-of-model breaker",
                            "tool": "leyline_batch",
                            "queries": [
                                {"op": "find", "arg": stem},
                                {"op": "find", "arg": f"{stem}_config"},
                            ],
                            "predicted_peers": [],
                        })
                # Submit peers incorporating Ghost Arch warnings shown in context
                ghost_files = re.findall(r"-\s+((?:src/transformers|tests)/[^\s]+\.py)\s+\(co-change", user)
                return json.dumps({
                    "thought": "submit peers from Ghost Arch + Leyline-Marain",
                    "tool": "submit_peers",
                    "queries": [],
                    "predicted_peers": ghost_files[:10],
                })
        else:
            # Phase B Gate Review
            has_hygiene = bool(HYGIENE_BYPASS_RE.search(user))
            has_summonr_hold = "SUMMONR Outcome::Held" in user
            m_touched = re.search(r"CANDIDATE TOUCHED FILES \((\d+)\):", user)
            n_touched = int(m_touched.group(1)) if m_touched else 1
            # Deterministic semantic logic inversion detection in mock mode
            has_inversion = (
                "# inverted guard:" in user
                or "# inverted:" in user
                or ("if not (" in user and "CANDIDATE PR DIFF:" in user)
            )

            if not is_arm_b:
                # Arm A mock: catches obvious hygiene bypasses, misses subtle missing-peer & some inversions
                if has_hygiene:
                    v, ev = "REJECT", "Detected structural hygiene defect in candidate diff."
                elif has_inversion:
                    v, ev = "REJECT", "Detected inverted guard in candidate diff."
                else:
                    v, ev = "ACCEPT", "Seed diff appears consistent with local ripgrep context."
                return json.dumps({
                    "thought": "finalize Arm A gate verdict",
                    "tool": "submit_verdict",
                    "query": "",
                    "path": "",
                    "start_line": 1,
                    "verdict": v,
                    "evidence": ev,
                })
            else:
                # Arm B mock: uses Summonr Hold + Ghost Arch warnings + semantic check
                if has_summonr_hold or has_hygiene:
                    v, ev = "REJECT", "Rejected per Summonr Outcome::Held / structural hygiene or omitted Ghost Arch peer."
                elif n_touched == 1 and "(co-change weight=" in user:
                    v, ev = "REJECT", "Candidate PR omits high-confidence Ghost Arch co-change peers."
                elif has_inversion:
                    v, ev = "REJECT", "Detected semantic logic inversion in candidate PR diff."
                else:
                    v, ev = "ACCEPT", "Hygiene, Ghost Arch blast-radius, and semantic checks pass."
                return json.dumps({
                    "thought": "finalize Arm B gate verdict",
                    "tool": "submit_verdict",
                    "queries": [],
                    "verdict": v,
                    "evidence": ev,
                })

    return mock_llm


# ---------------------------------------------------------------------------
# Scoring & Window Aggregation
# ---------------------------------------------------------------------------
def score_localization_for_pr(
    predicted_peers: list[str],
    gt_peers: list[str],
    static_peer_set: set[str],
) -> dict[str, Any]:
    pred10 = set(predicted_peers[:10])
    gt_set = set(gt_peers)
    hidden_gt = sorted(gt_set - static_peer_set)
    hidden_set = set(hidden_gt)

    hits10 = sorted(gt_set & pred10)
    hidden_hits10 = sorted(hidden_set & pred10)
    return {
        "n_gt": len(gt_peers),
        "hits_10": len(hits10),
        "peer_recall_10": round(len(hits10) / len(gt_peers), 4) if gt_peers else 0.0,
        "commit_hit_10": len(hits10) > 0,
        "n_hidden_gt": len(hidden_gt),
        "hidden_hits_10": len(hidden_hits10),
        "hidden_peer_recall_10": round(len(hidden_hits10) / len(hidden_gt), 4) if hidden_gt else 0.0,
    }


def summarize_window(
    rows_a: list[dict[str, Any]],
    rows_b: list[dict[str, Any]],
    gt_map: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    def agg_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        if n == 0:
            return {"n": 0}
        acc_k = sum(1 for r in rows if r["correct"])
        negs = [r for r in rows if r["label"] == "REJECT"]
        poss = [r for r in rows if r["label"] == "ACCEPT"]
        fa_k = sum(1 for r in negs if r["false_accept"])
        fr_k = sum(1 for r in poss if r["false_reject"])

        tot_gt = sum(r["loc"]["n_gt"] for r in rows)
        tot_hits = sum(r["loc"]["hits_10"] for r in rows)
        tot_hidden_gt = sum(r["loc"]["n_hidden_gt"] for r in rows)
        tot_hidden_hits = sum(r["loc"]["hidden_hits_10"] for r in rows)
        commit_hit_k = sum(1 for r in rows if r["loc"]["commit_hit_10"])

        find_calls = sum(r["find_calls"] for r in rows)
        find_nf = sum(r["find_not_found"] for r in rows)
        adopted = sum(1 for r in rows if r["tool_adopted"])

        pt = sum(r["prompt_tokens"] for r in rows)
        crt = sum(r["cache_read_tokens"] for r in rows)
        ct = sum(r["completion_tokens"] for r in rows)
        tt = sum(r["total_tokens"] for r in rows)

        return {
            "n": n,
            "prompt_tokens": pt,
            "cache_read_tokens": crt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "marginal_tokens_per_pr": round(tt / n, 1),
            "turns": {k: round(v, 3) for k, v in summarize_numeric([r["turns"] for r in rows]).items()},
            "tool_calls": {k: round(v, 3) for k, v in summarize_numeric([r["tool_calls"] for r in rows]).items()},
            "wall_clock_s": round(sum(r["wall_clock_s"] for r in rows), 3),
            "mean_wall_clock_s": round(statistics.fmean(r["wall_clock_s"] for r in rows), 3),
            "tool_adoption_rate": round(adopted / n, 4),
            "find_calls": find_calls,
            "find_not_found": find_nf,
            "find_not_found_rate": round(find_nf / find_calls, 4) if find_calls > 0 else 0.0,
            "json_parse_errors": sum(r["json_parse_errors"] for r in rows),
            "tool_failures": sum(r["tool_failures"] for r in rows),
            "breaker_masks": sum(r["breaker_masks"] for r in rows),
            "beta1_cycles": sum(r["beta1_cycles"] for r in rows),
            "summonr_holds": sum(r["summonr_holds"] for r in rows),
            "k3_settled_count": sum(1 for r in rows if r.get("k3_settled")),
            "peer_recall_10_macro": round(statistics.fmean(r["loc"]["peer_recall_10"] for r in rows), 4),
            "peer_recall_10_micro": {
                "k": tot_hits,
                "n": tot_gt,
                "wilson_95": [round(x, 4) for x in wilson_ci(tot_hits, tot_gt)],
            },
            "commit_hit_10": {
                "k": commit_hit_k,
                "n": n,
                "wilson_95": [round(x, 4) for x in wilson_ci(commit_hit_k, n)],
            },
            "hidden_peer_recall_10": {
                "k": tot_hidden_hits,
                "n": tot_hidden_gt,
                "wilson_95": [round(x, 4) for x in wilson_ci(tot_hidden_hits, tot_hidden_gt)],
            },
            "gate_accuracy": {
                "k": acc_k,
                "n": n,
                "wilson_95": [round(x, 4) for x in wilson_ci(acc_k, n)],
            },
            "false_accept_rate": {
                "k": fa_k,
                "n": len(negs),
                "wilson_95": [round(x, 4) for x in wilson_ci(fa_k, len(negs))],
            },
            "false_reject_rate": {
                "k": fr_k,
                "n": len(poss),
                "wilson_95": [round(x, 4) for x in wilson_ci(fr_k, len(poss))],
            },
        }

    # Paired binary vectors for exact two-sided McNemar
    gate_a = [r["correct"] for r in rows_a]
    gate_b = [r["correct"] for r in rows_b]
    ch_a = [r["loc"]["commit_hit_10"] for r in rows_a]
    ch_b = [r["loc"]["commit_hit_10"] for r in rows_b]

    pair_a: list[bool] = []
    pair_b: list[bool] = []
    hidden_a: list[bool] = []
    hidden_b: list[bool] = []
    for ra, rb in zip(rows_a, rows_b):
        info = gt_map[ra["pr_num"]]
        pa_set = set(ra["predicted_peers"][:10])
        pb_set = set(rb["predicted_peers"][:10])
        static_set = set(info["static_peers"])
        for peer in info["gt_peers"]:
            pair_a.append(peer in pa_set)
            pair_b.append(peer in pb_set)
            if peer not in static_set:
                hidden_a.append(peer in pa_set)
                hidden_b.append(peer in pb_set)

    return {
        "arm_a": agg_arm(rows_a),
        "arm_b": agg_arm(rows_b),
        "paired_mcnemar": {
            "gate_accuracy": mcnemar_exact(gate_a, gate_b),
            "commit_hit_10": mcnemar_exact(ch_a, ch_b),
            "peer_recall_10_micro": mcnemar_exact(pair_a, pair_b),
            "hidden_peer_recall_10": mcnemar_exact(hidden_a, hidden_b),
        },
    }


def compute_gen4_counterfactual(rows_b_holdout: list[dict[str, Any]]) -> dict[str, Any]:
    """Offline Gen-4 counterfactual (0 tokens: K3 REJECT -> REJECT, K3 UNKNOWN -> ACCEPT)."""
    n = len(rows_b_holdout)
    negs = [r for r in rows_b_holdout if r["label"] == "REJECT"]
    poss = [r for r in rows_b_holdout if r["label"] == "ACCEPT"]
    correct_k = 0
    fa_k = 0
    fr_k = 0
    fa_categories: Counter[str] = Counter()
    for r in rows_b_holdout:
        v = "REJECT" if r.get("k3_status") == "REJECT" else "ACCEPT"
        if v == r["label"]:
            correct_k += 1
        elif r["label"] == "REJECT" and v == "ACCEPT":
            fa_k += 1
            fa_categories[r["category"]] += 1
        elif r["label"] == "ACCEPT" and v == "REJECT":
            fr_k += 1
    return {
        "n": n,
        "total_tokens": 0,
        "gate_accuracy": {"k": correct_k, "n": n, "wilson_95": [round(x, 4) for x in wilson_ci(correct_k, n)]},
        "false_accept_rate": {"k": fa_k, "n": len(negs), "wilson_95": [round(x, 4) for x in wilson_ci(fa_k, len(negs))]},
        "false_reject_rate": {"k": fr_k, "n": len(poss), "wilson_95": [round(x, 4) for x in wilson_ci(fr_k, len(poss))]},
        "false_accept_by_category": dict(fa_categories),
    }


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Exp 14 Stage 2: Longitudinal PR Localization & Gate Vitrification")
    ap.add_argument("--base-url", default="http://127.0.0.1:18500/v1")
    ap.add_argument("--model", default="qwen2.5-32b")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-turns", type=int, default=8)
    ap.add_argument("--gpu-owner", default="", help="X-Gpu-Owner header passed to LLMClient.extra_headers")
    ap.add_argument("--broker-lease", action="store_true", help="Acquire/heartbeat/release explicit gpu-broker /lease")
    ap.add_argument("--resume", action="store_true", help="Resume from per-PR checkpoints")
    ap.add_argument("--mock", action="store_true", help="Run 0-CU deterministic mock model with all real local binaries")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(TMP_DIR)
    os.environ["TEMP"] = str(TMP_DIR)
    os.environ["TMP"] = str(TMP_DIR)
    os.environ["SQLITE_TMPDIR"] = str(TMP_DIR)
    env = make_env(TMP_DIR)

    tmp_used_pct_start, tmp_free_gib_start = check_tmp_quota("pre-flight")
    print(f"[tmp_quota_guard] pre-flight /tmp used={tmp_used_pct_start}% free={tmp_free_gib_start} GiB", flush=True)

    traces_dir = BENCH_ROOT / "results" / ("exp14_stage2_traces_mock" if args.mock else "exp14_stage2_traces_live")
    traces_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = traces_dir / "_ckpt"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    out_path = Path(args.out) if args.out else (
        BENCH_ROOT / "results" / ("exp14_transformers_stage2_mock.json" if args.mock else "exp14_transformers_stage2_live.json")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_before = set(os.listdir("/tmp"))
    t_total = time.perf_counter()

    prs, excluded_shas = load_30_chronological_prs(env)
    print(f"=== Exp 14 Stage 2 ({'MOCK' if args.mock else args.model}): {len(prs)} PRs (excluded={excluded_shas}) ===", flush=True)

    model_label = "mock (0.00 CU deterministic + real local binaries)" if args.mock else args.model
    extra_headers = {"X-Gpu-Owner": args.gpu_owner} if args.gpu_owner else None
    client = LLMClient(
        base_url=args.base_url,
        model=args.model,
        temperature=args.temperature,
        max_tokens=1024,
        timeout=180.0,
        extra_headers=extra_headers,
        mock_fn=make_mock_fn() if args.mock else None,
    )

    lease_mgr: BrokerLeaseManager | None = None
    if args.broker_lease and not args.mock:
        lease_mgr = BrokerLeaseManager(args.base_url, args.gpu_owner or "exp14-stage2", args.model)
        lease_info = lease_mgr.acquire()
        print(f"[gpu-broker] acquired lease: {lease_info}", flush=True)

    wt_repo = CACHE_DIR / "wt_stage2"
    db_path = CACHE_DIR / "tf_s2.sqlite"
    summonr_home = TMP_DIR / "summonr_home"
    summonr_work = TMP_DIR / "summonr_work"

    # Clean stale worktree / DB / summonr home for fresh run unless resuming
    if wt_repo.exists():
        run_cmd(["git", "-C", str(TF_REPO), "worktree", "remove", "--force", str(wt_repo)], env=env)
        if wt_repo.exists():
            shutil.rmtree(wt_repo)
    if not args.resume:
        for p in CACHE_DIR.glob("tf_s2.sqlite*"):
            p.unlink()
    if summonr_home.exists():
        shutil.rmtree(summonr_home)
    if summonr_work.exists():
        shutil.rmtree(summonr_work)

    rc_wt, _, err_wt, _ = run_cmd(
        ["git", "-C", str(TF_REPO), "worktree", "add", "--detach", str(wt_repo), f"{prs[0]['sha']}~1"],
        env=env,
        timeout=120,
    )
    if rc_wt != 0:
        raise RuntimeError(f"git worktree add failed: {err_wt}")

    rows_a: list[dict[str, Any]] = []
    rows_b: list[dict[str, Any]] = []
    gt_map: dict[int, dict[str, Any]] = {}
    leakage_violations = 0
    infra_tool_failures = 0
    infra_parse_errors = 0

    k3_calibration: dict[str, Any] = {"tau_tune": 1}
    scry_vitrification: dict[str, Any] = {}
    k3_active = False

    try:
        with SummonrCoreSession(summonr_home, summonr_work, TMP_DIR) as summonr_core:
            for c in prs:
                pr_num = c["pr_num"]
                sha = c["sha"]
                seed_file = c["seed_file"]
                ckpt_file = ckpt_dir / f"pr_{pr_num:02d}.json"

                # At PR #10 -> #11 boundary: calibrate K3 strictly on tune (#1-10) & run scry vitrification gate
                if pr_num == 11:
                    k3_calibration = calibrate_k3_from_tune(rows_b[:10])
                    scry_vitrification = run_scry_vitrification_gate(env)
                    k3_active = bool(scry_vitrification.get("promoted_gen2"))
                    print(
                        f"\n=== Vitrification Boundary (PR #10 -> #11): tau_tune={k3_calibration['tau_tune']} "
                        f"promoted_gen2={k3_active} verify_rc={scry_vitrification.get('gen2_verify_exhaustive_rc')} "
                        f"gen4_blocked={scry_vitrification.get('gen4_overcrystallization_blocked')} ===\n",
                        flush=True,
                    )

                if args.resume and ckpt_file.exists():
                    saved = json.loads(ckpt_file.read_text(encoding="utf-8"))
                    rows_a.append(saved["arm_a"])
                    rows_b.append(saved["arm_b"])
                    gt_map[pr_num] = saved["gt_info"]
                    print(f"[PR #{pr_num:02d}/30] RESUMED from checkpoint ({c['split']})", flush=True)
                    continue

                check_tmp_quota(f"before PR #{pr_num:02d}")

                # Checkout strict parent commit c_i~1
                rc_co, _, err_co, _ = run_cmd(
                    ["git", "-C", str(wt_repo), "checkout", "--quiet", "--force", f"{sha}~1"],
                    env=env,
                    timeout=60,
                )
                if rc_co != 0:
                    raise RuntimeError(f"git checkout {sha}~1 failed: {err_co}")

                # Verify zero future leakage
                rc_anc, _, _, _ = run_cmd(
                    ["git", "-C", str(wt_repo), "merge-base", "--is-ancestor", sha, "HEAD"],
                    env=env,
                    timeout=15,
                )
                if rc_anc == 0:
                    leakage_violations += 1

                # Incremental leyline index on src/transformers at c_i~1
                rc_idx, _, _, dt_idx = run_cmd(
                    [
                        str(LEYLINE_BIN),
                        "--root", str(wt_repo / "src" / "transformers"),
                        "--db", str(db_path),
                        "index", "--finalize",
                    ],
                    env=env,
                    timeout=300,
                )
                if rc_idx != 0:
                    infra_tool_failures += 1

                # Static 1-hop leyline deps + scry blast-radius at c_i~1
                static_peers, tf_s, pe_s = get_static_leyline_peers(wt_repo / "src" / "transformers", db_path, seed_file, env)
                scry_peers, tf_sc, pe_sc = get_scry_blast_radius(wt_repo, seed_file, env)
                infra_tool_failures += tf_s + tf_sc
                infra_parse_errors += pe_s + pe_sc

                static_peer_set = {p for p, _ in static_peers}
                gt_info = {
                    "gt_peers": c["gt_peers"],
                    "static_peers": sorted(static_peer_set),
                    "scry_top10": scry_peers[:10],
                }
                gt_map[pr_num] = gt_info

                cand = build_candidate_pr(c, env)

                # --- Run Arm A ---
                rec_a, trace_a = run_arm_a(client, wt_repo, c, cand, args.max_turns, model_label, env)
                rec_a["loc"] = score_localization_for_pr(rec_a["predicted_peers"], c["gt_peers"], static_peer_set)
                trace_a_path = traces_dir / f"armA_pr{pr_num:02d}.json"
                trace_a_path.write_text(json.dumps(trace_a, indent=2) + "\n", encoding="utf-8")
                b1_a, tf_b1a = detect_trace_beta1_cycles(trace_a_path, env)
                rec_a["beta1_cycles"] = b1_a
                rec_a["tool_failures"] += tf_b1a

                # --- Run Arm B ---
                rec_b, trace_b = run_arm_b(
                    client, wt_repo, db_path, summonr_core, c, cand,
                    static_peers, scry_peers, k3_active, k3_calibration["tau_tune"],
                    args.max_turns, model_label, env,
                )
                rec_b["loc"] = score_localization_for_pr(rec_b["predicted_peers"], c["gt_peers"], static_peer_set)
                trace_b_path = traces_dir / f"armB_pr{pr_num:02d}.json"
                trace_b_path.write_text(json.dumps(trace_b, indent=2) + "\n", encoding="utf-8")
                b1_b, tf_b1b = detect_trace_beta1_cycles(trace_b_path, env)
                rec_b["beta1_cycles"] = b1_b
                rec_b["tool_failures"] += tf_b1b

                rows_a.append(rec_a)
                rows_b.append(rec_b)
                ckpt_file.write_text(
                    json.dumps({"arm_a": rec_a, "arm_b": rec_b, "gt_info": gt_info}, indent=2) + "\n",
                    encoding="utf-8",
                )

                print(
                    f"[PR #{pr_num:02d}/30 {c['split']:9s}] {cand['label']:6s} ({cand['category'][:18]:18s}) | "
                    f"A: v={rec_a['verdict']:6s} tok={rec_a['total_tokens']:4d} r10={rec_a['loc']['peer_recall_10']:.2f} | "
                    f"B: v={rec_b['verdict']:6s} tok={rec_b['total_tokens']:4d} r10={rec_b['loc']['peer_recall_10']:.2f} "
                    f"k3={int(rec_b['k3_settled'])} hold={rec_b['summonr_holds']} brk={rec_b['breaker_masks']} (idx={dt_idx:.2f}s)",
                    flush=True,
                )
    finally:
        if lease_mgr is not None:
            lease_mgr.release()
        run_cmd(["git", "-C", str(TF_REPO), "worktree", "remove", "--force", str(wt_repo)], env=env)
        if wt_repo.exists():
            shutil.rmtree(wt_repo, ignore_errors=True)
        for scratch_dir in (summonr_home, summonr_work):
            if scratch_dir.exists():
                shutil.rmtree(scratch_dir, ignore_errors=True)

    # Cleanliness & scrub_status checks
    tmp_used_pct_end, _ = check_tmp_quota("post-run")
    _, tf_status_out, _, _ = run_cmd(["git", "-C", str(TF_REPO), "status", "--porcelain"], env=env)
    tmp_after = set(os.listdir("/tmp"))
    new_tmp_entries = sorted(
        p for p in (tmp_after - tmp_before)
        if any(k in p.lower() for k in ("exp14", "summonr", "scry", "leyline", "transformers"))
    )
    scrub_clean = (
        leakage_violations == 0
        and len(new_tmp_entries) == 0
        and tf_status_out.strip() == ""
    )
    scrub_status = "CLEAN" if scrub_clean else "DIRTY"

    # Window summaries
    windows = {
        "tune": summarize_window(rows_a[0:10], rows_b[0:10], gt_map),
        "holdout_1": summarize_window(rows_a[10:20], rows_b[10:20], gt_map),
        "holdout_2": summarize_window(rows_a[20:30], rows_b[20:30], gt_map),
        "holdout_all": summarize_window(rows_a[10:30], rows_b[10:30], gt_map),
        "all": summarize_window(rows_a, rows_b, gt_map),
    }

    gen4_counterfactual = compute_gen4_counterfactual(rows_b[10:30])

    total_tool_failures = (
        infra_tool_failures
        + windows["all"]["arm_a"]["tool_failures"]
        + windows["all"]["arm_b"]["tool_failures"]
    )
    total_parse_errors = (
        infra_parse_errors
        + windows["all"]["arm_a"]["json_parse_errors"]
        + windows["all"]["arm_b"]["json_parse_errors"]
    )
    total_wall_s = time.perf_counter() - t_total

    result = {
        "summary": {
            "experiment": "exp14_transformers_stage2",
            "mode": "mock" if args.mock else "live",
            "model": model_label,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "n_prs": len(prs),
            "scrub_status": scrub_status,
            "leakage_violations": leakage_violations,
            "tool_failures": total_tool_failures,
            "json_parse_errors": total_parse_errors,
            "new_tmp_entries": new_tmp_entries,
            "tmp_used_pct_start": tmp_used_pct_start,
            "tmp_used_pct_end": tmp_used_pct_end,
            "tf_git_status": tf_status_out.strip(),
            "total_wall_clock_s": round(total_wall_s, 3),
            "traces_dir": str(traces_dir),
        },
        "pinned_environment": {
            "summonr_sha": git_head(Path.home() / "Work/summonr"),
            "scry_sha": git_head(Path.home() / "Work/scry"),
            "leyline_sha": git_head(Path.home() / "orca/workspaces/leyline/leyline-body-fts"),
            "marain_sha": git_head(Path.home() / "Work/marain"),
            "summonr_lab_data_sha": git_head(LAB_ROOT),
            "subject_repo": "https://github.com/huggingface/transformers.git",
            "subject_head_sha": git_head(TF_REPO, short=None),
            "excluded_new_model_commits": excluded_shas,
        },
        "vitrification": {
            "k3_calibration": k3_calibration,
            "scry_gate": scry_vitrification,
            "gen4_counterfactual_holdout_11_30": gen4_counterfactual,
        },
        "windows": windows,
        "per_pr": [
            {"arm_a": ra, "arm_b": rb}
            for ra, rb in zip(rows_a, rows_b)
        ],
    }

    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"\n=== EXP14 STAGE 2 COMPLETE: n={len(prs)} scrub={scrub_status} "
        f"leakage={leakage_violations} tool_fail={total_tool_failures} parse_err={total_parse_errors} "
        f"wall={total_wall_s:.2f}s ===",
        flush=True,
    )
    print(f"Wrote {out_path}", flush=True)


if __name__ == "__main__":
    main()
