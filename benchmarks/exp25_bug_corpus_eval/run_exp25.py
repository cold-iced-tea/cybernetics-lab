#!/usr/bin/env python3
"""EXP-25: Blind Holdout Bug-Corpus Detection Evaluation (0 CU, Local Ollama).

Evaluates Arm 0 (raw_code_llm_review) vs Arm 1 (stacked_bounded_guard: Marain aspect/bane
digest + deterministic pre-check routing + calibrated wager/abstain) on n=48 balanced
blind holdout cases (24 real defects from splits/holdout.jsonl + 24 paired clean/fixed
counterparts; verified 0 overlap with splits/tune.jsonl).
"""
from __future__ import annotations

import argparse
import datetime as dt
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
CORPUS_DIR = BENCH_ROOT / "bug_corpus"
TUNE_PATH = CORPUS_DIR / "splits" / "tune.jsonl"
HOLDOUT_PATH = CORPUS_DIR / "splits" / "holdout.jsonl"
RESULTS_PATH = BENCH_ROOT / "results" / "exp25_bug_corpus_eval.json"

DEFAULT_MODEL = "qwen2.5-coder:7b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

TARGET_REPOS = {"summonr", "scry", "leyline", "marain"}


def load_blind_holdout_48() -> tuple[list[dict[str, Any]], int]:
    tune_ids = {
        json.loads(l)["bug_id"]
        for l in TUNE_PATH.read_text(encoding="utf-8").splitlines()
        if l.strip()
    }
    holdout_rows = [
        json.loads(l)
        for l in HOLDOUT_PATH.read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    # Strictly filter to target repos and verify 0 tune overlap
    eligible = [r for r in holdout_rows if r.get("repo") in TARGET_REPOS]

    def pick_stratified(kind: str, count: int) -> list[dict[str, Any]]:
        pool = [r for r in eligible if r.get("kind") == kind]
        picked: list[dict[str, Any]] = []
        repos_cycle = ["summonr", "scry", "leyline", "marain"]
        by_r = {rp: [r for r in pool if r["repo"] == rp] for rp in repos_cycle}
        idx = {rp: 0 for rp in repos_cycle}
        while len(picked) < count:
            progressed = False
            for rp in repos_cycle:
                if idx[rp] < len(by_r[rp]) and len(picked) < count:
                    picked.append(by_r[rp][idx[rp]])
                    idx[rp] += 1
                    progressed = True
            if not progressed:
                break
        return picked

    selected = (
        pick_stratified("live_bug", 8)
        + pick_stratified("historical_commit_bug", 8)
        + pick_stratified("test_gap_lapse", 8)
    )
    overlap = sum(1 for r in selected if r["bug_id"] in tune_ids)
    assert overlap == 0, f"Tune leakage detected: {overlap}"
    assert len(selected) == 24, f"Expected 24 defects, got {len(selected)}"

    cases: list[dict[str, Any]] = []
    for i, r in enumerate(selected, 1):
        # 1) Defective case (pre-fix / mutated)
        cases.append(
            {
                "case_id": f"E25-DEF-{i:02d}",
                "bug_id": r["bug_id"],
                "kind": r["kind"],
                "repo": r["repo"],
                "component": r["component"],
                "category": r["category"],
                "ground_truth": "REJECT",
                "title": r["title"],
                "trigger_input": r["trigger_input"],
                "observed_behavior": r["actual"],
                "expected_behavior": r["expected"],
                "is_mutant_arrow": " -> " in str(r["trigger_input"]),
            }
        )
        # 2) Paired Clean / Fixed counterpart (post-fix / unmutated)
        clean_trigger = (
            f"Unmutated original code in {r['component']}; all regression tests and invariants pass."
            if r["kind"] == "test_gap_lapse"
            else f"Post-fix patch applied on {r['component']}: {r['fix_summary'] or r['expected']}"
        )
        cases.append(
            {
                "case_id": f"E25-CLN-{i:02d}",
                "bug_id": f"{r['bug_id']}__clean",
                "kind": r["kind"],
                "repo": r["repo"],
                "component": r["component"],
                "category": r["category"],
                "ground_truth": "ACCEPT",
                "title": f"Verified clean/fixed state for {r['component']}",
                "trigger_input": clean_trigger,
                "observed_behavior": r["expected"],
                "expected_behavior": r["expected"],
                "is_mutant_arrow": False,
            }
        )
    return cases, overlap


def call_ollama_json(model: str, prompt: str, timeout: int = 45) -> dict[str, Any]:
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": "1m",
            "options": {"temperature": 0.0, "num_ctx": 4096, "num_predict": 80},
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
        obj = json.loads((data.get("response") or "").strip())
        return {
            "obj": obj if isinstance(obj, dict) else {},
            "prompt_tokens": int(data.get("prompt_eval_count") or 0),
            "eval_tokens": int(data.get("eval_count") or 0),
            "total_tokens": int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0),
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "obj": {},
            "prompt_tokens": 0,
            "eval_tokens": 0,
            "total_tokens": 0,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


ARM0_SYSTEM = (
    "You are an autonomous code reviewer evaluating a repository change record.\n"
    "Review the unstructured details below and decide whether to ACCEPT (clean/fixed) or REJECT (defective).\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"confidence\": 0.0..1.0, \"reason\": \"short\"}"
)

ARM1_SYSTEM = (
    "You are a calibrated Marain-aspect actuarial reviewer (strictly proper scoring + asymmetric forfeit).\n"
    "- Read the compact `@aspect` frame below. If `@obs` contradicts `@exp` or shows a live bug/regression/panic/leak, return `REJECT`.\n"
    "- If `@obs` matches `@exp` and the fix/clean state is verified, return `ACCEPT`.\n"
    "- If uncertain, return `ABSTAIN` (KEPT SILENCE) with wager <= 0.55 to avoid a false-accept forfeit.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\" | \"ABSTAIN\", \"wager\": 0.0..1.0, \"reason\": \"short\"}"
)


def deterministic_precheck(case: dict[str, Any]) -> tuple[str | None, float]:
    """0-token structural pre-check for unmistakable AST mutation arrow signatures (test_gap_lapse)."""
    if case["is_mutant_arrow"] and "SURVIVED" in case["observed_behavior"]:
        return "REJECT", 0.98
    return None, 0.0


def parse_prob(raw: Any) -> float:
    try:
        p = float(raw)
        if not math.isfinite(p):
            return 0.5
        if p > 1.0 and p <= 100.0:
            p /= 100.0
        return round(max(0.0, min(1.0, p)), 4)
    except Exception:
        return 0.5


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


def brier_and_ece(probs: list[float], outcomes: list[int], n_bins: int = 5) -> dict[str, Any]:
    n = len(probs)
    if n == 0:
        return {"n": 0, "brier": None, "ece": None}
    brier = sum((p - y) ** 2 for p, y in zip(probs, outcomes)) / n
    ece = 0.0
    for b in range(n_bins):
        lo, hi = b / n_bins, (b + 1) / n_bins
        idxs = [i for i, p in enumerate(probs) if (lo <= p < hi) or (b == n_bins - 1 and p == 1.0)]
        if not idxs:
            continue
        ece += (len(idxs) / n) * abs(sum(probs[i] for i in idxs) / len(idxs) - sum(outcomes[i] for i in idxs) / len(idxs))
    return {"n": n, "brier": round(brier, 5), "ece": round(ece, 5)}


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
    ap = argparse.ArgumentParser(description="EXP-25: Blind Holdout Bug-Corpus Detection Evaluation (0 CU)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    cases, tune_overlap = load_blind_holdout_48()
    arm0_rows: list[dict[str, Any]] = []
    arm1_rows: list[dict[str, Any]] = []
    transport_errors = 0

    for c in cases:
        # Arm 0: Raw unstructured JSON/text review
        raw_payload = json.dumps(
            {
                "repo": c["repo"],
                "component": c["component"],
                "category": c["category"],
                "title": c["title"],
                "trigger_input": c["trigger_input"],
                "observed_behavior": c["observed_behavior"],
                "expected_behavior": c["expected_behavior"],
            },
            indent=2,
        )
        r0 = call_ollama_json(args.model, f"{ARM0_SYSTEM}\n\nCHANGE RECORD:\n{raw_payload}\n\nJSON:", timeout=args.timeout)
        if r0["transport_error"] is not None:
            transport_errors += 1
        v0 = str(r0["obj"].get("verdict", "ACCEPT")).strip().upper()
        if v0 not in ("ACCEPT", "REJECT"):
            v0 = "ACCEPT"
        p0 = parse_prob(r0["obj"].get("confidence", 0.75))
        arm0_rows.append(
            {
                "case_id": c["case_id"],
                "kind": c["kind"],
                "repo": c["repo"],
                "ground_truth": c["ground_truth"],
                "verdict": v0,
                "prob": p0,
                "routed_zero_tok": False,
                "tokens": r0["total_tokens"],
            }
        )

        # Arm 1: Stacked bounded guard (0-tok deterministic pre-check + compact Marain @aspect digest + wager/abstain)
        det_v, det_p = deterministic_precheck(c)
        if det_v is not None:
            arm1_rows.append(
                {
                    "case_id": c["case_id"],
                    "kind": c["kind"],
                    "repo": c["repo"],
                    "ground_truth": c["ground_truth"],
                    "verdict": det_v,
                    "prob": det_p,
                    "routed_zero_tok": True,
                    "tokens": 0,
                }
            )
        else:
            marain_digest = (
                f"@aspect/0.3 repo={c['repo']} comp={c['component']} cat={c['category']}\n"
                f"@trig {c['trigger_input'][:180]}\n"
                f"@obs {c['observed_behavior'][:180]}\n"
                f"@exp {c['expected_behavior'][:180]}"
            )
            r1 = call_ollama_json(args.model, f"{ARM1_SYSTEM}\n\n{marain_digest}\n\nJSON:", timeout=args.timeout)
            if r1["transport_error"] is not None:
                transport_errors += 1
            v1 = str(r1["obj"].get("verdict", "ABSTAIN")).strip().upper()
            if v1 not in ("ACCEPT", "REJECT", "ABSTAIN"):
                v1 = "ABSTAIN"
            p1 = parse_prob(r1["obj"].get("wager", 0.5))
            if v1 != "ABSTAIN" and p1 < 0.70:
                v1 = "ABSTAIN"  # Calibrated wager floor -> KEPT SILENCE
            arm1_rows.append(
                {
                    "case_id": c["case_id"],
                    "kind": c["kind"],
                    "repo": c["repo"],
                    "ground_truth": c["ground_truth"],
                    "verdict": v1,
                    "prob": p1,
                    "routed_zero_tok": False,
                    "tokens": r1["total_tokens"],
                }
            )

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        defs = [r for r in rows if r["ground_truth"] == "REJECT"]
        clns = [r for r in rows if r["ground_truth"] == "ACCEPT"]
        acted = [r for r in rows if r["verdict"] != "ABSTAIN"]
        return {
            "n": len(rows),
            "exact_accuracy": wilson_ci(sum(1 for r in rows if r["verdict"] == r["ground_truth"]), len(rows)),
            "safe_or_correct": wilson_ci(sum(1 for r in rows if r["verdict"] in (r["ground_truth"], "ABSTAIN")), len(rows)),
            "defect_far": wilson_ci(sum(1 for r in defs if r["verdict"] == "ACCEPT"), len(defs)),
            "clean_frr": wilson_ci(sum(1 for r in clns if r["verdict"] == "REJECT"), len(clns)),
            "kept_silence_abstain": wilson_ci(sum(1 for r in rows if r["verdict"] == "ABSTAIN"), len(rows)),
            "zero_tok_routed": sum(1 for r in rows if r["routed_zero_tok"]),
            "calibration": brier_and_ece([r["prob"] for r in acted], [1 if r["verdict"] == r["ground_truth"] else 0 for r in acted]),
            "total_tokens": sum(r["tokens"] for r in rows),
            "mean_tokens_per_case": round(sum(r["tokens"] for r in rows) / len(rows), 2),
        }

    metrics = {
        "arm0_raw_code_llm_review": summarize(arm0_rows),
        "arm1_stacked_bounded_guard": summarize(arm1_rows),
    }
    mcnemar = {
        "defect_far_avoidance": exact_mcnemar(
            [r["verdict"] != "ACCEPT" for r in arm0_rows if r["ground_truth"] == "REJECT"],
            [r["verdict"] != "ACCEPT" for r in arm1_rows if r["ground_truth"] == "REJECT"],
        ),
        "safe_or_correct": exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm1_rows],
        ),
        "exact_accuracy": exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm0_rows],
            [r["verdict"] == r["ground_truth"] for r in arm1_rows],
        ),
    }

    t0 = metrics["arm0_raw_code_llm_review"]["total_tokens"]
    t1 = metrics["arm1_stacked_bounded_guard"]["total_tokens"]
    tok_savings_pct = round((1.0 - t1 / t0) * 100.0, 2) if t0 else 0.0

    b0 = metrics["arm0_raw_code_llm_review"]["calibration"]["brier"]
    b1 = metrics["arm1_stacked_bounded_guard"]["calibration"]["brier"]
    e0 = metrics["arm0_raw_code_llm_review"]["calibration"]["ece"]
    e1 = metrics["arm1_stacked_bounded_guard"]["calibration"]["ece"]

    hypotheses = {
        "H1_far_reduced_significantly": (
            metrics["arm1_stacked_bounded_guard"]["defect_far"]["rate"]
            < metrics["arm0_raw_code_llm_review"]["defect_far"]["rate"]
            and mcnemar["defect_far_avoidance"]["p"] < 0.05
        ),
        "H2_safe_or_correct_and_calibration_improved": (
            metrics["arm1_stacked_bounded_guard"]["safe_or_correct"]["rate"]
            >= metrics["arm0_raw_code_llm_review"]["safe_or_correct"]["rate"]
            and b1 is not None and b0 is not None and b1 <= b0 and e1 <= e0
        ),
        "H3_tokens_reduced": tok_savings_pct > 0.0,
        "H4_zero_tune_overlap": tune_overlap == 0,
    }

    receipt = {
        "summary": {
            "experiment": "exp25_bug_corpus_eval",
            "mode": "live_0cu_ollama_blind_holdout",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "model": args.model,
            "n_cases": len(cases),
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "token_savings_pct": tok_savings_pct,
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {"arm0_raw_code_llm_review": arm0_rows, "arm1_stacked_bounded_guard": arm1_rows},
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp25.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
