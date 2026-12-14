"""Zero-token scientific paper integrity checks.

Image reuse, integer-mean granularity, recomputed p-values, and citation
blast radius. Automated output is an audit dossier, not an author verdict.
"""

from benchmarks.paper_integrity_checker.citation_blast import (
    BlastRadius,
    CitationGraph,
    Witness,
)
from benchmarks.paper_integrity_checker.dossier import build_dossier
from benchmarks.paper_integrity_checker.image_forensics import ImageCandidate, scan_images
from benchmarks.paper_integrity_checker.stat_checks import (
    check_grim,
    check_grimmer,
    check_statcheck,
)

__all__ = [
    "BlastRadius",
    "CitationGraph",
    "ImageCandidate",
    "Witness",
    "build_dossier",
    "check_grim",
    "check_grimmer",
    "check_statcheck",
    "scan_images",
]
