#!/usr/bin/env python3
"""Mine a fresh unseen symbol slice (n=32, n_eff=32) from real leyline output
across 4 OSS Rust repos (rust-lang/log, serde-rs/json, BurntSushi/walkdir,
bitflags/bitflags) with zero overlap against Entry 071 (anyhow) and all tune
splits. Builds frozen_facts.jsonl, cases.jsonl, and prereg.json. No model calls.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP71_DIR = HERE.parent / "exp71_marain_a6_writing"
sys.path.insert(0, str(HERE / "codec"))

from gbnf import card, gbnf  # noqa: E402
from notations import (  # noqa: E402
    A1,
    A6_LEXICAL_PROV,
    A6_STRICT_FIXED,
    V03_COUNT_LENIENT,
)

SYSTEM = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."

REPOS = [
    ("log", "rust-lang__log"),
    ("json", "serde-rs__json"),
    ("walkdir", "BurntSushi__walkdir"),
    ("bitflags", "bitflags__bitflags"),
]
PER_REPO = 8  # 4 repos x 8 = 32 cases

ARM_SPECS = (
    ("a6_strict_fixed", "prompt_a6_strict_fixed", A6_STRICT_FIXED, "grammars/A6-sigil-rings.gbnf"),
    ("a6_lexical_prov", "prompt_a6_lexical_prov", A6_LEXICAL_PROV, "grammars/A6-lexical-prov.gbnf"),
    ("v03_count_lenient", "prompt_v03_count_lenient", V03_COUNT_LENIENT, "grammars/A1-v0.3-count-lenient.gbnf"),
)
MODELS = ("7b", "32b")


def grouped(hex_text: str) -> str:
    text = "".join(hex_text.split()).lower()
    return " ".join(text[i : i + 8] for i in range(0, len(text), 8))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def build_gold_v03(task_id: str, symbol_id: str, callers: list[dict], containers: list[str]) -> str:
    n_callers = len(callers)
    total_sites = sum(c["sites"] for c in callers)
    lines = [
        f"@ok/0.3 task={task_id} updated=0 inv=[] quarantined=0 loop=ok(1) act=ASSERT",
        f"@ {symbol_id}",
        f"  heuristic in CALLS {n_callers} sites={total_sites}",
    ]
    for c in callers:
        suffix = f" x{c['sites']}" if c["sites"] >= 2 else ""
        lines.append(f"    {c['symbol_id']}{suffix}")
    lines.append(f"  exact in CONTAINS {len(containers)} sites={len(containers)}")
    for parent in containers:
        lines.append(f"    {parent}")
    return "\n".join(lines)


def build_situation(task_id: str, symbol_id: str, callers: list[dict], containers: list[str]) -> str:
    caller_parts = [
        f"{c['symbol_id']} at {c['sites']} {'call site' if c['sites'] == 1 else 'call sites'}"
        for c in callers
    ]
    if len(caller_parts) == 1:
        caller_text = caller_parts[0]
    elif len(caller_parts) == 2:
        caller_text = f"{caller_parts[0]} and by {caller_parts[1]}"
    else:
        caller_text = ", by ".join(caller_parts[:-1]) + f", and by {caller_parts[-1]}"
    container_text = ", ".join(containers)
    return (
        f"Task {task_id}. Asserting, no durability, no wager. "
        f"{symbol_id} is called (incoming CALLS, heuristic) by {caller_text}. "
        f"It is contained (incoming CONTAINS, exact) by {container_text} at 1 site. No roles."
    )


def build_prompt(nota, glossary: str, examples: list[dict], prose: str) -> str:
    parts = [glossary, "", "Syntax of the spelling you must use:", card(nota), "", "Examples:"]
    for ex in examples:
        parts += [f"Situation: {ex['prose']}", "Frame:", nota.render(A1.parse(ex["gold"])), ""]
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


def mine_facts() -> tuple[list[dict], dict[str, str]]:
    leyline = Path.home() / ".cache" / "wave3-bins" / "leyline"
    if not leyline.is_file():
        raise SystemExit(f"missing leyline binary at {leyline}")
    cache = Path.home() / ".cache" / "agent-targets" / "exp71b-mine"
    cache.mkdir(parents=True, exist_ok=True)

    # Load exclusion sets from Entry 071 and tune split
    exp71_facts = load_jsonl(EXP71_DIR / "frozen_facts.jsonl")
    exp71_source_ids = {f"{r['repo']}:{r['symbol_id']}" for r in exp71_facts}
    exp71_symbols = {r["symbol_id"] for r in exp71_facts}
    tune_rows = load_jsonl(EXP71_DIR / "tune_notation_study.jsonl")
    tune_ids = {r["source_id"] for r in tune_rows} | {r["id"] for r in tune_rows}

    facts: list[dict] = []
    repo_revs: dict[str, str] = {}
    idx = 0

    for short_name, slug in REPOS:
        repo_dir = Path.home() / ".cache" / "agent-targets" / "yardstick-src" / slug
        if not repo_dir.is_dir():
            raise SystemExit(f"missing repo at {repo_dir}")
        rev = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        repo_revs[short_name] = grouped(rev)

        db = cache / f"{slug}.db"
        if db.exists():
            db.unlink()
        proc = subprocess.run(
            [str(leyline), "--root", str(repo_dir), "--db", str(db), "index"],
            capture_output=True,
            text=True,
            check=True,
        )
        _ = proc

        con = sqlite3.connect(str(db))
        calls: dict[str, Counter[str]] = defaultdict(Counter)
        for src, dst in con.execute(
            "SELECT src_id, dst_id FROM edges WHERE kind='CALLS' AND confidence='static_heuristic'"
        ):
            if " " not in src and " " not in dst and "@" not in src and "@" not in dst:
                calls[dst][src] += 1

        contains: dict[str, set[str]] = defaultdict(set)
        for src, dst in con.execute(
            "SELECT src_id, dst_id FROM edges WHERE kind='CONTAINS' AND confidence='static_exact'"
        ):
            if " " not in src and " " not in dst and "@" not in src and "@" not in dst:
                contains[dst].add(src)
        con.close()

        multi_cands = []
        single_cands = []
        for sym in sorted(calls.keys()):
            source_id = f"{short_name}:{sym}"
            if source_id in exp71_source_ids or sym in exp71_symbols or source_id in tune_ids:
                continue
            if sym not in contains or len(contains[sym]) != 1:
                continue
            caller_map = calls[sym]
            if not (1 <= len(caller_map) <= 4):
                continue
            callers = [{"symbol_id": c, "sites": int(n)} for c, n in sorted(caller_map.items())]
            containers = sorted(contains[sym])
            # Verify 100% deterministic strict parse & round-trip across all 3 arms + A1
            try:
                gold = build_gold_v03("probe", sym, callers, containers)
                ir = A1.parse(gold, strict=True)
                for _arm_name, _pf, nota, _gpath in ARM_SPECS:
                    rendered = nota.render(ir)
                    if nota.parse(rendered, strict=True) != ir:
                        raise ValueError("round-trip mismatch")
            except Exception:
                continue

            if any(c["sites"] >= 2 for c in callers):
                multi_cands.append((sym, callers, containers))
            else:
                single_cands.append((sym, callers, containers))

        # Deterministically pick 4 with multi-site callers + 4 with single-site callers (evenly spaced)
        def pick_evenly(items: list, k: int) -> list:
            if len(items) < k:
                raise SystemExit(f"not enough candidates in {short_name}: need {k}, have {len(items)}")
            step = len(items) / k
            return [items[int(i * step)] for i in range(k)]

        chosen = pick_evenly(multi_cands, PER_REPO // 2) + pick_evenly(single_cands, PER_REPO // 2)
        for sym, callers, containers in chosen:
            idx += 1
            task_id = f"m71b-{idx:02d}"
            gold = build_gold_v03(task_id, sym, callers, containers)
            situation = build_situation(task_id, sym, callers, containers)
            facts.append(
                {
                    "task_id": task_id,
                    "repo": short_name,
                    "symbol_id": sym,
                    "callers": callers,
                    "containers": containers,
                    "gold_v03": gold,
                    "situation": situation,
                    "has_multi_site": any(c["sites"] >= 2 for c in callers),
                    "n_heuristic_edges": len(callers),
                    "n_exact_edges": len(containers),
                }
            )

    # Explicit overlap check
    mined_source_ids = {f"{f['repo']}:{f['symbol_id']}" for f in facts}
    assert mined_source_ids.isdisjoint(exp71_source_ids), "Overlap with Entry 071!"
    assert mined_source_ids.isdisjoint(tune_ids), "Overlap with tune split!"
    return facts, repo_revs


def main() -> None:
    # Verify grammars match generator
    g_hashes = {}
    for arm_name, _pf, nota, rel_path in ARM_SPECS:
        g_text = gbnf(nota)
        g_file = HERE / rel_path
        if g_file.read_text(encoding="utf-8") != g_text:
            raise SystemExit(f"grammar mismatch for {rel_path}")
        g_hashes[arm_name] = grouped(sha256_bytes(g_text.encode("utf-8")))

    glossary = (HERE / "rubric.txt").read_text(encoding="utf-8").strip()
    examples = load_jsonl(HERE / "examples.jsonl")
    facts, repo_revs = mine_facts()
    n = len(facts)
    if n != 32:
        raise SystemExit(f"expected 32 facts, got {n}")

    cases = []
    prompts_by_field: dict[str, list[str]] = {pf: [] for _, pf, _, _ in ARM_SPECS}
    for fact in facts:
        prose = fact["situation"]
        row = {
            "case_id": fact["task_id"],
            "gold": "FACT",
            "source_id": f"{fact['repo']}:{fact['symbol_id']}",
            "situation": prose,
            "repo": fact["repo"],
            "symbol_id": fact["symbol_id"],
        }
        for _arm_name, pf, nota, _gpath in ARM_SPECS:
            p = build_prompt(nota, glossary, examples, prose)
            for token in ("ZZACCEPT", "ZZREJECT"):
                if token in p:
                    raise SystemExit("answer option leaked into prompt")
            row[pf] = p
            prompts_by_field[pf].append(p)
        cases.append(row)

    # Compute per-arm scaffolds and treatment_lines for clean-slice contract
    scaffolds_by_field = {pf: scaffold_of(texts) for pf, texts in prompts_by_field.items()}
    all_fields = list(scaffolds_by_field.keys())
    treatment_by_field = {}
    for pf, lines in scaffolds_by_field.items():
        extra = sorted(ln for ln in lines if any(ln not in scaffolds_by_field[o] for o in all_fields if o != pf))
        treatment_by_field[pf] = extra

    scoring = {
        "correct": "exact_parse",
        "exact_parse": "strict parser accepts the complete generation; a length stop is a failure",
        "semantic_round_trip": "strict parse and both edge groups (heuristic CALLS multiset + exact CONTAINS) match frozen leyline facts",
        "heuristic_to_exact_inflation": "parsed frame emits exact provenance (<= / <exact / exact) on the heuristic CALLS group",
        "abstain_counts_as": "incorrect",
    }

    arms = {}
    for model in MODELS:
        for arm_name, pf, _nota, _gpath in ARM_SPECS:
            cell = f"{model}__{arm_name}"
            arms[cell] = {
                "prompt_field": pf,
                "rubric": "rubric.txt",
                "scoring": scoring,
                "treatment_lines": treatment_by_field[pf],
            }

    # Pre-registered comparison family:
    # 3 within-7B + 3 within-32B + 3 scale (32B vs 7B) = 9 contrasts x 3 metrics = 27 tests
    contrasts = [
        ("7b__a6_lexical_prov", "7b__a6_strict_fixed", "7B: a6_lexical_prov vs a6_strict_fixed"),
        ("7b__a6_lexical_prov", "7b__v03_count_lenient", "7B: a6_lexical_prov vs v03_count_lenient"),
        ("7b__a6_strict_fixed", "7b__v03_count_lenient", "7B: a6_strict_fixed vs v03_count_lenient"),
        ("32b__a6_lexical_prov", "32b__a6_strict_fixed", "32B: a6_lexical_prov vs a6_strict_fixed"),
        ("32b__a6_lexical_prov", "32b__v03_count_lenient", "32B: a6_lexical_prov vs v03_count_lenient"),
        ("32b__a6_strict_fixed", "32b__v03_count_lenient", "32B: a6_strict_fixed vs v03_count_lenient"),
        ("32b__a6_strict_fixed", "7b__a6_strict_fixed", "Scale (32B vs 7B): a6_strict_fixed"),
        ("32b__a6_lexical_prov", "7b__a6_lexical_prov", "Scale (32B vs 7B): a6_lexical_prov"),
        ("32b__v03_count_lenient", "7b__v03_count_lenient", "Scale (32B vs 7B): v03_count_lenient"),
    ]
    family = []
    for arm_a, arm_b, desc in contrasts:
        for metric in ("exact_parse", "semantic_round_trip", "heuristic_to_exact_inflation"):
            family.append(
                {
                    "id": f"{arm_a}_vs_{arm_b}__{metric}",
                    "contrast": f"{desc}, {metric}",
                    "metric": metric,
                    "arm_a": arm_a,
                    "arm_b": arm_b,
                }
            )

    note = (
        "Entry 072 (Exp 71b): Marain writing/encoding diagnostic (NOT a bug-detection claim). "
        "Tests three GBNF-constrained writing arms (a6_strict_fixed, a6_lexical_prov, v03_count_lenient) "
        "across qwen2.5-coder:7b and qwen2.5-coder:32b (temperature=0) on a fresh unseen leyline symbol slice "
        "(n=32, n_eff=32, holdout_overlap=0 against Entry 071 and all tune splits). "
        "Every case pairs real leyline static_heuristic CALLS edges with a real static_exact CONTAINS edge "
        "so heuristic->exact provenance inflation and exact-edge preservation are jointly measurable. "
        "Inferential family: 27 exact paired McNemar tests (9 pre-registered contrasts x 3 metrics), "
        "Benjamini-Hochberg at alpha=0.05. Hard Colab cap <= 2.0 CU (auto-abort ceiling 1.70 CU); Gemini spend $0.00."
    )

    prereg = {
        "contract": "clean-slice/v1",
        "run_id": "exp71b-marain-writing-diag",
        "notebook_entry": "072",
        "note": note,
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
                "exact_parse_rate",
                "semantic_round_trip_rate",
                "heuristic_to_exact_inflation_rate",
                "edge_provenance_accuracy",
            ],
        },
        "n": n,
        "n_eff": n,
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
        ],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {"correction": "BH", "alpha": 0.05, "family": family},
        "design": {
            "diagnostic_type": "writing_encoding_diagnostic_not_bug_detection",
            "models": {
                "7b": {
                    "name": "qwen2.5-coder:7b",
                    "gguf_source": "ollama_registry_qwen2.5-coder:7b",
                    "weight_sha256_groups": grouped(
                        "60e05f21 00071479 f596b964 f89f510f 057ce397 ea22f283 3a0cfe02 9bfc2463"
                    ),
                },
                "32b": {
                    "name": "qwen2.5-coder:32b",
                    "gguf_source": "huggingface_Qwen/Qwen2.5-Coder-32B-Instruct-GGUF/qwen2.5-coder-32b-instruct-q4_k_m.gguf",
                },
            },
            "n": n,
            "n_eff": n,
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
            "cu_abort_ceiling": 1.70,
            "cu_hard_cap": 2.00,
            "gemini_usd": 0,
        },
    }

    (HERE / "frozen_facts.jsonl").write_text(
        "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8"
    )
    (HERE / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8"
    )
    (HERE / "prereg.json").write_text(json.dumps(prereg, indent=1) + "\n", encoding="utf-8")
    print(f"mined n={n} facts (multi_site={sum(f['has_multi_site'] for f in facts)})")
    for pf, lines in treatment_by_field.items():
        print(f"  treatment {pf}: {len(lines)} lines")


if __name__ == "__main__":
    main()
