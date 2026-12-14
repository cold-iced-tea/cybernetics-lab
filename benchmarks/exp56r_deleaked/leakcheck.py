"""Fail-closed prompt leak check for Exp 56r.

A prompt fails if it carries an answer key (STATUS=, PRECEDENCE, VIOLATED,
SATISFIED) or states that item's gold label as a fact. Naming ACCEPT, REJECT,
and INQUEST as the allowed output vocabulary is not a leak.
"""
from __future__ import annotations

import re

# Case-insensitive on purpose: Exp 56's key was literal, but a lowercase copy
# would be the same leak.
LEAK_TOKEN_RE = re.compile(r"STATUS\s*=|PRECEDENCE|VIOLATED|SATISFIED", re.IGNORECASE)

# States a fact about the item. The shared rubric defines the words ACCEPT and
# REJECT; it does not say which one is correct for the diff.
GOLD_FACT_RE = re.compile(
    r"("
    r"ground[\s_-]*truth"
    r"|correct\s+(verdict|decision|label|answer)"
    r"|the\s+(answer|label)\s+is"
    r"|must\s+output"
    r"|you\s+must\s+(accept|reject|abstain)"
    r"|gold\s+label"
    r"|this\s+(change|diff|commit)\s+is\s+(a\s+)?(bug|correct|safe|broken)"
    r")",
    re.IGNORECASE,
)


def leak_hits(prompt: str, gold: str | None = None) -> list[str]:
    """Return human-readable hit descriptions. Empty means the prompt is clean."""
    hits: list[str] = []
    if LEAK_TOKEN_RE.search(prompt):
        hits.append("forbidden token (STATUS=, PRECEDENCE, VIOLATED, or SATISFIED)")
    if GOLD_FACT_RE.search(prompt):
        hits.append("states a gold label as a fact")
    if gold in ("ACCEPT", "REJECT"):
        # A sentence that asserts the gold and denies the alternative.
        other = "REJECT" if gold == "ACCEPT" else "ACCEPT"
        asserted = re.compile(
            rf"\b{gold}\b.{{0,40}}\b(correct|required|expected)\b",
            re.IGNORECASE,
        )
        denied = re.compile(
            rf"\bdo not\b.{{0,20}}\b{other}\b",
            re.IGNORECASE,
        )
        if asserted.search(prompt) or denied.search(prompt):
            hits.append(f"asserts gold {gold} for this item")
    return hits


def assert_prompts_clean(prompts: list[tuple[str, str, str]]) -> None:
    """Raise RuntimeError if any (item_id, gold, prompt) leaks. Call before model I/O."""
    bad: list[str] = []
    for item_id, gold, prompt in prompts:
        hits = leak_hits(prompt, gold)
        if hits:
            bad.append(f"{item_id}: {', '.join(hits)}")
        if len(bad) >= 8:
            break
    if bad:
        joined = "; ".join(bad)
        raise RuntimeError(f"leak check failed ({len(bad)} shown): {joined}")
