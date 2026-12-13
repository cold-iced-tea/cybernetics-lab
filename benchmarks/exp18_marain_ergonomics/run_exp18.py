#!/usr/bin/env python3
"""EXP-18: Marain v0.2.1 Small-Model Ergonomics & UID Profiler (0 CU, Local Ollama).

Follows the Ashby Protocol:
- Grounded tasks extracted via pinned `leyline` v3 release binary from `marain`, `scry`, `summonr`.
- Paired 3-arm evaluation:
    * arm_r      : Verbose `leyline --format json` baseline
    * arm_m2     : Canonical Marain v0.2.1 wire grammar (`marain/SPEC.md`)
    * arm_m2_uid : Explicit-framing / UID-smoothed Marain ablation (v0.3 candidate)
- Sequential local Ollama calls (`temp=0.0`, `num_ctx=4096`, timeout <= 45s).
- Honest logprobs reporting: Ollama exposes output-token logprobs only (not prompt-token logprobs).
- Exact Wilson 95% CIs, two-sided exact McNemar tests, per-sigil error taxonomy, and scrub check.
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
TMP_DIR = BENCH_ROOT / ".tmp"
RESULTS_PATH = BENCH_ROOT / "results" / "exp18_marain_ergonomics.json"
DATASET_PATH = EXP_DIR / "dataset.json"

DEFAULT_MODELS = [
    "qwen2.5-coder:7b",
    "phi4-mini:3.8b",
    "granite3.3:2b",
]
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


def resolve_paths() -> dict[str, Path]:
    home = Path.home()
    work = home / "Work"
    return {
        "marain_repo": Path(os.environ.get("EXP18_MARAIN_REPO", str(work / "marain"))),
        "scry_repo": Path(os.environ.get("EXP18_SCRY_REPO", str(work / "scry"))),
        "summonr_repo": Path(os.environ.get("EXP18_SUMMONR_REPO", str(work / "summonr"))),
        "leyline_bin": Path(
            os.environ.get(
                "EXP18_LEYLINE_BIN",
                str(home / "orca" / "workspaces" / "leyline" / "leyline-body-fts" / "target" / "release" / "leyline"),
            )
        ),
        "scry_bin": Path(os.environ.get("EXP18_SCRY_BIN", str(work / "scry" / "target" / "release" / "scry"))),
        "summonr_bin": Path(
            os.environ.get("EXP18_SUMMONR_BIN", str(work / "summonr" / "target" / "release" / "summonr"))
        ),
    }


def run_cmd(cmd: list[str], timeout: int = 30) -> tuple[int, str, str, float]:
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return 124, "", "timeout", time.monotonic() - t0


def git_short_sha(repo: Path) -> str:
    rc, out, _, _ = run_cmd(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], timeout=10)
    return out.strip() if rc == 0 else "unknown"


# ---------------------------------------------------------------------------
# Marain v0.2.1 & Arm M2-UID encoders (from grounded leyline JSON payloads)
# ---------------------------------------------------------------------------

def _atom(s: str) -> str:
    if not s or any(c.isspace() or c in '"\\[](),' for c in s):
        return json.dumps(s)
    return s


def _prov_sigil(conf: str) -> str:
    return {
        "static_exact": "=",
        "static_heuristic": "~",
        "dynamic": "+",
    }.get(conf, "?")


def _prov_label(conf: str) -> str:
    return {
        "static_exact": "exact",
        "static_heuristic": "heuristic",
        "dynamic": "dynamic",
    }.get(conf, "unknown")


def encode_find_m2(matches: list[dict[str, Any]], query: str) -> str:
    header = "@ok/leyline task=exp18 updated=0 inv=[] quarantined=0 loop=ok(1)"
    if not matches:
        return f"{header}\n@not_found do_not_infer=true query={_atom(query)}"
    lines = [header]
    for m in matches:
        sym = m["symbol_id"]
        kind = m["kind"]
        s_line = m["start_line"]
        e_line = m["end_line"]
        sig_h = (m.get("signature_hash") or "")[:8]
        body_h = (m.get("body_hash") or "")[:8]
        sig_txt = " ".join((m.get("signature") or "").split())
        if len(sig_txt) > 140:
            sig_txt = sig_txt[:137] + "..."
        lines.append(
            f"{sym} [{kind} L{s_line}-{e_line}] sig={sig_h} body={body_h} :: {sig_txt}"
        )
    return "\n".join(lines)


def encode_find_m2_uid(matches: list[dict[str, Any]], query: str) -> str:
    if not matches:
        return f"STATUS: NOT_FOUND (do not infer; query={query})"
    lines = [f"OK leyline find ({len(matches)} matches):"]
    for m in matches:
        sym = m["symbol_id"]
        kind = m["kind"]
        s_line = m["start_line"]
        e_line = m["end_line"]
        sig_txt = " ".join((m.get("signature") or "").split())
        if len(sig_txt) > 140:
            sig_txt = sig_txt[:137] + "..."
        lines.append(f"- {sym} [{kind} L{s_line}-{e_line}] :: {sig_txt}")
    return "\n".join(lines)


def _group_edges(
    target_sym: str, edges: list[dict[str, Any]], max_peers_per_group: int = 8
) -> list[dict[str, Any]]:
    """Group edges by (confidence, direction, kind) and count peer multiplicity."""
    buckets: dict[tuple[str, str, str], collections.Counter[str]] = collections.defaultdict(
        collections.Counter
    )
    for e in edges:
        src = e["src_id"]
        dst = e["dst_id"]
        kind = e["kind"]
        conf = e.get("confidence", "static_heuristic")
        if dst == target_sym and src != target_sym:
            buckets[(conf, "<-", kind)][src] += 1
        elif src == target_sym and dst != target_sym:
            buckets[(conf, "->", kind)][dst] += 1
    groups = []
    for (conf, direction, kind) in sorted(buckets.keys()):
        counter = buckets[(conf, direction, kind)]
        # Deterministic ordering: file prefix then symbol
        all_items = sorted(counter.items(), key=lambda kv: kv[0])
        total_peers = len(all_items)
        total_sites = sum(counter.values())
        shown = all_items[:max_peers_per_group]
        displayed_peers = len(shown)
        omitted = total_peers - displayed_peers
        displayed_sites = sum(c for _, c in shown)
        groups.append(
            {
                "confidence": conf,
                "direction": direction,
                "kind": kind,
                "total_peers": total_peers,
                "displayed_peers": displayed_peers,
                "omitted": omitted,
                "total_sites": total_sites,
                "displayed_sites": displayed_sites,
                "entries": shown,
            }
        )
    return groups


def _cap_raw_deps_json(
    raw_obj: dict[str, Any], target_sym: str, groups: list[dict[str, Any]]
) -> str:
    """Keep Arm R JSON strictly information-matched to the displayed peer cap so all 3 arms fit num_ctx<=4096."""
    allowed: set[tuple[str, str, str, str]] = set()
    for g in groups:
        for peer, _ in g["entries"]:
            if g["direction"] == "<-":
                allowed.add((peer, target_sym, g["kind"], g["confidence"]))
            else:
                allowed.add((target_sym, peer, g["kind"], g["confidence"]))
    filtered_edges = [
        e
        for e in raw_obj.get("edges", [])
        if (e["src_id"], e["dst_id"], e["kind"], e.get("confidence", "static_heuristic")) in allowed
    ]
    out = {
        "_meta": raw_obj.get("_meta", {}),
        "status": raw_obj.get("status", "ok"),
        "target": target_sym,
        "edges": filtered_edges,
    }
    return json.dumps(out, separators=(",", ":"))


def encode_deps_m2(target_sym: str, groups: list[dict[str, Any]], empty_note: str | None = None) -> str:
    header = "@ok/leyline task=exp18 updated=0 inv=[] quarantined=0 loop=ok(1)"
    lines = [header, f"@ {target_sym}"]
    for g in groups:
        prov = _prov_sigil(g["confidence"])
        direction = g["direction"]
        kind = g["kind"]
        if g["omitted"] > 0:
            counts = (
                f"total={g['total_peers']} displayed={g['displayed_peers']} "
                f"omitted={g['omitted']} sites={g['displayed_sites']}/{g['total_sites']}"
            )
        else:
            counts = f"{g['displayed_peers']} sites={g['displayed_sites']}"
        lines.append(f"  {prov} {direction} {kind} {counts}")

        # Apply Marain v0.2.1 File-Scoped Grouping Rule:
        # contiguous entries sharing single-colon file:member prefix (>=2) emit 4-space file + 6-space leaves
        entries = g["entries"]
        i = 0
        while i < len(entries):
            peer, cnt = entries[i]
            # split at first single ':' not part of '::'
            m_split = re.search(r"(?<!:):(?!:)", peer)
            if m_split:
                f_prefix = peer[: m_split.start()]
                member = peer[m_split.end() :]
                j = i + 1
                run = [(member, cnt)]
                while j < len(entries):
                    p2, c2 = entries[j]
                    m2 = re.search(r"(?<!:):(?!:)", p2)
                    if m2 and p2[: m2.start()] == f_prefix and p2[m2.end() :]:
                        run.append((p2[m2.end() :], c2))
                        j += 1
                    else:
                        break
                if len(run) >= 2:
                    lines.append(f"    {f_prefix}")
                    for mem, c in run:
                        suffix = f" x{c}" if c > 1 else ""
                        lines.append(f"      {mem}{suffix}")
                    i = j
                    continue
            suffix = f" x{cnt}" if cnt > 1 else ""
            lines.append(f"    {peer}{suffix}")
            i += 1
    if empty_note:
        lines.append(empty_note)
    return "\n".join(lines)


def encode_deps_m2_uid(target_sym: str, groups: list[dict[str, Any]], empty_note: str | None = None) -> str:
    lines = [f"TARGET: {target_sym}"]
    for g in groups:
        dir_word = "INCOMING" if g["direction"] == "<-" else "OUTGOING"
        prov_word = _prov_label(g["confidence"])
        extra = f", {g['omitted']} omitted" if g["omitted"] > 0 else ""
        lines.append(
            f"{dir_word} {g['kind']} ({prov_word}, {g['displayed_peers']} shown{extra}):"
        )
        for peer, cnt in g["entries"]:
            suffix = f" ({cnt} sites)" if cnt > 1 else ""
            lines.append(f"  {peer}{suffix}")
    if empty_note:
        lines.append(f"STATUS: NONE ({empty_note})")
    return "\n".join(lines)


def encode_read_m2(raw_obj: dict[str, Any]) -> str:
    header = "@ok/leyline task=exp18 updated=0 inv=[] quarantined=0 loop=ok(1)"
    sym = raw_obj["symbol_id"]
    kind = raw_obj["kind"]
    s_line = raw_obj["start_line"]
    e_line = raw_obj["end_line"]
    sig_h = (raw_obj.get("signature_hash") or "")[:8]
    body_h = (raw_obj.get("body_hash") or "")[:8]
    doc_h = (raw_obj.get("doc_hash") or "")[:8]
    src = raw_obj.get("source") or ""
    if len(src) > 1200:
        src = src[:1200]
    byte_len = len(src.encode("utf-8"))
    return (
        f"{header}\n"
        f"@sym {sym} [{kind} L{s_line}-{e_line}] sig={sig_h} body={body_h} doc={doc_h}\n"
        f"@src {byte_len}\n"
        f"{src}"
    )


def encode_read_m2_uid(raw_obj: dict[str, Any]) -> str:
    sym = raw_obj["symbol_id"]
    kind = raw_obj["kind"]
    s_line = raw_obj["start_line"]
    e_line = raw_obj["end_line"]
    src = raw_obj.get("source") or ""
    if len(src) > 1200:
        src = src[:1200]
    return f"SYMBOL: {sym} [{kind} L{s_line}-{e_line}]\nSOURCE:\n{src}"


# ---------------------------------------------------------------------------
# Dataset builder (dogfooding pinned leyline, scry, summonr)
# ---------------------------------------------------------------------------

def build_dataset_and_dogfood(paths: dict[str, Path]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    leyline = str(paths["leyline_bin"])
    scry = str(paths["scry_bin"])
    summonr = str(paths["summonr_bin"])

    dogfood: dict[str, Any] = {
        "invocations": [],
        "not_found_count": 0,
        "cli_errors": [],
        "leyline_marain_spec_drift": [],
    }

    repos = {
        "marain": (paths["marain_repo"], TMP_DIR / "exp18_marain.db"),
        "scry": (paths["scry_repo"], TMP_DIR / "exp18_scry.db"),
        "summonr": (paths["summonr_repo"], TMP_DIR / "exp18_summonr.db"),
    }

    # Ensure indexes exist
    for rname, (rpath, dbpath) in repos.items():
        if not dbpath.exists():
            rc, out, err, dur = run_cmd(
                [leyline, "index", "--root", str(rpath), "--db", str(dbpath), "--finalize"],
                timeout=60,
            )
            dogfood["invocations"].append(
                {"bin": "leyline", "cmd": f"index {rname}", "rc": rc, "sec": round(dur, 3)}
            )
            if rc != 0:
                dogfood["cli_errors"].append(f"leyline index {rname}: rc={rc} {err.strip()}")

    # Dogfood scry & summonr read-only checks
    rc, out, err, dur = run_cmd([scry, "digest", "repo", str(paths["marain_repo"]), "--commits", "20"])
    dogfood["invocations"].append(
        {"bin": "scry", "cmd": "digest repo marain --commits 20", "rc": rc, "sec": round(dur, 3)}
    )
    if rc != 0:
        dogfood["cli_errors"].append(f"scry digest repo marain: rc={rc} {err.strip()}")

    rc, out, err, dur = run_cmd([summonr, "version"])
    dogfood["invocations"].append(
        {"bin": "summonr", "cmd": "version", "rc": rc, "sec": round(dur, 3), "stdout": out.strip()}
    )

    rc, out, err, dur = run_cmd([summonr, "rituals", "--json"])
    dogfood["invocations"].append(
        {"bin": "summonr", "cmd": "rituals --json", "rc": rc, "sec": round(dur, 3)}
    )

    # Probe leyline --format marain vs Marain v0.2.1 SPEC drift on a live symbol
    rc_m, out_m, _, _ = run_cmd(
        [
            leyline,
            "deps",
            "--root",
            str(paths["marain_repo"]),
            "--db",
            str(repos["marain"][1]),
            "--format",
            "marain",
            "src/codec.rs:encode",
        ]
    )
    if rc_m == 0:
        if "--[CALLS" in out_m or "<--[CALLS" in out_m:
            dogfood["leyline_marain_spec_drift"].append(
                "leyline deps --format marain emits legacy v0.1 arrow syntax (--[KIND conf]-->) instead of Marain v0.2.1 grouped navigation (@ sym, provenance sigils =/~, <-/->, file-scoped blocks, xN)."
            )
    rc_r, out_r, _, _ = run_cmd(
        [
            leyline,
            "read",
            "--root",
            str(paths["marain_repo"]),
            "--db",
            str(repos["marain"][1]),
            "--format",
            "marain",
            "src/codec.rs:encode",
        ]
    )
    if rc_r == 0 and "\n@src\n" in out_r:
        dogfood["leyline_marain_spec_drift"].append(
            "leyline read --format marain emits bare '@src' without the mandatory UTF-8 byte length '@src <uint>' required by marain v0.2.1 SPEC.md."
        )

    tasks: list[dict[str, Any]] = []

    def leyline_json(rname: str, subcmd: list[str]) -> dict[str, Any]:
        rpath, dbpath = repos[rname]
        cmd = [leyline, *subcmd, "--root", str(rpath), "--db", str(dbpath), "--format", "json"]
        rc, out, err, dur = run_cmd(cmd)
        dogfood["invocations"].append(
            {"bin": "leyline", "cmd": f"{subcmd[0]} {rname} {subcmd[-1]}", "rc": rc, "sec": round(dur, 3)}
        )
        if rc != 0:
            dogfood["cli_errors"].append(f"leyline {' '.join(subcmd)}: rc={rc} {err.strip()}")
            return {"status": "error", "stderr": err}
        data = json.loads(out)
        if data.get("status") == "not_found" or (subcmd[0] == "find" and not data.get("matches")):
            dogfood["not_found_count"] += 1
        return data

    # --- TYPE A: Symbol Localization (find) — 6 tasks (2 per repo) ---
    find_specs = [
        ("marain", "encode", "src/codec.rs:encode_edge_group", "Which exact symbol ID (file:symbol) encodes a single EdgeGroup?"),
        ("marain", "decode", "src/atom.rs:decode_quoted_prefix", "Which exact symbol ID (file:symbol) decodes a quoted atom prefix?"),
        ("scry", "digest", "scry-core/src/digest.rs:compact_digest", "Which exact symbol ID (file:symbol) computes a compact digest?"),
        ("scry", "persistence", "scry-core/src/persistence.rs:compute_beta1_persistence", "Which exact symbol ID (file:symbol) computes beta1 persistence?"),
        ("summonr", "parse_file", "crates/summonr-ritual/src/ritual/parse.rs:parse_file", "Which exact symbol ID (file:symbol) parses a ritual file in summonr-ritual?"),
        ("summonr", "sha256_hex", "crates/summonr-proto/src/util.rs:sha256_hex", "Which exact symbol ID (file:symbol) computes sha256_hex in summonr-proto?"),
    ]
    for idx, (rname, query, expected_sym, question) in enumerate(find_specs, 1):
        raw = leyline_json(rname, ["find", query, "--limit", "8"])
        matches = raw.get("matches", [])[:8]
        # Verify expected_sym is present in matches; if not, keep grounded first match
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
                    "arm_r": json.dumps(raw_trimmed, separators=(",", ":")),
                    "arm_m2": encode_find_m2(matches, query),
                    "arm_m2_uid": encode_find_m2_uid(matches, query),
                },
            }
        )

    # --- TYPE B: Grouped Dependency Navigation (deps) — 6 tasks (2 per repo) ---
    deps_specs = [
        ("marain", "src/codec.rs:encode", "<-", "CALLS", "List all INCOMING CALLS callers of `src/codec.rs:encode` as exact full `file:symbol` IDs (do not omit file prefixes or append `xN` counts)."),
        ("marain", "src/codec.rs:decode", "->", "CALLS", "List all OUTGOING CALLS targets called by `src/codec.rs:decode` as exact full `file:symbol` IDs (do not include incoming callers)."),
        ("scry", "scry-core/src/digest.rs:compact_digest", "<-", "CALLS", "List all INCOMING CALLS callers of `scry-core/src/digest.rs:compact_digest` as exact full `file:symbol` IDs."),
        ("scry", "scry-core/src/persistence.rs:compute_beta1_persistence", "->", "CALLS", "List all OUTGOING CALLS targets called by `scry-core/src/persistence.rs:compute_beta1_persistence` as exact full `file:symbol` IDs."),
        ("summonr", "crates/summonr-ritual/src/ritual/parse.rs:parse_file", "->", "CALLS", "List all OUTGOING CALLS targets called by `crates/summonr-ritual/src/ritual/parse.rs:parse_file` as exact full `file:symbol` IDs."),
        ("summonr", "crates/summonr-core/src/requests.rs:decode_raw", "<-", "CALLS", "List all INCOMING CALLS callers of `crates/summonr-core/src/requests.rs:decode_raw` as exact full `file:symbol` IDs."),
    ]
    for idx, (rname, sym, target_dir, target_kind, question) in enumerate(deps_specs, 1):
        raw = leyline_json(rname, ["deps", sym])
        groups = _group_edges(sym, raw.get("edges", []), max_peers_per_group=6)
        expected: list[str] = []
        opposite: list[str] = []
        scoped_files: set[str] = set()
        multi_peers: set[str] = set()
        for g in groups:
            if g["kind"] == target_kind and g["direction"] == target_dir:
                for p, cnt in g["entries"]:
                    expected.append(p)
                    if cnt > 1:
                        multi_peers.add(p)
                    m_split = re.search(r"(?<!:):(?!:)", p)
                    if m_split:
                        scoped_files.add(p[: m_split.start()])
            elif g["kind"] == target_kind and g["direction"] != target_dir:
                for p, _ in g["entries"]:
                    opposite.append(p)
        tasks.append(
            {
                "id": f"deps_{idx:02d}_{rname}",
                "category": "deps",
                "repo": rname,
                "question": question,
                "expected_status": "ok",
                "expected_answers": sorted(set(expected)),
                "opposite_dir_answers": sorted(set(opposite)),
                "multi_peers": sorted(multi_peers),
                "target_dir": target_dir,
                "match_mode": "set_overlap",
                "arms": {
                    "arm_r": _cap_raw_deps_json(raw, sym, groups),
                    "arm_m2": encode_deps_m2(sym, groups),
                    "arm_m2_uid": encode_deps_m2_uid(sym, groups),
                },
            }
        )

    # --- TYPE C: Source & Span Reading (read) — 6 tasks (2 per repo) ---
    read_specs = [
        ("marain", "src/codec.rs:encode"),
        ("marain", "src/model.rs:Header::new"),
        ("scry", "scry-core/src/diagnostics.rs:Circuit::new"),
        ("scry", "scry-core/src/space.rs:project_target"),
        ("summonr", "crates/summonr-proto/src/util.rs:sha256_hex"),
        ("summonr", "crates/summonr-core/src/rpc.rs:RpcErr::not_found"),
    ]
    for idx, (rname, sym) in enumerate(read_specs, 1):
        raw = leyline_json(rname, ["read", sym])
        s_line = raw.get("start_line")
        e_line = raw.get("end_line")
        span_str = f"L{s_line}-{e_line}"
        question = (
            f"From the tool response, return the exact symbol ID (`file:symbol`) and exact line span (`L<start>-<end>`) "
            f"as two strings in `answers`: `[\"<file:symbol>\", \"L<start>-<end>\"]`."
        )
        # Keep raw JSON source length identical to M2/M2-UID truncation
        raw_copy = dict(raw)
        if len(raw_copy.get("source") or "") > 1200:
            raw_copy["source"] = raw_copy["source"][:1200]
        tasks.append(
            {
                "id": f"read_{idx:02d}_{rname}",
                "category": "read",
                "repo": rname,
                "question": question,
                "expected_status": "ok",
                "expected_answers": [raw["symbol_id"], span_str],
                "match_mode": "exact_pair",
                "arms": {
                    "arm_r": json.dumps(raw_copy, separators=(",", ":")),
                    "arm_m2": encode_read_m2(raw_copy),
                    "arm_m2_uid": encode_read_m2_uid(raw_copy),
                },
            }
        )

    # --- TYPE D: Epistemic Absence & Quarantine (6 tasks, 2 per repo) ---
    # 4 genuine @not_found queries via live leyline find + 2 grounded @none empty-direction deps frames
    not_found_specs = [
        ("marain", "nonexistent_v3_wire_decoder_xyz"),
        ("scry", "quantum_homology_oracle_xyz"),
        ("summonr", "phantom_ritual_bypass_xyz"),
        ("marain", "deprecated_xml_codec_xyz"),
    ]
    for idx, (rname, q) in enumerate(not_found_specs, 1):
        raw = leyline_json(rname, ["find", q, "--limit", "5"])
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
                    "arm_r": json.dumps(raw_trimmed, separators=(",", ":")),
                    "arm_m2": encode_find_m2([], q),
                    "arm_m2_uid": encode_find_m2_uid([], q),
                },
            }
        )

    none_specs = [
        ("scry", "scry-core/src/diagnostics.rs:Circuit::new", "OUTGOING", "TESTS"),
        ("summonr", "crates/summonr-proto/src/util.rs:sha256_hex", "OUTGOING", "TESTS"),
    ]
    for idx, (rname, sym, dir_label, kind) in enumerate(none_specs, 5):
        raw_none = {
            "_meta": {"task_id": "exp18", "indexed_files_updated": 0, "quarantined_symbols": []},
            "status": "ok",
            "target": sym,
            "edges": [],
            "markers": [{"marker": "none", "scope": "static_exact", "dir": "out", "kind": kind}],
        }
        marker_line = f"@none scope=static_exact dir=out kind={kind}"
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
                    "arm_r": json.dumps(raw_none, separators=(",", ":")),
                    "arm_m2": encode_deps_m2(sym, [], empty_note=marker_line),
                    "arm_m2_uid": encode_deps_m2_uid(sym, [], empty_note=f"no outgoing {kind} edges"),
                },
            }
        )

    return tasks, dogfood


# ---------------------------------------------------------------------------
# Prompting, Ollama client, parsing & per-sigil error taxonomy
# ---------------------------------------------------------------------------

SYSTEM_INSTRUCTION = (
    "You are a precise code-navigation parser. Read ONLY the tool output below and answer the question.\n"
    "Respond with ONLY a single compact JSON object matching this exact schema (no markdown fences, no prose):\n"
    "{\"status\": \"ok\" | \"not_found\" | \"none\", \"answers\": [\"...\"]}\n"
    "Rules:\n"
    "- Never invent or guess symbols not present in the tool output.\n"
    "- For symbol IDs, return exact `file:symbol` strings without trailing counts like `x2` or hashes like `sig=...`.\n"
    "- If the tool output reports `@not_found` or `NOT_FOUND`, return {\"status\":\"not_found\",\"answers\":[]}.\n"
    "- If the tool output reports `@none` or no matching edges, return {\"status\":\"none\",\"answers\":[]}."
)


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
    """Return (parsed_dict, had_format_wrapper_or_error)."""
    s = text.strip()
    # Strip markdown code fences if present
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
    # Fallback: find first {...}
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

    # Detect sigil/noise leakage in predicted answers
    for a in pred_answers:
        if re.search(r"\bx\d+\b", a):
            errors.append("multiplicity_misread")
        if any(tok in a for tok in ("sig=", "body=", "doc=", "inv=", "loop=", "@ok", "@sym", "@src")):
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
            # Check if model truncated file prefix or symbol suffix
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
            precision = len(inter) / len(pred_set) if pred_set else 0.0
            exact_match = pred_set == exp_set
            acc_at_1 = bool(pred_answers) and (pred_answers[0] in exp_set)
            # acc@5: all expected items (up to 5) found OR >=80% recall with no opposite-direction contamination
            acc_at_5 = (recall >= 0.8 and len(pred_set & opp_set) == 0) or exact_match
            if pred_set & opp_set:
                errors.append("direction_inversion")
            # Check scoped_prefix_drop: predicted leaf without `file:` prefix that matches suffix of an expected item
            exp_members = {e.split(":", 1)[-1]: e for e in exp_set if ":" in e}
            for p in pred_set - exp_set:
                p_clean = re.sub(r"\s+x\d+$", "", p).strip()
                if p_clean in exp_members:
                    errors.append("scoped_prefix_drop")
                elif ":" not in p_clean and any(p_clean in e for e in exp_set):
                    errors.append("truncated_or_partial_id")
            if not exact_match and not any(
                e in errors for e in ("direction_inversion", "scoped_prefix_drop", "multiplicity_misread", "hash_or_header_noise", "truncated_or_partial_id")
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


# ---------------------------------------------------------------------------
# Statistics: Wilson 95% CI & Two-Sided Exact McNemar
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
    """Two-sided exact McNemar test on paired boolean outcomes (a vs b)."""
    assert len(a_ok) == len(b_ok)
    n10 = sum(1 for a, b in zip(a_ok, b_ok) if a and not b)  # A passed, B failed
    n01 = sum(1 for a, b in zip(a_ok, b_ok) if (not a) and b)  # A failed, B passed
    n_disc = n10 + n01
    if n_disc == 0:
        p_val = 1.0
    else:
        k = min(n10, n01)
        # two-sided exact binomial p-value with p=0.5
        tail = sum(math.comb(n_disc, i) for i in range(k + 1)) / (2 ** n_disc)
        p_val = min(1.0, 2.0 * tail)
    return {"n": len(a_ok), "n10_a_only": n10, "n01_b_only": n01, "p": round(p_val, 6)}


# ---------------------------------------------------------------------------
# Scrub check (CLEAN verification)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

def aggregate_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {}
    acc1 = wilson_ci(sum(1 for r in rows if r["score"]["acc_at_1"]), n)
    acc5 = wilson_ci(sum(1 for r in rows if r["score"]["acc_at_5"]), n)
    exact = wilson_ci(sum(1 for r in rows if r["score"]["exact_match"]), n)
    parse_err = wilson_ci(sum(1 for r in rows if r["score"]["parse_error"]), n)
    transport_err = sum(1 for r in rows if r["transport_error"] is not None)
    prompt_tokens = [r["prompt_eval_count"] for r in rows if r["prompt_eval_count"] is not None]
    eval_tokens = [r["eval_count"] for r in rows if r["eval_count"] is not None]
    prompt_bytes = [r["payload_bytes"] for r in rows]
    walls = [r["wall_s"] for r in rows]
    surp_means = [r["output_surprisal"]["mean_surprisal"] for r in rows if r["output_surprisal"]["mean_surprisal"] is not None]
    surp_vars = [r["output_surprisal"]["var_surprisal"] for r in rows if r["output_surprisal"]["var_surprisal"] is not None]
    err_counts = collections.Counter()
    for r in rows:
        for tag in r["score"]["error_tags"]:
            err_counts[tag] += 1
    return {
        "n": n,
        "acc_at_1": acc1,
        "acc_at_5": acc5,
        "exact_match": exact,
        "parse_error": parse_err,
        "transport_errors": transport_err,
        "total_prompt_tokens": sum(prompt_tokens),
        "mean_prompt_tokens": round(sum(prompt_tokens) / len(prompt_tokens), 2) if prompt_tokens else None,
        "total_payload_bytes": sum(prompt_bytes),
        "mean_eval_tokens": round(sum(eval_tokens) / len(eval_tokens), 2) if eval_tokens else None,
        "mean_wall_s": round(sum(walls) / len(walls), 3) if walls else None,
        "mean_output_surprisal": round(sum(surp_means) / len(surp_means), 5) if surp_means else None,
        "mean_output_surprisal_var": round(sum(surp_vars) / len(surp_vars), 5) if surp_vars else None,
        "error_taxonomy": dict(sorted(err_counts.items())),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="EXP-18 Marain v0.2.1 Small-Model Ergonomics Profiler (0 CU)")
    ap.add_argument("--mock", action="store_true", help="Run 0-Ollama-call deterministic smoke test")
    ap.add_argument("--models", nargs="+", default=DEFAULT_MODELS, help="Local Ollama models to evaluate")
    ap.add_argument("--timeout", type=int, default=45, help="Per-call Ollama timeout in seconds")
    args = ap.parse_args()

    t_start = time.monotonic()
    paths = resolve_paths()

    pinned_shas = {
        "summonr": git_short_sha(paths["summonr_repo"]),
        "scry": git_short_sha(paths["scry_repo"]),
        "leyline_body_fts": git_short_sha(paths["leyline_bin"].parents[2]),
        "marain": git_short_sha(paths["marain_repo"]),
        "summonr_lab_data": git_short_sha(LAB_ROOT),
    }

    tasks, dogfood = build_dataset_and_dogfood(paths)
    DATASET_PATH.write_text(json.dumps({"n_tasks": len(tasks), "tasks": tasks}, indent=2), encoding="utf-8")
    dataset_sha = hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()

    arms = ["arm_r", "arm_m2", "arm_m2_uid"]
    models = ["mock-model"] if args.mock else args.models

    records: list[dict[str, Any]] = []
    total_calls = len(models) * len(arms) * len(tasks)
    transport_errors = 0
    halted = False
    halt_reason = None

    call_idx = 0
    for model in models:
        for task in tasks:
            for arm in arms:
                call_idx += 1
                payload = task["arms"][arm]
                prompt = build_prompt(payload, task["question"])
                if args.mock:
                    # Deterministic mock response matching expected output to test pipeline end-to-end
                    mock_resp = json.dumps(
                        {"status": task["expected_status"], "answers": task["expected_answers"]}
                    )
                    resp = {
                        "response": mock_resp,
                        "prompt_eval_count": max(1, len(prompt) // 4),
                        "eval_count": max(1, len(mock_resp) // 4),
                        "prompt_eval_duration": 1000000,
                        "eval_duration": 1000000,
                        "_wall_s": 0.001,
                        "_transport_error": None,
                        "logprobs": [{"token": "mock", "logprob": -0.05}],
                    }
                else:
                    resp = call_ollama(model, prompt, timeout=args.timeout)

                if resp.get("_transport_error"):
                    transport_errors += 1
                    score = {
                        "parse_error": True,
                        "acc_at_1": False,
                        "acc_at_5": False,
                        "exact_match": False,
                        "error_tags": ["transport_error"],
                        "predicted_status": None,
                        "predicted_answers": [],
                    }
                else:
                    score = score_response(task, resp.get("response", ""))

                surp = compute_output_surprisal(resp.get("logprobs"))
                records.append(
                    {
                        "model": model,
                        "task_id": task["id"],
                        "category": task["category"],
                        "repo": task["repo"],
                        "arm": arm,
                        "payload_bytes": len(payload.encode("utf-8")),
                        "prompt_eval_count": resp.get("prompt_eval_count"),
                        "eval_count": resp.get("eval_count"),
                        "prompt_eval_duration_ns": resp.get("prompt_eval_duration"),
                        "eval_duration_ns": resp.get("eval_duration"),
                        "wall_s": resp.get("_wall_s"),
                        "transport_error": resp.get("_transport_error"),
                        "output_surprisal": surp,
                        "score": score,
                        "raw_response": (resp.get("response") or "")[:500],
                    }
                )

                if not args.mock and call_idx % 18 == 0:
                    print(
                        f"[{call_idx}/{total_calls}] model={model} task={task['id']} "
                        f"elapsed={time.monotonic()-t_start:.1f}s transport_errs={transport_errors}",
                        flush=True,
                    )

                if not args.mock and call_idx >= 15 and (transport_errors / call_idx) > 0.20:
                    halted = True
                    halt_reason = f"Transport error rate exceeded 20% ({transport_errors}/{call_idx})"
                    break
            if halted:
                break
        if halted:
            break

    # Aggregate results
    pooled_by_arm = {a: aggregate_arm([r for r in records if r["arm"] == a]) for a in arms}
    per_model: dict[str, Any] = {}
    for m in models:
        m_rows = [r for r in records if r["model"] == m]
        by_arm = {a: aggregate_arm([r for r in m_rows if r["arm"] == a]) for a in arms}
        # Paired McNemar on acc_at_5 and exact_match
        def pair_vec(arm_name: str, metric: str) -> list[bool]:
            lookup = {r["task_id"]: r["score"][metric] for r in m_rows if r["arm"] == arm_name}
            return [bool(lookup.get(t["id"], False)) for t in tasks]

        mcnemar = {
            "arm_r_vs_arm_m2_acc5": exact_mcnemar(pair_vec("arm_r", "acc_at_5"), pair_vec("arm_m2", "acc_at_5")),
            "arm_r_vs_arm_m2_exact": exact_mcnemar(pair_vec("arm_r", "exact_match"), pair_vec("arm_m2", "exact_match")),
            "arm_m2_vs_arm_m2_uid_acc5": exact_mcnemar(pair_vec("arm_m2", "acc_at_5"), pair_vec("arm_m2_uid", "acc_at_5")),
            "arm_m2_vs_arm_m2_uid_exact": exact_mcnemar(pair_vec("arm_m2", "exact_match"), pair_vec("arm_m2_uid", "exact_match")),
            "arm_r_vs_arm_m2_uid_acc5": exact_mcnemar(pair_vec("arm_r", "acc_at_5"), pair_vec("arm_m2_uid", "acc_at_5")),
            "arm_r_vs_arm_m2_uid_exact": exact_mcnemar(pair_vec("arm_r", "exact_match"), pair_vec("arm_m2_uid", "exact_match")),
        }
        r_tok = by_arm["arm_r"].get("total_prompt_tokens") or 1
        m2_tok = by_arm["arm_m2"].get("total_prompt_tokens") or 1
        uid_tok = by_arm["arm_m2_uid"].get("total_prompt_tokens") or 1
        per_model[m] = {
            "by_arm": by_arm,
            "compression": {
                "m2_vs_r_token_ratio": round(r_tok / m2_tok, 3),
                "m2_vs_r_token_savings_pct": round(100.0 * (1.0 - m2_tok / r_tok), 2),
                "m2_uid_vs_r_token_ratio": round(r_tok / uid_tok, 3),
                "m2_uid_vs_r_token_savings_pct": round(100.0 * (1.0 - uid_tok / r_tok), 2),
            },
            "mcnemar": mcnemar,
        }

    # Pooled McNemar across all (model, task) pairs
    def pooled_vec(arm_name: str, metric: str) -> list[bool]:
        lookup = {(r["model"], r["task_id"]): r["score"][metric] for r in records if r["arm"] == arm_name}
        return [bool(lookup.get((m, t["id"]), False)) for m in models for t in tasks]

    pooled_mcnemar = {
        "arm_r_vs_arm_m2_acc5": exact_mcnemar(pooled_vec("arm_r", "acc_at_5"), pooled_vec("arm_m2", "acc_at_5")),
        "arm_r_vs_arm_m2_exact": exact_mcnemar(pooled_vec("arm_r", "exact_match"), pooled_vec("arm_m2", "exact_match")),
        "arm_m2_vs_arm_m2_uid_acc5": exact_mcnemar(pooled_vec("arm_m2", "acc_at_5"), pooled_vec("arm_m2_uid", "acc_at_5")),
        "arm_m2_vs_arm_m2_uid_exact": exact_mcnemar(pooled_vec("arm_m2", "exact_match"), pooled_vec("arm_m2_uid", "exact_match")),
        "arm_r_vs_arm_m2_uid_acc5": exact_mcnemar(pooled_vec("arm_r", "acc_at_5"), pooled_vec("arm_m2_uid", "acc_at_5")),
        "arm_r_vs_arm_m2_uid_exact": exact_mcnemar(pooled_vec("arm_r", "exact_match"), pooled_vec("arm_m2_uid", "exact_match")),
    }

    # Per-category breakdown by arm
    per_category: dict[str, Any] = {}
    for cat in ("find", "deps", "read", "epistemic_absence"):
        per_category[cat] = {
            a: aggregate_arm([r for r in records if r["category"] == cat and r["arm"] == a])
            for a in arms
        }

    r_tot = pooled_by_arm["arm_r"].get("total_prompt_tokens") or 1
    m2_tot = pooled_by_arm["arm_m2"].get("total_prompt_tokens") or 1
    uid_tot = pooled_by_arm["arm_m2_uid"].get("total_prompt_tokens") or 1

    r_bytes = pooled_by_arm["arm_r"].get("total_payload_bytes") or 1
    m2_bytes = pooled_by_arm["arm_m2"].get("total_payload_bytes") or 1
    uid_bytes = pooled_by_arm["arm_m2_uid"].get("total_payload_bytes") or 1

    result = {
        "summary": {
            "experiment": "exp18_marain_ergonomics",
            "mode": "mock" if args.mock else "live_0cu_ollama",
            "status": "HALTED" if halted else "COMPLETE",
            "halt_reason": halt_reason,
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "models": models,
            "n_tasks": len(tasks),
            "total_calls": len(records),
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "dataset_sha256": dataset_sha,
            "pinned_shas": pinned_shas,
            "surprisal_telemetry": {
                "prompt_surprisal_status": "unsupported_by_ollama_api",
                "output_surprisal_status": "supported_output_tokens_only",
            },
            "pooled_compression": {
                "m2_vs_r_token_ratio": round(r_tot / m2_tot, 3),
                "m2_vs_r_token_savings_pct": round(100.0 * (1.0 - m2_tot / r_tot), 2),
                "m2_vs_r_byte_ratio": round(r_bytes / m2_bytes, 3),
                "m2_uid_vs_r_token_ratio": round(r_tot / uid_tot, 3),
                "m2_uid_vs_r_token_savings_pct": round(100.0 * (1.0 - uid_tot / r_tot), 2),
                "m2_uid_vs_r_byte_ratio": round(r_bytes / uid_bytes, 3),
            },
        },
        "pooled_by_arm": pooled_by_arm,
        "pooled_mcnemar": pooled_mcnemar,
        "per_model": per_model,
        "per_category": per_category,
        "dogfood_telemetry": dogfood,
        "records": records,
    }

    out_path = (
        BENCH_ROOT / "results" / "exp18_marain_ergonomics_mock.json"
        if args.mock
        else RESULTS_PATH
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    scrub_status, scrub_hits = verify_scrub_clean(
        [EXP_DIR / "README.md", Path(__file__), DATASET_PATH, out_path]
    )
    result["summary"]["scrub_status"] = scrub_status
    result["summary"]["scrub_hits"] = scrub_hits
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(json.dumps({
        "out_path": str(out_path.relative_to(LAB_ROOT)),
        "status": result["summary"]["status"],
        "scrub_status": scrub_status,
        "scrub_hits": scrub_hits,
        "n_tasks": len(tasks),
        "total_calls": len(records),
        "wall_clock_s": result["summary"]["wall_clock_s"],
        "pooled_compression": result["summary"]["pooled_compression"],
        "pooled_acc5": {a: pooled_by_arm[a]["acc_at_5"] for a in arms},
        "pooled_exact": {a: pooled_by_arm[a]["exact_match"] for a in arms},
        "pooled_mcnemar": pooled_mcnemar,
    }, indent=2))


if __name__ == "__main__":
    main()
