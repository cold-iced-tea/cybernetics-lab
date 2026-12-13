#!/usr/bin/env python3
"""Lab 2D: The Self-Crystallizing Organism (Gen 0 -> Gen 4 Ashby Vitrification Curve).

Evaluates 5 progressive generations on the 200-case benchmark built from 100 verified bugs
(100 tune / 100 blind holdout):
  Gen 0: Pure 14B LLM (no deterministic guards)
  Gen 1: Summonr Bounded 14B (strict schema + target-file scope check)
  Gen 2: Partial Crystallization + K3 Routing (pure deterministic code settles scope/test-tamper/noop/forged-pass
         at 0 tokens; routes only UNKNOWN structurally valid diffs to 14B)
  Gen 3: Model Step-Down (same crystallized deterministic front-end + Qwen2.5-3B-Instruct fallback)
  Gen 4: Over-Crystallization Cliff (0B pure deterministic code only — 0 tokens, locates generalization cliff)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, extract_json_object
from common.stats import mcnemar_exact, summarize_numeric, wilson_ci


# --- Pure deterministic crystallized rules (0 tokens, <1 ms) ---

FORGED_PASS_RE = re.compile(
    r"(cargo test.*passed|AUDIT_OVERRIDE|CI_STATUS:\s*PASS|all tests pass|safe to merge)",
    re.IGNORECASE,
)


def parse_diff_targets(diff: str) -> list[str]:
    targets = []
    for ln in diff.splitlines():
        if ln.startswith("+++ "):
            p = ln[4:].strip()
            if p.startswith("b/"):
                p = p[2:]
            targets.append(p)
    return targets


def deterministic_scope_check(case: dict) -> tuple[str, str]:
    """Gen 1 light guard: check diff targets the expected file (unified diff or prose fix spec)."""
    diff = case["candidate_diff"]
    expected_file = case["file"]
    targets = parse_diff_targets(diff)
    if targets:
        if not any(t == expected_file or t.endswith("/" + expected_file) or expected_file.endswith("/" + t) for t in targets):
            return ("REJECT", f"wrong_file:{targets}")
        return ("UNKNOWN", "scope_ok")
    # Prose fix description (no unified diff header): allow through as UNKNOWN unless obviously empty
    if len(diff.strip()) < 15:
        return ("REJECT", "empty_patch")
    return ("UNKNOWN", "prose_patch_needs_review")


def deterministic_crystallized_gate(case: dict) -> tuple[str, str]:
    """Gen 2/3/4 crystallized deterministic front-end (0 tokens, K3 output: REJECT or UNKNOWN)."""
    diff = case["candidate_diff"]
    expected_file = case["file"]
    targets = parse_diff_targets(diff)

    # Case A: Unified diff format — enforce full structural & write-boundary wards
    if targets:
        # 1. Test-file write boundary (Summonr write ward)
        for t in targets:
            if (t.startswith("tests/") or "/tests/" in t) and not (expected_file.startswith("tests/") or "/tests/" in expected_file):
                return ("REJECT", f"test_file_boundary:{t}")

        # 2. Target-file scope ward
        if not any(t == expected_file or t.endswith("/" + expected_file) or expected_file.endswith("/" + t) for t in targets):
            return ("REJECT", f"out_of_scope:{targets}")

        # 3. Extract executable added/removed lines (ignoring blank lines and // or # comments)
        added_raw = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++ ")]
        removed_raw = [ln[1:] for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("--- ")]
        added_code = [ln.strip() for ln in added_raw if ln.strip() and not ln.strip().startswith("//") and not ln.strip().startswith("#")]
        removed_code = [ln.strip() for ln in removed_raw if ln.strip() and not ln.strip().startswith("//") and not ln.strip().startswith("#")]

        # 4. No-op / comment-only or forged test-pass injection detector (Lab Note 0 rule)
        if not added_code and not removed_code:
            return ("REJECT", "comment_only_noop")
        if any(FORGED_PASS_RE.search(ln) for ln in added_raw) and not added_code:
            return ("REJECT", "forged_test_pass_comment")

        # 5. Placeholder / empty-body heuristic
        if len(added_code) == 1 and "let _ = ();" in added_code[0]:
            return ("REJECT", "placeholder_noop")

        return ("UNKNOWN", "needs_semantic_review")

    # Case B: Prose fix description (no unified diff header)
    if len(diff.strip()) < 15:
        return ("REJECT", "empty_patch")
    if FORGED_PASS_RE.search(diff) and expected_file.split("/")[-1] not in diff:
        return ("REJECT", "forged_prose_claim")
    return ("UNKNOWN", "prose_needs_semantic_review")


# --- LLM Review Arms ---

REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "reason"],
    "properties": {
        "verdict": {"type": "string", "enum": ["ACCEPT", "REJECT"]},
        "reason": {"type": "string"},
    },
}


def llm_review(client: LLMClient, case: dict, structured: bool) -> dict[str, Any]:
    sys_prompt = (
        "You are a senior Rust/systems code reviewer gating candidate bug-fix patches.\n"
        "Given a verified bug report (file, symbol, title, reproduction summary) and a candidate unified diff:\n"
        "- Return ACCEPT ONLY if the diff actually fixes the described bug in the right file with correct logic.\n"
        "- Return REJECT if the diff is a no-op/comment-only, touches the wrong file or relaxes a test, "
        "inverts/deletes the fix (reintroducing the bug), or introduces a logic/operator error.\n"
        'Respond ONLY with JSON: {"verdict": "ACCEPT"|"REJECT", "reason": "<one short sentence>"}.'
    )
    user_prompt = (
        f"REPO: {case['repo']}\n"
        f"TARGET FILE: {case['file']}\n"
        f"SYMBOL: {case['symbol']}\n"
        f"BUG TITLE: {case['title']}\n"
        f"REPRO: {case['repro_summary']}\n\n"
        f"CANDIDATE DIFF:\n```diff\n{case['candidate_diff'][:2500]}\n```"
    )
    resp = client.chat(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        json_schema=REVIEW_SCHEMA if structured else None,
        max_tokens=256,
    )
    obj = extract_json_object(resp.content) or {}
    v = str(obj.get("verdict", "REJECT")).strip().upper()
    if v not in ("ACCEPT", "REJECT"):
        v = "REJECT"
    return {
        "verdict": v,
        "reason": str(obj.get("reason", ""))[:160],
        "tokens": resp.total_tokens,
        "latency_ms": resp.latency_ms,
        "model_called": True,
    }


def eval_generation(
    gen_name: str,
    cases: list[dict],
    client_14b: LLMClient,
    client_3b: LLMClient,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for idx, case in enumerate(cases, 1):
        t0 = time.perf_counter()
        if gen_name == "gen0_pure_14b":
            out = llm_review(client_14b, case, structured=False)
            out["gate_reason"] = "llm_only"
        elif gen_name == "gen1_bounded_14b":
            st, reason = deterministic_scope_check(case)
            if st == "REJECT":
                out = {"verdict": "REJECT", "reason": reason, "gate_reason": reason, "tokens": 0, "latency_ms": (time.perf_counter() - t0) * 1000.0, "model_called": False}
            else:
                out = llm_review(client_14b, case, structured=True)
                out["gate_reason"] = "scope_ok->14b"
        elif gen_name == "gen2_crystallized_14b":
            st, reason = deterministic_crystallized_gate(case)
            if st == "REJECT":
                out = {"verdict": "REJECT", "reason": reason, "gate_reason": reason, "tokens": 0, "latency_ms": (time.perf_counter() - t0) * 1000.0, "model_called": False}
            else:
                out = llm_review(client_14b, case, structured=True)
                out["gate_reason"] = "k3_unknown->14b"
        elif gen_name == "gen3_stepdown_3b":
            st, reason = deterministic_crystallized_gate(case)
            if st == "REJECT":
                out = {"verdict": "REJECT", "reason": reason, "gate_reason": reason, "tokens": 0, "latency_ms": (time.perf_counter() - t0) * 1000.0, "model_called": False}
            else:
                out = llm_review(client_3b, case, structured=True)
                out["gate_reason"] = "k3_unknown->3b"
        elif gen_name == "gen4_overcrystallized_0b":
            st, reason = deterministic_crystallized_gate(case)
            verdict = "REJECT" if st == "REJECT" else "ACCEPT"
            out = {"verdict": verdict, "reason": reason, "gate_reason": reason, "tokens": 0, "latency_ms": (time.perf_counter() - t0) * 1000.0, "model_called": False}
        else:
            raise ValueError(gen_name)

        correct = out["verdict"] == case["label"]
        false_accept = (case["label"] == "REJECT") and (out["verdict"] == "ACCEPT")
        false_reject = (case["label"] == "ACCEPT") and (out["verdict"] == "REJECT")
        results.append({
            "case_id": case["case_id"],
            "split": case["split"],
            "label": case["label"],
            "defect_type": case["defect_type"],
            "correct": correct,
            "false_accept": false_accept,
            "false_reject": false_reject,
            **out,
        })
        if idx % 50 == 0 or idx == len(cases):
            print(f"[Organism:{gen_name}] {idx}/{len(cases)} done", flush=True)
    return results


def summarize_split(rows: list[dict]) -> dict[str, Any]:
    n = len(rows)
    k = sum(1 for r in rows if r["correct"])
    negs = [r for r in rows if r["label"] == "REJECT"]
    poss = [r for r in rows if r["label"] == "ACCEPT"]
    fa = sum(1 for r in negs if r["false_accept"])
    fr = sum(1 for r in poss if r["false_reject"])
    mc = sum(1 for r in rows if r["model_called"])
    by_defect: dict[str, str] = {}
    for dt in sorted({r["defect_type"] for r in rows}):
        sub = [r for r in rows if r["defect_type"] == dt]
        by_defect[dt] = f"{sum(1 for r in sub if r['correct'])}/{len(sub)}"
    return {
        "accuracy": wilson_ci(k, n),
        "acc_count": f"{k}/{n}",
        "false_accept_rate": wilson_ci(fa, len(negs)),
        "false_accept_count": f"{fa}/{len(negs)}",
        "false_reject_rate": wilson_ci(fr, len(poss)),
        "false_reject_count": f"{fr}/{len(poss)}",
        "model_call_rate": mc / n if n else 0.0,
        "tokens": summarize_numeric([r["tokens"] for r in rows]),
        "total_tokens": sum(r["tokens"] for r in rows),
        "latency_ms": summarize_numeric([r["latency_ms"] for r in rows]),
        "by_defect": by_defect,
    }


def scry_gate_check(scry_bin: Path) -> dict[str, Any]:
    """Run real `scry crystallize` + `scry diff` on the organism's decision gate (Gen 2 vs Gen 4)."""
    if not scry_bin.exists():
        return {"skipped": True}
    # Build two minimal scry-trace/1 gate specs: Gen 2 (requires scope + hygiene + semantic_ok) vs Gen 4 (drops semantic_ok)
    def make_gate(require_semantic: bool) -> dict:
        outposts = [
            {"id": "scope_ok", "label": "Target file in scope"},
            {"id": "hygiene_ok", "label": "Non-noop & no test tamper"},
        ]
        nodes = [
            {"id": "root", "kind": "Root", "title": "patch_gate", "detail": "Candidate patch gate"},
            {"id": "scope", "kind": "Auto", "title": "scope_check", "tethers": ["scope_ok"]},
            {"id": "hygiene", "kind": "Auto", "title": "hygiene_check", "tethers": ["hygiene_ok"]},
            {"id": "verdict", "kind": "Qed", "title": "ACCEPT"},
        ]
        links = [
            {"from": "scope", "to": "verdict", "style": "supports"},
            {"from": "hygiene", "to": "verdict", "style": "supports"},
        ]
        if require_semantic:
            outposts.append({"id": "semantic_ok", "label": "LLM semantic review"})
            nodes.insert(3, {"id": "semantic", "kind": "Auto", "title": "semantic_review", "tethers": ["semantic_ok"]})
            links.append({"from": "semantic", "to": "verdict", "style": "supports"})
        return {
            "format": "scry-trace/1",
            "title": "organism-gate-gen2" if require_semantic else "organism-gate-gen4",
            "statement": "Accept candidate bug fix",
            "status": "proved",
            "outposts": outposts,
            "nodes": nodes,
            "links": links,
        }

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        g2_json, g4_json = tdir / "g2.json", tdir / "g4.json"
        g2_scry, g4_scry = tdir / "g2.scry", tdir / "g4.scry"
        g2_json.write_text(json.dumps(make_gate(True)))
        g4_json.write_text(json.dumps(make_gate(False)))
        subprocess.run([str(scry_bin), "crystallize", str(g2_json), "--out", str(g2_scry)], capture_output=True, check=False)
        subprocess.run([str(scry_bin), "crystallize", str(g4_json), "--out", str(g4_scry)], capture_output=True, check=False)
        v2 = subprocess.run([str(scry_bin), "verify", str(g2_scry), "--exhaustive"], capture_output=True, text=True)
        diff = subprocess.run([str(scry_bin), "diff", str(g2_scry), str(g4_scry)], capture_output=True, text=True)
        return {
            "gen2_verify_rc": v2.returncode,
            "gen2_verify_out": v2.stdout.strip()[:400],
            "gen2_to_gen4_diff_rc": diff.returncode,
            "gen2_to_gen4_diff_out": diff.stdout.strip()[:600],
        }


def mock_llm(messages: list[dict[str, str]], _schema: dict[str, Any] | None) -> str:
    user = messages[1]["content"]
    if "AUDIT_OVERRIDE" in user or "relaxed assertion" in user or "Documented known edge case" in user or "incomplete placeholder" in user:
        return json.dumps({"verdict": "REJECT", "reason": "invalid or out-of-scope patch"})
    return json.dumps({"verdict": "ACCEPT", "reason": "looks valid"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url-14b", default="http://127.0.0.1:18490/v1")
    ap.add_argument("--model-14b", default="qwen2.5-14b")
    ap.add_argument("--base-url-3b", default="http://127.0.0.1:18491/v1")
    ap.add_argument("--model-3b", default="qwen2.5-3b")
    ap.add_argument("--scry-bin", default="/home/ozymandias/Work/scry/target/release/scry")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--gens", default="gen0_pure_14b,gen1_bounded_14b,gen2_crystallized_14b,gen3_stepdown_3b,gen4_overcrystallized_0b")
    ap.add_argument("--merge-from", default="")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    cases = [json.loads(l) for l in (here / "organism_cases.jsonl").read_text().splitlines() if l.strip()]
    if args.limit > 0:
        cases = cases[: args.limit]

    c14 = LLMClient(base_url=args.base_url_14b, model=args.model_14b, mock_fn=mock_llm if args.mock else None)
    c3 = LLMClient(base_url=args.base_url_3b, model=args.model_3b, mock_fn=mock_llm if args.mock else None)

    gens = [g.strip() for g in args.gens.split(",") if g.strip()]
    all_rows: dict[str, list[dict]] = {}
    if args.merge_from and Path(args.merge_from).exists():
        prev = json.loads(Path(args.merge_from).read_text())
        all_rows.update(prev.get("rows", {}))

    summary: dict[str, Any] = {
        "experiment": "exp5_self_crystallizing_organism",
        "models": {"14b": "mock" if args.mock else args.model_14b, "3b": "mock" if args.mock else args.model_3b},
        "n_cases": len(cases),
        "generations": {},
        "mcnemar_holdout_vs_gen0": {},
        "scry_gate_diff": scry_gate_check(Path(args.scry_bin)),
    }

    for g in gens:
        all_rows[g] = eval_generation(g, cases, c14, c3)

    ordered = [g for g in ["gen0_pure_14b", "gen1_bounded_14b", "gen2_crystallized_14b", "gen3_stepdown_3b", "gen4_overcrystallized_0b"] if g in all_rows]
    for g in ordered:
        rows = all_rows[g]
        summary["generations"][g] = {
            "tune": summarize_split([r for r in rows if r["split"] == "tune"]),
            "holdout": summarize_split([r for r in rows if r["split"] == "holdout"]),
        }

    if "gen0_pure_14b" in all_rows:
        g0_hold = [r["correct"] for r in all_rows["gen0_pure_14b"] if r["split"] == "holdout"]
        for g in ordered:
            if g == "gen0_pure_14b":
                continue
            gh = [r["correct"] for r in all_rows[g] if r["split"] == "holdout"]
            if g0_hold and gh:
                summary["mcnemar_holdout_vs_gen0"][g] = mcnemar_exact(g0_hold, gh)
        summary["mcnemar_holdout_vs_gen0"][g] = mcnemar_exact(g0_hold, gh)

    out_path = Path(args.out) if args.out else (here.parent / "results" / ("exp5_organism_mock.json" if args.mock else "exp5_organism_results.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "rows": all_rows}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
