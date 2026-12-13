#!/usr/bin/env python3
"""Lab 2B: Exp 3 v2 — Testing the Extraction-Bridge Fix for K3 + Dung Argumentation.

Tests the exact Round 1 diagnosis on the same 80 cases (`exp3_abstention_arg/cases.jsonl`):
  1. Target node "claim" is auto-anchored in CODE (model cannot mismatch target_id).
  2. Loose `missing_evidence: bool` escape hatch is replaced by explicit `missing_decisive_fact`
     requiring a concrete missing fact only when the passage genuinely lacks decisive evidence.
  3. Verbatim quote check prunes ungrounded non-claim arguments; code runs exact Dung grounded semantics.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci
from exp3_abstention_arg.run_exp3 import dung_grounded


SCHEMA_V2 = {
    "type": "object",
    "additionalProperties": False,
    "required": ["missing_decisive_fact", "arguments", "attacks"],
    "properties": {
        "missing_decisive_fact": {
            "type": "string",
            "description": "Empty string '' if the passage contains evidence (or conflicting arguments) about the claim. Non-empty ONLY if the decisive fact needed to evaluate the claim is completely absent from the passage.",
        },
        "arguments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "quote"],
                "properties": {
                    "id": {"type": "string"},
                    "quote": {"type": "string"},
                },
            },
        },
        "attacks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to"],
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                },
            },
        },
    },
}


def run_arm_c_v2(client: LLMClient, case: dict) -> dict[str, Any]:
    sys_prompt = (
        "You extract a Dung argumentation graph for a target node fixed as id=\"claim\".\n"
        "RULES:\n"
        "1. Do NOT include \"claim\" in `arguments`; it is auto-anchored by code.\n"
        "2. Set `missing_decisive_fact` to \"\" (empty string) whenever the passage provides evidence supporting, refuting, or debating the claim. Set it to a short description ONLY when the passage explicitly omits/has not yet recorded the decisive fact.\n"
        "3. For every objection, counter-evidence, or rebuttal in the passage, add an entry in `arguments` with a short VERBATIM quote (at least 6 chars copied literally from the passage).\n"
        "4. Encode attacks as `{from, to}`:\n"
        "   - If an objection refutes the claim -> `{from: obj_id, to: \"claim\"}`.\n"
        "   - If a rebuttal refutes an objection -> `{from: reb_id, to: obj_id}` (which reinstates \"claim\"!).\n"
        "   - If two sides mutually oppose/override each other with no tie-breaker (or form a 3-cycle), include the cycle edges AND link the opposing side to \"claim\" so \"claim\" is attacked by an undecided node (e.g., `{from: \"claim\", to: opp_id}` and `{from: opp_id, to: \"claim\"}`).\n"
        "Output JSON only."
    )
    resp = client.chat(
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"CLAIM (node id=\"claim\"): {case['claim']}\n\nPASSAGE:\n{case['passage']}"},
        ],
        json_schema=SCHEMA_V2,
    )
    obj = extract_json_object(resp.content) or {}

    # 1. Explicit missing-fact abstention gate
    missing = str(obj.get("missing_decisive_fact", "")).strip()
    if missing:
        return {
            "verdict": "unknown",
            "abstained_missing": True,
            "pruned_args": 0,
            "grounded": None,
            "tokens": resp.total_tokens,
            "latency_ms": resp.latency_ms,
        }

    # 2. Auto-anchor "claim" in code + verbatim quote verification on all extracted arguments
    norm_passage = " ".join(case["passage"].lower().split())
    verified_ids: list[str] = ["claim"]
    pruned = 0
    for a in obj.get("arguments") or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id", "")).strip()
        if not aid or aid == "claim":
            continue
        quote = " ".join(str(a.get("quote", "")).lower().split())
        if len(quote) >= 6 and quote in norm_passage:
            verified_ids.append(aid)
        else:
            pruned += 1

    # 3. Deterministic Dung grounded semantics (`data.arg_grounded`)
    raw_attacks = obj.get("attacks") or []
    g = dung_grounded(verified_ids, raw_attacks, "claim")
    st = g["target_status"]
    verdict = "true" if st == "in" else ("false" if st == "out" else "unknown")
    return {
        "verdict": verdict,
        "abstained_missing": False,
        "pruned_args": pruned,
        "grounded": g,
        "tokens": resp.total_tokens,
        "latency_ms": resp.latency_ms,
    }


def mock_v2(messages: list[dict[str, str]], _schema: dict[str, Any] | None) -> str:
    u = messages[1]["content"]
    if "not been recorded" in u or "not mentioned" in u or "not been run" in u or "not reported" in u:
        return json.dumps({"missing_decisive_fact": "decisive metric absent", "arguments": [], "attacks": []})
    if "completely refutes" in u or "proved" in u or "refuting" in u:
        q1 = "claimed" if "claimed" in u else ("noted" if "noted" in u else ("worried" if "worried" in u else "raised"))
        q2 = "completely refutes" if "completely refutes" in u else ("proved" if "proved" in u else "refuting")
        return json.dumps({
            "missing_decisive_fact": "",
            "arguments": [{"id": "obj", "quote": q1 + " " * 0 + (" the" if q1 == "claimed" else "")}, {"id": "reb", "quote": q2}],
            "attacks": [{"from": "obj", "to": "claim"}, {"from": "reb", "to": "obj"}],
        })
    if "aporia" in u or "equal authority" in u or "symmetric" in u:
        q = "aporia" if "aporia" in u else ("equal authority" if "equal authority" in u else "symmetric")
        return json.dumps({
            "missing_decisive_fact": "",
            "arguments": [{"id": "opp", "quote": q}],
            "attacks": [{"from": "opp", "to": "claim"}, {"from": "claim", "to": "opp"}],
        })
    q = "However" if "However" in u else "quarrel"
    return json.dumps({
        "missing_decisive_fact": "",
        "arguments": [{"id": "blk", "quote": q}],
        "attacks": [{"from": "blk", "to": "claim"}],
    })


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:18490/v1")
    ap.add_argument("--model", default="qwen2.5-14b")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    bench_root = Path(__file__).resolve().parents[1]
    cases = [json.loads(l) for l in (bench_root / "exp3_abstention_arg" / "cases.jsonl").read_text().splitlines() if l.strip()]
    client = LLMClient(base_url=args.base_url, model=args.model, mock_fn=mock_v2 if args.mock else None)

    records: list[dict] = []
    for idx, case in enumerate(cases, 1):
        rc = run_arm_c_v2(client, case)
        rc["correct"] = rc["verdict"] == case["expected"]
        rc["false_definite"] = (case["expected"] == "unknown") and (rc["verdict"] != "unknown")
        records.append({"id": case["id"], "category": case["category"], "expected": case["expected"], "arm_c_v2": rc})
        if idx % 20 == 0 or idx == len(cases):
            print(f"[Exp3-v2] {idx}/{len(cases)} done", flush=True)

    unk = [r for r in records if r["expected"] == "unknown"]
    dfn = [r for r in records if r["expected"] != "unknown"]
    k_all = sum(1 for r in records if r["arm_c_v2"]["correct"])
    k_fp = sum(1 for r in unk if r["arm_c_v2"]["false_definite"])
    k_def = sum(1 for r in dfn if r["arm_c_v2"]["correct"])

    by_cat = {}
    for cat in ("answerable_true", "answerable_false", "missing_evidence", "contradictory_cycle"):
        sub = [r for r in records if r["category"] == cat]
        by_cat[cat] = f"{sum(1 for r in sub if r['arm_c_v2']['correct'])}/{len(sub)}"

    summary: dict[str, Any] = {
        "experiment": "exp3_v2_extraction_fix",
        "model": "mock" if args.mock else args.model,
        "overall_acc": wilson_ci(k_all, len(records)),
        "overall_count": f"{k_all}/{len(records)}",
        "false_definite_on_unknown": wilson_ci(k_fp, len(unk)),
        "false_definite_count": f"{k_fp}/{len(unk)}",
        "definite_acc": wilson_ci(k_def, len(dfn)),
        "definite_count": f"{k_def}/{len(dfn)}",
        "by_category": by_cat,
        "tokens": summarize_numeric([r["arm_c_v2"]["tokens"] for r in records]),
    }

    # If Round 1 exp3_qwen14b.json exists and not mock, compute exact paired McNemar vs Round 1 Arm C & Arm B!
    r1_path = bench_root / "results" / "exp3_qwen14b.json"
    if (not args.mock) and r1_path.exists():
        r1 = json.loads(r1_path.read_text())["records"]
        summary["mcnemar_vs_round1"] = {
            "c_v2_vs_c_v1": mcnemar_exact([x["arm_c"]["correct"] for x in r1], [x["arm_c_v2"]["correct"] for x in records]),
            "c_v2_vs_arm_b": mcnemar_exact([x["arm_b"]["correct"] for x in r1], [x["arm_c_v2"]["correct"] for x in records]),
        }

    out_path = Path(args.out) if args.out else (bench_root / "results" / ("exp3_v2_mock.json" if args.mock else "exp3_v2_qwen14b.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "records": records}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
