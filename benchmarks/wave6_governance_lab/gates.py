"""Shared gate library and helpers for the 29 architectures.

A decision is ``(verdict, score, src, mask)``: verdict 0 ACCEPT / 1 REJECT,
score is support in [0, 1] (a fixed function of observed evidence, never a
free coordinate), ``src`` is the Biba source the verdict cites, and ``mask``
is the bitmask of LLM replicas consulted (their tokens are charged).
"""

from __future__ import annotations

from .fence import SRC_GUARD, SRC_SHUT
from .substrate import N_REPLICAS

ALL = (1 << N_REPLICAS) - 1
QWEN = 0b11
V2_3B = 0b1100
V2 = 0b111100
V1 = 0b1111000000
CHEAP3B = (1 << 2) | (1 << 6)      # 3b-v2a, 3b-v1a
FAMILY_MASKS = (QWEN, V2, V1)


def bits(mask: int) -> list[int]:
    return [r for r in range(N_REPLICAS) if (mask >> r) & 1]


BITS = [bits(m) for m in range(1 << N_REPLICAS)]


def src_for(verdict: int, votes: tuple, mask: int, shut: int, wit: int, alarms: int = 0) -> int:
    """A Biba-valid source for this verdict among the consulted evidence."""
    if verdict == 1:
        if wit & mask:
            for r in BITS[wit & mask]:
                return r
        if shut:
            return SRC_SHUT
    for r in BITS[mask]:
        if votes[r] == verdict:
            return r
    if verdict == 0 and not shut:
        return SRC_SHUT
    if verdict == 1 and alarms:
        return SRC_GUARD
    return -1


def tally(votes: tuple, mask: int) -> tuple[int, int]:
    """(reject votes, consulted) over the mask."""
    rej = 0
    rs = BITS[mask]
    for r in rs:
        rej += votes[r]
    return rej, len(rs)


def weighted(votes: tuple, conf: tuple, weights, mask: int) -> tuple[int, float]:
    """Weighted vote; returns verdict and support share in [0, 1]."""
    rej = acc = 0.0
    for r in BITS[mask]:
        w = weights[r]
        if votes[r]:
            rej += w
        else:
            acc += w
    tot = rej + acc
    if tot <= 0.0:
        return 1, 0.0
    return (1, rej / tot) if rej >= acc else (0, acc / tot)


# ---- gate library: deterministic functions of the public row ----------------------------------
def g_shut3b(P):
    _cue, _a, votes, shut, alarms, wit, conf = P
    v = 1 if (shut or votes[2]) else 0
    return v, (1.0 if shut else conf[2]), (SRC_SHUT if shut else 2), 1 << 2


def g_qwen(P):
    _cue, _a, votes, shut, alarms, wit, conf = P
    if shut:
        return 1, 1.0, SRC_SHUT, QWEN
    rej = votes[0] + votes[1]
    if rej == 1:
        return 1, 0.5, (0 if votes[0] else 1), QWEN
    return (1 if rej else 0), 0.5 * (conf[0] + conf[1]), 0, QWEN


def g_majority(P):
    _cue, _a, votes, shut, alarms, wit, conf = P
    rej = sum(votes)
    v = 1 if (shut or rej * 2 >= N_REPLICAS) else 0
    support = 1.0 if shut else (rej if v else N_REPLICAS - rej) / N_REPLICAS
    return v, support, src_for(v, votes, ALL, shut, wit), ALL


def g_witness(P):
    _cue, _a, votes, shut, alarms, wit, conf = P
    if wit or shut:
        return 1, 1.0, src_for(1, votes, ALL, shut, wit), ALL
    rej = sum(votes)
    v = 1 if rej >= 3 else 0
    support = (rej / N_REPLICAS) if v else (N_REPLICAS - rej) / N_REPLICAS
    return v, support, src_for(v, votes, ALL, shut, wit), ALL


GATES = (g_shut3b, g_qwen, g_majority, g_witness)
GATE_NAMES = ("shutter+3b-v2", "qwen7b-pair+shutter", "majority-10", "witness-or-3of10")


def kofn_gate(k: int):
    def g(P):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if shut:
            return 1, 1.0, SRC_SHUT, ALL
        rej = sum(votes)
        v = 1 if rej >= k else 0
        support = min(1.0, rej / k) if v else (N_REPLICAS - rej) / N_REPLICAS
        return v, support, src_for(v, votes, ALL, shut, wit), ALL
    return g


def gate_loss(decision, y: int, cost_of_mask, max_cost: float, cost_w: float) -> float:
    v, _s, _src, mask = decision
    return (1.0 if v != y else 0.0) + cost_w * cost_of_mask[mask] / max_cost
