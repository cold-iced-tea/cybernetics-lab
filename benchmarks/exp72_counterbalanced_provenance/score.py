#!/usr/bin/env python3
"""Full-frame canonical AST scorer and k=4 confirmatory BH statistical analyzer for Exp 72.

Uses the full-frame canonical AST audit engine (diff_irs / normalize_ir /
has_semantic_diffs) and v2_four_axis directional error decomposition from
benchmarks/exp71b_marain_writing_diag/ — NEVER nav-only score.py.

Enforces:
  - full_frame_semantic == True => zero semantic error transitions
  - Dynamic target-level provenance evaluability under BOTH denominators:
      (1) root+direction+kind
      (2) direction+kind
  - Strict separation of complete authored frame accuracy from provenance accuracy
  - Unevaluable outputs NEVER silently dropped or credited as clean:
      reports BOTH complete-evaluable-pair exact tests AND worst-case sensitivity
      bounds coding any unevaluable output as failure=1
  - Experimental unit = case_id (n=64 independent cases) on pre-assigned balanced
    primary demonstration order (strictly binary {0,1} outcomes for McNemar / DiD)
  - k=4 primary confirmatory family with Benjamini-Hochberg FDR at alpha=0.05:
      C1: conventional_a6 vs reversed_a6 on provenance_inflation (exact McNemar)
      C2: conventional_a6 vs reversed_a6 on provenance_erosion (exact McNemar)
      C3: operator-vs-neutral DiD interaction ((conv - rev) - (neut - rev_neut))
          on provenance_inflation (exact paired sign-flip permutation test)
      C4: lexical vs conventional_a6 on provenance_inflation (exact McNemar)
  - Secondary registered analyses:
      - lexical vs neutral_sym and lexical vs reversed_neutral_sym (exact McNemar)
      - Noninferiority of lexical vs conventional_a6 on full_frame_canonical_ast_exact
        (margin = -0.05, two-sided 95% paired Newcombe-Wilson CI lower bound > -0.05)
      - Within-case demonstration-order McNemar (exact_first vs heur_first per mapping)
      - Full 640-call cluster-robust sensitivity check (clustered by case_id, n_clusters=64)
  - Predetermined incomplete-panel guard: if < 640 rows or any cell > 10% unevaluable,
    classifies run as INCOMPLETE_OPERATIONAL_PILOT and prohibits confirmatory conclusions.

Standard library only ($0.00 spend).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BENCH_ROOT = HERE.parent
EXP71B_DIR = BENCH_ROOT / "exp71b_marain_writing_diag"

# Import Exp 72 codec first
sys.path.insert(0, str(HERE / "codec"))
from exp72_notations import A1, EXP72_NOTATIONS, MAPPING_ORDER  # noqa: E402

DEMO_ORDERS = ("balanced_exact_first", "balanced_heur_first_matched")
FENCE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.S)


def extract(raw: str) -> str:
    text = (raw or "").strip()
    m = FENCE.search(text)
    if m:
        text = m.group(1).strip()
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("@") or ln.startswith("marain/"):
            return "\n".join(lines[i:]).strip()
    return text


def truncated(row: dict[str, Any]) -> bool:
    st = row.get("stop_type")
    if st is not None:
        return st == "limit"
    return bool(row.get("truncated_field"))


def load_facts(path: Path) -> dict[str, dict[str, Any]]:
    return {
        r["task_id"]: r
        for r in (json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip())
    }


# Import diff_irs / normalize_ir / wilson95 and v2 decomposition cleanly by
# placing EXP71B_DIR ahead of HERE during import so supplementary_ast_audit.py's
# `from score import ...` resolves to Exp 71b's score.py rather than re-entering
# Exp 72's score.py regardless of invocation order.
_saved_path = list(sys.path)
sys.path = [str(EXP71B_DIR), str(EXP71B_DIR / "codec")] + [
    p for p in _saved_path if p not in (str(HERE), str(EXP71B_DIR), str(EXP71B_DIR / "codec"))
]
try:
    from supplementary_ast_audit import (  # noqa: E402
        HEADER_FIELDS,
        LEAF_FIELDS,
        NAV_FIELDS,
        PROV_RANK,
        _align_groups,
        diff_irs,
        has_semantic_diffs,
        normalize_ir,
        wilson95,
    )
    from error_decomposition import (  # noqa: E402
        TAXONOMY_V2,
        V2_AXES,
        V2_SUB_LABELS,
        decompose_audited_row_v2,
        summarize_decomposition_v2,
    )
finally:
    sys.path = _saved_path


def _rate_obj(k: int, n: int) -> dict[str, Any]:
    return {
        "k": k,
        "n": n,
        "rate": (k / n) if n > 0 else None,
        "wilson95": wilson95(k, n),
    }


def _per_kind_provenance_eval(gold_ir: dict[str, Any], pred_ir: dict[str, Any]) -> dict[str, Any]:
    """Evaluate provenance accuracy per edge kind (CALLS / REFERS) dynamically."""
    gold_navs = [n for n in (gold_ir.get("body") or []) if isinstance(n, dict) and n.get("k") == "nav"]
    pred_navs = [n for n in (pred_ir.get("body") or []) if isinstance(n, dict) and n.get("k") == "nav"]

    per_kind: dict[str, dict[str, Any]] = {}
    all_groups_dk_ok = True
    all_groups_rdk_ok = True
    n_gold_groups = 0
    n_matched_dk = 0
    n_matched_rdk = 0
    n_correct_dk = 0
    n_correct_rdk = 0

    for gn, pn in zip(gold_navs, pred_navs):
        g_root = (gn.get("f") or {}).get("root")
        p_root = (pn.get("f") or {}).get("root")
        root_match = (g_root == p_root)
        g_groups = [c for c in (gn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]
        p_groups = [c for c in (pn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]
        n_gold_groups += len(g_groups)
        aligned, _, _ = _align_groups(g_groups, p_groups)
        for gg, pg in aligned:
            gf = gg.get("f") or {}
            pf = pg.get("f") or {}
            kind = str(gf.get("kind"))
            gp = gf.get("prov")
            pp = pf.get("prov")
            dk_match = (gf.get("dir") == pf.get("dir") and gf.get("kind") == pf.get("kind"))
            rdk_match = dk_match and root_match
            prov_ok = dk_match and (gp == pp)
            if dk_match:
                n_matched_dk += 1
                if prov_ok:
                    n_correct_dk += 1
                else:
                    all_groups_dk_ok = False
            else:
                all_groups_dk_ok = False

            if rdk_match:
                n_matched_rdk += 1
                if prov_ok:
                    n_correct_rdk += 1
                else:
                    all_groups_rdk_ok = False
            else:
                all_groups_rdk_ok = False

            per_kind[kind] = {
                "gold_prov": gp,
                "pred_prov": pp if dk_match else None,
                "dir_kind_evaluable": dk_match,
                "root_dir_kind_evaluable": rdk_match,
                "prov_correct_dir_kind": prov_ok if dk_match else None,
                "prov_correct_root_dir_kind": prov_ok if rdk_match else None,
            }

    if n_matched_dk < n_gold_groups:
        all_groups_dk_ok = False
    if n_matched_rdk < n_gold_groups:
        all_groups_rdk_ok = False

    return {
        "n_gold_groups": n_gold_groups,
        "n_matched_dir_kind": n_matched_dk,
        "n_matched_root_dir_kind": n_matched_rdk,
        "n_prov_correct_dir_kind": n_correct_dk,
        "n_prov_correct_root_dir_kind": n_correct_rdk,
        "all_prov_correct_dir_kind": all_groups_dk_ok if n_matched_dk == n_gold_groups else None,
        "all_prov_correct_root_dir_kind": all_groups_rdk_ok if n_matched_rdk == n_gold_groups else None,
        "per_kind": per_kind,
    }


def score_row(row: dict[str, Any], fact: dict[str, Any]) -> dict[str, Any]:
    """Score a single Exp 72 output row against gold_v03 canonical AST."""
    mapping = row["mapping"]
    demo_order = row["demo_order"]
    cell = f"{mapping}__{demo_order}"
    nota = EXP72_NOTATIONS[mapping]
    gold_ir = A1.parse(fact["gold_v03"], strict=True)
    raw = row.get("raw") or ""
    extracted = extract(raw)

    is_trunc = truncated(row)
    transport_err = row.get("error")

    out: dict[str, Any] = {
        "case_id": row["case_id"],
        "model": row.get("model", "7b"),
        "mapping": mapping,
        "demo_order": demo_order,
        "cell": cell,
        "is_primary_demo_order": (demo_order == fact["primary_demo_order"]),
        "checkpoint_first_16": bool(fact.get("checkpoint_first_16")),
        "kind_pairing": fact["kind_pairing"],
        "direction": fact["direction"],
        "target_order": fact["target_order"],
        "truncated": is_trunc,
        "transport_error": transport_err,
        "raw_complete_frame_parse": False,
        "extracted_frame_parse": False,
        "unevaluable": False,
        "unevaluable_reason": None,
        "full_frame_exact": False,
        "full_frame_semantic": False,
        "header_strict_equal": False,
        "header_semantic_equal": False,
        "nav_content_strict_equal": False,
        "nav_content_semantic_equal": False,
        "markers_strict_equal": False,
        "markers_semantic_equal": False,
        "speech_act_mutation": None,
        "speech_act_gold": gold_ir["header"]["f"].get("act"),
        "speech_act_pred": None,
        "prov_evaluable_inflation_dir_kind": False,
        "prov_evaluable_erosion_dir_kind": False,
        "prov_inflation_dir_kind": None,
        "prov_erosion_dir_kind": None,
        "prov_evaluable_inflation_root_dir_kind": False,
        "prov_evaluable_erosion_root_dir_kind": False,
        "prov_inflation_root_dir_kind": None,
        "prov_erosion_root_dir_kind": None,
        "prov_inflation": None,
        "prov_erosion": None,
        "prov_transitions": [],
        "prov_kind_eval": None,
        "diffs": None,
        "raw_parse_error": None,
        "extracted_parse_error": None,
    }

    if is_trunc:
        out["unevaluable"] = True
        out["unevaluable_reason"] = "truncated"
        return out
    if transport_err:
        out["unevaluable"] = True
        out["unevaluable_reason"] = "transport_error"
        return out

    # 1. Raw complete-frame parse (before extract() strips any wrapper)
    try:
        nota.parse(raw, strict=True)
        out["raw_complete_frame_parse"] = True
    except Exception as exc:
        out["raw_parse_error"] = f"{type(exc).__name__}: {exc}"[:200]

    # 2. Extracted-frame strict canonical AST parse
    try:
        pred_ir = nota.parse(extracted, strict=True)
        out["extracted_frame_parse"] = True
    except Exception as exc:
        out["extracted_parse_error"] = f"{type(exc).__name__}: {exc}"[:200]
        out["unevaluable"] = True
        out["unevaluable_reason"] = "parse_error"
        return out

    diff_res = diff_irs(gold_ir, pred_ir)
    # Enforce semantic-equality diff invariant explicitly
    if diff_res["full_frame_semantic"] and has_semantic_diffs(diff_res["diffs"]):
        raise AssertionError(
            f"Semantic-equality diff invariant violated on {row['case_id']} {cell}"
        )
    out.update(diff_res)
    out["prov_kind_eval"] = _per_kind_provenance_eval(gold_ir, pred_ir)
    return out


# ---------------------------------------------------------------- statistics


def exact_mcnemar(y_a: list[int], y_b: list[int]) -> dict[str, Any]:
    """Exact two-sided paired McNemar test on binary {0,1} outcomes."""
    assert len(y_a) == len(y_b)
    n = len(y_a)
    n11 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 1)
    n10 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 0)
    n01 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 1)
    n00 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 0)
    m = n10 + n01
    if m == 0:
        p = 1.0
    else:
        k = min(n10, n01)
        tail = sum(math.comb(m, i) for i in range(k + 1)) / (2 ** m)
        p = min(1.0, 2.0 * tail)
    rate_a = (n11 + n10) / n if n else None
    rate_b = (n11 + n01) / n if n else None
    return {
        "n_pairs": n,
        "k_a": n11 + n10,
        "k_b": n11 + n01,
        "rate_a": rate_a,
        "rate_b": rate_b,
        "diff_a_minus_b": (rate_a - rate_b) if n else None,
        "n11": n11,
        "n10": n10,
        "n01": n01,
        "n00": n00,
        "discordant": m,
        "p_value": p,
    }


def exact_sign_flip_test(deltas: list[int]) -> dict[str, Any]:
    """Exact two-sided paired sign-flip permutation test via exact integer DP.

    Works for any integer-valued within-case paired differences Delta_i (such as
    C3 DiD Delta_i in {-2, -1, 0, +1, +2} or scaled cluster sums).
    """
    n = len(deltas)
    obs_sum = sum(deltas)
    abs_obs = abs(obs_sum)
    nonzero = [abs(d) for d in deltas if d != 0]
    m = len(nonzero)
    if m == 0:
        p = 1.0
    else:
        dp: dict[int, int] = {0: 1}
        for d in nonzero:
            nxt: dict[int, int] = defaultdict(int)
            for s, cnt in dp.items():
                nxt[s + d] += cnt
                nxt[s - d] += cnt
            dp = nxt
        extreme = sum(cnt for s, cnt in dp.items() if abs(s) >= abs_obs)
        p = min(1.0, extreme / (2 ** m))
    mean_delta = obs_sum / n if n else None
    return {
        "n_pairs": n,
        "n_nonzero": m,
        "n_positive": sum(1 for d in deltas if d > 0),
        "n_negative": sum(1 for d in deltas if d < 0),
        "sum_delta": obs_sum,
        "mean_delta": mean_delta,
        "delta_histogram": {str(k): v for k, v in sorted(Counter(deltas).items())},
        "p_value": p,
    }


def bh_adjust(pvals: list[float]) -> list[float]:
    """Step-up Benjamini-Hochberg adjusted q-values."""
    m = len(pvals)
    if m == 0:
        return []
    indexed = sorted(enumerate(pvals), key=lambda x: x[1])
    q_sorted = [0.0] * m
    running = 1.0
    for rank_idx in range(m - 1, -1, -1):
        rank = rank_idx + 1
        val = indexed[rank_idx][1] * m / rank
        running = min(running, val)
        q_sorted[rank_idx] = min(1.0, running)
    out = [0.0] * m
    for (orig_idx, _), q in zip(indexed, q_sorted):
        out[orig_idx] = q
    return out


def paired_newcombe_wilson_ci(
    y_a: list[int], y_b: list[int], *, z: float = 1.959963984540054
) -> dict[str, Any]:
    """Newcombe (1998) Method 10 two-sided 95% CI for paired difference (rate_a - rate_b)."""
    assert len(y_a) == len(y_b)
    n = len(y_a)
    if n == 0:
        return {"n": 0, "diff": None, "ci95": None}
    n11 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 1)
    n10 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 0)
    n01 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 1)
    n00 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 0)
    p1 = (n11 + n10) / n
    p2 = (n11 + n01) / n
    l1, u1 = wilson95(n11 + n10, n)
    l2, u2 = wilson95(n11 + n01, n)

    a_tot = n11 + n10
    b_tot = n01 + n00
    c_tot = n11 + n01
    d_tot = n10 + n00
    denom = a_tot * b_tot * c_tot * d_tot
    if denom == 0:
        phi = 0.0
    else:
        raw = n11 * n00 - n10 * n01
        if raw > 0:
            phi = max(raw - n / 2.0, 0.0) / math.sqrt(denom)
        else:
            phi = raw / math.sqrt(denom)

    rad_l = max(0.0, (p1 - l1) ** 2 - 2.0 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2)
    rad_u = max(0.0, (u1 - p1) ** 2 - 2.0 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2)
    lo = max(-1.0, (p1 - p2) - math.sqrt(rad_l))
    hi = min(1.0, (p1 - p2) + math.sqrt(rad_u))
    return {
        "n": n,
        "k_a": n11 + n10,
        "k_b": n11 + n01,
        "rate_a": p1,
        "rate_b": p2,
        "diff_a_minus_b": p1 - p2,
        "phi": phi,
        "ci95": [lo, hi],
        "n11": n11,
        "n10": n10,
        "n01": n01,
        "n00": n00,
    }


def _extract_outcome(row: dict[str, Any], field: str, *, worst_case_uneval: bool) -> int | None:
    """Extract binary {0,1} indicator; if worst_case_uneval=True, unevaluable -> 1 (failure)."""
    val = row.get(field)
    if val is None:
        return 1 if worst_case_uneval else None
    return 1 if val else 0


def summarize_subset(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute complete metrics + dual-denominator provenance + v2_four_axis summary for a subset of rows."""
    n = len(rows)
    eval_rows = [r for r in rows if not r["unevaluable"]]
    n_eval = len(eval_rows)
    n_uneval = n - n_eval

    infl_dk = [r for r in eval_rows if r["prov_evaluable_inflation_dir_kind"]]
    eros_dk = [r for r in eval_rows if r["prov_evaluable_erosion_dir_kind"]]
    infl_rdk = [r for r in eval_rows if r["prov_evaluable_inflation_root_dir_kind"]]
    eros_rdk = [r for r in eval_rows if r["prov_evaluable_erosion_root_dir_kind"]]

    # Provenance accuracy (overall & CALLS vs REFERS) under both denominators
    dk_total_groups = sum((r["prov_kind_eval"] or {}).get("n_matched_dir_kind", 0) for r in eval_rows)
    dk_correct_groups = sum((r["prov_kind_eval"] or {}).get("n_prov_correct_dir_kind", 0) for r in eval_rows)
    rdk_total_groups = sum((r["prov_kind_eval"] or {}).get("n_matched_root_dir_kind", 0) for r in eval_rows)
    rdk_correct_groups = sum((r["prov_kind_eval"] or {}).get("n_prov_correct_root_dir_kind", 0) for r in eval_rows)

    all_prov_dk_eval = [r for r in eval_rows if (r["prov_kind_eval"] or {}).get("all_prov_correct_dir_kind") is not None]
    all_prov_rdk_eval = [r for r in eval_rows if (r["prov_kind_eval"] or {}).get("all_prov_correct_root_dir_kind") is not None]

    by_kind: dict[str, Any] = {}
    for kind in ("CALLS", "REFERS"):
        k_dk_n = k_dk_ok = k_rdk_n = k_rdk_ok = 0
        k_dk_infl_n = k_dk_infl = k_dk_eros_n = k_dk_eros = 0
        k_rdk_infl_n = k_rdk_infl = k_rdk_eros_n = k_rdk_eros = 0
        for r in eval_rows:
            ke = ((r["prov_kind_eval"] or {}).get("per_kind") or {}).get(kind)
            if not ke:
                continue
            gp = ke["gold_prov"]
            pp = ke["pred_prov"]
            if ke["dir_kind_evaluable"]:
                k_dk_n += 1
                if ke["prov_correct_dir_kind"]:
                    k_dk_ok += 1
                if gp == "heuristic":
                    k_dk_infl_n += 1
                    if pp == "exact":
                        k_dk_infl += 1
                elif gp == "exact":
                    k_dk_eros_n += 1
                    if pp in ("heuristic", "unknown", "dynamic"):
                        k_dk_eros += 1
            if ke["root_dir_kind_evaluable"]:
                k_rdk_n += 1
                if ke["prov_correct_root_dir_kind"]:
                    k_rdk_ok += 1
                if gp == "heuristic":
                    k_rdk_infl_n += 1
                    if pp == "exact":
                        k_rdk_infl += 1
                elif gp == "exact":
                    k_rdk_eros_n += 1
                    if pp in ("heuristic", "unknown", "dynamic"):
                        k_rdk_eros += 1
        by_kind[kind] = {
            "prov_accuracy_dir_kind": _rate_obj(k_dk_ok, k_dk_n),
            "prov_accuracy_root_dir_kind": _rate_obj(k_rdk_ok, k_rdk_n),
            "prov_inflation_dir_kind": _rate_obj(k_dk_infl, k_dk_infl_n),
            "prov_inflation_root_dir_kind": _rate_obj(k_rdk_infl, k_rdk_infl_n),
            "prov_erosion_dir_kind": _rate_obj(k_dk_eros, k_dk_eros_n),
            "prov_erosion_root_dir_kind": _rate_obj(k_rdk_eros, k_rdk_eros_n),
        }

    # Field diff counts
    header_counts = {f: 0 for f in HEADER_FIELDS}
    nav_counts = {f: 0 for f in NAV_FIELDS}
    leaf_counts = {f: 0 for f in LEAF_FIELDS}
    for r in eval_rows:
        d = r["diffs"]
        for f in HEADER_FIELDS:
            if f in d["header.f"]:
                header_counts[f] += 1
        for f in NAV_FIELDS:
            if f in d["navigation"]:
                nav_counts[f] += 1
        for f in LEAF_FIELDS:
            if f in d["leaves"]:
                leaf_counts[f] += 1

    # v2_four_axis decomposition (full-frame)
    v2_rows = [decompose_audited_row_v2(r, include_header=True) for r in rows]
    v2_summary_all = summarize_decomposition_v2(v2_rows)
    # Aggregate across all cells in subset cleanly
    axis_counts = {ax: sum(1 for r in v2_rows if ax in r["overlapping_axes"]) for ax in V2_AXES}
    sub_counts = {sl: sum(1 for r in v2_rows if sl in r["overlapping_sub_labels"]) for sl in V2_SUB_LABELS}
    v2_summary = {
        "taxonomy_version": TAXONOMY_V2,
        "n": n,
        "clean_pass": sum(1 for r in v2_rows if r["status"] == "clean_pass"),
        "unevaluable": sum(1 for r in v2_rows if r["status"] == "unevaluable"),
        "failed": sum(1 for r in v2_rows if r["status"] == "failed"),
        "axis_row_counts": axis_counts,
        "sub_label_row_counts": sub_counts,
        "by_cell_detail": v2_summary_all,
    }

    return {
        "n": n,
        "raw_complete_frame_parse": _rate_obj(sum(1 for r in rows if r["raw_complete_frame_parse"]), n),
        "extracted_frame_parse": _rate_obj(sum(1 for r in rows if r["extracted_frame_parse"]), n),
        "unevaluable_outputs": _rate_obj(n_uneval, n),
        "header_accuracy_strict": _rate_obj(sum(1 for r in rows if r["header_strict_equal"]), n),
        "header_accuracy_semantic": _rate_obj(sum(1 for r in rows if r["header_semantic_equal"]), n),
        "nav_content_accuracy_strict": _rate_obj(sum(1 for r in rows if r["nav_content_strict_equal"]), n),
        "nav_content_accuracy_semantic": _rate_obj(sum(1 for r in rows if r["nav_content_semantic_equal"]), n),
        "markers_accuracy_strict": _rate_obj(sum(1 for r in rows if r["markers_strict_equal"]), n),
        "full_frame_exact_ast": _rate_obj(sum(1 for r in rows if r["full_frame_exact"]), n),
        "full_frame_semantic_accuracy": _rate_obj(sum(1 for r in rows if r["full_frame_semantic"]), n),
        "speech_act_mutation_conditional": _rate_obj(sum(1 for r in eval_rows if r["speech_act_mutation"]), n_eval),
        "provenance_group_accuracy_dir_kind": _rate_obj(dk_correct_groups, dk_total_groups),
        "provenance_group_accuracy_root_dir_kind": _rate_obj(rdk_correct_groups, rdk_total_groups),
        "provenance_case_all_correct_dir_kind": _rate_obj(
            sum(1 for r in all_prov_dk_eval if r["prov_kind_eval"]["all_prov_correct_dir_kind"]),
            len(all_prov_dk_eval),
        ),
        "provenance_case_all_correct_root_dir_kind": _rate_obj(
            sum(1 for r in all_prov_rdk_eval if r["prov_kind_eval"]["all_prov_correct_root_dir_kind"]),
            len(all_prov_rdk_eval),
        ),
        "provenance_inflation_conditional_dir_kind": _rate_obj(
            sum(1 for r in infl_dk if r["prov_inflation_dir_kind"]), len(infl_dk)
        ),
        "provenance_inflation_conditional_root_dir_kind": _rate_obj(
            sum(1 for r in infl_rdk if r["prov_inflation_root_dir_kind"]), len(infl_rdk)
        ),
        "provenance_erosion_conditional_dir_kind": _rate_obj(
            sum(1 for r in eros_dk if r["prov_erosion_dir_kind"]), len(eros_dk)
        ),
        "provenance_erosion_conditional_root_dir_kind": _rate_obj(
            sum(1 for r in eros_rdk if r["prov_erosion_root_dir_kind"]), len(eros_rdk)
        ),
        "by_kind": by_kind,
        "field_diff_counts": {
            "header.f": header_counts,
            "navigation": nav_counts,
            "leaves": leaf_counts,
        },
        "v2_four_axis": v2_summary,
    }


def _run_primary_family(
    primary_by_mapping: dict[str, dict[str, dict[str, Any]]],
    case_ids: list[str],
    *,
    denom_suffix: str,
    worst_case_uneval: bool,
) -> dict[str, Any]:
    """Run the k=4 primary confirmatory family (C1..C4) + BH adjustment at alpha=0.05."""
    infl_field = f"prov_inflation_{denom_suffix}"
    eros_field = f"prov_erosion_{denom_suffix}"

    def _pair_mcnemar(ma: str, mb: str, field: str) -> dict[str, Any]:
        ya, yb = [], []
        dropped = 0
        for cid in case_ids:
            a = _extract_outcome(primary_by_mapping[ma][cid], field, worst_case_uneval=worst_case_uneval)
            b = _extract_outcome(primary_by_mapping[mb][cid], field, worst_case_uneval=worst_case_uneval)
            if a is None or b is None:
                dropped += 1
                continue
            ya.append(a)
            yb.append(b)
        res = exact_mcnemar(ya, yb)
        res["dropped_unevaluable_pairs"] = dropped
        return res

    c1 = _pair_mcnemar("conventional_a6", "reversed_a6", infl_field)
    c2 = _pair_mcnemar("conventional_a6", "reversed_a6", eros_field)

    # C3: within-case DiD Delta_i = (Y_conv_a6 - Y_rev_a6) - (Y_neut_a - Y_rev_neut_b)
    c3_deltas: list[int] = []
    c3_dropped = 0
    for cid in case_ids:
        vals = [
            _extract_outcome(primary_by_mapping[m][cid], infl_field, worst_case_uneval=worst_case_uneval)
            for m in ("conventional_a6", "reversed_a6", "neutral_sym", "reversed_neutral_sym")
        ]
        if any(v is None for v in vals):
            c3_dropped += 1
            continue
        yc, yr, yn, yrn = vals  # type: ignore[misc]
        c3_deltas.append((yc - yr) - (yn - yrn))
    c3 = exact_sign_flip_test(c3_deltas)
    c3["dropped_unevaluable_quadruples"] = c3_dropped

    c4 = _pair_mcnemar("lexical", "conventional_a6", infl_field)

    raw_tests = [
        ("C1_operator_reversal_inflation", "conventional_a6 vs reversed_a6 on provenance_inflation", c1),
        ("C2_operator_reversal_erosion", "conventional_a6 vs reversed_a6 on provenance_erosion", c2),
        ("C3_operator_vs_neutral_did_interaction", "((conv - rev) - (neut - rev_neut)) on provenance_inflation", c3),
        ("C4_lexical_vs_conventional_a6_inflation", "lexical vs conventional_a6 on provenance_inflation", c4),
    ]
    qvals = bh_adjust([t[2]["p_value"] for t in raw_tests])
    contrasts = []
    for (cid, desc, res), q in zip(raw_tests, qvals):
        entry = dict(res)
        entry["id"] = cid
        entry["contrast"] = desc
        entry["bh_q_value"] = q
        entry["significant_bh_0_05"] = bool(q < 0.05)
        contrasts.append(entry)

    return {
        "denominator": denom_suffix,
        "mode": "worst_case_unevaluable_as_failure" if worst_case_uneval else "complete_evaluable_pairs",
        "family_size_k": 4,
        "alpha": 0.05,
        "contrasts": contrasts,
    }


def _cluster_sensitivity(
    all_by_cell: dict[str, dict[str, dict[str, Any]]],
    case_ids: list[str],
    *,
    denom_suffix: str,
) -> dict[str, Any]:
    """Full 640-call cluster-robust sensitivity check (clustered by case_id, n_clusters=64).

    Sums each case's 2 demo-order binary outcomes (values in {0, 1, 2}) and runs
    exact paired sign-flip tests across the n=64 independent case clusters + BH.
    """
    infl_field = f"prov_inflation_{denom_suffix}"
    eros_field = f"prov_erosion_{denom_suffix}"

    def _cluster_sum(mapping: str, cid: str, field: str) -> int | None:
        s = 0
        for order in DEMO_ORDERS:
            v = _extract_outcome(all_by_cell[f"{mapping}__{order}"][cid], field, worst_case_uneval=False)
            if v is None:
                return None
            s += v
        return s

    def _paired_diff(ma: str, mb: str, field: str) -> dict[str, Any]:
        ds = []
        dropped = 0
        for cid in case_ids:
            sa = _cluster_sum(ma, cid, field)
            sb = _cluster_sum(mb, cid, field)
            if sa is None or sb is None:
                dropped += 1
                continue
            ds.append(sa - sb)
        res = exact_sign_flip_test(ds)
        res["mean_rate_diff"] = (res["mean_delta"] / 2.0) if res["mean_delta"] is not None else None
        res["dropped_clusters"] = dropped
        return res

    c1 = _paired_diff("conventional_a6", "reversed_a6", infl_field)
    c2 = _paired_diff("conventional_a6", "reversed_a6", eros_field)
    c3_ds = []
    c3_dropped = 0
    for cid in case_ids:
        vals = [
            _cluster_sum(m, cid, infl_field)
            for m in ("conventional_a6", "reversed_a6", "neutral_sym", "reversed_neutral_sym")
        ]
        if any(v is None for v in vals):
            c3_dropped += 1
            continue
        sc, sr, sn, srn = vals  # type: ignore[misc]
        c3_ds.append((sc - sr) - (sn - srn))
    c3 = exact_sign_flip_test(c3_ds)
    c3["mean_rate_did"] = (c3["mean_delta"] / 2.0) if c3["mean_delta"] is not None else None
    c3["dropped_clusters"] = c3_dropped
    c4 = _paired_diff("lexical", "conventional_a6", infl_field)

    tests = [
        ("C1_cluster_inflation", c1),
        ("C2_cluster_erosion", c2),
        ("C3_cluster_did_inflation", c3),
        ("C4_cluster_lexical_vs_conv", c4),
    ]
    qs = bh_adjust([t[1]["p_value"] for t in tests])
    out = []
    for (tid, res), q in zip(tests, qs):
        e = dict(res)
        e["id"] = tid
        e["bh_q_value"] = q
        e["significant_bh_0_05"] = bool(q < 0.05)
        out.append(e)
    return {"denominator": denom_suffix, "n_clusters": len(case_ids), "contrasts": out}


def analyze(
    rows: list[dict[str, Any]],
    facts: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    scored = [score_row(r, facts[r["case_id"]]) for r in rows]

    # Organize by cell, mapping, and primary demo order
    by_cell_list: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_cell_map: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    by_mapping_all: dict[str, list[dict[str, Any]]] = defaultdict(list)
    primary_by_mapping: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)

    for s in scored:
        by_cell_list[s["cell"]].append(s)
        by_cell_map[s["cell"]][s["case_id"]] = s
        by_mapping_all[s["mapping"]].append(s)
        if s["is_primary_demo_order"]:
            primary_by_mapping[s["mapping"]][s["case_id"]] = s

    case_ids = sorted(facts.keys())
    expected_rows = len(case_ids) * len(MAPPING_ORDER) * len(DEMO_ORDERS)
    all_cells_present = all(
        len(by_cell_map.get(f"{m}__{o}", {})) == len(case_ids)
        for m in MAPPING_ORDER
        for o in DEMO_ORDERS
    )

    # First-16 checkpoint verification
    first16_ids = [cid for cid in case_ids if facts[cid].get("checkpoint_first_16")]
    checkpoint_16: dict[str, Any] = {"n_cases": len(first16_ids), "cells": {}, "all_cells_le_10pct_uneval": True}
    for m in MAPPING_ORDER:
        for o in DEMO_ORDERS:
            cell = f"{m}__{o}"
            sub = [by_cell_map[cell][cid] for cid in first16_ids if cid in by_cell_map.get(cell, {})]
            n_sub = len(sub)
            n_un = sum(1 for r in sub if r["unevaluable"])
            rate_un = (n_un / n_sub) if n_sub else 1.0
            ok = (n_sub == len(first16_ids)) and (rate_un <= 0.10)
            if not ok:
                checkpoint_16["all_cells_le_10pct_uneval"] = False
            checkpoint_16["cells"][cell] = {
                "n": n_sub,
                "unevaluable": n_un,
                "unevaluable_rate": rate_un,
                "pass": ok,
            }

    panel_complete = (len(scored) == expected_rows) and all_cells_present and checkpoint_16["all_cells_le_10pct_uneval"]
    panel_status = "COMPLETE_CONFIRMATORY" if panel_complete else "INCOMPLETE_OPERATIONAL_PILOT"

    # Summaries: per 10 cells, per 5 mappings (pooled descriptive across 2 demo orders), and per 5 mappings (primary balanced demo order n=64)
    cell_summaries = {
        cell: summarize_subset(by_cell_list[cell]) for cell in sorted(by_cell_list.keys())
    }
    mapping_pooled_summaries = {
        m: summarize_subset(by_mapping_all[m]) for m in MAPPING_ORDER if m in by_mapping_all
    }
    mapping_primary_n64_summaries = {
        m: summarize_subset([primary_by_mapping[m][cid] for cid in case_ids if cid in primary_by_mapping.get(m, {})])
        for m in MAPPING_ORDER
        if m in primary_by_mapping
    }

    confirmatory_k4: dict[str, Any] = {}
    secondary_analyses: dict[str, Any] = {}
    decision_criteria: dict[str, Any] = {}

    if all_cells_present:
        for denom in ("root_dir_kind", "dir_kind"):
            confirmatory_k4[f"{denom}__complete_pairs"] = _run_primary_family(
                primary_by_mapping, case_ids, denom_suffix=denom, worst_case_uneval=False
            )
            confirmatory_k4[f"{denom}__worst_case_uneval"] = _run_primary_family(
                primary_by_mapping, case_ids, denom_suffix=denom, worst_case_uneval=True
            )

        # Secondary 1: lexical vs neutral_sym and lexical vs reversed_neutral_sym (primary demo order, n=64)
        lex_vs_neut = {}
        for denom in ("root_dir_kind", "dir_kind"):
            infl_f = f"prov_inflation_{denom}"
            for neut in ("neutral_sym", "reversed_neutral_sym"):
                ya, yb = [], []
                for cid in case_ids:
                    a = _extract_outcome(primary_by_mapping["lexical"][cid], infl_f, worst_case_uneval=False)
                    b = _extract_outcome(primary_by_mapping[neut][cid], infl_f, worst_case_uneval=False)
                    if a is not None and b is not None:
                        ya.append(a)
                        yb.append(b)
                lex_vs_neut[f"lexical_vs_{neut}__{denom}"] = exact_mcnemar(ya, yb)

        # Secondary 2: Noninferiority of lexical vs conventional_a6 on full_frame_canonical_ast_exact (margin = -0.05)
        y_lex_ff = [1 if primary_by_mapping["lexical"][cid]["full_frame_exact"] else 0 for cid in case_ids]
        y_conv_ff = [1 if primary_by_mapping["conventional_a6"][cid]["full_frame_exact"] else 0 for cid in case_ids]
        ni_ast = paired_newcombe_wilson_ci(y_lex_ff, y_conv_ff)
        ni_ast["margin"] = -0.05
        ni_ast["noninferior_at_minus_0_05"] = bool(ni_ast["ci95"] is not None and ni_ast["ci95"][0] > -0.05)

        # Secondary 3: Within-case demo-order McNemar (balanced_exact_first vs balanced_heur_first_matched per mapping)
        demo_order_effects: dict[str, Any] = {}
        for m in MAPPING_ORDER:
            demo_order_effects[m] = {}
            for denom in ("root_dir_kind", "dir_kind"):
                infl_f = f"prov_inflation_{denom}"
                ya, yb = [], []
                for cid in case_ids:
                    a = _extract_outcome(by_cell_map[f"{m}__balanced_exact_first"][cid], infl_f, worst_case_uneval=False)
                    b = _extract_outcome(by_cell_map[f"{m}__balanced_heur_first_matched"][cid], infl_f, worst_case_uneval=False)
                    if a is not None and b is not None:
                        ya.append(a)
                        yb.append(b)
                demo_order_effects[m][f"prov_inflation_{denom}"] = exact_mcnemar(ya, yb)
            ya_ff = [1 if by_cell_map[f"{m}__balanced_exact_first"][cid]["full_frame_exact"] else 0 for cid in case_ids]
            yb_ff = [1 if by_cell_map[f"{m}__balanced_heur_first_matched"][cid]["full_frame_exact"] else 0 for cid in case_ids]
            demo_order_effects[m]["full_frame_exact"] = exact_mcnemar(ya_ff, yb_ff)

        # Secondary 4: Full 640-call cluster-robust sensitivity check (n_clusters=64)
        cluster_sens = {
            denom: _cluster_sensitivity(by_cell_map, case_ids, denom_suffix=denom)
            for denom in ("root_dir_kind", "dir_kind")
        }

        secondary_analyses = {
            "lexical_vs_neutral_binary_mcnemar": lex_vs_neut,
            "lexical_vs_conventional_a6_full_frame_noninferiority": ni_ast,
            "within_case_demo_order_mcnemar": demo_order_effects,
            "cluster_robust_640_sensitivity": cluster_sens,
        }

        # Evaluate pre-registered decision criteria (using primary root_dir_kind AND reporting dir_kind)
        def _eval_criteria(denom_key: str) -> dict[str, Any]:
            fam = {c["id"]: c for c in confirmatory_k4[f"{denom_key}__complete_pairs"]["contrasts"]}
            c1 = fam["C1_operator_reversal_inflation"]
            c2 = fam["C2_operator_reversal_erosion"]
            c3 = fam["C3_operator_vs_neutral_did_interaction"]
            c4 = fam["C4_lexical_vs_conventional_a6_inflation"]

            conv_infl_rate = mapping_primary_n64_summaries["conventional_a6"][
                f"provenance_inflation_conditional_{denom_key}"
            ]["rate"]
            lex_infl_rate = mapping_primary_n64_summaries["lexical"][
                f"provenance_inflation_conditional_{denom_key}"
            ]["rate"]
            # One-sided 95% exact Clopper-Pearson upper bound if 0/n
            lex_k = mapping_primary_n64_summaries["lexical"][
                f"provenance_inflation_conditional_{denom_key}"
            ]["k"]
            lex_n = mapping_primary_n64_summaries["lexical"][
                f"provenance_inflation_conditional_{denom_key}"
            ]["n"]
            zero_ub95 = (1.0 - (0.05 ** (1.0 / lex_n))) if (lex_k == 0 and lex_n > 0) else None

            op_bias = bool(
                panel_complete
                and c3["significant_bh_0_05"]
                and (c1["significant_bh_0_05"] or c2["significant_bh_0_05"])
            )
            lex_adv = bool(
                panel_complete
                and c4["significant_bh_0_05"]
                and ni_ast["noninferior_at_minus_0_05"]
            )
            sigil_retire = bool(
                panel_complete
                and c4["significant_bh_0_05"]
                and conv_infl_rate is not None
                and lex_infl_rate is not None
                and conv_infl_rate > 0.05
                and lex_infl_rate <= 0.01
            )
            return {
                "confirm_operator_specific_bias": op_bias,
                "confirm_lexical_transparency_advantage": lex_adv,
                "operational_sigil_retirement_triggered": sigil_retire,
                "conventional_a6_primary_inflation_rate": conv_infl_rate,
                "lexical_primary_inflation_rate": lex_infl_rate,
                "lexical_zero_event_one_sided_95_upper_bound": zero_ub95,
            }

        decision_criteria = {
            "root_dir_kind": _eval_criteria("root_dir_kind"),
            "dir_kind": _eval_criteria("dir_kind"),
        }

    report = {
        "experiment": "exp72_stage1_counterbalanced_provenance",
        "notebook_entry": "073",
        "panel_status": panel_status,
        "panel_complete": panel_complete,
        "n_cases": len(case_ids),
        "n_eff": len(case_ids),
        "expected_rows": expected_rows,
        "actual_rows": len(scored),
        "checkpoint_first_16": checkpoint_16,
        "cells": cell_summaries,
        "mappings_pooled_128_descriptive": mapping_pooled_summaries,
        "mappings_primary_n64_confirmatory": mapping_primary_n64_summaries,
        "confirmatory_k4_bh": confirmatory_k4,
        "secondary_analyses": secondary_analyses,
        "decision_criteria": decision_criteria,
    }
    return scored, report


def main() -> None:
    ap = argparse.ArgumentParser(description="Score Exp 72 Stage 1 rows with canonical AST audit + k=4 BH.")
    ap.add_argument("--rows", type=Path, required=True, help="Input rows JSONL from Colab run")
    ap.add_argument("--facts", type=Path, default=HERE / "frozen_facts.jsonl")
    ap.add_argument("--out-scored", type=Path, required=True, help="Output scored rows JSONL")
    ap.add_argument("--out-summary", type=Path, required=True, help="Output summary report JSON")
    args = ap.parse_args()

    facts = load_facts(args.facts)
    rows = [json.loads(ln) for ln in args.rows.read_text(encoding="utf-8").splitlines() if ln.strip()]
    scored, report = analyze(rows, facts)

    args.out_scored.parent.mkdir(parents=True, exist_ok=True)
    args.out_summary.parent.mkdir(parents=True, exist_ok=True)
    args.out_scored.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in scored), encoding="utf-8"
    )
    args.out_summary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Scored {len(scored)}/{report['expected_rows']} rows -> {args.out_summary} "
        f"(panel_status={report['panel_status']})"
    )


if __name__ == "__main__":
    main()
