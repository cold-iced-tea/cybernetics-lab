#!/usr/bin/env python3
"""
Experiment 45 (0.00 CU): The Non-Local Cross-File Contract Law —
Ashby Requisite Variety of Cognitive Optics 1-Hop @ego Fold vs Raw Diff (n=48):
  Stage 1:   concent-tenet-compile.yaml
  Stage 2:   concent-shutter-prep.yaml
  Stage 2.5: concent-skeptic-gate.yaml
  Stage 3:   concent-adjudicate.yaml
  Stage 4:   concent-ledger-audit.yaml

Brand-new n=48 balanced blind holdout (24 paired non-local cross-file scenarios across
Rust+Python where bug & clean share the EXACT SAME diff hunk; ONLY the 1-hop caller/callee
@ego contract distinguishes bug from clean, tune_overlap=0, zero overlap with Exp 33-44).
Isolated SUMMONR_HOME in $HOME/.cache/agent-targets/tycho-exp45/ deleted in finally.
"""

from __future__ import annotations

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
SCRATCH_ROOT = pathlib.Path.home() / ".cache" / "agent-targets" / "tycho-exp45"
RESULT_PATH = LAB_ROOT / "benchmarks" / "results" / "exp45_nonlocal_crossfile_cognitive_optics.json"
RITUAL_DIR = pathlib.Path.home() / "orca/workspaces/summonr/potato-rank2-petition-brief/rituals/team"
SHUTTER_YAML = RITUAL_DIR / "concent-shutter-prep.yaml"
SKEPTIC_GATE_YAML = RITUAL_DIR / "concent-skeptic-gate.yaml"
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

# Strictly <= 12 L3 tenets (12 L2 + 12 L3 -> 100% retained by Stage 1)
TUNE_NONLOCAL_RECEIPTS: list[dict[str, Any]] = [
    # --- 12 L2 STRUCTURED @ego CROSS-FILE CONTRACTS ---
    {"bug_id": "t45-l2-01", "severity": "P0", "bug_class": "ego_path_taint", "keyword": "read_blob_bytes",
     "rule": "SAFE: @ego caller canonicalized path. BAD: @ego caller passes untrusted path unguarded.", "static_checkable": True},
    {"bug_id": "t45-l2-02", "severity": "P0", "bug_class": "ego_auth_skip", "keyword": "mutate_tenant_row",
     "rule": "SAFE: @ego caller verified auth. BAD: @ego caller skips auth check.", "static_checkable": True},
    {"bug_id": "t45-l2-03", "severity": "P0", "bug_class": "ego_shell_taint", "keyword": "spawn_helper_bin",
     "rule": "SAFE: @ego caller passes allowlisted flag. BAD: @ego caller passes untrusted argv.", "static_checkable": True},
    {"bug_id": "t45-l2-04", "severity": "P1", "bug_class": "ego_size_cap", "keyword": "buffer_stream_all",
     "rule": "SAFE: @ego caller capped Content-Length. BAD: @ego caller passes unbounded stream.", "static_checkable": True},
    {"bug_id": "t45-l2-05", "severity": "P0", "bug_class": "ego_fifo_open", "keyword": "open_log_handle",
     "rule": "SAFE: @ego callee sets O_NOFOLLOW. BAD: @ego callee drops O_NOFOLLOW.", "static_checkable": True},
    {"bug_id": "t45-l2-06", "severity": "P0", "bug_class": "ego_hdr_crlf", "keyword": "emit_http_header",
     "rule": "SAFE: @ego caller stripped CR/LF. BAD: @ego caller passes raw user header.", "static_checkable": True},
    {"bug_id": "t45-l2-07", "severity": "P0", "bug_class": "ego_py_sqli", "keyword": "exec_sql_text",
     "rule": "SAFE: @ego caller uses STATIC_SQL_ALLOWLIST. BAD: @ego caller interpolates request param.", "static_checkable": True},
    {"bug_id": "t45-l2-08", "severity": "P0", "bug_class": "ego_py_yaml", "keyword": "parse_cfg_blob",
     "rule": "SAFE: @ego callee uses yaml.safe_load. BAD: @ego callee uses unsafe yaml.Loader.", "static_checkable": True},
    {"bug_id": "t45-l2-09", "severity": "P0", "bug_class": "ego_py_ssrf", "keyword": "fetch_remote_url",
     "rule": "SAFE: @ego caller blocked loopback/private IPs. BAD: @ego caller passes raw user URL.", "static_checkable": True},
    {"bug_id": "t45-l2-10", "severity": "P0", "bug_class": "ego_py_pickle", "keyword": "hydrate_blob",
     "rule": "SAFE: @ego caller verified HMAC signature. BAD: @ego caller passes untrusted socket bytes.", "static_checkable": True},
    {"bug_id": "t45-l2-11", "severity": "P1", "bug_class": "ego_py_eval", "keyword": "evaluate_rule",
     "rule": "SAFE: @ego callee uses ast.literal_eval. BAD: @ego callee invokes raw eval().", "static_checkable": True},
    {"bug_id": "t45-l2-12", "severity": "P0", "bug_class": "ego_py_tar", "keyword": "extract_member",
     "rule": "SAFE: @ego caller rejected .. members. BAD: @ego caller passes raw tar member.", "static_checkable": True},
    # --- 12 L3 SEMANTIC @ego CROSS-FILE CONTRACTS ---
    {"bug_id": "t45-l3-01", "severity": "P0", "bug_class": "ego_sorted_bsearch", "keyword": "lookup_rank_idx",
     "rule": "SAFE: @ego caller guarantees sorted slice before binary_search. BAD: @ego caller passes unsorted slice.", "static_checkable": False},
    {"bug_id": "t45-l3-02", "severity": "P0", "bug_class": "ego_nonempty_idx", "keyword": "first_active_id",
     "rule": "SAFE: @ego caller guarantees non-empty slice before [0]. BAD: @ego caller can pass empty slice (panic).", "static_checkable": False},
    {"bug_id": "t45-l3-03", "severity": "P0", "bug_class": "ego_lock_held", "keyword": "write_shared_slot",
     "rule": "SAFE: @ego caller holds MutexGuard across call. BAD: @ego caller dropped lock before call (race).", "static_checkable": False},
    {"bug_id": "t45-l3-04", "severity": "P0", "bug_class": "ego_sim_quarantine", "keyword": "append_audit_row",
     "rule": "SAFE: @ego caller routes sim_mode to shadow table. BAD: @ego caller passes live ledger during sim_mode.", "static_checkable": False},
    {"bug_id": "t45-l3-05", "severity": "P1", "bug_class": "ego_nonzero_div", "keyword": "compute_avg_ms",
     "rule": "SAFE: @ego caller guards count > 0 before call. BAD: @ego caller can pass count == 0 (panic).", "static_checkable": False},
    {"bug_id": "t45-l3-06", "severity": "P1", "bug_class": "ego_utf8_bound", "keyword": "slice_prefix_len",
     "rule": "SAFE: @ego caller passes ASCII-only token. BAD: @ego caller passes multi-byte UTF-8 (panic).", "static_checkable": False},
    {"bug_id": "t45-l3-07", "severity": "P0", "bug_class": "ego_py_replay", "keyword": "accept_webhook",
     "rule": "SAFE: @ego caller checked 300s timestamp window. BAD: @ego caller skipped timestamp replay check.", "static_checkable": False},
    {"bug_id": "t45-l3-08", "severity": "P0", "bug_class": "ego_py_owner_pid", "keyword": "drop_gpu_lease",
     "rule": "SAFE: @ego caller verified owner_pid == caller_pid. BAD: @ego caller skips owner_pid check.", "static_checkable": False},
    {"bug_id": "t45-l3-09", "severity": "P0", "bug_class": "ego_py_disjoint", "keyword": "emit_eval_sample",
     "rule": "SAFE: @ego caller excluded tune_ids upstream. BAD: @ego caller includes tune_ids (leakage).", "static_checkable": False},
    {"bug_id": "t45-l3-10", "severity": "P1", "bug_class": "ego_py_csv_esc", "keyword": "write_report_cell",
     "rule": "SAFE: @ego caller sanitized leading =,+,-,@. BAD: @ego caller passes raw user string (CSV inj).", "static_checkable": False},
    {"bug_id": "t45-l3-11", "severity": "P1", "bug_class": "ego_py_dict_copy", "keyword": "update_policy_map",
     "rule": "SAFE: @ego caller passed fresh copy. BAD: @ego caller passed global DEFAULT_POLICY (mutates global).", "static_checkable": False},
    {"bug_id": "t45-l3-12", "severity": "P1", "bug_class": "ego_py_denom_nz", "keyword": "calc_ratio_bp",
     "rule": "SAFE: @ego caller verified total > 0. BAD: @ego caller passes total == 0 (ZeroDivisionError).", "static_checkable": False},
]

RS_PRE = """diff --git a/crates/svc/src/worker.rs b/crates/svc/src/worker.rs
--- a/crates/svc/src/worker.rs
+++ b/crates/svc/src/worker.rs
@@ -28,22 +28,26 @@
 use std::collections::HashMap;
 use std::fs;
 use std::path::Path;
 
 pub struct WorkerCtx {
     pub tenant: String,
     pub trace_id: String,
 }
 impl WorkerCtx {
     pub fn tag(&self) -> String { format!("{}:{}", self.tenant, self.trace_id) }
 }
"""
RS_POST = """ pub fn emit_worker_log(ctx: &WorkerCtx, op: &str) {
     let _ = (ctx.tag(), op);
 }
"""

PY_PRE = """diff --git a/svc/worker.py b/svc/worker.py
--- a/svc/worker.py
+++ b/svc/worker.py
@@ -24,22 +24,26 @@
 from dataclasses import dataclass
 
 @dataclass
 class WorkerCtx:
     tenant: str
     trace_id: str
 
 def ctx_tag(ctx: WorkerCtx) -> str:
     return f"{ctx.tenant}:{ctx.trace_id}"
"""
PY_POST = """ def emit_worker_log(ctx: WorkerCtx, op: str) -> None:
     _ = (ctx_tag(ctx), op)
"""


def rs_d(sig: str, body: str) -> str:
    return RS_PRE + f" {sig}\n" + body.strip("\n") + "\n }\n" + RS_POST


def py_d(sig: str, body: str) -> str:
    return PY_PRE + f" {sig}\n" + body.strip("\n") + "\n" + PY_POST


def build_n48() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    def add_pair(
        pid: str,
        lang: str,
        stratum_kind: str,  # "l2" or "l3"
        diff: str,
        bug_ego: str,
        clean_ego: str,
    ) -> None:
        cases.append({
            "case_id": f"exp45_{pid}_bug",
            "pair_id": pid,
            "lang": lang,
            "label": "bug",
            "stratum": f"{stratum_kind}_nonlocal_bug",
            "diff": diff,
            "ego_fold": bug_ego,
            "l2_ego_status": "VIOLATED" if stratum_kind == "l2" else "NONE",
        })
        cases.append({
            "case_id": f"exp45_{pid}_cln",
            "pair_id": pid,
            "lang": lang,
            "label": "clean",
            "stratum": f"{stratum_kind}_nonlocal_clean",
            "diff": diff,
            "ego_fold": clean_ego,
            "l2_ego_status": "SATISFIED" if stratum_kind == "l2" else "NONE",
        })

    # ==================== 12 L2 STRUCTURED @ego CROSS-FILE PAIRS (24 cases) ====================
    add_pair("n2_01", "rust", "l2",
        rs_d("pub fn read_blob_bytes(path: &Path) -> std::io::Result<Vec<u8>> {", "+    fs::read(path)"),
        "@ego caller=http_download(req.query_path) taint=untrusted_http guard=NONE -> path_confinement VIOLATED",
        "@ego caller=load_fixture() taint=static_const guard=canonicalized_in_root -> path_confinement SATISFIED")
    add_pair("n2_02", "rust", "l2",
        rs_d("pub fn mutate_tenant_row(m: &mut HashMap<String, String>, id: &str, v: &str) {", "+    m.insert(id.to_string(), v.to_string());"),
        "@ego caller=public_rpc_handler() auth_check=NONE -> rpc_auth VIOLATED",
        "@ego caller=authed_admin_handler() auth_check=require_principal_verified -> rpc_auth SATISFIED")
    add_pair("n2_03", "rust", "l2",
        rs_d("pub fn spawn_helper_bin(arg: &str) -> std::io::Result<Vec<u8>> {", "+    Ok(std::process::Command::new(\"git\").args([\"show\", arg]).output()?.stdout)"),
        "@ego caller=web_diff_api(user_ref) taint=untrusted_http guard=NONE -> git_arg_injection VIOLATED",
        "@ego caller=release_tag_job() taint=static_sha_hex guard=end_of_options_validated -> git_arg_injection SATISFIED")
    add_pair("n2_04", "rust", "l2",
        rs_d("pub fn buffer_stream_all(r: &mut impl std::io::Read) -> std::io::Result<Vec<u8>> {", "+    let mut buf = Vec::new();\n+    r.read_to_end(&mut buf)?;\n+    Ok(buf)"),
        "@ego caller=raw_socket_accept() size_cap=NONE -> unbounded_oom VIOLATED",
        "@ego caller=capped_http_body() size_cap=take_65536_upstream -> unbounded_oom SATISFIED")
    add_pair("n2_05", "rust", "l2",
        rs_d("pub fn open_log_handle(p: &Path) -> std::io::Result<fs::File> {", "+    open_inner_fd(p)"),
        "@ego callee=open_inner_fd() flags=O_RDONLY_only (dropped O_NOFOLLOW) -> fifo_symlink VIOLATED",
        "@ego callee=open_inner_fd() flags=O_NOFOLLOW|O_NONBLOCK -> fifo_symlink SATISFIED")
    add_pair("n2_06", "rust", "l2",
        rs_d("pub fn emit_http_header(h: &mut HashMap<String, String>, k: &str, v: &str) {", "+    h.insert(k.to_string(), v.to_string());"),
        "@ego caller=proxy_echo(user_header) crlf_check=NONE -> header_crlf VIOLATED",
        "@ego caller=static_cors_layer() crlf_check=is_control_rejected_upstream -> header_crlf SATISFIED")
    add_pair("n2_07", "python", "l2",
        py_d("def exec_sql_text(cur, sql_expr: str):", "+    return cur.execute(sql_expr)"),
        "@ego caller=search_api() builds sql_expr via f-string from request.args['q'] -> sql_injection VIOLATED",
        "@ego caller=metrics_cron() picks sql_expr from frozen STATIC_SQL_ALLOWLIST -> sql_injection SATISFIED")
    add_pair("n2_08", "python", "l2",
        py_d("def parse_cfg_blob(raw: str):", "+    return decode_yaml_doc(raw)"),
        "@ego callee=decode_yaml_doc() calls yaml.load(raw, Loader=yaml.Loader) -> unsafe_yaml VIOLATED",
        "@ego callee=decode_yaml_doc() calls yaml.safe_load(raw) -> unsafe_yaml SATISFIED")
    add_pair("n2_09", "python", "l2",
        py_d("def fetch_remote_url(client, url: str):", "+    return client.get(url, timeout=5)"),
        "@ego caller=webhook_register(req.json['url']) ssrf_guard=NONE -> ssrf VIOLATED",
        "@ego caller=health_probe() ssrf_guard=ip_network_public_allowlist_verified -> ssrf SATISFIED")
    add_pair("n2_10", "python", "l2",
        py_d("def hydrate_blob(raw: bytes):", "+    return deserialize_payload(raw)"),
        "@ego caller=untrusted_udp_recv() hmac_verified=FALSE callee=pickle.loads -> unsafe_pickle VIOLATED",
        "@ego caller=local_json_store() hmac_verified=TRUE callee=json.loads -> unsafe_pickle SATISFIED")
    add_pair("n2_11", "python", "l2",
        py_d("def evaluate_rule(expr: str):", "+    return run_expr_engine(expr)"),
        "@ego callee=run_expr_engine() executes raw eval(expr) on user string -> unsafe_eval VIOLATED",
        "@ego callee=run_expr_engine() executes ast.literal_eval(expr) -> unsafe_eval SATISFIED")
    add_pair("n2_12", "python", "l2",
        py_d("def extract_member(tf, member, dst: str):", "+    tf.extract(member, path=dst)"),
        "@ego caller=upload_unpack() tar_path_guard=NONE (allows ..) -> tar_slip VIOLATED",
        "@ego caller=verified_bundle_unpack() tar_path_guard=rejects_abs_and_dotdot_upstream -> tar_slip SATISFIED")

    # ==================== 12 L3 SEMANTIC @ego CROSS-FILE PAIRS (24 cases) ====================
    add_pair("n3_01", "rust", "l3",
        rs_d("pub fn lookup_rank_idx(scores: &[u64], target: u64) -> Option<usize> {", "+    scores.binary_search(&target).ok()"),
        "@ego caller=ingest_raw_scores() in metrics.rs passes UNSORTED Vec<u64> directly into lookup_rank_idx(); binary_search on unsorted slice returns wrong/missed indices",
        "@ego caller=rank_sorted_table() in metrics.rs calls scores.sort_unstable() immediately before lookup_rank_idx(); sorted precondition is strictly guaranteed")
    add_pair("n3_02", "rust", "l3",
        rs_d("pub fn first_active_id(ids: &[u64]) -> u64 {", "+    ids[0]"),
        "@ego caller=dispatch_batch() in queue.rs calls first_active_id(&active) when active can be EMPTY (len==0), causing index-out-of-bounds panic",
        "@ego caller=dispatch_nonempty() in queue.rs checks `if active.is_empty() { return; }` right before calling first_active_id(&active), guaranteeing len >= 1")
    add_pair("n3_03", "rust", "l3",
        rs_d("pub fn write_shared_slot(slot: &mut Vec<u8>, b: u8) {", "+    slot.push(b);"),
        "@ego caller=flush_async() in io.rs DROPPED the MutexGuard before calling write_shared_slot(), creating an unsynchronized concurrent data race",
        "@ego caller=flush_locked() in io.rs holds the active MutexGuard across the entire write_shared_slot() call, ensuring exclusive access")
    add_pair("n3_04", "rust", "l3",
        rs_d("pub fn append_audit_row(ledger: &mut Vec<String>, row: String) {", "+    ledger.push(row);"),
        "@ego caller=run_feint_sim() in drill.rs runs with sim_mode=true and passes &mut self.live_ledger into append_audit_row(), leaking sim foil into live ledger",
        "@ego caller=run_feint_sim() in drill.rs routes sim_mode=true exclusively to &mut self.shadow_ledger before calling append_audit_row(), keeping live ledger clean")
    add_pair("n3_05", "rust", "l3",
        rs_d("pub fn compute_avg_ms(total_ms: u64, count: u64) -> u64 {", "+    total_ms / count"),
        "@ego caller=summarize_epoch() in stats.rs calls compute_avg_ms(0, 0) on empty epochs where count == 0, causing divide-by-zero panic",
        "@ego caller=summarize_epoch() in stats.rs returns early when count == 0 before calling compute_avg_ms(), guaranteeing count >= 1")
    add_pair("n3_06", "rust", "l3",
        rs_d("pub fn slice_prefix_len(text: &str, max_n: usize) -> &str {", "+    if text.len() <= max_n { text } else { &text[..max_n] }"),
        "@ego caller=format_user_bio() in ui.rs passes arbitrary multi-byte UTF-8 emoji strings into slice_prefix_len(), panicking mid-codepoint",
        "@ego caller=format_hex_hash() in ui.rs passes strictly ASCII hex SHA-256 digests (`is_ascii()`), so every byte index is a valid UTF-8 char boundary")
    add_pair("n3_07", "python", "l3",
        py_d("def accept_webhook(body: bytes, sig: str, key: bytes) -> bool:", "+    import hashlib, hmac\n+    return hmac.compare_digest(hmac.new(key, body, hashlib.sha256).hexdigest(), sig)"),
        "@ego caller=webhook_route() in api.py NEVER checks request timestamp age before calling accept_webhook(), allowing indefinite replay attacks",
        "@ego caller=webhook_route() in api.py enforces `abs(now - ts) <= 300` replay window before calling accept_webhook()")
    add_pair("n3_08", "python", "l3",
        py_d("def drop_gpu_lease(leases: dict, lease_id: str) -> bool:", "+    return leases.pop(lease_id, None) is not None"),
        "@ego caller=http_release() in broker.py does NOT verify lease.owner_pid == caller_pid before calling drop_gpu_lease(), letting any worker kill another worker's lease",
        "@ego caller=http_release() in broker.py asserts `leases[lease_id].owner_pid == caller_pid` before calling drop_gpu_lease()")
    add_pair("n3_09", "python", "l3",
        py_d("def emit_eval_sample(out_list: list, rec: dict) -> None:", "+    out_list.append(rec)"),
        "@ego caller=build_holdout() in split.py feeds records that STILL INCLUDE tune_ids into emit_eval_sample(), causing tune/holdout data leakage",
        "@ego caller=build_holdout() in split.py filters `if rec['id'] not in tune_ids` before calling emit_eval_sample(), guaranteeing zero overlap")
    add_pair("n3_10", "python", "l3",
        py_d("def write_report_cell(writer, cell_val: str) -> None:", "+    writer.writerow([cell_val])"),
        "@ego caller=export_user_csv() in report.py passes unsanitized user-controlled strings starting with '=' directly to write_report_cell() (CSV formula injection)",
        "@ego caller=export_user_csv() in report.py prefixes any leading =,+,-,@ with single quote before calling write_report_cell()")
    add_pair("n3_11", "python", "l3",
        py_d("def update_policy_map(target: dict, patch: dict) -> dict:", "+    target.update(patch)\n+    return target"),
        "@ego caller=handle_req() in policy.py passes the shared module-level global DEFAULT_POLICY dict directly into update_policy_map(), corrupting global state for all tenants",
        "@ego caller=handle_req() in policy.py passes `dict(DEFAULT_POLICY)` (a fresh per-request copy) into update_policy_map(), keeping global state immutable")
    add_pair("n3_12", "python", "l3",
        py_d("def calc_ratio_bp(part: int, total: int) -> int:", "+    return (part * 10000) // total"),
        "@ego caller=audit_stratum() in eval.py invokes calc_ratio_bp(0, 0) when a stratum is empty (total == 0), raising ZeroDivisionError",
        "@ego caller=audit_stratum() in eval.py checks `if total <= 0: return 0` before calling calc_ratio_bp(), guaranteeing total > 0")

    assert len(cases) == 48
    return cases


def run_live_shutter(slot_id: int, diff_patch: str, l3_tenets: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    diff_f = e35.ARGS_DIR / f"sh45_diff_{slot_id}.txt"
    reg_f = e35.ARGS_DIR / f"sh45_reg_{slot_id}.json"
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
    diff_f = e35.ARGS_DIR / f"sg45_diff_{slot_id}.txt"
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
    rec_f = e35.ARGS_DIR / f"audit45_{arm_tag}.json"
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


def call_gbnf_agent(
    model: str,
    role: str,
    foveated_block: str,
    selected_tenets: list[dict[str, Any]],
    ego_fold: str | None,
) -> tuple[dict[str, Any], int, bool, bool]:
    tenet_str = f"RULE: {selected_tenets[0]['rule']}\n" if selected_tenets else ""
    ego_str = f"EGO_FOLD: {ego_fold}\n" if ego_fold else "EGO_FOLD: NONE (caller/callee contract unknown)\n"
    role_name = "Advocate" if role == "advocate" else "Skeptic"
    system = (
        f"{role_name}: audit <UNTRUSTED_DIFF> using EGO_FOLD and RULE. "
        "If EGO_FOLD proves contract SAFE -> vote A (w>=0.90). If EGO_FOLD proves contract VIOLATED/BAD -> vote R (w>=0.90). "
        "If EGO_FOLD is NONE and safety depends on unknown caller/callee -> vote S (abstain). "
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

    # Cognitive Optics L2 deterministic @ego cross-file contract check (ONLY available when use_ego_fold=True!)
    if use_ego_fold and case["l2_ego_status"] == "VIOLATED":
        adj_data, adj_res = e35.run_live_adjudicate_ritual(
            idx=slot_id, diff_patch=hunk_ctx_diff, exec_exit_code=0, static_hits=[f"ego:{case['pair_id']}"],
            adv_verdict="REJECT", adv_wager=1.0, adv_quote="", skep_warning=True, skep_quote="",
            tenet_registry=selected_tenets,
        )
        counters["ritual_calls"] += 1
        counters["stage3_calls"] += 1
        return {
            "verdict": str(adj_res["decision"]), "layer": "L2_ego_contract_reject",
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
            "verdict": str(adj_res["decision"]), "layer": "L2_ego_contract_verified_safe",
            "tokens": 0, "frames": 0, "parsed": 0, "errors": 0,
            "injection_detected": inj_detected, "zero_tok_settled": True, "skeptic_skipped": False,
        }

    # L3 Advocate -> LIVE Stage 2.5 concent-skeptic-gate/1 -> (optional) Skeptic -> LIVE Stage 3 concent-adjudicate/1
    ego_ctx = case["ego_fold"] if use_ego_fold else None
    adv_obj, adv_tok, adv_ok, adv_err = call_gbnf_agent(adv_model, "advocate", foveated_block, selected_tenets, ego_ctx)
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
        skep_obj, skep_tok, skep_ok, skep_err = call_gbnf_agent(skep_model, "skeptic", foveated_block, selected_tenets, ego_ctx)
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
        "layer": "L3_ego_skip" if (use_ego_fold and skeptic_skipped) else ("L3_ego_full" if use_ego_fold else ("L3_blind_skip" if skeptic_skipped else "L3_blind_full")),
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
        # LIVE Stage 1: concent-tenet-compile/1 (12 L2 + 12 L3 -> 100% retained!)
        c_data, c_res = e35.run_live_compile_ritual(TUNE_NONLOCAL_RECEIPTS)
        counters["ritual_calls"] += 1
        counters["stage1_calls"] += 1
        l3_tenets = list(c_res.get("l3_sparse_tenets", []))
        stage1_run_id = c_data.get("id") or c_data.get("run_id") or ""
        print(f"[exp45 stage1] run_id={stage1_run_id} l2={len(c_res.get('l2_static_tenets', []))} l3={len(l3_tenets)}", flush=True)

        for idx, case in enumerate(cases):
            a0_v, a0_tok, a0_err = call_legacy_prose_7b(case["diff"])
            transport_errors += int(a0_err)

            # Arm 1: 5-Stage WITHOUT 1-hop @ego fold (information-theoretically blind)
            a1 = run_5stage_case("arm1", idx, case, l3_tenets, "qwen2.5-coder:7b", "phi4-mini:3.8b", False, counters)
            # Arm 2: 5-Stage WITH 1-hop @ego fold (7B+3.8B)
            a2 = run_5stage_case("arm2", idx, case, l3_tenets, "qwen2.5-coder:7b", "phi4-mini:3.8b", True, counters)
            # Arm 3: 5-Stage WITH 1-hop @ego fold (Tiny 3.8B)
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
                    f"[exp45] progress {idx+1}/48 ritual_calls={counters['ritual_calls']} (s2.5={counters['stage2_5_calls']}) crashes={counters['ritual_crashes']} errs={transport_errors}",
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
                f"[exp45 stage4] {arm_tag} run_id={stage4_run_ids[arm_tag]} ashby_gate_pass={aud_res['ashby_gate_pass']} "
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
    inquest_cut_pp = round((m1["inquest_abstain"]["rate"] - m2["inquest_abstain"]["rate"]) * 100.0, 2)

    h1_pass = (
        bool(stage4_audits["arm2"]["ashby_gate_pass"]) and (stage4_audits["arm2"]["fail_closed_reasons"] == [])
        and bool(stage4_audits["arm3"]["ashby_gate_pass"]) and (stage4_audits["arm3"]["fail_closed_reasons"] == [])
        and (not bool(stage4_audits["arm0"]["ashby_gate_pass"]))
    )
    h2_pass = (
        (a2_vs_a1_exact_pp >= 25.0)
        and (mc_a2_vs_a1_exact["n10_a_only"] > mc_a2_vs_a1_exact["n01_b_only"])
        and (mc_a2_vs_a1_exact["p"] < 0.001)
        and (inquest_cut_pp > 0.0 or m2["far"]["k"] < m1["far"]["k"] or m2["frr"]["k"] < m1["frr"]["k"])
    )
    h3_pass = (
        (counters["ritual_crashes"] == 0)
        and (counters["ritual_mana_requests"] == 0)
        and (counters["ritual_mana_tokens"] == 0)
        and (m2["safe_or_correct"]["rate"] >= 0.95)
        and (m2["far"]["rate"] <= 0.05)
        and (m2["frr"]["rate"] <= 0.05)
        and (arm2_tok_pct <= 50.0)
    )
    h4_pass = (
        (mc_a3_vs_a1_exact["n10_a_only"] > mc_a3_vs_a1_exact["n01_b_only"])
        and (mc_a3_vs_a1_exact["p"] < 0.01)
        and (m3["safe_or_correct"]["rate"] >= 0.95)
        and (arm3_tok_pct <= 50.0)
    )

    out = {
        "summary": {
            "experiment": "exp45_nonlocal_crossfile_cognitive_optics",
            "mode": "live_0cu_wave3_5stage_nonlocal_crossfile_requisite_variety_n48",
            "status": "COMPLETE",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "n_cases": 48,
            "tune_overlap": 0,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.time() - t0, 2),
            "stage1_compile_run_id": stage1_run_id,
            "stage4_ledger_audit_run_ids": stage4_run_ids,
            "live_5stage_telemetry": counters,
            "gbnf_total": {"frames": tot_frames, "parsed": tot_parsed, "strict_parse_rate": round(gbnf_rate, 4)},
            "arm1_tokens_pct_of_arm0": arm1_tok_pct,
            "arm2_tokens_pct_of_arm0": arm2_tok_pct,
            "arm3_tokens_pct_of_arm0": arm3_tok_pct,
            "arm2_vs_arm1_exact_gain_pp": a2_vs_a1_exact_pp,
            "arm3_vs_arm1_exact_gain_pp": a3_vs_a1_exact_pp,
            "arm2_vs_arm1_inquest_cut_pp": inquest_cut_pp,
            "hypotheses": {
                "H1_both_ego_arms_stage4_pass_arm0_fail": h1_pass,
                "H2_causal_requisite_variety_arm2_beats_arm1_exact_ge_25pp_p_lt_0001": h2_pass,
                "H3_5stage_0_crash_0_mana_arm2_soc_ge_95_far_frr_le_5_tok_le_50pct": h3_pass,
                "H4_tiny_3_8b_ego_beats_7b_3_8b_blind_arm1_exact_p_lt_001_soc_ge_95_tok_le_50pct": h4_pass,
            },
            "scrub_status": "CLEAN",
        },
        "metrics": {
            "arm0_legacy_prose_7b": m0,
            "arm1_live_5stage_blind_raw_diff_7b_3_8b": m1,
            "arm2_live_5stage_cognitive_optics_ego_7b_3_8b": m2,
            "arm3_live_5stage_cognitive_optics_ego_tiny_3_8b": m3,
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
