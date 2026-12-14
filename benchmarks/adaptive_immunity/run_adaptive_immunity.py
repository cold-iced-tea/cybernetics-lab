#!/usr/bin/env python3
"""Entry point: ``python3 benchmarks/adaptive_immunity/run_adaptive_immunity.py <stage>``."""
from __future__ import annotations

import sys
from pathlib import Path

_BENCH = Path(__file__).resolve().parent.parent
if str(_BENCH) not in sys.path:
    sys.path.insert(0, str(_BENCH))
# Never let this package's own directory shadow ``benchmarks/common``.
_PKG = str(Path(__file__).resolve().parent)
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve().as_posix() != _PKG]

from adaptive_immunity.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
