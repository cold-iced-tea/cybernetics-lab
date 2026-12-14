"""``python3 -m exp61_reasoning_levels`` (run from ``benchmarks/``) or
``python3 benchmarks/exp61_reasoning_levels`` (from the repository root)."""
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from exp61_reasoning_levels.cli import main
else:
    from .cli import main

if __name__ == "__main__":
    sys.exit(main())
