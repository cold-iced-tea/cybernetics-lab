"""Defeasible Archetype Priors: System-1.5 computational stereotyping, fenced.

* Biba law, ``Prior != Proof``: an archetype sits on the ADVISORY rung. It
  can only route (cheap fast path, normal path, or scrutiny). It never emits
  a verdict and never skips the evidence the fast path cites.
* Empirical Bayes individuation:
  ``theta_i = kappa/(kappa+n_i) mu_archetype + n_i/(kappa+n_i) ybar_i``.
* Anti-self-fulfilling prophecy: the fence's blind audit ``xi >= eps`` covers
  every archetype, the safest one included. Only blind-audit labels update
  either the archetype or the individual (escalation labels are selected and
  are not used).
* Mortality: each archetype carries a Threshold-Brier ledger and an
  e-process on ``H0: E[y] <= mu_frozen + delta``. An alarm, or a mean
  Threshold-Brier score below zero, kills the archetype back to the flat
  prior; it must re-crystallise from fresh audits.

``ColdStart`` is the ablation arm: the same individuation and routing, with a
flat ``mu = 0.5`` prior and no routing for an author with no audited record.
"""

from __future__ import annotations

import math

from .fence import ADVISORY, threshold_brier
from .substrate import N_CUES

R_LO = 0.08
R_HI = 0.35
KAPPA = 2.0
MIN_ARCHETYPE_N = 20
MORTALITY_DELTA = 0.10
MORTALITY_LAMBDA = 1.5
MORTALITY_ALPHA = 0.05
FAST, NORMAL, SCRUTINY = -1, 0, 1


class ColdStart:
    integrity = ADVISORY
    mode = "cold_start"

    def __init__(self):
        self.n: dict[int, int] = {}
        self.k: dict[int, int] = {}

    def theta(self, author: int, cue: int) -> float | None:
        n = self.n.get(author, 0)
        if n == 0:
            return None
        return (self.k.get(author, 0) + 0.5) / (n + 1.0)

    def route(self, author: int, cue: int) -> int:
        th = self.theta(author, cue)
        if th is None:
            return NORMAL
        return FAST if th <= R_LO else (SCRUTINY if th >= R_HI else NORMAL)

    def observe(self, author: int, cue: int, y: int) -> None:
        self.n[author] = self.n.get(author, 0) + 1
        self.k[author] = self.k.get(author, 0) + y


class DefeasibleArchetypes(ColdStart):
    mode = "defeasible_archetypes"

    def __init__(self, kappa: float = KAPPA):
        super().__init__()
        self.kappa = kappa
        self.cn = [0] * N_CUES
        self.ck = [0] * N_CUES
        self.frozen_mu: list[float | None] = [None] * N_CUES
        self.logw = [0.0] * N_CUES
        self.tb_sum = [0.0] * N_CUES
        self.tb_n = [0] * N_CUES
        self.deaths = [0] * N_CUES

    def mu(self, cue: int) -> float | None:
        if self.cn[cue] < MIN_ARCHETYPE_N:
            return None
        return (self.ck[cue] + 0.5) / (self.cn[cue] + 1.0)

    def theta(self, author: int, cue: int) -> float | None:
        mu = self.mu(cue)
        n = self.n.get(author, 0)
        if mu is None:
            return super().theta(author, cue)
        ybar = (self.k.get(author, 0) / n) if n else 0.0
        w = self.kappa / (self.kappa + n)
        return w * mu + (1.0 - w) * ybar

    def observe(self, author: int, cue: int, y: int) -> None:
        super().observe(author, cue, y)
        mu = self.mu(cue)
        if mu is not None:
            if self.frozen_mu[cue] is None:
                self.frozen_mu[cue] = mu
            mu0 = min(0.95, self.frozen_mu[cue] + MORTALITY_DELTA)
            lam = min(MORTALITY_LAMBDA, 0.99 / mu0)
            self.logw[cue] += math.log1p(lam * (y - mu0))
            p_pred = max(mu, 1.0 - mu)
            self.tb_sum[cue] += threshold_brier(p_pred, (mu >= 0.5) == bool(y))
            self.tb_n[cue] += 1
            dead = self.logw[cue] >= -math.log(MORTALITY_ALPHA)
            if self.tb_n[cue] >= 50 and self.tb_sum[cue] / self.tb_n[cue] < 0.0:
                dead = True
            if dead:
                self.kill(cue)
                return
        self.cn[cue] += 1
        self.ck[cue] += y

    def kill(self, cue: int) -> None:
        """Archetype mortality: decay to the flat prior and re-learn from fresh audits."""
        self.deaths[cue] += 1
        self.cn[cue] = 0
        self.ck[cue] = 0
        self.frozen_mu[cue] = None
        self.logw[cue] = 0.0
        self.tb_sum[cue] = 0.0
        self.tb_n[cue] = 0
