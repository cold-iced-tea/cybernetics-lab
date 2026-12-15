#!/usr/bin/env python3
"""Ingest and seal Diogenes's independently authored Phase 1 cases.

Verifies exact SHA-256 digests for cases_design_80.jsonl and
cases_blind_20.jsonl, optionally applies transparent field-name normalization
without ever altering any gold answer or expected semantic state, validates
both splits against the full Phase 1 semantic contract, enforces
holdout_overlap == 0 (by case_id, normalized situation template, minimal-pair
links, and against prior lab slices), seals SHA-256 digests into
blind_ledger.json and prereg.json, pins slice_manifest.json, and verifies
bin/check_clean_slice.py exits 0.

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Mapping, Sequence

from benchmarks.marain_v2_hundred_sentences.blind_governance import (
    seal_splits,
    sha256_file,
)
from benchmarks.marain_v2_hundred_sentences.validator import (
    load_jsonl,
    validate_suite,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEAN_SLICE_SCRIPT = REPO_ROOT / "bin" / "check_clean_slice.py"

_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")

# Transparent top-level field-name aliases (never mutates gold values)
TOP_LEVEL_ALIASES: dict[str, str] = {
    "id": "case_id",
    "natural_language": "situation",
    "text": "situation",
    "gold_interpretation": "intended_interpretation",
    "gold_inquiries": "inquiries",
    "forbidden_inferences": "prohibited_inferences",
}


class IngestError(RuntimeError):
    """Raised when Diogenes ingest fails integrity, validation, or overlap checks."""


def normalize_template_id(text: str) -> str:
    norm = _WS_RE.sub(" ", _DIGITS_RE.sub("<N>", text)).strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def normalize_case_transparently(
    raw_case: Mapping[str, Any],
    *,
    expected_split: str,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Normalize field-name aliases transparently without altering any gold answers."""
    case = copy.deepcopy(dict(raw_case))
    log: list[dict[str, str]] = []

    for src_key, dst_key in TOP_LEVEL_ALIASES.items():
        if src_key in case and dst_key not in case:
            case[dst_key] = case.pop(src_key)
            log.append(
                {
                    "source_field": src_key,
                    "target_field": dst_key,
                    "rule": "top_level_alias_rename",
                }
            )

    if "split" not in case:
        case["split"] = expected_split
        log.append(
            {
                "source_field": "<absent>",
                "target_field": "split",
                "rule": f"assigned_split:{expected_split}",
            }
        )

    if log:
        existing_log = list(case.get("normalization_log", []))
        case["normalization_log"] = existing_log + log

    return case, log


def _gold_fingerprint(case: Mapping[str, Any]) -> str:
    """Cryptographic fingerprint of all gold semantic content to prove zero mutation."""
    gold_payload = {
        "intended_interpretation": case.get("intended_interpretation")
        or case.get("gold_interpretation"),
        "inquiries": case.get("inquiries") or case.get("gold_inquiries"),
        "invalidation_updates": case.get("invalidation_updates", []),
        "prohibited_inferences": case.get("prohibited_inferences")
        or case.get("forbidden_inferences", []),
    }
    raw = json.dumps(gold_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def check_split_and_prior_overlap(
    design_cases: Sequence[Mapping[str, Any]],
    blind_cases: Sequence[Mapping[str, Any]],
    prior_slice_paths: Sequence[Path] = (),
) -> dict[str, Any]:
    """Check holdout_overlap == 0 between design_80, blind_20, and prior lab slices."""
    design_ids = {str(c["case_id"]) for c in design_cases}
    blind_ids = {str(c["case_id"]) for c in blind_cases}
    shared_ids = sorted(design_ids & blind_ids)

    design_tpls = {normalize_template_id(str(c["situation"])) for c in design_cases}
    blind_tpls = {normalize_template_id(str(c["situation"])) for c in blind_cases}
    shared_tpls = sorted(design_tpls & blind_tpls)

    cross_split_pairs: list[tuple[str, str]] = []
    for c in design_cases:
        mp = c.get("minimal_pair")
        if isinstance(mp, Mapping) and str(mp.get("pair_case_id")) in blind_ids:
            cross_split_pairs.append((str(c["case_id"]), str(mp["pair_case_id"])))
    for c in blind_cases:
        mp = c.get("minimal_pair")
        if isinstance(mp, Mapping) and str(mp.get("pair_case_id")) in design_ids:
            cross_split_pairs.append((str(c["case_id"]), str(mp["pair_case_id"])))

    prior_overlaps: list[dict[str, Any]] = []
    all_ids = design_ids | blind_ids
    all_tpls = design_tpls | blind_tpls

    for ppath in prior_slice_paths:
        if not ppath.is_file():
            raise IngestError(f"prior slice file not found: {ppath}")
        text = ppath.read_text(encoding="utf-8")
        if ppath.suffix == ".jsonl":
            rows = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        else:
            obj = json.loads(text)
            rows = obj.get("cases", obj) if isinstance(obj, dict) else obj
        p_ids: set[str] = set()
        p_tpls: set[str] = set()
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            for id_k in ("case_id", "id"):
                if id_k in r:
                    p_ids.add(str(r[id_k]))
            for txt_k in ("situation", "prompt", "arm_a_prompt", "text"):
                if txt_k in r and isinstance(r[txt_k], str):
                    p_tpls.add(normalize_template_id(r[txt_k]))
        ov_ids = sorted(all_ids & p_ids)
        ov_tpls = sorted(all_tpls & p_tpls)
        if ov_ids or ov_tpls:
            prior_overlaps.append(
                {
                    "path": str(ppath),
                    "shared_ids": ov_ids,
                    "shared_templates": ov_tpls,
                }
            )

    total = len(shared_ids) + len(shared_tpls) + len(cross_split_pairs) + sum(
        len(p["shared_ids"]) + len(p["shared_templates"]) for p in prior_overlaps
    )
    return {
        "holdout_overlap": total,
        "design_vs_blind_shared_ids": shared_ids,
        "design_vs_blind_shared_templates": shared_tpls,
        "cross_split_minimal_pairs": cross_split_pairs,
        "prior_slice_overlaps": prior_overlaps,
    }


def _primary_label_for_case(case: Mapping[str, Any]) -> str:
    """Derive a deterministic clean-slice primary label from the first inquiry."""
    inquiries = case.get("inquiries", [])
    if not inquiries:
        return "UNKNOWN"
    first = inquiries[0]
    kind = str(first.get("gold_outcome_kind", "UNKNOWN"))
    if kind != "ASSERTION":
        return kind
    val = first.get("gold_value")
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, str):
        return val
    return "ASSERTION"


def _build_clean_slice_projection(
    cases: Sequence[Mapping[str, Any]],
    rubric_text: str,
) -> list[dict[str, Any]]:
    """Build clean-slice-v1 wide projection with quarantined <SITUATION> payload."""
    rows: list[dict[str, Any]] = []
    rubric_clean = rubric_text.strip()
    for c in cases:
        cid = str(c["case_id"])
        situation = str(c["situation"]).strip()
        inq_lines = [
            f"- [{inq['inquiry_id']}] {inq['question']}"
            for inq in c.get("inquiries", [])
        ]
        payload = f"<SITUATION>\n{situation}\n\nINQUIRIES:\n" + "\n".join(inq_lines) + "\n</SITUATION>"
        arm_a = f"{rubric_clean}\nREPRESENTATION: BASELINE_PROSE\n{payload}"
        arm_b = f"{rubric_clean}\nREPRESENTATION: MARAIN_V2_IR\n{payload}"
        rows.append(
            {
                "case_id": cid,
                "primary_label": _primary_label_for_case(c),
                "arm_baseline_prompt": arm_a,
                "arm_marain_v2_prompt": arm_b,
            }
        )
    return rows


def ingest_diogenes(
    *,
    design_src: Path,
    design_sha256: str,
    blind_src: Path,
    blind_sha256: str,
    output_dir: Path,
    prior_slices: Sequence[Path] = (),
    expected_design_count: int | None = 80,
    expected_blind_count: int | None = 20,
    allow_uncommitted: bool = True,
    run_clean_slice_check: bool = True,
) -> dict[str, Any]:
    """Full verified ingest pipeline for Diogenes's design_80 + blind_20 files."""
    if not design_src.is_file():
        raise IngestError(f"design source file not found: {design_src}")
    if not blind_src.is_file():
        raise IngestError(f"blind source file not found: {blind_src}")

    # 1. Cryptographic SHA-256 verification before reading content
    actual_design_sha = sha256_file(design_src)
    if actual_design_sha != design_sha256.strip().lower():
        raise IngestError(
            f"design_80 SHA-256 mismatch: expected {design_sha256}, got {actual_design_sha}"
        )
    actual_blind_sha = sha256_file(blind_src)
    if actual_blind_sha != blind_sha256.strip().lower():
        raise IngestError(
            f"blind_20 SHA-256 mismatch: expected {blind_sha256}, got {actual_blind_sha}"
        )

    # 2. Load and transparently normalize without mutating any gold answers
    raw_design = load_jsonl(design_src)
    raw_blind = load_jsonl(blind_src)

    if expected_design_count is not None and len(raw_design) != expected_design_count:
        raise IngestError(
            f"design_80 count mismatch: expected {expected_design_count}, got {len(raw_design)}"
        )
    if expected_blind_count is not None and len(raw_blind) != expected_blind_count:
        raise IngestError(
            f"blind_20 count mismatch: expected {expected_blind_count}, got {len(raw_blind)}"
        )

    norm_design: list[dict[str, Any]] = []
    norm_blind: list[dict[str, Any]] = []
    norm_events: list[dict[str, Any]] = []

    for split_name, raw_rows, out_rows in (
        ("design_80", raw_design, norm_design),
        ("blind_20", raw_blind, norm_blind),
    ):
        for raw_row in raw_rows:
            before_fp = _gold_fingerprint(raw_row)
            norm_row, log = normalize_case_transparently(raw_row, expected_split=split_name)
            after_fp = _gold_fingerprint(norm_row)
            if before_fp != after_fp:
                raise IngestError(
                    f"CRITICAL: normalization altered gold fingerprint for case {norm_row.get('case_id')}"
                )
            if log:
                norm_events.append(
                    {
                        "split": split_name,
                        "case_id": str(norm_row.get("case_id", "<unknown>")),
                        "changes": log,
                    }
                )
            out_rows.append(norm_row)

    # 3. Validate both splits strictly against the Phase 1 semantic contract
    val_design = validate_suite(norm_design)
    if not val_design.ok:
        sample = "; ".join(f"{e.case_id}:{e.code}@{e.path}" for e in val_design.errors[:5])
        raise IngestError(f"design_80 validation failed ({len(val_design.errors)} errors): {sample}")

    val_blind = validate_suite(norm_blind)
    if not val_blind.ok:
        sample = "; ".join(f"{e.case_id}:{e.code}@{e.path}" for e in val_blind.errors[:5])
        raise IngestError(f"blind_20 validation failed ({len(val_blind.errors)} errors): {sample}")

    # 4. Enforce holdout_overlap == 0
    overlap = check_split_and_prior_overlap(norm_design, norm_blind, prior_slices)
    if overlap["holdout_overlap"] != 0:
        raise IngestError(f"holdout_overlap violation: {json.dumps(overlap)}")

    # 5. Copy verbatim files into output_dir & re-verify SHA-256
    output_dir.mkdir(parents=True, exist_ok=True)
    design_dst = output_dir / "cases_design_80.jsonl"
    blind_dst = output_dir / "cases_blind_20.jsonl"
    if design_src.resolve() != design_dst.resolve():
        shutil.copyfile(design_src, design_dst)
    if blind_src.resolve() != blind_dst.resolve():
        shutil.copyfile(blind_src, blind_dst)

    if sha256_file(design_dst) != actual_design_sha:
        raise IngestError("post-copy SHA-256 mismatch on cases_design_80.jsonl")
    if sha256_file(blind_dst) != actual_blind_sha:
        raise IngestError("post-copy SHA-256 mismatch on cases_blind_20.jsonl")

    # 6. Write transparent normalization_report.json
    norm_report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "design_sha256": actual_design_sha,
        "blind_sha256": actual_blind_sha,
        "design_count": len(norm_design),
        "blind_count": len(norm_blind),
        "gold_answers_altered": 0,
        "normalization_count": len(norm_events),
        "events": norm_events,
        "overlap_audit": overlap,
    }
    norm_report_path = output_dir / "normalization_report.json"
    norm_report_path.write_text(json.dumps(norm_report, indent=2) + "\n", encoding="utf-8")

    # 7. Ensure rubric.txt exists and build clean-slice projection for design_80
    rubric_path = output_dir / "rubric.txt"
    if not rubric_path.is_file():
        default_rubric = Path(__file__).with_name("rubric.txt")
        if default_rubric.is_file():
            shutil.copyfile(default_rubric, rubric_path)
        else:
            raise IngestError(f"rubric.txt not found at {rubric_path}")
    rubric_text = rubric_path.read_text(encoding="utf-8")

    clean_rows = _build_clean_slice_projection(norm_design, rubric_text)
    clean_cases_path = output_dir / "clean_slice_cases_design_80.jsonl"
    clean_cases_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in clean_rows) + "\n",
        encoding="utf-8",
    )

    # Compute exact n_eff matching bin/check_clean_slice.py
    n_cases = len(clean_rows)
    unique_templates = len({normalize_template_id(str(c["situation"])) for c in norm_design})
    labels = sorted({r["primary_label"] for r in clean_rows})
    answer_options = sorted(
        set(labels)
        | {
            "INSUFFICIENT_INFORMATION",
            "AMBIGUOUS_INTERPRETATION",
            "UNSUPPORTED_SEMANTICS",
        }
    )

    prereg = {
        "contract": "clean-slice/v1",
        "run_id": "marain-v2-hundred-sentences-phase1",
        "diogenes_seals": {
            "cases_design_80.jsonl": {
                "sha256": actual_design_sha,
                "n_cases": len(norm_design),
            },
            "cases_blind_20.jsonl": {
                "sha256": actual_blind_sha,
                "n_cases": len(norm_blind),
            },
            "normalization_report": "normalization_report.json",
            "blind_ledger": "blind_ledger.json",
        },
        "cases": {
            "path": "clean_slice_cases_design_80.jsonl",
            "format": "jsonl",
            "layout": "wide",
            "id_field": "case_id",
            "label_field": "primary_label",
        },
        "labels": labels,
        "answer_options": answer_options,
        "arms": {
            "baseline_prose": {
                "prompt_field": "arm_baseline_prompt",
                "rubric": "rubric.txt",
                "scoring": {
                    "correct": "exact_semantic_conformance == True",
                    "abstain_counts_as": "exact_match_only",
                    "prohibited_inference_penalty": "hard_fail",
                },
                "treatment_lines": ["REPRESENTATION: BASELINE_PROSE"],
            },
            "marain_v2_ir": {
                "prompt_field": "arm_marain_v2_prompt",
                "rubric": "rubric.txt",
                "scoring": {
                    "correct": "exact_semantic_conformance == True",
                    "abstain_counts_as": "exact_match_only",
                    "prohibited_inference_penalty": "hard_fail",
                },
                "treatment_lines": ["REPRESENTATION: MARAIN_V2_IR"],
            },
        },
        "payload_regions": [["<SITUATION>", "</SITUATION>"]],
        "metrics": {
            "primary": ["exact_accuracy"],
            "secondary": [
                "axis_conformance_rate",
                "dependence_closure_rate",
                "crux_classification_rate",
                "knows_factive_rate",
                "abstention_discrimination_rate",
                "minimal_pair_contrast_rate",
                "invalidation_conformance_rate",
                "prohibited_inference_violation_rate",
            ],
        },
        "n": n_cases,
        "n_eff": unique_templates,
        "holdout_overlap": 0,
        "tune_sources": [],
        "slice_manifest": "slice_manifest.json",
        "comparisons": {
            "correction": "BH",
            "alpha": 0.05,
            "family": [
                {
                    "id": "H1_EXACT",
                    "contrast": "marain_v2_ir vs baseline_prose",
                    "metric": "exact_accuracy",
                },
                {
                    "id": "H2_CONTRAST",
                    "contrast": "marain_v2_ir vs baseline_prose",
                    "metric": "minimal_pair_contrast_rate",
                },
                {
                    "id": "H3_INVALIDATION",
                    "contrast": "marain_v2_ir vs baseline_prose",
                    "metric": "invalidation_conformance_rate",
                },
            ],
        },
    }
    if unique_templates < n_cases:
        prereg["cluster_by"] = "template_id"

    prereg_path = output_dir / "prereg.json"
    prereg_path.write_text(json.dumps(prereg, indent=2) + "\n", encoding="utf-8")

    # 8. Pin slice_manifest.json & run bin/check_clean_slice.py
    manifest_path = output_dir / "slice_manifest.json"
    pin_proc = subprocess.run(
        [
            sys.executable,
            str(CLEAN_SLICE_SCRIPT),
            "pin",
            str(prereg_path),
            "--out",
            str(manifest_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if pin_proc.returncode != 0:
        raise IngestError(f"check_clean_slice.py pin failed: {pin_proc.stderr or pin_proc.stdout}")

    clean_slice_exit = 0
    if run_clean_slice_check:
        cmd = [sys.executable, str(CLEAN_SLICE_SCRIPT), "check", str(prereg_path)]
        if allow_uncommitted:
            cmd.append("--allow-uncommitted")
        chk_proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        clean_slice_exit = chk_proc.returncode
        if clean_slice_exit != 0:
            raise IngestError(
                f"check_clean_slice.py check failed (exit {clean_slice_exit}):\n"
                f"{chk_proc.stdout}\n{chk_proc.stderr}"
            )

    # 9. Seal blind_ledger.json
    ledger_path = output_dir / "blind_ledger.json"
    seal_splits(
        ledger_path,
        design_path=design_dst,
        design_sha256=actual_design_sha,
        design_count=len(norm_design),
        blind_path=blind_dst,
        blind_sha256=actual_blind_sha,
        blind_count=len(norm_blind),
    )

    return {
        "ok": True,
        "design_sha256": actual_design_sha,
        "blind_sha256": actual_blind_sha,
        "design_count": len(norm_design),
        "blind_count": len(norm_blind),
        "n_eff_design": unique_templates,
        "holdout_overlap": 0,
        "normalization_count": len(norm_events),
        "clean_slice_exit_code": clean_slice_exit,
        "prereg_path": str(prereg_path),
        "manifest_path": str(manifest_path),
        "ledger_path": str(ledger_path),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify, validate, and seal Diogenes's design_80 + blind_20 JSONL files."
    )
    ap.add_argument("--design", type=Path, required=True, help="Path to cases_design_80.jsonl")
    ap.add_argument("--design-sha256", required=True, help="Expected full SHA-256 hex of design_80")
    ap.add_argument("--blind", type=Path, required=True, help="Path to cases_blind_20.jsonl")
    ap.add_argument("--blind-sha256", required=True, help="Expected full SHA-256 hex of blind_20")
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).parent,
        help="Destination directory (default: benchmarks/marain_v2_hundred_sentences/)",
    )
    ap.add_argument(
        "--prior-slice",
        action="append",
        type=Path,
        default=[],
        help="Optional prior lab slice path to verify zero overlap against (repeatable)",
    )
    ap.add_argument("--expected-design-count", type=int, default=80)
    ap.add_argument("--expected-blind-count", type=int, default=20)
    ap.add_argument(
        "--require-committed",
        action="store_true",
        help="Do not pass --allow-uncommitted to check_clean_slice.py",
    )
    args = ap.parse_args(argv)

    try:
        summary = ingest_diogenes(
            design_src=args.design,
            design_sha256=args.design_sha256,
            blind_src=args.blind,
            blind_sha256=args.blind_sha256,
            output_dir=args.output_dir,
            prior_slices=args.prior_slice,
            expected_design_count=args.expected_design_count,
            expected_blind_count=args.expected_blind_count,
            allow_uncommitted=not args.require_committed,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
