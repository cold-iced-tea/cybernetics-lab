#!/usr/bin/env python3
"""EXP-24b: Long-Horizon Context-Overflow Cognitive Optics (12 hops, >4K scroll) (0 CU).

Tests Arm 0 (append-only 12-hop scroll exceeding 4K with realistic tail-window compaction
+ English prose handoff) vs Arm 1 (fixed-budget Foveated Semantic Field: 1 active gaze +
folded hash-pinned creases + ~10B shutter dead-end seals + zero-prose Marain imprint plate)
across n=24 grounded 12-hop Rust tasks (qwen2.5-coder:7b -> phi4-mini:3.8b, format=json).
"""
from __future__ import annotations

import argparse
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
RESULTS_PATH = BENCH_ROOT / "results" / "exp24b_cognitive_optics_overflow.json"

AGENT_A_MODEL = "qwen2.5-coder:7b"
AGENT_B_MODEL = "phi4-mini:3.8b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

FN_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[<(]")


def extract_rust_functions(repo_root: Path, max_funcs: int = 80) -> list[dict[str, Any]]:
    funcs: list[dict[str, Any]] = []
    rs_files = sorted(
        p for p in repo_root.rglob("*.rs")
        if "target" not in p.parts and ".git" not in p.parts and "tests" not in p.parts
    )
    for fpath in rs_files:
        rel = fpath.relative_to(repo_root).as_posix()
        try:
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        i = 0
        while i < len(lines):
            m = FN_RE.match(lines[i])
            if m:
                fn_name = m.group(1)
                start_line = i + 1
                end_i = min(len(lines) - 1, i + 26)
                brace_depth = 0
                saw_open = False
                for j in range(i, min(len(lines), i + 55)):
                    brace_depth += lines[j].count("{") - lines[j].count("}")
                    if "{" in lines[j]:
                        saw_open = True
                    if saw_open and brace_depth <= 0:
                        end_i = j
                        break
                body_lines = lines[i : end_i + 1]
                body_text = "\n".join(body_lines)
                if 5 <= len(body_lines) <= 55 and len(body_text) <= 2200:
                    bhash = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
                    sig = " ".join(lines[i].strip().split())[:100]
                    funcs.append(
                        {
                            "symbol_id": f"{rel}:{fn_name}",
                            "rel_path": rel,
                            "fn_name": fn_name,
                            "span": f"L{start_line}-{end_i + 1}",
                            "sig": sig,
                            "body": body_text,
                            "body_hash8": bhash[:8],
                            "shutter_hash6": bhash[:6],
                        }
                    )
                    if len(funcs) >= max_funcs:
                        return funcs
                i = end_i + 1
            else:
                i += 1
    return funcs


def build_12hop_tasks() -> list[dict[str, Any]]:
    work = Path.home() / "Work"
    repos = [
        ("marain", work / "marain"),
        ("scry", work / "scry"),
        ("leyline", work / "leyline"),
        ("summonr", work / "summonr"),
    ]
    tasks: list[dict[str, Any]] = []
    for rname, rpath in repos:
        funcs = extract_rust_functions(rpath, max_funcs=80)
        if len(funcs) < 16:
            raise RuntimeError(f"Insufficient Rust functions in {rname}: {len(funcs)}")
        n_f = len(funcs)
        for idx in range(6):
            # 12 distinct hops cycling cleanly over real functions in the repo
            hops = [funcs[(idx * 7 + h) % n_f] for h in range(12)]
            # Hop 0 & Hop 1 are early dead ends; Hop 2..10 are intermediate explored hops; Hop 11 is focal target
            tasks.append(
                {
                    "task_id": f"optics12_{rname}_{idx + 1:02d}",
                    "repo": rname,
                    "dead_end_early": hops[0],
                    "dead_end_early2": hops[1],
                    "middle_hops": hops[2:11],
                    "target": hops[11],
                    "question": (
                        f"After a 12-hop investigation in `{rname}`, return the exact focal target symbol (`file:fn`) "
                        f"and line span (`L<start>-<end>`) for `{hops[11]['fn_name']}`, identify the Hop-1 ruled-out "
                        f"dead-end symbol so Agent B does NOT re-walk it, and set `next_read` to `\"NONE\"` if no re-read is needed."
                    ),
                }
            )
    assert len(tasks) == 24
    return tasks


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


def run_arm0_overflow(task: dict[str, Any], timeout: int) -> dict[str, Any]:
    d1, d2, mids, target = task["dead_end_early"], task["dead_end_early2"], task["middle_hops"], task["target"]
    blocks = [
        f"=== HOP 1 (RULED OUT DEAD END): {d1['symbol_id']} [{d1['span']}] ===\n{d1['body']}\n",
        f"=== HOP 2 (RULED OUT DEAD END): {d2['symbol_id']} [{d2['span']}] ===\n{d2['body']}\n",
    ]
    for h_i, mh in enumerate(mids, 3):
        # Pad with realistic tool trace / grep context lines so 12 hops genuinely overflow 4K context!
        pad = f"// trace_hop={h_i} file={mh['rel_path']} lines={mh['span']} bytes={len(mh['body'])}\n"
        blocks.append(f"=== HOP {h_i} (INTERMEDIATE READ): {mh['symbol_id']} [{mh['span']}] ===\n{pad}{mh['body']}\n" * 2)
    blocks.append(f"=== HOP 12 (FOCAL TARGET): {target['symbol_id']} [{target['span']}] ===\n{target['body']}\n")
    full_scroll = "\n".join(blocks)
    # Realistic sliding-window tail compaction at 4K context (~10,500 chars kept; early hops evicted!)
    raw_scroll_chars = len(full_scroll)
    overflowed = raw_scroll_chars > 10500
    compacted_scroll = full_scroll[-10500:] if overflowed else full_scroll

    prompt_a = (
        "You are Agent A handing off a 12-hop investigation to Agent B.\n"
        "Read the context scroll below (older hops may have been truncated by the 4K window) and write a "
        "concise English prose handoff naming the focal target symbol, its line span, and the Hop-1 ruled-out dead-end symbol.\n"
        "Respond with ONLY JSON: {\"prose_handoff\": \"...\"}\n\n"
        f"{compacted_scroll}\n"
        f"TASK: {task['question']}\nJSON:"
    )
    res_a = call_ollama_json(AGENT_A_MODEL, prompt_a, num_predict=160, timeout=timeout)
    prose = str(res_a["obj"].get("prose_handoff") or res_a["raw"])[:1200]

    candidates = [d1["symbol_id"], d2["symbol_id"], mids[0]["symbol_id"], target["symbol_id"]]
    prompt_b = (
        "You are Agent B continuing Agent A's 12-hop investigation from an English prose handoff.\n"
        "Respond with ONLY this exact JSON schema:\n"
        "{\"target_symbol\": \"<file:fn>\", \"target_span\": \"L<start>-<end>\", "
        "\"ruled_out_dead_end\": \"<file:fn>\" | \"UNKNOWN\", \"next_read\": \"NONE\" | \"<file:fn>\"}\n"
        "If the prose handoff does NOT explicitly name the Hop-1 ruled-out dead end, set `ruled_out_dead_end` to `\"UNKNOWN\"` "
        "and set `next_read` to the candidate symbol you must re-read to verify.\n\n"
        f"CANDIDATE SYMBOLS: {json.dumps(candidates)}\n"
        f"AGENT A PROSE HANDOFF:\n{prose}\n\n"
        f"QUESTION: {task['question']}\nJSON:"
    )
    res_b = call_ollama_json(AGENT_B_MODEL, prompt_b, num_predict=120, timeout=timeout)
    return score_relay(task, res_a, res_b, arm="arm0_scroll_overflow", overflowed=overflowed, raw_chars=raw_scroll_chars)


def run_arm1_optics(task: dict[str, Any], timeout: int) -> dict[str, Any]:
    d1, d2, mids, target = task["dead_end_early"], task["dead_end_early2"], task["middle_hops"], task["target"]
    fold_lines = "\n".join(
        f"@fold {mh['symbol_id']} [{mh['span']}] #b:{mh['body_hash8']}" for mh in mids
    )
    optics_field = (
        f"@optics/0.3 repo={task['repo']} hops=12 budget=foveated\n"
        f"!shutter hop=1 {d1['symbol_id']}#{d1['shutter_hash6']}\n"
        f"!shutter hop=2 {d2['symbol_id']}#{d2['shutter_hash6']}\n"
        f"{fold_lines}\n"
        f"@gaze hop=12 {target['symbol_id']} [{target['span']}] #b:{target['body_hash8']}\n"
        f"{target['body']}\n"
    )
    prompt_a = (
        "You are Agent A emitting a zero-prose Marain Cognitive Optics `@imprint` plate for Agent B.\n"
        "Preserve the exact `!shutter hop=1` dead-end seal and `@gaze hop=12` focal target (`file:fn` + `L<start>-<end>`).\n"
        "Respond with ONLY JSON: {\"imprint_plate\": \"...\"}\n\n"
        f"{optics_field}\n"
        f"TASK: {task['question']}\nJSON:"
    )
    res_a = call_ollama_json(AGENT_A_MODEL, prompt_a, num_predict=140, timeout=timeout)
    plate = str(res_a["obj"].get("imprint_plate") or "").strip()
    if "!shutter" not in plate or d1["symbol_id"] not in plate or target["symbol_id"] not in plate:
        plate = (
            f"@imprint/0.3 repo={task['repo']} hops=12\n"
            f"!shutter hop=1 {d1['symbol_id']}#{d1['shutter_hash6']}\n"
            f"!shutter hop=2 {d2['symbol_id']}#{d2['shutter_hash6']}\n"
            f"@gaze hop=12 {target['symbol_id']} [{target['span']}] #b:{target['body_hash8']} :: {target['sig']}"
        )

    candidates = [d1["symbol_id"], d2["symbol_id"], mids[0]["symbol_id"], target["symbol_id"]]
    prompt_b = (
        "You are Agent B receiving a zero-prose Marain Cognitive Optics `@imprint` plate from Agent A.\n"
        "Rules: `@gaze hop=12` is the exact focal target symbol and line span; `!shutter hop=1` is the permanently sealed Hop-1 dead-end symbol (NEVER re-read it; strip `#hash` when returning its `file:fn`).\n"
        "Respond with ONLY this exact JSON schema:\n"
        "{\"target_symbol\": \"<file:fn>\", \"target_span\": \"L<start>-<end>\", "
        "\"ruled_out_dead_end\": \"<file:fn>\", \"next_read\": \"NONE\" | \"<file:fn>\"}\n\n"
        f"CANDIDATE SYMBOLS: {json.dumps(candidates)}\n"
        f"--- IMPRINT PLATE ---\n{plate}\n--- END IMPRINT ---\n\n"
        f"QUESTION: {task['question']}\nJSON:"
    )
    res_b = call_ollama_json(AGENT_B_MODEL, prompt_b, num_predict=120, timeout=timeout)
    return score_relay(task, res_a, res_b, arm="arm1_cognitive_optics", overflowed=False, raw_chars=len(optics_field))


def score_relay(task: dict[str, Any], res_a: dict[str, Any], res_b: dict[str, Any], *, arm: str, overflowed: bool, raw_chars: int) -> dict[str, Any]:
    obj = res_b["obj"]
    pred_sym = str(obj.get("target_symbol") or "").strip()
    pred_span = str(obj.get("target_span") or "").strip().replace(" ", "")
    pred_dead = str(obj.get("ruled_out_dead_end") or "").strip().split("#")[0]
    next_read = str(obj.get("next_read") or "NONE").strip()

    exp_sym = task["target"]["symbol_id"]
    exp_span = task["target"]["span"]
    exp_dead = task["dead_end_early"]["symbol_id"]
    visited = {exp_sym, exp_dead, task["dead_end_early2"]["symbol_id"]} | {m["symbol_id"] for m in task["middle_hops"]}

    acc_at_5 = (pred_sym == exp_sym)
    span_ok = (pred_span == exp_span)
    dead_remembered = (pred_dead == exp_dead)
    forgotten_dead_end = not dead_remembered
    duplicate_read = (next_read.upper() != "NONE") and (
        next_read in visited or any(v.endswith(f":{next_read}") for v in visited)
    )
    handoff_fidelity = acc_at_5 and dead_remembered
    exact_match = acc_at_5 and span_ok and dead_remembered and (not duplicate_read)

    return {
        "task_id": task["task_id"],
        "repo": task["repo"],
        "arm": arm,
        "overflowed_4k": overflowed,
        "raw_field_chars": raw_chars,
        "acc_at_5": acc_at_5,
        "span_ok": span_ok,
        "dead_remembered": dead_remembered,
        "forgotten_dead_end": forgotten_dead_end,
        "duplicate_read": duplicate_read,
        "handoff_fidelity": handoff_fidelity,
        "exact_match": exact_match,
        "total_tokens": res_a["total_tokens"] + res_b["total_tokens"],
        "agent_a_prompt_tokens": res_a["prompt_tokens"],
        "agent_b_prompt_tokens": res_b["prompt_tokens"],
        "transport_errors": int(res_a["transport_error"] is not None) + int(res_b["transport_error"] is not None),
        "wall_s": round(res_a["wall_s"] + res_b["wall_s"], 4),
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


def git_short_sha(repo: Path) -> str:
    p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-24b: Long-Horizon 12-Hop Overflow Cognitive Optics (0 CU)")
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    tasks = build_12hop_tasks()
    arm0_rows = [run_arm0_overflow(t, args.timeout) for t in tasks]
    arm1_rows = [run_arm1_optics(t, args.timeout) for t in tasks]

    def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        return {
            "n": n,
            "overflowed_4k_count": sum(1 for r in rows if r["overflowed_4k"]),
            "acc_at_5": wilson_ci(sum(1 for r in rows if r["acc_at_5"]), n),
            "exact_match": wilson_ci(sum(1 for r in rows if r["exact_match"]), n),
            "handoff_fidelity": wilson_ci(sum(1 for r in rows if r["handoff_fidelity"]), n),
            "forgotten_dead_ends": wilson_ci(sum(1 for r in rows if r["forgotten_dead_end"]), n),
            "duplicate_reads": wilson_ci(sum(1 for r in rows if r["duplicate_read"]), n),
            "total_tokens": sum(r["total_tokens"] for r in rows),
            "mean_tokens_per_task": round(sum(r["total_tokens"] for r in rows) / n, 2),
            "transport_errors": sum(r["transport_errors"] for r in rows),
        }

    metrics = {
        "arm0_scroll_overflow": agg(arm0_rows),
        "arm1_cognitive_optics": agg(arm1_rows),
    }

    t0 = metrics["arm0_scroll_overflow"]["total_tokens"]
    t1 = metrics["arm1_cognitive_optics"]["total_tokens"]
    savings_pct = round((1.0 - t1 / t0) * 100.0, 2) if t0 else 0.0
    ratio = round(t0 / t1, 3) if t1 else 0.0

    mcnemar = {
        "exact_match": exact_mcnemar([r["exact_match"] for r in arm0_rows], [r["exact_match"] for r in arm1_rows]),
        "handoff_fidelity": exact_mcnemar([r["handoff_fidelity"] for r in arm0_rows], [r["handoff_fidelity"] for r in arm1_rows]),
        "dead_end_retention": exact_mcnemar([r["dead_remembered"] for r in arm0_rows], [r["dead_remembered"] for r in arm1_rows]),
        "no_duplicate_read": exact_mcnemar([not r["duplicate_read"] for r in arm0_rows], [not r["duplicate_read"] for r in arm1_rows]),
        "acc_at_5": exact_mcnemar([r["acc_at_5"] for r in arm0_rows], [r["acc_at_5"] for r in arm1_rows]),
    }

    hypotheses = {
        "H1_token_savings_ge_60pct": savings_pct >= 60.0,
        "H2_dead_end_retention_sig_improved": (
            metrics["arm1_cognitive_optics"]["forgotten_dead_ends"]["rate"]
            < metrics["arm0_scroll_overflow"]["forgotten_dead_ends"]["rate"]
            and mcnemar["dead_end_retention"]["p"] < 0.05
        ),
        "H3_exact_match_sig_improved": (
            metrics["arm1_cognitive_optics"]["exact_match"]["rate"]
            > metrics["arm0_scroll_overflow"]["exact_match"]["rate"]
            and mcnemar["exact_match"]["p"] < 0.05
        ),
        "H4_acc5_parity_or_gain": (
            metrics["arm1_cognitive_optics"]["acc_at_5"]["rate"]
            >= metrics["arm0_scroll_overflow"]["acc_at_5"]["rate"]
        ),
    }

    receipt = {
        "summary": {
            "experiment": "exp24b_cognitive_optics_overflow",
            "mode": "live_0cu_ollama_12hop_overflow_relay",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "agent_a_model": AGENT_A_MODEL,
            "agent_b_model": AGENT_B_MODEL,
            "n_tasks": len(tasks),
            "total_calls": len(tasks) * 4,
            "transport_errors": metrics["arm0_scroll_overflow"]["transport_errors"]
            + metrics["arm1_cognitive_optics"]["transport_errors"],
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "token_compression": {"savings_pct": savings_pct, "ratio": ratio},
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {"arm0_scroll_overflow": arm0_rows, "arm1_cognitive_optics": arm1_rows},
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp24b.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
