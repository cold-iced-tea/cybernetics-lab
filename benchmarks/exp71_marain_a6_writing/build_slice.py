#!/usr/bin/env python3
"""Build cases.jsonl and prereg.json from the frozen facts. No model calls."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "codec"))
from a6 import A6  # noqa: E402
from candidates import A1  # noqa: E402
from gbnf import card, gbnf  # noqa: E402

from power import power_contrast1, smallest_n  # noqa: E402

SYSTEM = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."
ARMS = (
    ("a6_constrained", "prompt_a6", A6),
    ("a6_free", "prompt_a6", A6),
    ("v03_constrained", "prompt_v03", A1),
    ("v03_free", "prompt_v03", A1),
)


def grouped(hex_text: str) -> str:
    text = "".join(hex_text.split()).lower()
    return " ".join(text[i : i + 8] for i in range(0, len(text), 8))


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


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    a6_file = (HERE / "grammars" / "A6-sigil-rings.gbnf").read_text(encoding="utf-8")
    a1_file = (HERE / "grammars" / "A1-v0.3.gbnf").read_text(encoding="utf-8")
    if gbnf(A6) != a6_file or gbnf(A1) != a1_file:
        raise SystemExit("copied grammar bytes differ from gbnf()")
    glossary = (HERE / "rubric.txt").read_text(encoding="utf-8")
    examples = load_jsonl(HERE / "examples.jsonl")
    facts = load_jsonl(HERE / "frozen_facts.jsonl")
    if len(facts) != 19:
        raise SystemExit(f"expected 19 facts, found {len(facts)}")
    n_star, power = smallest_n()
    if n_star != 19:
        raise SystemExit(f"power curve moved: smallest n is {n_star}")
    power = power_contrast1(19)
    cases = []
    prompts = {name: [] for name, _, _ in ARMS}
    for fact in facts:
        prose = fact["situation"]
        row = {
            "case_id": fact["task_id"],
            "gold": "FACT",
            "source_id": fact["repo"] + ":" + fact["symbol_id"],
            "situation": prose,
            "repo": fact["repo"],
            "symbol_id": fact["symbol_id"],
            "prompt_a6": build_prompt(A6, glossary, examples, prose),
            "prompt_v03": build_prompt(A1, glossary, examples, prose),
        }
        for token in ("ZZACCEPT", "ZZREJECT"):
            if token in row["prompt_a6"] or token in row["prompt_v03"]:
                raise SystemExit("answer option leaked into a prompt")
        cases.append(row)
        for name, field, _nota in ARMS:
            prompts[name].append(row[field])
    scaffolds = {name: scaffold_of(texts) for name, texts in prompts.items()}
    treatment = {}
    for name, lines in scaffolds.items():
        extra = sorted(ln for ln in lines if any(ln not in scaffolds[other] for other in scaffolds if other != name))
        treatment[name] = extra
    scoring = {
        "correct": "exact_parse",
        "exact_parse": "strict parser accepts the complete generation; a length stop is a failure",
        "semantic_round_trip": "strict parse and the caller multiset match the frozen leyline facts",
        "abstain_counts_as": "incorrect",
    }
    arms = {}
    for name, field, _nota in ARMS:
        arms[name] = {
            "prompt_field": field,
            "rubric": "rubric.txt",
            "scoring": scoring,
            "treatment_lines": treatment[name],
        }
    note = (
        "Entry 071. Contract primary name is exact_accuracy. The inferential family is the six "
        "exact paired McNemar tests below, Benjamini-Hochberg at alpha 0.05. A finding is a family "
        "test with q < 0.05. No direction is required. A point-estimate pass is arm A higher than "
        "arm B on that metric while q is not below 0.05. Ties are not point-estimate passes. "
        "The historical 10/20 and 13/20 valid-under-grammar counts are planning context and are not "
        "a seventh test. This checkout had no notebook entry for them. Do not compare these rates "
        "to the Exp 62 checker rows. n is frozen at 19 before any study call. "
        f"Contrast 1 power under the recorded A6 strict joint (grammar-only probability 0.40, "
        f"free-only probability 0) is {power:.4f}. Planned Colab ceiling is 20 CU, hard stop 25 CU, "
        "expected about 3 CU at the Entry 061 L4 rate of 2.73 CU per hour. Gemini spend is 0."
    )
    family = [
        {
            "id": "a6_constrained_vs_a6_free_exact_parse",
            "contrast": "A6 constrained versus A6 unconstrained, exact-parse",
            "metric": "exact_parse",
            "arm_a": "a6_constrained",
            "arm_b": "a6_free",
        },
        {
            "id": "a6_constrained_vs_a6_free_semantic_round_trip",
            "contrast": "A6 constrained versus A6 unconstrained, semantic round-trip",
            "metric": "semantic_round_trip",
            "arm_a": "a6_constrained",
            "arm_b": "a6_free",
        },
        {
            "id": "a6_constrained_vs_v03_constrained_exact_parse",
            "contrast": "A6 constrained versus v0.3 constrained, exact-parse",
            "metric": "exact_parse",
            "arm_a": "a6_constrained",
            "arm_b": "v03_constrained",
        },
        {
            "id": "a6_constrained_vs_v03_constrained_semantic_round_trip",
            "contrast": "A6 constrained versus v0.3 constrained, semantic round-trip",
            "metric": "semantic_round_trip",
            "arm_a": "a6_constrained",
            "arm_b": "v03_constrained",
        },
        {
            "id": "v03_constrained_vs_v03_free_exact_parse",
            "contrast": "v0.3 constrained versus v0.3 unconstrained, exact-parse",
            "metric": "exact_parse",
            "arm_a": "v03_constrained",
            "arm_b": "v03_free",
        },
        {
            "id": "v03_constrained_vs_v03_free_semantic_round_trip",
            "contrast": "v0.3 constrained versus v0.3 unconstrained, semantic round-trip",
            "metric": "semantic_round_trip",
            "arm_a": "v03_constrained",
            "arm_b": "v03_free",
        },
    ]
    prereg = {
        "contract": "clean-slice/v1",
        "run_id": "marain-a6-writing",
        "notebook_entry": "071",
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
            "secondary": ["exact_parse_rate", "semantic_round_trip_rate"],
        },
        "n": 19,
        "n_eff": 19,
        "holdout_overlap": 0,
        "tune_sources": [
            {
                "path": "tune_notation_study.jsonl",
                "id_field": "id",
                "source_id_field": "source_id",
                "prompt_field": "prompt",
            }
        ],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {"correction": "BH", "alpha": 0.05, "family": family},
        "design": {
            "model": "qwen2.5-coder:7b",
            "weight_sha256_groups": grouped(
                "60e05f21 00071479 f596b964 f89f510f 057ce397 ea22f283 3a0cfe02 9bfc2463"
            ),
            "n": 19,
            "power_contrast1": round(power, 4),
            "power_model": "binomial tail P(K>=6) at p=0.40, free-only probability 0",
            "planning_baseline_recorded": {"a6_valid_under_grammar": "10/20", "v03_valid_under_grammar": "13/20"},
            "planning_baseline_strict_a6_grammar_vs_free": {"grammar_only": 8, "free_only": 0, "both": 7, "neither": 5},
            "notebook_entry_for_baseline": None,
            "marain_study_commit_groups": grouped("62e5edaf 472ed947 bf3dcfd0 bddb952b 24a1549c"),
            "marain_tree_commit_groups": grouped("513896eb 1599f2a7 0e905c30 d1f0d810 1b2ba6bc"),
            "a6_gbnf_sha256_groups": grouped(
                "8eebed70 2914c547 89cc8868 a632aed6 c203e885 1f2f3a96 8f690770 1ea27da1"
            ),
            "v03_gbnf_sha256_groups": grouped(
                "bf9f2d03 d874053c e508ece2 8de5e485 04253aa0 a6231866 491fef7f 24a5302b"
            ),
            "leyline_commit_groups": grouped("25a087d3 cd52534f 7ffc190f f78bf087 0ddcdc30"),
            "leyline_build": "cargo build --release --locked --offline -j 4 -p leyline-cli",
            "source_repos": {
                "anyhow": grouped("d31ea481 46d74735 9f550c4d f79914b9 c75aeefe"),
                "log": grouped("38d4dd42 bac93ebc a745e1d5 e9352052 75ae8861"),
                "json": grouped("fb0e0849 a5f39efd f2847519 d762fd13 0ec9f290"),
            },
            "caller_confidence": "static_heuristic",
            "notation_provenance": "heuristic",
            "llama_cpp_tag": "b13304",
            "llama_cpp_commit_groups": grouped("2dbf557c 41a1969a 54e1118c 9db61c16 17ad84b1"),
            "llama_cpp_cuda_12_8_sha256_groups": grouped(
                "4608f69e 25a100ab f69f96a4 4d44cbf5 adb0fc35 ff8af260 8d1a48ca 75211772"
            ),
            "llama_cpp_cpu_sha256_groups": grouped(
                "d7de277f 65d7238f d8751d9e 784e20a8 7e6db1b2 c89204f0 d042378a d310c805"
            ),
            "backend_fallback": "cuda-12.8, else the cpu build of the same release, before any study item",
            "completion": {
                "route": "/completion",
                "n_predict": 700,
                "temperature": 0,
                "stop": ["<|im_end|>"],
                "cache_prompt": True,
                "length_stop": "stop_type == limit",
            },
            "planned_cu_ceiling": 20,
            "cu_cap": 25,
            "gemini_usd": 0,
        },
    }
    (HERE / "cases.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in cases), encoding="utf-8"
    )
    (HERE / "prereg.json").write_text(json.dumps(prereg, indent=1) + "\n", encoding="utf-8")
    print(f"cases={len(cases)} power={power:.4f}")
    for name, lines in treatment.items():
        print(f"treatment {name} {len(lines)}")


if __name__ == "__main__":
    main()
