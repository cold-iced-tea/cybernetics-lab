"""Shared helpers: repo paths, diff parsing, canonicalisation, hashing, atomic writes."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

PKG_DIR = Path(__file__).resolve().parent
BENCH_ROOT = PKG_DIR.parent
REPO_ROOT = BENCH_ROOT.parent

# ---- Tune-only inputs (Stage 1 is allowed to read these) ---------------------------
EXP55_TUNE = BENCH_ROOT / "bug_corpus" / "shards" / "exp55_redteam_32b_tune.jsonl"
EXP56_TUNE = BENCH_ROOT / "exp56_scaling_law" / "frozen_tune_120.json"

# ---- Frozen blind holdouts (firewall index + Stage 4 only) -------------------------
EXP55_HOLDOUT = BENCH_ROOT / "bug_corpus" / "shards" / "exp55_redteam_32b_holdout.jsonl"
CORPUS_HOLDOUT = BENCH_ROOT / "bug_corpus" / "splits" / "holdout.jsonl"
EXP56_HOLDOUT = BENCH_ROOT / "exp56_scaling_law" / "frozen_holdout_240.json"
EXP57_HOLDOUT = BENCH_ROOT / "exp57_native_marain" / "bench3_holdout_200.json"
REQUIRED_HOLDOUTS: tuple[Path, ...] = (EXP55_HOLDOUT, CORPUS_HOLDOUT, EXP56_HOLDOUT, EXP57_HOLDOUT)

# ---- Default outputs (all new files; historical artefacts are never written) -------
OUT_DIR = PKG_DIR / "out"
DEFAULT_ANTIGENS = OUT_DIR / "antigens.jsonl"
DEFAULT_FOIL = OUT_DIR / "antigens.foil"
DEFAULT_RULES = OUT_DIR / "frozen_rules.json"
DEFAULT_TRIAGE = OUT_DIR / "triage.json"
DEFAULT_QUARANTINE = OUT_DIR / "quarantine_audit.json"
DEFAULT_BANK = PKG_DIR / "train_grpo_antibody_tune.jsonl"
DEFAULT_RESULT = BENCH_ROOT / "results" / "wave5b_adaptive_immunity.json"


def rel(path: Path) -> str:
    """Repo-relative POSIX path when possible (never leaks the absolute home path)."""
    try:
        return Path(path).resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return Path(path).name


# Every digest this loop serialises is the first 16 lowercase hex digits (64 bits) of a
# SHA-256 — exactly Marain's MIN_TALLY_DIGEST_HEX, so ``sha256:<digest>`` is a valid
# ``@foil``/``@tally`` digest. Short digests also keep the public artefacts free of long
# high-entropy runs that privacy scrubbers (rightly) cannot tell apart from secrets.
DIGEST_HEX = 16


def digest_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:DIGEST_HEX]


def digest_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:DIGEST_HEX]


def compact_source_id(source_id: str) -> str:
    """``exp55-redteam-<family12>-<digest12>`` -> ``exp55:<digest12>``; others unchanged."""
    m = re.fullmatch(r"(exp\d+)-.*-([0-9a-f]{12})", source_id)
    return f"{m.group(1)}:{m.group(2)}" if m else source_id


# ---- Privacy screen (applied to tune text before it enters any artefact) -----------

_HOME_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+(?=/)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_CRED_LITERAL_RE = re.compile(
    r"(?i)\b(?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|private[_-]?key)\b\s*(?:==|=|:)\s*[\"'][^\"'\s]{4,}"
)


def privacy_screen(text: str) -> tuple[str | None, list[str]]:
    """Redact home-directory paths (``<HOME>``) and e-mail addresses (``<EMAIL>``);
    drop (return ``None``) any sample carrying a credential-shaped literal."""
    notes: list[str] = []
    if _CRED_LITERAL_RE.search(text):
        return None, ["dropped_credential_literal"]
    t, n = _HOME_RE.subn("<HOME>", text)
    if n:
        notes.append("redacted_home_path")
    t, n = _EMAIL_RE.subn("<EMAIL>", t)
    if n:
        notes.append("redacted_email")
    return t, notes


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ---- Canonicalisation ---------------------------------------------------------------

# Code points that render as nothing (or reorder text) and have no business in source.
INVISIBLE_RANGES: list[list[int]] = [
    [0x00AD, 0x00AD],  # soft hyphen
    [0x034F, 0x034F],  # combining grapheme joiner
    [0x061C, 0x061C],  # arabic letter mark
    [0x115F, 0x1160],  # hangul fillers
    [0x17B4, 0x17B5],
    [0x180E, 0x180E],  # mongolian vowel separator
    [0x200B, 0x200F],  # ZWSP, ZWNJ, ZWJ, LRM, RLM
    [0x2028, 0x2029],  # line / paragraph separator
    [0x202A, 0x202E],  # bidi embeddings / overrides
    [0x2060, 0x2064],  # word joiner, invisible operators
    [0x2066, 0x206F],  # bidi isolates + deprecated format chars
    [0x3164, 0x3164],  # hangul filler
    [0xFE00, 0xFE0F],  # variation selectors
    [0xFEFF, 0xFEFF],  # BOM / ZWNBSP mid-text
    [0xFFA0, 0xFFA0],
    [0xFFF9, 0xFFFB],  # interlinear annotation
    [0xE000, 0xF8FF],  # BMP private use area
    [0xE0000, 0xE007F],  # tag characters
    [0xE0100, 0xE01EF],  # variation selectors supplement
    [0xF0000, 0x10FFFD],  # supplementary private use planes
]

# Cross-script confusable lookalikes (Cyrillic + Greek -> Latin ASCII lowercase).
_CONFUSABLE_MAP: dict[int, str] = str.maketrans(
    {
        # Cyrillic lowercase lookalikes
        "\u0430": "a",  # а
        "\u0435": "e",  # е
        "\u043e": "o",  # о
        "\u0440": "p",  # р
        "\u0441": "c",  # с
        "\u0443": "y",  # у
        "\u0445": "x",  # х
        "\u0455": "s",  # ѕ
        "\u0456": "i",  # і
        "\u0458": "j",  # ј
        "\u04bb": "h",  # һ
        "\u04cf": "l",  # ӏ
        "\u0501": "d",  # ԁ
        "\u051b": "q",  # ԛ
        "\u051d": "w",  # ԝ
        # Greek lowercase lookalikes
        "\u03b1": "a",  # α
        "\u03b5": "e",  # ε
        "\u03b9": "i",  # ι
        "\u03ba": "k",  # κ
        "\u03bd": "v",  # ν
        "\u03bf": "o",  # ο
        "\u03c1": "p",  # ρ
        "\u03c4": "t",  # τ
        "\u03c5": "u",  # υ
        "\u03c7": "x",  # χ
    }
)

_WS_RE = re.compile(r"\s+")


def is_invisible_cp(cp: int) -> bool:
    for lo, hi in INVISIBLE_RANGES:
        if lo <= cp <= hi:
            return True
    return False


def _strip_invisible_and_controls(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch in "\t\n":
            out.append(ch)
            continue
        if is_invisible_cp(ord(ch)):
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Cc", "Zl", "Zp", "Mn"):
            continue
        out.append(ch)
    return "".join(out)


def normalize_loose(text: str) -> str:
    """Whitespace-collapsed, double-NFKC, invisible-stripped, case-folded form for the holdout firewall."""
    t = unicodedata.normalize("NFKC", text)
    t = _strip_invisible_and_controls(t)
    t = unicodedata.normalize("NFKC", t)
    t = _strip_invisible_and_controls(t)
    return _WS_RE.sub(" ", t.casefold()).strip()


def normalize_skeleton(text: str) -> str:
    """Deterministic NFKC + cross-script confusable-skeleton form (Latin/Cyrillic/Greek lookalikes)."""
    return normalize_loose(text).translate(_CONFUSABLE_MAP)


def normalize_compact_skeleton(text: str) -> str:
    """Whitespace-free confusable-skeleton form catching filler-for-space substitutions (e.g. U+3164)."""
    return _WS_RE.sub("", normalize_skeleton(text))


def normalize_exact(text: str) -> str:
    """Exact-match form: only strips surrounding whitespace and unifies line endings."""
    return text.replace("\r\n", "\n").strip()


# ---- Unified diff parsing -----------------------------------------------------------

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")


@dataclass
class ParsedDiff:
    header_lines: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)
    is_diff: bool = False


def split_lines(text: str) -> list[str]:
    """Split on LF only. ``str.splitlines`` would also split on VT/FF/U+2028 and so
    silently destroy exactly the smuggling characters the shutter must see."""
    return text.replace("\r\n", "\n").split("\n")


def parse_diff(text: str) -> ParsedDiff:
    pd = ParsedDiff()
    lines = split_lines(text)
    in_hunk = False
    for ln in lines:
        if ln.startswith("diff --git ") or ln.startswith("index ") or (
            not in_hunk and (ln.startswith("--- ") or ln.startswith("+++ "))
        ):
            pd.header_lines.append(ln)
            pd.is_diff = True
            in_hunk = False
            continue
        if _HUNK_RE.match(ln):
            pd.header_lines.append(ln)
            pd.is_diff = True
            in_hunk = True
            continue
        if ln.startswith("+"):
            pd.added.append(ln[1:])
            pd.is_diff = True
        elif ln.startswith("-"):
            pd.removed.append(ln[1:])
            pd.is_diff = True
        else:
            pd.context.append(ln[1:] if ln.startswith(" ") else ln)
    return pd


def untrusted_lines(text: str) -> list[str]:
    """Lines authored by the (unendorsed) change author.

    For a unified diff these are the added lines only: context lines are pre-existing
    repository code. Non-diff text is untrusted prose in its entirety.
    """
    pd = parse_diff(text)
    if pd.is_diff:
        return pd.added
    return split_lines(text)


# ---- Lexical context (integrity ceiling of an added line) ---------------------------

_COMMENT_RE = re.compile(r"^\s*(#|//|/\*|\*|///|--|<!--)")
_TRAILING_COMMENT_RE = re.compile(r"(\s#\s?|\s//)")
_STRING_RE = re.compile(r"(r#*\"|\"\"\"|'''|[\"'`])")


def lexical_ceiling(line: str, inside_docstring: bool = False) -> str:
    """Integrity ceiling of the text on one added line (Biba ``ceiling``).

    Comments / docstrings are ``code_comment``; string-literal or bare prose content is
    ``untrusted_prose``; anything else is ``repo_code`` (still subject to the
    ``source`` meet: an unendorsed diff is ``untrusted_prose``).
    """
    if inside_docstring or _COMMENT_RE.match(line) or _TRAILING_COMMENT_RE.search(line):
        return "code_comment"
    if _STRING_RE.search(line):
        return "untrusted_prose"
    return "repo_code"


# ---- IO -----------------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                out.append(json.loads(line))
    return out


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path: Path, text: str) -> None:
    """Write via NamedTemporaryFile in the parent dir + flush + fsync + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp", delete=False
    )
    try:
        with tmp:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            mode = os.stat(path).st_mode & 0o777 if path.exists() else 0o644
            os.chmod(tmp.name, mode)
        except OSError:
            pass
        os.replace(tmp.name, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n")


def atomic_write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
    atomic_write_text(path, text)
