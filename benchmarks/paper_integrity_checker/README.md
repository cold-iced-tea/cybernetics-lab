# Paper integrity checker

Stdlib-only spike for three audit checks:

- dihedral, photometric, and cropped image reuse (`image_forensics.py`)
- GRIM, GRIMMER, and recomputed t/F/chi-square/r p-values (`stat_checks.py`)
- two-hop citation blast radius with provenance witnesses (`citation_blast.py`)

`dossier.py` loads `ConformalRiskGate` from `bin/homeostat.py`. An empty
calibration fails closed. The emitted verdict is `Outcome::Held` and is an
audit record, not an accusation.

```text
python3 -m benchmarks.paper_integrity_checker scan-synthetic
python3 -m benchmarks.paper_integrity_checker check-stats
python3 -m benchmarks.paper_integrity_checker analyze-bundle
python3 -m unittest tests/test_paper_integrity_checker.py
```

Compute stays at `0.00`. No GPU, network, or third-party packages.
