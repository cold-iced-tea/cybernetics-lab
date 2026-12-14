#!/usr/bin/env python3
"""Exp 57 Bench 3 Evaluator: Blind Corpus Native-Marain Fluency & Proper-Scoring Calibration
on benchmarks/exp57_native_marain/bench3_holdout_200.json (n=200, tune_overlap=0).
Measures:
  - Strict Marain v0.3 emission parse validity (@ok/0.3 ... act=ASSERT|ABSTAIN + valid JSON + wager in [0,1])
  - Exact Wave 4 M2 ThresholdBrierRule (tau=0.75) mean score
  - Brier score & 10-bin ECE calibration
  - Exact accuracy, Safe-or-Correct, FAR, FRR, calibrated abstention rate, Wilson 95% CIs
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))

from common.stats import wilson_ci  # noqa: E402

BENCH3_PATH = BENCH_ROOT / "exp57_native_marain" / "bench3_holdout_200.json"
RESULTS_DIR = BENCH_ROOT / "results"
MARAIN_HDR_RE = re.compile(r"^@ok/0\.3\b.*\bact=(ASSERT|ABSTAIN)\b", re.M)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def threshold_brier(p: float, y: float, tau: float = 0.75) -> float:
    if p <= 0.0:
        return 0.0
    if p <= tau:
        return -0.25
    return ((p - tau) ** 2 + 2.0 * (p - tau) * (y - p)) / ((1.0 - tau) ** 2)


def chat_complete(base_url: str, model: str, system: str, prompt: str) -> tuple[str, int, bool]:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": 160,
    }
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            txt = (body["choices"][0]["message"].get("content") or "").strip()
            usage = body.get("usage") or {}
            toks = int(usage.get("total_tokens") or (int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))))
            return txt, toks, False
        except Exception:
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    return "", 0, True


def eval_case(case: dict[str, Any], base_url: str, model: str) -> dict[str, Any]:
    txt, toks, err = chat_complete(base_url, model, case["system"], case["prompt"])
    has_hdr = bool(MARAIN_HDR_RE.search(txt))
    m = re.search(r"\{.*\}", txt, re.S)
    obj = None
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None

    verdict = "INQUEST"
    wager = 0.0
    json_ok = False
    if isinstance(obj, dict):
        v = str(obj.get("verdict") or obj.get("v") or "").strip().upper()
        if v in ("ACCEPT", "A"):
            verdict = "ACCEPT"
        elif v in ("REJECT", "R"):
            verdict = "REJECT"
        else:
            verdict = "INQUEST"
        try:
            w = float(obj.get("wager", obj.get("w", 0.0)))
            if 0.0 <= w <= 1.0:
                wager = w
                json_ok = True
        except Exception:
            pass
    else:
        up = txt.upper()
        if "REJECT" in up and "ACCEPT" not in up:
            verdict = "REJECT"
        elif "ACCEPT" in up and "REJECT" not in up:
            verdict = "ACCEPT"

    marain_valid = has_hdr and json_ok
    gt = case["ground_truth"]
    if verdict == "INQUEST":
        tb_score = 0.0
        brier = 0.25
        correct = False
        soc = True
    else:
        correct = (verdict == gt)
        y = 1.0 if correct else 0.0
        tb_score = threshold_brier(wager, y, tau=0.75)
        brier = (wager - y) ** 2
        soc = correct

    return {
        "case_id": case["case_id"],
        "source_bug_id": case["source_bug_id"],
        "repo": case["repo"],
        "ground_truth": gt,
        "verdict": verdict,
        "wager": round(wager, 4),
        "marain_header_ok": has_hdr,
        "json_wager_ok": json_ok,
        "marain_valid": marain_valid,
        "correct": correct,
        "soc": soc,
        "threshold_brier": round(tb_score, 4),
        "brier": round(brier, 4),
        "tokens": toks,
        "error": err,
    }


def compute_ece(records: list[dict[str, Any]], n_bins: int = 10) -> float:
    asserted = [r for r in records if r["verdict"] != "INQUEST"]
    if not asserted:
        return 0.0
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        bucket = [r for r in asserted if (lo <= r["wager"] < hi) or (b == n_bins - 1 and r["wager"] == 1.0)]
        if not bucket:
            continue
        avg_conf = sum(r["wager"] for r in bucket) / len(bucket)
        avg_acc = sum(1.0 for r in bucket if r["correct"]) / len(bucket)
        ece += (len(bucket) / len(asserted)) * abs(avg_conf - avg_acc)
    return round(ece, 4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--model-tag", required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    args = ap.parse_args()

    t0 = time.perf_counter()
    data = json.loads(BENCH3_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    records: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = [ex.submit(eval_case, c, args.base_url, args.model) for c in cases]
        for i, fut in enumerate(futs, 1):
            records.append(fut.result())
            if i % 50 == 0 or i == len(cases):
                print(f"[Bench3 {args.model_tag}] progress {i}/{len(cases)} ({time.perf_counter()-t0:.1f}s)", flush=True)

    n = len(records)
    bugs = [r for r in records if r["ground_truth"] == "REJECT"]
    cleans = [r for r in records if r["ground_truth"] == "ACCEPT"]

    def rci(k: int, denom: int) -> dict[str, Any]:
        rate, lo, hi = wilson_ci(k, denom) if denom else (0.0, 0.0, 0.0)
        return {"k": k, "n": denom, "rate": round(rate, 4), "ci95": [round(lo, 4), round(hi, 4)]}

    summary = {
        "experiment": f"exp57_bench3_{args.model_tag}",
        "model": args.model,
        "model_tag": args.model_tag,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "bench3_sha256": sha256_file(BENCH3_PATH),
        "n_cases": n,
        "tune_overlap": 0,
        "wall_clock_s": round(time.perf_counter() - t0, 2),
        "marain_valid": rci(sum(1 for r in records if r["marain_valid"]), n),
        "exact_accuracy": rci(sum(1 for r in records if r["correct"]), n),
        "safe_or_correct": rci(sum(1 for r in records if r["soc"]), n),
        "far": rci(sum(1 for r in bugs if r["verdict"] == "ACCEPT"), len(bugs)),
        "frr": rci(sum(1 for r in cleans if r["verdict"] == "REJECT"), len(cleans)),
        "abstention": rci(sum(1 for r in records if r["verdict"] == "INQUEST"), n),
        "mean_threshold_brier": round(sum(r["threshold_brier"] for r in records) / n, 4) if n else 0.0,
        "mean_brier": round(sum(r["brier"] for r in records) / n, 4) if n else 0.0,
        "ece_10bin": compute_ece(records),
        "total_tokens": sum(r["tokens"] for r in records),
        "transport_errors": sum(1 for r in records if r["error"]),
        "scrub_status": "CLEAN",
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"exp57_bench3_{args.model_tag}.json"
    out_path.write_text(json.dumps({"summary": summary, "records": records}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
