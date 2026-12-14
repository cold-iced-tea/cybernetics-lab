"""Small exact statistics used by the Wringer report (stdlib only)."""

from __future__ import annotations

import math

Z95 = 1.959963984540054


def wilson(k: float, n: float, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials. n == 0 gives (0, 1)."""
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt(max(p * (1.0 - p) / n + z2 / (4.0 * n * n), 0.0)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _log_binom_pmf(k: int, n: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) - n * math.log(2.0)


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value: 2 * P(Binom(b + c, 1/2) <= min(b, c)), capped at 1."""
    n = b + c
    if n == 0:
        return 1.0
    m = min(b, c)
    if 2 * m == n:
        return 1.0
    top = _log_binom_pmf(m, n)
    total = 0.0
    for k in range(m, -1, -1):
        lp = _log_binom_pmf(k, n) - top
        if lp < -745.0:
            break
        total += math.exp(lp)
    log_tail = top + math.log(total)
    return min(1.0, 2.0 * math.exp(log_tail)) if log_tail > -745.0 else 0.0


def bh_qvalues(pvals: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted q-values, same order as input."""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = min(1.0, running)
    return q


def percentile_nearest_rank(values: list[float], pct: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(s)))
    return s[rank - 1]


def median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return float("nan")
    mid = n // 2
    return s[mid] if n % 2 else 0.5 * (s[mid - 1] + s[mid])


def dominates(a: tuple, b: tuple, senses: tuple) -> bool:
    """True when a Pareto-dominates b. senses: +1 maximise, -1 minimise."""
    ge_all = all((x - y) * s >= 0 for x, y, s in zip(a, b, senses))
    gt_any = any((x - y) * s > 0 for x, y, s in zip(a, b, senses))
    return ge_all and gt_any


def pareto_fronts(points: dict[str, tuple], senses: tuple) -> list[list[str]]:
    """Non-dominated sorting. Returns fronts, best first."""
    remaining = dict(points)
    fronts: list[list[str]] = []
    while remaining:
        front = [k for k, v in remaining.items()
                 if not any(dominates(w, v, senses) for j, w in remaining.items() if j != k)]
        fronts.append(sorted(front))
        for k in front:
            del remaining[k]
    return fronts
