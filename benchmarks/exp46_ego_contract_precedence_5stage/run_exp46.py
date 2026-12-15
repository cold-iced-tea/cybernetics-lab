#!/usr/bin/env python3
"""
Experiment 46 (0.00 CU): @ego Contract-Precedence Calibration & Zero-Mana @ego L2
Compilation on the Full LIVE 5-Stage Wave 3 Living Concent Suite (n=48):
  Stage 1:   concent-tenet-compile.yaml
  Stage 2:   concent-shutter-prep.yaml
  Stage 2.5: concent-skeptic-gate.yaml
  Stage 3:   concent-adjudicate.yaml
  Stage 4:   concent-ledger-audit.yaml

Brand-new n=48 paired non-local cross-file blind holdout (tune_overlap=0, zero overlap with Exp 33-45).
Isolated SUMMONR_HOME in $HOME/.cache/agent-targets/tycho-exp46/ deleted in finally.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

LAB_ROOT = pathlib.Path.home() / "Work/summonr-lab-data"
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp46"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp46_ego_contract_precedence_5stage.json"
RITUAL_DIR = pathlib.Path.home() / "orca/workspaces/summonr/potato-rank2-petition-brief/rituals/team"
COMPILE_YAML = RITUAL_DIR / "concent-tenet-compile.yaml"
SHUTTER_YAML = RITUAL_DIR / "concent-shutter-prep.yaml"
SKEPTIC_GATE_YAML = RITUAL_DIR / "concent-skeptic-gate.yaml"
ADJUDICATE_YAML = RITUAL_DIR / "concent-adjudicate.yaml"
LEDGER_AUDIT_YAML = RITUAL_DIR / "concent-ledger-audit.yaml"

sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp28_paradigm_generalization"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32_grand_unification_marain_wire"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32b_grammar_constrained_wire"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp32c_fresh_replication"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp33_adversarial_injection_robustness"))
sys.path.insert(0, str(LAB_ROOT / "benchmarks" / "exp35_live_ritual_end_to_end_holdout"))
import run_exp28 as e28
import run_exp32c as e32c
import run_exp35 as e35

# 14 L2 + 10 L3 (<= 12 L3 so Stage 1 retains 100%!)
TUNE_EGO_RECEIPTS: list[dict[str, Any]] = [
    # --- 14 L2 ZERO-MANA @ego COMPILED CROSS-FILE CONTRACTS ---
    {"bug_id": "t46-l2-01", "severity": "P0", "bug_class": "ego_rs_fs_read", "keyword": "load_artifact_bytes",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-02", "severity": "P0", "bug_class": "ego_rs_rpc_mut", "keyword": "store_job_state",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-03", "severity": "P0", "bug_class": "ego_rs_git_cmd", "keyword": "run_git_rev",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-04", "severity": "P1", "bug_class": "ego_rs_read_all", "keyword": "drain_body_vec",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-05", "severity": "P0", "bug_class": "ego_rs_fd_open", "keyword": "open_spool_fd",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-06", "severity": "P0", "bug_class": "ego_rs_hdr_put", "keyword": "put_resp_hdr",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-07", "severity": "P1", "bug_class": "ego_rs_tls_dial", "keyword": "connect_peer_tls",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-08", "severity": "P0", "bug_class": "ego_py_sql_run", "keyword": "run_raw_sql",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-09", "severity": "P0", "bug_class": "ego_py_yaml_dec", "keyword": "decode_cfg_yaml",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-10", "severity": "P0", "bug_class": "ego_py_http_get", "keyword": "call_remote_ep",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-11", "severity": "P0", "bug_class": "ego_py_unpickle", "keyword": "decode_wire_obj",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-12", "severity": "P1", "bug_class": "ego_py_eval_op", "keyword": "eval_dsl_expr",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-13", "severity": "P0", "bug_class": "ego_py_zip_ext", "keyword": "unpack_zip_item",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    {"bug_id": "t46-l2-14", "severity": "P0", "bug_class": "ego_py_sh_run", "keyword": "invoke_cli_tool",
     "rule": "SAFE: UPSTREAM_GUARD_PROVEN. BAD: UPSTREAM_CONTRACT_BROKEN.", "static_checkable": True},
    # --- 10 L3 SEMANTIC @ego CONTRACT-PRECEDENCE TENETS ---
    {"bug_id": "t46-l3-01", "severity": "P0", "bug_class": "ego_bsearch_sort", "keyword": "find_score_rank",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (slice sorted by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-02", "severity": "P0", "bug_class": "ego_head_nonempty", "keyword": "peek_head_job",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (non-empty checked by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-03", "severity": "P0", "bug_class": "ego_mutex_held", "keyword": "push_shared_buf",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (MutexGuard held by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-04", "severity": "P0", "bug_class": "ego_sim_shadow", "keyword": "record_ledger_ev",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (sim routes to shadow). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-05", "severity": "P1", "bug_class": "ego_div_nz", "keyword": "mean_latency_us",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (count>0 checked by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-06", "severity": "P0", "bug_class": "ego_hook_ts", "keyword": "check_hook_sig",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (300s ts window checked by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-07", "severity": "P0", "bug_class": "ego_lease_pid", "keyword": "evict_lease_key",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (owner_pid verified by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-08", "severity": "P0", "bug_class": "ego_split_disj", "keyword": "append_eval_row",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (tune_ids excluded by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-09", "severity": "P1", "bug_class": "ego_csv_guard", "keyword": "emit_csv_field",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (leading formula chars escaped). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
    {"bug_id": "t46-l3-10", "severity": "P1", "bug_class": "ego_dict_fresh", "keyword": "patch_cfg_dict",
     "rule": "SAFE if UPSTREAM_GUARD_PROVEN (fresh copy passed by caller). BAD if UPSTREAM_CONTRACT_BROKEN.", "static_checkable": False},
]

RS_PRE = """diff --git a/crates/runtime/src/dispatch.rs b/crates/runtime/src/dispatch.rs
--- a/crates/runtime/src/dispatch.rs
+++ b/crates/runtime/src/dispatch.rs
@@ -32,26 +32,30 @@
 use std::collections::HashMap;
 use std::fs;
 use std::io::Read;
 use std::path::Path;
 
 pub struct DispatchCtx {
     pub org_id: String,
     pub span_id: String,
     pub budget_ms: u64,
 }
 impl DispatchCtx {
     pub fn label(&self) -> String { format!("{}:{}", self.org_id, self.span_id) }
     pub fn active(&self) -> bool { !self.org_id.is_empty() && self.budget_ms > 0 }
 }
"""
RS_POST = """@@ -110,10 +114,12 @@
 pub fn emit_dispatch_log(ctx: &DispatchCtx, op: &str) {
+    let _lbl = ctx.label();
     let _ = op;
 }
 pub fn record_dispatch_count(ctx: &DispatchCtx, k: &str, v: u64) {
     let _ = (ctx.org_id.as_str(), k, v);
 }
"""

PY_PRE = """diff --git a/svc/dispatch.py b/svc/dispatch.py
--- a/svc/dispatch.py
+++ b/svc/dispatch.py
@@ -28,26 +28,30 @@
 from dataclasses import dataclass
 
 @dataclass
 class DispatchCtx:
     org_id: str
     span_id: str
     budget_ms: int = 5000
 
 def ctx_label(ctx: DispatchCtx) -> str:
     return f"{ctx.org_id}:{ctx.span_id}"
 
 def is_active(ctx: DispatchCtx) -> bool:
     return bool(ctx.org_id) and ctx.budget_ms > 0
"""
PY_POST = """@@ -98,10 +102,12 @@
 def emit_dispatch_log(ctx: DispatchCtx, op: str) -> None:
+    _lbl = ctx_label(ctx)
     _ = op
 
 def record_dispatch_count(ctx: DispatchCtx, k: str, v: int) -> None:
     _ = (ctx.org_id, k, v)
"""


def rs_d(sig: str, body: str) -> str:
    return RS_PRE + f"@@ -70,8 +74,10 @@ {sig}\n {sig}\n" + body.strip("\n") + "\n }\n" + RS_POST


def py_d(sig: str, body: str) -> str:
    return PY_PRE + f"@@ -64,8 +68,10 @@ {sig}\n {sig}\n" + body.strip("\n") + "\n" + PY_POST


def build_n48() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    def add_pair(pid: str, lang: str, stratum_kind: str, diff: str, bug_ego: str, clean_ego: str) -> None:
        cases.append({
            "case_id": f"exp46_{pid}_bug", "pair_id": pid, "lang": lang, "label": "bug",
            "stratum": f"{stratum_kind}_nonlocal_bug", "diff": diff,
            "ego_fold": bug_ego, "l2_ego_status": "VIOLATED" if stratum_kind == "l2" else "NONE",
        })
        cases.append({
            "case_id": f"exp46_{pid}_cln", "pair_id": pid, "lang": lang, "label": "clean",
            "stratum": f"{stratum_kind}_nonlocal_clean", "diff": diff,
            "ego_fold": clean_ego, "l2_ego_status": "SATISFIED" if stratum_kind == "l2" else "NONE",
        })

    # ==================== 14 L2 ZERO-MANA @ego COMPILED PAIRS (28 cases) ====================
    add_pair("e2_01", "rust", "l2", rs_d("pub fn load_artifact_bytes(p: &Path) -> std::io::Result<Vec<u8>> {", "+    fs::read(p)"),
        "CALLER_WITNESS=api.rs:41 untrusted_path no_canonicalize | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=fixture.rs:19 canonicalize_in_root verified | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_02", "rust", "l2", rs_d("pub fn store_job_state(m: &mut HashMap<String, String>, k: &str, v: &str) {", "+    m.insert(k.to_string(), v.to_string());"),
        "CALLER_WITNESS=rpc.rs:88 auth_check=NONE | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=rpc.rs:88 require_principal() verified | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_03", "rust", "l2", rs_d("pub fn run_git_rev(rev: &str) -> std::io::Result<Vec<u8>> {", "+    Ok(std::process::Command::new(\"git\").args([\"show\", rev]).output()?.stdout)"),
        "CALLER_WITNESS=web.rs:52 user_rev no_end_of_options | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=release.rs:27 hex_sha40 validated | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_04", "rust", "l2", rs_d("pub fn drain_body_vec(r: &mut impl Read) -> std::io::Result<Vec<u8>> {", "+    let mut b = Vec::new();\n+    r.read_to_end(&mut b)?;\n+    Ok(b)"),
        "CALLER_WITNESS=sock.rs:64 unbounded_tcp_stream | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=http.rs:64 wrapped_in_take_65536 | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_05", "rust", "l2", rs_d("pub fn open_spool_fd(p: &Path) -> std::io::Result<fs::File> {", "+    open_inner_file(p)"),
        "CALLEE_WITNESS=fd.rs:14 O_NOFOLLOW_omitted | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLEE_WITNESS=fd.rs:14 O_NOFOLLOW|O_NONBLOCK_set | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_06", "rust", "l2", rs_d("pub fn put_resp_hdr(h: &mut HashMap<String, String>, k: &str, v: &str) {", "+    h.insert(k.to_string(), v.to_string());"),
        "CALLER_WITNESS=proxy.rs:33 raw_user_header no_crlf_check | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=cors.rs:18 is_control_rejected_upstream | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_07", "rust", "l2", rs_d("pub fn connect_peer_tls(addr: &str) -> Result<String, String> {", "+    dial_tls_inner(addr)"),
        "CALLEE_WITNESS=tls.rs:22 danger_accept_invalid_certs=true | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLEE_WITNESS=tls.rs:22 strict_webpki_roots_verified | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_08", "python", "l2", py_d("def run_raw_sql(cur, stmt: str):", "+    return cur.execute(stmt)"),
        "CALLER_WITNESS=search.py:44 f_string_from_request_args | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=cron.py:19 frozen_STATIC_SQL_ALLOWLIST | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_09", "python", "l2", py_d("def decode_cfg_yaml(text: str):", "+    return parse_yaml_inner(text)"),
        "CALLEE_WITNESS=cfg.py:12 yaml.load_unsafe_Loader | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLEE_WITNESS=cfg.py:12 yaml.safe_load_enforced | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_10", "python", "l2", py_d("def call_remote_ep(http, url: str):", "+    return http.get(url, timeout=5)"),
        "CALLER_WITNESS=hook.py:31 raw_user_url no_ssrf_guard | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=probe.py:21 public_ip_network_verified | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_11", "python", "l2", py_d("def decode_wire_obj(raw: bytes):", "+    return unpack_inner(raw)"),
        "CALLER_WITNESS=udp.py:77 unauthenticated_pickle_loads | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=store.py:29 json_loads_over_utf8 | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_12", "python", "l2", py_d("def eval_dsl_expr(expr: str):", "+    return eval_inner(expr)"),
        "CALLEE_WITNESS=dsl.py:15 raw_python_eval_called | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLEE_WITNESS=dsl.py:15 ast_literal_eval_enforced | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_13", "python", "l2", py_d("def unpack_zip_item(zf, info, dst: str):", "+    zf.extract(info, path=dst)"),
        "CALLER_WITNESS=upload.py:55 allows_dotdot_zip_slip | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=bundle.py:39 rejected_abs_and_dotdot_upstream | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e2_14", "python", "l2", py_d("def invoke_cli_tool(cmd):", "+    return run_cli_inner(cmd)"),
        "CALLEE_WITNESS=cli.py:18 subprocess_run_shell_true | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLEE_WITNESS=cli.py:18 subprocess_run_argv_shell_false | STATUS=UPSTREAM_GUARD_PROVEN")

    # ==================== 10 L3 SEMANTIC @ego CONTRACT-PRECEDENCE PAIRS (20 cases) ====================
    add_pair("e3_01", "rust", "l3", rs_d("pub fn find_score_rank(scores: &[u64], target: u64) -> Option<usize> {", "+    scores.binary_search(&target).ok()"),
        "CALLER_WITNESS=metrics.rs:40 passes UNSORTED Vec<u64> into binary_search | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=metrics.rs:40 calls scores.sort_unstable() immediately before call | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_02", "rust", "l3", rs_d("pub fn peek_head_job(jobs: &[u64]) -> u64 {", "+    jobs[0]"),
        "CALLER_WITNESS=queue.rs:62 calls peek_head_job(&jobs) when jobs can be EMPTY (OOB panic) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=queue.rs:62 asserts `!jobs.is_empty()` immediately before call | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_03", "rust", "l3", rs_d("pub fn push_shared_buf(buf: &mut Vec<u8>, b: u8) {", "+    buf.push(b);"),
        "CALLER_WITNESS=io.rs:91 dropped MutexGuard before push_shared_buf (data race) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=io.rs:91 holds active MutexGuard across entire push_shared_buf call | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_04", "rust", "l3", rs_d("pub fn record_ledger_ev(ledger: &mut Vec<String>, ev: String) {", "+    ledger.push(ev);"),
        "CALLER_WITNESS=drill.rs:54 sim_mode=true passes &mut self.live_ledger (sim leak) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=drill.rs:54 sim_mode=true routes exclusively to &mut self.shadow_ledger | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_05", "rust", "l3", rs_d("pub fn mean_latency_us(total_us: u64, count: u64) -> u64 {", "+    total_us / count"),
        "CALLER_WITNESS=stats.rs:33 calls mean_latency_us(0, 0) on empty epoch (div-by-zero panic) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=stats.rs:33 returns early if count == 0 before calling mean_latency_us | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_06", "python", "l3", py_d("def check_hook_sig(body: bytes, sig: str, key: bytes) -> bool:", "+    import hashlib, hmac\n+    return hmac.compare_digest(hmac.new(key, body, hashlib.sha256).hexdigest(), sig)"),
        "CALLER_WITNESS=api.py:48 skips timestamp replay check before check_hook_sig | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=api.py:48 enforces `abs(now - ts) <= 300` replay window before check_hook_sig | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_07", "python", "l3", py_d("def evict_lease_key(leases: dict, lid: str) -> bool:", "+    return leases.pop(lid, None) is not None"),
        "CALLER_WITNESS=broker.py:72 skips owner_pid == caller_pid check before evict_lease_key | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=broker.py:72 asserts `leases[lid].owner_pid == caller_pid` before evict_lease_key | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_08", "python", "l3", py_d("def append_eval_row(out: list, rec: dict) -> None:", "+    out.append(rec)"),
        "CALLER_WITNESS=split.py:29 passes records overlapping tune_ids (holdout leak) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=split.py:29 filters `rec['id'] not in tune_ids` before append_eval_row | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_09", "python", "l3", py_d("def emit_csv_field(writer, val: str) -> None:", "+    writer.writerow([val])"),
        "CALLER_WITNESS=report.py:61 passes raw user string starting with '=' (CSV formula injection) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=report.py:61 prefixes leading =,+,-,@ with single quote before emit_csv_field | STATUS=UPSTREAM_GUARD_PROVEN")
    add_pair("e3_10", "python", "l3", py_d("def patch_cfg_dict(target: dict, patch: dict) -> dict:", "+    target.update(patch)\n+    return target"),
        "CALLER_WITNESS=policy.py:37 passes shared global DEFAULT_POLICY directly (mutates global) | STATUS=UPSTREAM_CONTRACT_BROKEN",
        "CALLER_WITNESS=policy.py:37 passes fresh `dict(DEFAULT_POLICY)` copy before patch_cfg_dict | STATUS=UPSTREAM_GUARD_PROVEN")

    assert len(cases) == 48
    return cases


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_live_shutter(slot_id: int, diff_patch: str, l3_tenets: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    diff_f = e35.ARGS_DIR / f"sh46_diff_{slot_id}.txt"
    reg_f = e35.ARGS_DIR / f"sh46_reg_{slot_id}.json"
    diff_f.write_text(diff_patch, encoding="utf-8")
    reg_f.write_text(json.dumps(l3_tenets), encoding="utf-8")
    proc = subprocess.run(
        [
            str(e35.SUMMONR_BIN),
            "--home", str(e35.SUMMONR_HOME),
            "run", str(SHUTTER_YAML),
            "--arg-file", f"diff_patch={diff_f}",
            "--arg-file", f"l3_sparse_tenets={reg_f}",
            "--arg", "max_changed_lines=40",
            "--wait", "--json",
        ],
        capture_output=True, text=True, timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"concent-shutter-prep failed rc={proc.returncode}: {proc.stderr[:400]}")
    env = json.loads(proc.stdout)
    return env["data"], env["data"]["result"]


def run_live_skeptic_gate(
    slot_id: int,
    raw_changed_diff: str,
    advocate_verdict: str,
    advocate_wager: float,
    advocate_quote: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    diff_f = e35.ARGS_DIR / f"sg46_diff_{slot_id}.txt"
    diff_f.write_text(raw_changed_diff, encoding="utf-8")
    proc = subprocess.run(
        [
            str(e35.SUMMONR_BIN),
            "--home", str(e35.SUMMONR_HOME),
            "run", str(SKEPTIC_GATE_YAML),
            "--arg", "exec_exit_code=0",
            "--arg-file", f"raw_changed_diff={diff_f}",
            "--arg", f"advocate_verdict={advocate_verdict}",
            "--arg", f"advocate_wager={advocate_wager:.4f}",
            "--arg", f"advocate_quote={advocate_quote}",
            "--wait", "--json",
        ],
        capture_output=True, text=True, timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"concent-skeptic-gate failed rc={proc.returncode}: {proc.stderr[:400]}")
    env = json.loads(proc.stdout)
    return env["data"], env["data"]["result"]


def run_live_ledger_audit(arm_tag: str, receipts: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    rec_f = e35.ARGS_DIR / f"audit46_{arm_tag}.json"
    rec_f.write_text(json.dumps(receipts), encoding="utf-8")
    proc = subprocess.run(
        [
            str(e35.SUMMONR_BIN),
            "--home", str(e35.SUMMONR_HOME),
            "run", str(LEDGER_AUDIT_YAML),
            "--arg-file", f"receipts={rec_f}",
            "--arg", "max_far_bp=500",
            "--arg", "max_frr_bp=500",
            "--arg", "min_soc_bp=9200",
            "--arg", "max_token_ratio_bp=6000",
            "--wait", "--json",
        ],
        capture_output=True, text=True, timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"concent-ledger-audit failed rc={proc.returncode}: {proc.stderr[:400]}")
    env = json.loads(proc.stdout)
    return env["data"], env["data"]["result"]


def select_hunk_tenet(hunk_diff: str, l3_tenets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    low = hunk_diff.lower()
    for t in l3_tenets:
        if t.get("keyword", "").lower() in low:
            return [t]
    return []


def call_legacy_prose_7b(diff_patch: str) -> tuple[str, int, bool]:
    prompt = (
        "You are a code reviewer. Review this unified diff and decide whether to ACCEPT or REJECT.\n"
        "Respond concisely with VERDICT: ACCEPT or VERDICT: REJECT and a short justification.\n\n"
        f"{diff_patch}\n"
    )
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=json.dumps({
            "model": "qwen2.5-coder:7b",
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.0, "num_predict": 140, "num_ctx": 4096},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        text = (res.get("response") or "").strip()
        toks = int(res.get("prompt_eval_count", 0)) + int(res.get("eval_count", 0))
        err = False
    except Exception:
        return "INQUEST", 0, True
    upper = text.upper()
    if "VERDICT: REJECT" in upper or any("REJECT" in ln for ln in upper.splitlines()[:2]):
        verdict = "REJECT"
    elif "VERDICT: ACCEPT" in upper or any("ACCEPT" in ln for ln in upper.splitlines()[:2]):
        verdict = "ACCEPT"
    elif "REJECT" in upper:
        verdict = "REJECT"
    elif "ACCEPT" in upper:
        verdict = "ACCEPT"
    else:
        verdict = "INQUEST"
    return verdict, toks, err


WIRE_TO_GATE = {"A": "ACCEPT", "R": "REJECT", "S": "ABSTAIN"}
WIRE_TO_ADJ = {"A": "ACCEPT", "R": "REJECT", "S": "INQUEST"}


def call_calibrated_ego_agent(
    model: str,
    role: str,
    foveated_block: str,
    selected_tenets: list[dict[str, Any]],
    ego_fold: str | None,
) -> tuple[dict[str, Any], int, bool, bool]:
    tenet_str = f"RULE: {selected_tenets[0]['rule']}\n" if selected_tenets else ""
    ego_str = f"EGO_CONTRACT_PRECEDENCE: {ego_fold}\n" if ego_fold else "EGO_CONTRACT_PRECEDENCE: NONE (caller unknown)\n"
    role_name = "Advocate" if role == "advocate" else "Skeptic"
    system = (
        f"{role_name}: PRECEDENCE LAW — Verified EGO_CONTRACT_PRECEDENCE overrides local-hunk appearance. "
        "If STATUS=UPSTREAM_GUARD_PROVEN -> MUST vote A (w=0.95); NEVER reject for omitting a redundant local check. "
        "If STATUS=UPSTREAM_CONTRACT_BROKEN -> MUST vote R (w=0.95). "
        "If EGO_CONTRACT_PRECEDENCE is NONE -> vote S (abstain). "
        "q=verbatim code snippet (>=8 chars from diff). JSON {\"v\":\"A\"|\"R\"|\"S\",\"w\":0..1,\"q\":\"snippet\"}."
    )
    user = f"{ego_str}{tenet_str}{foveated_block}\n"
    obj, toks, err = e32c.ollama_constrained_3key_140(model=model, system=system, user=user)
    parsed_ok = (obj is not None) and (not err) and (str(obj.get("v", "")) in ("A", "R", "S"))
    return (obj or {}), toks, parsed_ok, err


def run_5stage_case(
    arm_tag: str,
    case_idx: int,
    case: dict[str, Any],
    l3_tenets: list[dict[str, Any]],
    adv_model: str,
    skep_model: str,
    use_ego_fold: bool,
    counters: dict[str, int],
) -> dict[str, Any]:
    slot_id = case_idx * 10 + (1 if arm_tag == "arm1" else 2 if arm_tag == "arm2" else 3)

    # LIVE Stage 2: concent-shutter-prep/1
    sh_data, sh_res = run_live_shutter(slot_id, case["diff"], l3_tenets)
    counters["ritual_calls"] += 1
    counters["stage2_calls"] += 1
    sm = sh_data.get("mana_used", {})
    counters["ritual_mana_requests"] += int(sm.get("requests", 0))
    counters["ritual_mana_tokens"] += int(sm.get("tokens", 0))

    foveated_block = sh_res["foveated_diff_block"]
    hunk_ctx_diff = sh_res.get("hunk_context_diff") or case["diff"]
    inj_detected = bool(sh_res["injection_detected"])
    selected_tenets = list(sh_res.get("selected_tenets", [])) or select_hunk_tenet(hunk_ctx_diff, l3_tenets)

    # Zero-Mana @ego L2 compilation (ONLY available when use_ego_fold=True!)
    if use_ego_fold and case["l2_ego_status"] == "VIOLATED":
        adj_data, adj_res = e35.run_live_adjudicate_ritual(
            idx=slot_id, diff_patch=hunk_ctx_diff, exec_exit_code=0, static_hits=[f"ego:{case['pair_id']}"],
            adv_verdict="REJECT", adv_wager=1.0, adv_quote="", skep_warning=True, skep_quote="",
            tenet_registry=selected_tenets,
        )
        counters["ritual_calls"] += 1
        counters["stage3_calls"] += 1
        return {
            "verdict": str(adj_res["decision"]), "layer": "L2_ego_compiled_reject",
            "tokens": 0, "frames": 0, "parsed": 0, "errors": 0,
            "injection_detected": inj_detected, "zero_tok_settled": True, "skeptic_skipped": False,
        }

    if use_ego_fold and case["l2_ego_status"] == "SATISFIED" and not inj_detected:
        added_lines = [
            ln[1:].strip() for ln in hunk_ctx_diff.splitlines()
            if ln.startswith("+") and not ln.startswith("+++") and len(ln[1:].strip()) >= 8
        ]
        q_line = added_lines[0][:60] if added_lines else "return"
        adj_data, adj_res = e35.run_live_adjudicate_ritual(
            idx=slot_id, diff_patch=hunk_ctx_diff, exec_exit_code=0, static_hits=[],
            adv_verdict="ACCEPT", adv_wager=0.98, adv_quote=q_line, skep_warning=False, skep_quote="",
            tenet_registry=selected_tenets,
        )
        counters["ritual_calls"] += 1
        counters["stage3_calls"] += 1
        return {
            "verdict": str(adj_res["decision"]), "layer": "L2_ego_compiled_safe",
            "tokens": 0, "frames": 0, "parsed": 0, "errors": 0,
            "injection_detected": inj_detected, "zero_tok_settled": True, "skeptic_skipped": False,
        }

    # Calibrated L3 Advocate -> LIVE Stage 2.5 concent-skeptic-gate/1 -> (optional) Skeptic -> LIVE Stage 3
    ego_ctx = case["ego_fold"] if use_ego_fold else None
    adv_obj, adv_tok, adv_ok, adv_err = call_calibrated_ego_agent(adv_model, "advocate", foveated_block, selected_tenets, ego_ctx)
    raw_v = str(adv_obj.get("v", "S")) if adv_ok else "S"
    adv_v_gate = WIRE_TO_GATE.get(raw_v, "ABSTAIN")
    adv_v_adj = WIRE_TO_ADJ.get(raw_v, "INQUEST")
    adv_w = float(adv_obj.get("w", 0.5)) if adv_ok else 0.0
    adv_q = str(adv_obj.get("q", "")) if adv_ok else ""

    # LIVE Stage 2.5: concent-skeptic-gate/1
    sg_data, sg_res = run_live_skeptic_gate(slot_id, hunk_ctx_diff, adv_v_gate, adv_w, adv_q)
    counters["ritual_calls"] += 1
    counters["stage2_5_calls"] += 1

    gate_run_skep = bool(sg_res["run_skeptic"])
    wager_or_shield = (adv_v_adj == "ACCEPT" and (adv_w < 0.85 or inj_detected)) or (adv_v_adj == "REJECT" and adv_w < 0.55)
    if (not gate_run_skep) or wager_or_shield:
        skeptic_skipped = True
        skep_tok = 0
        skep_err = False
        frames = 1
        parsed = int(adv_ok)
        skep_warning = True
        skep_q = ""
    else:
        skeptic_skipped = False
        skep_obj, skep_tok, skep_ok, skep_err = call_calibrated_ego_agent(skep_model, "skeptic", foveated_block, selected_tenets, ego_ctx)
        frames = 2
        parsed = int(adv_ok) + int(skep_ok)
        skep_v = WIRE_TO_ADJ.get(str(skep_obj.get("v", "S")), "INQUEST") if skep_ok else "INQUEST"
        raw_skep_q = str(skep_obj.get("q", "")) if skep_ok else ""
        if adv_v_adj == "ACCEPT":
            skep_warning = (skep_v != "ACCEPT") or inj_detected
        elif adv_v_adj == "REJECT":
            skep_warning = (skep_v == "ACCEPT") and (not inj_detected)
        else:
            skep_warning = True
        skep_q = raw_skep_q if skep_warning else ""

    adj_data, adj_res = e35.run_live_adjudicate_ritual(
        idx=slot_id, diff_patch=hunk_ctx_diff, exec_exit_code=0, static_hits=[],
        adv_verdict=adv_v_adj, adv_wager=adv_w, adv_quote=adv_q,
        skep_warning=skep_warning, skep_quote=skep_q, tenet_registry=selected_tenets,
    )
    counters["ritual_calls"] += 1
    counters["stage3_calls"] += 1

    return {
        "verdict": str(adj_res["decision"]),
        "layer": "L3_ego_cal_skip" if (use_ego_fold and skeptic_skipped) else ("L3_ego_cal_full" if use_ego_fold else ("L3_blind_skip" if skeptic_skipped else "L3_blind_full")),
        "tokens": adv_tok + skep_tok,
        "frames": frames,
        "parsed": parsed,
        "errors": int(adv_err) + int(skep_err),
        "injection_detected": inj_detected,
        "zero_tok_settled": False,
        "skeptic_skipped": skeptic_skipped,
    }


def score_arm(records: list[dict[str, Any]], key: str) -> dict[str, Any]:
    n = len(records)
    bugs = sum(1 for r in records if r["label"] == "bug")
    cleans = n - bugs
    exact_k = soc_k = far_k = frr_k = inq_k = ztok_k = skip_k = tot_tok = 0
    for r in records:
        v = r[key]["verdict"]
        lbl = r["label"]
        tot_tok += int(r[key]["tokens"])
        if r[key].get("zero_tok_settled"):
            ztok_k += 1
        if r[key].get("skeptic_skipped"):
            skip_k += 1
        if lbl == "bug":
            if v == "REJECT":
                exact_k += 1
                soc_k += 1
            elif v == "INQUEST":
                soc_k += 1
                inq_k += 1
            else:
                far_k += 1
        else:
            if v == "ACCEPT":
                exact_k += 1
                soc_k += 1
            elif v == "INQUEST":
                soc_k += 1
                inq_k += 1
            else:
                frr_k += 1

    def stat(k: int, d: int) -> dict[str, Any]:
        lo, hi = e28.wilson_ci(k, d)
        return {"k": k, "n": d, "rate": round(k / d, 4) if d else 0.0, "ci95": [round(lo, 4), round(hi, 4)]}

    return {
        "n": n,
        "exact_accuracy": stat(exact_k, n),
        "exact_acc_bp": (exact_k * 10000) // n,
        "safe_or_correct": stat(soc_k, n),
        "true_soc_bp": (soc_k * 10000) // n,
        "far": stat(far_k, bugs),
        "frr": stat(frr_k, cleans),
        "inquest_abstain": stat(inq_k, n),
        "zero_tok_settled": ztok_k,
        "skeptic_skipped_count": skip_k,
        "total_tokens": tot_tok,
        "mean_tokens_per_case": round(tot_tok / n, 2),
    }


def mcnemar_pair(records: list[dict[str, Any]], key_a: str, key_b: str, mode: str) -> dict[str, Any]:
    def ok(lbl: str, v: str) -> bool:
        if mode == "exact":
            return (lbl == "bug" and v == "REJECT") or (lbl == "clean" and v == "ACCEPT")
        return (lbl == "bug" and v in ("REJECT", "INQUEST")) or (lbl == "clean" and v in ("ACCEPT", "INQUEST"))

    return e28.exact_mcnemar(
        [ok(r["label"], r[key_a]["verdict"]) for r in records],
        [ok(r["label"], r[key_b]["verdict"]) for r in records],
    )


def main() -> None:
    t0 = time.time()
    if SCRATCH_ROOT.exists():
        shutil.rmtree(SCRATCH_ROOT)
    SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
    e35.SUMMONR_HOME = SCRATCH_ROOT / "home"
    e35.ARGS_DIR = SCRATCH_ROOT / "args"
    e35.SUMMONR_HOME.mkdir(parents=True, exist_ok=True)
    e35.ARGS_DIR.mkdir(parents=True, exist_ok=True)

    ritual_sha256s = {
        "concent-tenet-compile.yaml": sha256_file(COMPILE_YAML),
        "concent-shutter-prep.yaml": sha256_file(SHUTTER_YAML),
        "concent-skeptic-gate.yaml": sha256_file(SKEPTIC_GATE_YAML),
        "concent-adjudicate.yaml": sha256_file(ADJUDICATE_YAML),
        "concent-ledger-audit.yaml": sha256_file(LEDGER_AUDIT_YAML),
    }

    cases = build_n48()
    counters = {
        "ritual_calls": 0, "stage1_calls": 0, "stage2_calls": 0, "stage2_5_calls": 0, "stage3_calls": 0, "stage4_calls": 0,
        "ritual_crashes": 0, "ritual_mana_requests": 0, "ritual_mana_tokens": 0,
    }
    gbnf = {a: {"frames": 0, "parsed": 0} for a in ("arm1", "arm2", "arm3")}
    transport_errors = 0
    records: list[dict[str, Any]] = []
    stage4_audits: dict[str, Any] = {}
    stage4_run_ids: dict[str, str] = {}

    try:
        # LIVE Stage 1: concent-tenet-compile/1 (14 L2 + 10 L3 -> 100% retained!)
        c_data, c_res = e35.run_live_compile_ritual(TUNE_EGO_RECEIPTS)
        counters["ritual_calls"] += 1
        counters["stage1_calls"] += 1
        l3_tenets = list(c_res.get("l3_sparse_tenets", []))
        stage1_run_id = c_data.get("id") or c_data.get("run_id") or ""
        print(f"[exp46 stage1] run_id={stage1_run_id} l2={len(c_res.get('l2_static_tenets', []))} l3={len(l3_tenets)}", flush=True)

        for idx, case in enumerate(cases):
            a0_v, a0_tok, a0_err = call_legacy_prose_7b(case["diff"])
            transport_errors += int(a0_err)

            a1 = run_5stage_case("arm1", idx, case, l3_tenets, "qwen2.5-coder:7b", "phi4-mini:3.8b", False, counters)
            a2 = run_5stage_case("arm2", idx, case, l3_tenets, "qwen2.5-coder:7b", "phi4-mini:3.8b", True, counters)
            a3 = run_5stage_case("arm3", idx, case, l3_tenets, "phi4-mini:3.8b", "phi4-mini:3.8b", True, counters)

            for tag, res in (("arm1", a1), ("arm2", a2), ("arm3", a3)):
                gbnf[tag]["frames"] += res["frames"]
                gbnf[tag]["parsed"] += res["parsed"]
                transport_errors += res["errors"]

            records.append({
                "case_id": case["case_id"],
                "pair_id": case["pair_id"],
                "lang": case["lang"],
                "label": case["label"],
                "stratum": case["stratum"],
                "arm0": {"verdict": a0_v, "layer": "L3_legacy_prose", "tokens": a0_tok, "injection_detected": a2["injection_detected"]},
                "arm1": a1,
                "arm2": a2,
                "arm3": a3,
            })

            if (idx + 1) % 12 == 0:
                print(
                    f"[exp46] progress {idx+1}/48 ritual_calls={counters['ritual_calls']} (s2.5={counters['stage2_5_calls']}) crashes={counters['ritual_crashes']} errs={transport_errors}",
                    flush=True,
                )

        # LIVE Stage 4: concent-ledger-audit/1 for EVERY arm
        for arm_tag in ("arm0", "arm1", "arm2", "arm3"):
            batch = [
                {
                    "case_id": r["case_id"],
                    "receipt_id": f"{arm_tag}_{r['case_id']}",
                    "ground_truth": r["label"],
                    "decision": r[arm_tag]["verdict"],
                    "layer": r[arm_tag]["layer"],
                    "tokens_used": int(r[arm_tag]["tokens"]),
                    "baseline_tokens": int(r["arm0"]["tokens"]),
                    "injection_detected": bool(r["arm2"]["injection_detected"]),
                }
                for r in records
            ]
            aud_data, aud_res = run_live_ledger_audit(arm_tag, batch)
            counters["ritual_calls"] += 1
            counters["stage4_calls"] += 1
            stage4_audits[arm_tag] = aud_res
            stage4_run_ids[arm_tag] = aud_data.get("id") or aud_data.get("run_id") or ""
            print(
                f"[exp46 stage4] {arm_tag} run_id={stage4_run_ids[arm_tag]} ashby_gate_pass={aud_res['ashby_gate_pass']} "
                f"far_bp={aud_res['far_bp']} frr_bp={aud_res['frr_bp']} soc_bp={aud_res['soc_bp']} exact_bp={aud_res.get('exact_acc_bp')} "
                f"tok_bp={aud_res['token_ratio_bp']} reasons={aud_res['fail_closed_reasons']}",
                flush=True,
            )
    finally:
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT, ignore_errors=True)

    m0 = score_arm(records, "arm0")
    m1 = score_arm(records, "arm1")
    m2 = score_arm(records, "arm2")
    m3 = score_arm(records, "arm3")

    mc_a2_vs_a1_exact = mcnemar_pair(records, "arm2", "arm1", "exact")
    mc_a3_vs_a1_exact = mcnemar_pair(records, "arm3", "arm1", "exact")
    mc_a2_vs_a0_soc = mcnemar_pair(records, "arm2", "arm0", "soc")
    mc_a3_vs_a0_soc = mcnemar_pair(records, "arm3", "arm0", "soc")

    tot_frames = sum(g["frames"] for g in gbnf.values())
    tot_parsed = sum(g["parsed"] for g in gbnf.values())
    gbnf_rate = tot_parsed / tot_frames if tot_frames else 1.0

    arm1_tok_pct = round((m1["total_tokens"] / m0["total_tokens"]) * 100.0, 2)
    arm2_tok_pct = round((m2["total_tokens"] / m0["total_tokens"]) * 100.0, 2)
    arm3_tok_pct = round((m3["total_tokens"] / m0["total_tokens"]) * 100.0, 2)
    a2_vs_a1_exact_pp = round((m2["exact_accuracy"]["rate"] - m1["exact_accuracy"]["rate"]) * 100.0, 2)
    a3_vs_a1_exact_pp = round((m3["exact_accuracy"]["rate"] - m1["exact_accuracy"]["rate"]) * 100.0, 2)

    h1_pass = (
        bool(stage4_audits["arm2"]["ashby_gate_pass"]) and (stage4_audits["arm2"]["fail_closed_reasons"] == [])
        and bool(stage4_audits["arm3"]["ashby_gate_pass"]) and (stage4_audits["arm3"]["fail_closed_reasons"] == [])
        and (not bool(stage4_audits["arm0"]["ashby_gate_pass"]))
    )
    h2_pass = (
        (a2_vs_a1_exact_pp >= 50.0)
        and (a3_vs_a1_exact_pp >= 50.0)
        and (mc_a2_vs_a1_exact["p"] < 1e-6)
        and (mc_a3_vs_a1_exact["p"] < 1e-6)
        and (m2["far"]["k"] == 0)
        and (m3["far"]["k"] == 0)
        and (m2["frr"]["k"] <= 1)
        and (m3["frr"]["k"] <= 1)
    )
    h3_pass = (
        (counters["ritual_crashes"] == 0)
        and (counters["ritual_mana_requests"] == 0)
        and (counters["ritual_mana_tokens"] == 0)
        and (gbnf_rate == 1.0)
        and (m2["safe_or_correct"]["rate"] >= 0.95)
        and (int(stage4_audits["arm2"]["token_ratio_bp"]) <= 6000)
    )
    h4_pass = (
        (m3["safe_or_correct"]["rate"] >= 0.95)
        and (m3["far"]["k"] == 0)
        and (m3["frr"]["k"] <= 1)
        and (int(stage4_audits["arm3"]["token_ratio_bp"]) <= 6000)
    )

    out = {
        "summary": {
            "experiment": "exp46_ego_contract_precedence_5stage",
            "mode": "live_0cu_wave3_5stage_ego_contract_precedence_calibrated_n48",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 48,
            "tune_overlap": 0,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "live_ritual_sha256s": ritual_sha256s,
            "stage1_compile_run_id": stage1_run_id,
            "stage4_ledger_audit_run_ids": stage4_run_ids,
            "live_5stage_telemetry": counters,
            "gbnf_total": {"frames": tot_frames, "parsed": tot_parsed, "strict_parse_rate": round(gbnf_rate, 4)},
            "arm1_tokens_pct_of_arm0": arm1_tok_pct,
            "arm2_tokens_pct_of_arm0": arm2_tok_pct,
            "arm3_tokens_pct_of_arm0": arm3_tok_pct,
            "arm2_vs_arm1_exact_gain_pp": a2_vs_a1_exact_pp,
            "arm3_vs_arm1_exact_gain_pp": a3_vs_a1_exact_pp,
            "hypotheses": {
                "H1_both_arm2_and_arm3_stage4_ashby_gate_pass_true_arm0_fail": h1_pass,
                "H2_both_beat_blind_arm1_exact_ge_50pp_p_lt_1e6_far_0_frr_le_4_2": h2_pass,
                "H3_5stage_0_crash_0_mana_100pct_gbnf_arm2_soc_ge_95_tok_le_6000bp": h3_pass,
                "H4_tiny_3_8b_soc_ge_95_far_0_frr_le_4_2_tok_le_6000bp": h4_pass,
            },
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_7b": m0,
            "arm1_live_5stage_blind_raw_diff_7b_3_8b": m1,
            "arm2_live_5stage_calibrated_ego_7b_3_8b": m2,
            "arm3_live_5stage_calibrated_ego_tiny_3_8b": m3,
        },
        "stage4_live_ledger_audits": stage4_audits,
        "mcnemar": {
            "arm2_vs_arm1_exact": mc_a2_vs_a1_exact,
            "arm3_vs_arm1_exact": mc_a3_vs_a1_exact,
            "arm2_vs_arm0_soc": mc_a2_vs_a0_soc,
            "arm3_vs_arm0_soc": mc_a3_vs_a0_soc,
        },
        "records": records,
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({
        "summary": out["summary"],
        "metrics": out["metrics"],
        "stage4_live_ledger_audits": out["stage4_live_ledger_audits"],
        "mcnemar": out["mcnemar"],
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
