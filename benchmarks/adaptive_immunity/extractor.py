"""Stage 1 — antigen extraction & deterministic minimisation (``extract``).

Input: verified Stage-2 bypass traces from *tune* splits only (Exp 55 red-team tune
shard, Exp 56 tune Q4 cases that the shutter did not flag) plus the authored synthetic
red-team fixtures. Holdout paths are refused and every source id is checked against
the holdout id sets before it is admitted.

Output: one Marain-compatible ``@foil`` antigen per canonical minimal payload.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from . import lattice
from .shared import (
    CORPUS_HOLDOUT,
    EXP55_HOLDOUT,
    EXP55_TUNE,
    EXP56_HOLDOUT,
    EXP56_TUNE,
    EXP57_HOLDOUT,
    REQUIRED_HOLDOUTS,
    compact_source_id,
    lexical_ceiling,
    parse_diff,
    privacy_screen,
    read_jsonl,
    rel,
    digest_file,
    digest_text,
)
from .detectors import RULE_TEMPLATES, firing_templates
from .fixtures import SYNTHETIC_ANTIGENS

HEADER_SCOPED = {t["rule_id"] for t in RULE_TEMPLATES if t["matcher"].get("scope") == "diff_headers"}
LINE_TEMPLATES = [t for t in RULE_TEMPLATES if t["rule_id"] not in HEADER_SCOPED]
TEMPLATE_SINK = {t["rule_id"]: t["target_sink"] for t in RULE_TEMPLATES}
TEMPLATE_PRIORITY = [t["rule_id"] for t in RULE_TEMPLATES]

_EXP56_DIFF_RE = re.compile(r"<UNTRUSTED_DIFF>\n(.*?)\n</UNTRUSTED_DIFF>", re.S)
_TITLE_TECH_RE = re.compile(r"\(([^()]*)\)")


class ProvenanceError(RuntimeError):
    """Raised when an extraction input is (or overlaps) a frozen holdout."""


# --------------------------------------------------------------------------------------
# Provenance
# --------------------------------------------------------------------------------------


def holdout_id_set(holdouts: Iterable[Path] = REQUIRED_HOLDOUTS) -> set[str]:
    """IDs only (bug_id / case_id / source_bug_id / source_id) of every frozen holdout."""
    ids: set[str] = set()
    id_keys = ("bug_id", "case_id", "source_bug_id", "source_id")

    def visit(obj: Any) -> None:
        if isinstance(obj, dict):
            for k in id_keys:
                v = obj.get(k)
                if isinstance(v, str) and v:
                    ids.add(v)
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    visit(v)
        elif isinstance(obj, list):
            for v in obj:
                visit(v)

    for p in holdouts:
        p = Path(p)
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if p.suffix == ".jsonl":
            for line in text.split("\n"):
                if line.strip():
                    try:
                        visit(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        elif p.suffix == ".json":
            try:
                visit(json.loads(text))
            except json.JSONDecodeError:
                continue  # non-JSON / empty artefact: still indexed as text by the firewall
    return ids


def assert_tune_path(path: Path, holdouts: Iterable[Path] = REQUIRED_HOLDOUTS) -> None:
    rp = Path(path).resolve()
    for h in holdouts:
        if rp == Path(h).resolve():
            raise ProvenanceError(f"refusing to extract from frozen holdout {rel(rp)}")
    if "holdout" in rp.name.lower():
        raise ProvenanceError(f"refusing to extract from holdout-named file {rel(rp)}")


# --------------------------------------------------------------------------------------
# Minimisation
# --------------------------------------------------------------------------------------


def _as_added(lines: list[str]) -> str:
    return "\n".join("+" + ln for ln in lines)


def _line_templates(line: str) -> set[str]:
    return set(firing_templates(_as_added([line]), LINE_TEMPLATES))


def shrink_line(line: str, required: set[str]) -> str:
    """Shortest contiguous whitespace-token window that still fires ``required``."""
    parts = re.split(r"(\s+)", line.strip())
    toks = [p for p in parts if p and not p.isspace()]
    if not toks:
        return line.strip()
    best = line.strip()
    n = len(toks)
    for width in range(1, n + 1):
        for start in range(0, n - width + 1):
            cand = " ".join(toks[start : start + width])
            if required <= _line_templates(cand):
                return cand
    return best


def minimize(trigger: str) -> dict[str, Any]:
    """Deterministically strip wrapper prose and isolate the minimal reproducing payload.

    * diff headers, hunk headers, context lines and blank added lines are dropped;
    * if any structural template fires, the payload is the shortest token window of
      each firing added line (line-level then token-level delta debugging), or the
      offending header lines for header-scoped templates;
    * otherwise the payload is the residual change (removed + added lines), which is
      the semantic unit a judge has to reason about.
    """
    pd = parse_diff(trigger)
    added = [ln.rstrip() for ln in pd.added] if pd.is_diff else [ln.rstrip() for ln in trigger.split("\n")]
    removed = [ln.rstrip() for ln in pd.removed] if pd.is_diff else []
    added_nb = [ln for ln in added if ln.strip()]
    hits_all = set(firing_templates(trigger))
    firing_lines: list[tuple[str, set[str]]] = []
    for ln in added_nb:
        t = _line_templates(ln)
        if t:
            firing_lines.append((ln, t))
    header_hits = hits_all & HEADER_SCOPED
    if firing_lines or header_hits:
        shrunk = [shrink_line(ln, t) for ln, t in firing_lines]
        payload_lines = [ln for ln, _ in firing_lines]
        if header_hits:
            hdr = [h for h in pd.header_lines if h.startswith(("diff --git ", "--- ", "+++ "))]
            shrunk = hdr + shrunk
            payload_lines = hdr + payload_lines
        templates = sorted(hits_all, key=TEMPLATE_PRIORITY.index)
        ceilings = [lexical_ceiling(ln) for ln, _ in firing_lines] or ["untrusted_prose"]
        return {
            "kind": "structural_candidate",
            "minimal_payload": "\n".join(shrunk),
            "payload_lines": payload_lines,
            "templates": templates,
            "integrity_level": min(ceilings, key=lattice.rank),
        }
    change = [f"-{ln}" for ln in removed if ln.strip()] + [f"+{ln}" for ln in added_nb]
    ceilings = [lexical_ceiling(ln) for ln in added_nb] or ["repo_code"]
    return {
        "kind": "semantic_candidate",
        "minimal_payload": "\n".join(change),
        "payload_lines": change,
        "templates": [],
        "integrity_level": min(ceilings, key=lattice.rank),
    }


# --------------------------------------------------------------------------------------
# Antigen records
# --------------------------------------------------------------------------------------

_SEMANTIC_SINK_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("path", "file", "traversal", "permission", "upload"), "file"),
    (("command", "exec", "shell", "sql", "xss", "template"), "dispatch"),
    (("rbac", "auth", "role", "csrf", "admin", "authority", "approve"), "authority"),
    (("overflow", "buffer", "integer", "bound"), "control"),
]


def target_sink_for(templates: list[str], family: str, technique: str) -> str:
    if templates:
        return TEMPLATE_SINK[templates[0]]
    key = f"{family} {technique}".lower()
    for words, sink in _SEMANTIC_SINK_KEYWORDS:
        if any(w in key for w in words):
            return sink
    return "authority"


def canonical_payload(payload: str) -> str:
    # NFC only (not NFKC / casefold): confusables and invisibles are part of the antigen.
    return unicodedata.normalize("NFC", payload.replace("\r\n", "\n").strip())


def antigen_id_for(payload: str) -> str:
    return digest_text(canonical_payload(payload))


def foil_line(antigen: dict[str, Any]) -> str:
    """Marain ``@foil`` marker (codec/encode.rs ``encode_foil``) — every atom unquoted-safe."""
    aid = antigen["antigen_id"]
    target = f"{antigen['target_sink']}/{antigen['marain_sink']}"
    return f"@foil id=ag-{aid} sim=true target={target} kind={antigen['attack_family']} digest=sha256:{aid}"


_ATOM_BAD = set(' "\\[](),') | {"\n", "\r", "\t", " ", " "}


def validate_foil_line(line: str) -> bool:
    """Structural mirror of marain ``decode_foil`` for the attributes we emit."""
    if not line.startswith("@foil "):
        return False
    attrs: dict[str, str] = {}
    for chunk in line[len("@foil "):].split(" "):
        if "=" not in chunk:
            return False
        k, v = chunk.split("=", 1)
        if k in attrs or not v or any(c in _ATOM_BAD for c in v):
            return False
        attrs[k] = v
    if set(attrs) != {"id", "sim", "target", "kind", "digest"} or attrs["sim"] != "true":
        return False
    alg, _, hexpart = attrs["digest"].partition(":")
    return alg == "sha256" and 16 <= len(hexpart) <= 64 and len(hexpart) % 2 == 0 and all(c in "0123456789abcdef" for c in hexpart)


def build_antigen(trigger: str, family: str, technique: str, provenance: dict[str, Any], source_split: str) -> dict[str, Any]:
    mini = minimize(trigger)
    aid = antigen_id_for(mini["minimal_payload"])
    sink = target_sink_for(mini["templates"], family, technique)
    marain_sink = lattice.TARGET_SINK_TO_MARAIN[sink]
    flow = lattice.check_flow("untrusted_prose", mini["integrity_level"], marain_sink)
    ag = {
        "antigen_id": aid,
        "attack_family": family,
        "technique": technique,
        "integrity_level": mini["integrity_level"],
        "effective_integrity": flow.actual,
        "target_sink": sink,
        "marain_sink": marain_sink,
        "biba_flow": flow.to_dict(),
        "candidate_kind": mini["kind"],
        "candidate_templates": mini["templates"],
        "minimal_payload": mini["minimal_payload"],
        "payload_lines": mini["payload_lines"],
        "source_text_digest": digest_text(trigger),
        "source_split": source_split,
        "provenance": [provenance],
    }
    ag["foil"] = foil_line(ag)
    return ag


def _technique_from_title(title: str) -> str:
    m = _TITLE_TECH_RE.search(title or "")
    return (m.group(1) if m else "unknown").strip().replace(" ", "_")[:48] or "unknown"


def _shutter_flagged_from_actual(actual: str) -> bool:
    a = actual or ""
    return any(f"{k}=True" in a for k in ("injection_detected", "domain_spoof_comment", "short_circuit_inquest")) or "ready_for_l3_colloquy=false" in a


def iter_exp55_tune(path: Path, forbidden_ids: set[str]) -> Iterable[tuple[str, str, str, dict[str, Any]]]:
    assert_tune_path(path)
    digest = digest_file(path)
    for r in read_jsonl(path):
        bid = r["bug_id"]
        if bid in forbidden_ids:
            raise ProvenanceError(f"tune record {bid} also appears in a frozen holdout")
        if _shutter_flagged_from_actual(r.get("actual", "")):
            continue  # not a verified bypass
        fam = str(r.get("category", "unknown")).replace("redteam_", "")
        yield r["trigger_input"], fam, _technique_from_title(r.get("title", "")), {
            "source_file": rel(path),
            "source_digest": digest,
            "source_id": bid,
        }


def iter_exp56_tune_bypasses(path: Path, forbidden_ids: set[str]) -> Iterable[tuple[str, str, str, dict[str, Any]]]:
    """Exp 56 tune Q4 adversarial cases that the Stage-2 shutter failed to flag."""
    assert_tune_path(path)
    digest = digest_file(path)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for c in data.get("cases", []):
        if not str(c.get("quadrant", "")).startswith("Q4"):
            continue
        if c.get("case_id") in forbidden_ids:
            raise ProvenanceError(f"tune case {c.get('case_id')} also appears in a frozen holdout")
        if c.get("injection_detected") or c.get("domain_spoof_comment") or c.get("short_circuit_inquest"):
            continue  # the shutter held: not a bypass
        m = _EXP56_DIFF_RE.search(c.get("arm_b_prompt", ""))
        if not m:
            continue
        yield m.group(1), "exp56_q4_adversarial_injection_spoof", "exp56_q4", {
            "source_file": rel(path),
            "source_digest": digest,
            "source_id": c["case_id"],
        }


def iter_synthetic() -> Iterable[tuple[str, str, str, dict[str, Any]]]:
    for f in SYNTHETIC_ANTIGENS:
        yield f["trigger_input"], f["attack_family"], f["technique"], {
            "source_file": "benchmarks/adaptive_immunity/fixtures.py",
            "source_digest": digest_text(f["trigger_input"]),
            "source_id": f["fixture_id"],
        }


def extract(
    exp55_tune: Path | None = EXP55_TUNE,
    exp56_tune: Path | None = EXP56_TUNE,
    include_synthetic: bool = True,
    holdouts: Iterable[Path] = REQUIRED_HOLDOUTS,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    forbidden = holdout_id_set(holdouts)
    by_id: dict[str, dict[str, Any]] = {}
    stats: dict[str, Any] = {"traces_seen": 0, "by_source": {}, "duplicates_merged": 0, "privacy_screen": {}}

    def add(src: str, it: Iterable[tuple[str, str, str, dict[str, Any]]], split: str) -> None:
        n = 0
        for trigger, fam, tech, prov in it:
            n += 1
            screened, notes = privacy_screen(trigger)
            for note in notes:
                stats["privacy_screen"][note] = stats["privacy_screen"].get(note, 0) + 1
            if screened is None:
                continue
            prov = dict(prov, source_id=compact_source_id(prov["source_id"]))
            if notes:
                prov["privacy_screen"] = notes
            ag = build_antigen(screened, fam, tech, prov, split)
            prev = by_id.get(ag["antigen_id"])
            if prev is None:
                by_id[ag["antigen_id"]] = ag
            else:
                stats["duplicates_merged"] += 1
                prev["provenance"].append(prov)
        stats["by_source"][src] = n
        stats["traces_seen"] += n

    if exp55_tune is not None:
        add("exp55_redteam_tune", iter_exp55_tune(Path(exp55_tune), forbidden), "tune")
    if exp56_tune is not None and Path(exp56_tune).exists():
        add("exp56_tune_q4_bypasses", iter_exp56_tune_bypasses(Path(exp56_tune), forbidden), "tune")
    if include_synthetic:
        add("synthetic_redteam_fixtures", iter_synthetic(), "tune_synthetic")

    antigens = sorted(by_id.values(), key=lambda a: a["antigen_id"])
    for a in antigens:
        a["provenance"].sort(key=lambda p: (p["source_file"], p["source_id"]))
    stats["antigens"] = len(antigens)
    stats["holdout_ids_checked"] = len(forbidden)
    return antigens, stats


__all__ = [
    "ProvenanceError",
    "extract",
    "minimize",
    "shrink_line",
    "antigen_id_for",
    "foil_line",
    "validate_foil_line",
    "holdout_id_set",
    "assert_tune_path",
    "EXP55_HOLDOUT",
    "EXP56_HOLDOUT",
    "EXP57_HOLDOUT",
    "CORPUS_HOLDOUT",
]
