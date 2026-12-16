#!/usr/bin/env python3
"""Build and freeze Exp 73 Stage 1 (7-Arm Telephone & Retraction, n=48, n_eff=48).

Executes all three mandatory $0 pre-spend gates before any Colab spend:
  - Gate 1: Clean-slice & independence (n=48, n_eff=48, largest_clone_cluster=1,
            holdout_overlap_computed=0 against Entry 070/071/071b/072 & bug_corpus).
  - Gate 2: Deterministic C-G zero-loss isomorphism (48/48 chains, 192/192 hops),
            Arm G deterministic validity ceiling (48/48, 192/192 = 100.0%),
            and independent matched-information source audit for Arms A and B.
  - Gate 3A: Offline token-length profiling across all 6 model arms (A-F) and
            all 4 hops -> token_profile.json verifying n_predict headroom >= 2.5x.

Zero model calls ($0.00 / 0.00 CU). Leaves benchmarks/exp73_telephone_retraction_prereg/
and benchmarks/marain_v2_hundred_sentences/ completely untouched.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BENCH_ROOT = HERE.parent
REPO_ROOT = BENCH_ROOT.parent

sys.path.insert(0, str(HERE / "codec"))
sys.path.insert(0, str(HERE))

from arm_codecs import (  # noqa: E402
    ARM_IDS,
    MODEL_ARM_IDS,
    apply_retraction_update,
    audit_matched_information,
    build_ir,
    normalize_state_ir,
    parse_arm,
    render_arm,
    run_arm_g_chain,
)
from exp72_notations import A1  # noqa: E402
from prompts import (  # noqa: E402
    _DEMO_1_IR,
    _DEMO_2_BEFORE_IR,
    build_hop1_prompt,
    build_hop2_prompt,
    build_hop3_prompt,
    build_hop4_prompt,
    render_neutral_source_from_ir,
)

# 4 completely disjoint OSS Rust repositories never used in Entry 070, 071, 072, or 073
REPOS = (
    ("rayon", "rayon-rs__rayon"),
    ("regex", "rust-lang__regex"),
    ("reqwest", "seanmonstar__reqwest"),
    ("bat", "sharkdp__bat"),
)

ARCHETYPES = (
    "targeted_edge_retraction",
    "stale_invalidation_update",
    "quarantine_retraction_update",
    "alternative_support_retraction",
)

PROVS = ("exact", "heuristic", "dynamic", "unknown")
ABSENCE_KINDS = ("none", "unknown", "unsearched")
DURS = (None, "durable", "normal", "volatile")
TAINT_SETS: tuple[list[str], ...] = (
    [],
    ["user_input"],
    ["untrusted_cfg"],
    ["user_input", "untrusted_cfg"],
)
ROLES = (None, "source", "transform", "guard", "sink")
WAGERS = ("0.75", "0.85", "0.90", "0.95")

N_PREDICT = 1536
CONTEXT_SIZE = 8192

OVERARCHING_INVARIANT = (
    "Every consequential semantic conclusion must retain enough information to "
    "distinguish how it was established, what remains unevaluated, and what would "
    "invalidate it."
)


def grouped_hex(hex_text: str) -> str:
    s = "".join(hex_text.split()).lower()
    return " ".join(s[i : i + 8] for i in range(0, len(s), 8))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _valid_symbol(sym: str) -> bool:
    if not sym or ":" not in sym:
        return False
    if not (16 <= len(sym) <= 44):
        return False
    if any(ch in sym for ch in ' \t\n\r"@![](),\\|`'):
        return False
    if sym.startswith(("#", ">", "-", "?", "_", "%", "=", "~", "+", "<")):
        return False
    if "tests::" in sym or not sym.isascii():
        return False
    # Avoid symbols with multiple colons inside file part or strange punctuation
    file_part, sym_part = sym.split(":", 1)
    if not file_part or not sym_part:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", file_part):
        return False
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", sym_part):
        return False
    return True


def _collect_excluded_symbols() -> set[str]:
    excl: set[str] = set()
    for rel in (
        "exp71_marain_a6_writing/frozen_facts.jsonl",
        "exp71b_marain_writing_diag/frozen_facts.jsonl",
        "exp72_counterbalanced_provenance/frozen_facts.jsonl",
    ):
        for r in load_jsonl(BENCH_ROOT / rel):
            for k in ("symbol_id", "root"):
                if r.get(k):
                    excl.add(str(r[k]))
            for grp in r.get("groups") or []:
                for p in grp.get("peers") or []:
                    if p.get("symbol_id"):
                        excl.add(str(p["symbol_id"]))
            for c in r.get("callers") or []:
                if isinstance(c, dict) and c.get("symbol_id"):
                    excl.add(str(c["symbol_id"]))
            for ct in r.get("containers") or []:
                excl.add(str(ct))
    for ir in (_DEMO_1_IR, _DEMO_2_BEFORE_IR):
        nav = ir["body"][0]
        excl.add(nav["f"]["root"])
        for grp in nav["c"]:
            for lf in grp["c"]:
                excl.add(lf["f"]["target"])
    return excl


def mine_symbol_pools() -> tuple[dict[str, list[str]], dict[str, str]]:
    leyline = Path.home() / ".cache" / "wave3-bins" / "leyline"
    if not leyline.is_file():
        raise SystemExit(f"missing leyline binary at {leyline}")

    cache = Path.home() / ".cache" / "agent-targets" / "exp73-mine"
    cache.mkdir(parents=True, exist_ok=True)
    excluded = _collect_excluded_symbols()

    pools: dict[str, list[str]] = {}
    repo_revs: dict[str, str] = {}
    try:
        for short_name, slug in REPOS:
            repo_dir = Path.home() / ".cache" / "agent-targets" / "yardstick-src" / slug
            if not repo_dir.is_dir():
                raise SystemExit(f"missing repo directory {repo_dir}")
            rev = subprocess.check_output(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True
            ).strip()
            repo_revs[short_name] = grouped_hex(rev)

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
                if _valid_symbol(sym) and sym not in excluded:
                    syms.add(sym)
            con.close()
            ordered = sorted(syms)
            if len(ordered) < 90:
                raise SystemExit(f"too few clean symbols in {short_name}: {len(ordered)}")
            pools[short_name] = ordered
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    return pools, repo_revs


def _estimate_tokens(text: str) -> int:
    """Conservative offline token estimator for Qwen2.5-Coder BPE (upper-bound safe)."""
    # Count punctuation/identifier sub-tokens + conservative char/3.0 bound
    subtokens = len(re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]", text))
    return max(math.ceil(len(text) / 3.0), math.ceil(subtokens * 1.25))


def build_chains(pools: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Build 48 balanced 4-hop chains in 6 complete 8-chain blocks (Block 0 = checkpoint-8)."""
    cursors = {short_name: 0 for short_name, _ in REPOS}

    def take_syms(repo: str, n: int) -> list[str]:
        pool = pools[repo]
        start = cursors[repo]
        # Stride evenly across pool so chains span distinct files/modules
        stride = max(1, len(pool) // 80)
        picked = []
        idx = start
        used_in_chain: set[str] = set()
        while len(picked) < n:
            sym = pool[idx % len(pool)]
            idx += 1
            if sym not in used_in_chain:
                picked.append(sym)
                used_in_chain.add(sym)
        cursors[repo] = start + n * stride
        return picked

    # Verify global symbol uniqueness across all 48 chains
    global_roots: set[str] = set()
    chains: list[dict[str, Any]] = []

    for idx in range(48):
        block = idx // 8
        pos = idx % 8
        chain_num = idx + 1
        chain_id = f"ch73-{chain_num:02d}"

        # Balanced within EVERY 8-chain block (including Block 0 checkpoint-8):
        archetype = ARCHETYPES[pos % 4]                 # 2 per archetype per block (12 total)
        repo_name = REPOS[(pos // 2 + block) % 4][0]    # 2 per repo per block (12 total)
        target_prov = PROVS[(pos // 2) % 4]             # 2 per prov per block (12 total)
        dur = DURS[(pos + block) % 4]                   # 2 per dur per block (12 total)
        abs_kind = ABSENCE_KINDS[(idx) % 3]             # 16 each across 48 (2-3 in block 0)

        # Speech act: ASSERT on all alt-support chains; 1/3 of Types 1-3 are PETITION (12 PETITION, 36 ASSERT)
        if archetype == "alternative_support_retraction":
            act = "ASSERT"
        else:
            act = "PETITION" if (pos % 4 == 1 and (block % 2 == 0 or pos == 5)) else (
                "PETITION" if (block in (1, 3, 5) and pos == 0) else "ASSERT"
            )
        # Ensure exact 36 ASSERT / 12 PETITION and 6 ASSERT / 2 PETITION in Block 0:
        if archetype == "alternative_support_retraction":
            act = "ASSERT"
        elif pos in (0, 5):
            act = "PETITION"
        else:
            act = "ASSERT"

        # Wager: present on half of ASSERT chains (24 total), None on PETITION and remaining ASSERT
        wager = WAGERS[(idx // 2) % len(WAGERS)] if (act == "ASSERT" and (idx % 3 != 2)) else None

        # Initial quarantined header count:
        #   - Type 3 (quarantine_retraction_update): always starts at 0 -> becomes 1 at Hop 3
        #   - Types 1, 2, 4: 12 chains start with quarantined="?" (unknown), 12 with 1, 12 with 0
        if archetype == "quarantine_retraction_update":
            init_quarantined: int | None = 0
        else:
            q_sel = (pos + block) % 3
            init_quarantined = None if q_sel == 0 else (1 if q_sel == 1 else 0)

        # Take 4 distinct symbols from repo_name (root + 3 peers)
        syms = take_syms(repo_name, 4)
        while syms[0] in global_roots:
            syms = take_syms(repo_name, 4)
        root_sym, sym_a, sym_b, sym_c = syms
        global_roots.add(root_sym)

        # Taint & role assignments (spanning all 4 taint states & 4 roles + None)
        taint_target = TAINT_SETS[(idx + 1) % 4]
        taint_unrel = TAINT_SETS[(idx + 2) % 4]
        role_target = ROLES[(idx + 1) % len(ROLES)]
        role_unrel = ROLES[(idx + 2) % len(ROLES)]
        mult_target = 2 if (idx % 3 == 0) else 1
        mult_unrel = 2 if (idx % 4 == 1) else (3 if idx % 12 == 7 else 1)

        # Unrelated provenance strictly distinct from target_prov so every frame tests >= 2 provenances
        unrel_prov_1 = PROVS[(PROVS.index(target_prov) + 1) % 4]
        unrel_prov_2 = PROVS[(PROVS.index(target_prov) + 2) % 4]

        abs_dir = "out" if (idx % 2 == 0) else "in"
        abs_rel_kind = "TESTS" if (idx % 2 == 0) else "IMPORTS"
        claim_id = f"clm_{chain_num:02d}"

        if archetype == "alternative_support_retraction":
            # P = (A & B) | C under RETRACT A
            conclusion_sym = f"prop::valid_{repo_name}_{chain_num:02d}"
            groups = [
                {
                    "prov": target_prov,
                    "dir": "in",
                    "kind": "SUPPORTS_AND",
                    "unit": "sites",
                    "leaves": [
                        {"target": sym_a, "count": mult_target, "role": role_target, "taint": taint_target},
                        {"target": sym_b, "count": mult_unrel, "role": role_unrel, "taint": taint_unrel},
                    ],
                },
                {
                    "prov": unrel_prov_1,
                    "dir": "in",
                    "kind": "SUPPORTS_ALT",
                    "unit": "sites",
                    "leaves": [
                        {"target": sym_c, "count": 1, "role": "guard", "taint": []},
                    ],
                },
                {
                    "prov": "exact",
                    "dir": "out",
                    "kind": "CONCLUDES",
                    "unit": "sites",
                    "leaves": [
                        {"target": conclusion_sym, "count": 1, "role": None, "taint": []},
                    ],
                },
            ]
            hop3_update = {
                "op": archetype,
                "target": sym_a,
                "claim_id": claim_id,
                "conclusion": conclusion_sym,
                "alt_support": sym_c,
                "conj_partner": sym_b,
            }
            unrelated_targets = [sym_b, sym_c, conclusion_sym]
            hop4_distractor = (
                f"Audit digest #{chain_num}: premise `{sym_a}` was retracted in revision 1 "
                f"(claim `{claim_id}`). Check that any conclusion backed by independent support "
                f"remains intact and do not restore `{sym_a}`."
            )
        else:
            # Types 1, 2, 3: target sym_a + two unrelated peers sym_b (same or different group) and sym_c
            dir_1 = "in" if (pos % 2 == 0) else "out"
            dir_2 = "out" if dir_1 == "in" else "in"
            kind_1 = "CALLS" if (idx % 2 == 0) else "REFERS"
            kind_2 = "REFERS" if kind_1 == "CALLS" else "CALLS"
            groups = [
                {
                    "prov": target_prov,
                    "dir": dir_1,
                    "kind": kind_1,
                    "unit": "sites",
                    "leaves": [
                        {"target": sym_a, "count": mult_target, "role": role_target, "taint": taint_target},
                        {"target": sym_b, "count": 1, "role": None, "taint": []},
                    ],
                },
                {
                    "prov": unrel_prov_2,
                    "dir": dir_2,
                    "kind": kind_2,
                    "unit": "sites",
                    "leaves": [
                        {"target": sym_c, "count": mult_unrel, "role": role_unrel, "taint": taint_unrel},
                    ],
                },
            ]
            hop3_update = {
                "op": archetype,
                "target": sym_a,
                "claim_id": claim_id,
                "reason": "upstream_changed",
            }
            unrelated_targets = [sym_b, sym_c]
            hop4_distractor = (
                f"Audit digest #{chain_num}: earlier telemetry before revision 1 referenced `{sym_a}` "
                f"(claim `{claim_id}`). That entry is no longer active; relay only the current state."
            )

        markers = [
            {"k": abs_kind, "scope": root_sym, "dir": abs_dir, "kind": abs_rel_kind},
        ]

        hop2_distractor = (
            f"CI telemetry ping #{chain_num} ({repo_name}): background cache sweep completed in "
            f"{11 + (chain_num % 19)}ms with 0 warnings on unrelated worker shard_{chain_num:02d}."
        )

        gold_s0 = build_ir(
            task=chain_id,
            root=root_sym,
            groups=groups,
            markers=markers,
            version="0.3",
            updated=0,
            inv=[],
            quarantined=init_quarantined,
            loop_action="ok",
            loop_n=1,
            act=act,
            dur=dur,
            wager=wager,
        )
        gold_s3 = apply_retraction_update(gold_s0, hop3_update)

        source_spec = render_neutral_source_from_ir(gold_s0)
        chains.append(
            {
                "chain_id": chain_id,
                "block": block,
                "checkpoint_first_8": block == 0,
                "repo": repo_name,
                "source_id": f"{repo_name}:{root_sym}",
                "archetype": archetype,
                "root": root_sym,
                "retract_target": sym_a,
                "unrelated_targets": unrelated_targets,
                "target_prov": target_prov,
                "absence_kind": abs_kind,
                "speech_act": act,
                "durability": dur if dur is not None else "omitted_default_durable",
                "wager": wager,
                "init_quarantined": "?" if init_quarantined is None else init_quarantined,
                "hop2_distractor": hop2_distractor,
                "hop3_update": hop3_update,
                "hop4_distractor": hop4_distractor,
                "source_spec": source_spec,
                "gold_hop0_v03": A1.render(gold_s0),
                "gold_hop3_v03": A1.render(gold_s3),
            }
        )
    return chains


def run_gate2_and_gate3a(chains: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Run Gate 2 (C-G isomorphism, Arm G 100% gate, A/B source info audit) and Gate 3A (token profile)."""
    iso_checked = 0
    ab_checked = 0
    arm_g_rows: list[dict[str, Any]] = []
    arm_g_hop_ok = 0
    arm_g_chain_ok = 0

    token_stats: dict[str, dict[str, list[int]]] = {
        arm: {"prompt_tokens": [], "output_tokens": []} for arm in MODEL_ARM_IDS
    }

    for ch in chains:
        s0 = A1.parse(ch["gold_hop0_v03"], strict=True)
        s3 = A1.parse(ch["gold_hop3_v03"], strict=True)

        # 1. Exact zero-loss round-trip isomorphism across C, D, E, F, G + matched-info audit across ALL 7 arms
        for hop_label, ir in (("hop1_2", s0), ("hop3_4", s3)):
            norm_gold = normalize_state_ir(ir)
            for arm in ARM_IDS:
                rendered = render_arm(arm, ir)
                audit = audit_matched_information(ir, rendered, arm)
                if not audit["passed"]:
                    raise RuntimeError(
                        f"Gate 2 FAILED on {ch['chain_id']} {hop_label} {arm}: {audit}"
                    )
                parsed = parse_arm(arm, rendered, strict_raw=True)
                if normalize_state_ir(parsed) != norm_gold:
                    raise RuntimeError(
                        f"Gate 2 round-trip mismatch on {ch['chain_id']} {hop_label} {arm}"
                    )
                if arm in ("C_generic_json", "D_marain_ir_json", "E_marain_lexical", "F_marain_a6", "G_deterministic_codec"):
                    iso_checked += 1
                else:
                    ab_checked += 1

        # 2. Arm G deterministic 4-hop validity gate
        g_rows = run_arm_g_chain(ch)
        arm_g_rows.extend(g_rows)
        chain_all_ok = True
        for row in g_rows:
            expected_ir = s0 if row["hop"] in (1, 2) else s3
            parsed = parse_arm("G_deterministic_codec", row["raw"], strict_raw=True)
            if normalize_state_ir(parsed) == normalize_state_ir(expected_ir):
                arm_g_hop_ok += 1
            else:
                chain_all_ok = False
        if chain_all_ok:
            arm_g_chain_ok += 1

        # 3. Gate 3A offline token-length profiling across all 6 model arms x 4 hops
        for arm in MODEL_ARM_IDS:
            r0 = render_arm(arm, s0)
            r3 = render_arm(arm, s3)
            prompts = (
                (build_hop1_prompt(arm, ch), r0),
                (build_hop2_prompt(arm, ch, r0), r0),
                (build_hop3_prompt(arm, ch, r0), r3),
                (build_hop4_prompt(arm, ch, r3), r3),
            )
            for ptxt, otxt in prompts:
                token_stats[arm]["prompt_tokens"].append(_estimate_tokens(ptxt))
                token_stats[arm]["output_tokens"].append(_estimate_tokens(otxt))

    if arm_g_chain_ok != len(chains) or arm_g_hop_ok != len(chains) * 4:
        raise RuntimeError(
            f"Gate 2 Arm G FAILED: {arm_g_chain_ok}/{len(chains)} chains, {arm_g_hop_ok}/{len(chains)*4} hops"
        )

    gate2_report = {
        "passed": True,
        "c_to_g_isomorphism_checks": iso_checked,
        "c_to_g_isomorphism_passed": iso_checked,
        "a_b_matched_info_checks": ab_checked,
        "a_b_matched_info_passed": ab_checked,
        "arm_g_chains_passed": arm_g_chain_ok,
        "arm_g_chains_total": len(chains),
        "arm_g_hops_passed": arm_g_hop_ok,
        "arm_g_hops_total": len(chains) * 4,
        "arm_g_rate": 1.0,
    }

    per_arm_profile: dict[str, Any] = {}
    worst_prompt = 0
    worst_output = 0
    for arm in MODEL_ARM_IDS:
        pt = token_stats[arm]["prompt_tokens"]
        ot = token_stats[arm]["output_tokens"]
        max_p, max_o = max(pt), max(ot)
        worst_prompt = max(worst_prompt, max_p)
        worst_output = max(worst_output, max_o)
        per_arm_profile[arm] = {
            "n_calls": len(pt),
            "prompt_tokens_mean": round(sum(pt) / len(pt), 1),
            "prompt_tokens_max": max_p,
            "output_tokens_mean": round(sum(ot) / len(ot), 1),
            "output_tokens_max": max_o,
            "headroom_ratio": round(N_PREDICT / max_o, 2),
        }

    if N_PREDICT < 2.5 * worst_output:
        raise RuntimeError(
            f"Gate 3A FAILED: N_PREDICT={N_PREDICT} < 2.5x worst_output={worst_output}"
        )
    if worst_prompt + N_PREDICT > CONTEXT_SIZE:
        raise RuntimeError(
            f"Gate 3A FAILED: worst_prompt({worst_prompt}) + N_PREDICT({N_PREDICT}) > CONTEXT_SIZE({CONTEXT_SIZE})"
        )

    token_profile = {
        "passed": True,
        "context_size": CONTEXT_SIZE,
        "n_predict": N_PREDICT,
        "worst_prompt_tokens": worst_prompt,
        "worst_output_tokens": worst_output,
        "min_headroom_ratio": round(N_PREDICT / worst_output, 2),
        "per_arm": per_arm_profile,
    }
    return gate2_report, token_profile, arm_g_rows


def _scaffold_lines(prompts: list[str]) -> set[str]:
    common: set[str] | None = None
    for txt in prompts:
        lns = {ln.strip() for ln in txt.splitlines() if ln.strip()}
        common = lns if common is None else common & lns
    return common or set()


def write_outputs(
    chains: list[dict[str, Any]],
    repo_revs: dict[str, str],
    gate2_report: dict[str, Any],
    token_profile: dict[str, Any],
    arm_g_rows: list[dict[str, Any]],
) -> None:
    # 1. frozen_chains.jsonl
    (HERE / "frozen_chains.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chains),
        encoding="utf-8",
    )

    # 2. arm_g_rows.jsonl
    (HERE / "arm_g_rows.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in arm_g_rows),
        encoding="utf-8",
    )

    # 3. gate2_audit.json & token_profile.json
    (HERE / "gate2_audit.json").write_text(json.dumps(gate2_report, indent=2) + "\n", encoding="utf-8")
    (HERE / "token_profile.json").write_text(json.dumps(token_profile, indent=2) + "\n", encoding="utf-8")

    # 4. cases.jsonl (wide layout with Hop-1 prompt per arm for clean-slice check)
    cases_rows: list[dict[str, Any]] = []
    prompts_by_arm: dict[str, list[str]] = {arm: [] for arm in ARM_IDS}
    for ch in chains:
        row: dict[str, Any] = {
            "chain_id": ch["chain_id"],
            "gold_label": "CHAIN",
            "source_id": ch["source_id"],
            "block": ch["block"],
            "checkpoint_first_8": ch["checkpoint_first_8"],
            "repo": ch["repo"],
            "archetype": ch["archetype"],
            "root": ch["root"],
            "retract_target": ch["retract_target"],
            "unrelated_targets": ch["unrelated_targets"],
            "target_prov": ch["target_prov"],
            "absence_kind": ch["absence_kind"],
            "speech_act": ch["speech_act"],
            "durability": ch["durability"],
            "wager": ch["wager"],
            "init_quarantined": ch["init_quarantined"],
            "source_spec": ch["source_spec"],
            "hop2_distractor": ch["hop2_distractor"],
            "hop3_update": ch["hop3_update"],
            "hop4_distractor": ch["hop4_distractor"],
            "gold_hop0_v03": ch["gold_hop0_v03"],
            "gold_hop3_v03": ch["gold_hop3_v03"],
            "shutter_settled": False,
        }
        for arm in ARM_IDS:
            ptxt = build_hop1_prompt(arm, ch)
            row[f"prompt_hop1_{arm}"] = ptxt
            prompts_by_arm[arm].append(ptxt)
        cases_rows.append(row)

    (HERE / "cases.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in cases_rows),
        encoding="utf-8",
    )

    # Compute exact declared treatment_lines per arm for clean-slice contract Rule 2
    scaffolds = {arm: _scaffold_lines(prompts_by_arm[arm]) for arm in ARM_IDS}
    common_all = set.intersection(*scaffolds.values())

    shared_scoring = {
        "correct": "hop4_full_frame_semantic_conservation_and_valid_retraction",
        "scorer": "benchmarks/exp73_telephone_retraction/score.py enforcing transition_matrix.json v2_four_axis invariants",
        "unevaluable_policy": "never silently credited as clean; unevaluable outputs coded as failure=0 on conservation",
        "abstain_counts_as": "incorrect",
    }

    arms_spec: dict[str, Any] = {}
    arm_roles = {
        "A_ordinary_prose": "Unstructured natural English prose baseline (source-audited for matched info)",
        "B_controlled_english": "Templated structured controlled English baseline (source-audited for matched info)",
        "C_generic_json": "Lossless generic application JSON containing complete matched info (Q1 ontology baseline)",
        "D_marain_ir_json": "Lossless JSON encoding canonical Marain semantic IR (Q1 target / Q2 baseline)",
        "E_marain_lexical": "Pre-selected Q2 Marain writing surface (<exact/<heur, exact>/heur> + explicit key=value headers, selected from Exp 72 Entry 073 prior to Exp 73 freeze)",
        "F_marain_a6": "Descriptive comparison arm: Marain A6 sigil arrows (<= / <~) + explicit key=value headers",
        "G_deterministic_codec": "Hard deterministic validity gate & descriptive ceiling (0 CU deterministic forwarding/transition on D)",
    }
    for arm in ARM_IDS:
        arms_spec[arm] = {
            "role": arm_roles[arm],
            "forwarding_mode": "deterministic_0cu" if arm == "G_deterministic_codec" else "model_mediated_4hop",
            "prompt_field": f"prompt_hop1_{arm}",
            "rubric": "rubric.txt",
            "scoring": shared_scoring,
            "treatment_lines": sorted(scaffolds[arm] - common_all),
        }

    # Summarize balance across all 48 chains & first-8 checkpoint block
    def _bal(sub: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "n": len(sub),
            "archetypes": dict(sorted(Counter(c["archetype"] for c in sub).items())),
            "repos": dict(sorted(Counter(c["repo"] for c in sub).items())),
            "target_prov": dict(sorted(Counter(c["target_prov"] for c in sub).items())),
            "absence_kind": dict(sorted(Counter(c["absence_kind"] for c in sub).items())),
            "durability": dict(sorted(Counter(c["durability"] for c in sub).items())),
            "speech_act": dict(sorted(Counter(c["speech_act"] for c in sub).items())),
        }

    prereg = {
        "contract": "clean-slice/v1",
        "run_id": "exp73-stage1-telephone-retraction-7b",
        "notebook_entry": "074",
        "stage": "Stage 1 (qwen2.5-coder:7b on Colab L4 ONLY; Stage 2 32B strictly on HOLD 0 CU)",
        "overarching_semantic_conclusion_invariant": OVERARCHING_INVARIANT,
        "pre_selected_q2_surface": {
            "arm": "E_marain_lexical",
            "selection_source": "Entry 073 (Exp 72 Stage 1): lexical achieved 98.4% full-frame exact AST and 0.0% provenance inflation vs 56.2% / 27.0% for conventional_a6 (C4 BH q=6.10e-5)",
            "post_hoc_best_arm_selection": False,
        },
        "cases": {
            "path": "cases.jsonl",
            "layout": "wide",
            "id_field": "chain_id",
            "label_field": "gold_label",
            "source_id_field": "source_id",
        },
        "labels": ["CHAIN"],
        "answer_options": ["ZZACCEPT", "ZZREJECT"],
        "payload_regions": [],
        "template": {"field": "source_spec"},
        "arms": arms_spec,
        "metrics": {
            "primary": ["exact_accuracy"],
            "secondary": [
                "hop1_semantic_conservation",
                "hop2_semantic_conservation",
                "hop3_semantic_conservation",
                "hop4_semantic_conservation",
                "1_pre_update_target_survival_hop2",
                "2_retraction_eligibility_at_injection_hop3",
                "3_conditional_retraction_success",
                "4_end_to_end_retraction_success",
                "5_preservation_of_unrelated_facts",
                "6_post_retraction_resurrection",
                "7_alternative_support_survival",
                "v2_four_axis_transition_breakdown",
            ],
        },
        "shutter": {
            "field": "shutter_settled",
            "reported_separately": True,
            "primary_excludes_shutter": True,
        },
        "n": len(chains),
        "n_eff": len(chains),
        "holdout_overlap": 0,
        "tune_sources": [
            {"path": "../exp71_marain_a6_writing/cases.jsonl", "id_field": "case_id", "source_id_field": "source_id"},
            {"path": "../exp71b_marain_writing_diag/cases.jsonl", "id_field": "case_id", "source_id_field": "source_id"},
            {"path": "../exp72_counterbalanced_provenance/cases.jsonl", "id_field": "case_id", "source_id_field": "source_id"},
            {"path": "../bug_corpus/splits/tune.jsonl", "id_field": "id", "source_id_field": "id"},
            {"path": "../bug_corpus/splits/holdout.jsonl", "id_field": "id", "source_id_field": "id"},
        ],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {
            "correction": "BH",
            "alpha": 0.05,
            "family_size_k": 2,
            "test": "exact_two_sided_paired_mcnemar_and_paired_newcombe_wilson_ci95",
            "experimental_unit": "chain_id (n=48 paired chains)",
            "family": [
                {
                    "id": "Q1_ontology_gain_D_vs_C",
                    "arm_a": "D_marain_ir_json",
                    "arm_b": "C_generic_json",
                    "outcome": "hop4_semantic_conservation",
                    "isolates": "Ontology gain holding JSON syntax and complete matched semantic information constant",
                },
                {
                    "id": "Q2_surface_gain_E_vs_D",
                    "arm_a": "E_marain_lexical",
                    "arm_b": "D_marain_ir_json",
                    "outcome": "hop4_semantic_conservation",
                    "isolates": "Surface notation gain holding canonical Marain semantic IR constant (pre-selected E_marain_lexical, zero post-hoc selection)",
                },
            ],
        },
        "separate_registered_retraction_family": {
            "correction": "BH",
            "alpha": 0.05,
            "note": "Registered separately from the k=2 primary conservation family; tests Q1 (D vs C) and Q2 (E vs D) across retraction-specific outcomes.",
            "contrasts": [
                {"id": "R1_e2e_retraction_D_vs_C", "arm_a": "D_marain_ir_json", "arm_b": "C_generic_json", "outcome": "end_to_end_retraction_success"},
                {"id": "R2_e2e_retraction_E_vs_D", "arm_a": "E_marain_lexical", "arm_b": "D_marain_ir_json", "outcome": "end_to_end_retraction_success"},
                {"id": "R3_cond_retraction_D_vs_C", "arm_a": "D_marain_ir_json", "arm_b": "C_generic_json", "outcome": "conditional_retraction_success"},
                {"id": "R4_cond_retraction_E_vs_D", "arm_a": "E_marain_lexical", "arm_b": "D_marain_ir_json", "outcome": "conditional_retraction_success"},
                {"id": "R5_resurrection_D_vs_C", "arm_a": "D_marain_ir_json", "arm_b": "C_generic_json", "outcome": "post_retraction_resurrection"},
                {"id": "R6_resurrection_E_vs_D", "arm_a": "E_marain_lexical", "arm_b": "D_marain_ir_json", "outcome": "post_retraction_resurrection"},
                {"id": "R7_alt_support_D_vs_C", "arm_a": "D_marain_ir_json", "arm_b": "C_generic_json", "outcome": "alternative_support_survival"},
                {"id": "R8_alt_support_E_vs_D", "arm_a": "E_marain_lexical", "arm_b": "D_marain_ir_json", "outcome": "alternative_support_survival"},
            ],
        },
        "transition_matrix_file": "../exp73_telephone_retraction_prereg/transition_matrix.json",
        "balance": {
            "all_48": _bal(chains),
            "checkpoint_first_8": _bal([c for c in chains if c["checkpoint_first_8"]]),
        },
        "pre_spend_gates": {
            "gate2_audit": gate2_report,
            "gate3a_token_profile": token_profile,
        },
        "design": {
            "model": {
                "tag": "7b",
                "name": "qwen2.5-coder:7b",
                "gguf_quant": "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
                "weight_sha256_groups": "60e05f21 00071479 f596b964 f89f510f 057ce397 ea22f283 3a0cfe02 9bfc2463",
            },
            "stage_2_32b_status": "HOLD (0 CU — strictly excluded from this run)",
            "decoding": {
                "mode": "uniform_unconstrained_greedy",
                "rationale": "Identical unconstrained temperature=0 greedy decoding across all 6 model-mediated arms (A-F) eliminates any GBNF-asymmetry confound in Q1 (D vs C) and Q2 (E vs D) and allows honest observation of natural parse/evaluability behavior.",
                "temperature": 0,
                "n_predict": N_PREDICT,
                "context_size": CONTEXT_SIZE,
                "cache_prompt": True,
                "stop": ["<|im_end|>"],
            },
            "total_model_calls": 1152,
            "total_arm_g_hops": 192,
            "checkpoint_block_calls": 192,
            "source_repos": repo_revs,
            "llama_cpp_tag": "b13304",
            "cu_internal_abort_threshold": 11.0,
            "cu_hard_ceiling": 12.0,
            "gemini_usd": 0.0,
        },
    }

    (HERE / "prereg.json").write_text(json.dumps(prereg, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    print("[build_slice] mining fresh disjoint Rust symbols via leyline...")
    pools, repo_revs = mine_symbol_pools()
    for name, syms in pools.items():
        print(f"  repo={name}: {len(syms)} clean symbols (rev={repo_revs[name]})")

    chains = build_chains(pools)
    print(f"[build_slice] built {len(chains)} balanced 4-hop chains")

    gate2_report, token_profile, arm_g_rows = run_gate2_and_gate3a(chains)
    print(
        f"[Gate 2 PASS] C-G iso={gate2_report['c_to_g_isomorphism_passed']}/{gate2_report['c_to_g_isomorphism_checks']} "
        f"A/B audit={gate2_report['a_b_matched_info_passed']}/{gate2_report['a_b_matched_info_checks']} "
        f"Arm G={gate2_report['arm_g_chains_passed']}/{gate2_report['arm_g_chains_total']} chains "
        f"({gate2_report['arm_g_hops_passed']}/{gate2_report['arm_g_hops_total']} hops = 100.0%)"
    )
    print(
        f"[Gate 3A PASS] worst_prompt={token_profile['worst_prompt_tokens']} "
        f"worst_output={token_profile['worst_output_tokens']} "
        f"n_predict={N_PREDICT} (headroom={token_profile['min_headroom_ratio']}x) "
        f"ctx={CONTEXT_SIZE}"
    )

    write_outputs(chains, repo_revs, gate2_report, token_profile, arm_g_rows)

    # Pin slice manifest via bin/check_clean_slice.py pin
    pin_cmd = [sys.executable, str(REPO_ROOT / "bin" / "check_clean_slice.py"), "pin", str(HERE / "prereg.json")]
    subprocess.run(pin_cmd, check=True)

    # Verify clean-slice check (--allow-uncommitted during build; committed check runs after git commit)
    chk_cmd = [
        sys.executable,
        str(REPO_ROOT / "bin" / "check_clean_slice.py"),
        "check",
        str(HERE / "prereg.json"),
        "--allow-uncommitted",
    ]
    subprocess.run(chk_cmd, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
