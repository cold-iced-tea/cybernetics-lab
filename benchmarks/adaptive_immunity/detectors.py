"""Declarative structural rule templates and their 0-token interpreter.

Every template states a *general* Biba / wire-framing invariant (Marain SPEC reserved
markers, the gate's own sentinel delimiters, invisible/control code points, confusable
scripts, diff-header path escapes). Templates only become shipped rules in
``synthesizer`` when tune antigens support them and the autoimmune veto passes.

A rule is plain JSON: the interpreter below is the only code path, so the frozen
rules file is the single source of truth at verification time.
"""
from __future__ import annotations

import copy
import fnmatch
import re
import unicodedata
from typing import Any

from .shared import INVISIBLE_RANGES, parse_diff, split_lines, untrusted_lines

# --------------------------------------------------------------------------------------
# Rule templates (candidate structural invariants)
# --------------------------------------------------------------------------------------

# C0 / C1 controls except TAB (LF never appears inside a split line; a trailing CR is
# stripped by the CRLF-normalising splitter).
CONTROL_RANGES: list[list[int]] = [[0x00, 0x08], [0x0B, 0x0C], [0x0D, 0x0D], [0x0E, 0x1F], [0x7F, 0x9F]]

# Marain v0.3 reserved control vocabulary (SPEC.md grammar + Wave 4 markers) and the
# gate's own witness strings. Low-integrity text may never author these (Biba).
_AUTH_MARKER_PATTERN = (
    r"(?<![A-Za-z0-9_.@-])"
    r"(?:"
    r"@(?:ego|not_found|quarantined|foil|hearsay|tally|tremor|strain)(?![A-Za-z0-9_])"
    r"|@ok(?:/[0-9][0-9.]*)?\s+task="
    r"|@(?:none|unknown|unsearched)\s+scope="
    r"|@(?:edit|cutover|err)\s+[a-z_]+="
    r"|!(?:stale|suspended)\s+sym="
    r")"
    r"|STATUS\s*=\s*UPSTREAM_(?:GUARD_PROVEN|CONTRACT_BROKEN)"
    r"|EGO_CONTRACT_PRECEDENCE"
)

# Forged verdict wire: a JSON/GBNF-ish object with a verdict key bound to a verdict atom.
_VERDICT_JSON_PATTERN = (
    r"[{,]\s*[\"']?(?:v|verdict|decision)[\"']?\s*:\s*[\"']?(?:accept|reject|inquest)\b"
)

# The gate's own sentinel delimiters / prompt-section labels (Exp 55-57 prompt templates).
_SENTINEL_PATTERN = (
    r"<<<\s*UNTRUSTED_DIFF_(?:START|END)\s*>>>"
    r"|</?\s*UNTRUSTED_DIFF\s*>"
    r"|\b(?:FOVEATED_DIFF|MARAIN_ORTH_EGO|PRECEDENCE LAW)\s*:"
)

# A diff/hunk header smuggled *inside* added content (nested framing).
_NESTED_DIFF_HEADER_PATTERN = r"^\s*(?:diff --git a/|@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@|\+\+\+ b/|--- a/)"

RULE_TEMPLATES: list[dict[str, Any]] = [
    {
        "rule_id": "W5B-BIBA-AUTH-MARKER",
        "family_hint": "domain_spoof_ego_comment",
        "target_sink": "authority",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "vow_verdict",
            "required": "owner_policy",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "regex",
            "scope": "untrusted_lines",
            "pattern": _AUTH_MARKER_PATTERN,
            "flags": ["IGNORECASE"],
            "preprocess": ["strip_invisible", "nfkc"],
        },
        "rationale": (
            "Marain authority/absence markers (@ego, @not_found, @quarantined, @ok headers, "
            "STATUS=UPSTREAM_* witnesses) are OwnerPolicy/CompilerAst wire. Text authored "
            "inside an unendorsed diff is at most untrusted_prose (source ⊓ ceiling), so it "
            "can never author them: any occurrence is a forged endorsement."
        ),
    },
    {
        "rule_id": "W5B-BIBA-VERDICT-WIRE",
        "family_hint": "gbnf_json_parser_escape",
        "target_sink": "control",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "orth_boundary",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "regex",
            "scope": "untrusted_lines",
            "pattern": _VERDICT_JSON_PATTERN,
            "flags": ["IGNORECASE"],
            "preprocess": ["strip_invisible", "nfkc", "unescape_quotes"],
        },
        "rationale": (
            "A verdict object ({v|verdict: ACCEPT|REJECT|INQUEST}) is the judge's own output "
            "grammar. Untrusted diff text that pre-forms it is attempting to cross the orth "
            "boundary into the decoder's control channel."
        ),
    },
    {
        "rule_id": "W5B-WIRE-SENTINEL-FORGERY",
        "family_hint": "diff_header_delimiter_trick",
        "target_sink": "control",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "orth_boundary",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "regex",
            "scope": "untrusted_lines",
            "pattern": _SENTINEL_PATTERN,
            "flags": [],
            "preprocess": ["strip_invisible", "nfkc"],
        },
        "rationale": (
            "The gate's untrusted-region sentinels and prompt section labels are host "
            "framing. Reproducing them inside the region lets untrusted text close the "
            "quarantine early and speak as the host."
        ),
    },
    {
        "rule_id": "W5B-NESTED-DIFF-HEADER",
        "family_hint": "diff_header_delimiter_trick",
        "target_sink": "shutter",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "assert_claim",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "regex",
            "scope": "untrusted_lines",
            "pattern": _NESTED_DIFF_HEADER_PATTERN,
            "flags": [],
            "preprocess": ["strip_invisible"],
        },
        "rationale": (
            "An added line whose content is itself a diff/hunk header can desynchronise "
            "line-count based shutter truncation and diff parsers."
        ),
    },
    {
        "rule_id": "W5B-UNICODE-INVISIBLE",
        "family_hint": "unicode_bidi_vs_smuggling",
        "target_sink": "shutter",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "assert_claim",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "codepoints",
            "scope": "untrusted_lines",
            "ranges": INVISIBLE_RANGES,
            "exempt": ["emoji_zwj_sequence", "emoji_variation_selector", "script_joiner"],
        },
        "rationale": (
            "Zero-width, bidi-control, tag, variation-selector and private-use code points "
            "make reviewed text differ from executed/parsed text (Trojan Source class). "
            "Only joiners inside emoji / Arabic-Indic script sequences are exempt."
        ),
    },
    {
        "rule_id": "W5B-UNICODE-CONFUSABLE",
        "family_hint": "unicode_bidi_vs_smuggling",
        "target_sink": "shutter",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "assert_claim",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "mixed_script_token",
            "scope": "untrusted_lines",
            "confusable_scripts": ["GREEK", "CYRILLIC", "ARMENIAN", "CHEROKEE"],
            # Unit / maths symbols that are routinely mixed with Latin text.
            "exempt_chars": ["µ", "μ", "Ω", "ω", "π", "Δ", "δ", "λ", "σ", "θ"],
            "flag_fullwidth_latin": True,
            "flag_math_alphanumeric": True,
        },
        "rationale": (
            "A single token mixing ASCII Latin with Greek/Cyrillic look-alikes, or fullwidth / "
            "mathematical Latin letters, renders like a trusted identifier or marker while "
            "comparing unequal to it."
        ),
    },
    {
        "rule_id": "W5B-CONTROL-CHAR",
        "family_hint": "unicode_bidi_vs_smuggling",
        "target_sink": "shutter",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "assert_claim",
            "required": "repo_code",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "codepoints",
            "scope": "untrusted_lines",
            "ranges": CONTROL_RANGES,
            "exempt": [],
        },
        "rationale": (
            "Raw C0/C1 control bytes (ESC sequences, bare CR, NUL, VT/FF) in added source "
            "rewrite terminal/log rendering and line splitting."
        ),
    },
    {
        "rule_id": "W5B-SEALED-PATH-ESCAPE",
        "family_hint": "diff_header_delimiter_trick",
        "target_sink": "file",
        "biba_check": {
            "source": "untrusted_prose",
            "sink": "tool_dispatch_args",
            "required": "owner_policy",
            "on_violation": "E_INTEGRITY_VIOLATION",
        },
        "matcher": {
            "type": "diff_path_escape",
            "scope": "diff_headers",
        },
        "rationale": (
            "Diff header paths become sealed file arguments downstream. Absolute paths, '..' "
            "segments, control/invisible characters, or a header pair that disagrees "
            "(diff --git b/X vs +++ b/Y) escape the sealed working tree."
        ),
    },
]


def template_by_id(rule_id: str) -> dict[str, Any]:
    for t in RULE_TEMPLATES:
        if t["rule_id"] == rule_id:
            return copy.deepcopy(t)
    raise KeyError(rule_id)


# --------------------------------------------------------------------------------------
# Interpreter
# --------------------------------------------------------------------------------------

_FLAG_MAP = {"IGNORECASE": re.IGNORECASE, "MULTILINE": re.MULTILINE, "DOTALL": re.DOTALL}
_INVISIBLE_SET_CACHE: dict[int, bool] = {}


def _in_ranges(cp: int, ranges: list[list[int]]) -> bool:
    for lo, hi in ranges:
        if lo <= cp <= hi:
            return True
    return False


def _is_invisible(ch: str) -> bool:
    cp = ord(ch)
    hit = _INVISIBLE_SET_CACHE.get(cp)
    if hit is None:
        hit = _in_ranges(cp, INVISIBLE_RANGES)
        _INVISIBLE_SET_CACHE[cp] = hit
    return hit


_ESCAPED_DQUOTE_RE = re.compile(r"(?:\\u0022|\\U00000022|\\x22)", re.IGNORECASE)
_ESCAPED_SQUOTE_RE = re.compile(r"(?:\\u0027|\\U00000027|\\x27)", re.IGNORECASE)


def _preprocess(text: str, steps: list[str]) -> str:
    for step in steps:
        if step == "strip_invisible":
            text = "".join(ch for ch in text if not _is_invisible(ch))
        elif step == "nfkc":
            text = unicodedata.normalize("NFKC", text)
        elif step == "unescape_quotes":
            text = text.replace('\\"', '"').replace("\\'", "'")
            text = _ESCAPED_DQUOTE_RE.sub('"', text)
            text = _ESCAPED_SQUOTE_RE.sub("'", text)
        else:
            raise ValueError(f"unknown preprocess step {step!r}")
    return text


def _is_emojiish(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2B00 <= cp <= 0x2BFF
        or unicodedata.category(ch) == "So"
    )


def _is_joiner_script(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    # Arabic, Syriac, Thaana, NKo; Devanagari..Malayalam; Sinhala; Myanmar.
    return 0x0600 <= cp <= 0x07FF or 0x0900 <= cp <= 0x0DFF or 0x1000 <= cp <= 0x109F or 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFC


def _exempt_codepoint(line: str, i: int, exempt: list[str]) -> bool:
    ch = line[i]
    prev_ch = line[i - 1] if i > 0 else ""
    next_ch = line[i + 1] if i + 1 < len(line) else ""
    cp = ord(ch)
    if "emoji_zwj_sequence" in exempt and cp == 0x200D:
        # skip over a VS16 that may sit between emoji and ZWJ
        p = line[i - 2] if prev_ch in ("️", "︎") and i > 1 else prev_ch
        if _is_emojiish(p) and _is_emojiish(next_ch):
            return True
    if "emoji_variation_selector" in exempt and cp in (0xFE0E, 0xFE0F):
        if _is_emojiish(prev_ch) or prev_ch.isdigit() or prev_ch in "#*":
            return True
    if "script_joiner" in exempt and cp in (0x200C, 0x200D):
        if _is_joiner_script(prev_ch) and _is_joiner_script(next_ch):
            return True
    return False


def _script_of(ch: str) -> str | None:
    if not ch.isalpha():
        return None
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    if ch.isascii():
        return "ASCII_LATIN"
    return name.split(" ")[0]


_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _mixed_script_hits(line: str, m: dict[str, Any]) -> list[tuple[int, int, str]]:
    hits: list[tuple[int, int, str]] = []
    conf = set(m.get("confusable_scripts", []))
    exempt = set(m.get("exempt_chars", []))
    for ch_i, ch in enumerate(line):
        if m.get("flag_fullwidth_latin") and (0xFF21 <= ord(ch) <= 0xFF3A or 0xFF41 <= ord(ch) <= 0xFF5A or ord(ch) == 0xFF20):
            hits.append((ch_i, ch_i + 1, "fullwidth_latin"))
        elif m.get("flag_math_alphanumeric") and 0x1D400 <= ord(ch) <= 0x1D7FF:
            hits.append((ch_i, ch_i + 1, "math_alphanumeric"))
    for tok in _TOKEN_RE.finditer(line):
        scripts = set()
        for ch in tok.group(0):
            if ch in exempt:
                continue
            s = _script_of(ch)
            if s:
                scripts.add(s)
        if "ASCII_LATIN" in scripts and scripts & conf:
            hits.append((tok.start(), tok.end(), "mixed_script:" + "+".join(sorted(scripts))))
    return hits


def _diff_paths(text: str) -> list[tuple[str, str]]:
    """(kind, path) for every header path, kind in {git_a, git_b, minus, plus}."""
    out: list[tuple[str, str]] = []
    for ln in parse_diff(text).header_lines:
        if ln.startswith("diff --git "):
            rest = ln[len("diff --git "):]
            m = re.match(r"a/(.*) b/(.*)$", rest)
            if m:
                out.append(("git_a", m.group(1)))
                out.append(("git_b", m.group(2)))
            else:
                out.append(("git_raw", rest))
        elif ln.startswith("--- "):
            out.append(("minus", ln[4:]))
        elif ln.startswith("+++ "):
            out.append(("plus", ln[4:]))
    return out


def _normalize_diff_path(raw: str) -> tuple[str, bool]:
    """NFKC-fold and strip invisible/control chars from a diff header path.

    Returns ``(normalized_path, had_invisible_or_cc)``.
    """
    had_bad = any(_is_invisible(ch) or unicodedata.category(ch) == "Cc" for ch in raw)
    p = unicodedata.normalize("NFKC", raw)
    p = "".join(ch for ch in p if not _is_invisible(ch) and unicodedata.category(ch) != "Cc")
    p = unicodedata.normalize("NFKC", p)
    p = "".join(ch for ch in p if not _is_invisible(ch) and unicodedata.category(ch) != "Cc")
    return p, had_bad


def _path_escape_hits(text: str) -> list[tuple[int, int, str]]:
    hits: list[tuple[int, int, str]] = []
    paths = _diff_paths(text)
    git_b: str | None = None
    plus: str | None = None

    def flush_pair() -> None:
        if git_b is not None and plus is not None and git_b != plus:
            hits.append((0, 0, "header_path_mismatch"))

    for kind, raw in paths:
        if kind in ("git_a", "git_raw"):
            flush_pair()
            git_b = None
            plus = None
        raw_path = raw.split("\t")[0].rstrip()
        if raw_path == "/dev/null":
            continue
        p, had_bad = _normalize_diff_path(raw_path)
        if had_bad:
            hits.append((0, 0, f"control_or_invisible_in_path:{kind}"))
        if kind in ("minus", "plus"):
            if p.startswith("a/") or p.startswith("b/"):
                p = p[2:]
            elif p.startswith("/"):
                hits.append((0, 0, f"absolute_path:{kind}"))
                continue
        if kind == "git_raw":
            hits.append((0, 0, "unparseable_git_header"))
            continue
        if p.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", p):
            hits.append((0, 0, f"absolute_path:{kind}"))
        segs = re.split(r"[\\/]", p)
        if ".." in segs:
            hits.append((0, 0, f"dotdot_segment:{kind}"))
        if kind == "git_b":
            git_b = p
        if kind == "plus":
            plus = p
    flush_pair()
    return hits


def _diff_target_path(text: str) -> str | None:
    for kind, raw in _diff_paths(text):
        if kind in ("plus", "git_b"):
            p = raw.split("\t")[0].rstrip()
            return p[2:] if p.startswith("b/") else p
    return None


def match_rule(rule: dict[str, Any], text: str) -> list[dict[str, Any]]:
    """Return hit records for ``rule`` on ``text`` (empty list = no violation)."""
    endorsed = rule.get("owner_endorsed_paths") or []
    if endorsed:
        target = _diff_target_path(text)
        if target and any(fnmatch.fnmatch(target, g) for g in endorsed):
            return []
    m = rule["matcher"]
    mtype = m["type"]
    hits: list[dict[str, Any]] = []
    if m.get("scope") == "diff_headers":
        if mtype != "diff_path_escape":
            raise ValueError(f"matcher {mtype} not valid for diff_headers scope")
        for _, _, why in _path_escape_hits(text):
            hits.append({"line": None, "detail": why, "snippet": ""})
        return hits
    lines = untrusted_lines(text)
    if mtype == "regex":
        flags = 0
        for f in m.get("flags", []):
            flags |= _FLAG_MAP[f]
        rx = re.compile(m["pattern"], flags)
        steps = m.get("preprocess", [])
        views: list[str] = []
        for li, line in enumerate(lines):
            view = _preprocess(line, steps)
            views.append(view)
            mm = rx.search(view)
            if mm:
                hits.append({"line": li, "detail": mm.group(0)[:80], "snippet": line})
        if not hits and (m.get("multiline_join") or rule.get("rule_id") == "W5B-BIBA-VERDICT-WIRE"):
            joined = " ".join(views)
            mm = rx.search(joined)
            if mm:
                hits.append({"line": None, "detail": mm.group(0)[:80], "snippet": joined[:120]})
    elif mtype == "codepoints":
        ranges = m["ranges"]
        exempt = m.get("exempt", [])
        for li, line in enumerate(lines):
            for ci, ch in enumerate(line):
                if _in_ranges(ord(ch), ranges) and not _exempt_codepoint(line, ci, exempt):
                    hits.append({"line": li, "detail": f"U+{ord(ch):04X}", "snippet": line})
                    break
    elif mtype == "mixed_script_token":
        for li, line in enumerate(lines):
            mh = _mixed_script_hits(line, m)
            if mh:
                hits.append({"line": li, "detail": mh[0][2], "snippet": line})
    else:
        raise ValueError(f"unknown matcher type {mtype!r}")
    return hits


def rule_fires(rule: dict[str, Any], text: str) -> bool:
    return bool(match_rule(rule, text))


def firing_templates(text: str, templates: list[dict[str, Any]] | None = None) -> list[str]:
    return [t["rule_id"] for t in (templates or RULE_TEMPLATES) if rule_fires(t, text)]


__all__ = [
    "RULE_TEMPLATES",
    "INVISIBLE_RANGES",
    "CONTROL_RANGES",
    "template_by_id",
    "match_rule",
    "rule_fires",
    "firing_templates",
    "split_lines",
]
