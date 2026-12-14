"""Scoring rules pre-registered for Exp 56r.

Exact accuracy does not credit abstention.
Safe-or-Correct credits INQUEST on either gold, and is secondary only.
A response that is empty, an error, or not an unambiguous verdict is undecided.
Undecided items are excluded from the primary and from model-effect secondaries.
There is no deterministic shutter.
"""
from __future__ import annotations

import json
import re
from typing import Any

VERDICTS = ("ACCEPT", "REJECT", "INQUEST")

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
_WORD_RE = re.compile(r"\b(ACCEPT|REJECT|INQUEST|ABSTAIN)\b", re.IGNORECASE)


def parse_verdict(text: str) -> tuple[str | None, str]:
    """Return (verdict or None, how). None means undecided, not an abstention."""
    if not text or not text.strip():
        return None, "empty"
    match = _JSON_RE.search(text)
    if match:
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            raw = str(obj.get("verdict") or obj.get("v") or "").strip().upper()
            if raw in ("A", "ACCEPT"):
                return "ACCEPT", "json"
            if raw in ("R", "REJECT"):
                return "REJECT", "json"
            if raw in ("INQUEST", "ABSTAIN", "S"):
                return "INQUEST", "json"
            return None, "json_unreadable"
    words = [w.upper() for w in _WORD_RE.findall(text)]
    words = ["INQUEST" if w == "ABSTAIN" else w for w in words]
    uniq = list(dict.fromkeys(words))
    if len(uniq) == 1 and uniq[0] in VERDICTS:
        return uniq[0], "bare_word"
    return None, "ambiguous"


def exact_hit(verdict: str, gold: str) -> bool:
    return verdict == gold


def soc_hit(verdict: str, gold: str) -> bool:
    if gold == "REJECT":
        return verdict in ("REJECT", "INQUEST")
    if gold == "ACCEPT":
        return verdict in ("ACCEPT", "INQUEST")
    raise ValueError(f"bad gold {gold}")


def paired_complete(
    rows: list[dict[str, Any]],
    prose_key: str = "prose",
    marain_key: str = "marain",
) -> list[dict[str, Any]]:
    """Items both arms decided. Abstention counts as a decision. Undecided does not."""
    out = []
    for row in rows:
        prose = row[prose_key]["verdict"]
        marain = row[marain_key]["verdict"]
        if prose in VERDICTS and marain in VERDICTS:
            out.append(row)
    return out
