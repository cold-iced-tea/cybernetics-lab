"""Outcome::Held forensic dossier.

The risk gate is ``bin/homeostat.py`` ``ConformalRiskGate``: the same
fail-closed rule, including ``n == 0``. A dossier never calls a flagged
anomaly fraud. It records the arithmetic or image evidence and the citation
witnesses so a person can audit them.
"""

from __future__ import annotations

from collections import defaultdict
import importlib.util
from pathlib import Path
import sys
from typing import Iterable, Sequence

from benchmarks.paper_integrity_checker.citation_blast import CitationGraph


_HOMEOSTAT = None

DISCLAIMER = (
    "These flags are verifiable mathematical or image-structure anomalies "
    "for expert audit. They are not accusations of fraud, misconduct, or intent."
)


def homeostat():
    """Load ``bin/homeostat.py`` from this repository without running its CLI."""
    global _HOMEOSTAT
    if _HOMEOSTAT is not None:
        return _HOMEOSTAT
    path = Path(__file__).resolve().parents[2] / "bin" / "homeostat.py"
    name = "paper_integrity_homeostat"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load conformal gate from {path.name}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses in 3.14 look the module up in sys.modules during class creation.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    _HOMEOSTAT = module
    return module


def build_dossier(
    *,
    findings: Sequence[dict],
    edges: Iterable[tuple[str, str]] = (),
    calibration: Sequence[tuple[float, float]] | None = None,
    alpha: float = 0.1,
    max_loss: float = 1.0,
    max_hops: int = 2,
) -> dict:
    """Build a JSON-ready dossier.

    ``calibration`` is a sequence of ``(confidence, loss)`` pairs for the
    conformal gate. An empty calibration fails closed: the gate threshold is
    infinite and the outcome is ``Outcome::Held``.

    Any finding also yields ``Outcome::Held``. The gate may still record
    ``AutoSettle`` when every finding confidence clears a finite threshold;
    that mark is about false-alarm risk, not about author conduct.
    ``auto_accusation`` is always false.
    """
    gate_mod = homeostat()
    samples = [] if calibration is None else list(calibration)
    gate = gate_mod.ConformalRiskGate.calibrate(samples, alpha, max_loss)
    per_finding = []
    for finding in findings:
        confidence = float(finding["confidence"])
        per_finding.append(gate.decide(confidence))
    if not findings:
        if gate.always_escalates():
            gate_decision = gate_mod.ESCALATE_TO_HELD
        else:
            # Nothing was flagged. A calibrated gate may clear the scan.
            gate_decision = gate_mod.AUTO_SETTLE
    elif gate.always_escalates() or any(item == gate_mod.ESCALATE_TO_HELD for item in per_finding):
        gate_decision = gate_mod.ESCALATE_TO_HELD
    else:
        gate_decision = gate_mod.AUTO_SETTLE

    if findings or gate_decision == gate_mod.ESCALATE_TO_HELD:
        outcome = "Outcome::Held"
    else:
        outcome = "Outcome::Clear"

    flagged: dict[str, list[str]] = defaultdict(list)
    for finding in findings:
        paper = str(finding["paper_id"])
        kind = str(finding["finding_type"])
        if kind not in flagged[paper]:
            flagged[paper].append(kind)
    radius = CitationGraph(edges).blast_radius(flagged, max_hops=max_hops) if flagged or edges else None
    if radius is None:
        radius_dict = {
            "hop_counts": {"1": 0, "2": 0},
            "papers_by_hop": {"1": [], "2": []},
            "witnesses": [],
            "witnesses_by_paper": {},
            "polynomial": "0",
        }
    else:
        radius_dict = radius.as_dict()

    gate_stats = gate.stats()
    return {
        "schema": "paper-integrity-dossier/v1",
        "outcome": outcome,
        "auto_accusation": False,
        "disclaimer": DISCLAIMER,
        "compute_units": "0.00",
        "gpu": False,
        "gate": {
            "decision": gate_decision,
            "fail_closed": bool(gate.n == 0 or gate.always_escalates()),
            "always_escalates": gate.always_escalates(),
            "n": gate_stats["n"],
            "alpha": gate_stats["alpha"],
            "max_loss": gate_stats["max_loss"],
            "threshold": gate_stats["threshold"],
            "risk_floor": gate_stats["risk_floor"],
            "upper_risk_bound": gate_stats["upper_risk_bound"],
            "settled_count_at_threshold": gate_stats["settled_count_at_threshold"],
            "settled_loss_at_threshold": gate_stats["settled_loss_at_threshold"],
            "finding_decisions": per_finding,
        },
        "findings": [dict(item) for item in findings],
        "citation": radius_dict,
    }
