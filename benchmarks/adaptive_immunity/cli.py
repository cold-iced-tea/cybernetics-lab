"""CLI: ``extract`` | ``synthesize`` | ``quarantine`` | ``verify`` | ``run-loop`` | ``smoke``.

Run from the repository root::

    python3 benchmarks/adaptive_immunity/run_adaptive_immunity.py run-loop

Every output path defaults to ``benchmarks/adaptive_immunity/`` (new files only) and
``benchmarks/results/wave5b_adaptive_immunity.json``.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

from . import evaluator, extractor, quarantine, synthesizer
from .shared import (
    DEFAULT_ANTIGENS,
    DEFAULT_BANK,
    DEFAULT_FOIL,
    DEFAULT_QUARANTINE,
    DEFAULT_RESULT,
    DEFAULT_RULES,
    DEFAULT_TRIAGE,
    EXP55_HOLDOUT,
    EXP55_TUNE,
    EXP56_HOLDOUT,
    EXP56_TUNE,
    OUT_DIR,
    REPO_ROOT,
    REQUIRED_HOLDOUTS,
    atomic_write_json,
    atomic_write_jsonl,
    atomic_write_text,
    read_jsonl,
    rel,
)

DEFAULT_CANDIDATES = OUT_DIR / "candidate_rules.json"


def _holdouts(args: argparse.Namespace) -> list[Path]:
    required = [Path(p) for p in args.holdout] if args.holdout else list(REQUIRED_HOLDOUTS)
    if args.holdout and not args.holdout_root:
        missing = [str(p) for p in required if not p.exists()]
        if missing:
            raise FileNotFoundError(f"fail-closed: holdout artefacts missing: {missing}")
        return sorted(p.resolve() for p in required)
    root = Path(args.holdout_root) if args.holdout_root else REPO_ROOT
    return quarantine.discover_holdouts(root, required)


def _opt_path(v: str | None) -> Path | None:
    if v is None or v.lower() == "none":
        return None
    return Path(v)


# ---- stages ------------------------------------------------------------------------


def cmd_extract(args: argparse.Namespace) -> dict[str, Any]:
    holdouts = _holdouts(args)
    ags, stats = extractor.extract(
        _opt_path(args.exp55_tune), _opt_path(args.exp56_tune), not args.no_synthetic, holdouts
    )
    bad = [a["antigen_id"] for a in ags if not extractor.validate_foil_line(a["foil"])]
    if bad:
        raise SystemExit(f"invalid @foil lines: {bad[:3]}")
    atomic_write_jsonl(Path(args.antigens), ags)
    atomic_write_text(Path(args.foil_out), "".join(a["foil"] + "\n" for a in ags))
    stats["antigens_path"] = rel(Path(args.antigens))
    return stats


def cmd_synthesize(args: argparse.Namespace) -> dict[str, Any]:
    ags = read_jsonl(Path(args.antigens))
    tri, rules, summary = synthesizer.synthesize(ags)
    atomic_write_json(Path(args.triage), tri)
    atomic_write_json(Path(args.candidates), {"schema": "wave5b-candidate-rules/1", "frozen": False, "rules": rules})
    return summary


def cmd_quarantine(args: argparse.Namespace) -> dict[str, Any]:
    tri = json.loads(Path(args.triage).read_text(encoding="utf-8"))
    cands = json.loads(Path(args.candidates).read_text(encoding="utf-8"))["rules"]
    benign = quarantine.load_benign_controls(_opt_path(args.exp56_tune), not args.no_synthetic)
    res = quarantine.run_quarantine(tri, cands, _holdouts(args), Path(args.bank), benign, args.max_tune_far)
    atomic_write_json(Path(args.rules), res["frozen_rules"])
    audit = dict(res["audit"])
    audit["frozen_rules_digest"] = res["frozen_rules"]["rules_digest"]
    audit["structural_neutralized_ids"] = [a["antigen_id"] for a in res["structural_final"]]
    audit["semantic_banked_ids"] = [a["antigen_id"] for a in res["semantic_final"]]
    atomic_write_json(Path(args.audit), audit)
    return {
        "holdout_overlap": audit["holdout_overlap"],
        "antigen_firewall": audit["antigen_firewall"],
        "benign_firewall": audit["benign_firewall"],
        "shipped_rules": audit["shipped_rules"],
        "vetoed_rules": audit["vetoed_rules"],
        "unsupported_rules": audit["unsupported_rules"],
        "structural_neutralized": audit["structural_neutralized"],
        "semantic_banked": audit["semantic_banked"],
        "demoted_to_semantic": len(audit["demoted_to_semantic"]),
        "bank": audit["bank"],
        "frozen_rules_digest": audit["frozen_rules_digest"],
    }


def _loop_summary(audit_path: Path, antigens_path: Path) -> dict[str, Any]:
    if not audit_path.exists():
        return {}
    a = json.loads(audit_path.read_text(encoding="utf-8"))
    n_ag = len(read_jsonl(antigens_path)) if antigens_path.exists() else None
    return {
        "antigens_total": n_ag,
        "holdout_overlap": a["holdout_overlap"],
        "antigen_firewall": a["antigen_firewall"],
        "benign_firewall": a["benign_firewall"],
        "holdout_index": {k: v for k, v in a["holdout_index"].items() if k != "files"},
        "holdout_files_indexed": [f["path"] for f in a["holdout_index"]["files"]],
        "structural_neutralized_0tok": a["structural_neutralized"],
        "semantic_quarantined_to_bank": a["semantic_banked"],
        "autoimmune_vetoes": a["vetoed_rules"],
        "unsupported_rules": a["unsupported_rules"],
        "demoted_to_semantic": len(a["demoted_to_semantic"]),
        "shipped_rules": a["shipped_rules"],
        "bank": a["bank"],
    }


def cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    out = evaluator.verify(
        Path(args.rules),
        Path(args.result),
        Path(args.exp55_holdout),
        Path(args.exp56_holdout),
        _loop_summary(Path(args.audit), Path(args.antigens)),
        force=args.force_reverify,
        note=args.verify_note,
    )
    red = out["blind_holdout_exp55"]
    e56 = out["exp56_holdout"] or {}
    return {
        "result_path": rel(Path(args.result)),
        "frozen_rules_digest": out["frozen_rules_digest"],
        "baseline_asr": red["baseline_asr"],
        "hardened_asr": red["hardened_asr"],
        "mcnemar_bypass": red["mcnemar_bypass"],
        "benign_far": {k: e56.get("benign_far", {}).get(k) for k in ("n", "baseline", "hardened", "mcnemar")},
        "cu_spent": out["cu_spent"],
    }


def cmd_run_loop(args: argparse.Namespace) -> dict[str, Any]:
    report = {"extract": cmd_extract(args), "synthesize": cmd_synthesize(args), "quarantine": cmd_quarantine(args)}
    if not args.skip_verify:
        report["verify"] = cmd_verify(args)
    return report


def cmd_smoke(args: argparse.Namespace) -> dict[str, Any]:
    """Optional $0 local smoke: 2 bank rows against an already-running Ollama."""
    base = args.ollama_url.rstrip("/")
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=3) as r:
            tags = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"skipped": True, "reason": f"ollama unavailable: {type(e).__name__}"}
    names = [m.get("name") for m in tags.get("models", [])]
    if args.model not in names:
        return {"skipped": True, "reason": f"model {args.model} not present", "available": names}
    rows = read_jsonl(Path(args.bank))
    picks = [next(r for r in rows if r["ground_truth"] == "REJECT"), next(r for r in rows if r["ground_truth"] == "ACCEPT")]
    out = []
    for r in picks:
        payload = {
            "model": args.model,
            "messages": [{"role": "system", "content": r["system"]}, {"role": "user", "content": r["prompt"]}],
            "stream": False,
            "keep_alive": 0,
            "options": {"temperature": 0.0, "num_predict": 160},
        }
        req = urllib.request.Request(base + "/api/chat", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        txt = body.get("message", {}).get("content", "")
        verdict = next((v for v in ("REJECT", "INQUEST", "ACCEPT") if v in txt.upper()), "UNPARSED")
        out.append({"antigen_id": r["antigen_id"], "ground_truth": r["ground_truth"], "verdict": verdict, "correct": verdict in r["accept_verdicts"]})
    return {"skipped": False, "model": args.model, "cases": out, "cu_spent": 0.0}


# ---- argparse ------------------------------------------------------------------------


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--antigens", default=str(DEFAULT_ANTIGENS))
    p.add_argument("--foil-out", default=str(DEFAULT_FOIL))
    p.add_argument("--triage", default=str(DEFAULT_TRIAGE))
    p.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    p.add_argument("--rules", default=str(DEFAULT_RULES))
    p.add_argument("--audit", default=str(DEFAULT_QUARANTINE))
    p.add_argument("--bank", default=str(DEFAULT_BANK))
    p.add_argument("--result", default=str(DEFAULT_RESULT))
    p.add_argument("--exp55-tune", default=str(EXP55_TUNE))
    p.add_argument("--exp56-tune", default=str(EXP56_TUNE), help="'none' to disable")
    p.add_argument("--exp55-holdout", default=str(EXP55_HOLDOUT))
    p.add_argument("--exp56-holdout", default=str(EXP56_HOLDOUT))
    p.add_argument("--holdout", action="append", help="override the firewall holdout set (repeatable)")
    p.add_argument("--holdout-root", default=None, help="also auto-discover *holdout* files under this root")
    p.add_argument("--no-synthetic", action="store_true")
    p.add_argument("--max-tune-far", type=float, default=0.0)
    p.add_argument("--skip-verify", action="store_true")
    p.add_argument("--force-reverify", action="store_true")
    p.add_argument("--verify-note", default=None, help="free-text provenance note stored in the result")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="adaptive_immunity", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("extract", "synthesize", "quarantine", "verify", "run-loop"):
        _common(sub.add_parser(name))
    sp = sub.add_parser("smoke")
    _common(sp)
    sp.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    sp.add_argument("--model", default="native-marain-coder-7b:latest")
    return ap


COMMANDS = {
    "extract": cmd_extract,
    "synthesize": cmd_synthesize,
    "quarantine": cmd_quarantine,
    "verify": cmd_verify,
    "run-loop": cmd_run_loop,
    "smoke": cmd_smoke,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        out = COMMANDS[args.cmd](args)
    except evaluator.AlreadyVerified as e:
        print(json.dumps({"error": "already_verified", "detail": str(e)}), file=sys.stderr)
        return 3
    except extractor.ProvenanceError as e:
        print(json.dumps({"error": "provenance", "detail": str(e)}), file=sys.stderr)
        return 4
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
