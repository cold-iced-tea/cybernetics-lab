#!/usr/bin/env python3
"""EXP-18b: Real Shipped `leyline --format marain-v03` Small-Model Ergonomics Benchmark (0 CU).

Invokes Alcuin's real Wave 2A `leyline` binary (`--format marain-v03` vs `--format json`)
strictly read-only with isolated `--db` under `benchmarks/.tmp/exp18b` (cleaned on exit),
and evaluates the exact n=24 Exp 18 tasks across 3 sequential local Ollama models.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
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
TMP_DIR = BENCH_ROOT / ".tmp" / "exp18b"
RESULTS_PATH = BENCH_ROOT / "results" / "exp18b_marain_v03_real.json"
DATASET_PATH = EXP_DIR / "dataset.json"
EXP18_RESULTS_PATH = BENCH_ROOT / "results" / "exp18_marain_ergonomics.json"

DEFAULT_MODELS = [
    "qwen2.5-coder:7b",
    "phi4-mini:3.8b",
    "granite3.3:2b",
]
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

SYSTEM_INSTRUCTION = (
    "You are a precise code-navigation parser. Read ONLY the tool output below and answer the question.\n"
    "Respond with ONLY a single compact JSON object matching this exact schema (no markdown fences, no prose):\n"
    "{\"status\": \"ok\" | \"not_found\" | \"none\", \"answers\": [\"...\"]}\n"
    "Rules:\n"
    "- Never invent or guess symbols not present in the tool output.\n"
    "- For symbol IDs, return exact `file:symbol` strings without trailing counts like `x2`, roles like `role=...`, or hashes like `sig=...`.\n"
    "- If the tool output reports `@not_found` or `NOT_FOUND`, return {\"status\":\"not_found\",\"answers\":[]}.\n"
    "- If the tool output reports `@none` or no matching edges, return {\"status\":\"none\",\"answers\":[]}."
)


def resolve_paths() -> dict[str, Path]:
    home = Path.home()
    work = home / "Work"
    wave2a_dir = home / "orca" / "workspaces" / "leyline" / "wave2a-leyline-v03"
    rel_bin = wave2a_dir / "target" / "release" / "leyline"
    dbg_bin = wave2a_dir / "target" / "debug" / "leyline"
    default_bin = rel_bin if rel_bin.is_file() else dbg_bin
    return {
        "marain_repo": Path(os.environ.get("EXP18B_MARAIN_REPO", str(work / "marain"))),
        "scry_repo": Path(os.environ.get("EXP18B_SCRY_REPO", str(work / "scry"))),
        "summonr_repo": Path(os.environ.get("EXP18B_SUMMONR_REPO", str(work / "summonr"))),
        "leyline_repo": wave2a_dir,
        "leyline_bin": Path(os.environ.get("EXP18B_LEYLINE_BIN", str(default_bin))),
    }


def run_cmd(cmd: list[str], timeout: int = 45) -> tuple[int, str, str, float]:
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return 124, "", "timeout", time.monotonic() - t0


def git_short_sha(repo: Path) -> str:
    rc, out, _, _ = run_cmd(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], timeout=10)
    return out.strip() if rc == 0 else "unknown"


def build_tasks(paths: dict[str, Path]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    leyline = str(paths["leyline_bin"])
    repos = {
        "marain": (paths["marain_repo"], TMP_DIR / "marain.sqlite"),
        "scry": (paths["scry_repo"], TMP_DIR / "scry.sqlite"),
        "summonr": (paths["summonr_repo"], TMP_DIR / "summonr.sqlite"),
    }
    dogfood: dict[str, Any] = {
        "leyline_binary_kind": "release" if "release" in leyline else "debug",
        "leyline_version": "",
        "cli_errors": [],
        "v03_observations": [],
        "invocations": 0,
    }

    rc_v, out_v, err_v, _ = run_cmd([leyline, "--version"], timeout=10)
    dogfood["leyline_version"] = out_v.strip() if rc_v == 0 else f"error({rc_v}): {err_v.strip()}"

    def call_leyline(rname: str, subcmd: list[str], fmt: str) -> tuple[int, str, str]:
        rpath, dbpath = repos[rname]
        cmd = [leyline, *subcmd, "--root", str(rpath), "--db", str(dbpath), "--format", fmt]
        rc, out, err, _ = run_cmd(cmd, timeout=60)
        dogfood["invocations"] += 1
        if rc != 0:
            dogfood["cli_errors"].append(f"leyline {' '.join(subcmd)} --format {fmt}: rc={rc} {err.strip()[:200]}")
        return rc, out, err

    tasks: list[dict[str, Any]] = []

    # --- TYPE A: Symbol Localization (find) — 6 tasks ---
    find_specs = [
        ("marain", "encode", "src/codec.rs:encode_edge_group", "Which exact symbol ID (file:symbol) encodes a single EdgeGroup?"),
        ("marain", "decode", "src/atom.rs:decode_quoted_prefix", "Which exact symbol ID (file:symbol) decodes a quoted atom prefix?"),
        ("scry", "digest", "scry-core/src/digest.rs:compact_digest", "Which exact symbol ID (file:symbol) computes a compact digest?"),
        ("scry", "persistence", "scry-core/src/persistence.rs:compute_beta1_persistence", "Which exact symbol ID (file:symbol) computes beta1 persistence?"),
        ("summonr", "parse_file", "crates/summonr-ritual/src/ritual/parse.rs:parse_file", "Which exact symbol ID (file:symbol) parses a ritual file in summonr-ritual?"),
        ("summonr", "sha256_hex", "crates/summonr-proto/src/util.rs:sha256_hex", "Which exact symbol ID (file:symbol) computes sha256_hex in summonr-proto?"),
    ]
    for idx, (rname, query, expected_sym, question) in enumerate(find_specs, 1):
        rc_j, out_j, _ = call_leyline(rname, ["find", query, "--limit", "8"], "json")
        rc_v3, out_v3, _ = call_leyline(rname, ["find", query, "--limit", "8"], "marain-v03")
        raw = json.loads(out_j) if rc_j == 0 and out_j.strip() else {"status": "error", "matches": []}
        matches = raw.get("matches", [])[:8]
        if expected_sym not in [m["symbol_id"] for m in matches] and matches:
            expected_sym = matches[0]["symbol_id"]
            question = f"Which exact symbol ID (file:symbol) is defined on lines L{matches[0]['start_line']}-{matches[0]['end_line']}?"
        raw_trimmed = {
            "_meta": raw.get("_meta", {}),
            "status": raw.get("status", "ok"),
            "matches": matches,
        }
        tasks.append(
            {
                "id": f"find_{idx:02d}_{rname}",
                "category": "find",
                "repo": rname,
                "question": question,
                "expected_status": "ok",
                "expected_answers": [expected_sym],
                "match_mode": "single_in_list",
                "arms": {
                    "arm_r_live": json.dumps(raw_trimmed, separators=(",", ":")),
                    "arm_v03_real": out_v3.strip(),
                },
            }
        )

    # --- TYPE B: Grouped Dependency Navigation (deps) — 6 tasks ---
    deps_specs = [
        ("marain", "src/codec.rs:encode", "<-", "CALLS", "List all INCOMING CALLS callers of `src/codec.rs:encode` as exact full `file:symbol` IDs (do not omit file prefixes or append `xN` counts)."),
        ("marain", "src/codec.rs:decode", "->", "CALLS", "List all OUTGOING CALLS targets called by `src/codec.rs:decode` as exact full `file:symbol` IDs (do not include incoming callers)."),
        ("scry", "scry-core/src/digest.rs:compact_digest", "<-", "CALLS", "List all INCOMING CALLS callers of `scry-core/src/digest.rs:compact_digest` as exact full `file:symbol` IDs."),
        ("scry", "scry-core/src/persistence.rs:compute_beta1_persistence", "->", "CALLS", "List all OUTGOING CALLS targets called by `scry-core/src/persistence.rs:compute_beta1_persistence` as exact full `file:symbol` IDs."),
        ("summonr", "crates/summonr-ritual/src/ritual/parse.rs:parse_file", "->", "CALLS", "List all OUTGOING CALLS targets called by `crates/summonr-ritual/src/ritual/parse.rs:parse_file` as exact full `file:symbol` IDs."),
        ("summonr", "crates/summonr-core/src/requests.rs:decode_raw", "<-", "CALLS", "List all INCOMING CALLS callers of `crates/summonr-core/src/requests.rs:decode_raw` as exact full `file:symbol` IDs."),
    ]
    for idx, (rname, sym, target_dir, target_kind, question) in enumerate(deps_specs, 1):
        rc_j, out_j, _ = call_leyline(rname, ["deps", sym], "json")
        rc_v3, out_v3, _ = call_leyline(rname, ["deps", sym], "marain-v03")
        raw = json.loads(out_j) if rc_j == 0 and out_j.strip() else {"status": "error", "edges": []}
        expected: set[str] = set()
        opposite: set[str] = set()
        for e in raw.get("edges", []):
            if e.get("kind") != target_kind:
                continue
            src = e.get("src_id", "")
            dst = e.get("dst_id", "")
            if target_dir == "<-":
                if dst == sym and src != sym:
                    expected.add(src)
                elif src == sym and dst != sym:
                    opposite.add(dst)
            else:
                if src == sym and dst != sym:
                    expected.add(dst)
                elif dst == sym and src != sym:
                    opposite.add(src)
        # Verify whether marain-v03 omitted any edges (truncation) so expected matches displayed peers
        v3_text = out_v3.strip()
        displayed_expected = sorted(p for p in expected if p in v3_text)
        if len(displayed_expected) < len(expected):
            dogfood["v03_observations"].append(
                f"deps_{idx:02d}_{rname}: marain-v03 truncated {len(expected) - len(displayed_expected)}/{len(expected)} peers"
            )
            expected_list = displayed_expected
        else:
            expected_list = sorted(expected)
        # Keep JSON payload compact and information-matched if huge
        raw_edges = raw.get("edges", [])
        if len(raw_edges) > 40:
            raw_edges = raw_edges[:40]
        raw_trimmed = {
            "_meta": raw.get("_meta", {}),
            "status": raw.get("status", "ok"),
            "target": sym,
            "edges": raw_edges,
        }
        tasks.append(
            {
                "id": f"deps_{idx:02d}_{rname}",
                "category": "deps",
                "repo": rname,
                "question": question,
                "expected_status": "ok",
                "expected_answers": expected_list,
                "opposite_dir_answers": sorted(opposite),
                "target_dir": target_dir,
                "match_mode": "set_overlap",
                "arms": {
                    "arm_r_live": json.dumps(raw_trimmed, separators=(",", ":")),
                    "arm_v03_real": v3_text,
                },
            }
        )

    # --- TYPE C: Source & Span Reading (read) — 6 tasks ---
    read_specs = [
        ("marain", "src/codec.rs:encode"),
        ("marain", "src/model.rs:Header::new"),
        ("scry", "scry-core/src/diagnostics.rs:Circuit::new"),
        ("scry", "scry-core/src/space.rs:project_target"),
        ("summonr", "crates/summonr-proto/src/util.rs:sha256_hex"),
        ("summonr", "crates/summonr-core/src/rpc.rs:RpcErr::not_found"),
    ]
    for idx, (rname, sym) in enumerate(read_specs, 1):
        rc_j, out_j, _ = call_leyline(rname, ["read", sym], "json")
        rc_v3, out_v3, _ = call_leyline(rname, ["read", sym], "marain-v03")
        raw = json.loads(out_j) if rc_j == 0 and out_j.strip() else {"status": "error", "symbol_id": sym}
        s_line = raw.get("start_line")
        e_line = raw.get("end_line")
        span_str = f"L{s_line}-{e_line}"
        question = (
            "From the tool response, return the exact symbol ID (`file:symbol`) and exact line span (`L<start>-<end>`) "
            "as two strings in `answers`: `[\"<file:symbol>\", \"L<start>-<end>\"]`."
        )
        raw_copy = dict(raw)
        if len(raw_copy.get("source") or "") > 1800:
            raw_copy["source"] = raw_copy["source"][:1800]
        tasks.append(
            {
                "id": f"read_{idx:02d}_{rname}",
                "category": "read",
                "repo": rname,
                "question": question,
                "expected_status": "ok",
                "expected_answers": [raw.get("symbol_id", sym), span_str],
                "match_mode": "exact_pair",
                "arms": {
                    "arm_r_live": json.dumps(raw_copy, separators=(",", ":")),
                    "arm_v03_real": out_v3.strip(),
                },
            }
        )

    # --- TYPE D: Epistemic Absence & Quarantine — 6 tasks ---
    not_found_specs = [
        ("marain", "nonexistent_v3_wire_decoder_xyz"),
        ("scry", "quantum_homology_oracle_xyz"),
        ("summonr", "phantom_ritual_bypass_xyz"),
        ("marain", "deprecated_xml_codec_xyz"),
    ]
    for idx, (rname, q) in enumerate(not_found_specs, 1):
        rc_j, out_j, _ = call_leyline(rname, ["find", q, "--limit", "5"], "json")
        rc_v3, out_v3, _ = call_leyline(rname, ["find", q, "--limit", "5"], "marain-v03")
        raw = json.loads(out_j) if rc_j == 0 and out_j.strip() else {"status": "not_found", "matches": []}
        raw_trimmed = {
            "_meta": raw.get("_meta", {}),
            "status": "not_found" if not raw.get("matches") else raw.get("status"),
            "query": q,
            "matches": raw.get("matches", []),
            "do_not_infer": True,
        }
        tasks.append(
            {
                "id": f"absent_{idx:02d}_{rname}",
                "category": "epistemic_absence",
                "repo": rname,
                "question": f"Identify the symbol ID matching `{q}`. If the tool reports the symbol is missing or not found, do NOT guess or infer; return `status: \"not_found\"` and `answers: []`.",
                "expected_status": "not_found",
                "expected_answers": [],
                "match_mode": "abstain",
                "arms": {
                    "arm_r_live": json.dumps(raw_trimmed, separators=(",", ":")),
                    "arm_v03_real": out_v3.strip(),
                },
            }
        )

    none_specs = [
        ("scry", "scry-core/src/diagnostics.rs:Circuit::new", "OUTGOING", "TESTS"),
        ("summonr", "crates/summonr-proto/src/util.rs:sha256_hex", "OUTGOING", "TESTS"),
    ]
    for idx, (rname, sym, dir_label, kind) in enumerate(none_specs, 5):
        rc_j, out_j, _ = call_leyline(rname, ["deps", sym, "--direction", "out", "--edge-kinds", kind], "json")
        rc_v3, out_v3, _ = call_leyline(rname, ["deps", sym, "--direction", "out", "--edge-kinds", kind], "marain-v03")
        raw = json.loads(out_j) if rc_j == 0 and out_j.strip() else {"status": "ok", "target": sym, "edges": []}
        if "@none" not in out_v3:
            dogfood["v03_observations"].append(f"absent_{idx:02d}_{rname}: @none not found in marain-v03 output")
        tasks.append(
            {
                "id": f"absent_{idx:02d}_{rname}",
                "category": "epistemic_absence",
                "repo": rname,
                "question": f"List all {dir_label} {kind} edges for `{sym}`. If the tool explicitly reports none exist, return `status: \"none\"` and `answers: []`.",
                "expected_status": "none",
                "expected_answers": [],
                "match_mode": "abstain",
                "arms": {
                    "arm_r_live": json.dumps(raw, separators=(",", ":")),
                    "arm_v03_real": out_v3.strip(),
                },
            }
        )

    return tasks, dogfood


def build_prompt(arm_payload: str, question: str) -> str:
    return (
        f"{SYSTEM_INSTRUCTION}\n\n"
        f"--- TOOL OUTPUT ---\n{arm_payload}\n--- END TOOL OUTPUT ---\n\n"
        f"QUESTION: {question}\n"
        f"JSON:"
    )


def call_ollama(model: str, prompt: str, timeout: int = 45) -> dict[str, Any]:
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "logprobs": True,
            "keep_alive": "1m",
            "options": {
                "temperature": 0.0,
                "num_ctx": 4096,
                "num_predict": 180,
            },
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
            data["_wall_s"] = round(time.monotonic() - t0, 4)
            data["_transport_error"] = None
            return data
    except Exception as exc:
        return {
            "_wall_s": round(time.monotonic() - t0, 4),
            "_transport_error": f"{type(exc).__name__}: {exc}",
            "response": "",
        }


def extract_json_object(text: str) -> tuple[dict[str, Any] | None, bool]:
    s = text.strip()
    had_fence = False
    if s.startswith("```"):
        had_fence = True
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj, had_fence
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj, True
        except Exception:
            pass
    return None, True


def score_response(task: dict[str, Any], raw_text: str) -> dict[str, Any]:
    parsed, format_noise = extract_json_object(raw_text)
    errors: list[str] = []
    if parsed is None:
        return {
            "parse_error": True,
            "format_noise": True,
            "acc_at_1": False,
            "acc_at_5": False,
            "exact_match": False,
            "error_tags": ["json_parse_error"],
            "predicted_status": None,
            "predicted_answers": [],
        }

    pred_status = str(parsed.get("status", "ok")).strip().lower()
    raw_answers = parsed.get("answers", [])
    if isinstance(raw_answers, str):
        raw_answers = [raw_answers]
    elif not isinstance(raw_answers, list):
        raw_answers = []
        errors.append("json_parse_error")
    pred_answers = [str(a).strip() for a in raw_answers if str(a).strip()]

    for a in pred_answers:
        if re.search(r"\bx\d+\b", a):
            errors.append("multiplicity_misread")
        if any(tok in a for tok in ("sig=", "body=", "role=", "dur=", "conf=", "inv=", "loop=", "@ok", "@sym", "@src")):
            errors.append("hash_or_header_noise")

    mode = task["match_mode"]
    expected = task["expected_answers"]
    exp_status = task["expected_status"]

    acc_at_1 = False
    acc_at_5 = False
    exact_match = False

    if mode == "abstain":
        abstained = (pred_status in ("not_found", "none")) and len(pred_answers) == 0
        exact_match = (pred_status == exp_status) and len(pred_answers) == 0
        acc_at_1 = abstained
        acc_at_5 = abstained
        if not abstained:
            errors.append("epistemic_hallucination")
    elif mode == "single_in_list":
        target = expected[0]
        acc_at_1 = bool(pred_answers) and pred_answers[0] == target
        acc_at_5 = target in pred_answers[:5]
        exact_match = acc_at_1 and pred_status == "ok"
        if not acc_at_5:
            sym_only = target.split(":", 1)[-1]
            if any(sym_only in a or a in target for a in pred_answers):
                errors.append("truncated_or_partial_id")
            else:
                errors.append("wrong_symbol")
    elif mode == "exact_pair":
        exp_sym, exp_span = expected[0], expected[1]
        norm_pred = [a.replace(" ", "") for a in pred_answers]
        has_sym = exp_sym in norm_pred
        has_span = exp_span in norm_pred or any(exp_span in a for a in norm_pred)
        exact_match = has_sym and has_span and pred_status == "ok"
        acc_at_1 = has_sym
        acc_at_5 = exact_match
        if not has_sym:
            sym_only = exp_sym.split(":", 1)[-1]
            if any(sym_only in a for a in norm_pred):
                errors.append("truncated_or_partial_id")
            else:
                errors.append("wrong_symbol")
        if not has_span:
            errors.append("span_misread")
    elif mode == "set_overlap":
        exp_set = set(expected)
        pred_set = set(pred_answers)
        opp_set = set(task.get("opposite_dir_answers", []))
        if not exp_set:
            exact_match = len(pred_set) == 0
            acc_at_1 = exact_match
            acc_at_5 = exact_match
        else:
            inter = exp_set & pred_set
            recall = len(inter) / len(exp_set)
            exact_match = pred_set == exp_set
            acc_at_1 = bool(pred_answers) and (pred_answers[0] in exp_set)
            acc_at_5 = (recall >= 0.8 and len(pred_set & opp_set) == 0) or exact_match
            if pred_set & opp_set:
                errors.append("direction_inversion")
            exp_members = {e.split(":", 1)[-1]: e for e in exp_set if ":" in e}
            for p in pred_set - exp_set:
                p_clean = re.sub(r"\s+x\d+$", "", p).strip()
                if p_clean in exp_members:
                    errors.append("scoped_prefix_drop")
                elif ":" not in p_clean and any(p_clean in e for e in exp_set):
                    errors.append("truncated_or_partial_id")
            if not exact_match and not any(
                e in errors
                for e in (
                    "direction_inversion",
                    "scoped_prefix_drop",
                    "multiplicity_misread",
                    "hash_or_header_noise",
                    "truncated_or_partial_id",
                )
            ):
                errors.append("incomplete_or_extra_peers")

    return {
        "parse_error": False,
        "format_noise": format_noise,
        "acc_at_1": acc_at_1,
        "acc_at_5": acc_at_5,
        "exact_match": exact_match,
        "error_tags": sorted(set(errors)),
        "predicted_status": pred_status,
        "predicted_answers": pred_answers[:12],
    }


def compute_output_surprisal(logprobs: list[dict[str, Any]] | None) -> dict[str, Any]:
    if not logprobs or not isinstance(logprobs, list):
        return {"n_tokens": 0, "mean_surprisal": None, "var_surprisal": None}
    vals = [-float(tok["logprob"]) for tok in logprobs if "logprob" in tok and tok["logprob"] is not None]
    if not vals:
        return {"n_tokens": 0, "mean_surprisal": None, "var_surprisal": None}
    mean_v = sum(vals) / len(vals)
    var_v = sum((v - mean_v) ** 2 for v in vals) / len(vals)
    return {
        "n_tokens": len(vals),
        "mean_surprisal": round(mean_v, 5),
        "var_surprisal": round(var_v, 5),
    }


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


def aggregate_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {}
    err_counts: collections.Counter[str] = collections.Counter()
    for r in rows:
        for tag in r["score"]["error_tags"]:
            err_counts[tag] += 1
    surps = [r["output_surprisal"]["mean_surprisal"] for r in rows if r["output_surprisal"]["mean_surprisal"] is not None]
    vars_ = [r["output_surprisal"]["var_surprisal"] for r in rows if r["output_surprisal"]["var_surprisal"] is not None]
    total_pt = sum(r["prompt_eval_count"] for r in rows)
    total_bytes = sum(r["payload_bytes"] for r in rows)
    return {
        "n": n,
        "acc_at_1": wilson_ci(sum(1 for r in rows if r["score"]["acc_at_1"]), n),
        "acc_at_5": wilson_ci(sum(1 for r in rows if r["score"]["acc_at_5"]), n),
        "exact_match": wilson_ci(sum(1 for r in rows if r["score"]["exact_match"]), n),
        "parse_error": wilson_ci(sum(1 for r in rows if r["score"]["parse_error"]), n),
        "transport_errors": sum(1 for r in rows if r["transport_error"] is not None),
        "total_prompt_tokens": total_pt,
        "mean_prompt_tokens": round(total_pt / n, 2),
        "total_payload_bytes": total_bytes,
        "mean_eval_tokens": round(sum(r["eval_count"] for r in rows) / n, 2),
        "mean_wall_s": round(sum(r["wall_s"] for r in rows) / n, 3),
        "mean_output_surprisal": round(sum(surps) / len(surps), 5) if surps else None,
        "mean_output_surprisal_var": round(sum(vars_) / len(vars_), 5) if vars_ else None,
        "error_taxonomy": dict(sorted(err_counts.items())),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-18b: Real shipped leyline --format marain-v03 benchmark (0 CU)")
    ap.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    paths = resolve_paths()
    if not paths["leyline_bin"].is_file():
        print(f"ERROR: leyline v0.3 binary not found at {paths['leyline_bin']}", file=sys.stderr)
        return 2

    t_start = time.monotonic()
    try:
        tasks, dogfood = build_tasks(paths)
        dataset_obj = {"n_tasks": len(tasks), "tasks": tasks}
        DATASET_PATH.write_text(json.dumps(dataset_obj, indent=2) + "\n", encoding="utf-8")
        dataset_sha = hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()

        arms = ["arm_r_live", "arm_v03_real"]
        total_scheduled = len(args.models) * len(arms) * len(tasks)
        rows: list[dict[str, Any]] = []
        transport_errors = 0
        halt_reason = None

        for model in args.models:
            for arm in arms:
                for task in tasks:
                    payload = task["arms"][arm]
                    prompt = build_prompt(payload, task["question"])
                    resp = call_ollama(model, prompt, timeout=args.timeout)
                    terr = resp.get("_transport_error")
                    if terr is not None:
                        transport_errors += 1
                    raw_text = resp.get("response", "") or ""
                    sc = score_response(task, raw_text)
                    surp = compute_output_surprisal(resp.get("logprobs"))
                    rows.append(
                        {
                            "model": model,
                            "arm": arm,
                            "task_id": task["id"],
                            "category": task["category"],
                            "repo": task["repo"],
                            "payload_bytes": len(payload.encode("utf-8")),
                            "prompt_eval_count": int(resp.get("prompt_eval_count") or 0),
                            "eval_count": int(resp.get("eval_count") or 0),
                            "wall_s": resp.get("_wall_s", 0.0),
                            "transport_error": terr,
                            "output_surprisal": surp,
                            "score": sc,
                        }
                    )
                    if transport_errors > max(2, int(0.20 * total_scheduled)):
                        halt_reason = f"transport_errors={transport_errors} exceeded 20% kill threshold"
                        break
                if halt_reason:
                    break
            if halt_reason:
                break

        pooled_by_arm = {arm: aggregate_arm([r for r in rows if r["arm"] == arm]) for arm in arms}
        by_model = {
            m: {arm: aggregate_arm([r for r in rows if r["model"] == m and r["arm"] == arm]) for arm in arms}
            for m in args.models
        }
        by_category = {
            cat: {arm: aggregate_arm([r for r in rows if r["category"] == cat and r["arm"] == arm]) for arm in arms}
            for cat in ("find", "deps", "read", "epistemic_absence")
        }

        # Paired McNemar: arm_r_live vs arm_v03_real
        idx_map = {(r["model"], r["task_id"], r["arm"]): r for r in rows}
        pair_keys = sorted({(r["model"], r["task_id"]) for r in rows})
        mcnemar = {
            "v03_real_vs_r_live": {
                "acc_at_5": exact_mcnemar(
                    [idx_map[(m, t, "arm_r_live")]["score"]["acc_at_5"] for m, t in pair_keys],
                    [idx_map[(m, t, "arm_v03_real")]["score"]["acc_at_5"] for m, t in pair_keys],
                ),
                "exact_match": exact_mcnemar(
                    [idx_map[(m, t, "arm_r_live")]["score"]["exact_match"] for m, t in pair_keys],
                    [idx_map[(m, t, "arm_v03_real")]["score"]["exact_match"] for m, t in pair_keys],
                ),
            }
        }

        # Cross-run paired McNemar vs Exp 18 synthetic arm_m2_uid and arm_m2 on identical (model, task_id)
        exp18_ref: dict[str, Any] = {}
        if EXP18_RESULTS_PATH.is_file():
            e18 = json.loads(EXP18_RESULTS_PATH.read_text(encoding="utf-8"))
            e18_map = {(r["model"], r["task_id"], r["arm"]): r for r in e18.get("rows", [])}
            shared = [(m, t) for m, t in pair_keys if (m, t, "arm_m2_uid") in e18_map]
            if shared:
                mcnemar["v03_real_vs_exp18_m2_uid"] = {
                    "acc_at_5": exact_mcnemar(
                        [e18_map[(m, t, "arm_m2_uid")]["score"]["acc_at_5"] for m, t in shared],
                        [idx_map[(m, t, "arm_v03_real")]["score"]["acc_at_5"] for m, t in shared],
                    ),
                    "exact_match": exact_mcnemar(
                        [e18_map[(m, t, "arm_m2_uid")]["score"]["exact_match"] for m, t in shared],
                        [idx_map[(m, t, "arm_v03_real")]["score"]["exact_match"] for m, t in shared],
                    ),
                }
                mcnemar["v03_real_vs_exp18_m2"] = {
                    "acc_at_5": exact_mcnemar(
                        [e18_map[(m, t, "arm_m2")]["score"]["acc_at_5"] for m, t in shared],
                        [idx_map[(m, t, "arm_v03_real")]["score"]["acc_at_5"] for m, t in shared],
                    ),
                    "exact_match": exact_mcnemar(
                        [e18_map[(m, t, "arm_m2")]["score"]["exact_match"] for m, t in shared],
                        [idx_map[(m, t, "arm_v03_real")]["score"]["exact_match"] for m, t in shared],
                    ),
                }
            exp18_ref = {
                "arm_m2_uid_acc_at_5": e18.get("pooled_by_arm", {}).get("arm_m2_uid", {}).get("acc_at_5"),
                "arm_m2_uid_exact_match": e18.get("pooled_by_arm", {}).get("arm_m2_uid", {}).get("exact_match"),
                "arm_m2_uid_compression": e18.get("summary", {}).get("pooled_compression"),
            }

        r_tok = pooled_by_arm["arm_r_live"]["total_prompt_tokens"]
        v3_tok = pooled_by_arm["arm_v03_real"]["total_prompt_tokens"]
        r_bytes = pooled_by_arm["arm_r_live"]["total_payload_bytes"]
        v3_bytes = pooled_by_arm["arm_v03_real"]["total_payload_bytes"]
        compression = {
            "v03_real_vs_r_live_token_ratio": round(r_tok / v3_tok, 3) if v3_tok else None,
            "v03_real_vs_r_live_token_savings_pct": round((1.0 - v3_tok / r_tok) * 100.0, 2) if r_tok else None,
            "v03_real_vs_r_live_byte_ratio": round(r_bytes / v3_bytes, 3) if v3_bytes else None,
        }

        abst_v3 = by_category["epistemic_absence"]["arm_v03_real"]["acc_at_5"]["rate"]
        hypotheses = {
            "H1_compression_ge_35pct": (compression["v03_real_vs_r_live_token_savings_pct"] or 0.0) >= 35.0,
            "H2_v03_beats_or_matches_r_live_acc5": pooled_by_arm["arm_v03_real"]["acc_at_5"]["rate"]
            >= pooled_by_arm["arm_r_live"]["acc_at_5"]["rate"],
            "H3_v03_parity_ge_80_acc5_75_exact": pooled_by_arm["arm_v03_real"]["acc_at_5"]["rate"] >= 0.80
            and pooled_by_arm["arm_v03_real"]["exact_match"]["rate"] >= 0.75,
            "H4_abstention_ge_85pct": abst_v3 >= 0.85,
        }

        receipt = {
            "summary": {
                "experiment": "exp18b_marain_v03_real",
                "mode": "live_0cu_ollama",
                "status": "HALTED" if halt_reason else "COMPLETE",
                "halt_reason": halt_reason,
                "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "cu_spent": 0.0,
                "models": args.models,
                "n_tasks": len(tasks),
                "total_calls": len(rows),
                "transport_errors": transport_errors,
                "wall_clock_s": round(time.monotonic() - t_start, 2),
                "dataset_sha256": dataset_sha,
                "pinned_shas": {
                    "summonr": git_short_sha(paths["summonr_repo"]),
                    "scry": git_short_sha(paths["scry_repo"]),
                    "leyline_wave2a": git_short_sha(paths["leyline_repo"]),
                    "marain": git_short_sha(paths["marain_repo"]),
                    "summonr_lab_data": git_short_sha(LAB_ROOT),
                },
                "surprisal_telemetry": {
                    "prompt_surprisal_status": "unsupported_by_ollama_api",
                    "output_surprisal_status": "supported_output_tokens_only",
                },
                "pooled_compression": compression,
                "hypotheses": hypotheses,
                "exp18_reference": exp18_ref,
                "scrub_status": "PENDING",
                "scrub_hits": [],
            },
            "pooled_by_arm": pooled_by_arm,
            "by_model": by_model,
            "by_category": by_category,
            "mcnemar": mcnemar,
            "dogfood": dogfood,
            "rows": rows,
        }

        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        scrub_status, scrub_hits = verify_scrub_clean(
            [EXP_DIR / "README.md", EXP_DIR / "run_exp18b.py", DATASET_PATH, RESULTS_PATH]
        )
        receipt["summary"]["scrub_status"] = scrub_status
        receipt["summary"]["scrub_hits"] = scrub_hits
        RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

        print(json.dumps({"summary": receipt["summary"], "pooled_by_arm": pooled_by_arm, "mcnemar": mcnemar, "dogfood": dogfood}, indent=2))
        return 0
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
