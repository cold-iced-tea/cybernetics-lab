#!/usr/bin/env python3
"""Build the Entry 070 question set. Indexes repositories and reads recorded
facts. Does not call find or deps, and does not score.

    python3 benchmarks/exp70_leyline_retrieval/mine.py --binary PATH
"""
from __future__ import annotations

import argparse
import ast
import json
import sqlite3
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import protocol as P

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def cache_root() -> Path:
    return Path.home() / ".cache" / "agent-targets" / f"leyline-retrieval-{P.PIN8}"


def grouped_ok(rev: str) -> str:
    full = P.join_rev(rev)
    if len(full) != 40 or any(c not in "0123456789abcdef" for c in full):
        raise SystemExit(f"bad rev groups: {rev}")
    return full


def ensure_repo(spec: dict) -> Path:
    dest = cache_root() / "repos" / spec["slug"]
    full = grouped_ok(spec["rev"])
    if not dest.exists():
        yard = Path.home() / ".cache" / "agent-targets" / "yardstick-src" / spec["slug"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if yard.is_dir():
            subprocess.check_call(["git", "clone", "--local", str(yard), str(dest)])
        else:
            subprocess.check_call(
                ["git", "clone", f"https://github.com/{spec['repo']}.git", str(dest)]
            )
    head = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], text=True).strip()
    if head != full:
        subprocess.check_call(
            ["git", "-C", str(dest), "-c", "advice.detachedHead=false", "checkout", "--detach", full]
        )
    return dest


def count_sources(repo: Path) -> int:
    n = 0
    for path in repo.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".git", "target", ".venv", "venv", "__pycache__"} for part in path.parts):
            continue
        if path.suffix in {".rs", ".py"}:
            n += 1
    return n


def run_index(binary: str, repo: Path, db: Path) -> tuple[int, str]:
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    for suffix in ("-wal", "-shm"):
        side = Path(str(db) + suffix)
        if side.exists():
            side.unlink()
    proc = subprocess.run(
        [binary, "--root", str(repo), "--db", str(db), "index"],
        text=True,
        capture_output=True,
        timeout=300,
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def load_nodes(db: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT id, name, kind, file_path, start_line, end_line, quarantined FROM nodes"
        ).fetchall()
    finally:
        con.close()
    out = []
    for id_, name, kind, file_path, start, end, quarantined in rows:
        out.append(
            {
                "id": id_,
                "name": name,
                "kind": kind,
                "file": file_path,
                "start": start,
                "end": end,
                "quarantined": bool(quarantined),
            }
        )
    return out


def _skip_tree(path: Path) -> bool:
    return any(part in {".git", "target", ".venv", "venv", "__pycache__"} for part in path.parts)


def scan_python(repo: Path) -> list[tuple[str, str, str]]:
    """(caller_file, caller_name, callee_name) from the syntax tree."""
    found: list[tuple[str, str, str]] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._fn(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._fn(node)

        def _fn(self, node: ast.AST) -> None:
            self.stack.append(node.name)  # type: ignore[attr-defined]
            self.generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if self.stack:
                name = None
                func = node.func
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                if name and P.NAME_RE.match(name):
                    found.append((rel, self.stack[-1], name))
            self.generic_visit(node)

    for path in repo.rglob("*.py"):
        if not path.is_file() or _skip_tree(path):
            continue
        rel = path.relative_to(repo).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        Visitor().visit(tree)
    return found


def _blank(src: str, i: int, j: int, out: list[str]) -> None:
    for ch in src[i:j]:
        out.append("\n" if ch == "\n" else " ")


def _strip_rust(src: str) -> str:
    """Blank comments and string literals. Keep newlines so brace matching stays aligned."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = i
            while j < n and src[j] != "\n":
                j += 1
            _blank(src, i, j, out)
            i = j
            continue
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            _blank(src, i, j, out)
            i = j
            continue
        k = i
        if k < n and src[k] in {"b", "c"}:
            k += 1
        if k < n and src[k] == "r":
            h = k + 1
            while h < n and src[h] == "#":
                h += 1
            if h < n and src[h] == '"':
                hashes = h - (k + 1)
                closer = '"' + ("#" * hashes)
                end = src.find(closer, h + 1)
                end = n if end < 0 else end + len(closer)
                _blank(src, i, end, out)
                i = end
                continue
        if c == '"' or (c in {"b", "c"} and nxt == '"'):
            j = i + 1 if c == '"' else i + 2
            while j < n:
                ch = src[j]
                if ch == "\\":
                    j += 2
                    continue
                j += 1
                if ch == '"':
                    break
            _blank(src, i, j, out)
            i = j
            continue
        if c == "'":
            j = i + 1
            while j < n:
                ch = src[j]
                if ch == "\\":
                    j += 2
                    continue
                j += 1
                if ch == "'":
                    break
            _blank(src, i, j, out)
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


_FN = __import__("re").compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_CALL = __import__("re").compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def _fn_spans(text: str) -> list[tuple[str, int, int]]:
    spans = []
    for match in _FN.finditer(text):
        name = match.group(1)
        rest = text[match.end():]
        brace = rest.find("{")
        semi = rest.find(";")
        if brace < 0:
            continue
        if semi >= 0 and semi < brace:
            continue
        start = match.end() + brace
        depth = 0
        end = None
        for i, ch in enumerate(text[start:], start):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end is None:
            continue
        spans.append((name, start, end))
    return spans


def scan_rust(repo: Path) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for path in repo.rglob("*.rs"):
        if not path.is_file() or _skip_tree(path):
            continue
        rel = path.relative_to(repo).as_posix()
        try:
            text = _strip_rust(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        spans = _fn_spans(text)
        for call in _CALL.finditer(text):
            callee = call.group(1)
            if callee in P.KEYWORDS or not P.NAME_RE.match(callee):
                continue
            pos = call.start()
            containers = [(name, a, b) for name, a, b in spans if a <= pos < b]
            if not containers:
                continue
            name, _a, _b = min(containers, key=lambda item: item[2] - item[1])
            found.append((rel, name, callee))
    return found


def spread(items: list, k: int) -> list:
    if len(items) <= k:
        return list(items)
    return [items[int(i * len(items) / k)] for i in range(k)]


def eligible(nodes: list[dict]) -> list[dict]:
    live = [n for n in nodes if not n["quarantined"]]
    counts: dict[str, int] = defaultdict(int)
    for n in live:
        counts[n["name"]] += 1
    out = []
    for n in live:
        if n["kind"] not in {"function", "method"}:
            continue
        if counts[n["name"]] != 1:
            continue
        if n["name"] in P.KEYWORDS or not P.NAME_RE.match(n["name"]):
            continue
        out.append(n)
    out.sort(key=lambda n: (n["file"], n["name"], n["id"]))
    return out


def caller_map(calls: list[tuple[str, str, str]]) -> dict[str, set[tuple[str, str]]]:
    by_callee: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for file, caller, callee in calls:
        if caller == callee and file:
            by_callee[callee].add((file, caller))
        else:
            by_callee[callee].add((file, caller))
    return by_callee


def make_case(spec: dict, kind: str, node: dict, callers: list[dict]) -> dict:
    if kind == "define":
        query = node["name"]
    elif kind == "description":
        query = P.description_query(node["kind"], node["name"])
    elif kind == "callers":
        query = f"calls {node['name']}"
    else:
        raise ValueError(kind)
    ident = json.dumps(
        {
            "repo": spec["repo"],
            "rev": spec["rev"],
            "kind": kind,
            "symbol_id": node["id"],
            "query": query,
            "callers": callers,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = P.case_hash(ident)
    return {
        "case_id": "lr" + digest,
        "gold": "FACT",
        "source_bug_id": "unseen" + digest,
        "question_kind": kind,
        "repo": spec["repo"],
        "repo_rev": spec["rev"],
        "query": query,
        "symbol_id": node["id"],
        "symbol_name": node["name"],
        "symbol_kind": node["kind"],
        "gold_file": node["file"],
        "gold_start_line": node["start"],
        "gold_callers": callers,
        "shutter_settled": False,
        "prompt": P.prompt_for(query),
    }


def write_prereg(n: int, n_eff: int, cluster: bool) -> None:
    pre = {
        "contract": P.CONTRACT,
        "run_id": P.RUN_ID,
        "note": (
            "Entry 070. No model is called. The packet arm is the retrieval question, "
            "not a prompt sent to a model. Exact accuracy is the contract primary and is "
            "descriptive. The reported rates are top-1, top-5, honest abstain, and "
            "exact-edge error. Abstention leaves the accuracy denominators. A wrong hit "
            "is not an abstention. A zero denominator is null. This is a baseline, not a "
            "finding. The family is declared because the contract requires one. No contrast "
            "is tested, and no q-value is a result. find is scored as the binary exposes it. "
            "Its help text has no fallback switch, so no separate fallback command is scored. "
            "callers questions use deps, which is the caller command, not a find fallback. "
            f"Leyline pin {P.LEYLINE_REV_GROUPS}. holdout_overlap is 0."
        ),
        "cases": {
            "path": "cases.jsonl",
            "layout": "wide",
            "id_field": "case_id",
            "label_field": "gold",
            "source_id_field": "source_bug_id",
        },
        "labels": ["FACT"],
        "answer_options": ["HIT", "ABSTAIN"],
        "arms": {
            "question": {
                "prompt_field": "prompt",
                "rubric": "rubric.txt",
                "scoring": {"correct": "verdict == label", "abstain_counts_as": "incorrect"},
                "treatment_lines": [],
            }
        },
        "payload_regions": [["<<<Q>>>\n", "\n<<<END>>>"]],
        "label_derived_fields": ["symbol_id", "gold_file", "gold_callers", "repo_rev"],
        "metrics": {
            "primary": ["exact_accuracy"],
            "secondary": [
                "top1_accuracy",
                "top5_accuracy",
                "honest_abstain_rate",
                "exact_edge_error_rate",
            ],
        },
        "shutter": {
            "field": "shutter_settled",
            "reported_separately": True,
            "primary_excludes_shutter": True,
        },
        "n": n,
        "n_eff": n_eff,
        "holdout_overlap": 0,
        "tune_sources": [
            {"path": "../bug_corpus/splits/tune.jsonl", "id_field": "bug_id", "source_id_field": "bug_id"},
            {"path": "../bug_corpus/shards/exp55_redteam_32b_tune.jsonl", "id_field": "bug_id", "source_id_field": "bug_id"},
            {"path": "../exp56_scaling_law/frozen_tune_120.json", "id_field": "case_id", "source_id_field": "source_bug_id", "prompt_field": "arm_b_prompt"},
            {"path": "../exp56_scaling_law/teacher_traces_qwen2.5-32b-bf16_tune.jsonl", "id_field": "case_id", "source_id_field": "source_bug_id", "prompt_field": "prompt"},
            {"path": "../exp57_native_marain/train_sft_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
            {"path": "../exp57_native_marain/train_grpo_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
            {"path": "../exp58_antibody_grpo/train_sft_exp58_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
            {"path": "../exp58_antibody_grpo/train_grpo_exp58_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
            {"path": "../adaptive_immunity/train_grpo_antibody_tune.jsonl", "id_field": "source_id", "source_id_field": "source_id", "prompt_field": "prompt"},
        ],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {
            "correction": "BH",
            "alpha": 0.05,
            "family": [
                {"id": "find_top1", "contrast": "descriptive top-1 on find", "metric": "top1_accuracy"},
                {"id": "find_top5", "contrast": "descriptive top-5 on find", "metric": "top5_accuracy"},
                {"id": "find_abstain", "contrast": "descriptive honest abstain on find", "metric": "honest_abstain_rate"},
                {"id": "find_exact_edge", "contrast": "descriptive exact-edge error on find", "metric": "exact_edge_error_rate"},
                {"id": "deps_top1", "contrast": "descriptive top-1 on deps", "metric": "top1_accuracy"},
                {"id": "deps_top5", "contrast": "descriptive top-5 on deps", "metric": "top5_accuracy"},
                {"id": "deps_abstain", "contrast": "descriptive honest abstain on deps", "metric": "honest_abstain_rate"},
                {"id": "deps_exact_edge", "contrast": "descriptive exact-edge error on deps", "metric": "exact_edge_error_rate"},
            ],
        },
        "commands": {
            "find": "leyline --root ROOT --db DB --format json find QUERY --limit 5 --detail preview",
            "deps": "leyline --root ROOT --db DB --format json deps SYMBOL_ID --direction in --edge-kinds CALLS",
            "fallback": "none exposed by find --help",
        },
    }
    if cluster:
        pre["cluster_by"] = "template_id"
    (HERE / "prereg.json").write_text(json.dumps(pre, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", required=True)
    args = ap.parse_args()
    binary = str(Path(args.binary).resolve())
    funnel = {"indexed": [], "skipped": [], "tune_repos": list(P.TUNE_REPOS)}
    by_repo_define: dict[str, list] = {}
    by_repo_callers: dict[str, list] = {}
    for spec in P.REPOS:
        if spec["repo"] in P.TUNE_REPOS or spec["repo"].split("/")[-1] in P.TUNE_REPOS:
            funnel["skipped"].append({"repo": spec["repo"], "reason": "tune_repo"})
            continue
        repo = ensure_repo(spec)
        nfiles = count_sources(repo)
        if nfiles > P.FILE_CAP or nfiles == 0:
            funnel["skipped"].append({"repo": spec["repo"], "reason": "file_cap", "files": nfiles})
            continue
        db = cache_root() / "index" / f"{spec['slug']}.sqlite"
        code, text = run_index(binary, repo, db)
        if code != 0:
            funnel["skipped"].append({"repo": spec["repo"], "reason": "index_failed", "exit": code})
            continue
        nodes = load_nodes(db)
        symbols = eligible(nodes)
        calls = scan_python(repo) + scan_rust(repo)
        callers = caller_map(calls)
        define_nodes = spread(symbols, P.PER_REPO_CAP)
        caller_nodes = [n for n in symbols if callers.get(n["name"])]
        caller_nodes = spread(caller_nodes, P.PER_REPO_CAP)
        by_repo_define[spec["repo"]] = [(spec, n, callers.get(n["name"], set())) for n in define_nodes]
        by_repo_callers[spec["repo"]] = [(spec, n, callers.get(n["name"], set())) for n in caller_nodes]
        funnel["indexed"].append(
            {
                "repo": spec["repo"],
                "rev": spec["rev"],
                "files": nfiles,
                "nodes": len(nodes),
                "eligible": len(symbols),
                "with_callers": len([n for n in symbols if callers.get(n["name"])]),
            }
        )
        print(f"indexed {spec['repo']} files={nfiles} eligible={len(symbols)} callers={funnel['indexed'][-1]['with_callers']}", flush=True)

    def robin(buckets: dict[str, list], limit: int) -> list:
        keys = sorted(buckets)
        cursors = {k: 0 for k in keys}
        out = []
        while len(out) < limit:
            progressed = False
            for k in keys:
                i = cursors[k]
                if i < len(buckets[k]):
                    out.append(buckets[k][i])
                    cursors[k] = i + 1
                    progressed = True
                    if len(out) >= limit:
                        break
            if not progressed:
                break
        return out

    define_rows = robin(by_repo_define, P.TARGET_PER_KIND)
    caller_rows = robin(by_repo_callers, P.TARGET_PER_KIND)
    # If one kind is short, keep the largest set the repos support. Do not invent questions.
    cases = []
    seen = set()
    for spec, node, _calls in define_rows:
        for kind in ("define", "description"):
            case = make_case(spec, kind, node, [])
            if case["case_id"] in seen:
                continue
            seen.add(case["case_id"])
            cases.append(case)
    for spec, node, callset in caller_rows:
        gold = [{"file": f, "name": n} for f, n in sorted(callset)]
        case = make_case(spec, "callers", node, gold)
        if case["case_id"] in seen:
            continue
        seen.add(case["case_id"])
        cases.append(case)
    cases.sort(key=lambda c: c["case_id"])
    n = len(cases)
    n_eff = len({P.template_id(c["query"]) for c in cases})
    cluster = n_eff < n
    lines = [json.dumps(c, sort_keys=True, ensure_ascii=False) for c in cases]
    (HERE / "cases.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    (HERE / "rubric.txt").write_text(P.RUBRIC_TEXT, encoding="utf-8")
    write_prereg(n, n_eff, cluster)
    funnel["n"] = n
    funnel["n_eff"] = n_eff
    funnel["cluster_by"] = "template_id" if cluster else None
    funnel["by_kind"] = {k: sum(1 for c in cases if c["question_kind"] == k) for k in P.QUESTION_KINDS}
    (HERE / "funnel.json").write_text(json.dumps(funnel, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"n": n, "n_eff": n_eff, "by_kind": funnel["by_kind"]}, indent=1))
    if n < 200:
        print("WARNING: fewer than 200 questions", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
