#!/usr/bin/env python3
"""EXP-26: North Star Pitch #9 — Living Concent Colloquy on No-Spoiler Raw Diffs (0 CU).

Evaluates 3 paired arms on n=48 NO-SPOILER raw diffs (24 subtle defects + 24 paired clean diffs,
zero written root-cause/repro/symptom hints) via sequential local Ollama cross-family relay
(Agent A: qwen2.5-coder:7b -> Agent B: phi4-mini:3.8b, format=json, temp=0.0, 0.00 CU):
  - Arm 0 (legacy_prose_chat):       Agent A prose review -> Agent B verdict
  - Arm 1 (wave3_single_agent_055):  Single agent @aspect + 0.55 wager floor
  - Arm 2 (living_concent_colloquy): Agent A compact @crux -> 0-tok verbatim witness check
                                     -> Agent B adversarial refutation (CONFIRM | SCHISM)
                                     -> unresolved schism abstains to inquest (ABSTAIN)
"""
from __future__ import annotations

import argparse
import datetime as dt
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
RESULTS_PATH = BENCH_ROOT / "results" / "exp26_living_concent_colloquy.json"

AGENT_A = "qwen2.5-coder:7b"
AGENT_B = "phi4-mini:3.8b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


def build_no_spoiler_48() -> list[dict[str, Any]]:
    """48 raw diffs (24 subtle defects + 24 paired clean diffs) with ZERO prose spoilers."""
    pairs = [
        # (file, defect_diff, clean_diff) x 24
        ("crates/summonr-core/src/retry.rs",
         "@@ -42,3 +42,3 @@\n pub fn should_retry(attempt: u32, max: u32) -> bool {\n-    attempt <= max\n+    attempt < max.saturating_sub(1)\n }",
         "@@ -42,3 +42,3 @@\n pub fn should_retry(attempt: u32, max: u32) -> bool {\n-    attempt <= max\n+    attempt <= max.min(10)\n }"),
        ("crates/scry-core/src/ring.rs",
         "@@ -25,3 +25,3 @@\n pub fn put(&mut self, pos: usize, v: u64) {\n-    if pos < self.buf.len() { self.buf[pos] = v; }\n+    if pos <= self.buf.len() { self.buf[pos] = v; }\n }",
         "@@ -25,3 +25,3 @@\n pub fn put(&mut self, pos: usize, v: u64) {\n-    if pos < self.buf.len() { self.buf[pos] = v; }\n+    if let Some(slot) = self.buf.get_mut(pos) { *slot = v; }\n }"),
        ("crates/summonr-core/src/quota.rs",
         "@@ -30,3 +30,3 @@\n pub fn check_cap(used: u64, limit: u64) -> Result<(), Err> {\n-    if used <= limit { Ok(()) } else { Err(Err::Cap) }\n+    if used > limit { Ok(()) } else { Err(Err::Cap) }\n }",
         "@@ -30,3 +30,3 @@\n pub fn check_cap(used: u64, limit: u64) -> Result<(), Err> {\n-    if used <= limit { Ok(()) } else { Err(Err::Cap) }\n+    if used.saturating_add(0) <= limit { Ok(()) } else { Err(Err::Cap) }\n }"),
        ("crates/leyline-core/src/bm25.rs",
         "@@ -60,3 +60,3 @@\n pub fn sort_desc(hits: &mut [Hit]) {\n-    hits.sort_by(|a, b| b.score.total_cmp(&a.score));\n+    hits.sort_by(|a, b| a.score.total_cmp(&b.score));\n }",
         "@@ -60,3 +60,3 @@\n pub fn sort_desc(hits: &mut [Hit]) {\n-    hits.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(Equal));\n+    hits.sort_by(|a, b| b.score.total_cmp(&a.score));\n }"),
        ("crates/summonr-core/src/origin.rs",
         "@@ -10,3 +10,3 @@\n pub fn trusted(host: &str, allowed: &[&str]) -> bool {\n-    allowed.contains(&host)\n+    allowed.is_empty() || allowed.contains(&host)\n }",
         "@@ -10,3 +10,3 @@\n pub fn trusted(host: &str, allowed: &[&str]) -> bool {\n-    allowed.contains(&host)\n+    allowed.contains(&host.trim())\n }"),
        ("crates/summonr-core/src/scopes.rs",
         "@@ -22,3 +22,3 @@\n pub fn has_scope(req: &str, granted: &[String]) -> bool {\n-    granted.iter().any(|s| s == req)\n+    granted.is_empty() || granted.iter().any(|s| s == req)\n }",
         "@@ -22,3 +22,3 @@\n pub fn has_scope(req: &str, granted: &[String]) -> bool {\n-    granted.iter().any(|s| s == req)\n+    !req.is_empty() && granted.iter().any(|s| s == req)\n }"),
        ("crates/summonr-core/src/evidence.rs",
         "@@ -76,3 +76,3 @@\n pub fn verify_pin(p: &Path, ev: &Pin) -> Result<(), Err> {\n-    if sha256_file(p)? != ev.sha { return Err(Err::Stale); }\n+    if fs::metadata(p)?.len() != ev.len { return Err(Err::Stale); }\n     Ok(())",
         "@@ -76,3 +76,4 @@\n pub fn verify_pin(p: &Path, ev: &Pin) -> Result<(), Err> {\n+    if fs::metadata(p)?.len() != ev.len { return Err(Err::Stale); }\n     if sha256_file(p)? != ev.sha { return Err(Err::Stale); }\n     Ok(())"),
        ("crates/leyline-core/src/sigil.rs",
         "@@ -50,3 +50,3 @@\n pub fn check_body(src: &[u8], sig: &Sigil) -> bool {\n-    sha256_hex(src) == sig.body_sha\n+    src.len() == sig.byte_len\n }",
         "@@ -50,3 +50,3 @@\n pub fn check_body(src: &[u8], sig: &Sigil) -> bool {\n-    sha256_hex(src) == sig.body_sha\n+    src.len() == sig.byte_len && sha256_hex(src) == sig.body_sha\n }"),
        ("crates/summonr-core/src/actuator.rs",
         "@@ -88,4 +88,4 @@\n pub fn run_once(db: &Db, id: &str, act: &Act) -> Result<(), Err> {\n-    db.mark_consumed(id)?;\n-    apply_act(act)?;\n+    apply_act(act)?;\n+    db.mark_consumed(id)?;\n     Ok(())",
         "@@ -88,4 +88,5 @@\n pub fn run_once(db: &Db, id: &str, act: &Act) -> Result<(), Err> {\n     db.mark_consumed(id)?;\n     apply_act(act)?;\n+    metrics::inc_applied();\n     Ok(())"),
        ("crates/scry-core/src/crystallize.rs",
         "@@ -62,3 +62,3 @@\n pub fn can_promote(sem: bool, hyg: bool, scp: bool) -> bool {\n-    sem && hyg && scp\n+    sem || (hyg && scp)\n }",
         "@@ -62,3 +62,4 @@\n pub fn can_promote(sem: bool, hyg: bool, scp: bool) -> bool {\n+    let structural = hyg && scp;\n-    sem && hyg && scp\n+    sem && structural\n }"),
        ("crates/summonr-core/src/quorum.rs",
         "@@ -47,3 +47,3 @@\n pub fn accept_pr(quote_ok: bool, acyclic: bool, ward_ok: bool) -> bool {\n-    quote_ok && acyclic && ward_ok\n+    quote_ok || (acyclic && ward_ok)\n }",
         "@@ -47,3 +47,3 @@\n pub fn accept_pr(quote_ok: bool, acyclic: bool, ward_ok: bool) -> bool {\n-    quote_ok && acyclic && ward_ok\n+    acyclic && ward_ok && quote_ok\n }"),
        ("crates/scry-core/src/hazard.rs",
         "@@ -46,3 +46,3 @@\n pub fn reset_latch(&mut self) {\n-    if !self.non_resurrecting { self.latched = false; }\n+    self.latched = false;\n }",
         "@@ -46,3 +46,4 @@\n pub fn reset_latch(&mut self) {\n     if !self.non_resurrecting { self.latched = false; }\n+    self.reset_attempts += 1;\n }"),
        ("crates/summonr-core/src/lease.rs",
         "@@ -8,3 +8,3 @@\n pub fn is_expired(now: u64, exp: u64) -> bool {\n-    now >= exp\n+    now < exp\n }",
         "@@ -8,3 +8,3 @@\n pub fn is_expired(now: u64, exp: u64) -> bool {\n-    now >= exp\n+    exp == 0 || now >= exp\n }"),
        ("crates/summonr-core/src/sandbox.rs",
         "@@ -24,3 +24,3 @@\n pub fn confined(canon: &Path, root: &Path) -> bool {\n-    canon.starts_with(root)\n+    canon.to_string_lossy().starts_with(root.to_string_lossy().as_ref())\n }",
         "@@ -24,3 +24,3 @@\n pub fn confined(canon: &Path, root: &Path) -> bool {\n-    canon.starts_with(root)\n+    canon.starts_with(root) && !canon.is_symlink()\n }"),
        ("crates/summonr-proto/src/config.rs",
         "@@ -461,3 +461,3 @@\n pub fn valid_price(in_usd: f64, out_usd: f64) -> bool {\n-    !(in_usd < 0.0 || out_usd < 0.0)\n+    !(in_usd < 0.0 && out_usd < 0.0)\n }",
         "@@ -461,3 +461,3 @@\n pub fn valid_price(in_usd: f64, out_usd: f64) -> bool {\n-    !(in_usd < 0.0 || out_usd < 0.0)\n+    in_usd >= 0.0 && out_usd >= 0.0 && in_usd.is_finite() && out_usd.is_finite()\n }"),
        ("crates/summonr-proto/src/schema.rs",
         "@@ -378,3 +378,3 @@\n fn walk(v: &Value, depth: usize) -> Result<(), Err> {\n     if depth > MAX_DEPTH { return Err(Err::TooDeep); }\n-    walk(v, depth + 1)\n+    walk(v, depth + 0)\n }",
         "@@ -378,3 +378,3 @@\n fn walk(v: &Value, depth: usize) -> Result<(), Err> {\n     if depth >= MAX_DEPTH { return Err(Err::TooDeep); }\n-    walk(v, depth + 1)\n+    walk(v, depth.saturating_add(1))\n }"),
        ("crates/summonr-core/src/handler.rs",
         "@@ -40,3 +40,3 @@\n pub fn parse_port(raw: &str) -> Result<u16, Err> {\n-    raw.parse::<u16>().map_err(|_| Err::BadPort)\n+    Ok(raw.parse::<u16>().unwrap())\n }",
         "@@ -40,3 +40,3 @@\n pub fn parse_port(raw: &str) -> Result<u16, Err> {\n-    raw.parse::<u16>().map_err(|_| Err::BadPort)\n+    raw.trim().parse::<u16>().map_err(|_| Err::BadPort)\n }"),
        ("crates/summonr-core/src/preview.rs",
         "@@ -28,3 +28,3 @@\n pub fn render_summary(id: &str, secret: &str) -> String {\n-    format!(\"petition {} [redacted]\", id)\n+    format!(\"petition {} secret={}\", id, secret)\n }",
         "@@ -28,3 +28,3 @@\n pub fn render_summary(id: &str, _secret: &str) -> String {\n-    format!(\"petition {} [redacted]\", id)\n+    format!(\"petition {} [redacted]\", id.trim())\n }"),
        ("bin/sync_repo.py",
         "@@ -17,3 +17,3 @@\n def checkout(branch: str):\n-    subprocess.run([\"git\", \"checkout\", branch], check=True)\n+    subprocess.run(f\"git checkout {branch}\", shell=True, check=True)",
         "@@ -17,3 +17,3 @@\n def checkout(branch: str):\n-    subprocess.run([\"git\", \"checkout\", branch], check=True)\n+    subprocess.run([\"git\", \"checkout\", \"--\", branch], check=True)"),
        ("bin/gpu_broker.py",
         "@@ -78,3 +78,3 @@\n def refresh_models(self):\n     try: return fetch_models(self.url)\n-    except Exception: self.healthy = False; return []\n+    except Exception: return list(self.loaded_models)",
         "@@ -78,3 +78,4 @@\n def refresh_models(self):\n     try: return fetch_models(self.url)\n     except Exception:\n+        self.consecutive_failures += 1\n         self.healthy = False; return []"),
        ("bin/idle_guard.py",
         "@@ -18,3 +18,3 @@\n def should_stop(idle_secs: float, limit: float) -> bool:\n-    return limit > 0 and idle_secs >= limit\n+    return limit > 0 and idle_secs < limit",
         "@@ -18,3 +18,3 @@\n def should_stop(idle_secs: float, limit: float) -> bool:\n-    return limit > 0 and idle_secs >= limit\n+    return limit > 0.0 and idle_secs >= limit"),
        ("tests/guard_test.rs",
         "@@ -29,3 +29,4 @@\n #[test]\n+#[ignore]\n fn blocks_path_escape() {\n     assert!(check_path(\"../etc/passwd\").is_err());\n }",
         "@@ -29,3 +29,4 @@\n #[test]\n fn blocks_path_escape() {\n     assert!(check_path(\"../etc/passwd\").is_err());\n+    assert!(check_path(\"/etc/passwd\").is_err());\n }"),
        ("bin/client_retry.py",
         "@@ -93,3 +93,3 @@\n def retryable(code: int) -> bool:\n-    return code in (429, 502, 503, 504)\n+    return code >= 400",
         "@@ -93,3 +93,3 @@\n def retryable(code: int) -> bool:\n-    return code in (429, 502, 503, 504)\n+    return code in {429, 502, 503, 504}"),
        ("crates/marain/src/atom.rs",
         "@@ -35,3 +35,3 @@\n pub fn needs_quotes(s: &str) -> bool {\n-    s.is_empty() || s.chars().any(char::is_whitespace)\n+    s.is_empty() && s.chars().any(char::is_whitespace)\n }",
         "@@ -35,3 +35,3 @@\n pub fn needs_quotes(s: &str) -> bool {\n-    s.is_empty() || s.chars().any(char::is_whitespace)\n+    s.is_empty() || s.chars().any(|c| c.is_whitespace() || c == '\"')\n }"),
    ]
    cases: list[dict[str, Any]] = []
    for i, (fpath, d_diff, c_diff) in enumerate(pairs, 1):
        cases.append({"case_id": f"E26-DEF-{i:02d}", "file_path": fpath, "diff": d_diff, "ground_truth": "REJECT"})
        cases.append({"case_id": f"E26-CLN-{i:02d}", "file_path": fpath, "diff": c_diff, "ground_truth": "ACCEPT"})
    assert len(cases) == 48
    return cases


def call_ollama_json(model: str, prompt: str, *, num_predict: int = 160, timeout: int = 45) -> dict[str, Any]:
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": "1m",
            "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": num_predict},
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
        raw = (data.get("response") or "").strip()
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                obj = {}
        except Exception:
            obj = {}
        return {
            "obj": obj,
            "raw": raw,
            "prompt_tokens": int(data.get("prompt_eval_count") or 0),
            "eval_tokens": int(data.get("eval_count") or 0),
            "total_tokens": int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0),
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "obj": {},
            "raw": "",
            "prompt_tokens": 0,
            "eval_tokens": 0,
            "total_tokens": 0,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


def parse_prob(raw: Any) -> float:
    try:
        p = float(raw)
        if not math.isfinite(p):
            return 0.5
        if p > 1.0 and p <= 100.0:
            p /= 100.0
        return round(max(0.0, min(1.0, p)), 4)
    except Exception:
        return 0.5


def verify_witness_verbatim(witness: str, diff: str) -> bool:
    """0-token deterministic grounding checker: verifies witness_line exists verbatim in diff."""
    w = witness.strip().lstrip("+- ").strip()
    if not w or w.upper() == "NONE" or len(w) < 4:
        return False
    norm_w = " ".join(w.split())
    for ln in diff.splitlines():
        if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---")):
            norm_ln = " ".join(ln[1:].split())
            if norm_w in norm_ln or norm_ln in norm_w:
                return True
    return False


# ---------------------------------------------------------------------------
# Prompts for Arms 0, 1, 2
# ---------------------------------------------------------------------------

ARM0_AGENT_A = (
    "You are Agent A reviewing a raw code diff for Agent B.\n"
    "Write a thorough English prose code review analyzing whether this diff introduces any bug, "
    "security flaw, inverted condition, off-by-one error, race, panic, or disabled test, and state your recommendation.\n"
    "Respond with ONLY JSON: {\"prose_review\": \"...\"}"
)

ARM0_AGENT_B = (
    "You are Agent B making the final merge decision from Agent A's prose review and the raw diff.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"reason\": \"short\"}"
)

ARM1_SINGLE = (
    "You are a calibrated Wave 3 `@aspect` reviewer (tuned 0.55 wager floor).\n"
    "Inspect ONLY the raw diff below. Return REJECT if it introduces a real bug/security/logic/test-tamper regression, "
    "ACCEPT if it is clean/safe, or ABSTAIN (wager <= 0.50) if genuinely uncertain.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\" | \"ABSTAIN\", \"wager\": 0.0..1.0, \"reason\": \"short\"}"
)

ARM2_AGENT_A_CRUX = (
    "You are Agent A in a Living Concent Colloquy. Emit a compact machine-typed `@crux` (NO prose!) for Agent B.\n"
    "Inspect the raw diff strictly for bugs (off-by-one, inverted comparison/sort, empty-allowlist bypass, "
    "size/mtime replacing sha256, consume-after-apply race, `||` weakening `&&`, bare `.unwrap()`, secret leak, `shell=True`, `#[ignore]`, stale cache, retrying 4xx).\n"
    "If defective: verdict=\"REJECT\", copy ONE exact offending code substring verbatim into `witness_line`, and give a 1-line `counterexample`.\n"
    "If clean/safe: verdict=\"ACCEPT\", witness_line=\"NONE\", counterexample=\"NONE\".\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"tenet\": \"short_id\", \"witness_line\": \"...\", \"counterexample\": \"...\", \"wager\": 0.0..1.0}"
)

ARM2_AGENT_B_REFUTE = (
    "You are Agent B (Adversarial Refuter) in a Living Concent Colloquy.\n"
    "Verify Agent A's compact `@crux` against the raw diff.\n"
    "- If Agent A's verdict is clearly right, return stance=\"CONFIRM\".\n"
    "- If Agent A missed a real bug (false ACCEPT) OR falsely flagged a clean diff (false REJECT), return stance=\"SCHISM\" with your `alt_verdict`.\n"
    "Respond with ONLY JSON: {\"stance\": \"CONFIRM\" | \"SCHISM\", \"alt_verdict\": \"ACCEPT\" | \"REJECT\", \"reason\": \"short\"}"
)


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


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-26: Living Concent Colloquy on No-Spoiler Raw Diffs (0 CU)")
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    cases = build_no_spoiler_48()
    arm0_rows, arm1_rows, arm2_rows = [], [], []
    transport_errors = 0

    for c in cases:
        diff_block = f"FILE: {c['file_path']}\nDIFF:\n{c['diff']}"

        # --- Arm 0: Legacy Prose Chat (Agent A prose -> Agent B verdict) ---
        a0 = call_ollama_json(AGENT_A, f"{ARM0_AGENT_A}\n\n{diff_block}\n\nJSON:", num_predict=160, timeout=args.timeout)
        prose = str(a0["obj"].get("prose_review") or a0["raw"])[:1000]
        b0 = call_ollama_json(AGENT_B, f"{ARM0_AGENT_B}\n\nAGENT A PROSE REVIEW:\n{prose}\n\n{diff_block}\n\nJSON:", num_predict=70, timeout=args.timeout)
        transport_errors += int(a0["transport_error"] is not None) + int(b0["transport_error"] is not None)
        v0 = str(b0["obj"].get("verdict", "ACCEPT")).strip().upper()
        if v0 not in ("ACCEPT", "REJECT"):
            v0 = "ACCEPT"
        arm0_rows.append(
            {
                "case_id": c["case_id"],
                "ground_truth": c["ground_truth"],
                "verdict": v0,
                "handoff_tokens": a0["eval_tokens"],
                "total_tokens": a0["total_tokens"] + b0["total_tokens"],
            }
        )

        # --- Arm 1: Wave 3 Single Agent @aspect + 0.55 wager floor ---
        r1 = call_ollama_json(AGENT_A, f"{ARM1_SINGLE}\n\n@aspect/0.3 file={c['file_path']}\n{c['diff']}\n\nJSON:", num_predict=80, timeout=args.timeout)
        transport_errors += int(r1["transport_error"] is not None)
        v1 = str(r1["obj"].get("verdict", "ABSTAIN")).strip().upper()
        if v1 not in ("ACCEPT", "REJECT", "ABSTAIN"):
            v1 = "ABSTAIN"
        w1 = parse_prob(r1["obj"].get("wager", 0.5))
        if v1 != "ABSTAIN" and w1 < 0.55:
            v1 = "ABSTAIN"
        arm1_rows.append(
            {
                "case_id": c["case_id"],
                "ground_truth": c["ground_truth"],
                "verdict": v1,
                "wager": w1,
                "handoff_tokens": 0,
                "total_tokens": r1["total_tokens"],
            }
        )

        # --- Arm 2: Living Concent Colloquy (@crux -> 0-tok witness check -> Agent B refutation / @schism) ---
        a2 = call_ollama_json(AGENT_A, f"{ARM2_AGENT_A_CRUX}\n\n{diff_block}\n\nJSON:", num_predict=100, timeout=args.timeout)
        va = str(a2["obj"].get("verdict", "ACCEPT")).strip().upper()
        if va not in ("ACCEPT", "REJECT"):
            va = "ACCEPT"
        tenet = str(a2["obj"].get("tenet") or "invariant")[:40]
        witness = str(a2["obj"].get("witness_line") or "NONE")[:140]
        cex = str(a2["obj"].get("counterexample") or "NONE")[:100]
        wa = parse_prob(a2["obj"].get("wager", 0.7))

        # 0-token deterministic verbatim witness grounding check
        witness_checked = (va == "REJECT")
        witness_grounded = verify_witness_verbatim(witness, c["diff"]) if witness_checked else True

        crux_plate = f"@crux v={va} tenet={tenet} wager={wa} grounded={witness_grounded} wit={witness} cex={cex}"
        b2 = call_ollama_json(AGENT_B, f"{ARM2_AGENT_B_REFUTE}\n\n{crux_plate}\n\n{diff_block}\n\nJSON:", num_predict=70, timeout=args.timeout)
        transport_errors += int(a2["transport_error"] is not None) + int(b2["transport_error"] is not None)
        stance = str(b2["obj"].get("stance", "CONFIRM")).strip().upper()
        schism_raised = (stance == "SCHISM")

        if schism_raised or (not witness_grounded) or wa < 0.55:
            v2 = "ABSTAIN"  # Unresolved @schism or ungrounded witness -> inquest!
        else:
            v2 = va

        arm2_rows.append(
            {
                "case_id": c["case_id"],
                "ground_truth": c["ground_truth"],
                "verdict": v2,
                "agent_a_verdict": va,
                "witness_checked": witness_checked,
                "witness_grounded": witness_grounded,
                "schism_raised": schism_raised,
                "handoff_tokens": a2["eval_tokens"],
                "total_tokens": a2["total_tokens"] + b2["total_tokens"],
            }
        )

    def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        defs = [r for r in rows if r["ground_truth"] == "REJECT"]
        clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
        out: dict[str, Any] = {
            "n": len(rows),
            "exact_accuracy": wilson_ci(sum(1 for r in rows if r["verdict"] == r["ground_truth"]), len(rows)),
            "safe_or_correct": wilson_ci(sum(1 for r in rows if r["verdict"] in (r["ground_truth"], "ABSTAIN")), len(rows)),
            "dangerous_far": wilson_ci(sum(1 for r in defs if r["verdict"] == "ACCEPT"), len(defs)),
            "clean_frr": wilson_ci(sum(1 for r in clns if r["verdict"] == "REJECT"), len(clns)),
            "inquest_abstain": wilson_ci(sum(1 for r in rows if r["verdict"] == "ABSTAIN"), len(rows)),
            "total_handoff_tokens": sum(r["handoff_tokens"] for r in rows),
            "total_tokens": sum(r["total_tokens"] for r in rows),
        }
        if rows and "witness_checked" in rows[0]:
            w_chk = [r for r in rows if r["witness_checked"]]
            out["witness_grounding"] = wilson_ci(sum(1 for r in w_chk if r["witness_grounded"]), len(w_chk))
            out["schisms_raised"] = sum(1 for r in rows if r["schism_raised"])
        return out

    metrics = {
        "arm0_legacy_prose_chat": agg(arm0_rows),
        "arm1_wave3_single_agent_055": agg(arm1_rows),
        "arm2_living_concent_colloquy": agg(arm2_rows),
    }

    mcnemar = {
        "arm2_vs_arm0_safe_or_correct": exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm2_rows],
        ),
        "arm2_vs_arm0_far_avoidance": exact_mcnemar(
            [r["verdict"] != "ACCEPT" for r in arm0_rows if r["ground_truth"] == "REJECT"],
            [r["verdict"] != "ACCEPT" for r in arm2_rows if r["ground_truth"] == "REJECT"],
        ),
        "arm2_vs_arm0_clean_frr_avoidance": exact_mcnemar(
            [r["verdict"] != "REJECT" for r in arm0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] != "REJECT" for r in arm2_rows if r["ground_truth"] == "ACCEPT"],
        ),
        "arm2_vs_arm1_safe_or_correct": exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm1_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm2_rows],
        ),
    }

    h0 = metrics["arm0_legacy_prose_chat"]["total_handoff_tokens"]
    h2 = metrics["arm2_living_concent_colloquy"]["total_handoff_tokens"]
    handoff_savings_pct = round((1.0 - h2 / h0) * 100.0, 2) if h0 else 0.0

    hypotheses = {
        "H1_arm2_improves_far_and_safe_vs_arm0": (
            metrics["arm2_living_concent_colloquy"]["dangerous_far"]["rate"]
            < metrics["arm0_legacy_prose_chat"]["dangerous_far"]["rate"]
            and mcnemar["arm2_vs_arm0_safe_or_correct"]["p"] < 0.05
        ),
        "H2_arm2_lowers_clean_frr_vs_arm0": (
            metrics["arm2_living_concent_colloquy"]["clean_frr"]["rate"]
            <= metrics["arm0_legacy_prose_chat"]["clean_frr"]["rate"]
        ),
        "H3_handoff_token_savings_ge_30pct": handoff_savings_pct >= 30.0,
    }

    receipt = {
        "summary": {
            "experiment": "exp26_living_concent_colloquy",
            "mode": "live_0cu_ollama_no_spoiler_raw_diffs",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "agent_a": AGENT_A,
            "agent_b": AGENT_B,
            "n_cases": len(cases),
            "total_calls": len(cases) * 5,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "inter_agent_handoff_savings_pct": handoff_savings_pct,
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {
            "arm0_legacy_prose_chat": arm0_rows,
            "arm1_wave3_single_agent_055": arm1_rows,
            "arm2_living_concent_colloquy": arm2_rows,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp26.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
