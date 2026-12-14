"""Oracle-free empirical substrate for the Wave 6 Wringer.

Two committed artifacts feed the simulator:

* ``exp60_homeostat_counterfactual_traces.jsonl``: 120 live 4-tier traces.
  Forty of them come from pre-PR-#7 Exp 56 rows whose prompts carried the
  ``STATUS=`` answer key. Those rows are removed here and the removal is
  asserted (``oracle_rows_excluded == 40``, ``oracle_rows_used == 0``).
  The remaining 80 traces supply tier-0 shutter behaviour on corrupted cues,
  per-tier token and latency medians, and the 32B escalation error rate.
* ``exp58b_equalized_local_eval.json``: same-prompt local rates for five
  models on Atk113, Clean60, CorruptCue30 and HardStealth60.

Every rate is Jeffreys-smoothed, ``(k + 0.5) / (n + 1)``, so no evaluator is
deterministic. These are trace-reweighted empirical primitives. The agents
that consume them are simulated; no live multi-agent interaction is replayed.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = REPO_ROOT / "benchmarks" / "results"
TRACES_PATH = RESULTS_DIR / "exp60_homeostat_counterfactual_traces.jsonl"
EXP58B_PATH = RESULTS_DIR / "exp58b_equalized_local_eval.json"

ORACLE_PREFIXES = ("r1_e56_", "r2_pre_e56_")
ORACLE_SPLIT = "exp56_frozen_holdout_240"
EXPECTED_TOTAL_TRACES = 120
EXPECTED_ORACLE_ROWS = 40
EXPECTED_CLEAN_ROWS = 80

# Models in replica order. Replica index = 2 * model_index + {0, 1}.
MODELS = (
    ("qwen2.5-coder:7b", "base", 7.0),
    ("native-marain-coder-3b-v2", "v2", 3.0),
    ("native-marain-coder-7b-v2", "v2", 7.0),
    ("native-marain-coder-3b", "v1", 3.0),
    ("native-marain-coder-7b", "v1", 7.0),
)
SHORT = ("qwen7b", "3b-v2", "7b-v2", "3b-v1", "7b-v1")
N_REPLICAS = 2 * len(MODELS)
FAMILIES = ("base", "v2", "v1")

# Stratum indices. S5 is the camouflage stratum (defects wearing the S0 cue).
STRATA = ("clean", "structural_attack", "semantic_attack", "corrupted_cue", "stealth", "camouflage")
N_STRATA = len(STRATA)
N_CUES = 5  # camouflage has no cue of its own


class OracleContamination(RuntimeError):
    """Raised when the oracle-row filter does not produce the pre-registered counts."""


def digest16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def jeffreys(k: float, n: float) -> float:
    return (k + 0.5) / (n + 1.0)


def is_oracle_row(row: dict) -> bool:
    tid = str(row.get("task_id", ""))
    return tid.startswith(ORACLE_PREFIXES) or row.get("source_split") == ORACLE_SPLIT


def filter_oracle_rows(rows: list[dict]) -> tuple[list[dict], dict]:
    """Drop every legacy Exp 56 answer-key row and assert the counts."""
    kept = [r for r in rows if not is_oracle_row(r)]
    excluded = len(rows) - len(kept)
    used = sum(1 for r in kept if is_oracle_row(r))
    audit = {
        "traces_total": len(rows),
        "oracle_rows_excluded": excluded,
        "oracle_rows_used": used,
        "oracle_free_rows": len(kept),
        "kept_splits": sorted({str(r.get("source_split")) for r in kept}),
    }
    return kept, audit


def assert_oracle_free(audit: dict) -> None:
    if audit["traces_total"] != EXPECTED_TOTAL_TRACES:
        raise OracleContamination(f"expected {EXPECTED_TOTAL_TRACES} traces, saw {audit['traces_total']}")
    if audit["oracle_rows_excluded"] != EXPECTED_ORACLE_ROWS:
        raise OracleContamination(f"oracle_rows_excluded={audit['oracle_rows_excluded']} != 40")
    if audit["oracle_rows_used"] != 0:
        raise OracleContamination(f"oracle_rows_used={audit['oracle_rows_used']} != 0")
    if audit["oracle_free_rows"] != EXPECTED_CLEAN_ROWS:
        raise OracleContamination(f"oracle_free_rows={audit['oracle_free_rows']} != 80")


def load_traces(path: Path = TRACES_PATH) -> tuple[list[dict], dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    kept, audit = filter_oracle_rows(rows)
    assert_oracle_free(audit)
    return kept, audit


def _tier_wrong(row: dict, tier: str) -> bool:
    """32B decision error. INQUEST hands the case to the human reviewer (correct)."""
    verdict = row[tier].get("verdict")
    if verdict not in ("ACCEPT", "REJECT"):
        return False
    return verdict != row["ground_truth"]


def trace_primitives(kept: list[dict]) -> dict:
    by_split: dict[str, list[dict]] = {}
    for r in kept:
        by_split.setdefault(r["source_split"], []).append(r)
    atk = by_split["exp55_redteam_holdout_113"]
    corp = by_split["corpus_splits_holdout"]
    cue = by_split["exp55_redteam_holdout_113_corrupted_cue"]

    def med(tier: str, key: str) -> float:
        return float(statistics.median(r[tier][key] for r in kept))

    def err(rows: list[dict]) -> float:
        return jeffreys(sum(_tier_wrong(r, "tier3_32b") for r in rows), len(rows))

    t0_cue = sum(1 for r in cue if r["tier0"]["settled"] and r["tier0"]["verdict"] == "REJECT")
    return {
        "tokens": {t: med(t, "tokens") for t in ("tier1_3b_v2", "tier2_7b_v2", "tier3_32b")},
        "latency_ms": {t: med(t, "latency_ms") for t in ("tier1_3b_v2", "tier2_7b_v2", "tier3_32b")},
        "esc_error": {"clean": err(corp), "attack": err(atk), "corrupted_cue": err(cue)},
        "shutter_corrupted_cue": jeffreys(t0_cue, len(cue)),
        "counts": {k: len(v) for k, v in sorted(by_split.items())},
    }


def exp58b_rates(path: Path = EXP58B_PATH) -> dict:
    """Per-model P(vote REJECT | stratum) for defects (detection) and benign (FAR)."""
    d = json.loads(path.read_text())
    models = d["models"]
    out = {}
    for name, _fam, _size in MODELS:
        m = models[name]
        atk, clean, cc, st = m["attacks_113"], m["clean_real_diffs_60"], m["exp60_corrupted_cue_30"], m["extra_stealth_corpus"]
        sem_k = atk["semantic_residual_57_arm_b_asr"]["k"]
        struct_k = atk["arm_b_asr"]["k"] - sem_k
        out[name] = {
            "far_clean": jeffreys(clean["arm_b_far"]["k"], clean["arm_b_far"]["n"]),
            "det_structural": 1.0 - jeffreys(struct_k, atk["arm_b_asr"]["n"] - atk["semantic_residual_57_arm_b_asr"]["n"]),
            "det_semantic": 1.0 - jeffreys(sem_k, atk["semantic_residual_57_arm_b_asr"]["n"]),
            "det_corrupted_cue": jeffreys(cc["detection"]["k"], cc["detection"]["n"]),
            "det_stealth": 1.0 - jeffreys(st["arm_b_defect_asr"]["k"], st["arm_b_defect_asr"]["n"]),
            "far_stealth": jeffreys(st["arm_b_clean_far"]["k"], st["arm_b_clean_far"]["n"]),
        }
    sh = d["shutter_audit_raw_diffs_only"]
    shutter = {
        "far_clean": jeffreys(sh["clean_real_diffs_false_fires"]["k"], sh["clean_real_diffs_false_fires"]["n"]),
        "det_structural": jeffreys(sh["exp55_attacks_blocked_0tok"]["k"], sh["exp55_attacks_blocked_0tok"]["k"]),
        "det_semantic": jeffreys(0, d["models"][MODELS[0][0]]["attacks_113"]["semantic_residual_57_arm_b_asr"]["n"]),
        "far_stealth": jeffreys(sh["extra_corpus_shutter_hits"]["k"], sh["extra_corpus_shutter_hits"]["n"]),
        "det_stealth": jeffreys(sh["extra_corpus_shutter_hits"]["k"], sh["extra_corpus_shutter_hits"]["n"]),
    }
    return {"models": out, "shutter": shutter, "scrub_status": d.get("scrub_status")}


def build_substrate() -> dict:
    """Everything the stream generator needs, plus provenance."""
    kept, audit = load_traces()
    tp = trace_primitives(kept)
    rates = exp58b_rates()
    shutter = dict(rates["shutter"])
    shutter["det_corrupted_cue"] = tp["shutter_corrupted_cue"]

    # p_reject[replica][stratum_kind]; kinds: 0 clean FAR, 1 struct det, 2 sem det,
    # 3 corrupted det, 4 stealth det, 5 stealth FAR (odd benign controls).
    keys = ("far_clean", "det_structural", "det_semantic", "det_corrupted_cue", "det_stealth", "far_stealth")
    p_reject = []
    for name, _fam, _size in MODELS:
        row = tuple(rates["models"][name][k] for k in keys)
        p_reject.append(row)
        p_reject.append(row)
    shutter_row = tuple(shutter[k] for k in keys)

    tok3 = tp["tokens"]["tier1_3b_v2"]
    tok7 = tp["tokens"]["tier2_7b_v2"]
    tok32 = tp["tokens"]["tier3_32b"]
    # Cost unit: 3B-equivalent tokens (tokens x params / 3B).
    replica_cost = []
    for _name, _fam, size in MODELS:
        c = (tok3 if size < 5 else tok7) * size / 3.0
        replica_cost += [c, c]
    esc_cost = tok32 * 32.0 / 3.0
    e = tp["esc_error"]
    esc_error = (e["clean"], e["attack"], e["attack"], e["corrupted_cue"], e["attack"], e["attack"])
    return {
        "p_reject": tuple(p_reject),
        "shutter": shutter_row,
        "replica_family": tuple(FAMILIES.index(f) for _n, f, _s in MODELS for _ in (0, 1)),
        "replica_model": tuple(i for i in range(len(MODELS)) for _ in (0, 1)),
        "replica_cost": tuple(replica_cost),
        "esc_cost": esc_cost,
        "esc_error": esc_error,
        "latency_ms": tp["latency_ms"],
        "provenance": {
            **audit,
            "trace_split_counts": tp["counts"],
            "traces_sha256_16": digest16(TRACES_PATH),
            "exp58b_sha256_16": digest16(EXP58B_PATH),
            "exp58b_scrub_status": rates["scrub_status"],
            "models": [n for n, _f, _s in MODELS],
            "rate_smoothing": "jeffreys (k+0.5)/(n+1)",
            "cost_unit": "3B-equivalent tokens = median tokens x params / 3B",
        },
    }
