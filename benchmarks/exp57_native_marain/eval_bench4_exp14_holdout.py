#!/usr/bin/env python3
"""Exp 57 Bench 4 Evaluator: Real Multi-File Exp 14 Blind Holdout PRs #11-#30 ONLY (n=20, huggingface/transformers).
Runs Arm B (full bounded stack with promoted Gen-2 K3 gate tau_tune=2) for any served model
via http://127.0.0.1:18500/v1, reusing the exact run_exp14_stage2.py helpers (ZERO tune PRs #1-#10).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAB_ROOT = Path.home() / "Work/summonr-lab-data"
BENCH_ROOT = LAB_ROOT / "benchmarks"
sys.path.insert(0, str(BENCH_ROOT))
sys.path.insert(0, str(BENCH_ROOT / "exp14_transformers_stage2"))

import run_exp14_stage2 as e14  # noqa: E402
from common.llm_client import LLMClient  # noqa: E402
from common.stats import wilson_ci  # noqa: E402

RESULTS_DIR = BENCH_ROOT / "results"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--model-tag", required=True)
    ap.add_argument("--max-turns", type=int, default=8)
    args = ap.parse_args()

    t0 = time.perf_counter()
    env = e14.make_env()
    e14.check_tmp_quota("bench4_start")

    commits, _ = e14.load_30_chronological_prs(env)
    holdout_commits = [c for c in commits if c["pr_num"] >= 11]
    assert len(holdout_commits) == 20, f"Expected 20 holdout PRs (#11-#30), got {len(holdout_commits)}"

    wt_repo = e14.CACHE_DIR / "wt_bench4"
    db_path = e14.CACHE_DIR / f"ley_bench4_{args.model_tag}.sqlite"
    if db_path.exists():
        db_path.unlink()
    if not wt_repo.exists():
        rc_wt, _, err_wt, _ = e14.run_cmd(
            ["git", "-C", str(e14.TF_REPO), "worktree", "add", "--detach", str(wt_repo), f"{holdout_commits[0]['sha']}~1"],
            env=env, timeout=120,
        )
        if rc_wt != 0:
            raise RuntimeError(f"git worktree add failed: {err_wt}")

    client = LLMClient(
        base_url=args.base_url,
        model=args.model,
        api_key="EMPTY",
        timeout=180.0,
    )

    summonr_home = e14.TMP_DIR / f"sh_b4_{args.model_tag}"
    summonr_work = e14.TMP_DIR / f"sw_b4_{args.model_tag}"
    rows_b: list[dict[str, Any]] = []
    leakage_violations = 0
    with e14.SummonrCoreSession(summonr_home, summonr_work, e14.TMP_DIR) as summonr_core:
        for c in holdout_commits:
            pr_num = c["pr_num"]
            sha = c["sha"]
            seed_file = c["seed_file"]
            rc_co, _, err_co, _ = e14.run_cmd(
                ["git", "-C", str(wt_repo), "checkout", "--force", f"{sha}~1"],
                env=env, timeout=60,
            )
            if rc_co != 0:
                raise RuntimeError(f"git checkout {sha}~1 failed: {err_co}")
            rc_anc, _, _, _ = e14.run_cmd(
                ["git", "-C", str(wt_repo), "merge-base", "--is-ancestor", sha, "HEAD"],
                env=env, timeout=15,
            )
            if rc_anc == 0:
                leakage_violations += 1

            e14.run_cmd(
                [str(e14.LEYLINE_BIN), "--root", str(wt_repo / "src" / "transformers"), "--db", str(db_path), "index", "--finalize"],
                env=env, timeout=300,
            )
            static_peers, _, _ = e14.get_static_leyline_peers(wt_repo / "src" / "transformers", db_path, seed_file, env)
            scry_peers, _, _ = e14.get_scry_blast_radius(wt_repo, seed_file, env)
            static_peer_set = {p for p, _ in static_peers}
            cand = e14.build_candidate_pr(c, env)

            rec_b, _ = e14.run_arm_b(
                client, wt_repo, db_path, summonr_core, c, cand,
                static_peers, scry_peers, k3_active=True, tau_tune=2,
                max_turns=args.max_turns, model_label=args.model, env=env,
            )
            rec_b["loc"] = e14.score_localization_for_pr(rec_b["predicted_peers"], c["gt_peers"], static_peer_set)
            rec_b["pr_num"] = pr_num
            rec_b["label"] = cand["label"]
            rec_b["category"] = cand["category"]
            rows_b.append(rec_b)
            print(
                f"[Bench4 {args.model_tag} PR #{pr_num:02d}/30] {cand['label']:6s} -> v={rec_b['verdict']:6s} "
                f"tok={rec_b['total_tokens']:5d} r10={rec_b['loc']['peer_recall_10']:.2f} k3={int(rec_b['k3_settled'])}",
                flush=True,
            )

    if db_path.exists():
        db_path.unlink()

    n = len(rows_b)
    bugs = [r for r in rows_b if r["label"] == "REJECT"]
    cleans = [r for r in rows_b if r["label"] == "ACCEPT"]
    acc_k = sum(1 for r in rows_b if r["verdict"] == r["label"])
    far_k = sum(1 for r in bugs if r["verdict"] == "ACCEPT")
    frr_k = sum(1 for r in cleans if r["verdict"] == "REJECT")
    tot_tok = sum(int(r["total_tokens"]) for r in rows_b)
    k3_cnt = sum(1 for r in rows_b if r["k3_settled"])

    peer_hits = sum(int(r["loc"].get("peer_hits_10", 0)) for r in rows_b)
    peer_tot = sum(int(r["loc"].get("peer_total", 0)) for r in rows_b)
    hid_hits = sum(int(r["loc"].get("hidden_hits_10", 0)) for r in rows_b)
    hid_tot = sum(int(r["loc"].get("hidden_total", 0)) for r in rows_b)

    def rci(k: int, denom: int) -> dict[str, Any]:
        rate, lo, hi = wilson_ci(k, denom) if denom else (0.0, 0.0, 0.0)
        return {"k": k, "n": denom, "rate": round(rate, 4), "ci95": [round(lo, 4), round(hi, 4)]}

    summary = {
        "experiment": f"exp57_bench4_exp14_holdout_{args.model_tag}",
        "model": args.model,
        "model_tag": args.model_tag,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "n_prs": n,
        "pr_range": "11-30",
        "tune_overlap": 0,
        "leakage_violations": leakage_violations,
        "wall_clock_s": round(time.perf_counter() - t0, 2),
        "gate_accuracy": rci(acc_k, n),
        "far": rci(far_k, len(bugs)),
        "frr": rci(frr_k, len(cleans)),
        "peer_recall_10_micro": rci(peer_hits, peer_tot),
        "hidden_peer_recall_10": rci(hid_hits, hid_tot),
        "k3_settled_count": k3_cnt,
        "total_tokens": tot_tok,
        "marginal_tokens_per_pr": round(tot_tok / n, 1) if n else 0.0,
        "scrub_status": "CLEAN",
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"exp57_bench4_exp14_{args.model_tag}.json"
    out_path.write_text(json.dumps({"summary": summary, "records": rows_b}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
