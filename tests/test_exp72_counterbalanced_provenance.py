#!/usr/bin/env python3
"""Top-level unittest shim exposing benchmarks/exp72_counterbalanced_provenance/tests/test_exp72.py."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "exp72_counterbalanced_provenance" / "tests"
sys.path.insert(0, str(TESTS_DIR))
from test_exp72 import (  # noqa: E402, F401
    TestExp72CodecAndGrammars,
    TestExp72ScorerAndStatistics,
    TestExp72SliceBalanceAndDisjointness,
)

if __name__ == "__main__":
    unittest.main()
