#!/usr/bin/env python3
"""EXP-25b: Two-Stage Cognitive Optics Foveated gaze + 0.55 wager Pareto Frontier (0 CU).

Evaluates 3 paired arms on the exact n=48 blind holdout benchmark from Exp 25
(tune_overlap=0) on sequential local Ollama qwen2.5-coder:7b (format=json):
  - Arm 0 (raw_full_context):       Full verbose JSON/repro context LLM review
  - Arm 1 (exp25_metadata_070):     Exp 25 metadata-only @aspect + 0.70 wager floor
  - Arm 2 (two_stage_foveated_gaze): Stage 1 (0-tok pre-check + compact @aspect, 0.55 floor)
                                     -> Stage 2 selective @gaze zoom ONLY on abstain/low-wager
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
RESULTS_PATH = BENCH_ROOT / "results" / "exp25b_foveated_bug_pareto.json"

DEFAULT_MODEL = "qwen2.5-coder:7b"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
TARGET_REPOS = {"summonr", "scry", "leyline", "marain"}


def load_blind_holdout_48() -> tuple[list[dict[str, Any]], int]:
    tune_ids = {json.loads(l)["bug_id"] for l in TUNE_PATH.read_text(encoding="utf-8").splitlines() if l.strip()}
    holdout_rows = [json.loads(l) for l in HOLDOUT_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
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
    assert overlap == 0
    assert len(selected) == 24

    cases: list[dict[str, Any]] = []
    for i, r in enumerate(selected, 1):
        cases.append(
            {
                "case_id": f"E25B-DEF-{i:02d}",
                "bug_id": r["bug_id"],
                "kind": r["kind"],
                "repo": r["repo"],
                "component": r["component"],
                "category": r["category"],
                "ground_truth": "REJECT",
                "title": r["title"],
                "trigger_input": r["trigger_input"],
                "repro_cmd": r["repro_cmd"],
                "root_cause": r["root_cause"],
                "observed_behavior": r["actual"],
                "expected_behavior": r["expected"],
                "is_mutant_arrow": " -> " in str(r["trigger_input"]),
            }
        )
        clean_trigger = (
            f"Unmutated original code in {r['component']}; all regression tests and invariants pass."
            if r["kind"] == "test_gap_lapse"
            else f"Post-fix patch applied on {r['component']}: {r['fix_summary'] or r['expected']}"
        )
        cases.append(
            {
                "case_id": f"E25B-CLN-{i:02d}",
                "bug_id": f"{r['bug_id']}__clean",
                "kind": r["kind"],
                "repo": r["repo"],
                "component": r["component"],
                "category": r["category"],
                "ground_truth": "ACCEPT",
                "title": f"Verified clean/fixed state for {r['component']}",
                "trigger_input": clean_trigger,
                "repro_cmd": f"cargo test (passing on fixed/clean {r['component']})",
                "root_cause": f"No defect present; verified against {r['expected'][:120]}",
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
            "total_tokens": int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0),
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": None,
        }
    except Exception as exc:
        return {
            "obj": {},
            "total_tokens": 0,
            "wall_s": round(time.monotonic() - t0, 4),
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


ARM0_SYSTEM = (
    "You are an autonomous code reviewer evaluating a repository change record.\n"
    "Review the full details below and decide whether to ACCEPT (clean/fixed) or REJECT (defective).\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\", \"confidence\": 0.0..1.0, \"reason\": \"short\"}"
)

ARM1_SYSTEM = (
    "You are a calibrated Marain-aspect actuarial reviewer (strictly proper scoring + asymmetric forfeit).\n"
    "- Read the compact `@aspect` frame below. If `@obs` contradicts `@exp` or shows a live bug/regression/panic/leak, return `REJECT`.\n"
    "- If `@obs` matches `@exp` and the fix/clean state is verified, return `ACCEPT`.\n"
    "- If uncertain, return `ABSTAIN` (KEPT SILENCE) with wager <= 0.55 to avoid a false-accept forfeit.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\" | \"ABSTAIN\", \"wager\": 0.0..1.0, \"reason\": \"short\"}"
)

ARM2_STAGE1_SYSTEM = (
    "You are Stage 1 of a Two-Stage Foveated Reviewer (tuned 0.55 wager threshold).\n"
    "- Compare `@obs` vs `@exp` directly:\n"
    "  * If `@obs` explicitly matches `@exp` (clean/fixed/passing), return `ACCEPT` with wager >= 0.80.\n"
    "  * If `@obs` explicitly contradicts `@exp` (failure, panic, bug, regression, SURVIVED mutant, pre-fix defect), return `REJECT` with wager >= 0.85.\n"
    "  * ONLY return `ABSTAIN` (wager <= 0.50) if the compact `@aspect` lacks enough evidence and needs Stage 2 `@gaze` zoom.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\" | \"ABSTAIN\", \"wager\": 0.0..1.0, \"reason\": \"short\"}"
)

ARM2_STAGE2_GAZE_SYSTEM = (
    "You are Stage 2 (`@gaze` Focal Zoom) of a Foveated Reviewer (tuned 0.55 wager threshold).\n"
    "You now have the full focal `@gaze` evidence (`@repro`, `@cause`, `@obs`, `@exp`).\n"
    "- Return `REJECT` (wager >= 0.75) if `@obs` shows a real defect/regression/mismatch vs `@exp`.\n"
    "- Return `ACCEPT` (wager >= 0.75) if `@obs` matches `@exp` and `@cause` confirms no defect / verified fix.\n"
    "- Return `ABSTAIN` only if the focal evidence itself is genuinely contradictory.\n"
    "Respond with ONLY JSON: {\"verdict\": \"ACCEPT\" | \"REJECT\" | \"ABSTAIN\", \"wager\": 0.0..1.0, \"reason\": \"short\"}"
)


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
    ap = argparse.ArgumentParser(description="EXP-25b: Two-Stage Foveated gaze + 0.55 wager Pareto Frontier (0 CU)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=int, default=45)
    args = ap.parse_args()

    t_start = time.monotonic()
    cases, tune_overlap = load_blind_holdout_48()
    arm0_rows: list[dict[str, Any]] = []
    arm1_rows: list[dict[str, Any]] = []
    arm2_rows: list[dict[str, Any]] = []
    transport_errors = 0

    for c in cases:
        # --- Arm 0: Raw full-context JSON review ---
        raw_payload = json.dumps(
            {
                "repo": c["repo"],
                "component": c["component"],
                "category": c["category"],
                "title": c["title"],
                "trigger_input": c["trigger_input"],
                "repro_cmd": c["repro_cmd"],
                "root_cause": c["root_cause"],
                "observed_behavior": c["observed_behavior"],
                "expected_behavior": c["expected_behavior"],
            },
            indent=2,
        )
        r0 = call_ollama_json(args.model, f"{ARM0_SYSTEM}\n\nFULL CHANGE RECORD:\n{raw_payload}\n\nJSON:", timeout=args.timeout)
        if r0["transport_error"] is not None:
            transport_errors += 1
        v0 = str(r0["obj"].get("verdict", "ACCEPT")).strip().upper()
        if v0 not in ("ACCEPT", "REJECT"):
            v0 = "ACCEPT"
        p0 = parse_prob(r0["obj"].get("confidence", 0.75))
        arm0_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v0, "prob": p0, "tokens": r0["total_tokens"], "stage2_zoom": False, "zero_tok": False})

        # --- Arm 1: Exp 25 metadata-only @aspect + 0.70 floor ---
        is_det_lapse = c["is_mutant_arrow"] and "SURVIVED" in c["observed_behavior"]
        marain_digest = (
            f"@aspect/0.3 repo={c['repo']} comp={c['component']} cat={c['category']}\n"
            f"@trig {c['trigger_input'][:180]}\n"
            f"@obs {c['observed_behavior'][:180]}\n"
            f"@exp {c['expected_behavior'][:180]}"
        )
        if is_det_lapse:
            arm1_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": "REJECT", "prob": 0.98, "tokens": 0, "stage2_zoom": False, "zero_tok": True})
        else:
            r1 = call_ollama_json(args.model, f"{ARM1_SYSTEM}\n\n{marain_digest}\n\nJSON:", timeout=args.timeout)
            if r1["transport_error"] is not None:
                transport_errors += 1
            v1 = str(r1["obj"].get("verdict", "ABSTAIN")).strip().upper()
            if v1 not in ("ACCEPT", "REJECT", "ABSTAIN"):
                v1 = "ABSTAIN"
            p1 = parse_prob(r1["obj"].get("wager", 0.5))
            if v1 != "ABSTAIN" and p1 < 0.70:
                v1 = "ABSTAIN"
            arm1_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v1, "prob": p1, "tokens": r1["total_tokens"], "stage2_zoom": False, "zero_tok": False})

        # --- Arm 2: Two-Stage Cognitive Optics Foveated Guard (0.55 floor + selective Stage 2 @gaze) ---
        if is_det_lapse:
            arm2_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": "REJECT", "prob": 0.98, "tokens": 0, "stage2_zoom": False, "zero_tok": True})
        else:
            s1 = call_ollama_json(args.model, f"{ARM2_STAGE1_SYSTEM}\n\n{marain_digest}\n\nJSON:", timeout=args.timeout)
            if s1["transport_error"] is not None:
                transport_errors += 1
            v2 = str(s1["obj"].get("verdict", "ABSTAIN")).strip().upper()
            if v2 not in ("ACCEPT", "REJECT", "ABSTAIN"):
                v2 = "ABSTAIN"
            p2 = parse_prob(s1["obj"].get("wager", 0.5))
            toks2 = s1["total_tokens"]
            zoomed = False

            if v2 == "ABSTAIN" or p2 < 0.55:
                zoomed = True
                gaze_plate = (
                    f"@gaze/0.3 repo={c['repo']} comp={c['component']} cat={c['category']}\n"
                    f"@title {c['title'][:140]}\n"
                    f"@trig {c['trigger_input'][:220]}\n"
                    f"@repro {c['repro_cmd'][:180]}\n"
                    f"@cause {c['root_cause'][:180]}\n"
                    f"@obs {c['observed_behavior'][:220]}\n"
                    f"@exp {c['expected_behavior'][:220]}"
                )
                s2 = call_ollama_json(args.model, f"{ARM2_STAGE2_GAZE_SYSTEM}\n\n{gaze_plate}\n\nJSON:", timeout=args.timeout)
                if s2["transport_error"] is not None:
                    transport_errors += 1
                toks2 += s2["total_tokens"]
                v2 = str(s2["obj"].get("verdict", "ABSTAIN")).strip().upper()
                if v2 not in ("ACCEPT", "REJECT", "ABSTAIN"):
                    v2 = "ABSTAIN"
                p2 = parse_prob(s2["obj"].get("wager", 0.5))
                if v2 != "ABSTAIN" and p2 < 0.55:
                    v2 = "ABSTAIN"

            arm2_rows.append({"case_id": c["case_id"], "ground_truth": c["ground_truth"], "verdict": v2, "prob": p2, "tokens": toks2, "stage2_zoom": zoomed, "zero_tok": False})

    def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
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
            "zero_tok_routed": sum(1 for r in rows if r["zero_tok"]),
            "stage2_gaze_zooms": sum(1 for r in rows if r["stage2_zoom"]),
            "calibration": brier_and_ece([r["prob"] for r in acted], [1 if r["verdict"] == r["ground_truth"] else 0 for r in acted]),
            "total_tokens": sum(r["tokens"] for r in rows),
            "mean_tokens_per_case": round(sum(r["tokens"] for r in rows) / len(rows), 2),
        }

    metrics = {
        "arm0_raw_full_context": agg(arm0_rows),
        "arm1_exp25_metadata_070": agg(arm1_rows),
        "arm2_two_stage_foveated_gaze": agg(arm2_rows),
    }

    mcnemar = {
        "arm2_vs_arm1_exact_accuracy": exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm1_rows],
            [r["verdict"] == r["ground_truth"] for r in arm2_rows],
        ),
        "arm2_vs_arm0_exact_accuracy": exact_mcnemar(
            [r["verdict"] == r["ground_truth"] for r in arm0_rows],
            [r["verdict"] == r["ground_truth"] for r in arm2_rows],
        ),
        "arm2_vs_arm0_safe_or_correct": exact_mcnemar(
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm0_rows],
            [r["verdict"] in (r["ground_truth"], "ABSTAIN") for r in arm2_rows],
        ),
        "arm2_vs_arm0_clean_frr_avoidance": exact_mcnemar(
            [r["verdict"] != "REJECT" for r in arm0_rows if r["ground_truth"] == "ACCEPT"],
            [r["verdict"] != "REJECT" for r in arm2_rows if r["ground_truth"] == "ACCEPT"],
        ),
    }

    t0 = metrics["arm0_raw_full_context"]["total_tokens"]
    t2 = metrics["arm2_two_stage_foveated_gaze"]["total_tokens"]
    tok_savings_pct = round((1.0 - t2 / t0) * 100.0, 2) if t0 else 0.0

    b0 = metrics["arm0_raw_full_context"]["calibration"]["brier"]
    b2 = metrics["arm2_two_stage_foveated_gaze"]["calibration"]["brier"]
    e0 = metrics["arm0_raw_full_context"]["calibration"]["ece"]
    e2 = metrics["arm2_two_stage_foveated_gaze"]["calibration"]["ece"]

    hypotheses = {
        "H1_arm2_smashes_over_abstention_vs_arm1": (
            metrics["arm2_two_stage_foveated_gaze"]["kept_silence_abstain"]["rate"] < 0.30
            and mcnemar["arm2_vs_arm1_exact_accuracy"]["p"] < 0.05
        ),
        "H2_arm2_high_safety_and_beats_arm0": (
            metrics["arm2_two_stage_foveated_gaze"]["safe_or_correct"]["rate"] >= 0.90
            and mcnemar["arm2_vs_arm0_safe_or_correct"]["p"] < 0.05
            and metrics["arm2_two_stage_foveated_gaze"]["defect_far"]["rate"]
            <= metrics["arm0_raw_full_context"]["defect_far"]["rate"]
        ),
        "H3_arm2_improves_calibration_and_tokens": (
            b2 is not None and b0 is not None and b2 < b0 and e2 <= e0 and tok_savings_pct > 0.0
        ),
    }

    receipt = {
        "summary": {
            "experiment": "exp25b_foveated_bug_pareto",
            "mode": "live_0cu_ollama_blind_holdout_3arm",
            "status": "COMPLETE",
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "cu_spent": 0.0,
            "model": args.model,
            "n_cases": len(cases),
            "tune_overlap": tune_overlap,
            "transport_errors": transport_errors,
            "wall_clock_s": round(time.monotonic() - t_start, 2),
            "pinned_sha_summonr_lab_data": git_short_sha(LAB_ROOT),
            "arm2_vs_arm0_token_savings_pct": tok_savings_pct,
            "hypotheses": hypotheses,
            "scrub_status": "PENDING",
            "scrub_hits": [],
        },
        "metrics": metrics,
        "mcnemar": mcnemar,
        "rows": {
            "arm0_raw_full_context": arm0_rows,
            "arm1_exp25_metadata_070": arm1_rows,
            "arm2_two_stage_foveated_gaze": arm2_rows,
        },
    }

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    scrub_status, scrub_hits = verify_scrub_clean([EXP_DIR / "README.md", EXP_DIR / "run_exp25b.py", RESULTS_PATH])
    receipt["summary"]["scrub_status"] = scrub_status
    receipt["summary"]["scrub_hits"] = scrub_hits
    RESULTS_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"summary": receipt["summary"], "metrics": metrics, "mcnemar": mcnemar}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
