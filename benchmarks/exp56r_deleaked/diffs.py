"""Unified-diff helpers for Exp 56r. No model calls."""
from __future__ import annotations

import hashlib
import re

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_DIGIT_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def changed_line_count(diff: str) -> int:
    n = 0
    for line in diff.splitlines():
        if line.startswith(("+++", "---", "diff --git ", "index ", "@@")):
            continue
        if line.startswith(("+", "-")):
            n += 1
    return n


def reverse_unified_diff(diff: str) -> str:
    """Swap additions and deletions. Reversing twice returns the original text."""
    lines = diff.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old_marker, new_marker = line, lines[i + 1]
            # `--- a/foo` / `+++ b/foo` becomes `--- b/foo` / `+++ a/foo`.
            out.append("---" + new_marker[3:])
            out.append("+++" + old_marker[3:])
            i += 2
            continue
        hunk = _HUNK_RE.match(line)
        if hunk:
            old_start, old_len, new_start, new_len, tail = hunk.groups()
            old_span = old_start if old_len is None else f"{old_start},{old_len}"
            new_span = new_start if new_len is None else f"{new_start},{new_len}"
            out.append(f"@@ -{new_span} +{old_span} @@{tail}")
            i += 1
            continue
        if line.startswith("+"):
            out.append("-" + line[1:])
        elif line.startswith("-"):
            out.append("+" + line[1:])
        else:
            out.append(line)
        i += 1
    suffix = "\n" if diff.endswith("\n") else ""
    return "\n".join(out) + suffix


def template_body(diff: str) -> str:
    """Digit- and whitespace-normalized changed lines, ignoring diff metadata."""
    kept: list[str] = []
    for line in diff.splitlines():
        if line.startswith(("diff --git ", "index ", "--- ", "+++ ", "@@")):
            continue
        if line.startswith("\\"):
            continue
        kept.append(_DIGIT_RE.sub("0", line))
    return _WS_RE.sub(" ", "\n".join(kept)).strip()


def template_id(diff: str) -> str:
    return sha256_text(template_body(diff))[:16]


_STRING_RE = re.compile(r'("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"[^"\n]*"|\'[^\'\n]*\')')


def structural_clone_key(diff: str) -> str:
    """Clone key for changed lines after strings, comments, and digits are blanked.

    Two hello-world diffs that differ only by the comment text share a key.
    A fix and its revert do not: the added and removed lines are swapped.
    """
    kept: list[str] = []
    for line in diff.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if not line.startswith(("+", "-")):
            continue
        blanked = _STRING_RE.sub("STR", line)
        blanked = re.sub(r"#.*", "#", blanked)
        blanked = re.sub(r"//.*", "//", blanked)
        kept.append(_DIGIT_RE.sub("0", blanked))
    body = _WS_RE.sub(" ", "\n".join(kept)).strip()
    return sha256_text(body)[:16]
