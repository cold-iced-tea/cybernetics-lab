"""Paired token inference and exact McNemar design power, stdlib only."""
from __future__ import annotations

import itertools
import math
import random
from statistics import mean

from benchmarks.exp73_telephone_retraction.score import bh_adjust, exact_mcnemar, rate_obj


TOKEN_SEED = 740025
BOOTSTRAP_SEED = 740026


def token_comparison(deltas: list[int]) -> dict[str, object]:
    """Two-sided sign-flip test of the mean and paired percentile bootstrap."""
    if not deltas:
        return {"n": 0, "deltas": [], "mean_delta": None, "p_value": 1.0, "bootstrap95": None}
    nonzero = [abs(delta) for delta in deltas if delta]
    observed = abs(sum(deltas))
    if len(nonzero) <= 16:
        flips = itertools.product((-1, 1), repeat=len(nonzero))
        extreme = sum(abs(sum(sign * value for sign, value in zip(signs, nonzero))) >= observed for signs in flips)
        p_value = extreme / (2 ** len(nonzero))
    else:
        rng = random.Random(TOKEN_SEED)
        extreme = sum(abs(sum(value if rng.getrandbits(1) else -value for value in nonzero)) >= observed
                      for _ in range(9999))
        p_value = (extreme + 1) / 10000
    rng = random.Random(BOOTSTRAP_SEED)
    samples = sorted(mean(rng.choices(deltas, k=len(deltas))) for _ in range(4999))
    return {"n": len(deltas), "deltas": deltas, "mean_delta": mean(deltas), "p_value": p_value,
            "bootstrap95": [samples[124], samples[4874]]}


def exact_power(n: int, gains: float, losses: float, alpha: float) -> float:
    """Integrate conditional exact McNemar rejection over binomial discordances."""
    rate = gains + losses
    gain_given_discordance = gains / rate
    power = 0.0
    for discordant in range(1, n + 1):
        probability = math.comb(n, discordant) * rate ** discordant * (1 - rate) ** (n - discordant)
        null_tail = 0
        for loss_count in range((discordant + 1) // 2):
            null_tail += math.comb(discordant, loss_count)
            if 2 * null_tail > alpha * 2 ** discordant:
                break
            a, b = loss_count, discordant - loss_count
            power += probability * math.comb(discordant, a) * (
                gain_given_discordance ** a * (1 - gain_given_discordance) ** b
                + gain_given_discordance ** b * (1 - gain_given_discordance) ** a
            )
    return power
