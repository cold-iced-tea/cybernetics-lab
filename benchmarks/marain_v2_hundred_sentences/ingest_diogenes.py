#!/usr/bin/env python3
"""Ingest and seal Diogenes's independently authored `hundred-sentences/1` files.

Verifies exact SHA-256 digests for cases_design_80.jsonl, cases_blind_20.jsonl,
and RUBRIC.md, validates both splits natively against `hundred-sentences/1`
without altering a single byte or printing any blind holdout text, enforces
holdout_overlap == 0 (by case_id, case_number, normalized situation template,
and against prior lab slices), seals SHA-256 digests into blind_ledger.json and
prereg.json, pins slice_manifest.json, and verifies bin/check_clean_slice.py
exits 0.

Standard library only. $0.00 local execution.
"""
from __future__ import annotations

import argparse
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
    SCHEMA_VERSION,
    load_jsonl,
    validate_suite,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEAN_SLICE_SCRIPT = REPO_ROOT / "bin" / "check_clean_slice.py"

_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")


class IngestError(RuntimeError):
    """Raised when Diogenes ingest fails integrity, validation, or overlap checks."""


def normalize_template_id(text: str) -> str:
    norm = _WS_RE.sub(" ", _DIGITS_RE.sub("<N>", text)).strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def check_split_and_prior_overlap(
    design_cases: Sequence[Mapping[str, Any]],
    blind_cases: Sequence[Mapping[str, Any]],
    prior_slice_paths: Sequence[Path] = (),
) -> dict[str, Any]:
    """Check holdout_overlap == 0 between design_80, blind_20, and prior lab slices."""
    design_ids = {str(c["case_id"]) for c in design_cases}
    blind_ids = {str(c["case_id"]) for c in blind_cases}
    shared_ids = sorted(design_ids & blind_ids)

    design_nums = {int(c["case_number"]) for c in design_cases if "case_number" in c}
    blind_nums = {int(c["case_number"]) for c in blind_cases if "case_number" in c}
    shared_nums = sorted(design_nums & blind_nums)

    design_tpls = {normalize_template_id(str(c["situation"])) for c in design_cases}
    blind_tpls = {normalize_template_id(str(c["situation"])) for c in blind_cases}
    shared_tpls = sorted(design_tpls & blind_tpls)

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

    total = len(shared_ids) + len(shared_nums) + len(shared_tpls) + sum(
        len(p["shared_ids"]) + len(p["shared_templates"]) for p in prior_overlaps
    )
    return {
        "check_kind": "normalized_textual_overlap",
        "overlap_methodology_note": (
            "Normalized textual overlap check (digits folded to '<N>', whitespace collapsed, "
            "lowercased, SHA-256 hashed). Normalized textual overlap is a lexical hygiene screen "
            "only and does NOT establish semantic independence or non-isomorphism."
        ),
        "normalized_textual_overlap": total,
        "holdout_overlap": total,
        "design_vs_blind_shared_ids": shared_ids,
        "design_vs_blind_shared_case_numbers": shared_nums,
        "design_vs_blind_shared_normalized_templates": shared_tpls,
        "design_vs_blind_shared_templates": shared_tpls,
        "prior_slice_overlaps": prior_overlaps,
    }


def _primary_label_for_case(case: Mapping[str, Any]) -> str:
    """Derive a deterministic clean-slice label from the primary state vector."""
    sv = case["intended_interpretation"]["state_vector"]
    return str(sv["evidence_state"])


def _build_clean_slice_projection(
    cases: Sequence[Mapping[str, Any]],
    rubric_text: str,
) -> list[dict[str, Any]]:
    """Build clean-slice-v1 wide projection for design_80 with quarantined <SITUATION>."""
    rows: list[dict[str, Any]] = []
    rubric_clean = rubric_text.strip()
    for c in cases:
        cid = str(c["case_id"])
        situation = str(c["situation"]).strip()
        inq_lines = [
            f"- [{inq['inquiry_id']}] ({inq['query_kind']}) {inq['question']}"
            for inq in c.get("inquiries", [])
        ]
        payload = (
            f"<SITUATION>\n{situation}\n\nINQUIRIES:\n"
            + "\n".join(inq_lines)
            + "\n</SITUATION>"
        )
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
    rubric_md_src: Path | None = None,
    rubric_md_sha256: str | None = None,
    errata_md_src: Path | None = None,
    errata_md_sha256: str | None = None,
    prior_slices: Sequence[Path] = (),
    expected_design_count: int | None = 80,
    expected_blind_count: int | None = 20,
    expected_design_per_category: int | None = 8,
    expected_blind_per_category: int | None = 2,
    allow_uncommitted: bool = True,
    run_clean_slice_check: bool = True,
    erratum_version: str | None = None,
    erratum_notes: Sequence[str] = (),
) -> dict[str, Any]:
    """Full verified ingest pipeline for Diogenes's `hundred-sentences/1` delivery."""
    if not design_src.is_file():
        raise IngestError(f"design source file not found: {design_src}")
    if not blind_src.is_file():
        raise IngestError(f"blind source file not found: {blind_src}")

    # 1. Cryptographic SHA-256 verification BEFORE reading content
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
    actual_rubric_sha: str | None = None
    if rubric_md_src is not None:
        if not rubric_md_src.is_file():
            raise IngestError(f"RUBRIC.md source file not found: {rubric_md_src}")
        actual_rubric_sha = sha256_file(rubric_md_src)
        if rubric_md_sha256 is not None and actual_rubric_sha != rubric_md_sha256.strip().lower():
            raise IngestError(
                f"RUBRIC.md SHA-256 mismatch: expected {rubric_md_sha256}, got {actual_rubric_sha}"
            )

    actual_errata_sha: str | None = None
    if errata_md_src is not None:
        if not errata_md_src.is_file():
            raise IngestError(f"ERRATA_v1_1.md source file not found: {errata_md_src}")
        actual_errata_sha = sha256_file(errata_md_src)
        if errata_md_sha256 is not None and actual_errata_sha != errata_md_sha256.strip().lower():
            raise IngestError(
                f"ERRATA_v1_1.md SHA-256 mismatch: expected {errata_md_sha256}, got {actual_errata_sha}"
            )

    # 2. Load verbatim without mutating any byte or gold answer
    design_cases = load_jsonl(design_src)
    blind_cases = load_jsonl(blind_src)

    if expected_design_count is not None and len(design_cases) != expected_design_count:
        raise IngestError(
            f"design_80 count mismatch: expected {expected_design_count}, got {len(design_cases)}"
        )
    if expected_blind_count is not None and len(blind_cases) != expected_blind_count:
        raise IngestError(
            f"blind_20 count mismatch: expected {expected_blind_count}, got {len(blind_cases)}"
        )

    # 3. Validate both splits strictly against `hundred-sentences/1`
    val_design = validate_suite(
        design_cases,
        expected_split="design_80",
        expected_per_category=expected_design_per_category,
    )
    if not val_design.ok:
        sample = "; ".join(f"{e.case_id}:{e.code}@{e.path}" for e in val_design.errors[:5])
        raise IngestError(f"design_80 validation failed ({len(val_design.errors)} errors): {sample}")

    val_blind = validate_suite(
        blind_cases,
        expected_split="blind_20",
        expected_per_category=expected_blind_per_category,
    )
    if not val_blind.ok:
        sample = "; ".join(f"{e.case_id}:{e.code}@{e.path}" for e in val_blind.errors[:5])
        raise IngestError(f"blind_20 validation failed ({len(val_blind.errors)} errors): {sample}")

    # 4. Enforce holdout_overlap == 0
    overlap = check_split_and_prior_overlap(design_cases, blind_cases, prior_slices)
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

    rubric_md_dst: Path | None = None
    if rubric_md_src is not None:
        rubric_md_dst = output_dir / "RUBRIC.md"
        if rubric_md_src.resolve() != rubric_md_dst.resolve():
            shutil.copyfile(rubric_md_src, rubric_md_dst)
        if sha256_file(rubric_md_dst) != actual_rubric_sha:
            raise IngestError("post-copy SHA-256 mismatch on RUBRIC.md")

    # 6. Write transparent normalization_report.json (preserving prior version provenance on erratum)
    norm_report_path = output_dir / "normalization_report.json"
    provenance_history: list[dict[str, Any]] = []
    if erratum_version is not None and norm_report_path.is_file():
        prev_norm = json.loads(norm_report_path.read_text(encoding="utf-8"))
        provenance_history = list(prev_norm.get("provenance_history", []))
        provenance_history.append(
            {
                "version": prev_norm.get("corpus_version", "v1.0"),
                "timestamp_utc": prev_norm.get("timestamp_utc"),
                "design_sha256": prev_norm.get("design_sha256"),
                "blind_sha256": prev_norm.get("blind_sha256"),
                "rubric_md_sha256": prev_norm.get("rubric_md_sha256"),
                "design_count": prev_norm.get("design_count"),
                "blind_count": prev_norm.get("blind_count"),
            }
        )

    corpus_version = erratum_version or "v1.0"
    norm_report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "suite_schema": SCHEMA_VERSION,
        "corpus_version": corpus_version,
        "verbatim_integration": True,
        "diogenes_files_modified": 0,
        "gold_answers_altered": 0,
        "design_sha256": actual_design_sha,
        "blind_sha256": actual_blind_sha,
        "rubric_md_sha256": actual_rubric_sha,
        "errata_md_sha256": actual_errata_sha,
        "design_count": len(design_cases),
        "blind_count": len(blind_cases),
        "provenance_history": provenance_history,
        "schema_adaptation_notes": [
            "Stage 1A scaffold schema/validator/harness adapted natively to Diogenes's hundred-sentences/1 schema.",
            "Zero bytes of cases_design_80.jsonl, cases_blind_20.jsonl, or RUBRIC.md were modified.",
            "clean_slice_cases_design_80.jsonl is a derived clean-slice/v1 wide projection over design_80 only; blind_20 prose is never duplicated.",
            "Overlap audit is a normalized textual overlap check only (digit/whitespace folding) and does not establish semantic independence or non-isomorphism.",
        ],
        "overlap_audit": overlap,
    }
    norm_report_path.write_text(json.dumps(norm_report, indent=2) + "\n", encoding="utf-8")

    errata_doc_path: Path | None = None
    if errata_md_src is not None:
        errata_doc_path = output_dir / errata_md_src.name
        if errata_md_src.resolve() != errata_doc_path.resolve():
            shutil.copyfile(errata_md_src, errata_doc_path)
        if sha256_file(errata_doc_path) != actual_errata_sha:
            raise IngestError(f"post-copy SHA-256 mismatch on {errata_doc_path.name}")
    elif erratum_version is not None:
        slug = re.sub(r"[^A-Za-z0-9]+", "_", erratum_version).strip("_")
        errata_doc_path = output_dir / f"ERRATA_{slug}.md"
        prev_entry = provenance_history[-1] if provenance_history else {}
        lines = [
            f"# Hundred Sentences Corpus Erratum ({erratum_version})",
            "",
            f"- Timestamp (UTC): `{norm_report['timestamp_utc']}`",
            f"- Suite schema: `{SCHEMA_VERSION}`",
            "- Pre-merge author erratum initialization (`consumed == 0` on blind split).",
            "- Zero bytes of Diogenes's authored files were modified during integration.",
            "",
            "## Prior Version Provenance",
            "",
            f"- Prior version: `{prev_entry.get('version', 'v1.0')}`",
            f"- Prior `cases_design_80.jsonl` SHA-256: `{prev_entry.get('design_sha256')}`",
            f"- Prior `cases_blind_20.jsonl` SHA-256: `{prev_entry.get('blind_sha256')}`",
            f"- Prior `RUBRIC.md` SHA-256: `{prev_entry.get('rubric_md_sha256')}`",
            "",
            f"## Repinned `{erratum_version}` Digests",
            "",
            f"- `cases_design_80.jsonl` SHA-256: `{actual_design_sha}` (`{len(design_cases)}` cases)",
            f"- `cases_blind_20.jsonl` SHA-256: `{actual_blind_sha}` (`{len(blind_cases)}` cases)",
            f"- `RUBRIC.md` SHA-256: `{actual_rubric_sha}`",
            "",
        ]
        if erratum_notes:
            lines.append("## Erratum Notes")
            lines.append("")
            for note in erratum_notes:
                lines.append(f"- {note}")
            lines.append("")
        errata_doc_path.write_text("\n".join(lines), encoding="utf-8")

    # 7. Ensure rubric.txt exists and build clean-slice projection for design_80
    rubric_path = output_dir / "rubric.txt"
    if not rubric_path.is_file():
        default_rubric = Path(__file__).with_name("rubric.txt")
        if default_rubric.is_file():
            shutil.copyfile(default_rubric, rubric_path)
        else:
            raise IngestError(f"rubric.txt not found at {rubric_path}")
    rubric_text = rubric_path.read_text(encoding="utf-8")

    clean_rows = _build_clean_slice_projection(design_cases, rubric_text)
    clean_cases_path = output_dir / "clean_slice_cases_design_80.jsonl"
    clean_cases_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in clean_rows) + "\n",
        encoding="utf-8",
    )

    # Compute exact n_eff matching bin/check_clean_slice.py template_id over <SITUATION> payload
    n_cases = len(clean_rows)
    # Match bin/check_clean_slice.py: payload is text inside <SITUATION>...</SITUATION>
    unique_templates = len(
        {
            normalize_template_id(
                r["arm_baseline_prompt"].split("<SITUATION>", 1)[1].split("</SITUATION>", 1)[0]
            )
            for r in clean_rows
        }
    )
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
        "suite_schema": SCHEMA_VERSION,
        "diogenes_seals": {
            "cases_design_80.jsonl": {
                "sha256": actual_design_sha,
                "n_cases": len(design_cases),
            },
            "cases_blind_20.jsonl": {
                "sha256": actual_blind_sha,
                "n_cases": len(blind_cases),
                "status": "sealed",
                "consumed": 0,
            },
            "RUBRIC.md": {
                "sha256": actual_rubric_sha,
            },
            "ERRATA_v1_1.md": {
                "sha256": actual_errata_sha,
            } if actual_errata_sha else None,
            "corpus_version": corpus_version,
            "provenance_history": provenance_history,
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
                "answer_conformance",
                "semantic_conformance",
                "all_axes_conformance",
                "crux_conformance",
                "inquiry_conformance",
                "abstention_discrimination",
                "perspective_factivity_conformance",
                "independence_closure_conformance",
                "defeat_mechanism_conformance",
                "minimal_pair_contrast",
                "invalidation_conformance",
                "prohibited_inference_clean",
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
                    "metric": "minimal_pair_contrast",
                },
                {
                    "id": "H3_INVALIDATION",
                    "contrast": "marain_v2_ir vs baseline_prose",
                    "metric": "invalidation_conformance",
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
        design_count=len(design_cases),
        blind_path=blind_dst,
        blind_sha256=actual_blind_sha,
        blind_count=len(blind_cases),
        rubric_path=rubric_md_dst,
        rubric_sha256=actual_rubric_sha,
        reason=(
            f"diogenes_{erratum_version}_author_erratum"
            if erratum_version is not None
            else "initial_diogenes_seal"
        ),
        erratum_version=erratum_version,
    )

    return {
        "ok": True,
        "suite_schema": SCHEMA_VERSION,
        "corpus_version": corpus_version,
        "design_sha256": actual_design_sha,
        "blind_sha256": actual_blind_sha,
        "rubric_md_sha256": actual_rubric_sha,
        "errata_md_sha256": actual_errata_sha,
        "design_count": len(design_cases),
        "blind_count": len(blind_cases),
        "n_eff_design": unique_templates,
        "normalized_textual_overlap": 0,
        "holdout_overlap": 0,
        "gold_answers_altered": 0,
        "clean_slice_exit_code": clean_slice_exit,
        "prereg_path": str(prereg_path),
        "manifest_path": str(manifest_path),
        "ledger_path": str(ledger_path),
        "errata_doc_path": str(errata_doc_path) if errata_doc_path is not None else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify, validate, and seal Diogenes's hundred-sentences/1 delivery."
    )
    ap.add_argument("--design", type=Path, required=True, help="Path to cases_design_80.jsonl")
    ap.add_argument("--design-sha256", required=True, help="Expected full SHA-256 hex of design_80")
    ap.add_argument("--blind", type=Path, required=True, help="Path to cases_blind_20.jsonl")
    ap.add_argument("--blind-sha256", required=True, help="Expected full SHA-256 hex of blind_20")
    ap.add_argument("--rubric-md", type=Path, default=None, help="Optional path to RUBRIC.md")
    ap.add_argument("--rubric-md-sha256", default=None, help="Expected full SHA-256 hex of RUBRIC.md")
    ap.add_argument("--errata-md", type=Path, default=None, help="Optional path to verbatim ERRATA_v1_1.md")
    ap.add_argument("--errata-md-sha256", default=None, help="Expected full SHA-256 hex of ERRATA_v1_1.md")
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
    ap.add_argument("--expected-design-per-category", type=int, default=8)
    ap.add_argument("--expected-blind-per-category", type=int, default=2)
    ap.add_argument(
        "--require-committed",
        action="store_true",
        help="Do not pass --allow-uncommitted to check_clean_slice.py",
    )
    ap.add_argument(
        "--erratum-version",
        default=None,
        help="Optional pre-merge author erratum version (e.g. 'v1.1') preserving v1.0 provenance",
    )
    ap.add_argument(
        "--erratum-note",
        action="append",
        default=[],
        help="Optional erratum note to record in ERRATA_<version>.md (repeatable)",
    )
    args = ap.parse_args(argv)

    try:
        summary = ingest_diogenes(
            design_src=args.design,
            design_sha256=args.design_sha256,
            blind_src=args.blind,
            blind_sha256=args.blind_sha256,
            output_dir=args.output_dir,
            rubric_md_src=args.rubric_md,
            rubric_md_sha256=args.rubric_md_sha256,
            errata_md_src=args.errata_md,
            errata_md_sha256=args.errata_md_sha256,
            prior_slices=args.prior_slice,
            expected_design_count=args.expected_design_count,
            expected_blind_count=args.expected_blind_count,
            expected_design_per_category=args.expected_design_per_category,
            expected_blind_per_category=args.expected_blind_per_category,
            allow_uncommitted=not args.require_committed,
            erratum_version=args.erratum_version,
            erratum_notes=args.erratum_note,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
