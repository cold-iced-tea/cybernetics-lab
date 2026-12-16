"""Paired token inference and exact McNemar design power, stdlib only."""
from __future__ import annotations

import itertools
import math
import random
from statistics import NormalDist, mean, stdev

from benchmarks.exp73_telephone_retraction.score import bh_adjust, exact_mcnemar, rate_obj


TOKEN_SEED = 740025
BOOTSTRAP_SEED = 740026


def token_comparison(deltas: list[int]) -> dict[str, object]:
    """Large-sample paired mean test, bootstrap CI and sign-flip sensitivity."""
    if not deltas:
        return {"n": 0, "deltas": [], "mean_delta": None, "p_value": 1.0, "bootstrap95": None,
                "symmetry_sensitivity_sign_flip_p": None}
    nonzero = [abs(delta) for delta in deltas if delta]
    observed = abs(sum(deltas))
    if len(nonzero) <= 16:
        flips = itertools.product((-1, 1), repeat=len(nonzero))
        extreme = sum(abs(sum(sign * value for sign, value in zip(signs, nonzero))) >= observed for signs in flips)
        sensitivity = extreme / (2 ** len(nonzero))
    else:
        rng = random.Random(TOKEN_SEED)
        extreme = sum(abs(sum(value if rng.getrandbits(1) else -value for value in nonzero)) >= observed
                      for _ in range(9999))
        sensitivity = (extreme + 1) / 10000
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(deltas)
    center = mean(deltas)
    sd = stdev(deltas) if n > 1 else 0
    # Only the 224-pair holdout uses this large-sample inference. Withhold
    # rejection when a variance estimate is unavailable or sample size is small.
    p_value = math.erfc(abs(center) * math.sqrt(n / 2) / sd) if sd and n >= 30 else 1.0
    samples = sorted(sum(rng.choices(deltas, k=n)) / n for _ in range(4999))
    return {"n": n, "deltas": deltas, "mean_delta": center, "p_value": p_value,
            "symmetry_sensitivity_sign_flip_p": sensitivity,
            "bootstrap95": [samples[124], samples[4874]]}


def exact_power(n: int, gains: float, losses: float, alpha: float, *, favorable_only: bool = False) -> float:
    """Integrate conditional exact McNemar rejection over binomial discordances."""
    rate = gains + losses
    if not rate:
        return 0.0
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
                gain_given_discordance ** b * (1 - gain_given_discordance) ** a
                + (0 if favorable_only else gain_given_discordance ** a * (1 - gain_given_discordance) ** b)
            )
    return power


# Binary alternatives specify discordance and favorable net gain.
# Token alternatives specify reductions in units of the paired delta SD.
POWER_ALTERNATIVES = {
    "H1-1": (0.15, 0.09),
    "H1-2": (0.05, 0.03),
    "H1-3": (0.25, 0.09),
    "H1-4": (None, 0.20),
    "H2-1": (0.15, 0.06),
    "H2-2": (0.05, 0.03),
    "H2-3": (0.25, 0.09),
    "H2-4": (None, 0.20),
}
POWER_ALPHAS = (0.0125, 0.05)


def _binary_power(n: int, discordance: float, gain: float, alpha: float) -> float:
    return exact_power(n, (discordance + gain) / 2, (discordance - gain) / 2,
                       alpha, favorable_only=True)


def _binary_mde(n: int, discordance: float, alpha: float) -> float | None:
    if _binary_power(n, discordance, discordance, alpha) < 0.8:
        return None
    low, high = 0.0, discordance
    for _ in range(24):
        mid = (low + high) / 2
        if _binary_power(n, discordance, mid, alpha) < 0.8:
            low = mid
        else:
            high = mid
    return high


def power_audit(n: int) -> dict[str, dict]:
    """Favorable-tail planning power at two-sided thresholds, conditional on full n."""
    normal = NormalDist()
    audit = {}
    for endpoint, (discordance, effect) in POWER_ALTERNATIVES.items():
        if discordance is None:
            critical = [normal.inv_cdf(1 - alpha / 2) for alpha in POWER_ALPHAS]
            scale = math.sqrt(n)
            audit[endpoint] = {
                "method": "normal_approximation_for_paired_mean",
                "mean_reduction_in_paired_sd": effect,
                "power": [normal.cdf(scale * effect - z) for z in critical],
                "mde80": [(z + normal.inv_cdf(0.8)) / scale for z in critical],
            }
        else:
            audit[endpoint] = {
                "method": "exact_mcnemar_favorable_rejection",
                "discordance": discordance,
                "net_gain": effect,
                "pair_gain": (discordance + effect) / 2,
                "pair_loss": (discordance - effect) / 2,
                "power": [_binary_power(n, discordance, effect, alpha) for alpha in POWER_ALPHAS],
                "mde80": [_binary_mde(n, discordance, alpha) for alpha in POWER_ALPHAS],
            }
    return audit
