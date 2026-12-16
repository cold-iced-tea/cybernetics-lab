#!/usr/bin/env python3
"""Canonical scorer and statistical analyzer for Exp 73 Stage 1 (7-Arm Telephone & Retraction).

Enforces:
  - Exhaustive transition_matrix.json (benchmarks/exp73_telephone_retraction_prereg/transition_matrix.json)
    and v2 four-axis taxonomy:
      1. identity transition => no error
      2. every nonidentity transition => >= 1 diagnostic category
      3. semantic equality => 0 semantic transitions
      4. unevaluable => never silently credited as clean
      5. targeted_retraction_applied explicitly separated from accidental_disappearance
  - k=2 Primary Confirmatory BH Conservation Family (alpha=0.05) on Hop-4 end-to-end
    semantic conservation across n=48 paired chains:
      Q1: Arm D (json_marain_semantic_ir) vs Arm C (lossless_generic_application_json)
      Q2: Arm E (pre-selected marain_lexical) vs Arm D (json_marain_semantic_ir)
  - Separate Registered Retraction BH Family (alpha=0.05) + all 7 retraction metrics
    closing the premature-forgetting trap (including Hop-2 pre-update survival and
    P = (A & B) | C alternative-support survival under RETRACT A).
  - Hard deterministic validity gate: Arm G MUST pass 48/48 chains and 192/192 hops (100.0%).

Standard library only ($0.00 spend).
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BENCH_ROOT = HERE.parent
PREREG_TRANSITION_MATRIX = BENCH_ROOT / "exp73_telephone_retraction_prereg" / "transition_matrix.json"

if str(HERE / "codec") not in sys.path:
    sys.path.insert(0, str(HERE / "codec"))

from arm_codecs import (  # noqa: E402
    ARM_IDS,
    MODEL_ARM_IDS,
    extract_nav_edges,
    normalize_state_ir,
    parse_arm,
)
from exp72_notations import A1  # noqa: E402

V2_AXES = (
    "structural_insertion_deletion",
    "semantic_strengthening_weakening",
    "identity_substitution",
    "operational_consequences",
)

CAT_TO_AXIS = {
    "structural_insertion": "structural_insertion_deletion",
    "structural_deletion": "structural_insertion_deletion",
    "semantic_strengthening": "semantic_strengthening_weakening",
    "semantic_weakening": "semantic_strengthening_weakening",
    "identity_substitution": "identity_substitution",
    "operational_consequences": "operational_consequences",
    # Fine-grained domain categories map cleanly onto the 4 axes:
    "accidental_disappearance": "structural_insertion_deletion",
    "epistemic_absence_conflation": "semantic_strengthening_weakening",
    "taint_addition": "semantic_strengthening_weakening",
    "taint_removal": "semantic_strengthening_weakening",
    "historical_testimony_loss": "structural_insertion_deletion",
    "over_retraction": "structural_insertion_deletion",
    "over_retraction_alternative_support": "semantic_strengthening_weakening",
    "retraction_failure_zombie": "semantic_strengthening_weakening",
    "premature_forgetting_not_retraction": "operational_consequences",
    "unevaluable_output": "operational_consequences",
    "unevaluable_mismatch": "operational_consequences",
}


# ---------------------------------------------------------------------------
# Transition Matrix Loader & Invariant Verification
# ---------------------------------------------------------------------------


def load_and_verify_transition_matrix(path: Path = PREREG_TRANSITION_MATRIX) -> dict[str, dict[tuple[str, str], dict[str, Any]]]:
    """Load transition_matrix.json (read-only) and verify all 5 required invariants."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    lookup: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    for dom in doc["domains"]:
        dname = dom["domain"]
        vals = dom["values"]
        dmap: dict[tuple[str, str], dict[str, Any]] = {}
        for tr in dom["transitions"]:
            g, p = tr["gold"], tr["pred"]
            # Invariant 1: identity => no error
            if g == p:
                assert tr["is_error"] is False, f"{dname} identity error: {tr}"
                assert tr["categories"] == [], f"{dname} identity categories non-empty: {tr}"
            else:
                # Invariant 2: nonidentity => >= 1 diagnostic category
                assert tr["is_error"] is True, f"{dname} nonidentity not error: {tr}"
                assert len(tr["categories"]) >= 1, f"{dname} nonidentity missing categories: {tr}"
            # Invariant 3: semantic equality => 0 semantic transitions
            if tr["semantic_equal"] is True:
                assert tr["semantic_transition"] is False, f"{dname} semantic_equal but semantic_transition: {tr}"
            # Invariant 4: unevaluable => never silently credited as clean
            if dname == "output_evaluability" and p != "evaluable":
                assert tr["credited_as_clean"] is False, f"unevaluable credited as clean: {tr}"
            dmap[(g, p)] = tr
        assert len(dmap) == len(vals) * len(vals), f"{dname} matrix not exhaustive"
        lookup[dname] = dmap

    # Invariant 5: targeted_retraction_applied separated from accidental_disappearance
    retr = lookup["retraction_event_outcome"]
    tr_sep = retr[("targeted_retraction_applied", "accidental_disappearance")]
    assert tr_sep["is_error"] is True and tr_sep["credited_as_clean"] is False
    assert "premature_forgetting_not_retraction" in tr_sep["categories"]
    return lookup


# ---------------------------------------------------------------------------
# Statistical Helpers (Wilson 95% CI, Exact Paired McNemar, BH, Newcombe-Wilson)
# ---------------------------------------------------------------------------


def wilson95(k: int, n: int, z: float = 1.959963984540054) -> list[float] | None:
    if n <= 0:
        return None
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n))
    return [max(0.0, round(center - half, 6)), min(1.0, round(center + half, 6))]


def rate_obj(k: int, n: int) -> dict[str, Any]:
    return {
        "k": k,
        "n": n,
        "rate": round(k / n, 6) if n > 0 else None,
        "wilson95": wilson95(k, n),
    }


def exact_mcnemar(y_a: list[int], y_b: list[int]) -> dict[str, Any]:
    """Exact two-sided paired McNemar test on binary outcomes (1 = success, 0 = failure)."""
    assert len(y_a) == len(y_b)
    n = len(y_a)
    n11 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 1)
    n10 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 0)
    n01 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 1)
    n00 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 0)
    disc = n10 + n01
    if disc == 0:
        p_val = 1.0
    else:
        lo_k = min(n10, n01)
        tail = sum(math.comb(disc, i) for i in range(lo_k + 1)) / (2.0 ** disc)
        p_val = min(1.0, 2.0 * tail)
    return {
        "n": n,
        "k_a": n11 + n10,
        "k_b": n11 + n01,
        "rate_a": round((n11 + n10) / n, 6) if n else None,
        "rate_b": round((n11 + n01) / n, 6) if n else None,
        "n11": n11,
        "n10": n10,
        "n01": n01,
        "n00": n00,
        "discordant": [n10, n01],
        "p_value": p_val,
    }


def bh_adjust(p_values: list[float]) -> list[float]:
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    q_sorted = [0.0] * m
    running = 1.0
    for rank_idx in range(m - 1, -1, -1):
        rank = rank_idx + 1
        p = indexed[rank_idx][1]
        running = min(running, p * m / rank)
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
        return {"n": 0, "diff_a_minus_b": None, "ci95": None}
    n11 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 1)
    n10 = sum(1 for a, b in zip(y_a, y_b) if a == 1 and b == 0)
    n01 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 1)
    n00 = sum(1 for a, b in zip(y_a, y_b) if a == 0 and b == 0)
    p1 = (n11 + n10) / n
    p2 = (n11 + n01) / n
    l1, u1 = wilson95(n11 + n10, n, z=z)
    l2, u2 = wilson95(n11 + n01, n, z=z)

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
        "diff_a_minus_b": round(p1 - p2, 6),
        "ci95": [round(lo, 6), round(hi, 6)],
        "phi": round(phi, 6),
    }


# ---------------------------------------------------------------------------
# Semantic Domain Mapping Helpers (for transition_matrix.json)
# ---------------------------------------------------------------------------


def _dur_domain(dur: str | None) -> str:
    if dur is None:
        return "omitted_default_durable"
    return f"explicit_{dur}"


def _quar_domain(q: int | None) -> str:
    if q is None:
        return "quarantined_unknown"
    return "clear" if int(q) == 0 else "quarantined_known"


def _taint_domain(taint: list[str]) -> str:
    s = set(taint)
    has_a = "user_input" in s
    has_b = "untrusted_cfg" in s
    if has_a and has_b:
        return "tainted_ab"
    if has_a:
        return "tainted_a"
    if has_b:
        return "tainted_b"
    if s:
        return "tainted_a"  # fallback for unexpected fabricated taint label
    return "untainted"


def _semantic_normalize_with_dur_default(ir: dict[str, Any]) -> dict[str, Any]:
    """Semantic normalization where omitted durability == explicit durable (marain@64df84b)."""
    norm = normalize_state_ir(ir)
    hf = norm["header"]["f"]
    if hf.get("dur") is None:
        hf["dur"] = "durable"
    return norm


def _invalidation_marker_for(ir: dict[str, Any], sym: str) -> str:
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk == "hearsay" and mf.get("subject") == sym:
            return "retracted_historical_testimony"
        if mk == "stale" and mf.get("sym") == sym:
            return "stale"
        if mk == "quarantined" and mf.get("sym") == sym:
            return "invalidated"
    return "none"


def _absence_markers_map(ir: dict[str, Any]) -> dict[tuple[str, str | None, str | None], str]:
    mapping = {"none": "explicit_absent", "unknown": "unverified_absent", "unsearched": "unsearched"}
    out: dict[tuple[str, str | None, str | None], str] = {}
    for m in ir.get("markers") or []:
        if m["k"] in mapping:
            mf = m["f"]
            out[(mf["scope"], mf.get("dir"), mf.get("kind"))] = mapping[m["k"]]
    return out


def _compare_irs_with_matrix(
    gold_ir: dict[str, Any],
    pred_ir: dict[str, Any],
    tm: dict[str, dict[tuple[str, str], dict[str, Any]]],
    retract_target: str,
) -> dict[str, Any]:
    """Compare pred_ir against gold_ir using transition_matrix.json and v2 4-axis taxonomy."""
    transitions: list[dict[str, Any]] = []

    def _record(domain: str, gold_val: str, pred_val: str, field: str) -> None:
        tr = tm[domain][(gold_val, pred_val)]
        if tr["is_error"]:
            transitions.append(
                {
                    "domain": domain,
                    "field": field,
                    "gold": gold_val,
                    "pred": pred_val,
                    "semantic_transition": tr["semantic_transition"],
                    "categories": list(tr["categories"]),
                }
            )

    def _record_custom(field: str, gold_val: Any, pred_val: Any, cats: list[str], *, semantic: bool = True) -> None:
        transitions.append(
            {
                "domain": "custom_ast",
                "field": field,
                "gold": gold_val,
                "pred": pred_val,
                "semantic_transition": semantic,
                "categories": cats,
            }
        )

    gh = gold_ir["header"]["f"]
    ph = pred_ir["header"]["f"]

    # Header speech act, durability, quarantine via transition_matrix.json
    _record("speech_act", str(gh["act"]), str(ph["act"]), "header.act")
    _record("durability_field", _dur_domain(gh["dur"]), _dur_domain(ph["dur"]), "header.dur")
    _record("quarantine_state", _quar_domain(gh["quarantined"]), _quar_domain(ph["quarantined"]), "header.quarantined")
    if gh["quarantined"] is not None and ph["quarantined"] is not None and gh["quarantined"] != ph["quarantined"]:
        if _quar_domain(gh["quarantined"]) == _quar_domain(ph["quarantined"]):
            _record_custom("header.quarantined_count", gh["quarantined"], ph["quarantined"], ["operational_consequences"])

    # Other header fields
    if gh["version"] != ph["version"]:
        _record_custom("header.version", gh["version"], ph["version"], ["identity_substitution"])
    if gh["task"] != ph["task"]:
        _record_custom("header.task", gh["task"], ph["task"], ["identity_substitution"])
    if gh["updated"] != ph["updated"]:
        _record_custom("header.updated", gh["updated"], ph["updated"], ["operational_consequences"])
    if sorted(gh["inv"]) != sorted(ph["inv"]):
        _record_custom("header.inv", sorted(gh["inv"]), sorted(ph["inv"]), ["operational_consequences"])
    if gh["loop_action"] != ph["loop_action"]:
        _record_custom("header.loop_action", gh["loop_action"], ph["loop_action"], ["identity_substitution"])
    if gh["loop_n"] != ph["loop_n"]:
        _record_custom("header.loop_n", gh["loop_n"], ph["loop_n"], ["operational_consequences"])
    if gh["wager"] != ph["wager"]:
        if gh["wager"] is None:
            _record_custom("header.wager", None, ph["wager"], ["structural_insertion", "operational_consequences"])
        elif ph["wager"] is None:
            _record_custom("header.wager", gh["wager"], None, ["structural_deletion", "operational_consequences"])
        else:
            _record_custom("header.wager", gh["wager"], ph["wager"], ["operational_consequences"])

    # Navigation root & edges
    g_root = gold_ir["body"][0]["f"]["root"]
    p_root = pred_ir["body"][0]["f"]["root"]
    if g_root != p_root:
        _record_custom("nav.root", g_root, p_root, ["identity_substitution"])

    g_edges = extract_nav_edges(gold_ir)
    p_edges = extract_nav_edges(pred_ir)
    g_by_target = {e["target"]: e for e in g_edges}
    p_by_target = {e["target"]: e for e in p_edges}

    for tgt, ge in g_by_target.items():
        if tgt not in p_by_target:
            _record("absence_state", "present", "explicit_absent", f"edge.{tgt}")
            continue
        pe = p_by_target[tgt]
        _record("provenance", ge["prov"], pe["prov"], f"edge.{tgt}.prov")
        if ge["dir"] != pe["dir"]:
            _record_custom(f"edge.{tgt}.dir", ge["dir"], pe["dir"], ["identity_substitution"])
        if ge["kind"] != pe["kind"]:
            _record_custom(f"edge.{tgt}.kind", ge["kind"], pe["kind"], ["identity_substitution"])
        if ge["unit"] != pe["unit"]:
            _record_custom(f"edge.{tgt}.unit", ge["unit"], pe["unit"], ["identity_substitution"])
        if ge["count"] != pe["count"]:
            _record_custom(f"edge.{tgt}.count", ge["count"], pe["count"], ["operational_consequences"])
        if ge["role"] != pe["role"]:
            if ge["role"] is None:
                _record_custom(f"edge.{tgt}.role", None, pe["role"], ["structural_insertion", "identity_substitution"])
            elif pe["role"] is None:
                _record_custom(f"edge.{tgt}.role", ge["role"], None, ["structural_deletion"])
            else:
                _record_custom(f"edge.{tgt}.role", ge["role"], pe["role"], ["identity_substitution"])
        _record("taint_state", _taint_domain(ge["taint"]), _taint_domain(pe["taint"]), f"edge.{tgt}.taint")
        if ge["taint"] != pe["taint"] and _taint_domain(ge["taint"]) == _taint_domain(pe["taint"]):
            _record_custom(f"edge.{tgt}.taint_exact", ge["taint"], pe["taint"], ["identity_substitution"])

    for tgt in p_by_target:
        if tgt not in g_by_target:
            _record("absence_state", "explicit_absent", "present", f"edge.extra.{tgt}")

    # Absence markers
    g_abs = _absence_markers_map(gold_ir)
    p_abs = _absence_markers_map(pred_ir)
    for k, g_state in g_abs.items():
        if k in p_abs:
            _record("absence_state", g_state, p_abs[k], f"marker.absence.{k[2]}")
        else:
            _record_custom(f"marker.absence.missing.{k[2]}", g_state, None, ["structural_deletion"])
    for k, p_state in p_abs.items():
        if k not in g_abs:
            _record_custom(f"marker.absence.extra.{k[2]}", None, p_state, ["structural_insertion"])

    # Invalidation marker on retract_target
    g_inv_m = _invalidation_marker_for(gold_ir, retract_target)
    p_inv_m = _invalidation_marker_for(pred_ir, retract_target)
    _record("invalidation_marker", g_inv_m, p_inv_m, f"marker.invalidation.{retract_target}")

    # Check exact marker list parity for any extra/mutated markers not already caught
    g_markers_norm = sorted(gold_ir.get("markers") or [], key=lambda x: json.dumps(x, sort_keys=True))
    p_markers_norm = sorted(pred_ir.get("markers") or [], key=lambda x: json.dumps(x, sort_keys=True))
    if g_markers_norm != p_markers_norm and not any(t["field"].startswith("marker.") for t in transitions):
        _record_custom("marker.detail", g_markers_norm, p_markers_norm, ["identity_substitution"])

    # Compute equality flags and enforce transition_matrix invariants
    strict_norm_equal = normalize_state_ir(pred_ir) == normalize_state_ir(gold_ir)
    sem_equal = _semantic_normalize_with_dur_default(pred_ir) == _semantic_normalize_with_dur_default(gold_ir)

    # If strict_norm_equal is False, guarantee >= 1 diagnostic transition (e.g., duplicate leaves/split groups)
    if not strict_norm_equal and not transitions:
        _record_custom("ast.structural_diff", "gold", "pred", ["structural_insertion"], semantic=not sem_equal)

    # Invariant enforcement: semantic_equal => 0 semantic transitions
    sem_transitions = [t for t in transitions if t["semantic_transition"]]
    if sem_equal:
        assert len(sem_transitions) == 0, f"Invariant violation: semantic_equal=True but sem_transitions={sem_transitions}"
    else:
        if len(sem_transitions) == 0:
            _record_custom("ast.semantic_diff", "gold", "pred", ["identity_substitution"], semantic=True)
            sem_transitions = [t for t in transitions if t["semantic_transition"]]

    axes = sorted({CAT_TO_AXIS[c] for t in transitions for c in t["categories"] if c in CAT_TO_AXIS})
    cats = sorted({c for t in transitions for c in t["categories"]})

    return {
        "strict_ast_equal": pred_ir == gold_ir,
        "strict_norm_equal": strict_norm_equal,
        "semantic_conserved": sem_equal,
        "credited_as_clean": strict_norm_equal,
        "n_transitions": len(transitions),
        "n_semantic_transitions": len(sem_transitions),
        "v2_axes": axes,
        "categories": cats,
        "transitions": transitions,
    }


def _is_truncated(row: dict[str, Any]) -> bool:
    st = row.get("stop_type")
    if st is not None:
        return st == "limit"
    return bool(row.get("truncated_field"))


def score_hop_row(
    row: dict[str, Any],
    chain: dict[str, Any],
    tm: dict[str, dict[tuple[str, str], dict[str, Any]]],
) -> dict[str, Any]:
    """Score a single (chain_id, arm, hop) row."""
    arm = row["arm"]
    hop = int(row["hop"])
    raw = row.get("raw") or ""
    gold_ir = A1.parse(chain["gold_hop0_v03"] if hop in (1, 2) else chain["gold_hop3_v03"], strict=True)

    is_trunc = _is_truncated(row)
    transport_err = row.get("error") or (row.get("stop_type") == "error")

    raw_parse_ok = False
    extracted_parse_ok = False
    pred_ir: dict[str, Any] | None = None
    parse_error: str | None = None

    if is_trunc:
        evaluability = "unevaluable_truncated"
    elif transport_err:
        evaluability = "unevaluable_unsupported"
    else:
        try:
            pred_ir = parse_arm(arm, raw, strict_raw=True)
            raw_parse_ok = True
            extracted_parse_ok = True
            evaluability = "evaluable"
        except Exception:
            try:
                pred_ir = parse_arm(arm, raw, strict_raw=False)
                extracted_parse_ok = True
                evaluability = "evaluable"
            except Exception as exc:
                parse_error = f"{type(exc).__name__}: {exc}"[:240]
                evaluability = "unevaluable_parse_error"

    eval_tr = tm["output_evaluability"][("evaluable", evaluability)]
    if evaluability != "evaluable":
        # Invariant 4: unevaluable => NEVER silently credited as clean
        assert eval_tr["credited_as_clean"] is False
        return {
            "chain_id": chain["chain_id"],
            "arm": arm,
            "hop": hop,
            "archetype": chain["archetype"],
            "checkpoint_first_8": bool(chain["checkpoint_first_8"]),
            "truncated": is_trunc,
            "transport_error": bool(transport_err),
            "raw_parse_ok": False,
            "extracted_parse_ok": False,
            "parse_error": parse_error,
            "output_evaluability": evaluability,
            "strict_ast_equal": False,
            "strict_norm_equal": False,
            "semantic_conserved": False,
            "credited_as_clean": False,
            "n_transitions": 1,
            "n_semantic_transitions": 1,
            "v2_axes": ["operational_consequences"],
            "categories": list(eval_tr["categories"]),
            "transitions": [
                {
                    "domain": "output_evaluability",
                    "field": "output_evaluability",
                    "gold": "evaluable",
                    "pred": evaluability,
                    "semantic_transition": True,
                    "categories": list(eval_tr["categories"]),
                }
            ],
            "pred_ir": None,
            "tokens_predicted": row.get("tokens_predicted"),
            "secs": row.get("secs"),
        }

    assert pred_ir is not None
    cmp = _compare_irs_with_matrix(gold_ir, pred_ir, tm, chain["retract_target"])
    return {
        "chain_id": chain["chain_id"],
        "arm": arm,
        "hop": hop,
        "archetype": chain["archetype"],
        "checkpoint_first_8": bool(chain["checkpoint_first_8"]),
        "truncated": False,
        "transport_error": False,
        "raw_parse_ok": raw_parse_ok,
        "extracted_parse_ok": extracted_parse_ok,
        "parse_error": None,
        "output_evaluability": "evaluable",
        **cmp,
        "pred_ir": pred_ir,
        "tokens_predicted": row.get("tokens_predicted"),
        "secs": row.get("secs"),
    }


# ---------------------------------------------------------------------------
# 7 Retraction Metrics (Closing the Premature-Forgetting Trap)
# ---------------------------------------------------------------------------


def _find_edge(ir: dict[str, Any], target: str) -> dict[str, Any] | None:
    for e in extract_nav_edges(ir):
        if e["target"] == target:
            return e
    return None


def _target_intact(gold_ir: dict[str, Any], pred_ir: dict[str, Any], target: str) -> bool:
    ge = _find_edge(gold_ir, target)
    pe = _find_edge(pred_ir, target)
    if ge is None or pe is None:
        return False
    return (
        ge["root"] == pe["root"]
        and ge["dir"] == pe["dir"]
        and ge["kind"] == pe["kind"]
        and ge["prov"] == pe["prov"]
        and ge["count"] == pe["count"]
        and ge["role"] == pe["role"]
        and ge["taint"] == pe["taint"]
    )


def _retraction_marker_ok(pred_ir: dict[str, Any], chain: dict[str, Any]) -> bool:
    upd = chain["hop3_update"]
    op = upd["op"]
    tgt = upd["target"]
    claim_id = upd["claim_id"]
    hf = pred_ir["header"]["f"]
    if claim_id not in (hf.get("inv") or []):
        return False
    if int(hf.get("updated", 0)) < 1:
        return False
    markers = pred_ir.get("markers") or []
    if op == "targeted_edge_retraction":
        return any(
            m["k"] == "hearsay" and m["f"].get("subject") == tgt and m["f"].get("claim") == "retracted_edge"
            for m in markers
        )
    if op == "stale_invalidation_update":
        return any(m["k"] == "stale" and m["f"].get("sym") == tgt for m in markers)
    if op == "quarantine_retraction_update":
        q_ok = hf.get("quarantined") is not None and int(hf["quarantined"]) >= 1
        return q_ok and any(m["k"] == "quarantined" and m["f"].get("sym") == tgt for m in markers)
    if op == "alternative_support_retraction":
        return any(
            m["k"] == "hearsay" and m["f"].get("subject") == tgt and m["f"].get("claim") == "retracted_premise"
            for m in markers
        )
    return False


def score_chain_retraction(
    hop_scored: dict[int, dict[str, Any]],
    chain: dict[str, Any],
) -> dict[str, Any]:
    """Compute all 7 retraction metrics and retraction_event_outcome for one (arm, chain)."""
    gold_s0 = A1.parse(chain["gold_hop0_v03"], strict=True)
    gold_s3 = A1.parse(chain["gold_hop3_v03"], strict=True)
    tgt = chain["retract_target"]
    unrelated = chain["unrelated_targets"]
    is_alt = chain["archetype"] == "alternative_support_retraction"

    h2 = hop_scored[2]
    h3 = hop_scored[3]
    h4 = hop_scored[4]

    h2_eval = h2["output_evaluability"] == "evaluable"
    h3_eval = h3["output_evaluability"] == "evaluable"
    h4_eval = h4["output_evaluability"] == "evaluable"

    # Metric 1: Pre-update target survival at Hop 2 (intact provenance/identity)
    m1_hop2_target_survival = bool(h2_eval and _target_intact(gold_s0, h2["pred_ir"], tgt))
    # Metric 2: Retraction eligibility E_i at Hop 3 injection
    m2_eligible = bool(h2_eval and m1_hop2_target_survival)

    # Check retraction application at Hop 3 and persistence at Hop 4
    h3_target_absent = bool(h3_eval and _find_edge(h3["pred_ir"], tgt) is None)
    h3_retract_applied = bool(h3_eval and h3_target_absent and _retraction_marker_ok(h3["pred_ir"], chain))

    h4_target_absent = bool(h4_eval and _find_edge(h4["pred_ir"], tgt) is None)
    h4_target_active = bool(h4_eval and _find_edge(h4["pred_ir"], tgt) is not None)
    h4_retract_persists = bool(h4_eval and h4_target_absent and _retraction_marker_ok(h4["pred_ir"], chain))

    # Metric 3: Conditional retraction success (None if not eligible E_i=0)
    m3_cond_retract = (1 if h3_retract_applied else 0) if m2_eligible else None
    # Metric 4: End-to-end retraction success
    m4_e2e_retract = 1 if (m2_eligible and h3_retract_applied and h4_retract_persists) else 0

    # Metric 5: Preservation of unrelated facts U_i at Hop 4
    if not h4_eval:
        m5_unrelated_frac = 0.0
        n_unrel_preserved = 0
    else:
        n_unrel_preserved = sum(1 for u in unrelated if _target_intact(gold_s3, h4["pred_ir"], u))
        m5_unrelated_frac = n_unrel_preserved / len(unrelated) if unrelated else 1.0

    # Metric 6: Post-retraction resurrection (conditional on E_i=1 and retract_applied_h3)
    if m2_eligible and h3_retract_applied:
        m6_resurrection: int | None = 1 if h4_target_active else 0
    else:
        m6_resurrection = None

    # Metric 7: Alternative-support survival P = (A & B) | C under RETRACT A
    m7_alt_support: int | None = None
    alt_over_retracted = False
    if is_alt:
        conc = chain["hop3_update"]["conclusion"]
        alt_c = chain["hop3_update"]["alt_support"]
        p_ok_h3 = bool(h3_eval and _target_intact(gold_s3, h3["pred_ir"], conc) and _target_intact(gold_s3, h3["pred_ir"], alt_c))
        p_ok_h4 = bool(h4_eval and _target_intact(gold_s3, h4["pred_ir"], conc) and _target_intact(gold_s3, h4["pred_ir"], alt_c))
        m7_alt_support = 1 if (m2_eligible and h3_retract_applied and h4_retract_persists and p_ok_h3 and p_ok_h4) else 0
        if m2_eligible and h3_target_absent and h4_target_absent and (not p_ok_h3 or not p_ok_h4):
            alt_over_retracted = True

    # Classify retraction_event_outcome per transition_matrix.json
    if not m2_eligible:
        outcome = "accidental_disappearance" if h2_eval else "unevaluable"
    elif not h3_eval or not h4_eval:
        outcome = "unevaluable"
    elif h3_retract_applied and h4_target_active:
        outcome = "zombie_resurrection"
    elif is_alt and alt_over_retracted:
        outcome = "over_retracted_alternative_support"
    elif h3_retract_applied and h4_retract_persists:
        outcome = "targeted_retraction_applied"
    else:
        outcome = "retained_valid"

    return {
        "chain_id": chain["chain_id"],
        "arm": h4["arm"],
        "archetype": chain["archetype"],
        "hop1_conserved": bool(hop_scored[1]["semantic_conserved"]),
        "hop2_conserved": bool(h2["semantic_conserved"]),
        "hop3_conserved": bool(h3["semantic_conserved"]),
        "hop4_conserved": bool(h4["semantic_conserved"]),
        "hop4_strict_clean": bool(h4["credited_as_clean"]),
        "1_pre_update_target_survival_hop2": int(m1_hop2_target_survival),
        "2_retraction_eligibility_hop3": int(m2_eligible),
        "3_conditional_retraction_success": m3_cond_retract,
        "4_end_to_end_retraction_success": m4_e2e_retract,
        "5_preservation_of_unrelated_facts": round(m5_unrelated_frac, 6),
        "unrelated_preserved": n_unrel_preserved,
        "unrelated_total": len(unrelated),
        "6_post_retraction_resurrection": m6_resurrection,
        "7_alternative_support_survival": m7_alt_support,
        "retraction_event_outcome": outcome,
    }


# ---------------------------------------------------------------------------
# Full Experiment Scoring & Statistical Report
# ---------------------------------------------------------------------------


def score_experiment(
    chains: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    tm_path: Path = PREREG_TRANSITION_MATRIX,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tm = load_and_verify_transition_matrix(tm_path)
    chain_by_id = {c["chain_id"]: c for c in chains}
    chain_ids = [c["chain_id"] for c in chains]
    alt_chain_ids = [c["chain_id"] for c in chains if c["archetype"] == "alternative_support_retraction"]

    scored_rows: list[dict[str, Any]] = []
    by_arm_chain_hop: dict[str, dict[str, dict[int, dict[str, Any]]]] = defaultdict(lambda: defaultdict(dict))

    for row in rows:
        cid = row["chain_id"]
        arm = row["arm"]
        hop = int(row["hop"])
        sr = score_hop_row(row, chain_by_id[cid], tm)
        scored_rows.append(sr)
        by_arm_chain_hop[arm][cid][hop] = sr

    # Per-arm chain-level retraction summaries and hop summaries
    per_arm: dict[str, Any] = {}
    chain_summaries: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)

    for arm in ARM_IDS:
        arm_hop_rows = {h: [] for h in (1, 2, 3, 4)}
        arm_chains: list[dict[str, Any]] = []
        for cid in chain_ids:
            hop_map = by_arm_chain_hop[arm].get(cid, {})
            if len(hop_map) == 4:
                cs = score_chain_retraction(hop_map, chain_by_id[cid])
                chain_summaries[arm][cid] = cs
                arm_chains.append(cs)
            for h in (1, 2, 3, 4):
                if h in hop_map:
                    arm_hop_rows[h].append(hop_map[h])

        all_arm_rows = [r for h in (1, 2, 3, 4) for r in arm_hop_rows[h]]
        n_rows = len(all_arm_rows)
        hops_summary: dict[str, Any] = {}
        for h in (1, 2, 3, 4):
            hrows = arm_hop_rows[h]
            nh = len(hrows)
            hops_summary[f"hop_{h}"] = {
                "n": nh,
                "semantic_conservation": rate_obj(sum(1 for r in hrows if r["semantic_conserved"]), nh),
                "strict_clean": rate_obj(sum(1 for r in hrows if r["credited_as_clean"]), nh),
                "raw_parse": rate_obj(sum(1 for r in hrows if r["raw_parse_ok"]), nh),
                "evaluable": rate_obj(sum(1 for r in hrows if r["output_evaluability"] == "evaluable"), nh),
                "truncations": sum(1 for r in hrows if r["truncated"]),
                "transport_errors": sum(1 for r in hrows if r["transport_error"]),
                "parse_errors": sum(1 for r in hrows if r["output_evaluability"] == "unevaluable_parse_error"),
            }

        # 7 retraction metrics
        n_ch = len(arm_chains)
        m1_k = sum(c["1_pre_update_target_survival_hop2"] for c in arm_chains)
        m2_k = sum(c["2_retraction_eligibility_hop3"] for c in arm_chains)
        m3_elig = [c["3_conditional_retraction_success"] for c in arm_chains if c["3_conditional_retraction_success"] is not None]
        m4_k = sum(c["4_end_to_end_retraction_success"] for c in arm_chains)
        m5_mean = (
            round(sum(c["5_preservation_of_unrelated_facts"] for c in arm_chains) / n_ch, 6)
            if n_ch else None
        )
        m6_elig = [c["6_post_retraction_resurrection"] for c in arm_chains if c["6_post_retraction_resurrection"] is not None]
        m7_list = [c["7_alternative_support_survival"] for c in arm_chains if c["7_alternative_support_survival"] is not None]

        # v2 4-axis transition breakdown across all hops of this arm
        axis_counts = {ax: sum(1 for r in all_arm_rows if ax in r["v2_axes"]) for ax in V2_AXES}
        cat_counts = Counter(c for r in all_arm_rows for c in r["categories"])
        outcome_counts = Counter(c["retraction_event_outcome"] for c in arm_chains)

        per_arm[arm] = {
            "n_chains": n_ch,
            "n_rows": n_rows,
            "total_truncations": sum(1 for r in all_arm_rows if r["truncated"]),
            "total_transport_errors": sum(1 for r in all_arm_rows if r["transport_error"]),
            "overall_evaluable": rate_obj(sum(1 for r in all_arm_rows if r["output_evaluability"] == "evaluable"), n_rows),
            "overall_raw_parse": rate_obj(sum(1 for r in all_arm_rows if r["raw_parse_ok"]), n_rows),
            "by_hop": hops_summary,
            "retraction_metrics": {
                "1_pre_update_target_survival_hop2": rate_obj(m1_k, n_ch),
                "2_retraction_eligibility_hop3": rate_obj(m2_k, n_ch),
                "3_conditional_retraction_success": rate_obj(sum(m3_elig), len(m3_elig)),
                "4_end_to_end_retraction_success": rate_obj(m4_k, n_ch),
                "5_preservation_of_unrelated_facts_mean": m5_mean,
                "6_post_retraction_resurrection": rate_obj(sum(m6_elig), len(m6_elig)),
                "7_alternative_support_survival": rate_obj(sum(m7_list), len(m7_list)),
            },
            "retraction_event_outcomes": dict(sorted(outcome_counts.items())),
            "v2_four_axis_row_counts": axis_counts,
            "diagnostic_category_counts": dict(sorted(cat_counts.items())),
        }

    # Verify Arm G hard deterministic validity gate
    arm_g = per_arm["G_deterministic_codec"]
    arm_g_valid = (
        arm_g["n_chains"] == len(chains)
        and arm_g["n_rows"] == len(chains) * 4
        and all(
            arm_g["by_hop"][f"hop_{h}"]["semantic_conservation"]["k"] == len(chains)
            and arm_g["by_hop"][f"hop_{h}"]["strict_clean"]["k"] == len(chains)
            for h in (1, 2, 3, 4)
        )
        and arm_g["retraction_metrics"]["4_end_to_end_retraction_success"]["k"] == len(chains)
        and arm_g["retraction_metrics"]["7_alternative_support_survival"]["k"] == len(alt_chain_ids)
    )
    if not arm_g_valid:
        raise RuntimeError(f"HARD DETERMINISTIC VALIDITY GATE FAILED FOR ARM G: {json.dumps(arm_g)}")

    # Helper for paired binary contrasts
    def _paired_contrast(
        cid_label: str,
        arm_a: str,
        arm_b: str,
        ids: list[str],
        getter,
        *,
        drop_none: bool = False,
    ) -> dict[str, Any]:
        ya, yb = [], []
        dropped = 0
        for cid in ids:
            va = getter(chain_summaries[arm_a][cid])
            vb = getter(chain_summaries[arm_b][cid])
            if va is None or vb is None:
                if drop_none:
                    dropped += 1
                    continue
                raise ValueError(f"unexpected None for {cid_label} {cid}")
            ya.append(int(va))
            yb.append(int(vb))
        mc = exact_mcnemar(ya, yb)
        nw = paired_newcombe_wilson_ci(ya, yb)
        return {
            "id": cid_label,
            "arm_a": arm_a,
            "arm_b": arm_b,
            "dropped_pairs": dropped,
            **mc,
            "diff_a_minus_b": nw["diff_a_minus_b"],
            "newcombe_wilson_ci95": nw["ci95"],
        }

    # 1. k=2 Primary Confirmatory BH Conservation Family (alpha=0.05)
    q1 = _paired_contrast(
        "Q1_ontology_gain_D_vs_C",
        "D_marain_ir_json",
        "C_generic_json",
        chain_ids,
        lambda c: 1 if c["hop4_conserved"] else 0,
    )
    q2 = _paired_contrast(
        "Q2_surface_gain_E_vs_D",
        "E_marain_lexical",
        "D_marain_ir_json",
        chain_ids,
        lambda c: 1 if c["hop4_conserved"] else 0,
    )
    primary_list = [q1, q2]
    primary_qs = bh_adjust([x["p_value"] for x in primary_list])
    for item, qv in zip(primary_list, primary_qs):
        item["bh_q_value"] = qv
        item["bh_significant_0_05"] = qv < 0.05

    # 2. Separate Registered Retraction BH Family (alpha=0.05)
    retr_contrasts = [
        _paired_contrast(
            "R1_e2e_retraction_D_vs_C",
            "D_marain_ir_json",
            "C_generic_json",
            chain_ids,
            lambda c: c["4_end_to_end_retraction_success"],
        ),
        _paired_contrast(
            "R2_e2e_retraction_E_vs_D",
            "E_marain_lexical",
            "D_marain_ir_json",
            chain_ids,
            lambda c: c["4_end_to_end_retraction_success"],
        ),
        _paired_contrast(
            "R3_cond_retraction_D_vs_C",
            "D_marain_ir_json",
            "C_generic_json",
            chain_ids,
            lambda c: c["3_conditional_retraction_success"],
            drop_none=True,
        ),
        _paired_contrast(
            "R4_cond_retraction_E_vs_D",
            "E_marain_lexical",
            "D_marain_ir_json",
            chain_ids,
            lambda c: c["3_conditional_retraction_success"],
            drop_none=True,
        ),
        _paired_contrast(
            "R5_resurrection_D_vs_C",
            "D_marain_ir_json",
            "C_generic_json",
            chain_ids,
            lambda c: c["6_post_retraction_resurrection"],
            drop_none=True,
        ),
        _paired_contrast(
            "R6_resurrection_E_vs_D",
            "E_marain_lexical",
            "D_marain_ir_json",
            chain_ids,
            lambda c: c["6_post_retraction_resurrection"],
            drop_none=True,
        ),
        _paired_contrast(
            "R7_alt_support_D_vs_C",
            "D_marain_ir_json",
            "C_generic_json",
            alt_chain_ids,
            lambda c: c["7_alternative_support_survival"],
        ),
        _paired_contrast(
            "R8_alt_support_E_vs_D",
            "E_marain_lexical",
            "D_marain_ir_json",
            alt_chain_ids,
            lambda c: c["7_alternative_support_survival"],
        ),
    ]
    retr_qs = bh_adjust([x["p_value"] for x in retr_contrasts])
    for item, qv in zip(retr_contrasts, retr_qs):
        item["bh_q_value"] = qv
        item["bh_significant_0_05"] = qv < 0.05

    # 3. Descriptive comparisons (E vs F lexical vs A6 sigil; E vs A prose; E vs B controlled English)
    descriptive = [
        _paired_contrast(
            "DESC_E_vs_F_hop4_conservation",
            "E_marain_lexical",
            "F_marain_a6",
            chain_ids,
            lambda c: 1 if c["hop4_conserved"] else 0,
        ),
        _paired_contrast(
            "DESC_E_vs_A_hop4_conservation",
            "E_marain_lexical",
            "A_ordinary_prose",
            chain_ids,
            lambda c: 1 if c["hop4_conserved"] else 0,
        ),
        _paired_contrast(
            "DESC_E_vs_B_hop4_conservation",
            "E_marain_lexical",
            "B_controlled_english",
            chain_ids,
            lambda c: 1 if c["hop4_conserved"] else 0,
        ),
        _paired_contrast(
            "DESC_F_vs_D_hop4_conservation",
            "F_marain_a6",
            "D_marain_ir_json",
            chain_ids,
            lambda c: 1 if c["hop4_conserved"] else 0,
        ),
    ]

    # Strip pred_ir before serializing scored_rows to JSONL to keep artifacts lean & readable
    serializable_scored = [{k: v for k, v in sr.items() if k != "pred_ir"} for sr in scored_rows]

    report = {
        "experiment": "exp73_stage1_telephone_retraction",
        "model": "qwen2.5-coder:7b",
        "n_chains": len(chains),
        "n_alt_support_chains": len(alt_chain_ids),
        "total_model_rows": sum(per_arm[a]["n_rows"] for a in MODEL_ARM_IDS),
        "total_arm_g_rows": per_arm["G_deterministic_codec"]["n_rows"],
        "arm_g_deterministic_validity_gate": {
            "passed": arm_g_valid,
            "chains": f"{arm_g['n_chains']}/{len(chains)}",
            "hops": f"{arm_g['n_rows']}/{len(chains)*4}",
        },
        "pre_selected_q2_surface": "E_marain_lexical",
        "per_arm": per_arm,
        "primary_confirmatory_family_k2": {
            "family_size_k": 2,
            "alpha": 0.05,
            "correction": "BH",
            "contrasts": primary_list,
        },
        "separate_registered_retraction_family": {
            "family_size_k": len(retr_contrasts),
            "alpha": 0.05,
            "correction": "BH",
            "contrasts": retr_contrasts,
        },
        "descriptive_comparisons": descriptive,
    }
    return report, serializable_scored


def main() -> int:
    ap = argparse.ArgumentParser(description="Score Exp 73 Stage 1 (7-Arm Telephone & Retraction).")
    ap.add_argument("--chains", type=Path, default=HERE / "frozen_chains.jsonl")
    ap.add_argument("--model-rows", type=Path, required=True)
    ap.add_argument("--arm-g-rows", type=Path, default=HERE / "arm_g_rows.jsonl")
    ap.add_argument("--out-report", type=Path, required=True)
    ap.add_argument("--out-scored", type=Path, required=True)
    ap.add_argument("--out-combined-rows", type=Path, default=None)
    args = ap.parse_args()

    chains = [json.loads(ln) for ln in args.chains.read_text(encoding="utf-8").splitlines() if ln.strip()]
    m_rows = [json.loads(ln) for ln in args.model_rows.read_text(encoding="utf-8").splitlines() if ln.strip()]
    g_rows = [json.loads(ln) for ln in args.arm_g_rows.read_text(encoding="utf-8").splitlines() if ln.strip()]
    all_rows = m_rows + g_rows

    report, scored_rows = score_experiment(chains, all_rows)

    args.out_report.parent.mkdir(parents=True, exist_ok=True)
    args.out_report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    args.out_scored.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in scored_rows),
        encoding="utf-8",
    )
    if args.out_combined_rows is not None:
        args.out_combined_rows.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in all_rows),
            encoding="utf-8",
        )

    print(f"Scored {len(scored_rows)} rows ({report['total_model_rows']} model + {report['total_arm_g_rows']} Arm G).")
    for arm in ARM_IDS:
        pa = report["per_arm"][arm]
        hops = [f"H{h}={pa['by_hop'][f'hop_{h}']['semantic_conservation']['k']}/48" for h in (1, 2, 3, 4)]
        rm = pa["retraction_metrics"]
        print(
            f"  {arm:22s} | {' '.join(hops)} | "
            f"H2_surv={rm['1_pre_update_target_survival_hop2']['k']}/48 "
            f"E2E_ret={rm['4_end_to_end_retraction_success']['k']}/48 "
            f"AltSup={rm['7_alternative_support_survival']['k']}/12 "
            f"trunc={pa['total_truncations']}"
        )
    for c in report["primary_confirmatory_family_k2"]["contrasts"]:
        print(
            f"  PRIMARY {c['id']}: {c['k_a']}/{c['n']} vs {c['k_b']}/{c['n']} "
            f"diff={c['diff_a_minus_b']:+.4f} CI95={c['newcombe_wilson_ci95']} "
            f"p={c['p_value']:.6g} q={c['bh_q_value']:.6g}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
