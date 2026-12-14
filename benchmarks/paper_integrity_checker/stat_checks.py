"""Integer-granularity and exact p-value checks.

GRIM asks whether a reported mean is a rounding of ``integer_sum / n``.
GRIMMER asks the same question of a standard deviation, under either the
sample divisor ``n - 1`` or the population divisor ``n``. Statcheck
recomputes a two-sided Student t (and the r-to-t map), an upper-tail F, or
an upper-tail chi-square probability with the regularized incomplete beta
and gamma functions from the standard library.

A consistent rounded report is not flagged. An inequality such as
``p < 0.05`` is a decision reversal when the recomputed probability is on
the other side of 0.05.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math


ALPHA = Decimal("0.05")
GROSS_P_GAP = 0.05


def _decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"expected a real number, got {value!r}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("value must be finite")
    return Decimal(str(value))


def _quantize(value: Decimal, decimals: int) -> Decimal:
    quantum = Decimal(1).scaleb(-decimals)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def _require_positive_int(n, label: str = "n") -> int:
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return n


def _require_decimals(decimals: int) -> int:
    if isinstance(decimals, bool) or not isinstance(decimals, int) or decimals < 0 or decimals > 8:
        raise ValueError("decimals must be an integer in 0..8")
    return decimals


@dataclass(frozen=True)
class GrimResult:
    test: str
    consistent: bool
    mean: str
    n: int
    decimals: int
    candidate_sums: tuple[int, ...]

    def as_dict(self) -> dict:
        return {
            "test": self.test,
            "consistent": self.consistent,
            "mean": self.mean,
            "n": self.n,
            "decimals": self.decimals,
            "candidate_sums": list(self.candidate_sums),
        }


@dataclass(frozen=True)
class GrimmerResult:
    test: str
    consistent: bool
    mean: str
    sd: str
    n: int
    decimals: int
    divisor: int | None
    sum_of_squares: int | None
    candidate_sums: tuple[int, ...]

    def as_dict(self) -> dict:
        return {
            "test": self.test,
            "consistent": self.consistent,
            "mean": self.mean,
            "sd": self.sd,
            "n": self.n,
            "decimals": self.decimals,
            "divisor": self.divisor,
            "sum_of_squares": self.sum_of_squares,
            "candidate_sums": list(self.candidate_sums),
        }


@dataclass(frozen=True)
class StatcheckResult:
    test: str
    stat_type: str
    stat_val: float
    df1: float
    df2: float | None
    recomputed_p: float
    reported_p: float
    reported_op: str
    consistent: bool
    decision_reversal: bool
    gross_error: bool
    exact_significant: bool
    claimed_significant: bool | None

    def as_dict(self) -> dict:
        return {
            "test": self.test,
            "stat_type": self.stat_type,
            "stat_val": self.stat_val,
            "df1": self.df1,
            "df2": self.df2,
            "recomputed_p": self.recomputed_p,
            "reported_p": self.reported_p,
            "reported_op": self.reported_op,
            "consistent": self.consistent,
            "decision_reversal": self.decision_reversal,
            "gross_error": self.gross_error,
            "exact_significant": self.exact_significant,
            "claimed_significant": self.claimed_significant,
            "alpha": "0.05",
        }


def check_grim(mean, n, decimals: int = 2) -> GrimResult:
    """Return whether ``mean`` rounded to ``decimals`` can be ``sum(integers) / n``."""
    n = _require_positive_int(n)
    decimals = _require_decimals(decimals)
    reported = _quantize(_decimal(mean), decimals)
    scale = 10**decimals
    reported_scaled = int(reported * scale)
    # Half-up bin for a non-negative reported value: [M - half, M + half).
    # S / n lies in that bin iff S is in the integer range checked below,
    # and each survivor is confirmed by rounding ``S / n`` again.
    numer_lo = (2 * reported_scaled - 1) * n
    numer_hi = (2 * reported_scaled + 1) * n
    denom = 2 * scale
    if reported < 0:
        # Away-from-zero half-up mirrors the positive bin across zero.
        # Search a one-unit pad and keep only sums that actually round back.
        s_min = numer_hi // denom - 2
        s_max = (numer_lo + denom - 1) // denom + 2
    else:
        s_min = (numer_lo + denom - 1) // denom
        s_max = (numer_hi - 1) // denom
    matches = []
    if s_min <= s_max:
        for total in range(s_min, s_max + 1):
            if _quantize(Decimal(total) / Decimal(n), decimals) == reported:
                matches.append(total)
    return GrimResult(
        test="grim",
        consistent=bool(matches),
        mean=format(reported, "f"),
        n=n,
        decimals=decimals,
        candidate_sums=tuple(matches),
    )


def _most_uniform_sum_of_squares(total: int, n: int) -> int:
    """Minimum integer sum of squares for ``n`` integers that add to ``total``."""
    base = total // n  # floor, so the remainder is in 0..n-1 even if total < 0
    remainder = total - base * n
    return (n - remainder) * base * base + remainder * (base + 1) * (base + 1)


def _sd_solution(total: int, n: int, reported_sd: Decimal, decimals: int, dof: int):
    """Return an achievable sum of squares whose SD rounds to ``reported_sd``, or None."""
    if dof <= 0:
        return None
    minimum_q = _most_uniform_sum_of_squares(total, n)
    half = Decimal(1).scaleb(-decimals) / 2
    lower_sd = reported_sd - half
    upper_sd = reported_sd + half
    if upper_sd <= 0:
        return None
    if lower_sd < 0:
        lower_sd = Decimal(0)
    sum_sq_offset = Decimal(total * total) / Decimal(n)
    q_lo = lower_sd * lower_sd * dof + sum_sq_offset
    q_hi = upper_sd * upper_sd * dof + sum_sq_offset
    start = max(minimum_q, math.floor(q_lo) - 2)
    end = math.ceil(q_hi) + 2
    if (start - minimum_q) % 2 != 0:
        start += 1
    for sum_squares in range(start, end + 1, 2):
        numer = n * sum_squares - total * total
        if numer < 0:
            continue
        variance = (Decimal(numer) / Decimal(n)) / Decimal(dof)
        if variance < 0:
            continue
        rebuilt = _quantize(variance.sqrt(), decimals)
        if rebuilt == reported_sd:
            return sum_squares
    return None


def check_grimmer(sd, mean, n, decimals: int = 2) -> GrimmerResult:
    """Return whether ``sd`` is feasible for integer data with this rounded mean.

    Both the sample divisor ``n - 1`` and the population divisor ``n`` are
    accepted. A mean that already fails GRIM cannot have a feasible SD.
    """
    n = _require_positive_int(n)
    decimals = _require_decimals(decimals)
    grim = check_grim(mean, n, decimals)
    reported_sd = _quantize(_decimal(sd), decimals)
    if reported_sd < 0:
        raise ValueError("sd must be >= 0")
    if not grim.consistent or n < 1:
        return GrimmerResult(
            test="grimmer",
            consistent=False,
            mean=grim.mean,
            sd=format(reported_sd, "f"),
            n=n,
            decimals=decimals,
            divisor=None,
            sum_of_squares=None,
            candidate_sums=grim.candidate_sums,
        )
    for total in grim.candidate_sums:
        for dof in (n - 1, n):
            if dof <= 0:
                continue
            found = _sd_solution(total, n, reported_sd, decimals, dof)
            if found is not None:
                return GrimmerResult(
                    test="grimmer",
                    consistent=True,
                    mean=grim.mean,
                    sd=format(reported_sd, "f"),
                    n=n,
                    decimals=decimals,
                    divisor=dof,
                    sum_of_squares=found,
                    candidate_sums=grim.candidate_sums,
                )
    return GrimmerResult(
        test="grimmer",
        consistent=False,
        mean=grim.mean,
        sd=format(reported_sd, "f"),
        n=n,
        decimals=decimals,
        divisor=None,
        sum_of_squares=None,
        candidate_sums=grim.candidate_sums,
    )


# --- Distribution tails (Numerical Recipes continued fractions) -----------------------------


def _betacf(a: float, b: float, x: float) -> float:
    max_iter = 200
    eps = 3e-14
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta ``I_x(a, b)``."""
    if a <= 0.0 or b <= 0.0:
        raise ValueError("beta parameters must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(a * math.log(x) + b * math.log(1.0 - x) - log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def _gamma_series(a: float, x: float) -> float:
    """Lower regularized gamma ``P(a, x)`` by series. ``x`` is not large vs ``a``."""
    log_gamma = math.lgamma(a)
    ap = a
    total = 1.0 / a
    delta = total
    for _ in range(500):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * 3e-14:
            break
    return total * math.exp(-x + a * math.log(x) - log_gamma)


def _gamma_cf(a: float, x: float) -> float:
    """Upper regularized gamma ``Q(a, x)`` by continued fraction."""
    log_gamma = math.lgamma(a)
    b = x + 1.0 - a
    c = 1.0 / 1e-300
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-300:
            d = 1e-300
        c = b + an / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return math.exp(-x + a * math.log(x) - log_gamma) * h


def gamma_q(a: float, x: float) -> float:
    """Upper regularized gamma ``Q(a, x) = Gamma(a, x) / Gamma(a)``."""
    if a <= 0.0 or x < 0.0:
        raise ValueError("gamma arguments out of range")
    if x == 0.0:
        return 1.0
    if x < a + 1.0:
        return max(0.0, min(1.0, 1.0 - _gamma_series(a, x)))
    return max(0.0, min(1.0, _gamma_cf(a, x)))


def student_t_sf(stat: float, df: float) -> float:
    """Two-sided Student-t survival ``P(|T| >= |stat|)``."""
    if df <= 0.0:
        raise ValueError("t degrees of freedom must be positive")
    stat = abs(float(stat))
    if stat == 0.0:
        return 1.0
    x = df / (df + stat * stat)
    return regularized_incomplete_beta(df / 2.0, 0.5, x)


def f_sf(stat: float, df1: float, df2: float) -> float:
    """Upper-tail F survival ``P(F >= stat)``."""
    if df1 <= 0.0 or df2 <= 0.0:
        raise ValueError("F degrees of freedom must be positive")
    if stat < 0.0:
        raise ValueError("F statistic must be >= 0")
    if stat == 0.0:
        return 1.0
    x = df2 / (df2 + df1 * stat)
    return regularized_incomplete_beta(df2 / 2.0, df1 / 2.0, x)


def chi2_sf(stat: float, df: float) -> float:
    """Upper-tail chi-square survival ``P(X >= stat)``."""
    if df <= 0.0:
        raise ValueError("chi-square degrees of freedom must be positive")
    if stat < 0.0:
        raise ValueError("chi-square statistic must be >= 0")
    if stat == 0.0:
        return 1.0
    return gamma_q(df / 2.0, stat / 2.0)


def _r_to_t(correlation: float, df: float) -> float:
    if df <= 0.0:
        raise ValueError("correlation degrees of freedom must be positive")
    if not math.isfinite(correlation) or abs(correlation) >= 1.0:
        raise ValueError("correlation must be finite and strictly inside (-1, 1)")
    return correlation * math.sqrt(df / (1.0 - correlation * correlation))


def _recompute(stat_type: str, stat_val: float, df1: float, df2: float | None) -> float:
    kind = stat_type.strip().lower()
    if kind in {"t", "student_t"}:
        return student_t_sf(stat_val, df1)
    if kind == "f":
        if df2 is None:
            raise ValueError("F requires df2")
        return f_sf(stat_val, df1, df2)
    if kind in {"chi2", "chisq", "chi-square", "x2"}:
        return chi2_sf(stat_val, df1)
    if kind in {"r", "pearson", "correlation"}:
        return student_t_sf(_r_to_t(stat_val, df1), df1)
    raise ValueError(f"unknown stat_type {stat_type!r}")


def _reported_decimals(reported_p: float) -> int:
    exponent = _decimal(reported_p).as_tuple().exponent
    if isinstance(exponent, str):
        raise ValueError("reported p must be a finite decimal")
    if exponent >= 0:
        return 0
    return min(-exponent, 8)


def _claimed_significant(op: str, reported: Decimal) -> bool | None:
    """Whether the printed comparison decides significance at 0.05.

    ``None`` means the printed bound does not determine the 0.05 decision,
    for example ``p > 0.01``.
    """
    if op in {"=", "=="}:
        return reported < ALPHA
    if op == "<":
        return True if reported <= ALPHA else None
    if op == "<=":
        return True if reported <= ALPHA else None
    if op == ">":
        return False if reported >= ALPHA else None
    if op == ">=":
        return False if reported > ALPHA else None
    raise ValueError(f"unsupported reported_op {op!r}")


def _inequality_holds(op: str, exact: float, reported: float) -> bool:
    slack = 1e-12
    if op == "<":
        return exact < reported + slack
    if op == "<=":
        return exact <= reported + slack
    if op == ">":
        return exact > reported - slack
    if op == ">=":
        return exact >= reported - slack
    raise ValueError(op)


def check_statcheck(stat_type, stat_val, df1, df2, reported_p, reported_op: str = "=") -> StatcheckResult:
    """Recompute a p-value and compare it with the reported comparison.

    Equality uses half-up rounding at the number of decimals in ``reported_p``.
    ``decision_reversal`` is true when that reported comparison and the
    recomputed probability disagree about the 0.05 threshold.
    """
    kind = str(stat_type).strip().lower()
    stat = float(stat_val)
    d1 = float(df1)
    d2 = None if df2 is None else float(df2)
    if not math.isfinite(stat) or not math.isfinite(d1) or (d2 is not None and not math.isfinite(d2)):
        raise ValueError("statistic and degrees of freedom must be finite")
    reported = float(reported_p)
    if not math.isfinite(reported) or reported < 0.0 or reported > 1.0:
        raise ValueError("reported_p must be finite and inside [0, 1]")
    op = str(reported_op).strip()
    exact = _recompute(kind, stat, d1, d2)
    exact = max(0.0, min(1.0, float(exact)))
    decimals = _reported_decimals(reported)
    reported_q = _quantize(_decimal(reported), decimals)
    exact_q = _quantize(_decimal(exact), decimals)
    if op in {"=", "=="}:
        consistent = exact_q == reported_q
        exact_sig = exact_q < ALPHA
        claimed = reported_q < ALPHA
        decision_reversal = exact_sig != claimed
    else:
        consistent = _inequality_holds(op, exact, reported)
        exact_sig = exact < 0.05
        claimed = _claimed_significant(op, _decimal(reported))
        decision_reversal = claimed is not None and exact_sig != claimed
    gross = (not consistent) and abs(exact - reported) >= GROSS_P_GAP
    return StatcheckResult(
        test="statcheck",
        stat_type=kind,
        stat_val=stat,
        df1=d1,
        df2=d2,
        recomputed_p=exact,
        reported_p=reported,
        reported_op=op,
        consistent=consistent,
        decision_reversal=decision_reversal,
        gross_error=gross,
        exact_significant=exact_sig,
        claimed_significant=claimed,
    )
