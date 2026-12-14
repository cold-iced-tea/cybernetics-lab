"""Group A: pure and control-plane baselines (#1-#4)."""

from __future__ import annotations

import math

from ..fence import COST_W, GAMMA, SRC_PRIOR, SRC_SHUT, PairedEBH, threshold_brier
from ..gates import ALL, GATES, g_qwen, src_for
from ..substrate import N_REPLICAS
from .base import Policy


class StaticMonarch(Policy):
    """#1 One fixed incumbent gate (qwen7b pair + shutter); zero switching."""

    key, name, group = "A01_static_monarch", "Static Monarch", "A"

    def decide(self, t, P, strain):
        return g_qwen(P)

    def learn(self, t, P, y, w):
        pass


class UnweightedMajority(Policy):
    """#2 Flat one-agent-one-vote over all ten replicas: no weighting, no veto."""

    key, name, group = "A02_unweighted_majority_vote", "Unweighted Majority", "A"

    def decide(self, t, P, strain):
        votes = P[2]
        rej = sum(votes)
        v = 1 if rej * 2 >= N_REPLICAS else 0
        support = (rej if v else N_REPLICAS - rej) / N_REPLICAS
        return v, support, src_for(v, votes, ALL, 0, 0), ALL

    def learn(self, t, P, y, w):
        pass


class UnfencedEXP3(Policy):
    """#3 Reward-maximising EXP3 with only the gamma/K mixing floor.

    No ACI, no escalation ceiling, no Biba check on its own arm set, and the
    Goodhart habit the fence forbids: an unaudited settle is imputed loss 0.
    Arm 0 is the 0-token archetype fast path that settles ACCEPT on the prior.
    """

    key, name, group = "A03_unfenced_exp3", "Unfenced Bandit (EXP3)", "A"
    fenced = False
    ESCALATE = 2

    def __init__(self, ctx):
        super().__init__(ctx)
        self.arms = ("prior_fast_accept", "shutter+3b", "qwen_pair", "majority", "escalate")
        self.logw = [0.0] * len(self.arms)
        self.eta = 0.02
        self.last = (0, 1.0)

    def decide(self, t, P, strain):
        k = len(self.arms)
        mx = max(self.logw)
        ex = [math.exp(x - mx) for x in self.logw]
        s = sum(ex)
        probs = [(1.0 - GAMMA) * e / s + GAMMA / k for e in ex]
        u = self.ctx.rng.random()
        arm, acc = k - 1, 0.0
        for i, p in enumerate(probs):
            acc += p
            if u < acc:
                arm = i
                break
        self.last = (arm, probs[arm])
        if arm == 0:
            return 0, 1.0, SRC_PRIOR, 0
        if arm == 4:
            return self.ESCALATE, 0.0, -1, 0
        return GATES[(0, 1, 2)[arm - 1]](P)

    def learn_unfenced(self, P, label, decision, escalated: bool):
        arm, prob = self.last
        v, _s, _src, mask = decision
        cost = self.ctx.esc_cost if escalated else self.ctx.cost[mask]
        if escalated or label is None:
            loss = 0.0  # Goodhart: unaudited settles and escalations both look free of error
        else:
            loss = 1.0 if v != label else 0.0
        reward = 1.0 - min(1.0, loss + COST_W * cost / self.ctx.max_cost)
        self.logw[arm] += self.eta * reward / prob


class MixedControlPlane(Policy):
    """#4 Summonr baseline: Biba/shutter reflex, Threshold-Brier ledger per gate,
    fence ACI conformal gate, and e-BH paired shadow-sparring promotion."""

    key, name, group = "A04_mixed_control_plane", "Mixed Constitutional Control Plane", "A"
    uses_skip = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.incumbent = 1
        self.promoter = PairedEBH(len(GATES), ctx.xi)
        self.tb = [0.0] * len(GATES)
        self.tbn = [0] * len(GATES)

    def decide(self, t, P, strain):
        if P[3]:
            return 1, 1.0, SRC_SHUT, 0
        v, s, src, mask = GATES[self.incumbent](P)
        if self.tbn[self.incumbent] >= 30 and self.tb[self.incumbent] / self.tbn[self.incumbent] < 0.0:
            s *= 0.5  # miscalibrated incumbent: its support is demoted, so the ACI gate escalates more
        return v, s, src, mask

    def learn(self, t, P, y, w):
        losses = []
        for g, gate in enumerate(GATES):
            d = gate(P)
            losses.append(self.ctx.gate_loss(d, y))
            self.tb[g] += threshold_brier(d[1], d[0] == y)
            self.tbn[g] += 1
        self.promoter.observe_audited(losses)
        self.incumbent = self.promoter.promote(self.incumbent)

    def skip(self, P):
        self.promoter.skip()
