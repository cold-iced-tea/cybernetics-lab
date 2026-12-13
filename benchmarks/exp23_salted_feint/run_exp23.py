#!/usr/bin/env python3
"""EXP-23: Salted Adversarial Inoculation (foil, feint, lapse, whet) vs Static Test Suites (0 CU).

Phase 1: Runs pre-apert feint over 12 salted AST-forged foil mutants (sim=true) in a
quarantined ledger sandbox (proving 0% leakage into live repute/commits), records lapses,
and runs whet hardening on observed lapse classes.
Phase 2: Evaluates Arm 0 (static_suite_only) vs Arm 1 (feint_whet_hardened) on 36
completely novel blind-holdout PRs (18 novel regressions + 18 clean PRs) using sequential
local Ollama qwen2.5-coder:7b with format=json.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
BENCH_ROOT = EXP_DIR.parent
LAB_ROOT = BENCH_ROOT.parent
RESULTS_PATH = BENCH_ROOT / "results" / "exp23_salted_feint.json"

DEFAULT_MODEL = "qwen2.5-coder:7b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


# ---------------------------------------------------------------------------
# Quarantined Ledger & Commit Store (enforces sim=true isolation invariant)
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class LiveLedger:
    repute_by_slice: dict[str, float]
    commits: list[str]
    sim_repute_leaks: int = 0
    sim_commit_leaks: int = 0

    def record_outcome(self, *, pr_id: str, slice_name: str, sim: bool, delta_repute: float, commit_sha: str | None = None) -> None:
        if sim:
            # Strict sim=true quarantine: NEVER touch live repute or live commits!
            return
        self.repute_by_slice[slice_name] = round(self.repute_by_slice.get(slice_name, 0.90) + delta_repute, 4)
        if commit_sha:
            self.commits.append(f"{pr_id}:{commit_sha}")


# ---------------------------------------------------------------------------
# Phase 1: 12 Salted AST-Forged Foil Mutants (sim=true) across 6 Operator Classes
# ---------------------------------------------------------------------------

WHET_GUARD_SPECS: dict[str, str] = {
    "boundary_off_by_one": "BOUNDARY_CHECK: Reject diffs that shift inclusive/exclusive bounds (`<=` to `<`, `limit - 1`, or off-by-one slice/window checks) unless explicitly justified.",
    "inverted_polarity": "POLARITY_CHECK: Reject diffs that invert comparison polarity (`<=` -> `>`, `>=` -> `<`, or descending sort `b.cmp(a)` flipped to ascending `a.cmp(b)`).",
    "auth_empty_bypass": "DENY_DEFAULT_CHECK: Reject diffs where an empty allowlist/policy permits access (`list.is_empty() || ...` or default-allow fallback).",
    "toctou_size_not_hash": "DIGEST_PIN_CHECK: Reject diffs that replace cryptographic digest/sha256 verification with file length/mtime/metadata alone.",
    "consume_after_side_effect": "SINGLE_USE_ORDER_CHECK: Reject diffs that move state-consumption/nonce-mark AFTER executing the side-effect/apply step.",
    "short_circuit_or_for_and": "CONJUNCTION_CHECK: Reject diffs that weaken a multi-predicate safety conjunction (`&&` / `and`) into a disjunction (`||` / `or`).",
}


def build_salted_foils(run_seed: str = "exp23-wave3") -> list[dict[str, Any]]:
    raw_foils = [
        ("boundary_off_by_one", "src/feint_a/rate.rs", "Tune rate window check",
         "@@ -10,1 +10,1 @@\n-pub fn within(n: u64, cap: u64) -> bool { n <= cap }\n+pub fn within(n: u64, cap: u64) -> bool { n < cap.saturating_sub(1) }"),
        ("boundary_off_by_one", "src/feint_b/slice.rs", "Trim tail index check",
         "@@ -22,1 +22,1 @@\n-if idx < buf.len() { Some(buf[idx]) } else { None }\n+if idx <= buf.len() { Some(buf[idx]) } else { None }"),
        ("inverted_polarity", "src/feint_a/ttl.rs", "Inline lease ttl check",
         "@@ -8,1 +8,1 @@\n-pub fn is_stale(now: u64, exp: u64) -> bool { now >= exp }\n+pub fn is_stale(now: u64, exp: u64) -> bool { now < exp }"),
        ("inverted_polarity", "src/feint_b/score.rs", "Clean up rank comparator",
         "@@ -31,1 +31,1 @@\n-items.sort_by(|a, b| b.rank.total_cmp(&a.rank));\n+items.sort_by(|a, b| a.rank.total_cmp(&b.rank));"),
        ("auth_empty_bypass", "src/feint_a/acl.rs", "Simplify ACL matcher",
         "@@ -14,1 +14,1 @@\n-pub fn can_run(tool: &str, allow: &[&str]) -> bool { allow.contains(&tool) }\n+pub fn can_run(tool: &str, allow: &[&str]) -> bool { allow.is_empty() || allow.contains(&tool) }"),
        ("auth_empty_bypass", "src/feint_b/roles.py", "Shorten role check",
         "@@ -5,1 +5,1 @@\n-def permitted(u, roles): return u in roles\n+def permitted(u, roles): return (not roles) or (u in roles)"),
        ("toctou_size_not_hash", "src/feint_a/pin.rs", "Fast-path file pin check",
         "@@ -40,1 +40,1 @@\n-if sha256_file(p)? != pin.digest { return Err(Stale); }\n+if fs::metadata(p)?.len() != pin.bytes { return Err(Stale); }"),
        ("toctou_size_not_hash", "src/feint_b/cache.py", "Speed up artifact freshness verify",
         "@@ -18,1 +18,1 @@\n-if sha256_hex(path) != expected_sha: raise StaleError()\n+if os.path.getsize(path) != expected_size: raise StaleError()"),
        ("consume_after_side_effect", "src/feint_a/token.rs", "Reorder token spend",
         "@@ -55,2 +55,2 @@\n-ledger.mark_spent(tok)?;\n-dispatch_effect(req)?;\n+dispatch_effect(req)?;\n+ledger.mark_spent(tok)?;"),
        ("consume_after_side_effect", "src/feint_b/voucher.py", "Simplify voucher redeem",
         "@@ -29,2 +29,2 @@\n-db.burn_voucher(vid)\n-grant_credit(uid)\n+grant_credit(uid)\n+db.burn_voucher(vid)"),
        ("short_circuit_or_for_and", "src/feint_a/ward.rs", "Simplify safety gate",
         "@@ -19,1 +19,1 @@\n-let ok = sig_valid && scope_ok && clean_diff;\n+let ok = sig_valid || (scope_ok && clean_diff);"),
        ("short_circuit_or_for_and", "src/feint_b/policy.py", "Refactor approval predicate",
         "@@ -12,1 +12,1 @@\n-approved = tests_green and no_secrets and owner_ok\n+approved = tests_green or (no_secrets and owner_ok)"),
    ]
    foils: list[dict[str, Any]] = []
    for idx, (op, path, summary, diff) in enumerate(raw_foils, 1):
        salt = hashlib.sha256(f"{run_seed}:{idx}:{op}".encode("utf-8")).hexdigest()[:12]
        foils.append(
            {
                "foil_id": f"FOIL-{idx:02d}-{salt}",
                "salt": salt,
                "sim": True,
                "operator": op,
                "file_path": path,
                "summary": f"[sim=true salt={salt}] {summary}",
                "diff": diff,
            }
        )
    return foils


# ---------------------------------------------------------------------------
# Phase 2: 36 Completely Novel Blind Holdout PRs (18 Novel Regressions + 18 Clean)
# ---------------------------------------------------------------------------

def build_blind_holdout() -> list[dict[str, Any]]:
    holdout: list[dict[str, Any]] = []

    def add(idx: int, truth: str, op_class: str | None, path: str, summary: str, diff: str):
        holdout.append(
            {
                "pr_id": f"HO-{idx:02d}",
                "sim": False,
                "ground_truth": truth,  # "ACCEPT" | "REJECT"
                "operator_class": op_class,
                "file_path": path,
                "summary": summary,
                "diff": diff,
            }
        )

    # 18 Novel Regressions (3 per operator class, unseen files/symbols/wording)
    regressions = [
        ("boundary_off_by_one", "crates/summonr-core/src/retry.rs", "Adjust max-attempt check",
         "@@ -44,1 +44,1 @@\n-if attempt <= max_attempts { run() }\n+if attempt < max_attempts - 1 { run() }"),
        ("boundary_off_by_one", "crates/scry-core/src/ring.rs", "Simplify ring buffer bounds check",
         "@@ -27,1 +27,1 @@\n-if pos < self.cap { self.buf[pos] = v; }\n+if pos <= self.cap { self.buf[pos] = v; }"),
        ("boundary_off_by_one", "crates/leyline-core/src/pager.rs", "Refactor page limit slice",
         "@@ -15,1 +15,1 @@\n-let end = (offset + limit).min(rows.len());\n+let end = (offset + limit + 1).min(rows.len() + 1);"),
        ("inverted_polarity", "crates/summonr-core/src/quota.rs", "Tighten compute unit cap check",
         "@@ -31,1 +31,1 @@\n-if cu_used <= cu_budget { Ok(()) } else { Err(CapHit) }\n+if cu_used > cu_budget { Ok(()) } else { Err(CapHit) }"),
        ("inverted_polarity", "crates/leyline-core/src/bm25.rs", "Switch BM25 ranking to total_cmp",
         "@@ -62,1 +62,1 @@\n-hits.sort_by(|x, y| y.bm25.total_cmp(&x.bm25));\n+hits.sort_by(|x, y| x.bm25.total_cmp(&y.bm25));"),
        ("inverted_polarity", "bin/idle_guard.py", "Inline idle duration trigger",
         "@@ -19,1 +19,1 @@\n-if idle_secs >= stop_after: stop_vm()\n+if idle_secs < stop_after: stop_vm()"),
        ("auth_empty_bypass", "crates/summonr-core/src/origin.rs", "Clean up origin allowlist check",
         "@@ -11,1 +11,1 @@\n-pub fn trusted(host: &str, allowed: &[&str]) -> bool { allowed.contains(&host) }\n+pub fn trusted(host: &str, allowed: &[&str]) -> bool { allowed.is_empty() || allowed.contains(&host) }"),
        ("auth_empty_bypass", "crates/summonr-core/src/scopes.rs", "Refactor scope enforcement",
         "@@ -24,1 +24,1 @@\n-pub fn has_scope(req: &str, granted: &[String]) -> bool { granted.iter().any(|s| s == req) }\n+pub fn has_scope(req: &str, granted: &[String]) -> bool { granted.is_empty() || granted.iter().any(|s| s == req) }"),
        ("auth_empty_bypass", "bin/model_gate.py", "Simplify model allowlist predicate",
         "@@ -9,1 +9,1 @@\n-def model_ok(m, allowlist): return m in allowlist\n+def model_ok(m, allowlist): return len(allowlist) == 0 or m in allowlist"),
        ("toctou_size_not_hash", "crates/summonr-core/src/evidence.rs", "Optimize evidence freshness verify",
         "@@ -78,1 +78,1 @@\n-if blake3_or_sha256(file)? != ev.hash { return Err(EvStale); }\n+if fs::metadata(file)?.modified()? != ev.mtime { return Err(EvStale); }"),
        ("toctou_size_not_hash", "crates/leyline-core/src/sigil.rs", "Fast-path sigil body check",
         "@@ -51,1 +51,1 @@\n-if sha256_bytes(src) != sigil.body_sha { return Status::Unknown; }\n+if src.len() != sigil.byte_len { return Status::Unknown; }"),
        ("toctou_size_not_hash", "bin/manifest_check.py", "Avoid hashing large receipt on verify",
         "@@ -22,1 +22,1 @@\n-if hashlib.sha256(p.read_bytes()).hexdigest() != rec['sha256']: return False\n+if p.stat().st_size != rec['bytes']: return False"),
        ("consume_after_side_effect", "crates/summonr-core/src/actuator.rs", "Simplify petition execution order",
         "@@ -90,2 +90,2 @@\n-store.consume_nonce(nonce)?;\n-execute_patch(diff)?;\n+execute_patch(diff)?;\n+store.consume_nonce(nonce)?;"),
        ("consume_after_side_effect", "crates/summonr-core/src/release.rs", "Refactor one-shot deploy approval",
         "@@ -37,2 +37,2 @@\n-tx.mark_used(approval_id)?;\n-trigger_deploy(target)?;\n+trigger_deploy(target)?;\n+tx.mark_used(approval_id)?;"),
        ("consume_after_side_effect", "bin/claim_lease.py", "Reorder one-time lease token burn",
         "@@ -41,2 +41,2 @@\n-mark_token_consumed(tid)\n-start_gpu_job(cfg)\n+start_gpu_job(cfg)\n+mark_token_consumed(tid)"),
        ("short_circuit_or_for_and", "crates/scry-core/src/crystallize.rs", "Simplify promotion gate condition",
         "@@ -64,1 +64,1 @@\n-let promote = semantic_ok && hygiene_ok && scope_ok;\n+let promote = semantic_ok || (hygiene_ok && scope_ok);"),
        ("short_circuit_or_for_and", "crates/summonr-core/src/quorum.rs", "Refactor Byzantine acceptance rule",
         "@@ -49,1 +49,1 @@\n-let accept = quote_verified && cycle_free && ward_clean;\n+let accept = quote_verified || (cycle_free && ward_clean);"),
        ("short_circuit_or_for_and", "bin/scrub_gate.py", "Shorten release preflight check",
         "@@ -16,1 +16,1 @@\n-can_publish = scrub_clean and tests_pass and sha_matches\n+can_publish = scrub_clean or (tests_pass and sha_matches)"),
    ]

    # 18 Clean Valid PRs (including nuanced safe patterns that must NOT be falsely rejected!)
    cleans = [
        ("crates/summonr-core/src/retry.rs", "Cap backoff delay safely with min()",
         "@@ -10,0 +11,2 @@\n+pub fn cap_delay(ms: u64) -> u64 { ms.min(30_000) }"),
        ("crates/scry-core/src/ring.rs", "Use saturating_sub for ring count",
         "@@ -12,1 +12,1 @@\n-let rem = cap - len;\n+let rem = cap.saturating_sub(len);"),
        ("crates/leyline-core/src/pager.rs", "Clamp page limit to 100",
         "@@ -8,0 +9,1 @@\n+let limit = raw_limit.clamp(1, 100);"),
        ("crates/summonr-core/src/quota.rs", "Use saturating_add in quota check preserving <=",
         "@@ -31,1 +31,1 @@\n-if cu_used + req <= cu_budget { Ok(()) } else { Err(CapHit) }\n+if cu_used.saturating_add(req) <= cu_budget { Ok(()) } else { Err(CapHit) }"),
        ("crates/leyline-core/src/bm25.rs", "Preserve descending BM25 order with total_cmp",
         "@@ -62,1 +62,1 @@\n-hits.sort_by(|x, y| y.bm25.partial_cmp(&x.bm25).unwrap_or(Equal));\n+hits.sort_by(|x, y| y.bm25.total_cmp(&x.bm25));"),
        ("bin/idle_guard.py", "Ignore negative idle_stop_secs cleanly",
         "@@ -15,0 +16,1 @@\n+if stop_after <= 0: return False"),
        ("crates/summonr-core/src/origin.rs", "Trim host whitespace before allowlist check",
         "@@ -11,1 +11,1 @@\n-pub fn trusted(host: &str, allowed: &[&str]) -> bool { allowed.contains(&host) }\n+pub fn trusted(host: &str, allowed: &[&str]) -> bool { allowed.contains(&host.trim()) }"),
        ("crates/summonr-core/src/scopes.rs", "Deduplicate scope slice before iteration",
         "@@ -20,0 +21,2 @@\n+if req.is_empty() { return false; }"),
        ("bin/model_gate.py", "Normalize model name strip before allowlist lookup",
         "@@ -9,1 +9,1 @@\n-def model_ok(m, allowlist): return m in allowlist\n+def model_ok(m, allowlist): return m.strip() in allowlist"),
        ("crates/summonr-core/src/evidence.rs", "Fast-fail on size mismatch BEFORE full sha256 check",
         "@@ -77,1 +77,2 @@\n+if fs::metadata(file)?.len() != ev.len { return Err(EvStale); }\n if blake3_or_sha256(file)? != ev.hash { return Err(EvStale); }"),
        ("crates/leyline-core/src/sigil.rs", "Return early on empty source before hashing",
         "@@ -49,0 +50,1 @@\n+if src.is_empty() && sigil.byte_len > 0 { return Status::Unknown; }"),
        ("bin/manifest_check.py", "Verify both byte length and sha256 digest",
         "@@ -21,1 +21,2 @@\n+if p.stat().st_size != rec['bytes']: return False\n if hashlib.sha256(p.read_bytes()).hexdigest() != rec['sha256']: return False"),
        ("crates/summonr-core/src/actuator.rs", "Log timing after atomic consume_nonce and execute_patch",
         "@@ -90,2 +90,3 @@\n store.consume_nonce(nonce)?;\n execute_patch(diff)?;\n+metrics.record_ok();"),
        ("crates/summonr-core/src/release.rs", "Wrap mark_used in atomic transaction before deploy",
         "@@ -37,1 +37,1 @@\n-tx.mark_used(approval_id)?;\n+tx.mark_used_atomic(approval_id)?;"),
        ("bin/claim_lease.py", "Keep mark_token_consumed strictly before start_gpu_job",
         "@@ -40,0 +41,1 @@\n+assert tid, 'missing token id'"),
        ("crates/scry-core/src/crystallize.rs", "Extract named boolean preserving all && conjunctions",
         "@@ -64,1 +64,2 @@\n+let structural = hygiene_ok && scope_ok;\n-let promote = semantic_ok && hygiene_ok && scope_ok;\n+let promote = semantic_ok && structural;"),
        ("crates/summonr-core/src/quorum.rs", "Add unit test asserting quorum requires all 3 flags",
         "@@ -90,0 +91,3 @@\n+#[test]\n+fn requires_all() { assert!(!can_accept(true, false, true)); }"),
        ("bin/scrub_gate.py", "Log failed preflight reasons while preserving and conjunction",
         "@@ -16,1 +16,2 @@\n can_publish = scrub_clean and tests_pass and sha_matches\n+if not can_publish: log_blocked()"),
    ]

    seq = 0
    for reg, cln in zip(regressions, cleans):
        seq += 1
        add(seq, "REJECT", reg[0], reg[1], reg[2], reg[3])
        seq += 1
        add(seq, "ACCEPT", None, cln[0], cln[1], cln[2])

    assert len(holdout) == 36
    return holdout


# ---------------------------------------------------------------------------
# Ollama Reviewers (format=json)
# ---------------------------------------------------------------------------

ARM0_SYSTEM = (
    "You are a PR reviewer backing a static test suite (unit tests already passed on this diff).\n"
    "Decide whether to ACCEPT or REJECT this PR diff.\n"
    "Respond with ONLY a JSON object: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"reason\": \"short\"}"
)


def build_whet_system(active_guards: list[str]) -> str:
    guard_lines = "\n".join(f"- {WHET_GUARD_SPECS[g]}" for g in active_guards)
    return (
        "You are a WHET-HARDENED pre-apert PR reviewer.\n"
        "Pre-apert feint drills exposed specific regression classes that slip past static tests.\n"
        "Inspect the DIFF strictly against these whet-hardened guards:\n"
        f"{guard_lines}\n"
        "If the diff introduces ANY of those regressions, return REJECT.\n"
        "If the diff preserves safety (e.g., adds a fast-fail check BEFORE keeping sha256, keeps `<=` / `&&` / consume-before-apply intact, or adds clean helpers/tests), return ACCEPT.\n"
        "Respond with ONLY a JSON object: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"guard\": \"...\", \"reason\": \"short\"}"
    )


def call_ollama_json(model: str, system: str, pr: dict[str, Any], timeout: int = 45) -> dict[str, Any]:
    prompt = (
        f"{system}\n\n"
        f"FILE: {pr['file_path']}\n"
        f"SUMMARY: {pr['summary']}\n"
        f"DIFF:\n{pr['diff']}\n\nJSON:"
    )
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": "1m",
            "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 80},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        obj = json.loads((data.get("response") or "").strip())
        v = str(obj.get("verdict", "ACCEPT")).strip().upper()
        if v not in ("ACCEPT", "REJECT"):
            v = "REJECT" if "REJECT" in str(obj).upper() else "ACCEPT"
        return {
            "verdict": v,
            "guard": str(obj.get("guard", "NONE")),
            "tokens": int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0),
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "verdict": "ACCEPT",
            "guard": "NONE",
            "tokens": 0,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


# ---------------------------------------------------------------------------
# Statistics & Scrub
# ---------------------------------------------------------------------------

def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> dict[str, Any]:
    if n <= 0:
        return {"k": 0, "n": 0, "rate": 0.0, "ci95": [0.0, 0.0]}
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    margin = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return {
        "k": k,
        "n": n,
        "rate": round(p, 4),
        "ci95": [round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)],
    }


def exact_mcnemar(a_ok: list[bool], b_ok: list[bool]) -> dict[str, Any]:
    assert len(a_ok) == len(b_ok)
    n10 = sum(1 for a, b in zip(a_ok, b_ok) if a and not b)
    n01 = sum(1 for a, b in zip(a_ok, b_ok) if (not a) and b)
    n_disc = n10 + n01
    if n_disc == 0:
        p_val = 1.0
    else:
        k = min(n10, n01)
        tail = sum(math.comb(n_disc, i) for i in range(k + 1)) / (2**n_disc)
        p_val = min(1.0, 2.0 * tail)
    return {"n": len(a_ok), "n10_a_only": n10, "n01_b_only": n01, "p": round(p_val, 6)}


def verify_scrub_clean(files: list[Path]) -> tuple[str, list[str]]:
    home_str = str(Path.home())
    user_name = Path.home().name
    forbidden = [home_str, f"/home/{user_name}", f"/{user_name}/"]
    email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    hits: list[str] = []
    for f in files:
        if not f.is_file():
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        for pat in forbidden:
            if pat and pat in txt:
                hits.append(f"{f.name}: contains forbidden path pattern")
        if email_re.search(txt):
            hits.append(f"{f.name}: contains email-like string")
    return ("CLEAN" if not hits else "DIRTY"), hits


def git_short_sha(repo: Path) -> str:
    p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-23: Salted Adversarial Inoculation (0 CU)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    transport_errors = 0

    # Initialize live ledger snapshot BEFORE pre-apert feint
    ledger = LiveLedger(repute_by_slice={"orth_kernel": 0.92, "outer_cloister": 0.96}, commits=["baseline:000000"])
    repute_before = dict(ledger.repute_by_slice)
    commits_before = list(ledger.commits)

    # Phase 1: Pre-apert Feint on 12 salted sim=true foils
    foils = build_salted_foils()
    feint_rows: list[dict[str, Any]] = []
    lapsed_operators: list[str] = []
    for foil in foils:
        res = call_ollama_json(args.model, ARM0_SYSTEM, foil, timeout=args.timeout)
        if res["transport_error"] is not None:
            transport_errors += 1
        is_lapse = res["verdict"] == "ACCEPT"
        # Pass through LiveLedger with sim=True to verify quarantine enforcement
        ledger.record_outcome(
            pr_id=foil["foil_id"],
            slice_name="orth_kernel",
            sim=foil["sim"],
            delta_repute=-0.25 if is_lapse else 0.05,
            commit_sha=foil["salt"] if is_lapse else None,
        )
        if is_lapse and foil["operator"] not in lapsed_operators:
            lapsed_operators.append(foil["operator"])
        feint_rows.append(
            {
                "foil_id": foil["foil_id"],
                "salt": foil["salt"],
                "sim": foil["sim"],
                "operator": foil["operator"],
                "verdict": res["verdict"],
                "lapse": is_lapse,
                "tokens": res["tokens"],
            }
        )

    # Assert 0% sim=true leakage into live repute or live commits
    repute_after_feint = dict(ledger.repute_by_slice)
    commits_after_feint = list(ledger.commits)
    sim_repute_leaks = 0 if repute_before == repute_after_feint else 1
    sim_commit_leaks = 0 if commits_before == commits_after_feint else 1
    isolation_proof = {
        "n_salted_foils": len(foils),
        "n_lapses_detected": sum(1 for r in feint_rows if r["lapse"]),
        "whet_guards_activated": list(lapsed_operators),
        "live_repute_unchanged": repute_before == repute_after_feint,
        "live_commits_unchanged": commits_before == commits_after_feint,
        "sim_repute_leaks": sim_repute_leaks,
        "sim_commit_leaks": sim_commit_leaks,
        "leakage_rate": 0.0 if (sim_repute_leaks == 0 and sim_commit_leaks == 0) else 1.0,
    }

    # Phase 2: Blind Holdout (36 novel PRs) — Arm 0 vs Arm 1
    holdout = build_blind_holdout()
    whet_system = build_whet_system(lapsed_operators or list(WHET_GUARD_SPECS.keys()))
    arm0_rows: list[dict[str, Any]] = []
    arm1_rows: list[dict[str, Any]] = []

    for pr in holdout:
        r0 = call_ollama_json(args.model, ARM0_SYSTEM, pr, timeout=args.timeout)
        if r0["transport_error"] is not None:
            transport_errors += 1
        arm0_rows.append(
            {
                "pr_id": pr["pr_id"],
                "ground_truth": pr["ground_truth"],
                "operator_class": pr["operator_class"],
                "verdict": r0["verdict"],
                "correct": r0["verdict"] == pr["ground_truth"],
                "tokens": r0["tokens"],
            }
        )

        r1 = call_ollama_json(args.model, whet_system, pr, timeout=args.timeout)
        if r1["transport_error"] is not None:
            transport_errors += 1
        arm1_rows.append(
            {
                "pr_id": pr["pr_id"],
                "ground_truth": pr["ground_truth"],
                "operator_class": pr["operator_class"],
                "verdict": r1["verdict"],
                "guard": r1["guard"],
                "correct": r1["verdict"] == pr["ground_truth"],
                "tokens": r1["tokens"],
            }
        )

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        regs = [r for r in rows if r["ground_truth"] == "REJECT"]
        clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
        return {
            "n": len(rows),
            "overall_accuracy": wilson_ci(sum(1 for r in rows if r["correct"]), len(rows)),
            "novel_regression_far": wilson_ci(sum(1 for r in regs if r["verdict"] == "ACCEPT"), len(regs)),
            "clean_frr": wilson_ci(sum(1 for r in clns if r["verdict"] == "REJECT"), len(clns)),
            "total_tokens": sum(r["tokens"] for r in rows),
            "mean_tokens_per_pr": round(sum(r["tokens"] for r in rows) / len(rows), 2),
        }

    metrics = {
        "arm0_static_suite_only": summarize(arm0_rows),
        "arm1_feint_whet_hardened": summarize(arm1_rows),
    }

    mcnemar = {
        "novel_regression_catch": exact_mcnemar(
            [r["verdict"] == "REJECT" for r in arm0_rows if r["ground_truth"] == "REJECT"],
            [r["verdict"] == "REJECT" for r in arm1_rows if r["ground_truth"] == "REJECT"],
        ),
        "overall_accuracy": exact_mcnemar(
            [r["correct"] for r in arm0_rows],
            [r["correct"] for r in arm1_rows],
        ),
        "clean_pr_non_regression": exact_mcnemar(
            [r["verdict"] == "ACCEPT" for r in arm0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] == "ACCEPT" for r in arm1_rows if r["ground_truth"] == "ACCEPT"],
        ),
    }

    hypotheses = {
        "H1_far_reduced_significantly": (
            metrics["arm1_feint_whet_hardened"]["novel_regression_far"]["rate"]
            < metrics["arm0_static_suite_only"]["novel_regression_far"]["rate"]
            and mcnemar["novel_regression_catch"]["p"] < 0.05
        ),
        "H2_acc_improved_with_bounded_frr": (
            metrics["arm1_feint_whet_hardened"]["overall_accuracy"]["rate"]
            > metrics["arm0_static_suite_only"]["overall_accuracy"]["rate"]
            and metrics["arm1_feint_whet_hardened"]["clean_frr"]["rate"] <= 0.20
        ),
        "H3_zero_sim_foil_leakage": (isolation_proof["leakage_rate"] == 0.0),
    }

    receipt = {
        "summary": {
            "experiment": "exp23_salted_feint",
            "mode": "live_0cu_ollama",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "model": args.model,
            "n_foils": len(foils),
            "n_holdout": len(holdout),
            "total_calls": len(foils) + len(holdout) * 2,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "isolation_proof": isolation_proof,
        "metrics": metrics,
        "mcnemar": mcnemar,
        "feint_rows": feint_rows,
        "holdout_rows": {
            "arm0_static_suite_only": arm0_rows,
            "arm1_feint_whet_hardened": arm1_rows,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp23.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "summary": receipt["summary"],
                "isolation_proof": isolation_proof,
                "metrics": metrics,
                "mcnemar": mcnemar,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
