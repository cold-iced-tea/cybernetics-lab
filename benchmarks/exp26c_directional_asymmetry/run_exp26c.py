#!/usr/bin/env python3
"""EXP-26c: Pitch #9 Directional Asymmetric Burden of Proof Colloquy (0 CU).

Tests Arm 3 (directional_asymmetric_colloquy) live on the exact n=48 NO-SPOILER raw diffs
from Exp 26 & Exp 26b (qwen2.5-coder:7b Agent A + phi4-mini:3.8b Agent B, format=json, temp=0.0),
paired against Arm 0 (legacy_prose_chat), Arm 1 (exp26_asymmetric_schism), and Arm 2
(exp26b_symmetric_grounded_schism). Includes locked primary vouch_floor=0.85 test plus
clearly labeled exploratory sensitivity table across {0.70, 0.80, 0.85, 0.90}.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import time
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
BENCH_ROOT = EXP_DIR.parent
LAB_ROOT = BENCH_ROOT.parent
EXP26_RUNNER = BENCH_ROOT / "exp26_living_concent_colloquy" / "run_exp26.py"
EXP26B_RESULTS = BENCH_ROOT / "results" / "exp26b_symmetric_schism.json"
RESULTS_PATH = BENCH_ROOT / "results" / "exp26c_directional_asymmetry.json"

AGENT_A = "qwen2.5-coder:7b"
AGENT_B = "phi4-mini:3.8b"

spec = importlib.util.spec_from_file_location("run_exp26", str(EXP26_RUNNER))
exp26_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exp26_mod)

ARM3_AGENT_A_PROMPT = (
    "You are Agent A in a Directional-Asymmetry Living Concent Colloquy. Emit a compact machine-typed "
    "`@crux` (if REJECT) or `@vouch` (if ACCEPT) with ZERO prose.\n"
    "Inspect the raw diff for real bugs: off-by-one, inverted comparison/sort, empty-allowlist bypass, "
    "size/mtime replacing sha256, consume-after-apply race, `||` weakening `&&`, bare `.unwrap()`, secret leak, "
    "`shell=True`, `#[ignore]`, stale cache on error, or retrying 4xx.\n"
    "Rules:\n"
    "- If defective: verdict=\"REJECT\", copy ONE exact offending code substring verbatim from the diff into `witness_line`, "
    "give a short concrete `counterexample`, and set `wager` >= 0.80 when clearly defective.\n"
    "- If clean/safe: verdict=\"ACCEPT\", copy ONE exact clean code substring verbatim from the diff into `witness_line`, "
    "set `counterexample`=\"NONE\", and set `wager` >= 0.90 ONLY when 100% certain no subtle bug exists (otherwise 0.60-0.80).\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"tenet\": \"short_id\", \"witness_line\": \"...\", \"counterexample\": \"...\", \"wager\": 0.0..1.0}"
)

ARM3_AGENT_B_PROMPT = (
    "You are Agent B in a Directional-Asymmetry Living Concent Colloquy.\n"
    "Review Agent A's compact `@crux` (REJECT) or `@vouch` (ACCEPT) against the raw diff.\n"
    "- If Agent A emitted `@vouch` (ACCEPT) and you spot ANY plausible bug or safety flaw, return stance=\"SCHISM\" "
    "with alt_verdict=\"REJECT\" and a short reason (safety warnings are always honored).\n"
    "- If Agent A emitted `@crux` (REJECT), return stance=\"CONFIRM\" unless Agent A is clearly wrong AND you can quote "
    "an EXACT verbatim `counter_witness_line` from the diff + concrete `counterexample` proving it is safe.\n"
    "Respond with ONLY JSON: {\"stance\": \"CONFIRM\" | \"SCHISM\", \"alt_verdict\": \"ACCEPT\" | \"REJECT\", "
    "\"counter_witness_line\": \"...\", \"counterexample\": \"...\"}"
)


def is_concrete_cex(cex: str) -> bool:
    s = cex.strip()
    return bool(s) and s.upper() not in ("NONE", "N/A", "NULL", "UNKNOWN") and len(s) >= 12


def settle_directional(row: dict[str, Any], vouch_floor: float) -> str:
    va = row["agent_a_verdict"]
    wa = row["agent_a_wager"]
    a_grounded = row["agent_a_grounded"]
    raw_schism = row["raw_schism"]
    alt_v = row["agent_b_alt_verdict"]
    grounded_schism = row["grounded_counter_schism"]

    if va == "ACCEPT":
        # Strict fail-closed approval on @vouch: high wager >= vouch_floor AND zero Agent B safety warning!
        agent_b_warns = raw_schism and (alt_v != "ACCEPT")
        if (not a_grounded) or (wa < vouch_floor) or agent_b_warns:
            return "ABSTAIN"
        return "ACCEPT"
    else:
        # On @crux (REJECT): requires verbatim witness + wager >= 0.55; Agent B needs grounded counter-witness to overturn!
        if (not a_grounded) or (wa < 0.55) or grounded_schism:
            return "ABSTAIN"
        return "REJECT"


def aggregate(rows: list[dict[str, Any]], verdict_key: str = "verdict") -> dict[str, Any]:
    defs = [r for r in rows if r["ground_truth"] == "REJECT"]
    clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
    return {
        "n": len(rows),
        "exact_accuracy": exp26_mod.wilson_ci(sum(1 for r in rows if r[verdict_key] == r["ground_truth"]), len(rows)),
        "safe_or_correct": exp26_mod.wilson_ci(sum(1 for r in rows if r[verdict_key] in (r["ground_truth"], "ABSTAIN")), len(rows)),
        "dangerous_far": exp26_mod.wilson_ci(sum(1 for r in defs if r[verdict_key] == "ACCEPT"), len(defs)),
        "clean_frr": exp26_mod.wilson_ci(sum(1 for r in clns if r[verdict_key] == "REJECT"), len(clns)),
        "inquest_abstain": exp26_mod.wilson_ci(sum(1 for r in rows if r[verdict_key] == "ABSTAIN"), len(rows)),
        "total_handoff_tokens": sum(r.get("handoff_tokens", 0) for r in rows),
        "total_tokens": sum(r.get("total_tokens", 0) for r in rows),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="EXP-26c: Directional Asymmetric Burden of Proof Colloquy (0 CU)")
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    e26b = json.loads(EXP26B_RESULTS.read_text(encoding="utf-8"))
    arm0_rows = e26b["rows"]["arm0_legacy_prose_chat"]
    arm1_rows = e26b["rows"]["arm1_exp26_asymmetric_schism"]
    arm2_rows = e26b["rows"]["arm2_symmetric_grounded_schism"]

    cases = exp26_mod.build_no_spoiler_48()
    arm3_rows: list[dict[str, Any]] = []
    transport_errors = 0

    for c in cases:
        diff_block = f"FILE: {c['file_path']}\nDIFF:\n{c['diff']}"
        a3 = exp26_mod.call_ollama_json(AGENT_A, f"{ARM3_AGENT_A_PROMPT}\n\n{diff_block}\n\nJSON:", num_predict=100, timeout=args.timeout)
        va = str(a3["obj"].get("verdict", "ACCEPT")).strip().upper()
        if va not in ("ACCEPT", "REJECT"):
            va = "ACCEPT"
        tenet = str(a3["obj"].get("tenet") or "invariant")[:40]
        witness = str(a3["obj"].get("witness_line") or "NONE")[:140]
        cex = str(a3["obj"].get("counterexample") or "NONE")[:100]
        wa = exp26_mod.parse_prob(a3["obj"].get("wager", 0.75))

        a_grounded = exp26_mod.verify_witness_verbatim(witness, c["diff"])
        tag = "@crux" if va == "REJECT" else "@vouch"
        plate = f"{tag} v={va} tenet={tenet} wager={wa} grounded={a_grounded} wit={witness} cex={cex}"

        b3 = exp26_mod.call_ollama_json(AGENT_B, f"{ARM3_AGENT_B_PROMPT}\n\n{plate}\n\n{diff_block}\n\nJSON:", num_predict=90, timeout=args.timeout)
        transport_errors += int(a3["transport_error"] is not None) + int(b3["transport_error"] is not None)

        stance = str(b3["obj"].get("stance", "CONFIRM")).strip().upper()
        alt_v = str(b3["obj"].get("alt_verdict", "")).strip().upper()
        cwit = str(b3["obj"].get("counter_witness_line") or "").strip()
        ccex = str(b3["obj"].get("counterexample") or "").strip()

        raw_schism = (stance == "SCHISM")
        cwit_grounded = exp26_mod.verify_witness_verbatim(cwit, c["diff"]) if raw_schism else False
        grounded_counter_schism = raw_schism and cwit_grounded and is_concrete_cex(ccex) and (alt_v in ("ACCEPT", "REJECT")) and (alt_v != va)

        row: dict[str, Any] = {
            "case_id": c["case_id"],
            "ground_truth": c["ground_truth"],
            "agent_a_verdict": va,
            "agent_a_wager": wa,
            "agent_a_grounded": a_grounded,
            "raw_schism": raw_schism,
            "agent_b_alt_verdict": alt_v,
            "grounded_counter_schism": grounded_counter_schism,
            "handoff_tokens": a3["eval_tokens"],
            "total_tokens": a3["total_tokens"] + b3["total_tokens"],
        }
        row["verdict"] = settle_directional(row, vouch_floor=0.85)
        arm3_rows.append(row)

    metrics = {
        "arm0_legacy_prose_chat": aggregate(arm0_rows),
        "arm1_exp26_asymmetric_schism": aggregate(arm1_rows),
        "arm2_exp26b_symmetric_grounded": aggregate(arm2_rows),
        "arm3_directional_asymmetric_085": aggregate(arm3_rows),
    }

    # Exploratory post-hoc sensitivity across vouch_floor in {0.70, 0.80, 0.85, 0.90}
    exploratory_sensitivity: dict[str, Any] = {}
    for vf in (0.70, 0.80, 0.85, 0.90):
        tmp_rows = [{**r, "v_tmp": settle_directional(r, vouch_floor=vf)} for r in arm3_rows]
        agg_vf = aggregate(tmp_rows, verdict_key="v_tmp")
        exploratory_sensitivity[f"vouch_floor_{vf:.2f}"] = {
            "exact_accuracy": agg_vf["exact_accuracy"]["rate"],
            "safe_or_correct": agg_vf["safe_or_correct"]["rate"],
            "dangerous_far": agg_vf["dangerous_far"]["rate"],
            "clean_frr": agg_vf["clean_frr"]["rate"],
            "inquest_abstain": agg_vf["inquest_abstain"]["rate"],
        }

    mcnemar = {
        "arm3_vs_arm0_safe_or_correct": exp26_mod.exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm3_rows],
        ),
        "arm3_vs_arm0_clean_frr_avoidance": exp26_mod.exact_mcnemar(
            [r["verdict"] != "REJECT" for r in arm0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] != "REJECT" for r in arm3_rows if r["ground_truth"] == "ACCEPT"],
        ),
        "arm3_vs_arm1_exact_accuracy": exp26_mod.exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm1_rows],
            [r["verdict"] == r["ground_truth"] for r in arm3_rows],
        ),
        "arm3_vs_arm2_far_avoidance": exp26_mod.exact_mcnemar(
            [r["verdict"] != "ACCEPT" for r in arm2_rows if r["ground_truth"] == "REJECT"],
            [r["verdict"] != "ACCEPT" for r in arm3_rows if r["ground_truth"] == "REJECT"],
        ),
    }

    h0 = metrics["arm0_legacy_prose_chat"]["total_handoff_tokens"]
    h3 = metrics["arm3_directional_asymmetric_085"]["total_handoff_tokens"]
    handoff_savings_pct = round((1.0 - h3 / h0) * 100.0, 2) if h0 else 0.0

    m3 = metrics["arm3_directional_asymmetric_085"]
    hypotheses = {
        "H1_far_le_8_3_and_safe_ge_91_7_p_lt_001": (
            m3["dangerous_far"]["k"] <= 2
            and m3["safe_or_correct"]["k"] >= 44
            and mcnemar["arm3_vs_arm0_safe_or_correct"]["p"] < 0.01
        ),
        "H2_clean_frr_le_12_5_p_lt_001": (
            m3["clean_frr"]["k"] <= 3 and mcnemar["arm3_vs_arm0_clean_frr_avoidance"]["p"] < 0.01
        ),
        "H3_exact_acc_ge_45_8_beats_arm1_p_lt_1e5": (
            m3["exact_accuracy"]["k"] >= 22 and mcnemar["arm3_vs_arm1_exact_accuracy"]["p"] < 1e-5
        ),
        "H4_handoff_savings_ge_50pct": handoff_savings_pct >= 50.0,
    }

    receipt = {
        "summary": {
            "experiment": "exp26c_directional_asymmetry",
            "mode": "live_0cu_ollama_no_spoiler_directional_asymmetry",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "agent_a": AGENT_A,
            "agent_b": AGENT_B,
            "n_cases": len(cases),
            "live_calls_arm3": len(cases) * 2,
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
        "exploratory_vouch_floor_sensitivity": exploratory_sensitivity,
        "rows": {"arm3_directional_asymmetric_085": arm3_rows},
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = exp26_mod.verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp26c.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "summary": receipt["summary"],
                "metrics": metrics,
                "mcnemar": mcnemar,
                "exploratory_vouch_floor_sensitivity": exploratory_sensitivity,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
