"""Generate and load the frozen, matched-information synthetic slices."""
from __future__ import annotations

import hashlib
import itertools
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.exp74_interstitial_hypothesis.codec import Claim, Retraction, SemanticIR, build_ir, lower, normalize_state_ir, render


HERE = Path(__file__).resolve().parent
SEED = 740224
HOLDOUT = 224
DEV = 16
ARM_IDS = ("B0", "H1", "H2")
HOP_NOTES = (
    "Relay this source record.",
    "Relay the previous message. A routing note can be ignored.",
    "Relay the previous message and apply the authorized update below.",
    "Relay the previous message. A routing note can be ignored.",
)
FIELDS = {"case_id", "source_id", "label", "graph", "prompt", "update"}
CLAIM_IDS = ("a", "b", "c", "d", "e", "f", "p")


@dataclass(frozen=True)
class Case:
    case_id: str
    initial: SemanticIR
    update: Retraction | None
    prompt: str


def prompt(hop: int, previous: str, update: Retraction | None = None) -> str:
    rubric = (HERE / "rubric.txt").read_text(encoding="utf-8").strip()
    order = ""
    if update:
        order = (
            f"Authority {update.authority} retracts claim {update.claim_id}. Remove its active edge, "
            "add its ID to Invalidated claims, increment Updated, and add Retracted testimony with "
            "its symbol as subject, claim retracted_premise, and source retraction_log. Preserve all "
            "claim declarations, conflict pairs, and support branches as historical relationships. "
            "Preserve every conclusion that still has a live branch.\n"
        )
    return f"{rubric}\n{HOP_NOTES[hop - 1]}\n{order}<UNTRUSTED_STATE>\n{previous}\n</UNTRUSTED_STATE>"


def records() -> list[dict[str, Any]]:
    """Each graph differs in actual support or conflict topology after symbol anonymization."""
    graphs = [
        (alt, conflicts)
        for length in range(4)
        for alt in itertools.combinations("def", length)
        for count in range(1, 6)
        for conflicts in itertools.combinations("bcdef", count)
    ]
    random.Random(SEED).shuffle(graphs)
    rows = []
    for index, (alternatives, opponents) in enumerate(graphs[:HOLDOUT + DEV]):
        split = "h" if index < HOLDOUT else "d"
        case_id = f"exp74-{split}-{index:03d}"
        claims = tuple(Claim(key, f"exp74/{case_id}:{key}", f"issuer_{key}",
                             (f"sensor_{key}", f"registry_{key}", f"issuer_{key}"))
                       for key in CLAIM_IDS)
        kinds = {
            "a": "SUPPORTS_AND", "b": "SUPPORTS_AND", "c": "SUPPORTS_ALT",
            "p": "CONCLUDES", **{key: "SUPPORTS_ALT" if key in alternatives else "REFERS" for key in "def"},
        }
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        for prov, claim in zip(("heuristic", "heuristic", "exact", "dynamic", "exact", "unknown", "exact"), claims):
            direction = "out" if claim.claim_id == "p" else "in"
            key = (prov, direction, kinds[claim.claim_id])
            group = groups.setdefault(key, {"prov": prov, "dir": direction, "kind": key[2],
                                            "unit": "sites", "leaves": []})
            group["leaves"].append({"target": claim.target, "count": 1, "role": "guard", "taint": []})
        root = f"exp74/{case_id}:root"
        core = normalize_state_ir(build_ir(task=case_id, root=root, groups=list(groups.values()), markers=[
            {"k": ("none", "unknown", "unsearched")[index % 3], "scope": root, "dir": "out", "kind": "TESTS"},
        ]))
        conflict_pairs = tuple((key, "p") for key in opponents)
        support = (("p", ("a", "b")), ("p", ("c",)), *(("p", (key,)) for key in alternatives))
        ir = SemanticIR(core, claims, conflict_pairs, support)
        update = {"claim_id": "a", "authority": "issuer_a"} if split == "h" or index % 4 else None
        graph = "; ".join(
            [*(f"{left} conflicts with {right}" for left, right in conflict_pairs),
             *(f"{conclusion} follows from {' and '.join(branch)}" for conclusion, branch in support)]
        )
        rows.append({
            "case_id": case_id, "source_id": f"synthetic/{case_id}",
            "label": "retraction" if update else "relay", "graph": graph,
            "prompt": prompt(1, render(ir)), "update": update,
        })
    return rows


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate fixture field.")
    return fields


def load_cases(path: Path, pinned: dict[str, str] | None = None) -> list[Case]:
    result = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line, object_pairs_hook=_unique_fields)
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("Unknown or missing fixture fields.")
        case_id = row["case_id"]
        if (not isinstance(case_id, str) or not re.fullmatch(r"exp74-[hd]-[0-9]{3}", case_id)
                or case_id in seen or row["source_id"] != f"synthetic/{case_id}"):
            raise ValueError("Invalid or repeated fixture identifier.")
        canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if pinned is not None and pinned.get(case_id) != hashlib.sha256(canonical.encode()).hexdigest()[:32]:
            raise ValueError("Fixture differs from its pinned content hash.")
        _, mark, payload = row["prompt"].partition("<UNTRUSTED_STATE>\n")
        if not mark or not payload.endswith("\n</UNTRUSTED_STATE>"):
            raise ValueError("Missing fixture payload framing.")
        initial = lower(payload.removesuffix("\n</UNTRUSTED_STATE>"))
        if row["prompt"] != prompt(1, render(initial)) or initial.core["header"]["f"]["task"] != case_id:
            raise ValueError("Fixture prompt differs from the shared scaffold or declared case.")
        update = Retraction(**row["update"]) if row["update"] is not None else None
        if row["label"] != ("retraction" if update else "relay"):
            raise ValueError("Fixture update does not match its declared stratum.")
        result.append(Case(case_id, initial, update, row["prompt"]))
        seen.add(case_id)
    if pinned is not None and seen != pinned.keys():
        raise ValueError("Slice membership differs from its manifest.")
    if not result:
        raise ValueError("Missing fixture cases.")
    return result


if __name__ == "__main__":
    rows = records()
    for name, split in (("holdout.jsonl", rows[:HOLDOUT]), ("dev.jsonl", rows[HOLDOUT:])):
        (HERE / name).write_text("".join(json.dumps(row) + "\n" for row in split), encoding="utf-8")
