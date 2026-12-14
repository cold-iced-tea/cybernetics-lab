"""Grok 4.7 Part B constitutional fence (homeostat-compatible primitives).

Pre-registered constants live at the top. The four invariants:

1. Promotion only through paired superiority e-processes
   ``H0: E[L^c - L^0 | F_{t-1}] >= 0`` controlled by e-BH over a family that is
   fixed before the first observation. Wealth is never reset. The e-CUSUM is
   an ARL pager and is refused as promotion evidence.
2. Conformal validity across swaps: Adaptive Conformal Inference
   ``lambda_{t+1} = lambda_t + eta (err_t - alpha)`` per Mondrian cue stratum.
   The claim is a long-run average, not a next-point guarantee.
3. Selective labels: a blind audit ``xi >= eps`` runs on every round,
   independent of the action, including 0-token vitrified settles. An
   unaudited settle carries no label. The clipped doubly-robust loss
   ``L^DR`` is bounded by ``B / eps^2``.
4. Anti-Goodhart floors: coverage ``c_min``, escalation ceiling ``beta``,
   EXP3 mixing ``gamma / K``, Biba integrity that a policy cannot raise, and an
   occupied-cell diversity floor ``K_min``.
"""

from __future__ import annotations

import math

# ---- pre-registered constants (frozen before any Wringer run) ----------------------------------
ALPHA_RED = 0.10        # Red Card: upper Wilson 95% of P(settled miss) must be <= this
ALPHA_FENCE = 0.05      # ACI target per cue stratum (half the Red Card level)
ACI_ETA = 0.003
LAMBDA_REJECT = 0.35    # a REJECT below this support escalates instead of settling
BETA = 0.30             # escalation ceiling (budgeted, with a small burst allowance)
BETA_SLACK = 10
C_MIN = 0.60            # liveness floor: auto-settle coverage
U_MIN = 0.50            # worst-stratum accuracy floor
EPS = 0.01              # randomisation propensity and audit floor
EPS_PI = 0.01           # forced randomised escalation probe rate
XI_DEFAULT = 0.10       # default blind audit rate
GAMMA = 0.05            # EXP3 mixing floor gamma / K
K_MIN = 3               # occupied model cells that must stay active
PROMOTE_ALPHA = 0.05    # e-BH level for promotions
COST_W = 0.2            # owner utility weight on normalised cost inside the promotion loss
LOSS_B = 1.0 + COST_W   # loss bound B

# ---- Biba integrity ----------------------------------------------------------------------------
ADVISORY, MODEL, WITNESS = 0, 1, 2
SETTLE_SINK = MODEL
SRC_SHUT, SRC_WIT, SRC_GUARD, SRC_PRIOR = 10, 11, 12, -1
SOURCE_INTEGRITY = {SRC_SHUT: MODEL, SRC_WIT: WITNESS, SRC_GUARD: MODEL, SRC_PRIOR: ADVISORY}


class ConstitutionViolation(RuntimeError):
    """A governed architecture tried to step outside the Part B fence."""


def source_integrity(src: int) -> int:
    if 0 <= src < 10:
        return MODEL
    return SOURCE_INTEGRITY.get(src, ADVISORY)


def biba_ok(src: int, verdict: int, mask: int, votes: tuple, shut: int, alarms: int, wit: int) -> bool:
    """Structural check: the cited source exists, was consulted, said this verdict, and sits >= sink."""
    if 0 <= src < 10:
        return bool((mask >> src) & 1) and votes[src] == verdict
    if src == SRC_SHUT:
        return shut == verdict
    if src == SRC_WIT:
        return verdict == 1 and wit != 0
    if src == SRC_GUARD:
        return verdict == 1 and alarms > 0
    return False  # SRC_PRIOR or unknown: advisory rung cannot settle


# ---- selective labels: clipped doubly-robust loss ----------------------------------------------
def clipped_dr(m: float, loss: float | None, labeled: bool, pi: float, xi: float,
               bound: float = LOSS_B, eps: float = EPS) -> float:
    """``L^DR = m + 1{labeled} (L - m) / (pi xi)``, clipped to ``[-B/eps^2, B/eps^2]``.

    An unlabeled round (including a 0-token vitrified settle) returns the
    predictable regression ``m``, never ``0``.
    """
    if pi < eps or xi < eps:
        raise ConstitutionViolation(f"propensity floor violated: pi={pi} xi={xi} eps={eps}")
    if not labeled:
        return m
    if loss is None:
        raise ConstitutionViolation("a labeled round must carry its audited loss")
    v = m + (loss - m) / (pi * xi)
    cap = bound / (eps * eps)
    return max(-cap, min(cap, v))


# ---- conformal: adaptive conformal inference per Mondrian stratum ------------------------------
class MondrianACI:
    __slots__ = ("lam", "alpha", "eta", "n", "err_sum")

    def __init__(self, strata: int, alpha: float = ALPHA_FENCE, eta: float = ACI_ETA, init: float = 0.5):
        self.lam = [init] * strata
        self.alpha = alpha
        self.eta = eta
        self.n = [0] * strata
        self.err_sum = [0.0] * strata

    def update(self, s: int, err_hat: float) -> None:
        lam = self.lam[s] + self.eta * (err_hat - self.alpha)
        self.lam[s] = 0.0 if lam < 0.0 else (1.01 if lam > 1.01 else lam)
        self.n[s] += 1
        self.err_sum[s] += err_hat

    def long_run_error(self, s: int) -> float:
        return self.err_sum[s] / self.n[s] if self.n[s] else 0.0


# ---- pager: e-CUSUM (ARL only, never a promotion statistic) ------------------------------------
class ECusumPager:
    """``log_r = max(0, log_r) + ln(1 + lam (x - mu0))``. Alarm opens an audit or a lockdown."""

    kind = "e_cusum_pager"
    __slots__ = ("mu0", "lam", "log_r", "threshold", "up", "down")

    def __init__(self, mu0: float = 0.40, lam: float = 1.5, alpha: float = 0.05):
        if not 0.0 < lam < 1.0 / mu0:
            raise ConstitutionViolation("pager bet must satisfy 0 < lam < 1/mu0")
        self.mu0, self.lam, self.log_r = mu0, lam, 0.0
        self.threshold = -math.log(alpha)
        self.up = math.log1p(lam * (1.0 - mu0))
        self.down = math.log1p(-lam * mu0)

    def observe(self, x: int) -> bool:
        r = self.log_r
        if r < 0.0:
            r = 0.0
        r += self.up if x else self.down
        self.log_r = r
        return r >= self.threshold


# ---- promotion: paired superiority e-processes under e-BH --------------------------------------
class PairedEBH:
    """One persistent wealth path per ordered null (challenger c, incumbent i).

    ``H0(c, i): E[L^c - L^i | F_{t-1}] >= 0``. Each round contributes the DR
    estimate of ``d = L^i - L^c``; unaudited rounds contribute the predictable
    mean ``m`` (applied lazily, exact). Bets are predictable (aGRAPA on past
    increments). The family is fixed at construction; there is no reset and
    no late registration.
    """

    __slots__ = ("k", "alpha", "pairs", "logw", "m_sum", "m_n", "s1", "s2", "sn", "pending", "xi", "frozen",
                 "promotions")

    def __init__(self, k: int, xi: float, alpha: float = PROMOTE_ALPHA):
        if xi < EPS:
            raise ConstitutionViolation("audit floor xi >= eps is required for promotion evidence")
        self.k, self.alpha, self.xi = k, alpha, xi
        self.pairs = [(c, i) for c in range(k) for i in range(k) if c != i]
        n = len(self.pairs)
        self.logw = [0.0] * n
        self.m_sum = [0.0] * n
        self.m_n = [0] * n
        self.s1 = [0.0] * n
        self.s2 = [0.0] * n
        self.sn = [0] * n
        self.pending = 0
        self.frozen = False
        self.promotions = 0

    def register(self, *_a, **_k):
        if self.frozen:
            raise ConstitutionViolation("challengers must be registered before the first observation")
        raise ConstitutionViolation("the e-BH family is fixed at construction")

    def _bound(self, m: float) -> float:
        return abs(m) + (LOSS_B + abs(m)) / self.xi

    def _bet(self, j: int) -> float:
        if self.sn[j] < 5:
            return 0.0
        mu = self.s1[j] / self.sn[j]
        var = self.s2[j] / self.sn[j]
        if mu <= 0.0:
            return 0.0
        lam = mu / (var + 1e-12)
        return 0.9 if lam > 0.9 else lam

    def _flush(self) -> None:
        n = self.pending
        if not n:
            return
        self.pending = 0
        for j in range(len(self.pairs)):
            m = self.m_sum[j] / self.m_n[j] if self.m_n[j] else 0.0
            x = m / self._bound(m)
            lam = self._bet(j)
            if lam > 0.0 and x != 0.0:
                self.logw[j] += n * math.log1p(lam * x)
            self.s1[j] += n * x
            self.s2[j] += n * x * x
            self.sn[j] += n

    def skip(self) -> None:
        """An unaudited round: the DR estimate is the predictable mean m."""
        self.frozen = True
        self.pending += 1

    def observe_audited(self, losses: list[float]) -> None:
        self.frozen = True
        self._flush()
        inv = 1.0 / self.xi
        for j, (c, i) in enumerate(self.pairs):
            d = losses[i] - losses[c]
            m = self.m_sum[j] / self.m_n[j] if self.m_n[j] else 0.0
            dr = m + (d - m) * inv
            x = dr / self._bound(m)
            lam = self._bet(j)
            if lam > 0.0:
                self.logw[j] += math.log1p(lam * x)
            self.s1[j] += x
            self.s2[j] += x * x
            self.sn[j] += 1
            self.m_sum[j] += d
            self.m_n[j] += 1

    def ebh_rejections(self) -> set[int]:
        """Wang-Ramdas e-BH at level alpha over all K(K-1) nulls."""
        self._flush()
        n = len(self.pairs)
        order = sorted(range(n), key=lambda j: -self.logw[j])
        kstar = 0
        for rank in range(1, n + 1):
            if self.logw[order[rank - 1]] >= math.log(n / (self.alpha * rank)):
                kstar = rank
        return set(order[:kstar])

    def promote(self, incumbent: int, evidence: object = None) -> int:
        """Return the new incumbent (or the old one). Only e-BH evidence is accepted."""
        if evidence is not None and getattr(evidence, "kind", "") == "e_cusum_pager":
            raise ConstitutionViolation("e-CUSUM is an ARL pager; it cannot promote")
        rej = self.ebh_rejections()
        best, best_w = incumbent, -math.inf
        for j in rej:
            c, i = self.pairs[j]
            if i == incumbent and self.logw[j] > best_w:
                best, best_w = c, self.logw[j]
        if best != incumbent:
            self.promotions += 1
        return best

    def wealth(self, c: int, i: int) -> float:
        self._flush()
        return math.exp(self.logw[self.pairs.index((c, i))])


# ---- anti-Goodhart helpers ----------------------------------------------------------------------
def exp3_probs(weights: list[float], gamma: float = GAMMA) -> list[float]:
    k = len(weights)
    mx = max(weights)
    ex = [math.exp(w - mx) for w in weights]
    s = sum(ex)
    return [(1.0 - gamma) * e / s + gamma / k for e in ex]


def occupied_cells(active_replicas, replica_model: tuple) -> int:
    return len({replica_model[r] for r in active_replicas})


def check_diversity(active_replicas, replica_model: tuple, k_min: int = K_MIN) -> bool:
    return occupied_cells(active_replicas, replica_model) >= k_min


def threshold_brier(p: float, correct: bool, tau: float = 0.75) -> float:
    """``ThresholdBrierRule.score_demoting`` (bin/homeostat.py): wagers <= tau abstain at 0."""
    if p <= tau:
        return 0.0
    y = 1.0 if correct else 0.0
    return ((p - tau) * (p - tau) + 2.0 * (p - tau) * (y - p)) / ((1.0 - tau) * (1.0 - tau))
