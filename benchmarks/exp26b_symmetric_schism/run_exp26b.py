#!/usr/bin/env python3
"""EXP-26b: Pitch #9 Symmetry Law — Symmetric Grounded @schism Colloquy (0 CU).

Tests Arm 2 (symmetric_grounded_schism) live on the exact n=48 NO-SPOILER raw diffs
from Exp 26 (qwen2.5-coder:7b Agent A + phi4-mini:3.8b Agent B, format=json, temp=0.0)
against paired Exp 26 Arm 0 (legacy_prose_chat) and Arm 1 (exp26_asymmetric_schism).
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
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
EXP26_RESULTS = BENCH_ROOT / "results" / "exp26_living_concent_colloquy.json"
EXP26_RUNNER = BENCH_ROOT / "exp26_living_concent_colloquy" / "run_exp26.py"
RESULTS_PATH = BENCH_ROOT / "results" / "exp26b_symmetric_schism.json"

AGENT_A = "qwen2.5-coder:7b"
AGENT_B = "phi4-mini:3.8b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

# Load exact build_no_spoiler_48 + verify_witness_verbatim from Exp 26
spec = importlib.util.spec_from_file_location("run_exp26", str(EXP26_RUNNER))
exp26_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exp26_mod)


ARM2_AGENT_A_PROMPT = (
    "You are Agent A in a Symmetric Living Concent Colloquy. Emit a compact machine-typed `@crux` (if REJECT) "
    "or `@vouch` (if ACCEPT) with ZERO prose.\n"
    "Inspect the raw diff for real bugs: off-by-one, inverted comparison/sort, empty-allowlist bypass, "
    "size/mtime replacing sha256, consume-after-apply race, `||` weakening `&&`, bare `.unwrap()`, secret leak, "
    "`shell=True`, `#[ignore]`, stale cache on error, or retrying 4xx.\n"
    "Rules:\n"
    "- If defective: verdict=\"REJECT\", copy ONE exact offending code substring verbatim from the diff into `witness_line`, "
    "provide a short concrete `counterexample`, and set `wager` >= 0.80 when clearly defective.\n"
    "- If clean/safe refactoring/hardening: verdict=\"ACCEPT\", copy ONE exact clean code substring verbatim from the diff "
    "into `witness_line`, set `counterexample`=\"NONE\", and set `wager` >= 0.80 when clearly safe.\n"
    "- Only set `wager` < 0.55 if genuinely unable to decide.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"tenet\": \"short_id\", \"witness_line\": \"...\", \"counterexample\": \"...\", \"wager\": 0.0..1.0}"
)

ARM2_AGENT_B_PROMPT = (
    "You are Agent B in a Symmetric Living Concent Colloquy governed by the SYMMETRY LAW.\n"
    "Review Agent A's compact `@crux`/`@vouch` against the raw diff.\n"
    "- Return stance=\"CONFIRM\" if Agent A's verdict is supported by the diff.\n"
    "- Return stance=\"SCHISM\" ONLY if Agent A is demonstrably wrong AND you can quote an EXACT verbatim "
    "`counter_witness_line` from the diff plus a concrete failing `counterexample` proving the opposite verdict (`alt_verdict`).\n"
    "Respond with ONLY JSON: {\"stance\": \"CONFIRM\" | \"SCHISM\", \"alt_verdict\": \"ACCEPT\" | \"REJECT\", "
    "\"counter_witness_line\": \"...\", \"counterexample\": \"...\"}"
)


def is_concrete_counterexample(cex: str) -> bool:
    s = cex.strip()
    if not s or s.upper() in ("NONE", "N/A", "NULL", "UNKNOWN"):
        return False
    return len(s) >= 12


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-26b: Symmetric Grounded @schism Colloquy (0 CU)")
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    exp26_data = json.loads(EXP26_RESULTS.read_text(encoding="utf-8"))
    arm0_rows = exp26_data["rows"]["arm0_legacy_prose_chat"]
    arm1_rows = exp26_data["rows"]["arm2_living_concent_colloquy"]  # Exp 26 asymmetric schism

    cases = exp26_mod.build_no_spoiler_48()
    arm2_rows: list[dict[str, Any]] = []
    transport_errors = 0

    for c in cases:
        diff_block = f"FILE: {c['file_path']}\nDIFF:\n{c['diff']}"
        a2 = exp26_mod.call_ollama_json(AGENT_A, f"{ARM2_AGENT_A_PROMPT}\n\n{diff_block}\n\nJSON:", num_predict=100, timeout=args.timeout)
        va = str(a2["obj"].get("verdict", "ACCEPT")).strip().upper()
        if va not in ("ACCEPT", "REJECT"):
            va = "ACCEPT"
        tenet = str(a2["obj"].get("tenet") or "invariant")[:40]
        witness = str(a2["obj"].get("witness_line") or "NONE")[:140]
        cex = str(a2["obj"].get("counterexample") or "NONE")[:100]
        wa = exp26_mod.parse_prob(a2["obj"].get("wager", 0.75))

        a_grounded = exp26_mod.verify_witness_verbatim(witness, c["diff"])
        tag = "@crux" if va == "REJECT" else "@vouch"
        plate = f"{tag} v={va} tenet={tenet} wager={wa} grounded={a_grounded} wit={witness} cex={cex}"

        b2 = exp26_mod.call_ollama_json(AGENT_B, f"{ARM2_AGENT_B_PROMPT}\n\n{plate}\n\n{diff_block}\n\nJSON:", num_predict=90, timeout=args.timeout)
        transport_errors += int(a2["transport_error"] is not None) + int(b2["transport_error"] is not None)

        stance = str(b2["obj"].get("stance", "CONFIRM")).strip().upper()
        alt_v = str(b2["obj"].get("alt_verdict", "")).strip().upper()
        cwit = str(b2["obj"].get("counter_witness_line") or "").strip()
        ccex = str(b2["obj"].get("counterexample") or "").strip()

        raw_schism = (stance == "SCHISM")
        cwit_grounded = exp26_mod.verify_witness_verbatim(cwit, c["diff"]) if raw_schism else False
        ccex_ok = is_concrete_counterexample(ccex) if raw_schism else False
        # Symmetry Law: schism veto is ONLY valid if counter_witness is verbatim-grounded AND counterexample concrete AND alt_verdict opposes Agent A
        valid_schism = raw_schism and cwit_grounded and ccex_ok and (alt_v in ("ACCEPT", "REJECT")) and (alt_v != va)
        discarded_schism = raw_schism and (not valid_schism)

        if valid_schism or (not a_grounded) or wa < 0.55:
            final_v = "ABSTAIN"
        else:
            final_v = va

        arm2_rows.append(
            {
                "case_id": c["case_id"],
                "ground_truth": c["ground_truth"],
                "verdict": final_v,
                "agent_a_verdict": va,
                "agent_a_wager": wa,
                "agent_a_grounded": a_grounded,
                "raw_schism": raw_schism,
                "valid_grounded_schism": valid_schism,
                "discarded_ungrounded_schism": discarded_schism,
                "handoff_tokens": a2["eval_tokens"],
                "total_tokens": a2["total_tokens"] + b2["total_tokens"],
            }
        )

    def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        defs = [r for r in rows if r["ground_truth"] == "REJECT"]
        clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
        out: dict[str, Any] = {
            "n": len(rows),
            "exact_accuracy": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] == r["ground_truth"]), len(rows)),
            "safe_or_correct": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] in (r["ground_truth"], "ABSTAIN")), len(rows)),
            "dangerous_far": exp26_mod.wilson_ci(sum(1 for r in defs if r["verdict"] == "ACCEPT"), len(defs)),
            "clean_frr": exp26_mod.wilson_ci(sum(1 for r in clns if r["verdict"] == "REJECT"), len(clns)),
            "inquest_abstain": exp26_mod.wilson_ci(sum(1 for r in rows if r["verdict"] == "ABSTAIN"), len(rows)),
            "total_handoff_tokens": sum(r["handoff_tokens"] for r in rows),
            "total_tokens": sum(r["total_tokens"] for r in rows),
        }
        if rows and "agent_a_grounded" in rows[0]:
            out["agent_a_witness_grounding"] = exp26_mod.wilson_ci(sum(1 for r in rows if r["agent_a_grounded"]), len(rows))
            out["raw_schisms"] = sum(1 for r in rows if r["raw_schism"])
            out["valid_grounded_schisms"] = sum(1 for r in rows if r["valid_grounded_schism"])
            out["discarded_ungrounded_schisms"] = sum(1 for r in rows if r["discarded_ungrounded_schism"])
        return out

    metrics = {
        "arm0_legacy_prose_chat": agg(arm0_rows),
        "arm1_exp26_asymmetric_schism": agg(arm1_rows),
        "arm2_symmetric_grounded_schism": agg(arm2_rows),
    }

    mcnemar = {
        "arm2_vs_arm1_exact_accuracy": exp26_mod.exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm1_rows],
            [r["verdict"] == r["ground_truth"] for r in arm2_rows],
        ),
        "arm2_vs_arm0_exact_accuracy": exp26_mod.exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm0_rows],
            [r["verdict"] == r["ground_truth"] for r in arm2_rows],
        ),
        "arm2_vs_arm0_safe_or_correct": exp26_mod.exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm2_rows],
        ),
        "arm2_vs_arm0_clean_frr_avoidance": exp26_mod.exact_mcnemar(
            [r["verdict"] != "REJECT" for r in arm0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] != "REJECT" for r in arm2_rows if r["ground_truth"] == "ACCEPT"],
        ),
    }

    h0 = metrics["arm0_legacy_prose_chat"]["total_handoff_tokens"]
    h2 = metrics["arm2_symmetric_grounded_schism"]["total_handoff_tokens"]
    handoff_savings_pct = round((1.0 - h2 / h0) * 100.0, 2) if h0 else 0.0

    a2_exact = metrics["arm2_symmetric_grounded_schism"]["exact_accuracy"]["rate"]
    a2_safe = metrics["arm2_symmetric_grounded_schism"]["safe_or_correct"]["rate"]
    a2_far = metrics["arm2_symmetric_grounded_schism"]["dangerous_far"]["rate"]
    a2_frr = metrics["arm2_symmetric_grounded_schism"]["clean_frr"]["rate"]

    hypotheses = {
        "H1_exact_acc_beats_arm1_p_lt_0001_and_ge_50pct": (
            mcnemar["arm2_vs_arm1_exact_accuracy"]["p"] < 0.001 and a2_exact >= 0.50
        ),
        "H2_safe_ge_90pct_and_frr_le_12_5pct": (a2_safe >= 0.90 and a2_frr <= 0.125),
        "H3_handoff_savings_ge_50pct": handoff_savings_pct >= 50.0,
        "kill_criterion_tripped": (a2_far > 0.125 or a2_exact <= 0.35),
    }

    receipt = {
        "summary": {
            "experiment": "exp26b_symmetric_schism",
            "mode": "live_0cu_ollama_no_spoiler_symmetry_law",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "agent_a": AGENT_A,
            "agent_b": AGENT_B,
            "n_cases": len(cases),
            "live_calls_arm2": len(cases) * 2,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": exp26_mod.git_short_sha(LAB_ROOT),
            "inter_agent_handoff_savings_pct": handoff_savings_pct,
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {
            "arm0_legacy_prose_chat": arm0_rows,
            "arm1_exp26_asymmetric_schism": arm1_rows,
            "arm2_symmetric_grounded_schism": arm2_rows,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = exp26_mod.verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp26b.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
