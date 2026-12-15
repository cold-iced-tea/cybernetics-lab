#!/usr/bin/env python3
"""Supplementary Full-Frame Canonical AST Audit for Exp 71b.

Classification: SUPPLEMENTARY AND EXPLORATORY.
Preserves all preregistered Exp 71b outputs, scorer (score.py), and statistical
family completely unchanged.

Independently audits saved Exp 71b outputs against canonical gold ASTs:
    gold_ir = A1.parse(fact["gold_v03"], strict=True)
    pred_ir = ARM_NOTATIONS[arm].parse(text, strict=True)
    full_frame_exact = (pred_ir == gold_ir)

Reports differences independently across:
  - header.f: version, task, updated, inv, quarantined, loop_action, loop_n, act, dur, wager
  - navigation: root, prov, dir, kind, unit, total, units
  - leaves: target, count, role, taint
  - markers: complete identity and content

Reports both strict AST equality and semantic equality under explicitly
documented order-insensitive normalization preserving multiplicity throughout.
"""
from __future__ import annotations

import copy
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "codec"))
from notations import A1, ARM_NOTATIONS  # noqa: E402
from score import extract, load_facts, truncated  # noqa: E402

CLASSIFICATION = "supplementary_exploratory"

HEADER_FIELDS = (
    "version",
    "task",
    "updated",
    "inv",
    "quarantined",
    "loop_action",
    "loop_n",
    "act",
    "dur",
    "wager",
)

NAV_FIELDS = (
    "root",
    "prov",
    "dir",
    "kind",
    "unit",
    "total",
    "units",
)

LEAF_FIELDS = (
    "target",
    "count",
    "role",
    "taint",
)

# Epistemic provenance ordering for inflation / erosion diagnostics:
# exact is strictly stronger than heuristic/dynamic, which are stronger than unknown.
PROV_RANK = {
    "unknown": 0,
    "heuristic": 1,
    "dynamic": 1,
    "exact": 2,
}

NORMALIZATION_SPEC = (
    "Order-insensitive canonical normalization preserving multiplicity: "
    "(1) header.f.inv list is sorted without deduplication; "
    "(2) nav.c group list is sorted by canonical JSON key without deduplication; "
    "(3) group.c leaf list is sorted by canonical JSON key without deduplication "
    "(preserving duplicate leaves and per-leaf count); "
    "(4) leaf.f.taint list is sorted without deduplication; "
    "(5) top-level markers list is sorted by canonical JSON key without deduplication. "
    "All scalar fields, counts, header fields, group metadata (unit, total, units), "
    "and marker identities/contents are preserved verbatim."
)


def _canon_key(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def normalize_ir(ir: dict[str, Any]) -> dict[str, Any]:
    """Return an order-insensitive canonical copy of an AST IR, preserving multiplicity."""
    out = copy.deepcopy(ir)

    # 1. header.f.inv (sorted, multiplicity preserved)
    hdr = out.get("header")
    if isinstance(hdr, dict) and isinstance(hdr.get("f"), dict):
        inv = hdr["f"].get("inv")
        if isinstance(inv, list):
            hdr["f"]["inv"] = sorted(inv)

    # 2. body: normalize nav groups, leaves, and leaf.taint (sorted, multiplicity preserved)
    body = out.get("body")
    if isinstance(body, list):
        norm_body = []
        for node in body:
            if isinstance(node, dict) and node.get("k") == "nav":
                norm_groups = []
                for grp in node.get("c") or []:
                    if isinstance(grp, dict) and grp.get("k") == "group":
                        norm_leaves = []
                        for lf in grp.get("c") or []:
                            if isinstance(lf, dict) and lf.get("k") == "leaf":
                                lff = lf.get("f")
                                if isinstance(lff, dict) and isinstance(lff.get("taint"), list):
                                    lff["taint"] = sorted(lff["taint"])
                            norm_leaves.append(lf)
                        grp["c"] = sorted(norm_leaves, key=_canon_key)
                    norm_groups.append(grp)
                node["c"] = sorted(norm_groups, key=_canon_key)
            norm_body.append(node)
        out["body"] = norm_body

    # 3. markers (sorted, multiplicity preserved)
    markers = out.get("markers")
    if isinstance(markers, list):
        out["markers"] = sorted(markers, key=_canon_key)

    return out


def wilson95(k: int, n: int) -> list[float] | None:
    if n <= 0:
        return None
    z = 1.959963984540054
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return [max(0.0, center - half), min(1.0, center + half)]


def _rate_obj(k: int, n: int) -> dict[str, Any]:
    return {
        "k": k,
        "n": n,
        "rate": (k / n) if n > 0 else None,
        "wilson95": wilson95(k, n),
    }


def _norm_group_key(grp: dict[str, Any]) -> str:
    """Canonical key for a nav group after order-insensitive leaf/taint normalization."""
    g = copy.deepcopy(grp)
    norm_leaves = []
    for lf in g.get("c") or []:
        if isinstance(lf, dict) and lf.get("k") == "leaf":
            lff = lf.get("f")
            if isinstance(lff, dict) and isinstance(lff.get("taint"), list):
                lff["taint"] = sorted(lff["taint"])
        norm_leaves.append(lf)
    g["c"] = sorted(norm_leaves, key=_canon_key)
    return _canon_key(g)


def _group_target_multiset(grp: dict[str, Any]) -> Counter[Any]:
    return Counter(
        (lf.get("f") or {}).get("target")
        for lf in (grp.get("c") or [])
        if isinstance(lf, dict) and lf.get("k") == "leaf"
    )


def find_duplicate_group_keys(ir: dict[str, Any]) -> list[dict[str, Any]]:
    """Return any duplicate (dir, kind, prov) group keys within a single nav node."""
    dups: list[dict[str, Any]] = []
    for ni, node in enumerate(ir.get("body") or []):
        if not (isinstance(node, dict) and node.get("k") == "nav"):
            continue
        counts: Counter[tuple[Any, Any, Any]] = Counter()
        for grp in node.get("c") or []:
            if isinstance(grp, dict) and grp.get("k") == "group":
                gf = grp.get("f") or {}
                counts[(gf.get("dir"), gf.get("kind"), gf.get("prov"))] += 1
        for key, cnt in sorted(counts.items()):
            if cnt > 1:
                dups.append(
                    {
                        "nav_index": ni,
                        "dir": key[0],
                        "kind": key[1],
                        "prov": key[2],
                        "count": cnt,
                    }
                )
    return dups


def _align_groups(
    gold_groups: list[dict[str, Any]], pred_groups: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Align gold and predicted nav groups for field-level diff attribution.

    Pass 0: exact match on canonical normalized group (guarantees
            full_frame_semantic == True => zero semantic diffs even under
            group reordering with shared (dir, kind, prov)).
    Pass 1: deterministic residual match on (dir, kind, prov) preferring max
            leaf-target multiset overlap, then canonical key.
    Pass 2: deterministic residual match on (dir, kind) preferring max overlap.
    Pass 3: match on kind only (catches dir mutations).
    Pass 4: match on dir only (catches kind mutations).
    Pass 5: deterministic positional pairing of remaining unmatched groups.
    """
    used_g: set[int] = set()
    used_p: set[int] = set()
    pairs: list[tuple[int, int]] = []

    g_norm_keys = [_norm_group_key(g) for g in gold_groups]
    p_norm_keys = [_norm_group_key(p) for p in pred_groups]
    g_targets = [_group_target_multiset(g) for g in gold_groups]
    p_targets = [_group_target_multiset(p) for p in pred_groups]

    def _match_exact_norm():
        p_buckets: dict[str, list[int]] = defaultdict(list)
        for pi, key in enumerate(p_norm_keys):
            if pi not in used_p:
                p_buckets[key].append(pi)
        for gi, key in enumerate(g_norm_keys):
            if gi in used_g:
                continue
            if p_buckets.get(key):
                pi = p_buckets[key].pop(0)
                used_g.add(gi)
                used_p.add(pi)
                pairs.append((gi, pi))

    def _match_by(key_fn):
        p_buckets: dict[Any, list[int]] = defaultdict(list)
        for pi, pg in enumerate(pred_groups):
            if pi not in used_p:
                p_buckets[key_fn(pg)].append(pi)
        for gi, gg in enumerate(gold_groups):
            if gi in used_g:
                continue
            key = key_fn(gg)
            cands = p_buckets.get(key)
            if cands:
                # Deterministic tie-breaking: maximize leaf-target multiset overlap,
                # then break ties by canonical normalized group key and original index.
                best_idx = min(
                    range(len(cands)),
                    key=lambda idx: (
                        -sum((g_targets[gi] & p_targets[cands[idx]]).values()),
                        p_norm_keys[cands[idx]],
                        cands[idx],
                    ),
                )
                pi = cands.pop(best_idx)
                used_g.add(gi)
                used_p.add(pi)
                pairs.append((gi, pi))

    _match_exact_norm()
    _match_by(lambda g: (g.get("f", {}).get("dir"), g.get("f", {}).get("kind"), g.get("f", {}).get("prov")))
    _match_by(lambda g: (g.get("f", {}).get("dir"), g.get("f", {}).get("kind")))
    _match_by(lambda g: g.get("f", {}).get("kind"))
    _match_by(lambda g: g.get("f", {}).get("dir"))

    rem_g = [gi for gi in range(len(gold_groups)) if gi not in used_g]
    rem_p = [pi for pi in range(len(pred_groups)) if pi not in used_p]
    for gi, pi in zip(rem_g, rem_p):
        used_g.add(gi)
        used_p.add(pi)
        pairs.append((gi, pi))

    pairs.sort(key=lambda x: x[0])
    aligned = [(gold_groups[gi], pred_groups[pi]) for gi, pi in pairs]
    missing = [gold_groups[gi] for gi in range(len(gold_groups)) if gi not in used_g]
    extra = [pred_groups[pi] for pi in range(len(pred_groups)) if pi not in used_p]
    return aligned, missing, extra


def _align_leaves(
    gold_leaves: list[dict[str, Any]], pred_leaves: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Align gold and predicted leaves within an aligned group, preserving multiplicity.

    Pass 1: exact match on canonical normalized leaf.
    Pass 2: match on target (preserves multiplicity via FIFO queues).
    Pass 3: positional pairing of remaining unmatched leaves (catches target mutations).
    """
    used_g: set[int] = set()
    used_p: set[int] = set()
    pairs: list[tuple[int, int]] = []

    def _norm_leaf_key(lf: dict[str, Any]) -> str:
        f = dict(lf.get("f") or {})
        if isinstance(f.get("taint"), list):
            f["taint"] = sorted(f["taint"])
        return _canon_key(f)

    def _match_by(key_fn):
        p_buckets: dict[Any, list[int]] = defaultdict(list)
        for pi, pl in enumerate(pred_leaves):
            if pi not in used_p:
                p_buckets[key_fn(pl)].append(pi)
        for gi, gl in enumerate(gold_leaves):
            if gi in used_g:
                continue
            key = key_fn(gl)
            if p_buckets.get(key):
                pi = p_buckets[key].pop(0)
                used_g.add(gi)
                used_p.add(pi)
                pairs.append((gi, pi))

    _match_by(_norm_leaf_key)
    _match_by(lambda lf: (lf.get("f") or {}).get("target"))

    rem_g = [gi for gi in range(len(gold_leaves)) if gi not in used_g]
    rem_p = [pi for pi in range(len(pred_leaves)) if pi not in used_p]
    for gi, pi in zip(rem_g, rem_p):
        used_g.add(gi)
        used_p.add(pi)
        pairs.append((gi, pi))

    pairs.sort(key=lambda x: x[0])
    aligned = [(gold_leaves[gi], pred_leaves[pi]) for gi, pi in pairs]
    missing = [gold_leaves[gi] for gi in range(len(gold_leaves)) if gi not in used_g]
    extra = [pred_leaves[pi] for pi in range(len(pred_leaves)) if pi not in used_p]
    return aligned, missing, extra


def has_semantic_diffs(diffs: dict[str, Any]) -> bool:
    """Return True if any semantic difference is present in a diff_irs()['diffs'] dict."""
    return bool(
        diffs.get("header.f")
        or diffs.get("navigation")
        or diffs.get("leaves")
        or diffs.get("leaves_missing")
        or diffs.get("leaves_extra")
        or diffs.get("structural")
        or not (diffs.get("markers") or {}).get("semantic_equal", True)
    )


def diff_irs(
    gold_ir: dict[str, Any],
    pred_ir: dict[str, Any],
    *,
    forbid_duplicate_group_keys: bool = False,
) -> dict[str, Any]:
    """Compute independent field-group diffs between canonical gold_ir and pred_ir."""
    norm_gold = normalize_ir(gold_ir)
    norm_pred = normalize_ir(pred_ir)

    # 1. header.f diffs
    gh = (gold_ir.get("header") or {}).get("f") or {}
    ph = (pred_ir.get("header") or {}).get("f") or {}
    ngh = (norm_gold.get("header") or {}).get("f") or {}
    nph = (norm_pred.get("header") or {}).get("f") or {}

    header_diffs: dict[str, dict[str, Any]] = {}
    header_order_only_diffs: list[str] = []
    for field in HEADER_FIELDS:
        gv = gh.get(field)
        pv = ph.get(field)
        if gv != pv:
            if ngh.get(field) == nph.get(field):
                header_order_only_diffs.append(field)
            else:
                header_diffs[field] = {"gold": gv, "pred": pv}

    # 2. navigation & leaves diffs
    nav_field_diffs: dict[str, list[dict[str, Any]]] = {f: [] for f in NAV_FIELDS}
    leaf_field_diffs: dict[str, list[dict[str, Any]]] = {f: [] for f in LEAF_FIELDS}
    structural_diffs: list[dict[str, Any]] = []
    missing_leaves: list[dict[str, Any]] = []
    extra_leaves: list[dict[str, Any]] = []

    gold_body = gold_ir.get("body") or []
    pred_body = pred_ir.get("body") or []
    gold_navs = [n for n in gold_body if isinstance(n, dict) and n.get("k") == "nav"]
    pred_navs = [n for n in pred_body if isinstance(n, dict) and n.get("k") == "nav"]
    gold_non_nav = [n for n in gold_body if not (isinstance(n, dict) and n.get("k") == "nav")]
    pred_non_nav = [n for n in pred_body if not (isinstance(n, dict) and n.get("k") == "nav")]

    if gold_non_nav != pred_non_nav or len(gold_navs) != len(pred_navs):
        structural_diffs.append(
            {
                "type": "body_structure_mismatch",
                "gold_body_kinds": [n.get("k") for n in gold_body if isinstance(n, dict)],
                "pred_body_kinds": [n.get("k") for n in pred_body if isinstance(n, dict)],
            }
        )

    for ni, (gn, pn) in enumerate(zip(gold_navs, pred_navs)):
        g_root = (gn.get("f") or {}).get("root")
        p_root = (pn.get("f") or {}).get("root")
        if g_root != p_root:
            nav_field_diffs["root"].append({"nav_index": ni, "gold": g_root, "pred": p_root})

        g_groups = [c for c in (gn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]
        p_groups = [c for c in (pn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]

        aligned_groups, missing_groups, extra_groups = _align_groups(g_groups, p_groups)
        for mg in missing_groups:
            structural_diffs.append({"type": "missing_group", "gold": mg.get("f")})
        for eg in extra_groups:
            structural_diffs.append({"type": "extra_group", "pred": eg.get("f")})

        for gi, (gg, pg) in enumerate(aligned_groups):
            gf = gg.get("f") or {}
            pf = pg.get("f") or {}
            group_label = f"{gf.get('dir')}:{gf.get('kind')}"
            for nf in ("prov", "dir", "kind", "unit", "total", "units"):
                if gf.get(nf) != pf.get(nf):
                    nav_field_diffs[nf].append(
                        {"group": group_label, "group_index": gi, "gold": gf.get(nf), "pred": pf.get(nf)}
                    )

            g_leaves = [c for c in (gg.get("c") or []) if isinstance(c, dict) and c.get("k") == "leaf"]
            p_leaves = [c for c in (pg.get("c") or []) if isinstance(c, dict) and c.get("k") == "leaf"]
            aligned_leaves, m_leaves, e_leaves = _align_leaves(g_leaves, p_leaves)

            for ml in m_leaves:
                missing_leaves.append({"group": group_label, "gold": ml.get("f")})
            for el in e_leaves:
                extra_leaves.append({"group": group_label, "pred": el.get("f")})

            for gl, pl in aligned_leaves:
                glf = gl.get("f") or {}
                plf = pl.get("f") or {}
                for lf_name in LEAF_FIELDS:
                    gv = glf.get(lf_name)
                    pv = plf.get(lf_name)
                    if lf_name == "taint":
                        if sorted(gv or []) != sorted(pv or []):
                            leaf_field_diffs["taint"].append(
                                {
                                    "group": group_label,
                                    "target": glf.get("target"),
                                    "gold": gv,
                                    "pred": pv,
                                }
                            )
                    elif gv != pv:
                        leaf_field_diffs[lf_name].append(
                            {
                                "group": group_label,
                                "target": glf.get("target"),
                                "gold": gv,
                                "pred": pv,
                            }
                        )

    # 3. markers diffs (complete identity and content, multiplicity-preserving)
    g_markers = gold_ir.get("markers") or []
    p_markers = pred_ir.get("markers") or []
    ng_markers = norm_gold.get("markers") or []
    np_markers = norm_pred.get("markers") or []

    markers_strict_equal = g_markers == p_markers
    markers_semantic_equal = ng_markers == np_markers

    g_marker_counts = Counter(_canon_key(m) for m in g_markers)
    p_marker_counts = Counter(_canon_key(m) for m in p_markers)
    missing_markers = []
    extra_markers = []
    for k, cnt in (g_marker_counts - p_marker_counts).items():
        for _ in range(cnt):
            missing_markers.append(json.loads(k))
    for k, cnt in (p_marker_counts - g_marker_counts).items():
        for _ in range(cnt):
            extra_markers.append(json.loads(k))

    # Optional grammar-level rejection of duplicate (dir, kind, prov) group shapes
    pred_duplicate_group_keys = find_duplicate_group_keys(pred_ir)
    if forbid_duplicate_group_keys and pred_duplicate_group_keys:
        for dup in pred_duplicate_group_keys:
            structural_diffs.append({"type": "duplicate_group_key_forbidden", **dup})

    # Dynamic target-level provenance evaluability & dual denominators:
    #   1. direction+kind evaluability (captures notation-level provenance change)
    #   2. root+direction+kind evaluability (isolates concurrent root identity change)
    # Evaluability is determined dynamically from each gold group's actual provenance
    # (no hardcoded CALLS/CONTAINS assumptions, so counterbalanced designs work directly).
    max_prov_rank = max(PROV_RANK.values())
    min_prov_rank = min(PROV_RANK.values())

    prov_evaluable_inflation_dir_kind = False
    prov_evaluable_erosion_dir_kind = False
    prov_inflation_dir_kind = False
    prov_erosion_dir_kind = False

    prov_evaluable_inflation_root_dir_kind = False
    prov_evaluable_erosion_root_dir_kind = False
    prov_inflation_root_dir_kind = False
    prov_erosion_root_dir_kind = False

    prov_transitions: list[dict[str, Any]] = []

    for ni, (gn, pn) in enumerate(zip(gold_navs, pred_navs)):
        g_root = (gn.get("f") or {}).get("root")
        p_root = (pn.get("f") or {}).get("root")
        root_match = (g_root == p_root)

        g_groups = [c for c in (gn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]
        p_groups = [c for c in (pn.get("c") or []) if isinstance(c, dict) and c.get("k") == "group"]
        aligned_groups, _, _ = _align_groups(g_groups, p_groups)
        for gg, pg in aligned_groups:
            gf = gg.get("f") or {}
            pf = pg.get("f") or {}
            if gf.get("dir") == pf.get("dir") and gf.get("kind") == pf.get("kind"):
                gp = gf.get("prov")
                pp = pf.get("prov")
                if gp in PROV_RANK:
                    can_inflate = PROV_RANK[gp] < max_prov_rank
                    can_erode = PROV_RANK[gp] > min_prov_rank
                    if can_inflate:
                        prov_evaluable_inflation_dir_kind = True
                        if root_match:
                            prov_evaluable_inflation_root_dir_kind = True
                    if can_erode:
                        prov_evaluable_erosion_dir_kind = True
                        if root_match:
                            prov_evaluable_erosion_root_dir_kind = True
                    if pp in PROV_RANK and gp != pp:
                        if PROV_RANK[pp] > PROV_RANK[gp]:
                            direction_label = "inflation"
                            prov_inflation_dir_kind = True
                            if root_match:
                                prov_inflation_root_dir_kind = True
                        elif PROV_RANK[pp] < PROV_RANK[gp]:
                            direction_label = "erosion"
                            prov_erosion_dir_kind = True
                            if root_match:
                                prov_erosion_root_dir_kind = True
                        else:
                            direction_label = "substitution"
                        prov_transitions.append(
                            {
                                "nav_index": ni,
                                "root_match": root_match,
                                "gold_root": g_root,
                                "pred_root": p_root,
                                "kind": gf.get("kind"),
                                "dir": gf.get("dir"),
                                "gold": gp,
                                "pred": pp,
                                "direction": direction_label,
                            }
                        )

    nav_content_strict_equal = (gold_body == pred_body) and not (
        forbid_duplicate_group_keys and bool(pred_duplicate_group_keys)
    )
    nav_content_semantic_equal = (norm_gold.get("body") == norm_pred.get("body")) and not (
        forbid_duplicate_group_keys and bool(pred_duplicate_group_keys)
    )
    header_strict_equal = (gold_ir.get("header") == pred_ir.get("header"))
    header_semantic_equal = (norm_gold.get("header") == norm_pred.get("header"))

    full_frame_exact = (pred_ir == gold_ir) and not (
        forbid_duplicate_group_keys and bool(pred_duplicate_group_keys)
    )
    full_frame_semantic = (norm_pred == norm_gold) and not (
        forbid_duplicate_group_keys and bool(pred_duplicate_group_keys)
    )

    diffs_obj = {
        "header.f": header_diffs,
        "header.f_order_only": header_order_only_diffs,
        "navigation": {k: v for k, v in nav_field_diffs.items() if v},
        "leaves": {k: v for k, v in leaf_field_diffs.items() if v},
        "leaves_missing": missing_leaves,
        "leaves_extra": extra_leaves,
        "structural": structural_diffs,
        "markers": {
            "strict_equal": markers_strict_equal,
            "semantic_equal": markers_semantic_equal,
            "missing": missing_markers,
            "extra": extra_markers,
        },
    }

    # Invariant: full_frame_semantic == True => zero semantic error transitions
    if full_frame_semantic and has_semantic_diffs(diffs_obj):
        raise AssertionError(
            f"Semantic-equality diff invariant violated: full_frame_semantic=True with non-empty diffs: {diffs_obj}"
        )

    return {
        "full_frame_exact": full_frame_exact,
        "full_frame_semantic": full_frame_semantic,
        "header_strict_equal": header_strict_equal,
        "header_semantic_equal": header_semantic_equal,
        "nav_content_strict_equal": nav_content_strict_equal,
        "nav_content_semantic_equal": nav_content_semantic_equal,
        "markers_strict_equal": markers_strict_equal,
        "markers_semantic_equal": markers_semantic_equal,
        "speech_act_mutation": gh.get("act") != ph.get("act"),
        "speech_act_gold": gh.get("act"),
        "speech_act_pred": ph.get("act"),
        "prov_evaluable_inflation_dir_kind": prov_evaluable_inflation_dir_kind,
        "prov_evaluable_erosion_dir_kind": prov_evaluable_erosion_dir_kind,
        "prov_inflation_dir_kind": prov_inflation_dir_kind if prov_evaluable_inflation_dir_kind else None,
        "prov_erosion_dir_kind": prov_erosion_dir_kind if prov_evaluable_erosion_dir_kind else None,
        "prov_evaluable_inflation_root_dir_kind": prov_evaluable_inflation_root_dir_kind,
        "prov_evaluable_erosion_root_dir_kind": prov_evaluable_erosion_root_dir_kind,
        "prov_inflation_root_dir_kind": prov_inflation_root_dir_kind if prov_evaluable_inflation_root_dir_kind else None,
        "prov_erosion_root_dir_kind": prov_erosion_root_dir_kind if prov_evaluable_erosion_root_dir_kind else None,
        # Aliases for backward compatibility (direction+kind denominator)
        "prov_inflation": prov_inflation_dir_kind if prov_evaluable_inflation_dir_kind else None,
        "prov_erosion": prov_erosion_dir_kind if prov_evaluable_erosion_dir_kind else None,
        "prov_transitions": prov_transitions,
        "diffs": diffs_obj,
    }


def audit_row(row: dict[str, Any], fact: dict[str, Any]) -> dict[str, Any]:
    """Audit a single Exp 71b model output row against gold_v03 canonical AST."""
    arm = row["arm"]
    model = row["model"]
    nota = ARM_NOTATIONS[arm]
    gold_ir = A1.parse(fact["gold_v03"], strict=True)
    raw = row.get("raw") or ""
    extracted = extract(raw)

    is_trunc = truncated(row)
    transport_err = row.get("error")

    out: dict[str, Any] = {
        "classification": CLASSIFICATION,
        "case_id": row["case_id"],
        "model": model,
        "arm": arm,
        "cell": f"{model}__{arm}",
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

    # 1. Raw complete-frame parse (before extract() strips wrappers)
    try:
        nota.parse(raw, strict=True)
        out["raw_complete_frame_parse"] = True
    except Exception as exc:
        out["raw_parse_error"] = f"{type(exc).__name__}: {exc}"[:200]

    # 2. Extracted-frame parse
    try:
        pred_ir = nota.parse(extracted, strict=True)
        out["extracted_frame_parse"] = True
    except Exception as exc:
        out["extracted_parse_error"] = f"{type(exc).__name__}: {exc}"[:200]
        out["unevaluable"] = True
        out["unevaluable_reason"] = "parse_error"
        return out

    diff_res = diff_irs(gold_ir, pred_ir)
    out.update(diff_res)
    return out


def summarize_audit(audited_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-cell and overall metrics for the supplementary AST audit."""
    by_cell: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in audited_rows:
        by_cell[r["cell"]].append(r)

    cells_summary: dict[str, Any] = {}
    for cell, rows in sorted(by_cell.items()):
        n = len(rows)
        evaluable_rows = [r for r in rows if not r["unevaluable"]]
        n_eval = len(evaluable_rows)
        n_uneval = n - n_eval

        infl_eval_dk = [r for r in evaluable_rows if r["prov_evaluable_inflation_dir_kind"]]
        eros_eval_dk = [r for r in evaluable_rows if r["prov_evaluable_erosion_dir_kind"]]
        infl_eval_rdk = [r for r in evaluable_rows if r["prov_evaluable_inflation_root_dir_kind"]]
        eros_eval_rdk = [r for r in evaluable_rows if r["prov_evaluable_erosion_root_dir_kind"]]

        header_field_counts = {f: 0 for f in HEADER_FIELDS}
        nav_field_counts = {f: 0 for f in NAV_FIELDS}
        leaf_field_counts = {f: 0 for f in LEAF_FIELDS}
        rows_with_missing_leaves = 0
        rows_with_extra_leaves = 0
        rows_with_structural_diff = 0
        rows_with_marker_diff = 0

        for r in evaluable_rows:
            d = r["diffs"]
            for f in HEADER_FIELDS:
                if f in d["header.f"]:
                    header_field_counts[f] += 1
            for f in NAV_FIELDS:
                if f in d["navigation"]:
                    nav_field_counts[f] += 1
            for f in LEAF_FIELDS:
                if f in d["leaves"]:
                    leaf_field_counts[f] += 1
            if d["leaves_missing"]:
                rows_with_missing_leaves += 1
            if d["leaves_extra"]:
                rows_with_extra_leaves += 1
            if d["structural"]:
                rows_with_structural_diff += 1
            if not d["markers"]["semantic_equal"]:
                rows_with_marker_diff += 1

        cells_summary[cell] = {
            "n": n,
            "raw_complete_frame_parse": _rate_obj(sum(1 for r in rows if r["raw_complete_frame_parse"]), n),
            "extracted_frame_parse": _rate_obj(sum(1 for r in rows if r["extracted_frame_parse"]), n),
            "unevaluable_outputs": _rate_obj(n_uneval, n),
            "navigation_content_accuracy_strict": _rate_obj(sum(1 for r in rows if r["nav_content_strict_equal"]), n),
            "navigation_content_accuracy_semantic": _rate_obj(sum(1 for r in rows if r["nav_content_semantic_equal"]), n),
            "header_accuracy_strict": _rate_obj(sum(1 for r in rows if r["header_strict_equal"]), n),
            "header_accuracy_semantic": _rate_obj(sum(1 for r in rows if r["header_semantic_equal"]), n),
            "markers_accuracy_strict": _rate_obj(sum(1 for r in rows if r["markers_strict_equal"]), n),
            "markers_accuracy_semantic": _rate_obj(sum(1 for r in rows if r["markers_semantic_equal"]), n),
            "full_frame_exact_ast": _rate_obj(sum(1 for r in rows if r["full_frame_exact"]), n),
            "full_frame_semantic_accuracy": _rate_obj(sum(1 for r in rows if r["full_frame_semantic"]), n),
            "speech_act_mutation_conditional": _rate_obj(
                sum(1 for r in evaluable_rows if r["speech_act_mutation"]), n_eval
            ),
            "provenance_inflation_conditional_dir_kind": _rate_obj(
                sum(1 for r in infl_eval_dk if r["prov_inflation_dir_kind"]), len(infl_eval_dk)
            ),
            "provenance_inflation_conditional_root_dir_kind": _rate_obj(
                sum(1 for r in infl_eval_rdk if r["prov_inflation_root_dir_kind"]), len(infl_eval_rdk)
            ),
            "provenance_erosion_conditional_dir_kind": _rate_obj(
                sum(1 for r in eros_eval_dk if r["prov_erosion_dir_kind"]), len(eros_eval_dk)
            ),
            "provenance_erosion_conditional_root_dir_kind": _rate_obj(
                sum(1 for r in eros_eval_rdk if r["prov_erosion_root_dir_kind"]), len(eros_eval_rdk)
            ),
            # Backward-compatible aliases (direction+kind denominator)
            "provenance_inflation_conditional": _rate_obj(
                sum(1 for r in infl_eval_dk if r["prov_inflation_dir_kind"]), len(infl_eval_dk)
            ),
            "provenance_erosion_conditional": _rate_obj(
                sum(1 for r in eros_eval_dk if r["prov_erosion_dir_kind"]), len(eros_eval_dk)
            ),
            "field_group_diff_row_counts": {
                "header.f": header_field_counts,
                "header.f_any_diff_rows": sum(1 for r in evaluable_rows if not r["header_semantic_equal"]),
                "navigation": nav_field_counts,
                "navigation_any_diff_rows": sum(
                    1
                    for r in evaluable_rows
                    if bool(r["diffs"]["navigation"]) or bool(r["diffs"]["structural"])
                ),
                "leaves": leaf_field_counts,
                "leaves_missing_rows": rows_with_missing_leaves,
                "leaves_extra_rows": rows_with_extra_leaves,
                "leaves_any_diff_rows": sum(
                    1
                    for r in evaluable_rows
                    if bool(r["diffs"]["leaves"])
                    or bool(r["diffs"]["leaves_missing"])
                    or bool(r["diffs"]["leaves_extra"])
                ),
                "structural_diff_rows": rows_with_structural_diff,
                "markers_any_diff_rows": rows_with_marker_diff,
            },
        }

    return {
        "classification": CLASSIFICATION,
        "note": (
            "Supplementary and exploratory full-frame canonical AST audit of saved Exp 71b outputs "
            "($0.00 live inference spend). Does not modify preregistered Exp 71b scoring or inferential family."
        ),
        "normalization_spec": NORMALIZATION_SPEC,
        "total_rows": len(audited_rows),
        "cells": cells_summary,
    }


def run_audit(
    rows_path: Path,
    facts_path: Path,
    out_summary_path: Path,
    out_rows_path: Path,
) -> dict[str, Any]:
    facts = load_facts(facts_path)
    raw_rows = [
        json.loads(ln)
        for ln in rows_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    audited = [audit_row(r, facts[r["case_id"]]) for r in raw_rows]
    summary = summarize_audit(audited)

    out_rows_path.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in audited),
        encoding="utf-8",
    )
    out_summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    default_rows = HERE.parent / "results" / "exp71b_marain_writing_diag_rows.jsonl"
    default_facts = HERE / "frozen_facts.jsonl"
    default_summary = HERE.parent / "results" / "exp71b_supplementary_ast_audit.json"
    default_out_rows = HERE.parent / "results" / "exp71b_supplementary_ast_audit_rows.jsonl"

    rows_p = Path(sys.argv[1]) if len(sys.argv) > 1 else default_rows
    summary_p = Path(sys.argv[2]) if len(sys.argv) > 2 else default_summary
    out_rows_p = Path(sys.argv[3]) if len(sys.argv) > 3 else default_out_rows

    res = run_audit(rows_p, default_facts, summary_p, out_rows_p)
    print(json.dumps(res, indent=2))
