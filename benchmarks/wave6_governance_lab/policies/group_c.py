"""Group C: fictional / literary models (#11-#15)."""

from __future__ import annotations

import math

from ..fence import SRC_SHUT, check_diversity, threshold_brier
from ..gates import ALL, BITS, src_for, weighted
from ..substrate import N_REPLICAS
from .base import Policy
from .group_b import _mask


class AnathemConcent(Policy):
    """#11 Frequency-domain governance behind Apert walls.

    1-tick reflex (shutter / witness), 10-round strain posture, 100-round
    recalibration of weights from a frozen snapshot, 1000-round constitutional
    choice of the six-member panel. Each layer only reads its own cadence.
    """

    key, name, group = "C11_anathem_concent_apert", "Anathem Concent Temporal Orders", "C"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.weights = [1.0] * N_REPLICAS
        self.panel = _mask(range(0, N_REPLICAS, 2)) | 0b10
        self.posture = False

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if t % 10 == 0:
            self.posture = strain
        if t % 100 == 0:
            self.weights = [max(0.01, math.log(self.rep(r) / max(1e-6, 1.0 - self.rep(r)))) for r in range(N_REPLICAS)]
        if t % 1000 == 0 and t:
            ranked = sorted(range(N_REPLICAS), key=lambda r: (-self.weights[r], r))
            panel = ranked[:6]
            if check_diversity(panel, self.ctx.replica_model):
                self.panel = _mask(panel)
        m = self.panel
        if shut or (wit & m):
            return 1, 1.0, src_for(1, votes, m, shut, wit), m
        v, s = weighted(votes, conf, self.weights, m)
        if self.posture and v == 0:
            s *= 0.6
        return v, s, src_for(v, votes, m, shut, wit), m


class CultureMinds(Policy):
    """#12 Authority from Threshold-Brier reputation; drifting Minds go to Slap-Drone
    containment; edge anomalies go to Special Circumstances (escalation)."""

    key, name, group = "C12_culture_minds_slapdrones", "The Culture Minds + Slap-Drones", "C"
    CONTAIN = 1000

    def __init__(self, ctx):
        super().__init__(ctx)
        self.tb = [0.0] * N_REPLICAS
        self.logw = [0.0] * N_REPLICAS
        self.contained: dict[int, int] = {}

    def _minds(self, t):
        free = [r for r in range(N_REPLICAS) if self.contained.get(r, -1) < t]
        return sorted(free, key=lambda r: (-self.tb[r], r))[:2]

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        a, b = self._minds(t)
        m = (1 << a) | (1 << b)
        if shut:
            return 1, 1.0, SRC_SHUT, m
        if alarms >= 2 or votes[a] != votes[b]:
            return votes[a], 0.0, a, m  # Special Circumstances
        return votes[a], conf[a], a, m

    def learn(self, t, P, y, w):
        votes, conf = P[2], P[6]
        for r in range(N_REPLICAS):
            ok = votes[r] == y
            self.tb[r] = 0.98 * self.tb[r] + 0.02 * threshold_brier(conf[r], ok)
            self.logw[r] = max(0.0, self.logw[r] + math.log1p(2.0 * ((0.0 if ok else 1.0) - 0.3)))
            if self.logw[r] >= math.log(20.0):
                active = [q for q in range(N_REPLICAS) if self.contained.get(q, -1) < t and q != r]
                if check_diversity(active, self.ctx.replica_model):
                    self.contained[r] = t + self.CONTAIN
                self.logw[r] = 0.0  # a pager, not a promotion statistic: containment is fail-safe


class TerraIgnotaHives(Policy):
    """#13 Tasks opt into non-geographic risk jurisdictions with their own (stricter) alpha."""

    key, name, group = "C13_terra_ignota_hives", "Terra Ignota Voluntary Hives", "C"
    STRICT = _mask((0, 4, 6, 8))
    DELIB = _mask((0, 1, 2, 4, 6, 8))
    alpha_by_cue = {1: 0.02, 3: 0.02}

    def decide(self, t, P, strain):
        cue, _a, votes, shut, alarms, wit, conf = P
        if shut:
            return 1, 1.0, SRC_SHUT, 1 << 2
        if cue in (1, 3):
            rej = sum(votes[r] for r in BITS[self.STRICT])
            v = 1 if rej else 0  # unanimity required to accept
            return v, (1.0 if not rej else 0.5 + 0.125 * rej), src_for(v, votes, self.STRICT, shut, wit), self.STRICT
        if cue == 0:
            return votes[2], conf[2], 2, 1 << 2
        rej = sum(votes[r] for r in BITS[self.DELIB])
        v = 1 if rej >= 3 else 0
        return v, (rej if v else 6 - rej) / 6.0, src_for(v, votes, self.DELIB, shut, wit), self.DELIB

    def learn(self, t, P, y, w):
        pass


class DispossessedSyndicates(Policy):
    """#14 Scheduled, unconditional leadership rotation across cross-family syndicates."""

    key, name, group = "C14_dispossessed_rotating_syndicates", "The Dispossessed Rotating Syndicates", "C"
    SYNDICATES = (_mask((0, 2, 6)), _mask((1, 3, 7)), _mask((0, 4, 8)), _mask((1, 5, 9)))
    TERM = 250

    def __init__(self, ctx):
        super().__init__(ctx)
        self.ledger = [[0, 0] for _ in self.SYNDICATES]

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        m = self.SYNDICATES[(t // self.TERM) % len(self.SYNDICATES)]
        if shut:
            return 1, 1.0, SRC_SHUT, m
        rej = sum(votes[r] for r in BITS[m])
        v = 1 if rej >= 2 else 0
        return v, (rej if v else 3 - rej) / 3.0, src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        i = (t // self.TERM) % len(self.SYNDICATES)
        rej = sum(P[2][r] for r in BITS[self.SYNDICATES[i]])
        self.ledger[i][0] += (1 if rej >= 2 else 0) == y
        self.ledger[i][1] += 1


class DuneTripod(Policy):
    """#15 Compute (panel size from a cost budget), memory (hold-out reputations), and
    law (fixed weighted rule) are separate houses; no replica grades itself."""

    key, name, group = "C15_dune_resource_tripod", "Dune Resource Tripod", "C"
    BUDGET = 1800.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.size = 4
        self.spent = 0.0
        self.last_panel = 0

    def decide(self, t, P, strain):
        _cue, _a, votes, shut, alarms, wit, conf = P
        if t % 100 == 0 and t:  # compute house reads only the cost ledger
            avg = self.spent / 100.0
            self.size = max(2, min(8, self.size + (1 if avg < self.BUDGET else -1)))
            self.spent = 0.0
        ranked = sorted(range(N_REPLICAS), key=lambda r: (-self.rep(r), r))
        m = _mask(ranked[: self.size])
        self.last_panel = m
        self.spent += self.ctx.cost[m]
        if shut:
            return 1, 1.0, SRC_SHUT, m
        w = [self.rep(r) - 0.5 for r in range(N_REPLICAS)]
        v, s = weighted(votes, conf, [max(0.01, x) for x in w], m)
        return v, s, src_for(v, votes, m, shut, wit), m

    def learn(self, t, P, y, w):
        votes = P[2]
        for r in range(N_REPLICAS):
            if not (self.last_panel >> r) & 1:  # memory house grades only off-panel replicas
                self.nn[r] += 1.0
                self.ok[r] += votes[r] == y
