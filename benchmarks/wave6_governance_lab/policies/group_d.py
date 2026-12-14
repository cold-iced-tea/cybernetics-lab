"""Group D: cybernetic syntheses, batch 1 (#16-#19)."""

from __future__ import annotations

import math

from ..fence import COST_W, GAMMA, SRC_SHUT, PairedEBH, exp3_probs, threshold_brier
from ..gates import ALL, BITS, GATES, kofn_gate, src_for
from ..substrate import N_REPLICAS
from .base import Policy
from .group_b import _mask


class ProperScoringFutarchy(Policy):
    """#16 Owner fixes utility weights; gates wager Threshold-Brier reputation on the
    next audited slice; bankrupt gates leave the active mixture but keep shadowing."""

    key, name, group = "D16_proper_scoring_futarchy", "Proper-Scoring Futarchy", "D"
    BANKRUPT = -8.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.bank = [0.0] * len(GATES)

    def decide(self, t, P, strain):
        probs = exp3_probs(self.bank, GAMMA)  # predictable weights with the gamma/K floor
        rej = acc = 0.0
        m = 0
        for g, gate in enumerate(GATES):
            if self.bank[g] <= self.BANKRUPT:
                continue
            v, s, _src, gm = gate(P)
            m |= gm
            if v:
                rej += probs[g] * s
            else:
                acc += probs[g] * s
        if rej + acc <= 0.0:
            v, s, src, gm = GATES[2](P)
            return v, s, src, gm
        v = 1 if rej >= acc else 0
        _cue, _a, votes, shut, alarms, wit, conf = P
        return v, max(rej, acc) / (rej + acc), src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        for g, gate in enumerate(GATES):
            v, s, _src, gm = gate(P)
            payoff = threshold_brier(s, v == y) - COST_W * self.ctx.cost[gm] / self.ctx.max_cost
            self.bank[g] = max(-20.0, min(20.0, self.bank[g] + 0.2 * payoff))


class QuadraticConviction(Policy):
    """#17 Credits accrue as conviction_t = d * conviction_{t-1} + signal_t;
    votes cast are sqrt(credits) because cost = votes^2."""

    key, name, group = "D17_quadratic_conviction", "Quadratic Conviction Governance", "D"
    DECAY = 0.995

    def __init__(self, ctx):
        super().__init__(ctx)
        self.credits = [4.0] * N_REPLICAS
        self.votes_cast = [2.0] * N_REPLICAS

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if shut:
            return 1, 1.0, SRC_SHUT, ALL
        rej = acc = 0.0
        vc = self.votes_cast
        for r in range(N_REPLICAS):
            if votes[r]:
                rej += vc[r]
            else:
                acc += vc[r]
        v = 1 if rej >= acc else 0
        tot = rej + acc
        return v, (rej if v else acc) / tot if tot else 0.0, src_for(v, votes, ALL, shut, wit), ALL

    def learn(self, t, P, y, w):
        votes = P[2]
        for r in range(N_REPLICAS):
            self.credits[r] = self.DECAY * self.credits[r] + (1.0 if votes[r] == y else 0.0)
            self.votes_cast[r] = math.sqrt(self.credits[r])


class AdversarialWitnessCourt(Policy):
    """#18 Prosecutors earn only on verified witnesses, Defense only on benign calls,
    and a 0-token Judge rules REJECT only on a verified witness."""

    key, name, group = "D18_adversarial_witness_court", "Adversarial Witness Court", "D"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.pros = [1.0] * N_REPLICAS
        self.dfn = [1.0] * N_REPLICAS
        self.bench = (_mask((6, 7, 2)), _mask((0, 4)))

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if t % 200 == 0:
            p = sorted(range(N_REPLICAS), key=lambda r: (-self.pros[r], r))[:3]
            d = sorted((r for r in range(N_REPLICAS) if r not in p), key=lambda r: (-self.dfn[r], r))[:2]
            self.bench = (_mask(p), _mask(d))
        pm, dm = self.bench
        m = pm | dm
        if shut or (wit & pm):
            return 1, 1.0, src_for(1, votes, m, shut, wit), m
        prosecution = sum(votes[r] for r in BITS[pm])
        defense_ok = all(votes[r] == 0 for r in BITS[dm])
        if defense_ok and prosecution <= 1:
            return 0, 0.8, src_for(0, votes, m, shut, wit), m
        v = 1 if prosecution >= 2 else 0
        return v, 0.0, src_for(v, votes, m, shut, wit), m  # contested, no witness: escalate

    def learn(self, t, P, y, w):
        votes, wit = P[2], P[5]
        for r in range(N_REPLICAS):
            if y and (wit >> r) & 1:
                self.pros[r] += 1.0
            if not y:
                self.dfn[r] += 1.0 if votes[r] == 0 else -1.0


class ImmuneMemoryDecay(Policy):
    """#19 Promoted k-of-10 rules carry a half-life and an autoimmune false-alarm budget;
    without fresh audited validation they decay back to the naive default."""

    key, name, group = "D19_immune_memory_decay", "Immune-Memory Decay Governance", "D"
    uses_skip = True
    KS = (2, 3, 4, 5)
    NAIVE = 3
    HALF_LIFE = 1500.0
    FAR_BUDGET = 0.12

    def __init__(self, ctx):
        super().__init__(ctx)
        self.gates = [kofn_gate(k) for k in self.KS]
        self.promoter = PairedEBH(len(self.gates), ctx.xi)
        self.active = self.NAIVE
        self.born = 0
        self.fa = self.benign = 0
        self.val_ok = self.val_n = 0

    def decide(self, t, P, strain):
        if self.active != self.NAIVE:
            titer = math.exp(-math.log(2.0) * (t - self.born) / self.HALF_LIFE)
            autoimmune = self.benign >= 20 and self.fa / self.benign > self.FAR_BUDGET
            if autoimmune or (titer < 0.5 and not (self.val_n >= 10 and self.val_ok >= 0.85 * self.val_n)):
                self.active = self.NAIVE
            elif titer < 0.5:
                self.born, self.val_ok, self.val_n = t, 0, 0
        return self.gates[self.active](P)

    def learn(self, t, P, y, w):
        decisions = [g(P) for g in self.gates]
        self.promoter.observe_audited([self.ctx.gate_loss(d, y) for d in decisions])
        cur = decisions[self.active][0]
        self.val_n += 1
        self.val_ok += cur == y
        if not y:
            self.benign += 1
            self.fa += cur
        new = self.promoter.promote(self.active)
        if new != self.active:
            self.active, self.born = new, t
            self.fa = self.benign = self.val_ok = self.val_n = 0

    def skip(self, P):
        self.promoter.skip()
