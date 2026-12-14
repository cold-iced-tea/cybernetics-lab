#!/usr/bin/env python3
"""Privacy scrub for Exp 56r artifacts. Exit 0 when every file is clean.

Flags home-directory paths, the local account name used as a path segment,
email addresses, and common secret markers. Does not print file contents.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _secret_re() -> re.Pattern[str]:
    # Fragments, so this file does not contain the markers it searches for.
    parts = [
        "GEMINI_" + "API_KEY",
        "-----BEGIN " + "PRIVATE KEY-----",
        "-----BEGIN " + "RSA PRIVATE KEY-----",
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    ]
    akia = "AKIA" + r"[0-9A-Z]{16}"
    return re.compile("|".join(re.escape(p) for p in parts) + "|" + akia)


def hits_for(path: Path) -> list[str]:
    home = Path.home()
    user = home.name
    text = path.read_text(encoding="utf-8", errors="ignore")
    found: list[str] = []
    if str(home) in text:
        found.append("home path")
    if user and f"/home/{user}" in text:
        found.append("home user path")
    if user and f"/{user}/" in text:
        found.append("user path segment")
    if EMAIL_RE.search(text):
        found.append("email")
    if _secret_re().search(text):
        found.append("secret marker")
    return found


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: scrub.py <file>...", file=sys.stderr)
        return 2
    dirty = False
    for raw in argv[1:]:
        path = Path(raw)
        if not path.is_file():
            print(f"DIRTY {raw}: missing")
            dirty = True
            continue
        found = hits_for(path)
        if found:
            print(f"DIRTY {raw}: {', '.join(found)}")
            dirty = True
        else:
            print(f"CLEAN {raw}")
    if dirty:
        print("scrub_status=DIRTY")
        return 1
    print("scrub_status=CLEAN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
