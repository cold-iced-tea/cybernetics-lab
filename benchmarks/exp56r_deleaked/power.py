"""Pre-registered power of the item-level exact McNemar test.

Alternative: prose exact accuracy 0.45, Marain exact accuracy 0.55 (+10 percentage
points). Within-item latent correlation rho = 0.50 (Gaussian copula). Two-sided
exact McNemar, alpha = 0.05. Monte Carlo seed 56056.

This is the power of the primary test at a given n. It is not recomputed from
the observed effect.
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

_BENCH = Path(__file__).resolve().parents[1]
if str(_BENCH) not in sys.path:
    sys.path.insert(0, str(_BENCH))

from common.stats import mcnemar_exact  # noqa: E402

P_PROSE = 0.45
P_MARAIN = 0.55
RHO = 0.50
ALPHA = 0.05
POWER_SEED = 56056
POWER_REPS = 4000


def _normsinv(p: float) -> float:
    lo, hi = -8.0, 8.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        cdf = 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0)))
        if cdf < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _gauss(rng: random.Random) -> float:
    u1 = max(rng.random(), 1e-12)
    u2 = rng.random()
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def simulate_power(
    n: int,
    reps: int = POWER_REPS,
    seed: int = POWER_SEED,
    p_prose: float = P_PROSE,
    p_marain: float = P_MARAIN,
    rho: float = RHO,
    alpha: float = ALPHA,
) -> dict[str, float | int]:
    if n <= 0:
        return {"n": 0, "reps": reps, "power": 0.0, "alpha": alpha, "rho": rho}
    rng = random.Random(seed)
    t_a = _normsinv(1.0 - p_prose)
    t_b = _normsinv(1.0 - p_marain)
    scale = math.sqrt(rho)
    noise = math.sqrt(max(0.0, 1.0 - rho))
    rejects = 0
    for _ in range(reps):
        prose_ok: list[bool] = []
        marain_ok: list[bool] = []
        for _item in range(n):
            shared = _gauss(rng)
            a = scale * shared + noise * _gauss(rng)
            b = scale * shared + noise * _gauss(rng)
            prose_ok.append(a > t_a)
            marain_ok.append(b > t_b)
        result = mcnemar_exact(prose_ok, marain_ok)
        if float(result["p_value"]) < alpha:
            rejects += 1
    return {
        "n": n,
        "reps": reps,
        "seed": seed,
        "p_prose": p_prose,
        "p_marain": p_marain,
        "delta_pp": round((p_marain - p_prose) * 100.0, 1),
        "rho": rho,
        "alpha": alpha,
        "power": rejects / reps,
    }
