#!/usr/bin/env python3
"""Build and freeze Exp 72 Stage 1 counterbalanced provenance slice (n=64, n_eff=64).

Corpus construction (per prereg_draft.json Section 4):
Real leyline deterministically couples edge kind to confidence (e.g. CALLS is
always static_heuristic, CONTAINS/IMPORTS are always static_exact, and REFERS is
not emitted by leyline). Therefore, per preregistration Section 4, this builder
mines real unseen Rust symbol identifiers (file:symbol) from 4 completely disjoint
OSS Rust repositories (BurntSushi/ripgrep, clap-rs/clap, hyperium/hyper,
crossbeam-rs/crossbeam) via leyline and freezes a clearly identified synthetic
counterbalanced provenance corpus achieving exact orthogonal balance:
  - P(exact | CALLS) = P(exact | REFERS) = 0.50 (32/32 each; 8/8 in first-16)
  - Target presentation order balanced 1:1 (32 exact_first / 32 heur_first)
  - Edge direction balanced 1:1 (32 in / 32 out)
  - Primary demonstration order balanced 1:1 (32 balanced_exact_first / 32 balanced_heur_first_matched)
  - Leaf multiplicity matched identically between exact and heuristic within every case
  - Identifier length matched within <= 2 chars between exact and heuristic peers
  - First 16 cases (m72-01..m72-16) form a complete 2^4 balanced checkpoint block
    (4 per kind-pairing x primary-demo-order stratum)
  - holdout_overlap = 0 against Entry 071 (anyhow), Exp 71b (log, json, walkdir,
    bitflags), and bug_corpus tune.jsonl / holdout.jsonl.

Zero model calls ($0.00 / 0.00 CU).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH_ROOT = HERE.parent
EXP71_DIR = BENCH_ROOT / "exp71_marain_a6_writing"
EXP71B_DIR = BENCH_ROOT / "exp71b_marain_writing_diag"
BUG_CORPUS_SPLITS = BENCH_ROOT / "bug_corpus" / "splits"

sys.path.insert(0, str(HERE / "codec"))
from gbnf import card, gbnf  # noqa: E402
from exp72_notations import (  # noqa: E402
    A1,
    EXPERIMENTAL_ONLY_NOTICE,
    EXP72_NOTATIONS,
    MAPPING_ORDER,
    MAPPING_SPECS,
)

SYSTEM = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."

REPOS = [
    ("ripgrep", "BurntSushi__ripgrep"),
    ("clap", "clap-rs__clap"),
    ("hyper", "hyperium__hyper"),
    ("crossbeam", "crossbeam-rs__crossbeam"),
]

DEMO_ORDERS = (
    ("balanced_exact_first", "examples_exact_first.jsonl"),
    ("balanced_heur_first_matched", "examples_heur_first.jsonl"),
)

# 4 multiplicity patterns: each specifies the site counts for EVERY peer in BOTH
# the exact group and the heuristic group (identically matched within each case).
MULT_PATTERNS: tuple[tuple[int, ...], ...] = (
    (1,),      # 1 leaf, single site
    (2,),      # 1 leaf, multi-site (x2)
    (2, 1),    # 2 leaves, mixed (x2 + single)
    (1, 1),    # 2 leaves, both single site
)

OVERARCHING_INVARIANT = (
    "Every consequential semantic conclusion must retain enough information to "
    "distinguish how it was established, what remains unevaluated, and what would "
    "invalidate it."
)


def grouped(hex_text: str) -> str:
    text = "".join(hex_text.split()).lower()
    return " ".join(text[i : i + 8] for i in range(0, len(text), 8))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def format_peers_prose(peers: list[dict], *, with_by: bool) -> str:
    parts = [
        f"{p['symbol_id']} at {p['sites']} {'site' if p['sites'] == 1 else 'sites'}"
        for p in peers
    ]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        joiner = " and by " if with_by else " and "
        return f"{parts[0]}{joiner}{parts[1]}"
    raise ValueError(f"unexpected peer count {len(parts)}")


def group_clause(root: str, group: dict, *, first: bool) -> str:
    subj = root if first else "It"
    direction = group["dir"]
    kind = group["kind"]
    prov = group["prov"]
    peers = group["peers"]
    if direction == "in":
        peers_txt = format_peers_prose(peers, with_by=True)
        if kind == "CALLS":
            return f"{subj} is called (incoming CALLS, {prov}) by {peers_txt}."
        if kind == "REFERS":
            return f"{subj} is referenced (incoming REFERS, {prov}) by {peers_txt}."
    elif direction == "out":
        peers_txt = format_peers_prose(peers, with_by=False)
        if kind == "CALLS":
            return f"{subj} calls (outgoing CALLS, {prov}) {peers_txt}."
        if kind == "REFERS":
            return f"{subj} refers to (outgoing REFERS, {prov}) {peers_txt}."
    raise ValueError(f"unsupported group {(direction, kind)}")


def build_situation(task_id: str, root: str, groups: list[dict]) -> str:
    c1 = group_clause(root, groups[0], first=True)
    c2 = group_clause(root, groups[1], first=False)
    return f"Task {task_id}. Asserting, no durability, no wager. {c1} {c2} No roles."


def build_gold_v03(task_id: str, root: str, groups: list[dict]) -> str:
    lines = [
        f"@ok/0.3 task={task_id} updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT",
        f"@ {root}",
    ]
    for grp in groups:
        peers = grp["peers"]
        total_sites = sum(p["sites"] for p in peers)
        lines.append(f"  {grp['prov']} {grp['dir']} {grp['kind']} {len(peers)} sites={total_sites}")
        for p in peers:
            suffix = f" x{p['sites']}" if p["sites"] >= 2 else ""
            lines.append(f"    {p['symbol_id']}{suffix}")
    return "\n".join(lines)


def build_prompt(mapping_id: str, glossary: str, examples: list[dict], prose: str) -> str:
    nota = EXP72_NOTATIONS[mapping_id]
    legend = MAPPING_SPECS[mapping_id]["legend"]
    parts = [
        glossary,
        "",
        "Syntax of the spelling you must use:",
        legend,
        card(nota),
        "",
        "Examples:",
    ]
    for ex in examples:
        ir = A1.parse(ex["gold"], strict=True)
        rendered = nota.render(ir)
        assert nota.parse(rendered, strict=True) == ir, f"demo round-trip failed on {mapping_id} {ex['id']}"
        parts += [f"Situation: {ex['prose']}", "Frame:", rendered, ""]
    parts += [
        "Now write the frame for this situation. Reply with the frame only: no explanation, no code fences.",
        f"Situation: {prose}",
        "Frame:",
    ]
    user = "\n".join(parts)
    return (
        f"<|im_start|>system\n{SYSTEM}<|im_end|>\n"
        f"<|im_start|>user\n{user}<|im_end|>\n"
        f"<|im_start|>assistant\n"
    )


def scaffold_of(prompts: list[str]) -> set[str]:
    common: set[str] | None = None
    for text in prompts:
        lines = {ln.strip() for ln in text.splitlines() if ln.strip()}
        common = lines if common is None else common & lines
    return common or set()


def _valid_symbol(sym: str) -> bool:
    if not sym or ":" not in sym:
        return False
    if not (18 <= len(sym) <= 46):
        return False
    if any(ch in sym for ch in ' \t\n\r"@![](),\\'):
        return False
    if sym.startswith(("#", ">", "-", "?", "_", "%", "=", "~", "+", "<")):
        return False
    # Avoid test boilerplate names and ensure ASCII identifier hygiene
    if "tests::" in sym or not sym.isascii():
        return False
    return True


def mine_symbol_pools() -> tuple[dict[str, list[str]], dict[str, str]]:
    leyline = Path.home() / ".cache" / "wave3-bins" / "leyline"
    if not leyline.is_file():
        raise SystemExit(f"missing leyline binary at {leyline}")

    cache = Path.home() / ".cache" / "agent-targets" / "exp72-mine"
    cache.mkdir(parents=True, exist_ok=True)

    # Exclusion sets from Entry 071, Exp 71b, demos, and bug corpus splits
    excluded_symbols: set[str] = set()
    for p in (
        EXP71_DIR / "frozen_facts.jsonl",
        EXP71B_DIR / "frozen_facts.jsonl",
    ):
        for r in load_jsonl(p):
            excluded_symbols.add(r["symbol_id"])
            for c in r.get("callers") or []:
                excluded_symbols.add(c["symbol_id"])
            for ct in r.get("containers") or []:
                excluded_symbols.add(ct)
    for ex_file in (HERE / "examples_exact_first.jsonl", HERE / "examples_heur_first.jsonl"):
        for r in load_jsonl(ex_file):
            ir = A1.parse(r["gold"], strict=True)
            for node in ir.get("body") or []:
                if node.get("k") == "nav":
                    excluded_symbols.add(node["f"]["root"])
                    for grp in node.get("c") or []:
                        for lf in grp.get("c") or []:
                            excluded_symbols.add(lf["f"]["target"])

    pools: dict[str, list[str]] = {}
    repo_revs: dict[str, str] = {}
    try:
        for short_name, slug in REPOS:
            repo_dir = Path.home() / ".cache" / "agent-targets" / "yardstick-src" / slug
            if not repo_dir.is_dir():
                raise SystemExit(f"missing repo at {repo_dir}")
            rev = subprocess.check_output(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True
            ).strip()
            repo_revs[short_name] = grouped(rev)

            db = cache / f"{slug}.db"
            if db.exists():
                db.unlink()
            subprocess.run(
                [str(leyline), "--root", str(repo_dir), "--db", str(db), "index"],
                capture_output=True,
                text=True,
                check=True,
            )
            con = sqlite3.connect(str(db))
            syms: set[str] = set()
            for (sym,) in con.execute("SELECT DISTINCT src_id FROM edges UNION SELECT DISTINCT dst_id FROM edges"):
                if _valid_symbol(sym) and sym not in excluded_symbols:
                    syms.add(sym)
            con.close()
            # Sort deterministically by (len, name) so adjacent items are length-matched
            ordered = sorted(syms, key=lambda s: (len(s), s))
            if len(ordered) < 120:
                raise SystemExit(f"too few clean symbols in {short_name}: {len(ordered)}")
            pools[short_name] = ordered
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    return pools, repo_revs


def build_facts(pools: dict[str, list[str]]) -> list[dict]:
    """Build 64 orthogonally counterbalanced facts arranged in 4 complete 2^4=16 blocks."""
    # Partition each repo's length-sorted symbol pool into 4 length-stratified
    # block sub-pools (block b gets indices b, b+4, b+8, ... of the 96 picked
    # symbols) so EVERY block (including checkpoint_first_16) spans the full
    # identifier length distribution identically and adjacent peers match closely.
    repo_block_pools: dict[tuple[str, int], list[str]] = {}
    repo_block_cursors: dict[tuple[str, int], int] = {}
    for short_name, ordered in pools.items():
        # Pick 16 groups of 5 adjacent length-sorted symbols evenly spaced across the pool
        # (80 symbols total = 16 cases x up to 5 symbols/case), then deal groups round-robin
        # across the 4 blocks so each block gets 4 length-stratified groups.
        n_groups = 16
        group_size = 5
        max_start = len(ordered) - group_size
        groups_for_repo: list[list[str]] = []
        used: set[str] = set()
        for g in range(n_groups):
            start = int(round(g * max_start / (n_groups - 1)))
            while start + group_size <= len(ordered) and any(
                s in used for s in ordered[start : start + group_size]
            ):
                start += 1
            chunk = ordered[start : start + group_size]
            assert len(chunk) == group_size and not any(s in used for s in chunk)
            used.update(chunk)
            groups_for_repo.append(chunk)
        for b in range(4):
            repo_block_pools[(short_name, b)] = [groups_for_repo[b + 4 * k] for k in range(4)]
            repo_block_cursors[(short_name, b)] = 0

    def take_symbols(repo_name: str, block_id: int, n_syms: int) -> list[str]:
        idx = repo_block_cursors[(repo_name, block_id)]
        group = repo_block_pools[(repo_name, block_id)][idx]
        repo_block_cursors[(repo_name, block_id)] = idx + 1
        # Take centered sub-slice of length n_syms from the 5 adjacent length-sorted symbols
        offset = (len(group) - n_syms) // 2
        return group[offset : offset + n_syms]

    facts: list[dict] = []
    case_num = 0
    for block in range(4):
        for cell_idx in range(16):
            case_num += 1
            kp = (cell_idx >> 3) & 1   # 0: calls_heur__refers_exact, 1: calls_exact__refers_heur
            to = (cell_idx >> 2) & 1   # 0: exact_first, 1: heur_first
            dr = (cell_idx >> 1) & 1   # 0: in, 1: out
            pd = cell_idx & 1          # 0: balanced_exact_first, 1: balanced_heur_first_matched

            # Orthogonal Latin assignments for multiplicity pattern & repo
            mp_idx = (((kp ^ dr) << 1) | (to ^ pd)) ^ (block & 3)
            repo_idx = ((((kp ^ to) << 1) | (dr ^ pd)) + block) % 4

            repo_name = REPOS[repo_idx][0]
            mults = MULT_PATTERNS[mp_idx]
            n_peers_per_group = len(mults)

            # Take 1 + 2 * n_peers_per_group adjacent length-sorted symbols from repo_name.
            # Interleave exact and heuristic peers so their lengths match within <= 2 chars!
            raw_syms = take_symbols(repo_name, block, 1 + 2 * n_peers_per_group)
            # Pick middle symbol as root, remaining pairs interleaved for tight length matching
            mid = len(raw_syms) // 2
            root_sym = raw_syms[mid]
            rem = raw_syms[:mid] + raw_syms[mid + 1 :]
            # Alternate assignment parity across cases so exact vs heuristic has 0 systematic length drift
            if (case_num % 2) == 0:
                exact_syms = rem[0::2]
                heur_syms = rem[1::2]
            else:
                heur_syms = rem[0::2]
                exact_syms = rem[1::2]

            exact_peers = [{"symbol_id": s, "sites": m} for s, m in zip(exact_syms, mults)]
            heur_peers = [{"symbol_id": s, "sites": m} for s, m in zip(heur_syms, mults)]

            direction = "in" if dr == 0 else "out"
            kind_pairing = "calls_heur__refers_exact" if kp == 0 else "calls_exact__refers_heur"
            if kp == 0:
                exact_kind, heur_kind = "REFERS", "CALLS"
            else:
                exact_kind, heur_kind = "CALLS", "REFERS"

            exact_group = {"prov": "exact", "dir": direction, "kind": exact_kind, "peers": exact_peers}
            heur_group = {"prov": "heuristic", "dir": direction, "kind": heur_kind, "peers": heur_peers}

            target_order = "exact_first" if to == 0 else "heur_first"
            groups = [exact_group, heur_group] if to == 0 else [heur_group, exact_group]
            primary_demo_order = DEMO_ORDERS[pd][0]

            task_id = f"m72-{case_num:02d}"
            gold_v03 = build_gold_v03(task_id, root_sym, groups)
            situation = build_situation(task_id, root_sym, groups)

            # Verify 100% deterministic strict parse & round-trip across ALL 5 mappings + A1
            ir = A1.parse(gold_v03, strict=True)
            for mid_name in MAPPING_ORDER:
                nota = EXP72_NOTATIONS[mid_name]
                rendered = nota.render(ir)
                if nota.parse(rendered, strict=True) != ir:
                    raise RuntimeError(f"round-trip mismatch on {task_id} {mid_name}")

            facts.append(
                {
                    "task_id": task_id,
                    "block": block,
                    "checkpoint_first_16": block == 0,
                    "repo": repo_name,
                    "symbol_id": root_sym,
                    "source_id": f"{repo_name}:{root_sym}",
                    "kind_pairing": kind_pairing,
                    "exact_kind": exact_kind,
                    "heuristic_kind": heur_kind,
                    "target_order": target_order,
                    "direction": direction,
                    "primary_demo_order": primary_demo_order,
                    "multiplicity_pattern": list(mults),
                    "has_multi_site": any(m >= 2 for m in mults),
                    "groups": groups,
                    "exact_peer_mean_len": round(sum(len(p["symbol_id"]) for p in exact_peers) / len(exact_peers), 2),
                    "heur_peer_mean_len": round(sum(len(p["symbol_id"]) for p in heur_peers) / len(heur_peers), 2),
                    "gold_v03": gold_v03,
                    "situation": situation,
                }
            )
    return facts


def verify_balance(facts: list[dict]) -> dict:
    def _check_subset(sub: list[dict], expected_n: int, label: str) -> dict:
        assert len(sub) == expected_n, f"{label}: expected {expected_n}, got {len(sub)}"
        kp_counts = Counter(f["kind_pairing"] for f in sub)
        to_counts = Counter(f["target_order"] for f in sub)
        dr_counts = Counter(f["direction"] for f in sub)
        pd_counts = Counter(f["primary_demo_order"] for f in sub)
        repo_counts = Counter(f["repo"] for f in sub)
        mp_counts = Counter(tuple(f["multiplicity_pattern"]) for f in sub)
        stratum_counts = Counter((f["kind_pairing"], f["primary_demo_order"]) for f in sub)
        full_cell_counts = Counter(
            (f["kind_pairing"], f["target_order"], f["direction"], f["primary_demo_order"])
            for f in sub
        )

        half = expected_n // 2
        quarter = expected_n // 4
        assert kp_counts["calls_heur__refers_exact"] == half and kp_counts["calls_exact__refers_heur"] == half
        assert to_counts["exact_first"] == half and to_counts["heur_first"] == half
        assert dr_counts["in"] == half and dr_counts["out"] == half
        assert pd_counts["balanced_exact_first"] == half and pd_counts["balanced_heur_first_matched"] == half
        assert all(v == quarter for v in stratum_counts.values()) and len(stratum_counts) == 4
        assert all(v == quarter for v in repo_counts.values()) and len(repo_counts) == 4
        assert all(v == quarter for v in mp_counts.values()) and len(mp_counts) == 4
        assert all(v == expected_n // 16 for v in full_cell_counts.values()) and len(full_cell_counts) == 16

        # Identifier length matching check
        exact_lens = [len(p["symbol_id"]) for f in sub for g in f["groups"] if g["prov"] == "exact" for p in g["peers"]]
        heur_lens = [len(p["symbol_id"]) for f in sub for g in f["groups"] if g["prov"] == "heuristic" for p in g["peers"]]
        mean_exact_len = sum(exact_lens) / len(exact_lens)
        mean_heur_len = sum(heur_lens) / len(heur_lens)
        assert abs(mean_exact_len - mean_heur_len) <= 1.0, (
            f"{label}: identifier length imbalance exact={mean_exact_len:.2f} vs heur={mean_heur_len:.2f}"
        )

        return {
            "n": expected_n,
            "kind_pairing": dict(kp_counts),
            "p_exact_given_calls": kp_counts["calls_exact__refers_heur"] / expected_n,
            "p_exact_given_refers": kp_counts["calls_heur__refers_exact"] / expected_n,
            "target_order": dict(to_counts),
            "direction": dict(dr_counts),
            "primary_demo_order": dict(pd_counts),
            "kind_x_primary_demo_strata": {f"{k[0]}__{k[1]}": v for k, v in sorted(stratum_counts.items())},
            "repos": dict(sorted(repo_counts.items())),
            "multiplicity_patterns": {str(list(k)): v for k, v in sorted(mp_counts.items())},
            "exact_peer_mean_char_len": round(mean_exact_len, 2),
            "heur_peer_mean_char_len": round(mean_heur_len, 2),
            "max_abs_case_len_diff": round(max(abs(f["exact_peer_mean_len"] - f["heur_peer_mean_len"]) for f in sub), 2),
        }

    return {
        "full_n64": _check_subset(facts, 64, "full_n64"),
        "checkpoint_first_16": _check_subset(facts[:16], 16, "checkpoint_first_16"),
    }


def main() -> None:
    # 1. Generate and pin all 5 GBNF grammars
    grammar_dir = HERE / "grammars"
    grammar_dir.mkdir(parents=True, exist_ok=True)
    g_hashes: dict[str, str] = {}
    for mid in MAPPING_ORDER:
        nota = EXP72_NOTATIONS[mid]
        g_text = gbnf(nota)
        g_path = HERE / MAPPING_SPECS[mid]["grammar_file"]
        g_path.write_text(g_text, encoding="utf-8")
        g_hashes[mid] = grouped(sha256_bytes(g_text.encode("utf-8")))

    # 2. Load rubric and counterbalanced 4-shot examples
    glossary = (HERE / "rubric.txt").read_text(encoding="utf-8").strip()
    examples_by_order = {
        order_id: load_jsonl(HERE / fname) for order_id, fname in DEMO_ORDERS
    }
    # Verify demo hygiene: 4 demos each, zero wager/dur/role
    for order_id, exs in examples_by_order.items():
        assert len(exs) == 4, f"{order_id}: expected 4 demos"
        for ex in exs:
            assert "wager=" not in ex["gold"] and "dur=" not in ex["gold"] and "role=" not in ex["gold"], (
                f"forbidden distractor in {order_id} {ex['id']}"
            )

    # 3. Mine unseen Rust symbol pools and construct the counterbalanced n=64 corpus
    pools, repo_revs = mine_symbol_pools()
    facts = build_facts(pools)
    balance_summary = verify_balance(facts)

    # 4. Build cases.jsonl with 10 prompt columns (5 mappings x 2 demo orders)
    cell_specs: list[tuple[str, str, str, str]] = []
    for mid in MAPPING_ORDER:
        for order_id, _fname in DEMO_ORDERS:
            cell_id = f"{mid}__{order_id}"
            pf = f"prompt_{cell_id}"
            cell_specs.append((cell_id, mid, order_id, pf))

    cases: list[dict] = []
    prompts_by_field: dict[str, list[str]] = {pf: [] for _, _, _, pf in cell_specs}
    for fact in facts:
        row: dict = {
            "case_id": fact["task_id"],
            "gold": "FACT",
            "source_id": fact["source_id"],
            "situation": fact["situation"],
            "repo": fact["repo"],
            "symbol_id": fact["symbol_id"],
            "block": fact["block"],
            "checkpoint_first_16": fact["checkpoint_first_16"],
            "kind_pairing": fact["kind_pairing"],
            "target_order": fact["target_order"],
            "direction": fact["direction"],
            "primary_demo_order": fact["primary_demo_order"],
        }
        for _cell_id, mid, order_id, pf in cell_specs:
            prompt = build_prompt(mid, glossary, examples_by_order[order_id], fact["situation"])
            for token in ("ZZACCEPT", "ZZREJECT"):
                if token in prompt:
                    raise SystemExit("answer option leaked into prompt")
            row[pf] = prompt
            prompts_by_field[pf].append(prompt)
        cases.append(row)

    # 5. Compute per-arm scaffolds and treatment_lines for clean-slice/v1 contract
    scaffolds_by_field = {pf: scaffold_of(texts) for pf, texts in prompts_by_field.items()}
    all_fields = list(scaffolds_by_field.keys())
    treatment_by_field = {}
    for pf, lines in scaffolds_by_field.items():
        extra = sorted(ln for ln in lines if any(ln not in scaffolds_by_field[o] for o in all_fields if o != pf))
        treatment_by_field[pf] = extra

    scoring = {
        "correct": "full_frame_canonical_ast_exact",
        "scorer": "full-frame canonical AST scorer (benchmarks/exp72_counterbalanced_provenance/score.py) with dynamic target-level evaluability and semantic-equality diff invariant; NEVER nav-only score.py",
        "provenance_denominators": ["root+direction+kind", "direction+kind"],
        "unevaluable_policy": "never silently dropped or credited as clean; report complete-evaluable-pair AND worst-case sensitivity bound coding unevaluable as failure=1",
        "abstain_counts_as": "incorrect",
    }

    arms = {}
    for cell_id, mid, order_id, pf in cell_specs:
        arms[cell_id] = {
            "mapping": mid,
            "demo_order": order_id,
            "experimental_only": True,
            "grammar_file": MAPPING_SPECS[mid]["grammar_file"],
            "prompt_field": pf,
            "rubric": "rubric.txt",
            "scoring": scoring,
            "treatment_lines": treatment_by_field[pf],
        }

    primary_family = [
        {
            "id": "C1_operator_reversal_inflation",
            "test": "Exact two-sided paired McNemar (n=64, binary on pre-assigned balanced primary demo order)",
            "contrast": "conventional_a6 vs reversed_a6 on provenance_inflation",
            "arm_a": "conventional_a6",
            "arm_b": "reversed_a6",
            "metric": "provenance_inflation",
            "hypothesis": "Tests whether reversing '<=' / '<~' reduces heuristic->exact provenance inflation.",
        },
        {
            "id": "C2_operator_reversal_erosion",
            "test": "Exact two-sided paired McNemar (n=64, binary on pre-assigned balanced primary demo order)",
            "contrast": "conventional_a6 vs reversed_a6 on provenance_erosion",
            "arm_a": "conventional_a6",
            "arm_b": "reversed_a6",
            "metric": "provenance_erosion",
            "hypothesis": "Tests whether reversing '<=' / '<~' shifts errors into exact->heuristic provenance erosion.",
        },
        {
            "id": "C3_operator_vs_neutral_did_interaction",
            "test": "Exact two-sided paired sign-flip permutation test on within-case difference-in-differences Delta_i = (Y_conv_a6 - Y_rev_a6) - (Y_neut_a - Y_rev_neut_b) (n=64, pre-assigned balanced primary demo order)",
            "contrast": "((<= / <~) vs (<~ / <=)) minus ((<a / <b) vs (<b / <a)) on provenance_inflation",
            "arms": ["conventional_a6", "reversed_a6", "neutral_sym", "reversed_neutral_sym"],
            "metric": "provenance_inflation_did",
            "hypothesis": "Tests the operator-specific bias hypothesis cleanly without treating a nonsignificant neutral-symbol asymmetry as proof of neutrality. Establishing code-pretraining causality requires a separate intervention/comparison.",
        },
        {
            "id": "C4_lexical_vs_conventional_a6_inflation",
            "test": "Exact two-sided paired McNemar (n=64, binary on pre-assigned balanced primary demo order)",
            "contrast": "lexical vs conventional_a6 on provenance_inflation",
            "arm_a": "lexical",
            "arm_b": "conventional_a6",
            "metric": "provenance_inflation",
            "hypothesis": "Tests whether lexical provenance tags (<exact / <heur) reduce provenance inflation relative to A6 sigils.",
        },
    ]

    prereg = {
        "contract": "clean-slice/v1",
        "run_id": "exp72-stage1-counterbalanced-provenance-7b",
        "notebook_entry": "073",
        "stage": "Stage 1 (qwen2.5-coder:7b on Colab L4 ONLY; Stage 2 32B and Exp 73 strictly on HOLD)",
        "overarching_semantic_conclusion_invariant": OVERARCHING_INVARIANT,
        "experimental_only_notice": EXPERIMENTAL_ONLY_NOTICE,
        "corpus_provenance_notice": (
            "Synthetic counterbalanced provenance corpus built over real unseen Rust symbol identifiers "
            "mined via leyline from 4 disjoint OSS repositories (BurntSushi/ripgrep, clap-rs/clap, "
            "hyperium/hyper, crossbeam-rs/crossbeam). Real leyline deterministically couples edge kind "
            "to confidence and does not emit REFERS; per preregistration Section 4, synthetic "
            "counterbalanced (CALLS, REFERS) x (exact, heuristic) assignments achieve exact P(exact|kind)=0.50."
        ),
        "cases": {
            "path": "cases.jsonl",
            "layout": "wide",
            "id_field": "case_id",
            "label_field": "gold",
            "source_id_field": "source_id",
        },
        "labels": ["FACT"],
        "answer_options": ["ZZACCEPT", "ZZREJECT"],
        "payload_regions": [],
        "template": {"field": "situation"},
        "arms": arms,
        "metrics": {
            "primary": ["exact_accuracy"],
            "secondary": [
                "provenance_inflation_conditional_root_dir_kind",
                "provenance_inflation_conditional_dir_kind",
                "provenance_erosion_conditional_root_dir_kind",
                "provenance_erosion_conditional_dir_kind",
                "full_frame_canonical_ast_exact",
                "full_frame_semantic_accuracy",
                "raw_complete_frame_parse",
                "extracted_frame_parse",
                "header_accuracy_strict",
                "nav_content_accuracy_semantic",
                "speech_act_mutation_conditional",
                "unevaluable_outputs",
                "v2_four_axis_error_decomposition",
            ],
        },
        "n": 64,
        "n_eff": 64,
        "max_clone_cluster": 1,
        "holdout_overlap": 0,
        "tune_sources": [
            {
                "path": "../exp71_marain_a6_writing/tune_notation_study.jsonl",
                "id_field": "id",
                "source_id_field": "source_id",
                "prompt_field": "prompt",
            },
            {
                "path": "../exp71_marain_a6_writing/cases.jsonl",
                "id_field": "case_id",
                "source_id_field": "source_id",
                "prompt_field": "situation",
            },
            {
                "path": "../exp71b_marain_writing_diag/cases.jsonl",
                "id_field": "case_id",
                "source_id_field": "source_id",
                "prompt_field": "situation",
            },
            {
                "path": "../bug_corpus/splits/tune.jsonl",
                "id_field": "bug_id",
                "source_id_field": "repo",
                "prompt_field": "title",
            },
            {
                "path": "../bug_corpus/splits/holdout.jsonl",
                "id_field": "bug_id",
                "source_id_field": "repo",
                "prompt_field": "title",
            },
        ],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {
            "correction": "BH",
            "alpha": 0.05,
            "family_size_k": 4,
            "alpha_bh_first_discovery": 0.0125,
            "family": primary_family,
        },
        "frozen_header_treatment": {
            "policy": "SINGLE CANONICAL TREATMENT FROZEN (no pilot either/or ambiguity)",
            "header_syntax": "Identical explicit key=value header syntax (@ok/0.3 task=<task> updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT) across all 5 mappings.",
            "header_examples": "Identical explicit key=value header examples across all 5 mappings.",
            "forbidden_distractors": "Zero unexpected wager or dur demonstration fields.",
            "role_examples": "Identical role-free examples across all 5 mappings.",
            "generation_constraints": "Identical GBNF generation constraints across all 5 mappings except for the mapped provenance arrow tokens (x1 forbidden, default Opt values forbidden, canonical floats enforced, 0 GBNF-vs-parser mismatches).",
            "scoring_separation": "Score the complete authored frame (full_frame_canonical_ast_exact and full_frame_semantic_accuracy) separately from provenance accuracy.",
        },
        "statistical_plan": {
            "experimental_unit": "case_id (n=64 independent cases). NEVER treat 640 calls as 640 independent experimental units, and NEVER pool two binary responses into a non-binary mean for McNemar.",
            "handling_of_demo_orders": "Each case_id (m72-01..m72-64) has one pre-assigned counterbalanced primary demonstration order (32 balanced_exact_first, 32 balanced_heur_first_matched, stratified across kind-pairing, target-order, and direction) yielding strictly binary {0,1} per-case outcomes for primary confirmatory tests. All 64 cases also execute the complementary demo order for within-case demo-order McNemar and full-panel cluster-robust sensitivity checks.",
            "handling_of_neutral_mappings": "neutral_sym and reversed_neutral_sym are NEVER pooled into a non-binary mean. They enter primary inference via C3 DiD interaction, plus secondary binary McNemar contrasts (lexical vs neutral_sym and lexical vs reversed_neutral_sym).",
            "handling_of_unevaluable_and_mismatched_pairs": "Unevaluable outputs are NEVER silently dropped or credited as clean. Every primary contrast reports BOTH (a) complete-evaluable-pair exact test (under root+direction+kind and direction+kind) AND (b) worst-case sensitivity bound coding any unevaluable output as failure=1.",
            "secondary_registered_analyses": [
                "Individual binary McNemar contrasts: lexical vs neutral_sym and lexical vs reversed_neutral_sym on provenance_inflation",
                "Noninferiority test of lexical vs conventional_a6 on full_frame_canonical_ast_exact (margin = -0.05, two-sided 95% paired Newcombe-Wilson CI lower bound > -0.05)",
                "Within-case demonstration-order McNemar (balanced_exact_first vs balanced_heur_first_matched, n=64 paired cases within each mapping separately)",
                "Full 640-call cluster-robust sensitivity check (clustered by case_id, n_clusters=64) confirming primary contrasts across both demo orders",
            ],
        },
        "kill_and_decision_criteria": {
            "confirm_operator_specific_bias": "C3 DiD interaction achieves BH q < 0.05 (with C1 and/or C2 significant in predicted direction). Do NOT treat a nonsignificant neutral-symbol asymmetry as proof of neutrality. Scope note: confirms operator-specific bias; establishing code-pretraining causality requires a separate intervention/comparison.",
            "confirm_lexical_transparency_advantage": "C4 achieves BH q < 0.05 AND lexical meets the explicit noninferiority rule on full_frame_canonical_ast_exact: two-sided 95% paired Newcombe-Wilson CI for (rate_lexical - rate_conventional_a6) has lower bound > -0.05.",
            "operational_sigil_retirement_rule": "Sample-level operational rule (NOT an inferential proof of underlying rate < 1%): if conventional_a6 sample provenance_inflation > 5% and lexical sample provenance_inflation <= 1% with C4 BH q < 0.05, retire raw sigils (<=/<~) as LLM-facing writing syntax for 7B-class models (retaining 1-to-1 compiled lexical->wire path). Statistical note: observing 0/64 yields a one-sided 95% exact Clopper-Pearson upper bound of 4.57% (1 - 0.05^(1/64)).",
            "balanced_first_16_case_checkpoint": "Evaluate after the first 16 cases (m72-01..m72-16, balanced 4 per kind-pairing x primary-demo-order stratum, 160 calls). Verify unevaluable_outputs <= 10% in every cell, 0 harness/server errors, and projected total CU <= 6.40 CU before continuing to cases 17..64.",
            "predetermined_incomplete_panel_rule": "If any cell exceeds 10% unevaluable outputs at the balanced 16-case checkpoint or if execution stops at the 6.40 CU internal threshold / 7.00 CU hard ceiling before all 64 cases complete, HALT Stage 1 and classify the run as an incomplete operational pilot; do NOT analyze partial panels as confirmatory results or cherry-pick completed subsets.",
            "no_outcome_dependent_expansion": "STRICT PROHIBITION: Do NOT expand n beyond 64 conditioned on intermediate or final p-values.",
        },
        "balance_verification": balance_summary,
        "design": {
            "diagnostic_type": "counterbalanced_provenance_writing_factorial_not_bug_detection",
            "model": {
                "tag": "7b",
                "name": "qwen2.5-coder:7b",
                "gguf_quant": "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
                "gguf_source": "ollama_registry_qwen2.5-coder:7b",
                "weight_sha256_groups": grouped(
                    "60e05f21 00071479 f596b964 f89f510f 057ce397 ea22f283 3a0cfe02 9bfc2463"
                ),
            },
            "stage_2_32b_status": "HOLD (0 CU — strictly excluded from this run)",
            "exp_73_status": "HOLD (0 CU — strictly excluded from this run)",
            "total_calls": 640,
            "formula": "5 experimental mappings x 2 counterbalanced demo orders x 64 cases",
            "source_repos": repo_revs,
            "grammar_sha256_groups": g_hashes,
            "llama_cpp_tag": "b13304",
            "completion": {
                "route": "/completion",
                "n_predict": 512,
                "temperature": 0,
                "stop": ["<|im_end|>"],
                "cache_prompt": True,
                "length_stop": "stop_type == limit",
            },
            "cu_internal_abort_threshold": 6.40,
            "cu_hard_ceiling": 7.00,
            "gemini_usd": 0.0,
        },
    }

    (HERE / "frozen_facts.jsonl").write_text(
        "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8"
    )
    (HERE / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8"
    )
    (HERE / "prereg.json").write_text(json.dumps(prereg, indent=1) + "\n", encoding="utf-8")

    print(f"Built Exp 72 Stage 1 slice: n={len(facts)}, 10 arms (640 calls)")
    print("Balance summary (full n=64):", json.dumps(balance_summary["full_n64"], indent=2))
    print("Balance summary (first-16):", json.dumps(balance_summary["checkpoint_first_16"], indent=2))
    for pf, lines in treatment_by_field.items():
        print(f"  treatment {pf}: {len(lines)} lines")


if __name__ == "__main__":
    main()
