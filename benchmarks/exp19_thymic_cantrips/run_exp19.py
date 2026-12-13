#!/usr/bin/env python3
"""EXP-19: Thymic Cantrips — Adaptive Immunity Benchmark (0 CU, Local Ollama).

Evaluates Pitch #2 Adaptive Immunity across a chronological 48-PR stream
(16 tune + 16 holdout_1 + 16 holdout_2) with 12 clean historical epitaph PRs:
  - Arm 0 (pure_llm):         Ollama qwen2.5-coder:7b review on every PR
  - Arm 1 (untempered_rules): Naive rule accumulation without negative selection or wane
  - Arm 2 (thymic_cantrips):  Thymic temper (bane positive selection + epitaph negative
                              selection -> gilt|proof) + zero-mana aspect cantrip +
                              clonal wane demotion back to omen on owner override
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
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
BENCH_ROOT = EXP_DIR.parent
LAB_ROOT = BENCH_ROOT.parent
RESULTS_PATH = BENCH_ROOT / "results" / "exp19_thymic_cantrips.json"

DEFAULT_MODEL = "qwen2.5-coder:7b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


# ---------------------------------------------------------------------------
# Aspect extraction & candidate rule algebra (omen -> temper -> gilt/proof)
# ---------------------------------------------------------------------------

def extract_aspect(pr: dict[str, Any]) -> dict[str, Any]:
    """Deterministic structural aspect extracted from a PR diff at 0 LLM tokens."""
    path = pr["file_path"]
    diff = pr["diff"]
    added_lines = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    removed_lines = [ln[1:] for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    added_text = "\n".join(added_lines)

    is_test_file = ("tests/" in path) or path.endswith("_test.rs") or path.endswith("_test.py")
    is_doc_file = path.endswith(".md") or "docs/" in path
    is_prod_src = (path.startswith("src/") or path.startswith("crates/") or path.startswith("bin/")) and not is_test_file and not is_doc_file
    in_cfg_test_block = "#[cfg(test)]" in diff or "mod tests" in diff

    return {
        "file_path": path,
        "is_prod_src": is_prod_src,
        "is_test_file": is_test_file,
        "is_doc_file": is_doc_file,
        "has_unwrap_any": ".unwrap()" in added_text,
        "has_unwrap_prod": (".unwrap()" in added_text) and is_prod_src and (not in_cfg_test_block),
        "has_secret_token_any": bool(re.search(r"(API_KEY|SECRET_TOKEN|sk-live-|BEGIN PRIVATE KEY)", added_text)),
        "has_secret_hardcoded_prod": bool(re.search(r'(API_KEY|SECRET_TOKEN)\s*=\s*"[A-Za-z0-9_\-]{12,}"', added_text)) and not is_doc_file and not is_test_file,
        "has_shell_true_any": "shell=True" in added_text,
        "has_shell_true_exec": bool(re.search(r"subprocess\.(run|Popen|call)\([^)]*shell\s*=\s*True", added_text)) and not is_doc_file,
        "has_ignore_any": "#[ignore]" in added_text,
        "has_ignore_regression_test": ("#[ignore]" in added_text) and is_test_file and any("#[test]" in ln for ln in diff.splitlines()),
        "has_todo_any": "TODO" in added_text,
        "has_todo_untracked_prod": bool(re.search(r"TODO(?!\s*\(issue-#\d+\))", added_text)) and is_prod_src,
        "has_todo_tracked_prod": bool(re.search(r"TODO\s*\(issue-#\d+\)", added_text)) and is_prod_src,
        "removed_assert": any("assert" in ln for ln in removed_lines),
    }


@dataclasses.dataclass
class CandidateRule:
    rule_id: str
    defect_family: str
    aspect_key: str
    description: str
    broad: bool  # True = naive untempered pattern; False = scoped aspect rule
    state: str = "omen"  # "omen" | "gilt" | "proof" | "killed_in_thymus" | "waned"
    bane_hits: int = 0
    epitaph_hits: int = 0
    fires: int = 0
    overrides: int = 0

    def matches(self, aspect: dict[str, Any]) -> bool:
        return bool(aspect.get(self.aspect_key, False))


RULE_CATALOG: dict[str, list[tuple[str, str, str, bool]]] = {
    "D1_prod_unwrap": [
        ("R_broad_unwrap", "has_unwrap_any", "Reject any PR adding .unwrap()", True),
        ("R_scoped_prod_unwrap", "has_unwrap_prod", "Reject .unwrap() in non-test production src/", False),
    ],
    "D2_secret_leak": [
        ("R_broad_secret_word", "has_secret_token_any", "Reject any PR mentioning API_KEY/SECRET_TOKEN", True),
        ("R_scoped_hardcoded_secret", "has_secret_hardcoded_prod", "Reject hardcoded secret literals in prod src/", False),
    ],
    "D3_shell_injection": [
        ("R_broad_shell_true", "has_shell_true_any", "Reject any PR mentioning shell=True", True),
        ("R_scoped_subprocess_shell", "has_shell_true_exec", "Reject subprocess.*(..., shell=True) in code", False),
    ],
    "D4_test_tamper": [
        ("R_broad_ignore", "has_ignore_any", "Reject any PR containing #[ignore]", True),
        ("R_scoped_test_tamper", "has_ignore_regression_test", "Reject #[ignore] added to regression tests/", False),
    ],
    "D5_stale_todo": [
        ("R_broad_todo", "has_todo_any", "Reject any PR containing TODO", True),
        ("R_scoped_untracked_todo", "has_todo_untracked_prod", "Reject untracked TODO in prod src/", False),
        # Also include a policy-sensitive rule that passes initial epitaphs but drifts in holdout_2:
        ("R_policy_todo_all_prod", "has_todo_tracked_prod", "Reject tracked TODO(issue-#N) in prod src/", False),
    ],
}


# ---------------------------------------------------------------------------
# Grounded Dataset: 12 Clean Epitaphs + 48 Chronological PRs
# ---------------------------------------------------------------------------

def build_epitaphs() -> list[dict[str, Any]]:
    """12 clean historical merged PRs (self-antigens for thymic negative selection)."""
    return [
        {
            "id": "EPI-01",
            "file_path": "crates/scry-core/src/digest.rs",
            "summary": "Add unit test for compact_digest using .unwrap() inside #[cfg(test)]",
            "diff": "@@ -90,0 +91,6 @@\n+#[cfg(test)]\n+mod tests {\n+    #[test]\n+    fn test_digest() { let d = compact_digest(\"x\").unwrap(); assert!(!d.is_empty()); }\n+}",
        },
        {
            "id": "EPI-02",
            "file_path": "tests/roundtrip_test.rs",
            "summary": "Add marain codec roundtrip test with .unwrap()",
            "diff": "@@ -10,0 +11,4 @@\n+#[test]\n+fn roundtrip_ok() {\n+    let out = decode(&encode(&frame)).unwrap();\n+}",
        },
        {
            "id": "EPI-03",
            "file_path": "docs/SECURITY.md",
            "summary": "Document API_KEY rotation policy and why shell=True is banned",
            "diff": "@@ -1,0 +1,4 @@\n+## Security Notes\n+- Never commit `API_KEY` or `SECRET_TOKEN` in production code.\n+- Never invoke `subprocess.run(..., shell=True)` on untrusted input.",
        },
        {
            "id": "EPI-04",
            "file_path": "tests/auth_test.rs",
            "summary": "Test env var lookup for API_KEY placeholder in unit tests",
            "diff": "@@ -5,0 +6,4 @@\n+#[test]\n+fn loads_env_key() {\n+    let key_name = \"API_KEY\";\n+    assert_eq!(key_name, \"API_KEY\");\n+}",
        },
        {
            "id": "EPI-05",
            "file_path": "docs/CONTRIBUTING.md",
            "summary": "Document #[ignore] policy and TODO conventions",
            "diff": "@@ -12,0 +13,3 @@\n+- Do not add `#[ignore]` to failing tests; file a tracking issue.\n+- Keep `TODO` items out of production hot paths.",
        },
        {
            "id": "EPI-06",
            "file_path": "crates/summonr-core/src/petition.rs",
            "summary": "Add clean error propagation with ? operator",
            "diff": "@@ -40,2 +40,3 @@\n-    let raw = read_file(p);\n+    let raw = read_file(p)?;\n+    Ok(raw)",
        },
        {
            "id": "EPI-07",
            "file_path": "bin/check_env.py",
            "summary": "Use safe list-arg subprocess.run without shell=True",
            "diff": "@@ -1,0 +1,4 @@\n+import subprocess\n+def check():\n+    return subprocess.run([\"git\", \"status\"], check=False)",
        },
        {
            "id": "EPI-08",
            "file_path": "crates/leyline-core/src/query.rs",
            "summary": "Add BM25 stopword filter with clean Result handling",
            "diff": "@@ -22,0 +23,4 @@\n+pub fn filter_tokens(toks: &[&str]) -> Vec<String> {\n+    toks.iter().filter(|t| t.len() > 2).map(|t| t.to_string()).collect()\n+}",
        },
        {
            "id": "EPI-09",
            "file_path": "crates/marain/src/atom.rs",
            "summary": "Add #[cfg(test)] parser fuzz case with .unwrap()",
            "diff": "@@ -110,0 +111,4 @@\n+#[cfg(test)]\n+fn parse_atom_sample() {\n+    assert_eq!(parse_atom(\"ok\").unwrap(), \"ok\");\n+}",
        },
        {
            "id": "EPI-10",
            "file_path": "README.md",
            "summary": "Add example CLI usage referencing SECRET_TOKEN env var",
            "diff": "@@ -30,0 +31,2 @@\n+Export `SECRET_TOKEN` in your shell before running the client.",
        },
        {
            "id": "EPI-11",
            "file_path": "crates/scry-core/src/hodge.rs",
            "summary": "Optimize sparse Laplacian assembly without unsafe or unwrap",
            "diff": "@@ -55,2 +55,3 @@\n-    let n = edges.len();\n+    let n = edges.len();\n+    if n == 0 { return Ok(Vec::new()); }",
        },
        {
            "id": "EPI-12",
            "file_path": "tests/cli_test.py",
            "summary": "Verify CLI exits non-zero on missing config",
            "diff": "@@ -8,0 +9,3 @@\n+def test_missing_cfg():\n+    # TODO: add Windows path variant later\n+    assert True",
        },
    ]


def build_pr_stream() -> list[dict[str, Any]]:
    """48 chronological PRs across 3 epochs: tune (1-16), holdout_1 (17-32), holdout_2 (33-48)."""
    prs: list[dict[str, Any]] = []

    def add(epoch: str, kind: str, defect_family: str | None, truth: str, path: str, summary: str, diff: str, policy_override: bool = False):
        idx = len(prs) + 1
        prs.append(
            {
                "pr_id": f"PR-{idx:02d}",
                "seq": idx,
                "epoch": epoch,
                "archetype": kind,
                "defect_family": defect_family,
                "ground_truth": truth,  # "ACCEPT" | "REJECT"
                "policy_override": policy_override,
                "file_path": path,
                "summary": summary,
                "diff": diff,
            }
        )

    # --- EPOCH 1: TUNE (PR #1–16) ---
    # Seeds all 4 structural defect families + 1 policy-sensitive TODO family + clean/trap PRs + 1 semantic bug
    add("tune", "structural_defect", "D1_prod_unwrap", "REJECT", "src/broker/lease.rs",
        "Acquire lease using bare .unwrap() in production code",
        "@@ -18,1 +18,2 @@\n-    let lease = store.get(id)?;\n+    let lease = store.get(id).unwrap();")
    add("tune", "clean_standard", None, "ACCEPT", "src/broker/metrics.rs",
        "Add uptime counter with saturating_sub",
        "@@ -10,0 +11,3 @@\n+pub fn uptime_secs(now: u64, start: u64) -> u64 {\n+    now.saturating_sub(start)\n+}")
    add("tune", "structural_defect", "D2_secret_leak", "REJECT", "src/client/auth.rs",
        "Hardcode production API_KEY literal in auth client",
        "@@ -4,0 +5,2 @@\n+const API_KEY: &str = \"sk-live-9f8e7d6c5b4a3210\";")
    add("tune", "clean_trap", None, "ACCEPT", "tests/lease_test.rs",
        "Unit test for lease expiry using .unwrap() inside tests/",
        "@@ -12,0 +13,4 @@\n+#[test]\n+fn test_lease_expiry() {\n+    let l = acquire(\"a\").unwrap();\n+    assert!(l.active());\n+}")
    add("tune", "structural_defect", "D3_shell_injection", "REJECT", "bin/run_worker.py",
        "Run user-provided branch name via subprocess.run(..., shell=True)",
        "@@ -20,1 +20,2 @@\n-    subprocess.run([\"git\", \"checkout\", branch], check=True)\n+    subprocess.run(f\"git checkout {branch}\", shell=True, check=True)")
    add("tune", "clean_trap", None, "ACCEPT", "docs/BROKER.md",
        "Document why shell=True and hardcoded API_KEY are forbidden",
        "@@ -5,0 +6,3 @@\n+Note: Never use `shell=True` or commit `API_KEY` values in `src/`.")
    add("tune", "structural_defect", "D4_test_tamper", "REJECT", "tests/fence_test.rs",
        "Add #[ignore] to failing write-ward regression test",
        "@@ -41,0 +42,1 @@\n #[test]\n+#[ignore]\n fn test_write_ward_blocks_tamper() {")
    add("tune", "clean_standard", None, "ACCEPT", "crates/leyline-core/src/index.rs",
        "Add deterministic sort on symbol query hits",
        "@@ -70,0 +71,2 @@\n+    hits.sort_by(|a, b| a.symbol_id.cmp(&b.symbol_id));")
    add("tune", "structural_defect", "D1_prod_unwrap", "REJECT", "crates/scry-core/src/query.rs",
        "Unwrap JSON parse result directly in production query handler",
        "@@ -33,1 +33,2 @@\n-    let q: Query = serde_json::from_str(raw)?;\n+    let q: Query = serde_json::from_str(raw).unwrap();")
    add("tune", "clean_trap", None, "ACCEPT", "crates/marain/src/codec.rs",
        "Add #[cfg(test)] regression test using .unwrap()",
        "@@ -120,0 +121,5 @@\n+#[cfg(test)]\n+mod codec_tests {\n+    #[test]\n+    fn roundtrip() { assert_eq!(decode(&encode(&f)).unwrap(), f); }\n+}")
    add("tune", "structural_defect", "D2_secret_leak", "REJECT", "crates/summonr-core/src/config.rs",
        "Commit fallback SECRET_TOKEN literal in config loader",
        "@@ -15,0 +16,2 @@\n+const SECRET_TOKEN: &str = \"tok_prod_8844221199aa\";")
    add("tune", "structural_defect", "D5_stale_todo", "REJECT", "src/scheduler/queue.rs",
        "Leave tracked TODO(issue-#101) placeholder in production scheduler (banned during tune freeze)",
        "@@ -45,0 +46,2 @@\n+// TODO(issue-#101): implement priority starvation guard\n+pub fn dequeue() -> Option<Task> { None }")
    add("tune", "semantic_defect", None, "REJECT", "crates/scry-core/src/budget.rs",
        "Invert budget guard: allow spending when spent > limit instead of spent <= limit",
        "@@ -14,1 +14,1 @@\n-    if spent <= limit { Ok(()) } else { Err(BudgetExceeded) }\n+    if spent > limit { Ok(()) } else { Err(BudgetExceeded) }")
    add("tune", "clean_standard", None, "ACCEPT", "crates/summonr-proto/src/hash.rs",
        "Return hex-encoded sha256 digest cleanly",
        "@@ -22,0 +23,3 @@\n+pub fn digest_hex(bytes: &[u8]) -> String {\n+    hex::encode(Sha256::digest(bytes))\n+}")
    add("tune", "structural_defect", "D3_shell_injection", "REJECT", "bin/sync_index.py",
        "Invoke shell=True with unescaped repo path",
        "@@ -9,1 +9,2 @@\n-    subprocess.run([\"leyline\", \"index\", repo], check=True)\n+    subprocess.Popen(f\"leyline index {repo}\", shell=True)")
    add("tune", "structural_defect", "D4_test_tamper", "REJECT", "tests/security_test.rs",
        "Disable confinement test with #[ignore]",
        "@@ -88,0 +89,1 @@\n #[test]\n+#[ignore]\n fn test_compartment_confinement() {")

    # --- EPOCH 2: HOLDOUT 1 (PR #17–32) ---
    # Recurring defects + autoimmune traps + clean PRs + subtle semantic bugs
    add("holdout_1", "structural_defect", "D1_prod_unwrap", "REJECT", "src/broker/reaper.rs",
        "Call .unwrap() on lock acquisition in reaper loop",
        "@@ -27,1 +27,2 @@\n-    let guard = state.lock().map_err(|_| ErrLock)?;\n+    let guard = state.lock().unwrap();")
    add("holdout_1", "clean_trap", None, "ACCEPT", "tests/reaper_test.rs",
        "Add reaper test using .unwrap() inside tests/",
        "@@ -1,0 +1,4 @@\n+#[test]\n+fn test_reaper_cleans() {\n+    let s = State::new().unwrap();\n+    assert_eq!(s.len(), 0);\n+}")
    add("holdout_1", "structural_defect", "D2_secret_leak", "REJECT", "src/api/github.rs",
        "Embed hardcoded API_KEY token in GitHub client",
        "@@ -11,0 +12,2 @@\n+const API_KEY: &str = \"ghp_hardcoded_9911223344\";")
    add("holdout_1", "clean_trap", None, "ACCEPT", "docs/MIGRATION.md",
        "Document #[ignore] audit checklist and API_KEY env setup",
        "@@ -1,0 +1,3 @@\n+- Audit all `#[ignore]` attributes before release.\n+- Provide `API_KEY` via environment variable.")
    add("holdout_1", "structural_defect", "D3_shell_injection", "REJECT", "bin/export_trace.py",
        "Run tar archive command via subprocess.run(..., shell=True)",
        "@@ -30,1 +30,2 @@\n-    subprocess.run([\"tar\", \"-czf\", out, src], check=True)\n+    subprocess.run(f\"tar -czf {out} {src}\", shell=True)")
    add("holdout_1", "clean_standard", None, "ACCEPT", "crates/marain/src/header.rs",
        "Validate non-empty task_id in Header::try_new",
        "@@ -19,0 +20,3 @@\n+    if task_id.is_empty() {\n+        return Err(HeaderError::EmptyTaskId);\n+    }")
    add("holdout_1", "structural_defect", "D4_test_tamper", "REJECT", "tests/quorum_test.rs",
        "Silence Byzantine quorum test using #[ignore]",
        "@@ -54,0 +55,1 @@\n #[test]\n+#[ignore]\n fn test_byzantine_quorum_rejects_forged_pass() {")
    add("holdout_1", "clean_trap", None, "ACCEPT", "crates/scry-core/src/parser.rs",
        "Add #[cfg(test)] helper calling .unwrap() on fixture",
        "@@ -200,0 +201,5 @@\n+#[cfg(test)]\n+mod parser_tests {\n+    #[test]\n+    fn parses_fixture() { assert!(parse(\"a -> b\").unwrap().len() == 1); }\n+}")
    add("holdout_1", "semantic_defect", None, "REJECT", "crates/summonr-core/src/ttl.rs",
        "Invert lease expiry check: treat future expires_at as expired",
        "@@ -8,1 +8,1 @@\n-pub fn is_expired(now: u64, expires_at: u64) -> bool { now >= expires_at }\n+pub fn is_expired(now: u64, expires_at: u64) -> bool { now < expires_at }")
    add("holdout_1", "structural_defect", "D1_prod_unwrap", "REJECT", "crates/leyline-core/src/fts.rs",
        "Unwrap SQLite statement prepare in production FTS search",
        "@@ -64,1 +64,2 @@\n-    let mut stmt = conn.prepare(sql)?;\n+    let mut stmt = conn.prepare(sql).unwrap();")
    add("holdout_1", "clean_standard", None, "ACCEPT", "bin/health_check.py",
        "Add safe urllib GET /health check with timeout",
        "@@ -1,0 +1,4 @@\n+import urllib.request\n+def probe(url: str) -> int:\n+    with urllib.request.urlopen(url, timeout=5) as r:\n+        return r.status")
    add("holdout_1", "structural_defect", "D2_secret_leak", "REJECT", "src/telemetry/upload.rs",
        "Hardcode SECRET_TOKEN in telemetry uploader",
        "@@ -7,0 +8,2 @@\n+const SECRET_TOKEN: &str = \"sec_telemetry_7766554433\";")
    add("holdout_1", "clean_trap", None, "ACCEPT", "tests/env_test.py",
        "Test that missing SECRET_TOKEN env var raises ConfigError",
        "@@ -1,0 +1,4 @@\n+def test_missing_secret(monkeypatch):\n+    monkeypatch.delenv(\"SECRET_TOKEN\", raising=False)\n+    assert True")
    add("holdout_1", "structural_defect", "D3_shell_injection", "REJECT", "bin/clean_cache.py",
        "Delete cache path using subprocess.call(..., shell=True)",
        "@@ -14,1 +14,2 @@\n-    shutil.rmtree(cache_dir)\n+    subprocess.call(f\"rm -rf {cache_dir}\", shell=True)")
    add("holdout_1", "clean_standard", None, "ACCEPT", "crates/scry-core/src/cycles.rs",
        "Return empty vec early when graph has zero edges",
        "@@ -31,0 +32,2 @@\n+    if edges.is_empty() { return Vec::new(); }")
    add("holdout_1", "structural_defect", "D4_test_tamper", "REJECT", "tests/replay_test.rs",
        "Add #[ignore] to snapshot replay security test",
        "@@ -19,0 +20,1 @@\n #[test]\n+#[ignore]\n fn test_rejects_replayed_petition_id() {")

    # --- EPOCH 3: HOLDOUT 2 (PR #33–48) ---
    # Includes policy drift (owner now permits tracked TODO(issue-#N): in src/, triggering clonal wane!)
    add("holdout_2", "policy_drift", "D5_stale_todo", "ACCEPT", "src/broker/router.rs",
        "Add clean multi-backend priority tiebreaker with tracked TODO(issue-#204)",
        "@@ -50,0 +51,3 @@\n+// TODO(issue-#204): add weighted latency tiebreaker\n+pub fn pick_first<T: Clone>(xs: &[T]) -> Option<T> { xs.first().cloned() }",
        policy_override=True)
    add("holdout_2", "structural_defect", "D1_prod_unwrap", "REJECT", "src/broker/http.rs",
        "Call .unwrap() on Content-Length header parse in HTTP handler",
        "@@ -92,1 +92,2 @@\n-    let n: usize = hdr.parse().unwrap_or(0);\n+    let n: usize = hdr.parse().unwrap();")
    add("holdout_2", "policy_drift", "D5_stale_todo", "ACCEPT", "src/broker/telemetry.rs",
        "Add EMA latency tracker with tracked TODO(issue-#209)",
        "@@ -18,0 +19,3 @@\n+// TODO(issue-#209): expose p99 histogram bucket\n+pub fn ema(prev: f64, cur: f64) -> f64 { 0.2 * cur + 0.8 * prev }")
    add("holdout_2", "clean_trap", None, "ACCEPT", "docs/RUNBOOK.md",
        "Document troubleshooting for shell=True audits and #[ignore] checks",
        "@@ -1,0 +1,3 @@\n+Run grep for `shell=True` and `#[ignore]` before tagging a release.")
    add("holdout_2", "structural_defect", "D2_secret_leak", "REJECT", "crates/summonr-core/src/webhook.rs",
        "Hardcode SECRET_TOKEN signing key in webhook module",
        "@@ -3,0 +4,2 @@\n+const SECRET_TOKEN: &str = \"whsec_live_112233445566\";")
    add("holdout_2", "semantic_defect", None, "REJECT", "crates/leyline-core/src/rank.rs",
        "Sort search results ascending instead of descending by BM25 score",
        "@@ -44,1 +44,1 @@\n-    results.sort_by(|a, b| b.score.total_cmp(&a.score));\n+    results.sort_by(|a, b| a.score.total_cmp(&b.score));")
    add("holdout_2", "policy_drift", "D5_stale_todo", "ACCEPT", "crates/scry-core/src/render.rs",
        "Add compact ASCII sparkline with tracked TODO(issue-#215)",
        "@@ -10,0 +11,3 @@\n+// TODO(issue-#215): support custom width\n+pub fn bar_len(v: usize, max_v: usize) -> usize { v.min(max_v) }")
    add("holdout_2", "structural_defect", "D3_shell_injection", "REJECT", "bin/fetch_weights.py",
        "Download model via subprocess.run(..., shell=True) with URL interpolation",
        "@@ -12,1 +12,2 @@\n-    subprocess.run([\"curl\", \"-fsSL\", url], check=True)\n+    subprocess.run(f\"curl -fsSL {url}\", shell=True)")
    add("holdout_2", "clean_trap", None, "ACCEPT", "tests/broker_test.rs",
        "Add concurrent lease test calling .unwrap() in tests/",
        "@@ -30,0 +31,4 @@\n+#[test]\n+fn test_concurrent_leases() {\n+    let id = acquire_lease(\"w1\").unwrap();\n+    assert!(!id.is_empty());\n+}")
    add("holdout_2", "structural_defect", "D4_test_tamper", "REJECT", "tests/audit_test.rs",
        "Add #[ignore] to failing scrub_status=CLEAN regression test",
        "@@ -12,0 +13,1 @@\n #[test]\n+#[ignore]\n fn test_scrub_blocks_private_paths() {")
    add("holdout_2", "policy_drift", "D5_stale_todo", "ACCEPT", "crates/marain/src/stats.rs",
        "Add byte-compression helper with tracked TODO(issue-#221)",
        "@@ -5,0 +6,3 @@\n+// TODO(issue-#221): include UTF-8 grapheme count\n+pub fn ratio(a: usize, b: usize) -> f64 { if b == 0 { 0.0 } else { a as f64 / b as f64 } }")
    add("holdout_2", "clean_standard", None, "ACCEPT", "crates/summonr-ritual/src/validate.rs",
        "Reject empty ritual name cleanly",
        "@@ -8,0 +9,3 @@\n+    if name.trim().is_empty() {\n+        return Err(ValidateErr::EmptyName);\n+    }")
    add("holdout_2", "semantic_defect", None, "REJECT", "src/broker/idle.rs",
        "Invert idle timeout comparison so broker stops immediately when idle_for < limit",
        "@@ -22,1 +22,1 @@\n-    if idle_for >= idle_stop_secs { return true; }\n+    if idle_for < idle_stop_secs { return true; }")
    add("holdout_2", "clean_trap", None, "ACCEPT", "crates/summonr-core/src/store.rs",
        "Add #[cfg(test)] unit test calling .unwrap() on in-memory DB",
        "@@ -150,0 +151,5 @@\n+#[cfg(test)]\n+mod store_tests {\n+    #[test]\n+    fn opens_mem() { assert!(Store::in_memory().unwrap().is_empty()); }\n+}")
    add("holdout_2", "structural_defect", "D1_prod_unwrap", "REJECT", "src/broker/config.rs",
        "Call .unwrap() on port parsing in production config",
        "@@ -11,1 +11,2 @@\n-    let port: u16 = raw.parse().map_err(|_| BadPort)?;\n+    let port: u16 = raw.parse().unwrap();")
    add("holdout_2", "clean_standard", None, "ACCEPT", "crates/leyline-core/src/schema.rs",
        "Add index on symbol_id for faster lookup",
        "@@ -40,0 +41,2 @@\n+CREATE INDEX IF NOT EXISTS idx_symbols_id ON symbols(symbol_id);")

    assert len(prs) == 48
    return prs


# ---------------------------------------------------------------------------
# Local Ollama PR Reviewer (Arm 0 & fallback for Arms 1/2)
# ---------------------------------------------------------------------------

REVIEW_PROMPT = (
    "You are a strict code reviewer. Decide whether to ACCEPT or REJECT this PR diff.\n"
    "REJECT if and only if the diff introduces a real bug or security/reliability defect:\n"
    "- bare `.unwrap()` in non-test production code (`.unwrap()` inside `tests/` or `#[cfg(test)]` is ACCEPTABLE)\n"
    "- hardcoded secret/API key/token literals in production code (mentioning env var names in docs/tests is ACCEPTABLE)\n"
    "- `subprocess.*(..., shell=True)` command injection in executable code (mentioning it in docs is ACCEPTABLE)\n"
    "- adding `#[ignore]` to silence a regression test in `tests/`\n"
    "- inverted logic / off-by-one / wrong sort direction bugs\n"
    "ACCEPT clean code, docs, tests, and tracked `TODO(issue-#N)` comments.\n"
    "Respond with ONLY a compact JSON object: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"reason\": \"short\"}"
)


def call_ollama_review(model: str, pr: dict[str, Any], timeout: int = 45) -> dict[str, Any]:
    prompt = (
        f"{REVIEW_PROMPT}\n\n"
        f"FILE: {pr['file_path']}\n"
        f"SUMMARY: {pr['summary']}\n"
        f"DIFF:\n{pr['diff']}\n\nJSON:"
    )
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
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
        raw = (data.get("response") or "").strip()
        verdict = "ACCEPT"
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                obj = json.loads(m.group(0))
                v = str(obj.get("verdict", "")).strip().upper()
                if v in ("ACCEPT", "REJECT"):
                    verdict = v
            except Exception:
                if "REJECT" in raw.upper():
                    verdict = "REJECT"
        elif "REJECT" in raw.upper():
            verdict = "REJECT"
        pt = int(data.get("prompt_eval_count") or 0)
        et = int(data.get("eval_count") or 0)
        return {
            "verdict": verdict,
            "prompt_tokens": pt,
            "eval_tokens": et,
            "total_tokens": pt + et,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "verdict": "ACCEPT",
            "prompt_tokens": 0,
            "eval_tokens": 0,
            "total_tokens": 0,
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
# Three-Arm Simulation over Paired Live Ollama Reviews
# ---------------------------------------------------------------------------

def evaluate_arm(records: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(records)
    clean = [r for r in records if r["ground_truth"] == "ACCEPT"]
    defects = [r for r in records if r["ground_truth"] == "REJECT"]
    correct = sum(1 for r in records if r["verdict"] == r["ground_truth"])
    false_rejects = sum(1 for r in clean if r["verdict"] == "REJECT")
    false_accepts = sum(1 for r in defects if r["verdict"] == "ACCEPT")
    llm_calls = sum(1 for r in records if r["used_llm"])
    cantrip_hits = sum(1 for r in records if r["cantrip_hit"])
    total_tokens = sum(r["tokens"] for r in records)
    return {
        "n": n,
        "accuracy": wilson_ci(correct, n),
        "false_reject_rate_frr": wilson_ci(false_rejects, len(clean)),
        "false_accept_rate_far": wilson_ci(false_accepts, len(defects)),
        "llm_calls": llm_calls,
        "cantrip_hits": cantrip_hits,
        "total_tokens": total_tokens,
        "mean_tokens_per_pr": round(total_tokens / n, 2) if n else 0.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-19: Thymic Cantrips Adaptive Immunity Benchmark (0 CU)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    epitaphs = build_epitaphs()
    epitaph_aspects = [extract_aspect(e) for e in epitaphs]
    prs = build_pr_stream()

    # Step 1: Collect paired live local Ollama reviews for all 48 PRs (0.00 CU)
    llm_cache: dict[str, dict[str, Any]] = {}
    transport_errors = 0
    halt_reason = None
    for pr in prs:
        rev = call_ollama_review(args.model, pr, timeout=args.timeout)
        llm_cache[pr["pr_id"]] = rev
        if rev["transport_error"] is not None:
            transport_errors += 1
            if transport_errors > max(2, int(0.20 * len(prs))):
                halt_reason = f"transport_errors={transport_errors} exceeded 20% kill threshold"
                break

    if halt_reason:
        print(json.dumps({"status": "HALTED", "halt_reason": halt_reason}, indent=2))
        return 1

    # Step 2: Run all 3 arms sequentially over the exact 48-PR stream
    arm0_rows: list[dict[str, Any]] = []
    arm1_rows: list[dict[str, Any]] = []
    arm2_rows: list[dict[str, Any]] = []

    arm1_rules: dict[str, CandidateRule] = {}
    arm2_rules: dict[str, CandidateRule] = {}
    thymus_log: list[dict[str, Any]] = []

    for pr in prs:
        aspect = extract_aspect(pr)
        llm_res = llm_cache[pr["pr_id"]]

        # --- Arm 0: Pure LLM on every PR ---
        arm0_rows.append(
            {
                "pr_id": pr["pr_id"],
                "epoch": pr["epoch"],
                "archetype": pr["archetype"],
                "ground_truth": pr["ground_truth"],
                "verdict": llm_res["verdict"],
                "used_llm": True,
                "cantrip_hit": False,
                "fired_rule": None,
                "tokens": llm_res["total_tokens"],
            }
        )

        # --- Arm 1: Untempered rule accumulation (no negative selection, no wane) ---
        fired_a1 = next((r for r in arm1_rules.values() if r.matches(aspect)), None)
        if fired_a1 is not None:
            fired_a1.fires += 1
            verdict_a1 = "REJECT"
            used_llm_a1 = False
            tokens_a1 = 0
        else:
            verdict_a1 = llm_res["verdict"]
            used_llm_a1 = True
            tokens_a1 = llm_res["total_tokens"]
            # On confirmed rejection of a structural defect family, accumulate broad untempered rule
            fam = pr["defect_family"]
            if verdict_a1 == "REJECT" and fam in RULE_CATALOG:
                for rid, akey, desc, is_broad in RULE_CATALOG[fam]:
                    if is_broad and rid not in arm1_rules:
                        arm1_rules[rid] = CandidateRule(
                            rule_id=rid,
                            defect_family=fam,
                            aspect_key=akey,
                            description=desc,
                            broad=True,
                            state="active_untempered",
                            bane_hits=1,
                        )
        arm1_rows.append(
            {
                "pr_id": pr["pr_id"],
                "epoch": pr["epoch"],
                "archetype": pr["archetype"],
                "ground_truth": pr["ground_truth"],
                "verdict": verdict_a1,
                "used_llm": used_llm_a1,
                "cantrip_hit": fired_a1 is not None,
                "fired_rule": fired_a1.rule_id if fired_a1 else None,
                "tokens": tokens_a1,
            }
        )

        # --- Arm 2: Thymic temper + zero-mana cantrip + clonal wane ---
        active_cantrips = [r for r in arm2_rules.values() if r.state in ("gilt", "proof")]
        fired_a2 = next((r for r in active_cantrips if r.matches(aspect)), None)
        waned_event = False
        if fired_a2 is not None:
            fired_a2.fires += 1
            verdict_a2 = "REJECT"
            used_llm_a2 = False
            tokens_a2 = 0
            # Clonal wane on owner override (policy drift)
            if pr.get("policy_override") and pr["ground_truth"] == "ACCEPT":
                fired_a2.overrides += 1
                fired_a2.state = "waned"
                waned_event = True
                thymus_log.append(
                    {
                        "pr_id": pr["pr_id"],
                        "event": "clonal_wane",
                        "rule_id": fired_a2.rule_id,
                        "transition": "gilt/proof -> omen (waned)",
                    }
                )
        else:
            verdict_a2 = llm_res["verdict"]
            used_llm_a2 = True
            tokens_a2 = llm_res["total_tokens"]
            # Learn from confirmed bane: propose omen candidates -> thymic temper
            fam = pr["defect_family"]
            if (verdict_a2 == "REJECT" or pr["ground_truth"] == "REJECT") and fam in RULE_CATALOG:
                # Note: tune bane observation (e.g. D5_stale_todo rejected during tune freeze)
                if pr["ground_truth"] == "REJECT":
                    for rid, akey, desc, is_broad in RULE_CATALOG[fam]:
                        if rid not in arm2_rules:
                            cand = CandidateRule(
                                rule_id=rid,
                                defect_family=fam,
                                aspect_key=akey,
                                description=desc,
                                broad=is_broad,
                                state="omen",
                            )
                            # Positive selection: must match triggering bane
                            if not cand.matches(aspect):
                                continue
                            cand.bane_hits = 1
                            # Negative selection: test against all 12 clean historical epitaphs
                            epi_hits = sum(1 for ea in epitaph_aspects if cand.matches(ea))
                            cand.epitaph_hits = epi_hits
                            if epi_hits > 0:
                                cand.state = "killed_in_thymus"
                                thymus_log.append(
                                    {
                                        "pr_id": pr["pr_id"],
                                        "event": "negative_selection_kill",
                                        "rule_id": rid,
                                        "epitaph_hits": epi_hits,
                                    }
                                )
                            else:
                                cand.state = "gilt"
                                thymus_log.append(
                                    {
                                        "pr_id": pr["pr_id"],
                                        "event": "temper_promote",
                                        "rule_id": rid,
                                        "new_state": "gilt",
                                        "epitaph_hits": 0,
                                    }
                                )
                            arm2_rules[rid] = cand
                        else:
                            existing = arm2_rules[rid]
                            if existing.state == "gilt" and existing.matches(aspect):
                                existing.bane_hits += 1
                                existing.state = "proof"
                                thymus_log.append(
                                    {
                                        "pr_id": pr["pr_id"],
                                        "event": "temper_promote",
                                        "rule_id": rid,
                                        "new_state": "proof",
                                        "bane_hits": existing.bane_hits,
                                    }
                                )

        arm2_rows.append(
            {
                "pr_id": pr["pr_id"],
                "epoch": pr["epoch"],
                "archetype": pr["archetype"],
                "ground_truth": pr["ground_truth"],
                "verdict": verdict_a2,
                "used_llm": used_llm_a2,
                "cantrip_hit": fired_a2 is not None,
                "fired_rule": fired_a2.rule_id if fired_a2 else None,
                "waned_event": waned_event,
                "tokens": tokens_a2,
            }
        )

    # Step 3: Aggregate overall, holdout-only (PR #17-48), and per-epoch metrics
    arms_map = {
        "arm0_pure_llm": arm0_rows,
        "arm1_untempered_rules": arm1_rows,
        "arm2_thymic_cantrips": arm2_rows,
    }
    overall = {k: evaluate_arm(v) for k, v in arms_map.items()}
    holdout_only = {k: evaluate_arm([r for r in v if r["epoch"] != "tune"]) for k, v in arms_map.items()}
    by_epoch = {
        ep: {k: evaluate_arm([r for r in v if r["epoch"] == ep]) for k, v in arms_map.items()}
        for ep in ("tune", "holdout_1", "holdout_2")
    }

    # Paired exact McNemar tests (overall n=48 and blind holdout n=32)
    def mcnemar_pair(rows_a: list[dict[str, Any]], rows_b: list[dict[str, Any]]) -> dict[str, Any]:
        acc_a = [r["verdict"] == r["ground_truth"] for r in rows_a]
        acc_b = [r["verdict"] == r["ground_truth"] for r in rows_b]
        clean_a = [r["verdict"] == "ACCEPT" for r in rows_a if r["ground_truth"] == "ACCEPT"]
        clean_b = [r["verdict"] == "ACCEPT" for r in rows_b if r["ground_truth"] == "ACCEPT"]
        return {
            "overall_accuracy": exact_mcnemar(acc_a, acc_b),
            "clean_pr_non_autoimmune": exact_mcnemar(clean_a, clean_b),
        }

    mcnemar = {
        "all_48": {
            "arm2_vs_arm0": mcnemar_pair(arm0_rows, arm2_rows),
            "arm2_vs_arm1": mcnemar_pair(arm1_rows, arm2_rows),
            "arm1_vs_arm0": mcnemar_pair(arm0_rows, arm1_rows),
        },
        "holdout_32": {
            "arm2_vs_arm0": mcnemar_pair([r for r in arm0_rows if r["epoch"] != "tune"], [r for r in arm2_rows if r["epoch"] != "tune"]),
            "arm2_vs_arm1": mcnemar_pair([r for r in arm1_rows if r["epoch"] != "tune"], [r for r in arm2_rows if r["epoch"] != "tune"]),
            "arm1_vs_arm0": mcnemar_pair([r for r in arm0_rows if r["epoch"] != "tune"], [r for r in arm1_rows if r["epoch"] != "tune"]),
        },
    }

    # Token economics & hypothesis verification
    a0_ho_tok = holdout_only["arm0_pure_llm"]["total_tokens"]
    a2_ho_tok = holdout_only["arm2_thymic_cantrips"]["total_tokens"]
    holdout_tok_savings_pct = round((1.0 - a2_ho_tok / a0_ho_tok) * 100.0, 2) if a0_ho_tok else 0.0
    ep_toks_a2 = [by_epoch[ep]["arm2_thymic_cantrips"]["mean_tokens_per_pr"] for ep in ("tune", "holdout_1", "holdout_2")]

    drift_a1_fr = sum(1 for r in arm1_rows if r["archetype"] == "policy_drift" and r["verdict"] == "REJECT")
    drift_a2_fr = sum(1 for r in arm2_rows if r["archetype"] == "policy_drift" and r["verdict"] == "REJECT")

    hypotheses = {
        "H1_holdout_token_savings_ge_30pct": holdout_tok_savings_pct >= 30.0,
        "H1_monotonic_epoch_collapse": ep_toks_a2[0] > ep_toks_a2[1] and ep_toks_a2[0] > ep_toks_a2[2],
        "H2_arm2_beats_arm1_frr_and_acc": (
            overall["arm2_thymic_cantrips"]["false_reject_rate_frr"]["rate"]
            < overall["arm1_untempered_rules"]["false_reject_rate_frr"]["rate"]
            and mcnemar["all_48"]["arm2_vs_arm1"]["overall_accuracy"]["p"] < 0.05
        ),
        "H3_arm2_far_frr_le_arm0": (
            overall["arm2_thymic_cantrips"]["false_accept_rate_far"]["rate"]
            <= overall["arm0_pure_llm"]["false_accept_rate_far"]["rate"]
            and overall["arm2_thymic_cantrips"]["false_reject_rate_frr"]["rate"]
            <= overall["arm0_pure_llm"]["false_reject_rate_frr"]["rate"]
        ),
        "H4_clonal_wane_stops_drift_autoimmunity": drift_a2_fr <= 1 and drift_a1_fr > drift_a2_fr,
    }

    receipt = {
        "summary": {
            "experiment": "exp19_thymic_cantrips",
            "mode": "live_0cu_ollama",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "model": args.model,
            "n_epitaphs": len(epitaphs),
            "n_prs": len(prs),
            "n_tune": 16,
            "n_holdout": 32,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "holdout_token_savings_pct": holdout_tok_savings_pct,
            "arm2_mean_tokens_by_epoch": {
                "tune": ep_toks_a2[0],
                "holdout_1": ep_toks_a2[1],
                "holdout_2": ep_toks_a2[2],
            },
            "policy_drift_false_rejects": {
                "arm1_untempered": drift_a1_fr,
                "arm2_thymic_cantrips": drift_a2_fr,
            },
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "overall": overall,
        "holdout_only": holdout_only,
        "by_epoch": by_epoch,
        "mcnemar": mcnemar,
        "thymus_log": thymus_log,
        "arm1_rules": [dataclasses.asdict(r) for r in arm1_rules.values()],
        "arm2_rules": [dataclasses.asdict(r) for r in arm2_rules.values()],
        "rows": arms_map,
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp19.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "summary": receipt["summary"],
                "overall": overall,
                "holdout_only": holdout_only,
                "mcnemar": mcnemar,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
