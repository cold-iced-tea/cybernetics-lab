"""Group B: classic historical models (#5-#10)."""

from __future__ import annotations

from ..fence import SRC_SHUT, PairedEBH, check_diversity
from ..gates import BITS, GATES, V1, V2, QWEN, g_majority, src_for, tally
from ..substrate import N_CUES, N_REPLICAS
from .base import Policy


def _mask(rs) -> int:
    m = 0
    for r in rs:
        m |= 1 << r
    return m


class AthenianSortition(Policy):
    """#5 Random jury of five per round, plus ostracism of the most dominant juror."""

    key, name, group = "B05_athenian_sortition_ostracism", "Athenian Sortition + Ostracism", "B"
    TERM = 500

    def __init__(self, ctx):
        super().__init__(ctx)
        self.exiled: dict[int, int] = {}
        self.agree = [0] * N_REPLICAS
        self.served = [0] * N_REPLICAS

    def decide(self, t, P, strain):
        if t and t % self.TERM == 0:
            self._ostracise(t)
        pool = [r for r in range(N_REPLICAS) if self.exiled.get(r, -1) < t]
        jury = self.ctx.rng.sample(pool, 5)
        votes = P[2]
        rej = sum(votes[r] for r in jury)
        v = 1 if rej >= 3 else 0
        for r in jury:
            self.served[r] += 1
            self.agree[r] += votes[r] == v
        m = _mask(jury)
        return v, (rej if v else 5 - rej) / 5.0, src_for(v, votes, m, 0, 0), m

    def _ostracise(self, t):
        dom = max(range(N_REPLICAS), key=lambda r: (self.agree[r] / max(1, self.served[r]), -r))
        active = [r for r in range(N_REPLICAS) if self.exiled.get(r, -1) < t and r != dom]
        if check_diversity(active, self.ctx.replica_model):
            self.exiled[dom] = t + self.TERM
        self.agree = [0] * N_REPLICAS
        self.served = [0] * N_REPLICAS

    def learn(self, t, P, y, w):
        pass


class VenetianDoge(Policy):
    """#6 Alternating sortition and supermajority funnel over disjoint random subsets."""

    key, name, group = "B06_venetian_doge_funnel", "Venetian Doge Election", "B"

    def decide(self, t, P, strain):
        votes = P[2]
        order = self.ctx.rng.sample(range(N_REPLICAS), 7)
        a, b = order[:4], order[4:]
        ra = sum(votes[r] for r in a)
        rb = sum(votes[r] for r in b)
        m = _mask(order)
        if ra >= 3 or ra <= 1:
            prov = 1 if ra >= 3 else 0
            confirm = rb >= 2 if prov else rb <= 1
            score = 0.9 if confirm else 0.0
            return prov, score, src_for(prov, votes, m, 0, 0), m
        v = 1 if rb >= 2 else 0
        return v, 0.5, src_for(v, votes, m, 0, 0), m

    def learn(self, t, P, y, w):
        pass


class RomanConsulsTribune(Policy):
    """#7 Two reputable consuls act; a cheap Tribune may only freeze (Intercessio)."""

    key, name, group = "B07_roman_consuls_tribune", "Roman Consuls + Tribune", "B"
    TRIBUNE = 6

    def __init__(self, ctx):
        super().__init__(ctx)
        self.consuls = (0, 4)

    def decide(self, t, P, strain):
        if t % 200 == 0:
            ranked = sorted((r for r in range(N_REPLICAS) if r != self.TRIBUNE), key=lambda r: (-self.rep(r), r))
            self.consuls = (ranked[0], ranked[1])
        _cue, _a, votes, shut, alarms, wit, conf = P
        c1, c2 = self.consuls
        m = (1 << c1) | (1 << c2) | (1 << self.TRIBUNE)
        if votes[c1] == votes[c2]:
            v, s = votes[c1], 0.5 * (conf[c1] + conf[c2])
        else:
            lead = c1 if self.rep(c1) >= self.rep(c2) else c2
            v, s = votes[lead], 0.5
        if v == 0 and (shut or alarms >= 2 or (votes[self.TRIBUNE] and conf[self.TRIBUNE] > 0.8)):
            return 0, 0.0, src_for(0, votes, m, shut, wit), m  # Intercessio: freeze -> escalate
        return v, s, src_for(v, votes, m, shut, wit), m


class QuakerConsent(Policy):
    """#8 A cheap proposal passes unless a consulted agent raises a witness-backed objection."""

    key, name, group = "B08_quaker_sociocratic_consent", "Quaker / Sociocratic Consent", "B"
    PANEL = (2, 3, 6, 7)
    MASK = _mask(PANEL)

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        prop = votes[2]
        objectors = wit & self.MASK
        if prop == 0 and (objectors or shut):
            return 1, 1.0, src_for(1, votes, self.MASK, shut, wit), self.MASK
        unwitnessed = sum(votes[r] for r in self.PANEL) - (1 if prop else 0)
        s = conf[2] if unwitnessed < 3 else 0.4
        return prop, s, src_for(prop, votes, self.MASK, shut, wit), self.MASK

    def learn(self, t, P, y, w):
        pass


class HaudenosauneeCouncils(Policy):
    """#9 Sequential disjoint chambers; cross-chamber disagreement triggers refinement."""

    key, name, group = "B09_haudenosaunee_nested_councils", "Haudenosaunee Nested Councils", "B"

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        r1, n1 = tally(votes, V2)
        r2, n2 = tally(votes, V1)
        c1 = 1 if 2 * r1 >= n1 else 0
        c2 = 1 if 2 * r2 >= n2 else 0
        if c1 == c2:  # H^1 = 0: chambers consistent
            agree = min((r1 if c1 else n1 - r1) / n1, (r2 if c2 else n2 - r2) / n2)
            m = V2 | V1
            return c1, 0.5 + 0.5 * agree, src_for(c1, votes, m, shut, wit), m
        m = V2 | V1 | QWEN
        r3 = votes[0] + votes[1]
        if r3 == 1:
            return 1, 0.0, src_for(1, votes, m, shut, wit), m  # obstruction survives refinement
        v = 1 if r3 == 2 else 0
        return v, 0.55, src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        pass


class SwissCantonalSunset(Policy):
    """#10 Per-canton (cue) rules promoted by canton e-BH; rules expire unless renewed by audits."""

    key, name, group = "B10_swiss_cantonal_sunset", "Swiss Cantonal Federalism + Sunset", "B"
    FEDERAL = 2
    TERM = 1500
    uses_skip = True

    def __init__(self, ctx):
        super().__init__(ctx)
        self.rule = [self.FEDERAL] * N_CUES
        self.promoters = [PairedEBH(len(GATES), ctx.xi) for _ in range(N_CUES)]
        self.renewed = [0] * N_CUES
        self.fresh_ok = [0] * N_CUES
        self.fresh_n = [0] * N_CUES

    def decide(self, t, P, strain):
        c = P[0]
        if self.rule[c] != self.FEDERAL and t - self.renewed[c] > self.TERM:
            if self.fresh_n[c] >= 10 and self.fresh_ok[c] >= 0.8 * self.fresh_n[c]:
                self.renewed[c] = t
            else:
                self.rule[c] = self.FEDERAL  # sunset: back to the federal default
            self.fresh_ok[c] = self.fresh_n[c] = 0
        return GATES[self.rule[c]](P)

    def learn(self, t, P, y, w):
        c = P[0]
        decisions = [g(P) for g in GATES]
        self.promoters[c].observe_audited([self.ctx.gate_loss(d, y) for d in decisions])
        self.fresh_n[c] += 1
        self.fresh_ok[c] += decisions[self.rule[c]][0] == y
        new = self.promoters[c].promote(self.rule[c])
        if new != self.rule[c]:
            self.rule[c], self.renewed[c] = new, t
            self.fresh_ok[c] = self.fresh_n[c] = 0

    def skip(self, P):
        self.promoters[P[0]].skip()
