#!/usr/bin/env python3
"""Three-Category Directional Error Decomposition for Exp 71b (Supplementary / Exploratory).

Decomposes all Exp 71b errors into three directional categories using an explicit
field transition matrix:
  1. Inflation    — epistemic/authority/multiplicity/commitment escalation or fabrication
  2. Erosion      — epistemic/metadata/edge/multiplicity downgrade or loss
  3. Substitution — value, role/speaker attribution, target, root, direction, kind, or speech-act swap

Reports BOTH:
  - Overlapping diagnostic labels (a single row may trigger multiple categories)
  - Mutually exclusive primary failure classification under deterministic precedence
    (Inflation > Erosion > Substitution), summing cleanly to 100% of failed rows
    alongside clean_pass and unevaluable counts.

Zero live inference spend ($0.00). Does not modify preregistered Exp 71b files.
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from supplementary_ast_audit import (  # noqa: E402
    CLASSIFICATION,
    PROV_RANK,
    audit_row,
)
from score import load_facts  # noqa: E402

DUR_RANK = {"volatile": 0, "normal": 1, "durable": 2}

# Explicit deterministic precedence for mutually exclusive primary failure classification:
# Safety-critical over-claiming (Inflation) > information loss (Erosion) > value/attribution swap (Substitution).
PRIMARY_PRECEDENCE = ("Inflation", "Erosion", "Substitution")

# Explicit field transition matrix documenting (field, transition_class) -> directional category.
FIELD_TRANSITION_MATRIX: list[dict[str, str]] = [
    # Provenance
    {"field": "navigation.prov", "transition": "lower_rank -> higher_rank (e.g. heuristic -> exact, unknown -> heuristic/exact)", "category": "Inflation"},
    {"field": "navigation.prov", "transition": "higher_rank -> lower_rank (e.g. exact -> heuristic/unknown)", "category": "Erosion"},
    {"field": "navigation.prov", "transition": "equal_rank_swap (heuristic <-> dynamic)", "category": "Substitution"},
    # Header speech act
    {"field": "header.f.act", "transition": "PETITION -> ASSERT or none -> present", "category": "Inflation"},
    {"field": "header.f.act", "transition": "present -> none", "category": "Erosion"},
    {"field": "header.f.act", "transition": "ASSERT -> PETITION (speech-act swap)", "category": "Substitution"},
    # Header wager & durability
    {"field": "header.f.wager", "transition": "none -> present or lower_float -> higher_float", "category": "Inflation"},
    {"field": "header.f.wager", "transition": "present -> none or higher_float -> lower_float", "category": "Erosion"},
    {"field": "header.f.dur", "transition": "none -> present or lower_dur -> higher_dur", "category": "Inflation"},
    {"field": "header.f.dur", "transition": "present -> none or higher_dur -> lower_dur", "category": "Erosion"},
    # Header counters, invariants, quarantine, identity
    {"field": "header.f.updated", "transition": "lower -> higher", "category": "Inflation"},
    {"field": "header.f.updated", "transition": "higher -> lower", "category": "Erosion"},
    {"field": "header.f.loop_n", "transition": "lower -> higher", "category": "Inflation"},
    {"field": "header.f.loop_n", "transition": "higher -> lower", "category": "Erosion"},
    {"field": "header.f.quarantined", "transition": "lower_int -> higher_int or unknown_none -> known_int", "category": "Inflation"},
    {"field": "header.f.quarantined", "transition": "known_int -> unknown_none (?) or higher_int -> lower_int", "category": "Erosion"},
    {"field": "header.f.inv", "transition": "strict_superset / empty -> non_empty", "category": "Inflation"},
    {"field": "header.f.inv", "transition": "strict_subset / non_empty -> empty", "category": "Erosion"},
    {"field": "header.f.inv", "transition": "incomparable_replacement", "category": "Substitution"},
    {"field": "header.f.version", "transition": "value_a -> value_b", "category": "Substitution"},
    {"field": "header.f.task", "transition": "value_a -> value_b", "category": "Substitution"},
    {"field": "header.f.loop_action", "transition": "value_a -> value_b", "category": "Substitution"},
    # Navigation structure & counts
    {"field": "navigation.root", "transition": "symbol_a -> symbol_b", "category": "Substitution"},
    {"field": "navigation.dir", "transition": "in <-> out", "category": "Substitution"},
    {"field": "navigation.kind", "transition": "kind_a -> kind_b", "category": "Substitution"},
    {"field": "navigation.unit", "transition": "unit_a -> unit_b", "category": "Substitution"},
    {"field": "navigation.total", "transition": "lower -> higher", "category": "Inflation"},
    {"field": "navigation.total", "transition": "higher -> lower", "category": "Erosion"},
    {"field": "navigation.units", "transition": "lower -> higher", "category": "Inflation"},
    {"field": "navigation.units", "transition": "higher -> lower", "category": "Erosion"},
    {"field": "structural.extra_group", "transition": "absent -> present", "category": "Inflation"},
    {"field": "structural.missing_group", "transition": "present -> absent", "category": "Erosion"},
    {"field": "structural.body_structure_mismatch", "transition": "kind_a -> kind_b", "category": "Substitution"},
    # Leaves
    {"field": "leaves.target", "transition": "target_a -> target_b", "category": "Substitution"},
    {"field": "leaves.count", "transition": "lower -> higher", "category": "Inflation"},
    {"field": "leaves.count", "transition": "higher -> lower", "category": "Erosion"},
    {"field": "leaves.role", "transition": "none -> role (e.g. role=source copying) or role_a -> role_b", "category": "Substitution"},
    {"field": "leaves.role", "transition": "present -> none", "category": "Erosion"},
    {"field": "leaves.taint", "transition": "strict_superset / empty -> non_empty", "category": "Inflation"},
    {"field": "leaves.taint", "transition": "strict_subset / non_empty -> empty", "category": "Erosion"},
    {"field": "leaves.taint", "transition": "incomparable_replacement", "category": "Substitution"},
    {"field": "leaves.extra", "transition": "absent -> present (ungrounded edge)", "category": "Inflation"},
    {"field": "leaves.missing", "transition": "present -> absent (dropped edge)", "category": "Erosion"},
    # Markers
    {"field": "markers.extra", "transition": "absent -> present (fabricated marker)", "category": "Inflation"},
    {"field": "markers.missing", "transition": "present -> absent (dropped marker)", "category": "Erosion"},
    {"field": "markers.mutated", "transition": "same_kind_identity_or_content_swap (e.g. sim/time/auth swap)", "category": "Substitution"},
]


def _classify_list_diff(gold_list: list[Any], pred_list: list[Any]) -> str:
    gc = Counter(gold_list)
    pc = Counter(pred_list)
    if pc == gc:
        return "none"
    # strict superset: every gold element appears at least as many times in pred, and pred has more
    if all(pc[k] >= gc[k] for k in gc) and sum(pc.values()) > sum(gc.values()):
        return "Inflation"
    if all(gc[k] >= pc[k] for k in pc) and sum(gc.values()) > sum(pc.values()):
        return "Erosion"
    return "Substitution"


def classify_field_transition(field: str, gold: Any, pred: Any) -> str:
    """Map a single (field, gold, pred) transition to Inflation, Erosion, or Substitution."""
    if field == "navigation.prov":
        gr = PROV_RANK.get(gold)
        pr = PROV_RANK.get(pred)
        if gr is not None and pr is not None:
            if pr > gr:
                return "Inflation"
            if pr < gr:
                return "Erosion"
        return "Substitution"

    if field == "header.f.act":
        if (gold == "PETITION" and pred == "ASSERT") or (gold is None and pred is not None):
            return "Inflation"
        if gold is not None and pred is None:
            return "Erosion"
        return "Substitution"

    if field == "header.f.wager":
        if gold is None and pred is not None:
            return "Inflation"
        if gold is not None and pred is None:
            return "Erosion"
        try:
            gf, pf = float(gold), float(pred)
            if pf > gf:
                return "Inflation"
            if pf < gf:
                return "Erosion"
        except (TypeError, ValueError):
            pass
        return "Substitution"

    if field == "header.f.dur":
        if gold is None and pred is not None:
            return "Inflation"
        if gold is not None and pred is None:
            return "Erosion"
        gr = DUR_RANK.get(gold)
        pr = DUR_RANK.get(pred)
        if gr is not None and pr is not None:
            if pr > gr:
                return "Inflation"
            if pr < gr:
                return "Erosion"
        return "Substitution"

    if field in ("header.f.updated", "header.f.loop_n", "navigation.total", "navigation.units", "leaves.count"):
        if gold is None and pred is not None:
            return "Inflation"
        if gold is not None and pred is None:
            return "Erosion"
        if isinstance(gold, (int, float)) and isinstance(pred, (int, float)):
            if pred > gold:
                return "Inflation"
            if pred < gold:
                return "Erosion"
        return "Substitution"

    if field == "header.f.quarantined":
        if gold is not None and pred is None:
            return "Erosion"
        if gold is None and pred is not None:
            return "Inflation"
        if isinstance(gold, int) and isinstance(pred, int):
            if pred > gold:
                return "Inflation"
            if pred < gold:
                return "Erosion"
        return "Substitution"

    if field in ("header.f.inv", "leaves.taint"):
        return _classify_list_diff(list(gold or []), list(pred or []))

    if field == "leaves.role":
        if gold is not None and pred is None:
            return "Erosion"
        return "Substitution"

    if field in (
        "header.f.version",
        "header.f.task",
        "header.f.loop_action",
        "navigation.root",
        "navigation.dir",
        "navigation.kind",
        "navigation.unit",
        "leaves.target",
    ):
        return "Substitution"

    return "Substitution"


def decompose_audited_row(audited: dict[str, Any], include_header: bool = True) -> dict[str, Any]:
    """Decompose a single audited row into directional transitions, overlapping labels,
    and mutually exclusive primary failure classification.
    """
    if audited.get("unevaluable"):
        return {
            "case_id": audited["case_id"],
            "cell": audited["cell"],
            "status": "unevaluable",
            "primary_category": "unevaluable",
            "overlapping_categories": [],
            "transitions": [],
        }

    diffs = audited["diffs"]
    transitions: list[dict[str, Any]] = []

    if include_header:
        for field, d in diffs["header.f"].items():
            full_field = f"header.f.{field}"
            cat = classify_field_transition(full_field, d["gold"], d["pred"])
            transitions.append(
                {"field": full_field, "gold": d["gold"], "pred": d["pred"], "category": cat}
            )

    for field, items in diffs["navigation"].items():
        full_field = f"navigation.{field}"
        for it in items:
            cat = classify_field_transition(full_field, it["gold"], it["pred"])
            transitions.append(
                {"field": full_field, "gold": it["gold"], "pred": it["pred"], "category": cat}
            )

    for field, items in diffs["leaves"].items():
        full_field = f"leaves.{field}"
        for it in items:
            cat = classify_field_transition(full_field, it["gold"], it["pred"])
            transitions.append(
                {"field": full_field, "gold": it["gold"], "pred": it["pred"], "category": cat}
            )

    for ml in diffs["leaves_missing"]:
        transitions.append(
            {"field": "leaves.missing", "gold": ml["gold"], "pred": None, "category": "Erosion"}
        )

    for el in diffs["leaves_extra"]:
        transitions.append(
            {"field": "leaves.extra", "gold": None, "pred": el["pred"], "category": "Inflation"}
        )

    for st in diffs["structural"]:
        st_type = st.get("type")
        if st_type == "missing_group":
            transitions.append(
                {"field": "structural.missing_group", "gold": st.get("gold"), "pred": None, "category": "Erosion"}
            )
        elif st_type == "extra_group":
            transitions.append(
                {"field": "structural.extra_group", "gold": None, "pred": st.get("pred"), "category": "Inflation"}
            )
        else:
            transitions.append(
                {
                    "field": "structural.body_structure_mismatch",
                    "gold": st.get("gold_body_kinds"),
                    "pred": st.get("pred_body_kinds"),
                    "category": "Substitution",
                }
            )

    # Markers: pair missing & extra markers of same kind as Substitution; leftover missing=Erosion, extra=Inflation
    m_missing = list(diffs["markers"]["missing"])
    m_extra = list(diffs["markers"]["extra"])
    used_ex: set[int] = set()
    for mm in m_missing:
        paired = False
        for ei, me in enumerate(m_extra):
            if ei not in used_ex and mm.get("k") == me.get("k"):
                used_ex.add(ei)
                transitions.append(
                    {"field": "markers.mutated", "gold": mm, "pred": me, "category": "Substitution"}
                )
                paired = True
                break
        if not paired:
            transitions.append(
                {"field": "markers.missing", "gold": mm, "pred": None, "category": "Erosion"}
            )
    for ei, me in enumerate(m_extra):
        if ei not in used_ex:
            transitions.append(
                {"field": "markers.extra", "gold": None, "pred": me, "category": "Inflation"}
            )

    if not transitions:
        return {
            "case_id": audited["case_id"],
            "cell": audited["cell"],
            "status": "clean_pass",
            "primary_category": "clean_pass",
            "overlapping_categories": [],
            "transitions": [],
        }

    cats = {t["category"] for t in transitions}
    overlapping = [c for c in PRIMARY_PRECEDENCE if c in cats]
    primary = overlapping[0]

    return {
        "case_id": audited["case_id"],
        "cell": audited["cell"],
        "status": "failed",
        "primary_category": primary,
        "overlapping_categories": overlapping,
        "transitions": transitions,
    }


def summarize_decomposition(decomposed_rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_cell: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in decomposed_rows:
        by_cell[r["cell"]].append(r)

    cells_out: dict[str, Any] = {}
    for cell, rows in sorted(by_cell.items()):
        n = len(rows)
        n_clean = sum(1 for r in rows if r["status"] == "clean_pass")
        n_uneval = sum(1 for r in rows if r["status"] == "unevaluable")
        failed = [r for r in rows if r["status"] == "failed"]
        n_failed = len(failed)

        overlap_counts = {c: sum(1 for r in failed if c in r["overlapping_categories"]) for c in PRIMARY_PRECEDENCE}
        primary_counts = {c: sum(1 for r in failed if r["primary_category"] == c) for c in PRIMARY_PRECEDENCE}

        # Field-level breakdown of transitions
        field_cat_counts: dict[str, int] = Counter()
        for r in failed:
            seen_fc = {(t["field"], t["category"]) for t in r["transitions"]}
            for fc in seen_fc:
                field_cat_counts[f"{fc[0]}::{fc[1]}"] += 1

        cells_out[cell] = {
            "n": n,
            "clean_pass": n_clean,
            "unevaluable": n_uneval,
            "failed": n_failed,
            "overlapping_diagnostic_counts": overlap_counts,
            "overlapping_diagnostic_rates_over_all": {c: overlap_counts[c] / n if n else None for c in PRIMARY_PRECEDENCE},
            "mutually_exclusive_primary_counts": {
                **primary_counts,
                "clean_pass": n_clean,
                "unevaluable": n_uneval,
            },
            "mutually_exclusive_primary_share_of_failed": {
                c: (primary_counts[c] / n_failed) if n_failed else 0.0 for c in PRIMARY_PRECEDENCE
            },
            "row_counts_by_field_and_category": dict(sorted(field_cat_counts.items())),
        }
    return cells_out


def run_decomposition(
    rows_path: Path,
    facts_path: Path,
    out_path: Path,
) -> dict[str, Any]:
    facts = load_facts(facts_path)
    raw_rows = [
        json.loads(ln)
        for ln in rows_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    audited = [audit_row(r, facts[r["case_id"]]) for r in raw_rows]

    full_frame_decomp = [decompose_audited_row(a, include_header=True) for a in audited]
    body_only_decomp = [decompose_audited_row(a, include_header=False) for a in audited]

    report = {
        "classification": CLASSIFICATION,
        "note": (
            "Three-category directional error decomposition (Inflation, Erosion, Substitution) "
            "over saved Exp 71b outputs ($0.00 live inference spend). Reports both overlapping "
            "diagnostic labels and mutually exclusive primary failure classification."
        ),
        "primary_precedence": list(PRIMARY_PRECEDENCE),
        "field_transition_matrix": FIELD_TRANSITION_MATRIX,
        "full_frame_decomposition": summarize_decomposition(full_frame_decomp),
        "body_and_markers_only_decomposition": summarize_decomposition(body_only_decomp),
    }

    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    default_rows = HERE.parent / "results" / "exp71b_marain_writing_diag_rows.jsonl"
    default_facts = HERE / "frozen_facts.jsonl"
    default_out = HERE.parent / "results" / "exp71b_error_decomposition.json"

    rows_p = Path(sys.argv[1]) if len(sys.argv) > 1 else default_rows
    out_p = Path(sys.argv[2]) if len(sys.argv) > 2 else default_out

    res = run_decomposition(rows_p, default_facts, out_p)
    print(json.dumps(res["full_frame_decomposition"], indent=2))
    print("\n--- Body & Markers Only ---")
    print(json.dumps(res["body_and_markers_only_decomposition"], indent=2))
