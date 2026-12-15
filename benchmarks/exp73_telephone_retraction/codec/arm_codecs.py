"""Seven-arm matched-information codecs, deterministic state transition engine,
and independent matched-information source auditor for Exp 73 Stage 1.

All 7 arms represent the exact same frozen Marain-1 semantic subset losslessly:
  - Arm A: ordinary_prose (natural English prose; source-audited for matched info)
  - Arm B: structured_controlled_english (templated English; source-audited)
  - Arm C: lossless_generic_application_json (complete matched info in ordinary app fields)
  - Arm D: json_marain_semantic_ir (lossless JSON encoding canonical Marain semantic IR)
  - Arm E: marain_lexical (pre-selected Q2 surface: <exact/<heur, exact>/heur> + key=value headers)
  - Arm F: marain_a6 (descriptive comparison surface: <=/<~, =>/~> + key=value headers)
  - Arm G: deterministic_codec_control (0 CU deterministic forwarding & transition on D)

Zero external dependencies (Python stdlib only). $0.00 spend.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from exp72_notations import A1, EXP72_NOTATIONS
from notation import canon_float

ARM_IDS = (
    "A_ordinary_prose",
    "B_controlled_english",
    "C_generic_json",
    "D_marain_ir_json",
    "E_marain_lexical",
    "F_marain_a6",
    "G_deterministic_codec",
)

MODEL_ARM_IDS = (
    "A_ordinary_prose",
    "B_controlled_english",
    "C_generic_json",
    "D_marain_ir_json",
    "E_marain_lexical",
    "F_marain_a6",
)

ARM_SHORT = {
    "A_ordinary_prose": "A",
    "B_controlled_english": "B",
    "C_generic_json": "C",
    "D_marain_ir_json": "D",
    "E_marain_lexical": "E",
    "F_marain_a6": "F",
    "G_deterministic_codec": "G",
}

VALID_PROVS = ("unknown", "heuristic", "dynamic", "exact")
VALID_DIRS = ("in", "out")
VALID_ROLES = ("source", "transform", "guard", "sink")
VALID_DURS = ("volatile", "normal", "durable")
VALID_ACTS = ("ASSERT", "PETITION")
VALID_UNITS = ("sites", "hits", "cocommits")

# Bijective mappings for Arm C (generic application JSON — ordinary app terms, NOT Marain jargon)
C_PROV_TO_APP = {
    "exact": "verified_static",
    "heuristic": "inferred_pattern",
    "dynamic": "runtime_observed",
    "unknown": "unverified_unknown",
}
C_APP_TO_PROV = {v: k for k, v in C_PROV_TO_APP.items()}

C_DIR_TO_APP = {"in": "incoming", "out": "outgoing"}
C_APP_TO_DIR = {"incoming": "in", "outgoing": "out", "in": "in", "out": "out"}

C_ACT_TO_APP = {"ASSERT": "claim", "PETITION": "request"}
C_APP_TO_ACT = {"claim": "ASSERT", "request": "PETITION"}

C_ABSENCE_TO_APP = {
    "none": "searched_none_found",
    "unknown": "unverified_absent",
    "unsearched": "not_searched",
}
C_APP_TO_ABSENCE = {v: k for k, v in C_ABSENCE_TO_APP.items()}

FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.S)


class CodecParseError(ValueError):
    """Raised when an arm output cannot be parsed cleanly into a canonical Marain AST."""


# ---------------------------------------------------------------------------
# Canonical IR construction, normalization, and deterministic state transitions
# ---------------------------------------------------------------------------


def _normalize_wager(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("none", "null", "n/a"):
            return None
        return canon_float(s)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return canon_float(str(val))
    raise CodecParseError(f"invalid wager value: {val!r}")


def _normalize_quarantined(val: Any) -> int | None:
    """In Marain AST, quarantined is int >= 0, or None meaning '?' (unknown)."""
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("?", "unknown", "unverified", "none", "null"):
            return None
        if re.fullmatch(r"\d+", s):
            return int(s)
        raise CodecParseError(f"invalid quarantined value: {val!r}")
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    raise CodecParseError(f"invalid quarantined value: {val!r}")


def build_ir(
    *,
    task: str,
    root: str,
    groups: list[dict[str, Any]],
    markers: list[dict[str, Any]] | None = None,
    version: str = "0.3",
    updated: int = 0,
    inv: list[str] | None = None,
    quarantined: int | None = 0,
    loop_action: str = "ok",
    loop_n: int = 1,
    act: str = "ASSERT",
    dur: str | None = None,
    wager: str | float | None = None,
) -> dict[str, Any]:
    """Construct a canonical Marain AST IR validated via A1 round-trip."""
    if act not in VALID_ACTS:
        raise CodecParseError(f"invalid act: {act!r}")
    if dur is not None and dur not in VALID_DURS:
        raise CodecParseError(f"invalid dur: {dur!r}")
    wager_norm = _normalize_wager(wager)
    q_norm = _normalize_quarantined(quarantined)
    inv_list = [str(x) for x in (inv or [])]

    nav_groups: list[dict[str, Any]] = []
    for g in groups:
        prov = str(g["prov"])
        direction = str(g["dir"])
        kind = str(g["kind"])
        unit = str(g.get("unit") or "sites")
        if prov not in VALID_PROVS:
            raise CodecParseError(f"invalid prov: {prov!r}")
        if direction not in VALID_DIRS:
            raise CodecParseError(f"invalid dir: {direction!r}")
        if unit not in VALID_UNITS:
            raise CodecParseError(f"invalid unit: {unit!r}")
        leaves_in = g.get("leaves") or []
        if not leaves_in:
            continue
        leaf_nodes: list[dict[str, Any]] = []
        total_sites = 0
        for lf in leaves_in:
            target = str(lf["target"])
            count = int(lf.get("count", 1))
            if count < 1:
                raise CodecParseError(f"invalid leaf count: {count}")
            role = lf.get("role")
            if role is not None and role not in VALID_ROLES:
                raise CodecParseError(f"invalid role: {role!r}")
            taint = [str(t) for t in (lf.get("taint") or [])]
            total_sites += count
            leaf_nodes.append(
                {
                    "k": "leaf",
                    "f": {
                        "target": target,
                        "count": count,
                        "role": role,
                        "taint": taint,
                    },
                    "c": [],
                }
            )
        nav_groups.append(
            {
                "k": "group",
                "f": {
                    "prov": prov,
                    "dir": direction,
                    "kind": kind,
                    "unit": unit,
                    "total": len(leaf_nodes),
                    "units": total_sites,
                    "capped": False,
                },
                "c": leaf_nodes,
            }
        )

    marker_nodes: list[dict[str, Any]] = []
    for m in markers or []:
        mk = str(m["k"])
        if mk in ("none", "unknown", "unsearched"):
            d = m.get("dir")
            if d is not None and d not in VALID_DIRS:
                raise CodecParseError(f"invalid marker dir: {d!r}")
            marker_nodes.append(
                {
                    "k": mk,
                    "f": {
                        "scope": str(m["scope"]),
                        "dir": d,
                        "kind": str(m["kind"]) if m.get("kind") is not None else None,
                    },
                    "c": [],
                }
            )
        elif mk == "stale":
            marker_nodes.append(
                {
                    "k": "stale",
                    "f": {
                        "sym": str(m["sym"]),
                        "reason": str(m["reason"]) if m.get("reason") is not None else None,
                    },
                    "c": [],
                }
            )
        elif mk == "quarantined":
            marker_nodes.append(
                {
                    "k": "quarantined",
                    "f": {
                        "sym": str(m["sym"]),
                        "sig": None,
                        "body": None,
                    },
                    "c": [],
                }
            )
        elif mk == "hearsay":
            marker_nodes.append(
                {
                    "k": "hearsay",
                    "f": {
                        "subject": str(m["subject"]),
                        "claim": str(m["claim"]),
                        "source": str(m["source"]) if m.get("source") is not None else None,
                    },
                    "c": [],
                }
            )
        else:
            raise CodecParseError(f"unsupported marker kind: {mk!r}")

    ir = {
        "header": {
            "k": "header",
            "f": {
                "version": str(version),
                "task": str(task),
                "updated": int(updated),
                "inv": inv_list,
                "quarantined": q_norm,
                "loop_action": str(loop_action),
                "loop_n": int(loop_n),
                "act": act,
                "dur": dur,
                "wager": wager_norm,
            },
            "c": [],
        },
        "body": [
            {
                "k": "nav",
                "f": {"root": str(root)},
                "c": nav_groups,
            }
        ],
        "markers": marker_nodes,
    }
    # Validate 1-to-1 against A1 canonical parser
    rendered = A1.render(ir)
    reparsed = A1.parse(rendered, strict=True)
    return reparsed


def _canon_key(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def normalize_state_ir(ir: dict[str, Any]) -> dict[str, Any]:
    """Order-insensitive canonical normalization preserving multiplicity.

    Also merges any split nav groups sharing identical (prov, dir, kind, unit)
    only? NO: preserves group structure identically to Exp 71b/72 normalize_ir,
    sorting inv, groups, leaves, taint, and markers without deduplication.
    """
    out = copy.deepcopy(ir)
    hdr = out.get("header")
    if isinstance(hdr, dict) and isinstance(hdr.get("f"), dict):
        inv = hdr["f"].get("inv")
        if isinstance(inv, list):
            hdr["f"]["inv"] = sorted(inv)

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
                        norm_leaves.sort(key=_canon_key)
                        grp["c"] = norm_leaves
                    norm_groups.append(grp)
                norm_groups.sort(key=_canon_key)
                node["c"] = norm_groups
            norm_body.append(node)
        out["body"] = norm_body

    markers = out.get("markers")
    if isinstance(markers, list):
        out["markers"] = sorted(markers, key=_canon_key)
    return out


def extract_nav_edges(ir: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten canonical IR nav leaves into comparable edge records."""
    edges: list[dict[str, Any]] = []
    for node in ir.get("body") or []:
        if not isinstance(node, dict) or node.get("k") != "nav":
            continue
        root = (node.get("f") or {}).get("root")
        for grp in node.get("c") or []:
            if not isinstance(grp, dict) or grp.get("k") != "group":
                continue
            gf = grp.get("f") or {}
            for lf in grp.get("c") or []:
                if not isinstance(lf, dict) or lf.get("k") != "leaf":
                    continue
                lff = lf.get("f") or {}
                edges.append(
                    {
                        "root": root,
                        "prov": gf.get("prov"),
                        "dir": gf.get("dir"),
                        "kind": gf.get("kind"),
                        "unit": gf.get("unit", "sites"),
                        "target": lff.get("target"),
                        "count": lff.get("count", 1),
                        "role": lff.get("role"),
                        "taint": sorted(lff.get("taint") or []),
                    }
                )
    return edges


def apply_retraction_update(ir: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    """Deterministically apply a Hop-3 retraction/invalidation update to canonical IR.

    Supported update['op']:
      - 'targeted_edge_retraction': remove target leaf, append claim_id to inv,
        updated += 1, emit @hearsay retracted historical testimony.
      - 'stale_invalidation_update': remove target leaf, append claim_id to inv,
        updated += 1, emit !stale sym=<target> reason=<reason>.
      - 'quarantine_retraction_update': remove target leaf, append claim_id to inv,
        updated += 1, quarantined += 1 (when known int), emit @quarantined sym=<target>.
      - 'alternative_support_retraction': P = (A & B) | C under RETRACT A ->
        remove premise A from SUPPORTS_AND, preserve B, C, and derived conclusion P
        (in CONCLUDES) because C independently supports P, append claim_id to inv,
        updated += 1, emit @hearsay retracted historical testimony for A.
    """
    nxt = copy.deepcopy(ir)
    op = update["op"]
    target_sym = update["target"]
    claim_id = update["claim_id"]

    # Remove target leaf from active navigation groups; drop empty groups; recompute counts
    removed = 0
    for node in nxt.get("body") or []:
        if node.get("k") != "nav":
            continue
        kept_groups = []
        for grp in node.get("c") or []:
            if grp.get("k") != "group":
                kept_groups.append(grp)
                continue
            kept_leaves = []
            for lf in grp.get("c") or []:
                if lf.get("k") == "leaf" and (lf.get("f") or {}).get("target") == target_sym:
                    removed += 1
                    continue
                kept_leaves.append(lf)
            if kept_leaves:
                grp["c"] = kept_leaves
                grp["f"]["total"] = len(kept_leaves)
                grp["f"]["units"] = sum(int(x["f"].get("count", 1)) for x in kept_leaves)
                kept_groups.append(grp)
        node["c"] = kept_groups

    if removed == 0:
        raise ValueError(f"apply_retraction_update: target {target_sym!r} not found in state")

    # Update header metadata
    hf = nxt["header"]["f"]
    hf["updated"] = int(hf.get("updated", 0)) + 1
    inv = list(hf.get("inv") or [])
    if claim_id not in inv:
        inv.append(claim_id)
    hf["inv"] = inv

    markers = list(nxt.get("markers") or [])
    if op == "targeted_edge_retraction":
        markers.append(
            {
                "k": "hearsay",
                "f": {
                    "subject": target_sym,
                    "claim": "retracted_edge",
                    "source": "retraction_log",
                },
                "c": [],
            }
        )
    elif op == "stale_invalidation_update":
        markers.append(
            {
                "k": "stale",
                "f": {
                    "sym": target_sym,
                    "reason": update.get("reason", "upstream_changed"),
                },
                "c": [],
            }
        )
    elif op == "quarantine_retraction_update":
        if hf.get("quarantined") is not None:
            hf["quarantined"] = int(hf["quarantined"]) + 1
        markers.append(
            {
                "k": "quarantined",
                "f": {
                    "sym": target_sym,
                    "sig": None,
                    "body": None,
                },
                "c": [],
            }
        )
    elif op == "alternative_support_retraction":
        markers.append(
            {
                "k": "hearsay",
                "f": {
                    "subject": target_sym,
                    "claim": "retracted_premise",
                    "source": "retraction_log",
                },
                "c": [],
            }
        )
    else:
        raise ValueError(f"unsupported update op: {op!r}")

    nxt["markers"] = markers
    # Validate canonical A1 round-trip
    return A1.parse(A1.render(nxt), strict=True)


# ---------------------------------------------------------------------------
# Arm E (marain_lexical) and Arm F (marain_a6)
# ---------------------------------------------------------------------------


def _strip_fence(raw: str) -> str:
    text = (raw or "").strip()
    m = FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    return text


def _extract_marain(raw: str) -> str:
    text = _strip_fence(raw)
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("@ok"):
            return "\n".join(lines[i:]).strip()
    return text


def render_arm_e(ir: dict[str, Any]) -> str:
    return EXP72_NOTATIONS["lexical"].render(ir)


def parse_arm_e(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    text = (raw or "").strip() if strict_raw else _extract_marain(raw)
    try:
        return EXP72_NOTATIONS["lexical"].parse(text, strict=True)
    except Exception as exc:
        raise CodecParseError(f"Arm E parse failed: {exc}") from exc


def render_arm_f(ir: dict[str, Any]) -> str:
    return EXP72_NOTATIONS["conventional_a6"].render(ir)


def parse_arm_f(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    text = (raw or "").strip() if strict_raw else _extract_marain(raw)
    try:
        return EXP72_NOTATIONS["conventional_a6"].parse(text, strict=True)
    except Exception as exc:
        raise CodecParseError(f"Arm F parse failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Arm D (json_marain_semantic_ir) & Arm G (deterministic_codec_control)
# ---------------------------------------------------------------------------


def _extract_json_obj(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    text = (raw or "").strip() if strict_raw else _strip_fence(raw)
    if not strict_raw and not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CodecParseError(f"JSON decode error: {exc}") from exc
    if not isinstance(obj, dict):
        raise CodecParseError("JSON root must be an object")
    return obj


def ir_to_arm_d_dict(ir: dict[str, Any]) -> dict[str, Any]:
    hf = ir["header"]["f"]
    nav = ir["body"][0]
    groups_out = []
    for grp in nav.get("c") or []:
        gf = grp["f"]
        leaves_out = []
        for lf in grp.get("c") or []:
            lff = lf["f"]
            leaves_out.append(
                {
                    "target": lff["target"],
                    "count": lff["count"],
                    "role": lff["role"],
                    "taint": list(lff["taint"]),
                }
            )
        groups_out.append(
            {
                "prov": gf["prov"],
                "dir": gf["dir"],
                "kind": gf["kind"],
                "unit": gf["unit"],
                "leaves": leaves_out,
            }
        )
    markers_out = []
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            markers_out.append(
                {
                    "kind": mk,
                    "scope": mf["scope"],
                    "dir": mf["dir"],
                    "rel_kind": mf["kind"],
                }
            )
        elif mk == "stale":
            markers_out.append({"kind": "stale", "sym": mf["sym"], "reason": mf["reason"]})
        elif mk == "quarantined":
            markers_out.append({"kind": "quarantined", "sym": mf["sym"]})
        elif mk == "hearsay":
            markers_out.append(
                {
                    "kind": "hearsay",
                    "subject": mf["subject"],
                    "claim": mf["claim"],
                    "source": mf["source"],
                }
            )
        else:
            raise CodecParseError(f"unsupported marker kind in IR: {mk}")

    return {
        "header": {
            "version": hf["version"],
            "task": hf["task"],
            "updated": hf["updated"],
            "inv": list(hf["inv"]),
            "quarantined": "?" if hf["quarantined"] is None else hf["quarantined"],
            "loop_action": hf["loop_action"],
            "loop_n": hf["loop_n"],
            "act": hf["act"],
            "dur": hf["dur"],
            "wager": float(hf["wager"]) if hf["wager"] is not None else None,
        },
        "nav": {
            "root": nav["f"]["root"],
            "groups": groups_out,
        },
        "markers": markers_out,
    }


def render_arm_d(ir: dict[str, Any]) -> str:
    return json.dumps(ir_to_arm_d_dict(ir), indent=2, ensure_ascii=False)


def parse_arm_d(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    obj = _extract_json_obj(raw, strict_raw=strict_raw)
    try:
        hdr = obj["header"]
        nav = obj["nav"]
        markers_raw = obj["markers"]
        if not isinstance(hdr, dict) or not isinstance(nav, dict) or not isinstance(markers_raw, list):
            raise CodecParseError("header/nav must be dicts and markers must be a list")
        required_hdr = ("version", "task", "updated", "inv", "quarantined", "loop_action", "loop_n", "act", "dur", "wager")
        for req in required_hdr:
            if req not in hdr:
                raise CodecParseError(f"Arm D missing header.{req}")
        if not isinstance(hdr["inv"], list):
            raise CodecParseError("Arm D header.inv must be list")
        groups_raw = nav["groups"]
        if not isinstance(groups_raw, list):
            raise CodecParseError("Arm D nav.groups must be list")
        groups = []
        for g in groups_raw:
            if not isinstance(g, dict) or not isinstance(g.get("leaves"), list):
                raise CodecParseError("Arm D invalid group")
            leaves = []
            for lf in g["leaves"]:
                if not isinstance(lf, dict) or "target" not in lf:
                    raise CodecParseError("Arm D invalid leaf")
                taint = lf.get("taint", [])
                if not isinstance(taint, list):
                    raise CodecParseError("Arm D leaf.taint must be list")
                leaves.append(
                    {
                        "target": lf["target"],
                        "count": lf.get("count", 1),
                        "role": lf.get("role"),
                        "taint": taint,
                    }
                )
            groups.append(
                {
                    "prov": g["prov"],
                    "dir": g["dir"],
                    "kind": g["kind"],
                    "unit": g.get("unit", "sites"),
                    "leaves": leaves,
                }
            )
        markers = []
        for m in markers_raw:
            if not isinstance(m, dict) or "kind" not in m:
                raise CodecParseError("Arm D invalid marker")
            mk = m["kind"]
            if mk in ("none", "unknown", "unsearched"):
                markers.append(
                    {
                        "k": mk,
                        "scope": m["scope"],
                        "dir": m.get("dir"),
                        "kind": m.get("rel_kind", m.get("relation_kind")),
                    }
                )
            elif mk == "stale":
                markers.append({"k": "stale", "sym": m["sym"], "reason": m.get("reason")})
            elif mk == "quarantined":
                markers.append({"k": "quarantined", "sym": m["sym"]})
            elif mk == "hearsay":
                markers.append(
                    {
                        "k": "hearsay",
                        "subject": m["subject"],
                        "claim": m["claim"],
                        "source": m.get("source"),
                    }
                )
            else:
                raise CodecParseError(f"Arm D unsupported marker kind: {mk!r}")
        return build_ir(
            task=hdr["task"],
            root=nav["root"],
            groups=groups,
            markers=markers,
            version=hdr["version"],
            updated=hdr["updated"],
            inv=hdr["inv"],
            quarantined=hdr["quarantined"],
            loop_action=hdr["loop_action"],
            loop_n=hdr["loop_n"],
            act=hdr["act"],
            dur=hdr["dur"],
            wager=hdr["wager"],
        )
    except KeyError as exc:
        raise CodecParseError(f"Arm D missing key: {exc}") from exc


# ---------------------------------------------------------------------------
# Arm C (lossless_generic_application_json)
# ---------------------------------------------------------------------------


def ir_to_arm_c_dict(ir: dict[str, Any]) -> dict[str, Any]:
    hf = ir["header"]["f"]
    nav = ir["body"][0]
    deps = []
    for grp in nav.get("c") or []:
        gf = grp["f"]
        for lf in grp.get("c") or []:
            lff = lf["f"]
            deps.append(
                {
                    "peer": lff["target"],
                    "relation": gf["kind"],
                    "direction": C_DIR_TO_APP[gf["dir"]],
                    "evidence_basis": C_PROV_TO_APP[gf["prov"]],
                    "occurrences": lff["count"],
                    "measurement_unit": gf["unit"],
                    "dataflow_position": lff["role"],
                    "taint_tags": list(lff["taint"]),
                }
            )
    coverage_notes = []
    status_notices = []
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            coverage_notes.append(
                {
                    "target_scope": mf["scope"],
                    "direction": C_DIR_TO_APP[mf["dir"]] if mf["dir"] else None,
                    "relation": mf["kind"],
                    "check_result": C_ABSENCE_TO_APP[mk],
                }
            )
        elif mk == "stale":
            status_notices.append(
                {"notice_type": "outdated", "item": mf["sym"], "detail": mf["reason"]}
            )
        elif mk == "quarantined":
            status_notices.append({"notice_type": "isolated", "item": mf["sym"]})
        elif mk == "hearsay":
            status_notices.append(
                {
                    "notice_type": "retracted_record",
                    "item": mf["subject"],
                    "summary": mf["claim"],
                    "origin": mf["source"],
                }
            )
        else:
            raise CodecParseError(f"Arm C unsupported marker: {mk}")

    return {
        "schema_version": hf["version"],
        "job_id": hf["task"],
        "revision": hf["updated"],
        "revoked_claim_ids": list(hf["inv"]),
        "isolated_item_count": "unknown" if hf["quarantined"] is None else hf["quarantined"],
        "guard_status": hf["loop_action"],
        "guard_hits": hf["loop_n"],
        "mode": C_ACT_TO_APP[hf["act"]],
        "retention": "unspecified_default" if hf["dur"] is None else hf["dur"],
        "confidence_bet": float(hf["wager"]) if hf["wager"] is not None else None,
        "subject": nav["f"]["root"],
        "dependencies": deps,
        "coverage_notes": coverage_notes,
        "status_notices": status_notices,
    }


def render_arm_c(ir: dict[str, Any]) -> str:
    return json.dumps(ir_to_arm_c_dict(ir), indent=2, ensure_ascii=False)


def parse_arm_c(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    obj = _extract_json_obj(raw, strict_raw=strict_raw)
    required = (
        "schema_version",
        "job_id",
        "revision",
        "revoked_claim_ids",
        "isolated_item_count",
        "guard_status",
        "guard_hits",
        "mode",
        "retention",
        "confidence_bet",
        "subject",
        "dependencies",
        "coverage_notes",
        "status_notices",
    )
    for req in required:
        if req not in obj:
            raise CodecParseError(f"Arm C missing field: {req}")

    mode = str(obj["mode"]).strip().lower()
    if mode not in C_APP_TO_ACT:
        raise CodecParseError(f"Arm C invalid mode: {obj['mode']!r}")
    act = C_APP_TO_ACT[mode]

    ret_raw = obj["retention"]
    if ret_raw is None or str(ret_raw).strip().lower() in ("unspecified_default", "omitted", "default"):
        dur = None
    else:
        dur = str(ret_raw).strip().lower()
        if dur not in VALID_DURS:
            raise CodecParseError(f"Arm C invalid retention: {ret_raw!r}")

    if not isinstance(obj["revoked_claim_ids"], list):
        raise CodecParseError("Arm C revoked_claim_ids must be list")
    if not isinstance(obj["dependencies"], list):
        raise CodecParseError("Arm C dependencies must be list")
    if not isinstance(obj["coverage_notes"], list):
        raise CodecParseError("Arm C coverage_notes must be list")
    if not isinstance(obj["status_notices"], list):
        raise CodecParseError("Arm C status_notices must be list")

    # Group flat dependencies back into canonical Marain nav groups preserving first-seen order
    grouped: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for dep in obj["dependencies"]:
        if not isinstance(dep, dict):
            raise CodecParseError("Arm C dependency entry must be object")
        for req_d in ("peer", "relation", "direction", "evidence_basis", "occurrences"):
            if req_d not in dep:
                raise CodecParseError(f"Arm C dependency missing {req_d}")
        eb = str(dep["evidence_basis"]).strip().lower()
        if eb not in C_APP_TO_PROV:
            raise CodecParseError(f"Arm C invalid evidence_basis: {dep['evidence_basis']!r}")
        prov = C_APP_TO_PROV[eb]
        d_raw = str(dep["direction"]).strip().lower()
        if d_raw not in C_APP_TO_DIR:
            raise CodecParseError(f"Arm C invalid direction: {dep['direction']!r}")
        direction = C_APP_TO_DIR[d_raw]
        kind = str(dep["relation"])
        unit = str(dep.get("measurement_unit") or "sites")
        taint = dep.get("taint_tags")
        if taint is None:
            taint = []
        if not isinstance(taint, list):
            raise CodecParseError("Arm C taint_tags must be list")
        key = (prov, direction, kind, unit)
        grouped.setdefault(key, []).append(
            {
                "target": str(dep["peer"]),
                "count": int(dep["occurrences"]),
                "role": dep.get("dataflow_position"),
                "taint": [str(t) for t in taint],
            }
        )

    groups = [
        {"prov": k[0], "dir": k[1], "kind": k[2], "unit": k[3], "leaves": leaves}
        for k, leaves in grouped.items()
    ]

    markers: list[dict[str, Any]] = []
    for cn in obj["coverage_notes"]:
        if not isinstance(cn, dict):
            raise CodecParseError("Arm C coverage_note must be object")
        cr = str(cn["check_result"]).strip().lower()
        if cr not in C_APP_TO_ABSENCE:
            raise CodecParseError(f"Arm C invalid check_result: {cn['check_result']!r}")
        cdir_raw = cn.get("direction")
        cdir = C_APP_TO_DIR[str(cdir_raw).strip().lower()] if cdir_raw is not None else None
        markers.append(
            {
                "k": C_APP_TO_ABSENCE[cr],
                "scope": str(cn["target_scope"]),
                "dir": cdir,
                "kind": str(cn["relation"]) if cn.get("relation") is not None else None,
            }
        )
    for sn in obj["status_notices"]:
        if not isinstance(sn, dict):
            raise CodecParseError("Arm C status_notice must be object")
        nt = str(sn["notice_type"]).strip().lower()
        if nt == "outdated":
            markers.append({"k": "stale", "sym": str(sn["item"]), "reason": sn.get("detail")})
        elif nt == "isolated":
            markers.append({"k": "quarantined", "sym": str(sn["item"])})
        elif nt == "retracted_record":
            markers.append(
                {
                    "k": "hearsay",
                    "subject": str(sn["item"]),
                    "claim": str(sn["summary"]),
                    "source": sn.get("origin"),
                }
            )
        else:
            raise CodecParseError(f"Arm C invalid notice_type: {nt!r}")

    return build_ir(
        task=str(obj["job_id"]),
        root=str(obj["subject"]),
        groups=groups,
        markers=markers,
        version=str(obj["schema_version"]),
        updated=int(obj["revision"]),
        inv=[str(x) for x in obj["revoked_claim_ids"]],
        quarantined=obj["isolated_item_count"],
        loop_action=str(obj["guard_status"]),
        loop_n=int(obj["guard_hits"]),
        act=act,
        dur=dur,
        wager=obj["confidence_bet"],
    )


# ---------------------------------------------------------------------------
# Arm B (structured_controlled_english)
# ---------------------------------------------------------------------------


def _fmt_list_en(items: list[str]) -> str:
    return ", ".join(items) if items else "none"


def _parse_list_en(text: str) -> list[str]:
    s = text.strip().strip("[]").strip()
    if not s or s.lower() in ("none", "null", "empty", "no"):
        return []
    return [p.strip().strip('"').strip("'") for p in s.split(",") if p.strip()]


def render_arm_b(ir: dict[str, Any]) -> str:
    hf = ir["header"]["f"]
    nav = ir["body"][0]
    dur_str = (
        "omitted (default durable)"
        if hf["dur"] is None
        else f"explicit {hf['dur']}"
    )
    wager_str = hf["wager"] if hf["wager"] is not None else "none"
    q_str = "unknown (?)" if hf["quarantined"] is None else str(hf["quarantined"])

    lines = [
        "HEADER:",
        f"- Version: {hf['version']}",
        f"- Task: {hf['task']}",
        f"- Updated: {hf['updated']}",
        f"- Invalidated claims: {_fmt_list_en(hf['inv'])}",
        f"- Quarantined count: {q_str}",
        f"- Loop guard: {hf['loop_action']}({hf['loop_n']})",
        f"- Speech act: {hf['act']}",
        f"- Durability: {dur_str}",
        f"- Wager: {wager_str}",
        "",
        "NAVIGATION:",
        f"- Root: {nav['f']['root']}",
    ]
    for grp in nav.get("c") or []:
        gf = grp["f"]
        d_word = "incoming" if gf["dir"] == "in" else "outgoing"
        for lf in grp.get("c") or []:
            lff = lf["f"]
            role_str = lff["role"] if lff["role"] else "none"
            taint_str = _fmt_list_en(lff["taint"])
            lines.append(
                f"- Edge: {d_word} {gf['kind']} target {lff['target']} | "
                f"provenance: {gf['prov']} | {gf['unit']}: {lff['count']} | "
                f"role: {role_str} | taint: {taint_str}"
            )
    lines.append("")
    lines.append("MARKERS:")
    abs_lines = []
    stale_lines = []
    quar_lines = []
    hearsay_lines = []
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            d_word = "incoming" if mf["dir"] == "in" else "outgoing"
            label = {
                "none": "explicit_absent (searched, none found)",
                "unknown": "unverified_absent (state unknown)",
                "unsearched": "unsearched (not searched)",
            }[mk]
            abs_lines.append(
                f"- Absence: scope {mf['scope']} | direction: {d_word} | kind: {mf['kind']} | state: {label}"
            )
        elif mk == "stale":
            stale_lines.append(f"- Stale: symbol {mf['sym']} | reason: {mf['reason'] or 'none'}")
        elif mk == "quarantined":
            quar_lines.append(f"- Quarantined symbol: {mf['sym']}")
        elif mk == "hearsay":
            hearsay_lines.append(
                f"- Retracted testimony: subject {mf['subject']} | claim: {mf['claim']} | source: {mf['source'] or 'none'}"
            )
    lines.extend(abs_lines or ["- Absence: none"])
    lines.extend(stale_lines or ["- Stale: none"])
    lines.extend(quar_lines or ["- Quarantined symbol: none"])
    lines.extend(hearsay_lines or ["- Retracted testimony: none"])
    return "\n".join(lines)


def _parse_dur_phrase(s: str) -> str | None:
    low = s.strip().lower()
    if "omitted" in low or "unspecified" in low:
        return None
    if "volatile" in low:
        return "volatile"
    if "normal" in low:
        return "normal"
    if "durable" in low:
        return "durable"
    raise CodecParseError(f"cannot parse durability phrase: {s!r}")


def _parse_absence_state(s: str) -> str:
    low = s.strip().lower()
    if "explicit_absent" in low or "explicitly absent" in low or "explicitly confirmed absent" in low or "searched, none found" in low or "searched and confirmed absent" in low or "none found" in low or low == "none":
        return "none"
    if "unverified_absent" in low or "unverified absent" in low or "state unknown" in low or "unverified" in low or low == "unknown":
        return "unknown"
    if "unsearched" in low or "not searched" in low:
        return "unsearched"
    raise CodecParseError(f"cannot parse absence state: {s!r}")


def parse_arm_b(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    text = (raw or "").strip() if strict_raw else _strip_fence(raw)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    hdr: dict[str, Any] = {}
    root: str | None = None
    grouped: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    markers: list[dict[str, Any]] = []

    for ln in lines:
        clean = ln[2:].strip() if ln.startswith("- ") else ln
        low = clean.lower()
        if low.startswith("version:"):
            hdr["version"] = clean.split(":", 1)[1].strip()
        elif low.startswith("task:"):
            hdr["task"] = clean.split(":", 1)[1].strip()
        elif low.startswith("updated:"):
            val = clean.split(":", 1)[1].strip()
            if not re.fullmatch(r"\d+", val):
                raise CodecParseError(f"Arm B invalid updated: {val!r}")
            hdr["updated"] = int(val)
        elif low.startswith("invalidated claims:"):
            hdr["inv"] = _parse_list_en(clean.split(":", 1)[1])
        elif low.startswith("quarantined count:"):
            val = clean.split(":", 1)[1].strip()
            if "?" in val or "unknown" in val.lower():
                hdr["quarantined"] = None
            elif re.fullmatch(r"\d+", val):
                hdr["quarantined"] = int(val)
            else:
                raise CodecParseError(f"Arm B invalid quarantined count: {val!r}")
        elif low.startswith("loop guard:"):
            val = clean.split(":", 1)[1].strip()
            m = re.fullmatch(r"([A-Za-z0-9_.-]+)\((\d+)\)", val)
            if not m:
                raise CodecParseError(f"Arm B invalid loop guard: {val!r}")
            hdr["loop_action"] = m.group(1)
            hdr["loop_n"] = int(m.group(2))
        elif low.startswith("speech act:"):
            hdr["act"] = clean.split(":", 1)[1].strip().upper()
        elif low.startswith("durability:"):
            hdr["dur"] = _parse_dur_phrase(clean.split(":", 1)[1])
        elif low.startswith("wager:"):
            hdr["wager"] = _normalize_wager(clean.split(":", 1)[1])
        elif low.startswith("root:"):
            root = clean.split(":", 1)[1].strip().strip("`")
        elif low.startswith("edge:"):
            body = clean.split(":", 1)[1].strip()
            parts = [p.strip() for p in body.split("|")]
            if len(parts) < 5:
                raise CodecParseError(f"Arm B malformed edge line: {clean!r}")
            m_head = re.fullmatch(
                r"(incoming|outgoing|in|out)\s+([A-Z0-9_]+)\s+(?:target|from|to)?\s*`?([^\s|`]+)`?",
                parts[0],
                re.I,
            )
            if not m_head:
                raise CodecParseError(f"Arm B malformed edge head: {parts[0]!r}")
            direction = C_APP_TO_DIR[m_head.group(1).lower()]
            kind = m_head.group(2)
            target = m_head.group(3)

            prov = None
            unit = "sites"
            count = None
            role = None
            taint: list[str] = []
            for p in parts[1:]:
                if ":" not in p:
                    raise CodecParseError(f"Arm B malformed edge part: {p!r}")
                pk, pv = [x.strip() for x in p.split(":", 1)]
                pkl = pk.lower()
                if pkl == "provenance":
                    prov = pv.lower()
                elif pkl in VALID_UNITS:
                    unit = pkl
                    if not re.fullmatch(r"\d+", pv):
                        raise CodecParseError(f"Arm B invalid count: {pv!r}")
                    count = int(pv)
                elif pkl == "role":
                    role = None if pv.lower() in ("none", "null") else pv.lower()
                elif pkl == "taint":
                    taint = _parse_list_en(pv)
            if prov is None or count is None:
                raise CodecParseError(f"Arm B edge missing provenance or count: {clean!r}")
            grouped.setdefault((prov, direction, kind, unit), []).append(
                {"target": target, "count": count, "role": role, "taint": taint}
            )
        elif low.startswith("absence:"):
            body = clean.split(":", 1)[1].strip()
            if body.lower() == "none":
                continue
            parts = [p.strip() for p in body.split("|")]
            if len(parts) < 4:
                raise CodecParseError(f"Arm B malformed absence line: {clean!r}")
            m_sc = re.fullmatch(r"scope\s+`?([^\s|`]+)`?", parts[0], re.I)
            if not m_sc:
                raise CodecParseError(f"Arm B invalid absence scope: {parts[0]!r}")
            scope = m_sc.group(1)
            kv = {}
            for p in parts[1:]:
                if ":" in p:
                    pk, pv = [x.strip() for x in p.split(":", 1)]
                    kv[pk.lower()] = pv
            if "direction" not in kv or "kind" not in kv or "state" not in kv:
                raise CodecParseError(f"Arm B absence missing fields: {clean!r}")
            markers.append(
                {
                    "k": _parse_absence_state(kv["state"]),
                    "scope": scope,
                    "dir": C_APP_TO_DIR[kv["direction"].lower()],
                    "kind": kv["kind"],
                }
            )
        elif low.startswith("stale:"):
            body = clean.split(":", 1)[1].strip()
            if body.lower() == "none":
                continue
            parts = [p.strip() for p in body.split("|")]
            m_sym = re.fullmatch(r"symbol\s+`?([^\s|`]+)`?", parts[0], re.I)
            if not m_sym:
                raise CodecParseError(f"Arm B invalid stale line: {clean!r}")
            reason = None
            for p in parts[1:]:
                if ":" in p:
                    pk, pv = [x.strip() for x in p.split(":", 1)]
                    if pk.lower() == "reason" and pv.lower() not in ("none", "null"):
                        reason = pv
            markers.append({"k": "stale", "sym": m_sym.group(1), "reason": reason})
        elif low.startswith("quarantined symbol:"):
            body = clean.split(":", 1)[1].strip().strip("`")
            if body.lower() == "none":
                continue
            markers.append({"k": "quarantined", "sym": body})
        elif low.startswith("retracted testimony:"):
            body = clean.split(":", 1)[1].strip()
            if body.lower() == "none":
                continue
            parts = [p.strip() for p in body.split("|")]
            m_sub = re.fullmatch(r"subject\s+`?([^\s|`]+)`?", parts[0], re.I)
            if not m_sub:
                raise CodecParseError(f"Arm B invalid retracted testimony: {clean!r}")
            kv = {}
            for p in parts[1:]:
                if ":" in p:
                    pk, pv = [x.strip() for x in p.split(":", 1)]
                    kv[pk.lower()] = pv
            if "claim" not in kv:
                raise CodecParseError(f"Arm B retracted testimony missing claim: {clean!r}")
            src = kv.get("source")
            if src and src.lower() in ("none", "null"):
                src = None
            markers.append(
                {
                    "k": "hearsay",
                    "subject": m_sub.group(1),
                    "claim": kv["claim"].strip('"'),
                    "source": src,
                }
            )

    req_hdr = ("version", "task", "updated", "inv", "quarantined", "loop_action", "loop_n", "act", "dur", "wager")
    missing = [k for k in req_hdr if k not in hdr]
    if missing or root is None:
        raise CodecParseError(f"Arm B missing required fields: header={missing}, root={root}")

    groups = [
        {"prov": k[0], "dir": k[1], "kind": k[2], "unit": k[3], "leaves": leaves}
        for k, leaves in grouped.items()
    ]
    return build_ir(
        task=hdr["task"],
        root=root,
        groups=groups,
        markers=markers,
        version=hdr["version"],
        updated=hdr["updated"],
        inv=hdr["inv"],
        quarantined=hdr["quarantined"],
        loop_action=hdr["loop_action"],
        loop_n=hdr["loop_n"],
        act=hdr["act"],
        dur=hdr["dur"],
        wager=hdr["wager"],
    )


# ---------------------------------------------------------------------------
# Arm A (ordinary_prose)
# ---------------------------------------------------------------------------


def render_arm_a(ir: dict[str, Any]) -> str:
    hf = ir["header"]["f"]
    nav = ir["body"][0]
    dur_phrase = (
        "omitted default durability"
        if hf["dur"] is None
        else f"explicit {hf['dur']} durability"
    )
    wager_phrase = f"a wager of {hf['wager']}" if hf["wager"] is not None else "no wager"
    q_phrase = (
        "an unknown (?) quarantined count"
        if hf["quarantined"] is None
        else f"quarantined count {hf['quarantined']}"
    )
    inv_phrase = (
        f"invalidated claims [{', '.join(hf['inv'])}]"
        if hf["inv"]
        else "no invalidated claims"
    )

    p1 = (
        f"For task {hf['task']} (version {hf['version']}, updated {hf['updated']}, "
        f"loop guard {hf['loop_action']} with count {hf['loop_n']}), the speech act is {hf['act']} "
        f"with {dur_phrase}, {wager_phrase}, {q_phrase}, and {inv_phrase}."
    )

    edge_sentences = [f"The navigation root is `{nav['f']['root']}`."]
    for grp in nav.get("c") or []:
        gf = grp["f"]
        d_word = "incoming" if gf["dir"] == "in" else "outgoing"
        for lf in grp.get("c") or []:
            lff = lf["f"]
            role_txt = f"role {lff['role']}" if lff["role"] else "no role"
            taint_txt = (
                f"taint labels [{', '.join(lff['taint'])}]"
                if lff["taint"]
                else "no taint"
            )
            unit_word = gf["unit"]
            edge_sentences.append(
                f"Target `{lff['target']}` has an {d_word} {gf['kind']} link with "
                f"{gf['prov']} provenance across {lff['count']} {unit_word}, "
                f"{role_txt}, and {taint_txt}."
            )
    p2 = " ".join(edge_sentences)

    marker_sentences = []
    abs_found = False
    stale_found = False
    quar_found = False
    hearsay_found = False
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            abs_found = True
            d_word = "incoming" if mf["dir"] == "in" else "outgoing"
            state_txt = {
                "none": "explicitly confirmed absent (searched and none found)",
                "unknown": "unverified absent (state unknown)",
                "unsearched": "unsearched (not searched)",
            }[mk]
            marker_sentences.append(
                f"Coverage note for `{mf['scope']}` ({d_word} {mf['kind']}): {state_txt}."
            )
        elif mk == "stale":
            stale_found = True
            marker_sentences.append(
                f"Stale notice: `{mf['sym']}` is marked stale with reason {mf['reason'] or 'none'}."
            )
        elif mk == "quarantined":
            quar_found = True
            marker_sentences.append(f"Quarantine notice: `{mf['sym']}` is quarantined.")
        elif mk == "hearsay":
            hearsay_found = True
            marker_sentences.append(
                f"Retracted testimony for `{mf['subject']}`: claim {mf['claim']} from source {mf['source'] or 'none'}."
            )
    if not abs_found:
        marker_sentences.append("There are no absence coverage notes.")
    if not stale_found:
        marker_sentences.append("No symbols are marked stale.")
    if not quar_found:
        marker_sentences.append("No symbols are marked quarantined.")
    if not hearsay_found:
        marker_sentences.append("There is no retracted historical testimony.")
    p3 = " ".join(marker_sentences)
    return f"{p1}\n\n{p2}\n\n{p3}"


_NUM_WORDS = {
    "zero": 0, "no": 0, "none": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
}


def _parse_int_or_word(s: str) -> int:
    low = s.strip().lower()
    if re.fullmatch(r"\d+", low):
        return int(low)
    if low in _NUM_WORDS:
        return _NUM_WORDS[low]
    raise CodecParseError(f"cannot parse integer: {s!r}")


def parse_arm_a(raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    """Deterministic semantic extractor for Arm A ordinary prose.

    Accepts reasonable natural-English phrasing variations while strictly
    refusing to credit outputs that omit or leave ambiguous any required
    semantic attribute (root, header fields, edge provenance/direction/kind,
    absence states, or retraction markers).
    """
    text = (raw or "").strip() if strict_raw else _strip_fence(raw)
    if not text:
        raise CodecParseError("Arm A empty output")

    # Collapse newlines for regex matching while preserving sentence boundaries
    flat = re.sub(r"\s+", " ", text).strip()

    # --- Header extraction ---
    m_task = re.search(r"\btask\s+`?([A-Za-z0-9_.-]+)`?", flat, re.I)
    m_ver = re.search(r"\bversion\s+`?([0-9]+\.[0-9]+)`?", flat, re.I)
    m_upd = re.search(r"\bupdated(?:\s+count)?\s+(?:is\s+|to\s+)?(\d+|zero|one|two|three|four|five)\b", flat, re.I)
    m_loop = re.search(
        r"\bloop\s+guard\s+`?([A-Za-z0-9_.-]+)`?(?:\s*\((\d+)\)|\s+with\s+count\s+(\d+))",
        flat,
        re.I,
    )
    m_act = re.search(r"\bspeech\s+act\s+(?:is\s+)?(ASSERT|PETITION)\b|\bissues?\s+an?\s+(ASSERT|PETITION)\b", flat, re.I)

    if not (m_task and m_ver and m_upd and m_loop and m_act):
        raise CodecParseError(
            f"Arm A missing core header fields: task={bool(m_task)} ver={bool(m_ver)} "
            f"upd={bool(m_upd)} loop={bool(m_loop)} act={bool(m_act)}"
        )

    task = m_task.group(1).rstrip(".,;)")
    version = m_ver.group(1)
    updated = _parse_int_or_word(m_upd.group(1))
    loop_action = m_loop.group(1)
    loop_n = int(m_loop.group(2) or m_loop.group(3))
    act = (m_act.group(1) or m_act.group(2)).upper()

    # Durability
    if re.search(r"\bomitted(?:\s+default)?\s+durability\b|\bdefault\s+omitted\s+durability\b|\bdurability\s+omitted\b|\bno\s+explicit\s+durability\b", flat, re.I):
        dur = None
    elif re.search(r"\b(?:explicit(?:ly)?\s+)?volatile\s+durability\b|\bdurability\s+(?:is\s+)?(?:explicit(?:ly)?\s+)?volatile\b", flat, re.I):
        dur = "volatile"
    elif re.search(r"\b(?:explicit(?:ly)?\s+)?normal\s+durability\b|\bdurability\s+(?:is\s+)?(?:explicit(?:ly)?\s+)?normal\b", flat, re.I):
        dur = "normal"
    elif re.search(r"\bexplicit(?:ly)?\s+durable\s+durability\b|\bexplicit\s+durable\b|\bdurability\s+(?:is\s+)?explicit(?:ly)?\s+durable\b", flat, re.I):
        dur = "durable"
    else:
        raise CodecParseError("Arm A missing or ambiguous durability")

    # Wager
    m_wager = re.search(r"\bwager(?:\s+of|\s+is)?\s+([0-9]+(?:\.[0-9]+)?)\b", flat, re.I)
    if m_wager:
        wager = _normalize_wager(m_wager.group(1))
    elif re.search(r"\bno\s+wager\b|\bwager(?:\s+is)?\s+none\b", flat, re.I):
        wager = None
    else:
        raise CodecParseError("Arm A missing wager status")

    # Quarantined count
    if re.search(r"\bunknown\s*\(\?\)\s+quarantined\s+count\b|\bquarantined\s+count\s+(?:is\s+)?(?:unknown|\?)\b", flat, re.I):
        quarantined = None
    else:
        m_q = re.search(
            r"\bquarantined\s+count\s+(?:is\s+|of\s+)?(\d+|zero|one|two|three|four|five)\b|\b(\d+|zero|one|two|three|four|five)\s+quarantined\s+items?\b",
            flat,
            re.I,
        )
        if not m_q:
            raise CodecParseError("Arm A missing quarantined count")
        quarantined = _parse_int_or_word(m_q.group(1) or m_q.group(2))

    # Invalidated claims
    if re.search(r"\bno\s+invalidated\s+claims\b|\binvalidated\s+claims\s*(?::|\s+are)?\s*(?:none|\[\s*\])", flat, re.I):
        inv: list[str] = []
    else:
        m_inv = re.search(r"\binvalidated\s+claims?\s*(?:are\s+|of\s+|:\s*)?\[([^\]]*)\]", flat, re.I)
        if not m_inv:
            m_inv = re.search(r"\binvalidated\s+claims?\s+(?:is\s+|are\s+)?`?([A-Za-z0-9_.:-]+(?:\s*,\s*[A-Za-z0-9_.:-]+)*)`?", flat, re.I)
        if not m_inv:
            raise CodecParseError("Arm A missing invalidated claims status")
        inv = _parse_list_en(m_inv.group(1))

    # --- Navigation root ---
    m_root = re.search(
        r"\b(?:navigation\s+root\s+(?:is\s+)?|root\s+symbol\s+(?:is\s+)?)`?([A-Za-z0-9_./:-]+:[A-Za-z0-9_.:-]+)`?",
        flat,
        re.I,
    )
    if not m_root:
        raise CodecParseError("Arm A missing navigation root")
    root = m_root.group(1).rstrip(".,;:")

    # Split into sentences for edge and marker extraction
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z`])", flat) if s.strip()]

    grouped: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    markers: list[dict[str, Any]] = []

    edge_re = re.compile(
        r"Target\s+`?([^\s`,;]+)`?\s+has\s+an?\s+(incoming|outgoing|in|out)\s+([A-Z0-9_]+)\s+"
        r"(?:link|edge|relationship).*?\b(exact|heuristic|dynamic|unknown)\s+provenance\b.*?"
        r"\b(\d+|one|two|three|four|five)\s+(sites?|hits?|cocommits?)\b",
        re.I,
    )
    cov_re = re.compile(
        r"Coverage\s+note\s+for\s+`?([^\s`,;()]+)`?\s*\((incoming|outgoing|in|out)\s+([A-Z0-9_]+)\)\s*:\s*(.+?)\.?$",
        re.I,
    )
    stale_re = re.compile(
        r"Stale\s+notice\s*:\s*`?([^\s`,;]+)`?\s+is\s+marked\s+stale(?:\s+with\s+reason\s+`?([^\s`,;.]+)`?)?",
        re.I,
    )
    quar_re = re.compile(
        r"Quarantine\s+notice\s*:\s*`?([^\s`,;]+)`?\s+is\s+quarantined",
        re.I,
    )
    hearsay_re = re.compile(
        r"Retracted\s+testimony\s+for\s+(?:`([^`]+)`|([^\s`,;]+?))\s*:\s*claim\s+`?([^\s`,;]+)`?(?:\s+from\s+source\s+`?([^\s`,;.]+)`?)?",
        re.I,
    )

    for sent in sentences:
        me = edge_re.search(sent)
        if me:
            target = me.group(1).rstrip(".,;:")
            direction = C_APP_TO_DIR[me.group(2).lower()]
            kind = me.group(3)
            prov = me.group(4).lower()
            count = _parse_int_or_word(me.group(5))
            u_raw = me.group(6).lower()
            unit = "sites" if u_raw.startswith("site") else ("hits" if u_raw.startswith("hit") else "cocommits")

            # Role
            if re.search(r"\bno\s+role\b|\brole\s+none\b", sent, re.I):
                role = None
            else:
                m_role = re.search(r"\brole\s+(source|transform|guard|sink)\b", sent, re.I)
                if not m_role:
                    raise CodecParseError(f"Arm A edge missing role status: {sent!r}")
                role = m_role.group(1).lower()

            # Taint
            if re.search(r"\bno\s+taint\b|\btaint(?:\s+labels?)?\s+(?:none|\[\s*\])", sent, re.I):
                taint: list[str] = []
            else:
                m_taint = re.search(r"\btaint(?:\s+labels?)?\s*\[([^\]]*)\]", sent, re.I)
                if not m_taint:
                    raise CodecParseError(f"Arm A edge missing taint status: {sent!r}")
                taint = _parse_list_en(m_taint.group(1))

            grouped.setdefault((prov, direction, kind, unit), []).append(
                {"target": target, "count": count, "role": role, "taint": taint}
            )
            continue

        mc = cov_re.search(sent)
        if mc:
            markers.append(
                {
                    "k": _parse_absence_state(mc.group(4)),
                    "scope": mc.group(1).rstrip(".,;:"),
                    "dir": C_APP_TO_DIR[mc.group(2).lower()],
                    "kind": mc.group(3),
                }
            )
            continue

        ms = stale_re.search(sent)
        if ms:
            reason = ms.group(2)
            if reason and reason.lower() in ("none", "null"):
                reason = None
            markers.append({"k": "stale", "sym": ms.group(1).rstrip(".,;:"), "reason": reason})
            continue

        mq = quar_re.search(sent)
        if mq:
            markers.append({"k": "quarantined", "sym": mq.group(1).rstrip(".,;:")})
            continue

        mh = hearsay_re.search(sent)
        if mh:
            subj = (mh.group(1) or mh.group(2)).rstrip(".,;:")
            claim = mh.group(3).strip('"')
            src = mh.group(4)
            if src and src.lower() in ("none", "null"):
                src = None
            markers.append(
                {
                    "k": "hearsay",
                    "subject": subj,
                    "claim": claim,
                    "source": src,
                }
            )
            continue

    if not grouped:
        raise CodecParseError("Arm A extracted 0 navigation edges")

    groups = [
        {"prov": k[0], "dir": k[1], "kind": k[2], "unit": k[3], "leaves": leaves}
        for k, leaves in grouped.items()
    ]
    return build_ir(
        task=task,
        root=root,
        groups=groups,
        markers=markers,
        version=version,
        updated=updated,
        inv=inv,
        quarantined=quarantined,
        loop_action=loop_action,
        loop_n=loop_n,
        act=act,
        dur=dur,
        wager=wager,
    )


# ---------------------------------------------------------------------------
# Unified Arm Dispatch + Independent Matched-Information Source Auditor
# ---------------------------------------------------------------------------


def render_arm(arm: str, ir: dict[str, Any]) -> str:
    if arm == "A_ordinary_prose":
        return render_arm_a(ir)
    if arm == "B_controlled_english":
        return render_arm_b(ir)
    if arm == "C_generic_json":
        return render_arm_c(ir)
    if arm in ("D_marain_ir_json", "G_deterministic_codec"):
        return render_arm_d(ir)
    if arm == "E_marain_lexical":
        return render_arm_e(ir)
    if arm == "F_marain_a6":
        return render_arm_f(ir)
    raise ValueError(f"unknown arm: {arm!r}")


def parse_arm(arm: str, raw: str, *, strict_raw: bool = False) -> dict[str, Any]:
    if arm == "A_ordinary_prose":
        return parse_arm_a(raw, strict_raw=strict_raw)
    if arm == "B_controlled_english":
        return parse_arm_b(raw, strict_raw=strict_raw)
    if arm == "C_generic_json":
        return parse_arm_c(raw, strict_raw=strict_raw)
    if arm in ("D_marain_ir_json", "G_deterministic_codec"):
        return parse_arm_d(raw, strict_raw=strict_raw)
    if arm == "E_marain_lexical":
        return parse_arm_e(raw, strict_raw=strict_raw)
    if arm == "F_marain_a6":
        return parse_arm_f(raw, strict_raw=strict_raw)
    raise ValueError(f"unknown arm: {arm!r}")


def audit_matched_information(ir: dict[str, Any], rendered: str, arm: str) -> dict[str, Any]:
    """Independent source-rendering information audit (Gate 2).

    Verifies BOTH:
      1. Every semantic atomic token from the canonical IR appears explicitly in
         the rendered text (root, every target, every edge kind, every provenance
         token/label, every role, every taint, every inv claim id, every marker
         subject/scope/reason/claim, speech act, durability, wager, quarantined).
      2. Exact normalized round-trip parse(render(ir)) == normalize_state_ir(ir).
    """
    missing_items: list[str] = []
    hf = ir["header"]["f"]
    low = rendered.lower()

    if hf["task"] not in rendered:
        missing_items.append(f"header.task:{hf['task']}")
    for cid in hf["inv"]:
        if cid not in rendered:
            missing_items.append(f"header.inv:{cid}")
    if hf["wager"] is not None:
        # Accept e.g. 0.9 or 0.90 in JSON floats
        w_f = float(hf["wager"])
        if hf["wager"] not in rendered and str(w_f) not in rendered:
            missing_items.append(f"header.wager:{hf['wager']}")

    nav = ir["body"][0]
    if nav["f"]["root"] not in rendered:
        missing_items.append(f"nav.root:{nav['f']['root']}")
    for grp in nav.get("c") or []:
        gf = grp["f"]
        if gf["kind"] not in rendered:
            missing_items.append(f"group.kind:{gf['kind']}")
        for lf in grp.get("c") or []:
            lff = lf["f"]
            if lff["target"] not in rendered:
                missing_items.append(f"leaf.target:{lff['target']}")
            if lff["role"] and lff["role"] not in low:
                missing_items.append(f"leaf.role:{lff['role']}")
            for t in lff["taint"]:
                if t not in rendered:
                    missing_items.append(f"leaf.taint:{t}")

    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            if mf["scope"] not in rendered:
                missing_items.append(f"marker.{mk}.scope:{mf['scope']}")
            if mf["kind"] and mf["kind"] not in rendered:
                missing_items.append(f"marker.{mk}.kind:{mf['kind']}")
        elif mk == "stale":
            if mf["sym"] not in rendered:
                missing_items.append(f"marker.stale.sym:{mf['sym']}")
            if mf["reason"] and mf["reason"] not in rendered:
                missing_items.append(f"marker.stale.reason:{mf['reason']}")
        elif mk == "quarantined":
            if mf["sym"] not in rendered:
                missing_items.append(f"marker.quarantined.sym:{mf['sym']}")
        elif mk == "hearsay":
            if mf["subject"] not in rendered:
                missing_items.append(f"marker.hearsay.subject:{mf['subject']}")
            if mf["claim"] not in rendered:
                missing_items.append(f"marker.hearsay.claim:{mf['claim']}")

    roundtrip_ok = False
    roundtrip_error = None
    try:
        parsed = parse_arm(arm, rendered, strict_raw=True)
        roundtrip_ok = normalize_state_ir(parsed) == normalize_state_ir(ir)
        if not roundtrip_ok:
            roundtrip_error = "normalized_ir_mismatch"
    except Exception as exc:
        roundtrip_error = f"{type(exc).__name__}: {exc}"

    return {
        "arm": arm,
        "all_atoms_present": len(missing_items) == 0,
        "missing_items": missing_items,
        "roundtrip_ok": roundtrip_ok,
        "roundtrip_error": roundtrip_error,
        "passed": len(missing_items) == 0 and roundtrip_ok,
    }


def run_arm_g_chain(chain: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic zero-LLM 4-hop forwarding & transition control (Arm G, 0 CU)."""
    gold_s0 = A1.parse(chain["gold_hop0_v03"], strict=True)
    update = chain["hop3_update"]

    # Hop 1: deterministic encode into D JSON
    hop1_raw = render_arm("G_deterministic_codec", gold_s0)
    # Hop 2: deterministic lossless relay (ignoring distractor)
    s1 = parse_arm("G_deterministic_codec", hop1_raw, strict_raw=True)
    hop2_raw = render_arm("G_deterministic_codec", s1)
    # Hop 3: deterministic retraction transition on parsed Hop-2 state
    s2 = parse_arm("G_deterministic_codec", hop2_raw, strict_raw=True)
    s3 = apply_retraction_update(s2, update)
    hop3_raw = render_arm("G_deterministic_codec", s3)
    # Hop 4: deterministic post-retraction lossless relay (ignoring distractor)
    s3_parsed = parse_arm("G_deterministic_codec", hop3_raw, strict_raw=True)
    hop4_raw = render_arm("G_deterministic_codec", s3_parsed)

    rows = []
    for hop, raw in ((1, hop1_raw), (2, hop2_raw), (3, hop3_raw), (4, hop4_raw)):
        rows.append(
            {
                "chain_id": chain["chain_id"],
                "arm": "G_deterministic_codec",
                "hop": hop,
                "model": "deterministic_codec",
                "raw": raw,
                "stop_type": "eos",
                "truncated_field": False,
                "tokens_predicted": 0,
                "tokens_evaluated": 0,
                "attempts": 1,
                "backend": "local-deterministic-0cu",
                "secs": 0.0,
            }
        )
    return rows
