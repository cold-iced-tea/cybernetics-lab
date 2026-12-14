"""Command line for the zero-spend paper-integrity spike.

    python3 -m benchmarks.paper_integrity_checker scan-synthetic
    python3 -m benchmarks.paper_integrity_checker check-stats
    python3 -m benchmarks.paper_integrity_checker analyze-bundle

No network, no GPU, and no third-party packages. Compute units stay at 0.00.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from benchmarks.paper_integrity_checker.dossier import build_dossier
from benchmarks.paper_integrity_checker.image_forensics import (
    block_panel,
    crop_pixels,
    recolor_pixels,
    scan_images,
    transform_pixels,
)
from benchmarks.paper_integrity_checker.stat_checks import check_grim, check_grimmer, check_statcheck


def _dump(payload) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def synthetic_images():
    """Reproducible panel set: copies under known transforms, plus unrelated controls."""
    base = block_panel(11, 48, 48, cells=8)
    rotated = transform_pixels(base, "rot90")
    mirrored = transform_pixels(base, "flip_h")
    shifted = recolor_pixels(base, (1.15, 0.55, 1.4), (4.0, -3.0, 6.0))
    cropped = crop_pixels(transform_pixels(base, "rot180"), 6, 8, 32, 28)
    other = block_panel(29, 48, 48, cells=8)
    return [
        ("P0", base),
        ("P1", rotated),
        ("P2", mirrored),
        ("P3", shifted),
        ("P4", cropped),
        ("P5", other),
    ]


def command_scan_synthetic(_args) -> int:
    matches = scan_images(synthetic_images())
    payload = {
        "compute_units": "0.00",
        "match_count": len(matches),
        "matches": [item.as_dict() for item in matches],
    }
    sys.stdout.write(_dump(payload))
    return 0


def command_check_stats(_args) -> int:
    rows = [
        check_grim(5.12, 12),
        check_grim(5.08, 12),
        check_grimmer(0.60, 2.50, 10),
        check_grimmer(0.53, 2.50, 10),
        check_statcheck("t", 0.2, 40, None, 0.05, "<"),
        check_statcheck("t", 0.0, 20, None, 1.0, "="),
    ]
    payload = {
        "compute_units": "0.00",
        "checks": [row.as_dict() for row in rows],
    }
    sys.stdout.write(_dump(payload))
    return 0


def command_analyze_bundle(args) -> int:
    images = synthetic_images()
    matches = scan_images(images)
    findings = []
    for match in matches:
        findings.append(
            {
                "paper_id": "P0",
                "finding_type": "image_reuse",
                "confidence": match.confidence,
                "detail": match.as_dict(),
            }
        )
    grim = check_grim(5.12, 12)
    if not grim.consistent:
        findings.append(
            {
                "paper_id": "P0",
                "finding_type": "grim",
                "confidence": 0.99,
                "detail": grim.as_dict(),
            }
        )
    # P1 and P2 cite the flagged panel. P6 cites P1 (second hop).
    # P7 cites P6 and is three hops out, so it stays outside the radius.
    edges = [
        ("P1", "P0"),
        ("P2", "P0"),
        ("P6", "P1"),
        ("P7", "P6"),
        ("P5", "P6"),
    ]
    dossier = build_dossier(findings=findings, edges=edges, calibration=[])
    text = _dump(dossier)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="paper-integrity-checker")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan-synthetic", help="match a fixed synthetic panel set")
    scan.set_defaults(func=command_scan_synthetic)
    stats = sub.add_parser("check-stats", help="run the built-in granularity and p-value examples")
    stats.set_defaults(func=command_check_stats)
    bundle = sub.add_parser("analyze-bundle", help="emit an Outcome::Held dossier for the synthetic bundle")
    bundle.add_argument("--out", default=None, help="also write the dossier JSON to this path")
    bundle.set_defaults(func=command_analyze_bundle)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    if __package__ in (None, ""):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    raise SystemExit(main())
