"""Entry 070 retrieval protocol. Frozen before any find or deps score.

Re-score another leyline binary with one command, from the repository root:

    python3 benchmarks/exp70_leyline_retrieval/score.py --binary PATH

That command reads prereg.json, cases.jsonl, and slice_manifest.json. It does
not edit them.
"""
from __future__ import annotations

import hashlib
import re

CONTRACT = "clean-slice/v1"
RUN_ID = "exp70-leyline-retrieval"
ENTRY = "070"
PIN8 = "25a087d3"
# Shipped leyline has no origin/master. origin/main, groups of 8 hex chars.
LEYLINE_REV_GROUPS = "25a087d3 cd52534f 7ffc190f f78bf087 0ddcdc30"
FIND_LIMIT = 5

# Repositories named by the checker's tune files, by leyline's README and
# parity scripts, and by Exp 9. huggingface/transformers is excluded by name.
TUNE_REPOS = (
    "summonr",
    "scry",
    "leyline",
    "summonr-team",
    "marain",
    "transformers",
    "huggingface/transformers",
)

# Unseen checkouts already on disk. Chosen before the score: at most 150
# Rust plus Python files, none of them in TUNE_REPOS. Rev groups are 8 hex.
REPOS = (
    {"repo": "rust-lang/log", "slug": "rust-lang__log", "rev": "38d4dd42 bac93ebc a745e1d5 e9352052 75ae8861"},
    {"repo": "sharkdp/fd", "slug": "sharkdp__fd", "rev": "d5e53849 ce96ee1d d8a9a8da a50942bc 820d7811"},
    {"repo": "console-rs/indicatif", "slug": "console-rs__indicatif", "rev": "2e4e6fd0 00784e3f 233b94a7 9d61cafb 759f6598"},
    {"repo": "psf/requests", "slug": "psf__requests", "rev": "76dfda3d bbe33933 fa687003 20ad889a 3b97aa6a"},
    {"repo": "rust-random/rand", "slug": "rust-random__rand", "rev": "8833a502 d339ae0a 6a2be627 2d5404a5 b6eb8d54"},
    {"repo": "pallets/jinja", "slug": "pallets__jinja", "rev": "5ef70112 a1ff19c0 5324ff88 9dd30405 b1002044"},
    {"repo": "encode/httpx", "slug": "encode__httpx", "rev": "e347fb5e 93b91f7c f63a575f 595f33db 8d90fe20"},
    {"repo": "pallets/flask", "slug": "pallets__flask", "rev": "49943b5a 94413a53 0761350f 04e896f7 6e8d620e"},
    {"repo": "encode/starlette", "slug": "encode__starlette", "rev": "3b1f01ec 1e190083 7158b086 51377a41 d25e9817"},
    {"repo": "encode/uvicorn", "slug": "encode__uvicorn", "rev": "e6a0beef f64f1ebb 94f68d98 069b1e8d 37045827"},
    {"repo": "pallets/click", "slug": "pallets__click", "rev": "656c391b 60c93f2c b052967f 7e9c66a8 d678900d"},
    {"repo": "BurntSushi/ripgrep", "slug": "BurntSushi__ripgrep", "rev": "3e85c6c1 48fdce38 a99ceeb9 d2780dc7 b03b4a4f"},
    {"repo": "bitflags/bitflags", "slug": "bitflags__bitflags", "rev": "8384f6f6 e1fd1ab3 f448ccf1 7d400a9e 1d6a5280"},
    {"repo": "pallets/werkzeug", "slug": "pallets__werkzeug", "rev": "0f43c6eb d426039e 4b99ec22 535c2c8a 2ec2f69f"},
    {"repo": "crossbeam-rs/crossbeam", "slug": "crossbeam-rs__crossbeam", "rev": "58a39b3e 30e02871 ac32a0f6 6969a9af 8b2cf8d4"},
)

QUESTION_KINDS = ("define", "callers", "description")
TARGET_PER_KIND = 80
PER_REPO_CAP = 8
FILE_CAP = 150

RUBRIC_TEXT = (
    "This is a retrieval question about a recorded symbol fact. "
    "The reply is HIT when a symbol is returned and ABSTAIN when nothing is returned. "
    "A wrong symbol is a HIT that is not the known fact.\n"
)

# Command lines the shipped binary exposes. find has no fallback switch.
# deps is the caller query, not a find fallback.
FIND_ARGV = ["find", "{query}", "--limit", "5", "--detail", "preview", "--format", "json"]
DEPS_ARGV = ["deps", "{symbol_id}", "--direction", "in", "--edge-kinds", "CALLS", "--format", "json"]

_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{2,}$")
KEYWORDS = {
    "if", "else", "elif", "for", "while", "match", "loop", "return", "fn", "struct",
    "enum", "impl", "trait", "where", "type", "const", "let", "mut", "pub", "use",
    "mod", "async", "await", "unsafe", "move", "ref", "self", "super", "crate",
    "true", "false", "none", "some", "def", "class", "lambda", "yield", "pass",
    "break", "continue", "with", "as", "in", "is", "not", "and", "or", "try",
    "except", "raise", "import", "from", "global", "nonlocal", "assert", "del",
    "finally", "self",
}


def join_rev(grouped: str) -> str:
    return "".join(grouped.split())


def template_id(text: str) -> str:
    norm = _WS.sub(" ", _DIGITS.sub("<N>", text)).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def case_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def description_query(kind: str, name: str) -> str:
    """Deterministic rendering of the recorded kind and name. No model."""
    return f"{kind} {name}"


def prompt_for(query: str) -> str:
    return f"{RUBRIC_TEXT}<<<Q>>>\n{query}\n<<<END>>>\n"
