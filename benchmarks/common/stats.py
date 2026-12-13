"""Statistical helpers: Wilson 95% CI, exact McNemar test, summary stats."""
from __future__ import annotations

import math
import statistics
from typing import Sequence


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float, float]:
    if n == 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return (p, max(0.0, center - half), min(1.0, center + half))


def mcnemar_exact(a_correct: Sequence[bool], b_correct: Sequence[bool]) -> dict[str, float | int]:
    """Exact two-sided McNemar test comparing B against A on paired binary outcomes."""
    assert len(a_correct) == len(b_correct)
    n01 = sum(1 for a, b in zip(a_correct, b_correct) if (not a) and b)
    n10 = sum(1 for a, b in zip(a_correct, b_correct) if a and (not b))
    n = n01 + n10
    if n == 0:
        return {"n01_b_only": 0, "n10_a_only": 0, "p_value": 1.0, "delta": 0.0}
    k = min(n01, n10)
    # Two-sided exact binomial test with p=0.5
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    p_val = min(1.0, 2.0 * tail)
    delta = (n01 - n10) / len(a_correct)
    return {
        "n01_b_only": n01,
        "n10_a_only": n10,
        "p_value": p_val,
        "delta": delta,
    }


def summarize_numeric(vals: Sequence[float]) -> dict[str, float]:
    if not vals:
        return {"mean": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0}
    s = sorted(vals)
    idx95 = min(len(s) - 1, int(0.95 * (len(s) - 1)))
    return {
        "mean": statistics.fmean(s),
        "median": statistics.median(s),
        "p95": s[idx95],
        "max": s[-1],
    }
