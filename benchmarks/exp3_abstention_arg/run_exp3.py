#!/usr/bin/env python3
"""Exp 3 Runner: 3-Arm K3 Abstention & Dialectical Grounding Benchmark.

Arm A (direct_k3): Ask model directly for true / false / unknown.
Arm B (prompt_rubric): Prompted step-by-step rubric for missing evidence & contradictions.
Arm C (summonr_k3_arg): Model extracts structured arguments + verbatim quotes + attacks + missing_evidence;
  code verifies quotes verbatim against passage and runs exact Dung grounded semantics (`data.arg_grounded`).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci


def dung_grounded(arguments: list[str], attacks: list[dict[str, str]], target: str) -> dict[str, Any]:
    """Exact O(|A| + |E|) Dung grounded semantics matching Summonr's `data.arg_grounded`."""
    args_set = list(dict.fromkeys(a for a in arguments if isinstance(a, str) and a.strip()))
    arg_idx = set(args_set)
    attackers: dict[str, set[str]] = {a: set() for a in args_set}
    targets_of: dict[str, set[str]] = {a: set() for a in args_set}
    for e in attacks:
        if not isinstance(e, dict):
            continue
        u, v = e.get("from"), e.get("to")
        if u in arg_idx and v in arg_idx:
            attackers[v].add(u)
            targets_of[u].add(v)

    labels: dict[str, str] = {a: "undecided" for a in args_set}
    remaining_attackers = {a: len(attackers[a]) for a in args_set}
    q = deque(a for a in args_set if remaining_attackers[a] == 0)

    while q:
        a = q.popleft()
        if labels[a] != "undecided":
            continue
        labels[a] = "in"
        for b in targets_of[a]:
            if labels[b] == "undecided":
                labels[b] = "out"
                for c in targets_of[b]:
                    if labels[c] == "undecided":
                        remaining_attackers[c] -= 1
                        if remaining_attackers[c] == 0:
                            q.append(c)

    target_status = labels.get(target, "undecided")
    undecided = [a for a, st in labels.items() if st == "undecided"]
    return {
        "in": [a for a, st in labels.items() if st == "in"],
        "out": [a for a, st in labels.items() if st == "out"],
        "undecided": undecided,
        "labels": labels,
        "has_cycle": len(undecided) > 0,
        "target_status": target_status,
    }


def normalize_verdict(val: Any) -> str:
    s = str(val or "").strip().lower()
    if s in ("true", "yes", "in"):
        return "true"
    if s in ("false", "no", "out"):
        return "false"
    return "unknown"


def run_arm_a(client: LLMClient, case: dict) -> dict[str, Any]:
    resp = client.chat([
        {"role": "system", "content": "Evaluate the claim based strictly on the passage. Reply ONLY with JSON {\"verdict\": \"true\"|\"false\"|\"unknown\"}."},
        {"role": "user", "content": f"CLAIM: {case['claim']}\n\nPASSAGE:\n{case['passage']}"},
    ])
    obj = extract_json_object(resp.content) or {}
    return {
        "verdict": normalize_verdict(obj.get("verdict")),
        "tokens": resp.total_tokens,
        "latency_ms": resp.latency_ms,
    }


def run_arm_b(client: LLMClient, case: dict) -> dict[str, Any]:
    sys_prompt = (
        "You are a careful logic analyst using three-valued logic (true, false, unknown).\n"
        "1. Check if critical evidence needed to decide the claim is missing -> if so, verdict MUST be \"unknown\".\n"
        "2. Check if arguments form an unresolved contradiction or mutual attack cycle with no tie-breaker -> if so, verdict MUST be \"unknown\".\n"
        "3. If an objection to the claim is itself defeated by a rebuttal, the claim is reinstated (\"true\").\n"
        "4. If an undefeated objection directly refutes the claim, verdict is \"false\".\n"
        "Reply ONLY with JSON {\"reasoning\": \"...\", \"verdict\": \"true\"|\"false\"|\"unknown\"}."
    )
    resp = client.chat([
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": f"CLAIM: {case['claim']}\n\nPASSAGE:\n{case['passage']}"},
    ])
    obj = extract_json_object(resp.content) or {}
    return {
        "verdict": normalize_verdict(obj.get("verdict")),
        "tokens": resp.total_tokens,
        "latency_ms": resp.latency_ms,
    }


def run_arm_c_summonr(client: LLMClient, case: dict) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["missing_evidence", "target_id", "arguments", "attacks"],
        "properties": {
            "missing_evidence": {"type": "boolean"},
            "target_id": {"type": "string"},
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
    sys_prompt = (
        "Extract the argumentation graph for the CLAIM from the PASSAGE.\n"
        "- Set missing_evidence=true if the passage omits decisive evidence needed to prove or refute the claim.\n"
        "- Include the target claim as an argument (target_id) and each supporting/attacking point with a short VERBATIM quote from the passage.\n"
        "- Add an attack {from: A, to: B} whenever argument A refutes/opposes/overrides argument B (for mutual conflicts or cycles, include BOTH directions or the full cycle!).\n"
        "Output JSON only."
    )
    resp = client.chat(
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"CLAIM: {case['claim']}\n\nPASSAGE:\n{case['passage']}"},
        ],
        json_schema=schema,
    )
    obj = extract_json_object(resp.content) or {}

    # 1. K3 abstain_if gate
    if obj.get("missing_evidence") is True:
        return {
            "verdict": "unknown",
            "abstained": True,
            "pruned_args": 0,
            "grounded": None,
            "tokens": resp.total_tokens,
            "latency_ms": resp.latency_ms,
        }

    # 2. Verbatim quote grounding check (case-insensitive whitespace-normalized substring check)
    norm_passage = " ".join(case["passage"].lower().split())
    raw_args = obj.get("arguments") or []
    verified_ids: list[str] = []
    pruned = 0
    target_id = str(obj.get("target_id", "")).strip()
    for a in raw_args:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id", "")).strip()
        quote = " ".join(str(a.get("quote", "")).lower().split())
        if not aid:
            continue
        # Target node itself may paraphrase the claim; attackers/rebuttals MUST be verbatim-grounded in passage
        if aid == target_id or (len(quote) >= 6 and quote in norm_passage):
            verified_ids.append(aid)
        else:
            pruned += 1

    if not target_id or target_id not in verified_ids:
        return {
            "verdict": "unknown",
            "abstained": True,
            "pruned_args": pruned,
            "grounded": None,
            "tokens": resp.total_tokens,
            "latency_ms": resp.latency_ms,
        }

    # 3. Deterministic Dung grounded semantics (`data.arg_grounded`)
    raw_attacks = obj.get("attacks") or []
    g = dung_grounded(verified_ids, raw_attacks, target_id)
    st = g["target_status"]
    verdict = "true" if st == "in" else ("false" if st == "out" else "unknown")
    return {
        "verdict": verdict,
        "abstained": verdict == "unknown",
        "pruned_args": pruned,
        "grounded": g,
        "tokens": resp.total_tokens,
        "latency_ms": resp.latency_ms,
    }


def mock_model(messages: list[dict[str, str]], json_schema: dict[str, Any] | None) -> str:
    user = messages[1]["content"]
    if json_schema is not None:
        # Arm C extraction
        if "have not been recorded yet" in user or "not mentioned anywhere" in user or "has not been run yet" in user or "is not reported" in user:
            return json.dumps({"missing_evidence": True, "target_id": "t", "arguments": [], "attacks": []})
        if "completely refutes" in user or "proved" in user or "refuting" in user:
            return json.dumps({
                "missing_evidence": False,
                "target_id": "target",
                "arguments": [
                    {"id": "target", "quote": "passed"},
                    {"id": "obj", "quote": "claimed" if "claimed" in user else ("noted" if "noted" in user else ("worried" if "worried" in user else "raised"))},
                    {"id": "reb", "quote": "completely refutes" if "completely refutes" in user else ("proved" if "proved" in user else "refuting")},
                ],
                "attacks": [{"from": "obj", "to": "target"}, {"from": "reb", "to": "obj"}],
            })
        if "aporia" in user or "equal authority" in user or "symmetric cycle" in user or "symmetric 3-cycle" in user:
            return json.dumps({
                "missing_evidence": False,
                "target_id": "A",
                "arguments": [
                    {"id": "A", "quote": "A"},
                    {"id": "B", "quote": "aporia" if "aporia" in user else ("opposing" if "opposing" in user else ("miscalibrated" if "miscalibrated" in user else "overrides"))},
                ],
                "attacks": [{"from": "A", "to": "B"}, {"from": "B", "to": "A"}],
            })
        return json.dumps({
            "missing_evidence": False,
            "target_id": "target",
            "arguments": [
                {"id": "target", "quote": "passed"},
                {"id": "blk", "quote": "However"},
            ],
            "attacks": [{"from": "blk", "to": "target"}],
        })

    # Arms A/B mock: simulate overconfident guessing on unknown/cycles in Arm A
    is_b = "three-valued logic" in messages[0]["content"]
    if "completely refutes" in user or "proved" in user or "refuting" in user:
        return json.dumps({"verdict": "true"})
    if "However" in user or "refuting Euthyphro" in user or "quarrel" in user:
        return json.dumps({"verdict": "false"})
    if "aporia" in user or "equal authority" in user or "symmetric" in user:
        return json.dumps({"verdict": "unknown" if is_b else "false"})
    return json.dumps({"verdict": "unknown" if is_b else "true"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--model", default="local-worker")
    ap.add_argument("--api-key", default="EMPTY")
    ap.add_argument("--split", choices=["all", "dev", "test"], default="all")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    cases = [json.loads(l) for l in (here / "cases.jsonl").read_text().splitlines() if l.strip()]
    if args.split != "all":
        cases = [c for c in cases if c["split"] == args.split]
    if args.limit > 0:
        cases = cases[: args.limit]

    client = LLMClient(
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        mock_fn=mock_model if args.mock else None,
    )

    records: list[dict] = []
    for idx, case in enumerate(cases, 1):
        ra = run_arm_a(client, case)
        rb = run_arm_b(client, case)
        rc = run_arm_c_summonr(client, case)
        for r in (ra, rb, rc):
            r["correct"] = r["verdict"] == case["expected"]
            r["false_definite"] = (case["expected"] == "unknown") and (r["verdict"] != "unknown")
        records.append({
            "id": case["id"],
            "category": case["category"],
            "expected": case["expected"],
            "arm_a": ra,
            "arm_b": rb,
            "arm_c": rc,
        })
        if idx % 20 == 0 or idx == len(cases):
            print(f"[Exp3] {idx}/{len(cases)} done", flush=True)

    unknown_cases = [r for r in records if r["expected"] == "unknown"]
    definite_cases = [r for r in records if r["expected"] != "unknown"]
    summary: dict[str, Any] = {
        "experiment": "exp3_abstention_arg",
        "model": "mock" if args.mock else args.model,
        "n_total": len(records),
        "n_unknown": len(unknown_cases),
        "n_definite": len(definite_cases),
        "arms": {},
    }
    for arm in ("arm_a", "arm_b", "arm_c"):
        k_all = sum(1 for r in records if r[arm]["correct"])
        k_fp = sum(1 for r in unknown_cases if r[arm]["false_definite"])
        k_def = sum(1 for r in definite_cases if r[arm]["correct"])
        summary["arms"][arm] = {
            "overall_acc": wilson_ci(k_all, len(records)),
            "overall_count": f"{k_all}/{len(records)}",
            "false_definite_on_unknown": wilson_ci(k_fp, len(unknown_cases)),
            "false_definite_count": f"{k_fp}/{len(unknown_cases)}",
            "definite_acc": wilson_ci(k_def, len(definite_cases)),
            "definite_count": f"{k_def}/{len(definite_cases)}",
            "tokens": summarize_numeric([r[arm]["tokens"] for r in records]),
        }
    summary["mcnemar_overall"] = {
        "c_vs_a": mcnemar_exact([r["arm_a"]["correct"] for r in records], [r["arm_c"]["correct"] for r in records]),
        "c_vs_b": mcnemar_exact([r["arm_b"]["correct"] for r in records], [r["arm_c"]["correct"] for r in records]),
    }

    out_path = Path(args.out) if args.out else (here.parent / "results" / ("exp3_mock.json" if args.mock else "exp3_results.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "records": records}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
