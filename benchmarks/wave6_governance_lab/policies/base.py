"""Policy base class and shared context."""

from __future__ import annotations

import random

from ..fence import COST_W
from ..gates import ALL, BITS
from ..substrate import N_REPLICAS


class Ctx:
    """Read-only run context handed to every policy."""

    def __init__(self, sub: dict, xi: float, seed: int, key: str):
        self.replica_cost = sub["replica_cost"]
        self.replica_model = sub["replica_model"]
        self.replica_family = sub["replica_family"]
        self.esc_cost = sub["esc_cost"]
        self.xi = xi
        self.rng = random.Random(f"policy|{key}|{seed}")
        self.cost = [sum(self.replica_cost[r] for r in BITS[m]) for m in range(1 << N_REPLICAS)]
        self.max_cost = self.cost[ALL]

    def gate_loss(self, decision: tuple, y: int) -> float:
        v, _s, _src, mask = decision
        return (1.0 if v != y else 0.0) + COST_W * self.cost[mask] / self.max_cost


class Policy:
    key = "base"
    name = "base"
    group = "?"
    fenced = True
    uses_skip = False
    alpha_by_cue: dict | None = None

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        # Audited per-replica correctness (blind-audit labels only; uniform xi, so the plain mean is unbiased).
        self.ok = [1.0] * N_REPLICAS
        self.nn = [2.0] * N_REPLICAS

    def rep(self, r: int) -> float:
        return self.ok[r] / self.nn[r]

    def learn_reps(self, P, y: int) -> None:
        votes = P[2]
        for r in range(N_REPLICAS):
            self.nn[r] += 1.0
            if votes[r] == y:
                self.ok[r] += 1.0

    def decide(self, t: int, P: tuple, strain: bool):  # pragma: no cover - interface
        raise NotImplementedError

    def learn(self, t: int, P: tuple, y: int, w: float) -> None:
        self.learn_reps(P, y)

    def skip(self, P: tuple) -> None:
        """Called on every unaudited round when ``uses_skip`` (DR mean term for e-processes)."""

    def describe(self) -> dict:
        return {"key": self.key, "name": self.name, "group": self.group, "fenced": self.fenced}
