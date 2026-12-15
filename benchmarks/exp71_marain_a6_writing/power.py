#!/usr/bin/env python3
"""Power of exact McNemar for contrast 1 under the recorded A6 strict joint.

The notation study's A6 grammar-versus-free strict table on 20 items is
8 grammar-only, 0 free-only, 7 both, 5 neither. With the free-only probability
held at 0, discordant pairs are grammar-only, and the two-sided exact test
rejects at alpha 0.05 only when the grammar-only count is at least 6
(p = 0.03125 at 6, p = 0.0625 at 5). Power is the binomial tail at p = 0.40.
"""
from __future__ import annotations

import math


def power_contrast1(n: int, p10: float = 0.40, reject_at: int = 6) -> float:
    if n < reject_at:
        return 0.0
    total = 0.0
    for k in range(reject_at, n + 1):
        total += math.comb(n, k) * (p10 ** k) * ((1.0 - p10) ** (n - k))
    return total


def smallest_n(target: float = 0.80, start: int = 6, stop: int = 200) -> tuple[int, float]:
    for n in range(start, stop + 1):
        pwr = power_contrast1(n)
        if pwr >= target:
            return n, pwr
    raise RuntimeError("no n in range reaches the target")


if __name__ == "__main__":
    n, pwr = smallest_n()
    print(f"smallest_n={n} power={pwr:.4f}")
    for k in (18, 19, 20):
        print(f"n={k} power={power_contrast1(k):.4f}")
