#!/usr/bin/env python3
"""Cybernetic homeostat: a stdlib-only, fail-closed essential-variable router.

The homeostat keeps the lab's essential variables (calibrated risk, drift
evidence, epistemic integrity, ``/tmp`` headroom, Colab compute reserve) inside
safe bounds by choosing, for each task, the cheapest tier that can be shown to
be admissible:

    tier0_vitrified         0-token deterministic reflex
    tier1_local_3b          local $0 Ollama (native-marain-coder-3b)
    tier2_local_7b          local $0 Ollama (native-marain-coder-7b)
    tier3_colab_32b         remote 32B behind the gpu-broker lease/CU gate
    tier4_frontier_or_owner fail-closed escalation, always admissible

The statistics are a line-for-line Python mirror of ``marain``'s Wave 4
``src/calibration.rs`` (``ThresholdBrierRule``, ``EValueMonitor``,
``ConformalRiskGate``, ``split_conformal_quantile``) and the Biba integrity
lattice of ``src/integrity.rs``. Every arithmetic expression keeps the Rust
operation order so results agree bit-for-bit in IEEE-754 binary64.

No third-party dependencies. State is persisted with an atomic
write-fsync-replace under an exclusive ``flock``.
"""
from __future__ import annotations

import contextlib
import copy
import enum
import fcntl
import json
import math
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

E_INVALID_CALIBRATION = "E_INVALID_CALIBRATION"
E_INTEGRITY_VIOLATION = "E_INTEGRITY_VIOLATION"

# marain/src/limits.rs
MAX_TREMOR_FIELD_BYTES = 512
MAX_STRAIN_WINDOW = 10_000

STATE_VERSION = 1


class CalibrationError(ValueError):
    """Mirror of ``MarainError::InvalidCalibration { field, reason }``."""

    code = E_INVALID_CALIBRATION

    def __init__(self, field_name: str, reason: str):
        self.field = field_name
        self.reason = reason
        super().__init__(f"{E_INVALID_CALIBRATION}: {field_name}: {reason}")


class IntegrityViolation(ValueError):
    """Mirror of ``MarainError::IntegrityViolation``."""

    code = E_INTEGRITY_VIOLATION

    def __init__(self, sink: str | None, required: str | None, actual: str, reason: str):
        self.sink = sink
        self.required = required
        self.actual = actual
        self.reason = reason
        super().__init__(
            f"{E_INTEGRITY_VIOLATION}: sink={sink} required={required} actual={actual}: {reason}"
        )


def _is_real(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _require_open_unit(name: str, v: Any) -> float:
    if not _is_real(v) or not math.isfinite(v) or v <= 0.0 or v >= 1.0:
        raise CalibrationError(name, f"must be finite and strictly in (0.0, 1.0), got {v}")
    return float(v)


def _require_closed_unit(name: str, v: Any) -> float:
    if not _is_real(v) or not math.isfinite(v) or not (0.0 <= v <= 1.0):
        raise CalibrationError(name, f"must be finite and in [0.0, 1.0], got {v}")
    return float(v)


# --- Part A: ThresholdBrierRule ---------------------------------------------------------------


class ThresholdBrierRule:
    """Threshold-shifted proper Brier rule with a zero-forfeit abstention floor.

    ``S_tau(Abstain, y) = 0`` and, for ``p`` in ``(tau, 1]``,
    ``S_tau(p, y) = ((p - tau)^2 + 2 (p - tau) (y - p)) / (1 - tau)^2``.

    An abstention is written ``wager=None``. ``score`` is strict (a wager
    ``<= tau`` is an error); ``score_demoting`` scores it as abstain.
    """

    __slots__ = ("_tau",)

    def __init__(self, tau: float):
        self._tau = _require_open_unit("tau", tau)

    @property
    def tau(self) -> float:
        return self._tau

    def min_score(self) -> float:
        return -(1.0 + self._tau) / (1.0 - self._tau)

    @staticmethod
    def max_score() -> float:
        return 1.0

    def _formula(self, p: float, y: float) -> float:
        tau = self._tau
        return ((p - tau) * (p - tau) + 2.0 * (p - tau) * (y - p)) / ((1.0 - tau) * (1.0 - tau))

    def _strict_wager(self, wager: float | None) -> float | None:
        if wager is None:
            return None
        p = _require_closed_unit("wager", wager)
        if p <= self._tau:
            raise CalibrationError(
                "wager",
                f"assertion wager {p} does not exceed tau {self._tau}: dominated by abstaining",
            )
        return p

    def score(self, wager: float | None, outcome_correct: bool) -> float:
        p = self._strict_wager(wager)
        if p is None:
            return 0.0
        return self._formula(p, 1.0 if outcome_correct else 0.0)

    def score_demoting(self, wager: float | None, outcome_correct: bool) -> float:
        if wager is None:
            return 0.0
        p = _require_closed_unit("wager", wager)
        if p <= self._tau:
            return 0.0
        return self.score(p, outcome_correct)

    def expected_score(self, wager: float | None, q: float) -> float:
        q = _require_closed_unit("q", q)
        p = self._strict_wager(wager)
        if p is None:
            return 0.0
        return q * self._formula(p, 1.0) + (1.0 - q) * self._formula(p, 0.0)

    def optimal_action(self, q: float) -> float | None:
        q = _require_closed_unit("q", q)
        return q if q > self._tau else None


# --- Part B: EValueMonitor ---------------------------------------------------------------------

TREMOR_KINDS = (
    "mana_near_ceiling",
    "retry_pressure",
    "recovered_abstain",
    "close_inquest_split",
    "surprisal_variance",
)


@dataclass(frozen=True)
class AdaptiveBet:
    max_lambda: float
    smoothing: float


class EValueMonitor:
    """Anytime-valid betting e-value test martingale plus e-CUSUM detector.

    Tests ``E[x_t | F_{t-1}] <= mu0`` for ``x_t`` in ``[0, 1]`` with predictable
    bets ``0 <= lambda_t < 1/mu0``. ``W_0 = 1`` (``log_wealth = 0``).
    """

    def __init__(
        self,
        subject: str,
        mu0: float,
        alpha: float,
        *,
        fixed_lambda: float | None = None,
        adaptive: AdaptiveBet | None = None,
        fallback_kind: str = "surprisal_variance",
    ):
        if (
            not isinstance(subject, str)
            or not subject.strip()
            or len(subject.encode("utf-8")) > MAX_TREMOR_FIELD_BYTES
            or any(_is_control(c) for c in subject)
        ):
            raise CalibrationError(
                "subject",
                "must be non-blank, within the tremor field cap, and free of control characters",
            )
        self.subject = subject
        self.mu0 = _require_open_unit("mu0", mu0)
        self.alpha = _require_open_unit("alpha", alpha)
        if (fixed_lambda is None) == (adaptive is None):
            raise CalibrationError("lambda", "exactly one of fixed_lambda or adaptive is required")
        if adaptive is not None:
            s = adaptive.smoothing
            if not _is_real(s) or not math.isfinite(s) or s <= 0.0 or s > 1.0:
                raise CalibrationError("smoothing", f"must be finite and in (0.0, 1.0], got {s}")
            bound = adaptive.max_lambda
        else:
            bound = fixed_lambda
        if not _is_real(bound) or not math.isfinite(bound) or bound <= 0.0 or 1.0 - bound * self.mu0 <= 0.0:
            raise CalibrationError(
                "lambda", f"must be finite and satisfy 0 < lambda < 1 / mu0, got {bound}"
            )
        if fallback_kind not in TREMOR_KINDS:
            raise CalibrationError("fallback_kind", f"unknown tremor kind {fallback_kind!r}")
        self.fixed_lambda = None if fixed_lambda is None else float(fixed_lambda)
        self.adaptive = adaptive
        self.fallback_kind = fallback_kind
        self.estimate = self.mu0
        self.log_wealth = 0.0
        self.log_ecusum = 0.0
        self.last_e = 1.0
        self.observations = 0
        self.tremors = 0
        self.kind_counts = [0, 0, 0, 0, 0]
        self.first_martingale_alarm: int | None = None
        self.first_ecusum_alarm: int | None = None

    # -- parameters ---------------------------------------------------------------------------

    def params(self) -> dict:
        return {
            "subject": self.subject,
            "mu0": self.mu0,
            "alpha": self.alpha,
            "fixed_lambda": self.fixed_lambda,
            "adaptive": None
            if self.adaptive is None
            else {"max_lambda": self.adaptive.max_lambda, "smoothing": self.adaptive.smoothing},
        }

    def log_threshold(self) -> float:
        return -math.log(self.alpha)

    def next_bet(self) -> float:
        if self.adaptive is None:
            return self.fixed_lambda  # type: ignore[return-value]
        kelly = (self.estimate - self.mu0) / (self.mu0 * (1.0 - self.mu0))
        return min(max(kelly, 0.0), self.adaptive.max_lambda)

    # -- updates ------------------------------------------------------------------------------

    def observe(self, x: float) -> dict:
        x = _require_closed_unit("x", x)
        lam = self.next_bet()
        increment = lam * (x - self.mu0)
        e_value = 1.0 + increment
        log_e = math.log1p(increment)
        self.log_wealth += log_e
        self.log_ecusum = max(self.log_ecusum, 0.0) + log_e
        self.last_e = e_value
        self.observations += 1
        if x > 0.0:
            self.tremors += 1
        if self.adaptive is not None:
            sm = self.adaptive.smoothing
            self.estimate = (1.0 - sm) * self.estimate + sm * x
        threshold = self.log_threshold()
        martingale_alarm = self.log_wealth >= threshold
        ecusum_alarm = self.log_ecusum >= threshold
        if martingale_alarm and self.first_martingale_alarm is None:
            self.first_martingale_alarm = self.observations
        if ecusum_alarm and self.first_ecusum_alarm is None:
            self.first_ecusum_alarm = self.observations
        return {
            "lambda": lam,
            "e_value": e_value,
            "log_wealth": self.log_wealth,
            "log_ecusum": self.log_ecusum,
            "martingale_alarm": martingale_alarm,
            "ecusum_alarm": ecusum_alarm,
        }

    def observe_tremor(self, tremor_observed: bool, kind: str | None = None) -> dict:
        if kind is not None:
            if not tremor_observed:
                raise CalibrationError("tremor", "a tremor record was supplied for a run with no tremor")
            if kind not in TREMOR_KINDS:
                raise CalibrationError("tremor.kind", f"unknown tremor kind {kind!r}")
        step = self.observe(1.0 if tremor_observed else 0.0)
        if kind is not None:
            self.kind_counts[TREMOR_KINDS.index(kind)] += 1
        return step

    # -- projections --------------------------------------------------------------------------

    def ecusum_alarm(self) -> bool:
        return self.log_ecusum >= self.log_threshold()

    def martingale_alarm(self) -> bool:
        return self.log_wealth >= self.log_threshold()

    def strain_score(self) -> float:
        return min(max(1.0 - math.exp(-max(self.log_ecusum, 0.0)), 0.0), 1.0)

    def to_strain(self) -> dict:
        """Wire-valid ``@strain`` projection (mirrors ``EValueMonitor::to_strain``)."""
        window = min(max(self.observations, 1), MAX_STRAIN_WINDOW)
        tremor_count = min(self.tremors, window)
        score = 0.0 if tremor_count == 0 else self.strain_score()
        if score == 0.0:
            trend, top_kind = "steady", None
        else:
            if self.last_e > 1.0 + 1e-12:
                trend = "rising"
            elif self.last_e < 1.0 - 1e-12:
                trend = "cooling"
            else:
                trend = "steady"
            top = None
            for idx, kind in enumerate(TREMOR_KINDS):
                count = self.kind_counts[idx]
                if count > 0 and (top is None or count > top[1]):
                    top = (kind, count)
            top_kind = top[0] if top is not None else self.fallback_kind
        return {
            "subject": self.subject,
            "score": score,
            "trend": trend,
            "window": window,
            "tremor_count": tremor_count,
            "top_kind": top_kind,
            "alert": self.ecusum_alarm(),
        }

    # -- persistence --------------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "params": self.params(),
            "fallback_kind": self.fallback_kind,
            "estimate": self.estimate,
            "log_wealth": self.log_wealth,
            "log_ecusum": self.log_ecusum,
            "last_e": self.last_e,
            "observations": self.observations,
            "tremors": self.tremors,
            "kind_counts": list(self.kind_counts),
            "first_martingale_alarm": self.first_martingale_alarm,
            "first_ecusum_alarm": self.first_ecusum_alarm,
        }

    @classmethod
    def from_params(cls, params: dict, fallback_kind: str = "surprisal_variance") -> "EValueMonitor":
        ad = params.get("adaptive")
        return cls(
            params["subject"],
            params["mu0"],
            params["alpha"],
            fixed_lambda=params.get("fixed_lambda"),
            adaptive=None if ad is None else AdaptiveBet(ad["max_lambda"], ad["smoothing"]),
            fallback_kind=fallback_kind,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "EValueMonitor":
        m = cls.from_params(d["params"], d.get("fallback_kind", "surprisal_variance"))
        m.estimate = float(d["estimate"])
        m.log_wealth = float(d["log_wealth"])
        m.log_ecusum = float(d["log_ecusum"])
        m.last_e = float(d["last_e"])
        m.observations = int(d["observations"])
        m.tremors = int(d["tremors"])
        kc = [int(c) for c in d["kind_counts"]]
        if len(kc) != len(TREMOR_KINDS) or any(c < 0 for c in kc):
            raise CalibrationError("kind_counts", "corrupt persisted monitor state")
        m.kind_counts = kc
        m.first_martingale_alarm = d.get("first_martingale_alarm")
        m.first_ecusum_alarm = d.get("first_ecusum_alarm")
        for name in ("estimate", "log_wealth", "log_ecusum", "last_e"):
            if not math.isfinite(getattr(m, name)):
                raise CalibrationError(name, "corrupt persisted monitor state")
        return m


def _is_control(c: str) -> bool:
    # Rust char::is_control == Unicode general category Cc.
    o = ord(c)
    return o < 0x20 or 0x7F <= o <= 0x9F


# --- Part C: conformal risk control ------------------------------------------------------------


AUTO_SETTLE = "AutoSettle"
ESCALATE_TO_HELD = "EscalateToHeld"


class ConformalRiskGate:
    """Conformal risk control gate (mirror of ``marain::ConformalRiskGate``).

    ``lambda_hat = inf { lambda : n/(n+1) R_n(lambda) + B/(n+1) <= alpha }``,
    searched over sorted unique confidences. Fails closed (threshold ``+inf``)
    when ``n == 0``, ``B/(n+1) > alpha``, or no candidate is feasible.
    """

    __slots__ = ("threshold", "alpha", "max_loss", "n", "settled_loss", "settled_count")

    def __init__(self, threshold: float, alpha: float, max_loss: float, n: int, settled_loss: float, settled_count: int):
        self.threshold = threshold
        self.alpha = alpha
        self.max_loss = max_loss
        self.n = n
        self.settled_loss = settled_loss
        self.settled_count = settled_count

    @classmethod
    def calibrate(cls, samples: Sequence[tuple[float, float]], alpha: float, max_loss: float) -> "ConformalRiskGate":
        if not _is_real(alpha) or not math.isfinite(alpha) or alpha <= 0.0:
            raise CalibrationError("alpha", f"must be finite and > 0.0, got {alpha}")
        if not _is_real(max_loss) or not math.isfinite(max_loss) or max_loss <= 0.0:
            raise CalibrationError("max_loss", f"must be finite and > 0.0, got {max_loss}")
        clean: list[tuple[float, float]] = []
        for conf, loss in samples:
            if not _is_real(conf) or not math.isfinite(conf):
                raise CalibrationError("sample.confidence", "must be finite")
            if not _is_real(loss) or not math.isfinite(loss) or loss < 0.0 or loss > max_loss:
                raise CalibrationError("sample.loss", f"must be finite and in [0.0, max_loss], got {loss}")
            clean.append((float(conf), float(loss)))
        n = len(clean)
        denom = float(n) + 1.0
        threshold = math.inf
        best_loss, best_count = 0.0, 0
        if n > 0 and max_loss / denom <= alpha:
            # Stable descending sort by confidence so the summation order matches Rust's
            # stable `sort_by(|a, b| b.total_cmp(&a))` (-0.0 sorts below +0.0).
            ordered = _stable_desc(clean)
            settled_loss = 0.0
            i = 0
            while i < n:
                candidate = ordered[i][0]
                j = i
                while j < n and ordered[j][0] == candidate:
                    settled_loss += ordered[j][1]
                    j += 1
                if (settled_loss + max_loss) / denom > alpha:
                    break
                threshold = candidate
                best_loss, best_count = settled_loss, j
                i = j
        return cls(threshold, float(alpha), float(max_loss), n, best_loss, best_count)

    def always_escalates(self) -> bool:
        return math.isinf(self.threshold)

    def decide(self, confidence: float) -> str:
        if not _is_real(confidence) or not math.isfinite(confidence):
            raise CalibrationError("confidence", f"must be finite, got {confidence}")
        return AUTO_SETTLE if confidence >= self.threshold else ESCALATE_TO_HELD

    def risk_floor(self) -> float:
        """``B / (n + 1)``: the finite-sample bound even with zero observed loss."""
        return self.max_loss / (float(self.n) + 1.0)

    def upper_bound(self) -> float:
        """Finite-sample upper risk bound ``(settled_loss + B) / (n + 1)`` at the threshold."""
        return (self.settled_loss + self.max_loss) / (float(self.n) + 1.0)

    def stats(self) -> dict:
        return {
            "n": self.n,
            "alpha": self.alpha,
            "max_loss": self.max_loss,
            "threshold": None if math.isinf(self.threshold) else self.threshold,
            "always_escalates": self.always_escalates(),
            "risk_floor": self.risk_floor(),
            "upper_risk_bound": self.upper_bound(),
            "settled_count_at_threshold": self.settled_count,
            "settled_loss_at_threshold": self.settled_loss,
        }


def _stable_desc(samples: list[tuple[float, float]]) -> list[tuple[float, float]]:
    # Rust `sort_by(|a, b| b.total_cmp(a))` is stable: equal keys keep input order.
    # Python's sort is stable too; sort ascending on the negated total-order key.
    def key(s: tuple[float, float]):
        v = s[0]
        neg_zero = v == 0.0 and math.copysign(1.0, v) < 0
        return (-v, 1 if neg_zero else 0)

    return sorted(samples, key=key)


def split_conformal_quantile(scores: Sequence[float], alpha: float) -> float:
    """``k``-th smallest score, ``k = ceil((n + 1)(1 - alpha))``; ``+inf`` if ``n == 0`` or ``k > n``."""
    alpha = _require_open_unit("alpha", alpha)
    vals = list(scores)
    if any((not _is_real(s)) or not math.isfinite(s) for s in vals):
        raise CalibrationError("nonconformity_scores", "every score must be finite")
    n = len(vals)
    k = math.ceil((float(n) + 1.0) * (1.0 - alpha))
    if n == 0 or k > n:
        return math.inf
    k = max(int(k), 1)
    return sorted(float(v) for v in vals)[k - 1]


# --- Biba integrity lattice (marain/src/integrity.rs) ------------------------------------------


class IntegrityLevel(enum.IntEnum):
    UNTRUSTED_PROSE = 0
    CODE_COMMENT = 1
    REPO_CODE = 2
    OWNER_POLICY = 3
    COMPILER_AST = 4

    def as_str(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, s: str) -> "IntegrityLevel | None":
        for lvl in cls:
            if lvl.as_str() == s:
                return lvl
        return None

    def dominates(self, required: "IntegrityLevel") -> bool:
        return self >= required


class IntegritySink(enum.Enum):
    ASSERT_CLAIM = "assert_claim"
    ORTH_BOUNDARY = "orth_boundary"
    VOW_VERDICT = "vow_verdict"
    TOOL_DISPATCH_ARGS = "tool_dispatch_args"
    CUTOVER_ACTION = "cutover_action"

    def min_integrity(self) -> IntegrityLevel:
        if self in (IntegritySink.ASSERT_CLAIM, IntegritySink.ORTH_BOUNDARY):
            return IntegrityLevel.REPO_CODE
        if self in (IntegritySink.VOW_VERDICT, IntegritySink.TOOL_DISPATCH_ARGS):
            return IntegrityLevel.OWNER_POLICY
        return IntegrityLevel.COMPILER_AST

    def min_endorsable_source(self) -> IntegrityLevel:
        if self is IntegritySink.CUTOVER_ACTION:
            return IntegrityLevel.OWNER_POLICY
        return IntegrityLevel.UNTRUSTED_PROSE

    @classmethod
    def parse(cls, s: str) -> "IntegritySink | None":
        for sink in cls:
            if sink.value == s:
                return sink
        return None


MAX_VERIFIER_ID_BYTES = 128
MAX_TALLY_DIGEST_LEN = 140
MIN_TALLY_DIGEST_HEX = 8
DEFAULT_TBR_TAU = 0.75


def is_valid_verifier_id(s: Any) -> bool:
    """True iff ``s`` is a strictly symbolic verifier identifier (mirrors marain::integrity)."""
    if not isinstance(s, str) or not s:
        return False
    raw = s.encode("utf-8")
    if len(raw) > MAX_VERIFIER_ID_BYTES:
        return False
    first = raw[0]
    if not ((48 <= first <= 57) or (65 <= first <= 90) or (97 <= first <= 122)):
        return False
    for b in raw:
        if not (
            (48 <= b <= 57)
            or (65 <= b <= 90)
            or (97 <= b <= 122)
            or b in (95, 45, 46, 58, 47)  # _ - . : /
        ):
            return False
    return True


def is_valid_tally_digest(s: Any) -> bool:
    """True iff ``s`` is a prefixed ``alg:hex`` digest (mirrors marain::model)."""
    if not isinstance(s, str) or not s or len(s) > MAX_TALLY_DIGEST_LEN:
        return False
    if ":" not in s:
        return False
    alg, hex_part = s.split(":", 1)
    if alg in ("sha256", "blake3"):
        max_hex = 64
    elif alg == "sha512":
        max_hex = 128
    else:
        return False
    return (
        MIN_TALLY_DIGEST_HEX <= len(hex_part) <= max_hex
        and len(hex_part) % 2 == 0
        and all(c in "0123456789abcdef" for c in hex_part)
    )


def is_valid_hash_pin(s: Any) -> bool:
    """True iff ``s`` is a valid cryptographic hash pin (mirrors marain::model)."""
    if is_valid_tally_digest(s):
        return True
    if not isinstance(s, str):
        return False
    return (
        8 <= len(s) <= 128
        and len(s) % 2 == 0
        and all(c in "0123456789abcdef" for c in s)
    )


class HostVerifierRegistry:
    """Host-side allow-list of authenticated ``(verifier_id, evidence_hash)`` pins."""

    def __init__(self, pins: Iterable[tuple[str, str]] = ()):
        self._pins: set[tuple[str, str]] = set()
        for vid, digest in pins:
            self.register(vid, digest)

    def register(self, verifier_id: str, evidence_hash: str) -> None:
        if not is_valid_verifier_id(verifier_id):
            raise ValueError(f"invalid verifier_id: {verifier_id!r}")
        if not is_valid_hash_pin(evidence_hash):
            raise ValueError(f"invalid evidence_hash: {evidence_hash!r}")
        self._pins.add((verifier_id, evidence_hash))

    def __call__(self, endorsement: "Endorsement") -> bool:
        return (endorsement.verifier_id, endorsement.evidence_hash) in self._pins


@dataclass
class Endorsement:
    """Host-side summary of an ``EndorsementProof`` already checked by a verifier registry."""

    endorsed_from: IntegrityLevel
    endorsed_to: IntegrityLevel
    verified: bool
    policy_authority: IntegrityLevel | None = None
    verifier_id: str = ""
    evidence_hash: str = ""


@dataclass
class IntegritySignal:
    integrity: IntegrityLevel
    hearsay: bool = False
    zero_grade: bool = False
    quarantined_grade: bool = False
    endorsement: Endorsement | None = None

    def effective(self, sink: IntegritySink | None) -> IntegrityLevel:
        def fail(actual: IntegrityLevel, reason: str):
            req = sink.min_integrity().as_str() if sink else None
            raise IntegrityViolation(sink.value if sink else None, req, actual.as_str(), reason)

        if self.zero_grade:
            fail(self.integrity, "grade is zero (no derivation)")
        if self.quarantined_grade:
            fail(self.integrity, "grade is quarantined")
        e = self.endorsement
        if e is not None:
            if not e.verified:
                fail(self.integrity, "endorsement rejected by host verifier registry")
            if not is_valid_verifier_id(e.verifier_id):
                fail(self.integrity, "endorsement verifier_id is not a valid symbolic verifier identifier")
            if not is_valid_hash_pin(e.evidence_hash):
                fail(self.integrity, "endorsement evidence_hash is not a valid hash pin")
            if e.policy_authority is None:
                fail(self.integrity, "endorsement policy_authority is required")
            if e.endorsed_from != self.integrity:
                fail(self.integrity, "endorsement endorsed_from does not match envelope integrity")
            if e.endorsed_to <= e.endorsed_from:
                fail(self.integrity, "endorsement must strictly raise integrity")
            # Robust declassification: authority must be >= owner_policy and strictly > endorsed_from.
            if e.policy_authority < IntegrityLevel.OWNER_POLICY:
                fail(self.integrity, "policy authority must be at least owner_policy")
            if e.policy_authority <= e.endorsed_from:
                fail(self.integrity, "policy authority must strictly dominate endorsed_from")
            if not e.policy_authority.dominates(e.endorsed_to):
                fail(self.integrity, "policy authority does not dominate endorsed_to")
            return e.endorsed_to
        if self.hearsay:
            return IntegrityLevel.UNTRUSTED_PROSE
        return self.integrity

    def check_flow(self, sink: IntegritySink) -> IntegrityLevel:
        effective = self.effective(sink)
        if not effective.dominates(sink.min_integrity()):
            raise IntegrityViolation(
                sink.value,
                sink.min_integrity().as_str(),
                effective.as_str(),
                "effective integrity does not dominate the sink requirement",
            )
        if self.endorsement is not None and not self.integrity.dominates(sink.min_endorsable_source()):
            raise IntegrityViolation(
                sink.value,
                sink.min_integrity().as_str(),
                self.integrity.as_str(),
                "intrinsic integrity is below the sink's minimum endorsable source",
            )
        return effective


def _parse_level(name: str, v: Any) -> IntegrityLevel:
    lvl = IntegrityLevel.parse(v) if isinstance(v, str) else None
    if lvl is None:
        raise ValueError(f"{name} must be one of {[l.as_str() for l in IntegrityLevel]}, got {v!r}")
    return lvl


def parse_integrity_signal(
    task: dict,
    *,
    endorsement_verifier: Callable[[Endorsement], bool] | None = None,
) -> IntegritySignal:
    """Parse an integrity signal from a request dict.

    Untrusted request JSON can never self-certify ``verified=True``: any client-supplied
    ``verified`` flag is ignored, and an endorsement is marked verified only when a
    host-configured ``endorsement_verifier`` explicitly authenticates its ``verifier_id``
    and ``evidence_hash`` pin. Missing ``policy_authority`` is never defaulted.
    """
    raw = task.get("integrity", "untrusted_prose")
    level = _parse_level("integrity", raw)
    endorsement = None
    e = task.get("endorsement")
    if e is not None:
        if not isinstance(e, dict):
            raise ValueError("endorsement must be an object")
        raw_auth = e.get("policy_authority")
        policy_authority = (
            _parse_level("endorsement.policy_authority", raw_auth)
            if raw_auth is not None
            else None
        )
        verifier_id = e.get("verifier_id", "")
        evidence_hash = e.get("evidence_hash", "")
        if not isinstance(verifier_id, str):
            verifier_id = ""
        if not isinstance(evidence_hash, str):
            evidence_hash = ""
        candidate = Endorsement(
            endorsed_from=_parse_level("endorsement.endorsed_from", e.get("endorsed_from")),
            endorsed_to=_parse_level("endorsement.endorsed_to", e.get("endorsed_to")),
            verified=False,
            policy_authority=policy_authority,
            verifier_id=verifier_id,
            evidence_hash=evidence_hash,
        )
        host_ok = (
            endorsement_verifier is not None
            and policy_authority is not None
            and is_valid_verifier_id(verifier_id)
            and is_valid_hash_pin(evidence_hash)
            and bool(endorsement_verifier(candidate))
        )
        endorsement = Endorsement(
            endorsed_from=candidate.endorsed_from,
            endorsed_to=candidate.endorsed_to,
            verified=host_ok,
            policy_authority=policy_authority,
            verifier_id=verifier_id,
            evidence_hash=evidence_hash,
        )
    return IntegritySignal(
        integrity=level,
        hearsay=task.get("hearsay") is True,
        zero_grade=task.get("zero_grade") is True,
        quarantined_grade=task.get("quarantined_grade") is True,
        endorsement=endorsement,
    )


# --- Router ------------------------------------------------------------------------------------

TIER0 = "tier0_vitrified"
TIER1 = "tier1_local_3b"
TIER2 = "tier2_local_7b"
TIER3 = "tier3_colab_32b"
TIER4 = "tier4_frontier_or_owner"
TIERS = (TIER0, TIER1, TIER2, TIER3, TIER4)
CALIBRATED_TIERS = (TIER0, TIER1, TIER2, TIER3)
LOCAL_TIERS = {TIER1: "model_3b", TIER2: "model_7b"}

# Reason codes.
CONFORMAL_UNCALIBRATED = "CONFORMAL_UNCALIBRATED"
CONFORMAL_RISK_EXCEEDED = "CONFORMAL_RISK_EXCEEDED"
CONFORMAL_BELOW_THRESHOLD = "CONFORMAL_BELOW_THRESHOLD"
CONFIDENCE_MISSING = "CONFIDENCE_MISSING"
STRAIN_ALERT = "STRAIN_ALERT"
OMITTED_PEERS = "OMITTED_PEERS"
QUARANTINED = "QUARANTINED"
BIBA_INSUFFICIENT = "BIBA_INSUFFICIENT"
BIBA_UNENDORSED = "BIBA_UNENDORSED"
TMP_HIGH = "TMP_HIGH"
TMP_UNKNOWN = "TMP_UNKNOWN"
CU_RESERVE_EXHAUSTED = "CU_RESERVE_EXHAUSTED"
CU_BUDGET_UNKNOWN = "CU_BUDGET_UNKNOWN"
COLAB_NOT_PERMITTED = "COLAB_NOT_PERMITTED"
COLAB_LEASE_UNAVAILABLE = "COLAB_LEASE_UNAVAILABLE"
TIER_UNAVAILABLE = "TIER_UNAVAILABLE"
OLLAMA_UNREACHABLE = "OLLAMA_UNREACHABLE"
MODEL_NOT_LOADED = "MODEL_NOT_LOADED"
NO_VITRIFIED_REFLEX = "NO_VITRIFIED_REFLEX"
EXECUTION_FAILED = "EXECUTION_FAILED"
TIER_EXCLUDED = "TIER_EXCLUDED"


def _env_float(env: dict, key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    return float(raw)


def _env_bool(env: dict, key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def default_state_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "gpu-broker" / "homeostat.json"


@dataclass
class HomeostatConfig:
    state_path: str = field(default_factory=lambda: str(default_state_path()))
    risk_alpha: float = 0.10  # ConformalRiskGate target risk
    max_loss: float = 1.0  # B
    mu0: float = 0.10  # EValueMonitor null miss rate
    monitor_alpha: float = 0.05
    fixed_lambda: float | None = 4.0
    adaptive_max_lambda: float | None = None
    adaptive_smoothing: float = 0.1
    ollama_url: str = "http://127.0.0.1:11434"
    model_3b: str = "native-marain-coder-3b"
    model_7b: str = "native-marain-coder-7b"
    probe_timeout: float = 2.0
    exec_timeout: float = 60.0
    num_predict: int = 256
    tmp_path: str = "/tmp"
    tmp_limit: float = 0.80
    allow_colab: bool = False
    cu_reserve_floor: float = 1.0
    cu_estimate: float = 1.0
    history_max: int = 5000
    ledger_max: int = 500

    def __post_init__(self) -> None:
        if not (math.isfinite(self.risk_alpha) and self.risk_alpha > 0.0):
            raise CalibrationError("risk_alpha", "must be finite and > 0.0")
        if not (math.isfinite(self.max_loss) and self.max_loss > 0.0):
            raise CalibrationError("max_loss", "must be finite and > 0.0")
        parsed = urllib.parse.urlparse(self.ollama_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"ollama_url must be http(s)://host:port, got {self.ollama_url!r}")
        self.ollama_url = self.ollama_url.rstrip("/")
        if not (0.0 < self.tmp_limit <= 1.0):
            raise ValueError("tmp_limit must be in (0, 1]")
        for name in ("probe_timeout", "exec_timeout"):
            v = getattr(self, name)
            if not (math.isfinite(v) and 0.0 < v <= 600.0):
                raise ValueError(f"{name} must be in (0, 600] seconds")
        if self.history_max < 1 or self.ledger_max < 1:
            raise ValueError("history_max and ledger_max must be >= 1")
        # Validate monitor parameters eagerly (fail closed at construction).
        self.make_monitor(TIER0)

    def make_monitor(self, tier: str) -> EValueMonitor:
        adaptive = None
        fixed = self.fixed_lambda
        if self.adaptive_max_lambda is not None:
            adaptive = AdaptiveBet(self.adaptive_max_lambda, self.adaptive_smoothing)
            fixed = None
        return EValueMonitor(f"homeostat:{tier}", self.mu0, self.monitor_alpha, fixed_lambda=fixed, adaptive=adaptive)

    @classmethod
    def from_env(cls, env: dict | None = None, **overrides: Any) -> "HomeostatConfig":
        env = dict(os.environ if env is None else env)
        kw: dict[str, Any] = {}
        if env.get("HOMEOSTAT_STATE"):
            kw["state_path"] = env["HOMEOSTAT_STATE"]
        if env.get("HOMEOSTAT_OLLAMA_URL"):
            kw["ollama_url"] = env["HOMEOSTAT_OLLAMA_URL"]
        if env.get("HOMEOSTAT_MODEL_3B"):
            kw["model_3b"] = env["HOMEOSTAT_MODEL_3B"]
        if env.get("HOMEOSTAT_MODEL_7B"):
            kw["model_7b"] = env["HOMEOSTAT_MODEL_7B"]
        if env.get("HOMEOSTAT_TMP_PATH"):
            kw["tmp_path"] = env["HOMEOSTAT_TMP_PATH"]
        kw["tmp_limit"] = _env_float(env, "HOMEOSTAT_TMP_LIMIT", cls.tmp_limit)
        kw["risk_alpha"] = _env_float(env, "HOMEOSTAT_RISK_ALPHA", cls.risk_alpha)
        kw["mu0"] = _env_float(env, "HOMEOSTAT_MU0", cls.mu0)
        kw["cu_reserve_floor"] = _env_float(env, "HOMEOSTAT_CU_RESERVE_FLOOR", cls.cu_reserve_floor)
        kw["probe_timeout"] = _env_float(env, "HOMEOSTAT_PROBE_TIMEOUT", cls.probe_timeout)
        kw["exec_timeout"] = _env_float(env, "HOMEOSTAT_EXEC_TIMEOUT", cls.exec_timeout)
        kw["allow_colab"] = _env_bool(env, "HOMEOSTAT_ALLOW_COLAB", cls.allow_colab)
        kw.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**kw)


# --- vitals ------------------------------------------------------------------------------------


def disk_usage_fraction(path: str) -> float:
    du = shutil.disk_usage(path)
    if du.total <= 0:
        raise OSError(f"disk_usage({path!r}) reported zero total")
    return du.used / du.total


class OllamaClient:
    """Minimal bounded-timeout Ollama HTTP client (stdlib only)."""

    def __init__(self, base_url: str, probe_timeout: float = 2.0, exec_timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.probe_timeout = probe_timeout
        self.exec_timeout = exec_timeout

    def tags(self) -> list[str]:
        with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=self.probe_timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [str(m["name"]) for m in data.get("models", []) if isinstance(m, dict) and "name" in m]

    def generate(self, model: str, prompt: str, num_predict: int) -> dict:
        body = json.dumps(
            {"model": model, "prompt": prompt, "stream": False, "options": {"num_predict": int(num_predict)}}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/generate", data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=self.exec_timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return {
            "model": data.get("model", model),
            "response": data.get("response", ""),
            "eval_count": data.get("eval_count"),
            "total_duration_ns": data.get("total_duration"),
        }


def model_present(wanted: str, available: Iterable[str]) -> str | None:
    for name in available:
        if name == wanted or (":" not in wanted and name == f"{wanted}:latest"):
            return name
    return None


# --- atomic persistence ------------------------------------------------------------------------


def atomic_write_json(path: str | os.PathLike, obj: Any) -> None:
    """Write JSON atomically: temp file in the target dir, flush, fsync, os.replace, dir fsync."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
    tmp = tempfile.NamedTemporaryFile(
        mode="wb", dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp", delete=False
    )
    try:
        with tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp.name)
        raise
    with contextlib.suppress(OSError):
        dfd = os.open(str(target.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


@contextlib.contextmanager
def file_lock(path: str | os.PathLike, exclusive: bool = True):
    lock_path = Path(f"{path}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _empty_state(cfg: HomeostatConfig) -> dict:
    return {
        "version": STATE_VERSION,
        "tiers": {
            t: {"history": [], "monitor": cfg.make_monitor(t).to_dict(), "outcomes": 0}
            for t in CALIBRATED_TIERS
        },
        "ledger": [],
        "route_count": 0,
        "outcome_count": 0,
    }


# --- the homeostat -----------------------------------------------------------------------------


class Homeostat:
    """Essential-variable router with persisted calibration and drift state."""

    def __init__(
        self,
        config: HomeostatConfig | None = None,
        *,
        tmp_usage_fn: Callable[[], float] | None = None,
        ollama: OllamaClient | Any | None = None,
        colab_lease_fn: Callable[[], tuple[bool, str]] | None = None,
        endorsement_verifier: Callable[[Endorsement], bool] | None = None,
        now_fn: Callable[[], float] = time.time,
    ):
        self.config = config or HomeostatConfig.from_env()
        cfg = self.config
        self.tmp_usage_fn = tmp_usage_fn or (lambda: disk_usage_fraction(cfg.tmp_path))
        self.ollama = ollama or OllamaClient(cfg.ollama_url, cfg.probe_timeout, cfg.exec_timeout)
        self.colab_lease_fn = colab_lease_fn or (lambda: (False, "no gpu-broker lease hook configured"))
        self.endorsement_verifier = endorsement_verifier
        self.now = now_fn
        self._mutex = threading.RLock()

    # -- state ------------------------------------------------------------------------------

    def _load_locked(self) -> dict:
        path = Path(self.config.state_path)
        if not path.exists():
            return _empty_state(self.config)
        with open(path, "rb") as f:
            state = json.loads(f.read().decode("utf-8"))
        if not isinstance(state, dict) or state.get("version") != STATE_VERSION:
            raise ValueError(f"unsupported homeostat state in {path}")
        base = _empty_state(self.config)
        for t in CALIBRATED_TIERS:
            ts = state.setdefault("tiers", {}).setdefault(t, base["tiers"][t])
            want = self.config.make_monitor(t).params()
            have = ts.get("monitor", {}).get("params")
            if have != want:
                m = self.config.make_monitor(t)
                hist = ts.get("history", [])
                prev_raw = ts.get("monitor")
                prev_obs = prev_raw.get("observations", 0) if isinstance(prev_raw, dict) else 0
                truncated = ts.get("outcomes", 0) > len(hist) or prev_obs > len(hist)
                if not truncated:
                    # Complete history retained: rebuild deterministically under new parameters.
                    for _conf, loss in hist:
                        m.observe(min(max(loss / self.config.max_loss, 0.0), 1.0))
                else:
                    # History was truncated past history_max: preserve cumulative monitor
                    # state and earlier alarms across parameter updates so dropped prefix
                    # observations never erase prior martingale/e-CUSUM alarms.
                    prev = EValueMonitor.from_dict(prev_raw)
                    m.estimate = prev.estimate
                    m.log_wealth = prev.log_wealth
                    m.log_ecusum = prev.log_ecusum
                    m.last_e = prev.last_e
                    m.observations = prev.observations
                    m.tremors = prev.tremors
                    m.kind_counts = list(prev.kind_counts)
                    m.first_martingale_alarm = prev.first_martingale_alarm
                    m.first_ecusum_alarm = prev.first_ecusum_alarm
                ts["monitor"] = m.to_dict()
        state.setdefault("ledger", [])
        return state

    def _save_locked(self, state: dict) -> None:
        atomic_write_json(self.config.state_path, state)

    @contextlib.contextmanager
    def _transaction(self, write: bool):
        with self._mutex, file_lock(self.config.state_path, exclusive=True):
            state = self._load_locked()
            yield state
            if write:
                self._save_locked(state)

    def snapshot(self) -> dict:
        with self._transaction(write=False) as state:
            return copy.deepcopy(state)

    # -- derived views ----------------------------------------------------------------------

    def _gate(self, ts: dict) -> ConformalRiskGate:
        return ConformalRiskGate.calibrate(
            [(c, l) for c, l in ts["history"]], self.config.risk_alpha, self.config.max_loss
        )

    def _tier_view(self, tier: str, ts: dict) -> dict:
        gate = self._gate(ts)
        mon = EValueMonitor.from_dict(ts["monitor"])
        hist = ts["history"]
        misses = sum(1 for _c, l in hist if l > 0.0)
        return {
            "conformal": gate.stats(),
            "empirical_miss_rate": (misses / len(hist)) if hist else None,
            "e_value": mon.last_e,
            "wealth": math.exp(mon.log_wealth) if mon.log_wealth < 700 else math.inf,
            "log_wealth": mon.log_wealth,
            "e_cusum": math.exp(mon.log_ecusum) if mon.log_ecusum < 700 else math.inf,
            "log_ecusum": mon.log_ecusum,
            "log_threshold": mon.log_threshold(),
            "martingale_alarm": mon.martingale_alarm(),
            "first_martingale_alarm": mon.first_martingale_alarm,
            "first_ecusum_alarm": mon.first_ecusum_alarm,
            "next_bet": mon.next_bet(),
            "strain": mon.to_strain(),
            "outcomes": ts.get("outcomes", 0),
        }

    def vitals(self) -> dict:
        cfg = self.config
        try:
            frac = float(self.tmp_usage_fn())
            tmp = {"path": cfg.tmp_path, "used_fraction": frac, "percent": round(frac * 100.0, 2),
                   "limit": cfg.tmp_limit, "ok": frac < cfg.tmp_limit}
        except Exception as exc:  # unreadable -> fail closed
            tmp = {"path": cfg.tmp_path, "used_fraction": None, "percent": None,
                   "limit": cfg.tmp_limit, "ok": False, "error": str(exc)}
        return {"tmp": tmp}

    def probe_ollama(self) -> dict:
        cfg = self.config
        out = {"url": cfg.ollama_url, "reachable": False, "models": {}, "error": None}
        try:
            available = self.ollama.tags()
            out["reachable"] = True
        except Exception as exc:
            available = []
            out["error"] = f"{type(exc).__name__}: {exc}"
        for tier, attr in LOCAL_TIERS.items():
            wanted = getattr(cfg, attr)
            out["models"][tier] = {"model": wanted, "present": model_present(wanted, available)}
        return out

    def colab_guard(self, task: dict | None = None) -> dict:
        task = task or {}
        cfg = self.config
        caller = task.get("allow_colab") is True
        reasons = []
        if not (caller and cfg.allow_colab):
            reasons.append(COLAB_NOT_PERMITTED)
        cu_remaining = task.get("cu_remaining")
        floor = task.get("cu_reserve_floor", cfg.cu_reserve_floor)
        estimate = task.get("cu_estimate", cfg.cu_estimate)
        for name, v in (("cu_reserve_floor", floor), ("cu_estimate", estimate)):
            if not _is_real(v) or not math.isfinite(v) or v < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        # A caller may raise the floor but never lower it below policy.
        floor = max(float(floor), cfg.cu_reserve_floor)
        if cu_remaining is None:
            reasons.append(CU_BUDGET_UNKNOWN)
        elif not _is_real(cu_remaining) or not math.isfinite(cu_remaining):
            raise ValueError("cu_remaining must be a finite number")
        elif cu_remaining - estimate < floor:
            reasons.append(CU_RESERVE_EXHAUSTED)
        try:
            lease_ok, lease_detail = self.colab_lease_fn()
        except Exception as exc:
            lease_ok, lease_detail = False, f"lease hook error: {exc}"
        if not lease_ok:
            reasons.append(COLAB_LEASE_UNAVAILABLE)
        return {
            "policy_allows": cfg.allow_colab,
            "caller_allows": caller,
            "cu_remaining": cu_remaining,
            "cu_estimate": estimate,
            "cu_reserve_floor": floor,
            "lease_available": bool(lease_ok),
            "lease_detail": lease_detail,
            "ok": not reasons,
            "reasons": reasons,
            "colab_spend_cu": 0.0,
        }

    def status(self) -> dict:
        with self._transaction(write=False) as state:
            tiers = {t: self._tier_view(t, state["tiers"][t]) for t in CALIBRATED_TIERS}
            route_count = state.get("route_count", 0)
            outcome_count = state.get("outcome_count", 0)
            ledger_tail = state["ledger"][-10:]
        return {
            "tiers": tiers,
            "vitals": self.vitals(),
            "ollama": self.probe_ollama(),
            "colab": self.colab_guard({}),
            "route_count": route_count,
            "outcome_count": outcome_count,
            "recent_routes": ledger_tail,
            "config": {
                "risk_alpha": self.config.risk_alpha,
                "max_loss": self.config.max_loss,
                "mu0": self.config.mu0,
                "monitor_alpha": self.config.monitor_alpha,
                "state_path": self.config.state_path,
            },
        }

    # -- routing ----------------------------------------------------------------------------

    @staticmethod
    def _nonneg_int(task: dict, key: str) -> int:
        v = task.get(key, 0)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"{key} must be a non-negative integer, got {v!r}")
        return v

    def _confidence_for(self, task: dict, tier: str) -> float | None:
        per = task.get("confidences")
        if isinstance(per, dict) and tier in per:
            c = per[tier]
        else:
            c = task.get("confidence")
        if c is None:
            return None
        if not _is_real(c) or not math.isfinite(c):
            raise CalibrationError("confidence", f"must be finite, got {c}")
        return float(c)

    def evaluate(self, task: dict, state: dict) -> dict:
        """Pure admissibility evaluation against a loaded state (no I/O except probes)."""
        if not isinstance(task, dict):
            raise ValueError("task must be a JSON object")
        epi = task.get("epistemic") if isinstance(task.get("epistemic"), dict) else task
        omitted = self._nonneg_int(epi, "omitted_peers")
        quarantined = self._nonneg_int(epi, "quarantined")
        sink_raw = task.get("action_class", "assert_claim")
        sink = IntegritySink.parse(sink_raw) if isinstance(sink_raw, str) else None
        if sink is None:
            raise ValueError(f"action_class must be one of {[s.value for s in IntegritySink]}, got {sink_raw!r}")
        signal = parse_integrity_signal(task, endorsement_verifier=self.endorsement_verifier)
        exclude = set(task.get("exclude_tiers") or [])
        unknown = exclude - set(TIERS)
        if unknown or TIER4 in exclude:
            raise ValueError(f"exclude_tiers may only name tiers 0-3, got {sorted(exclude)}")

        global_reasons: list[str] = []
        if omitted > 0:
            global_reasons.append(OMITTED_PEERS)
        if quarantined > 0:
            global_reasons.append(QUARANTINED)
        biba: dict[str, Any] = {"sink": sink.value, "required": sink.min_integrity().as_str(),
                                "intrinsic": signal.integrity.as_str()}
        try:
            eff = signal.check_flow(sink)
            biba.update(ok=True, effective=eff.as_str())
        except IntegrityViolation as exc:
            biba.update(ok=False, effective=exc.actual, reason=exc.reason)
            global_reasons.append(BIBA_INSUFFICIENT)
        endorsed = signal.endorsement is not None and biba.get("ok") is True
        biba["endorsed"] = endorsed or signal.integrity is IntegrityLevel.COMPILER_AST

        vitals = self.vitals()
        if not vitals["tmp"]["ok"]:
            global_reasons.append(TMP_HIGH if vitals["tmp"]["used_fraction"] is not None else TMP_UNKNOWN)

        need_ollama = not global_reasons and not ({TIER1, TIER2} <= exclude)
        ollama = self.probe_ollama() if need_ollama else None
        colab = self.colab_guard(task)

        trace: list[dict] = []
        for tier in TIERS:
            reasons: list[str] = list(global_reasons) if tier != TIER4 else []
            entry: dict[str, Any] = {"tier": tier}
            if tier in exclude:
                reasons.append(TIER_EXCLUDED)
            if tier in CALIBRATED_TIERS:
                ts = state["tiers"][tier]
                gate = self._gate(ts)
                mon = EValueMonitor.from_dict(ts["monitor"])
                strain = mon.to_strain()
                entry["conformal"] = gate.stats()
                entry["strain"] = strain
                entry["e_value"] = mon.last_e
                entry["log_ecusum"] = mon.log_ecusum
                if strain["alert"]:
                    reasons.append(STRAIN_ALERT)
                if tier != TIER3:
                    conf = self._confidence_for(task, tier)
                    entry["confidence"] = conf
                    if gate.n == 0:
                        reasons.append(CONFORMAL_UNCALIBRATED)
                    elif gate.always_escalates():
                        reasons.append(CONFORMAL_RISK_EXCEEDED)
                    elif conf is None:
                        reasons.append(CONFIDENCE_MISSING)
                    elif gate.decide(conf) != AUTO_SETTLE:
                        reasons.append(CONFORMAL_BELOW_THRESHOLD)
            if tier == TIER0:
                vit = task.get("vitrified")
                if not (isinstance(vit, dict) and "output" in vit):
                    reasons.append(NO_VITRIFIED_REFLEX)
                if not biba["endorsed"]:
                    reasons.append(BIBA_UNENDORSED)
            elif tier in LOCAL_TIERS:
                if ollama is None:
                    reasons.append(TIER_UNAVAILABLE)
                elif not ollama["reachable"]:
                    reasons.extend([TIER_UNAVAILABLE, OLLAMA_UNREACHABLE])
                elif not ollama["models"][tier]["present"]:
                    reasons.extend([TIER_UNAVAILABLE, MODEL_NOT_LOADED])
                if ollama is not None:
                    entry["model"] = ollama["models"][tier]
            elif tier == TIER3:
                reasons.extend(colab["reasons"])
                entry["colab"] = colab
            entry["reasons"] = sorted(set(reasons), key=reasons.index)
            entry["admissible"] = not entry["reasons"]
            trace.append(entry)
        escalation = sorted({r for e in trace[:-1] for r in e["reasons"]})
        return {
            "trace": trace,
            "epistemic": {"omitted_peers": omitted, "quarantined": quarantined},
            "biba": biba,
            "vitals": vitals,
            "ollama": ollama,
            "colab": colab,
            "escalation_reasons": escalation,
        }

    def _check_live_tier_admissibility(self, tier: str, task: dict, ts: dict) -> list[str]:
        """Re-check live monitor strain and conformal gate inside the write lock."""
        reasons: list[str] = []
        mon = EValueMonitor.from_dict(ts["monitor"])
        if mon.to_strain()["alert"]:
            reasons.append(STRAIN_ALERT)
        if tier != TIER3:
            gate = self._gate(ts)
            conf = self._confidence_for(task, tier)
            if gate.n == 0:
                reasons.append(CONFORMAL_UNCALIBRATED)
            elif gate.always_escalates():
                reasons.append(CONFORMAL_RISK_EXCEEDED)
            elif conf is None:
                reasons.append(CONFIDENCE_MISSING)
            elif gate.decide(conf) != AUTO_SETTLE:
                reasons.append(CONFORMAL_BELOW_THRESHOLD)
        return reasons

    def route(self, task: dict, *, execute: bool = False) -> dict:
        """Choose the cheapest admissible tier.

        State is read under the lock, probes and (optional) execution run unlocked so
        a slow model never blocks other callers, and the ledger append re-locks and
        re-verifies live tier admissibility before recording an auto-settle.
        """
        task = dict(task or {})
        state = self.snapshot()
        ev = self.evaluate(task, state)
        chosen = None
        execution = None
        for entry in ev["trace"]:
            if not entry["admissible"]:
                continue
            if execute and entry["tier"] != TIER4:
                result = self._execute(entry["tier"], task)
                if not result.get("ok"):
                    entry["admissible"] = False
                    entry["reasons"] = [TIER_UNAVAILABLE, EXECUTION_FAILED]
                    entry["execution_error"] = result.get("error")
                    continue
                execution = result
            chosen = entry["tier"]
            break
        if chosen is None:  # unreachable: tier4 is always admissible
            raise RuntimeError("no admissible tier")
        reasons = sorted({r for e in ev["trace"][:-1] for r in e["reasons"]}) if chosen == TIER4 else []
        with self._transaction(write=True) as live:
            if chosen in CALIBRATED_TIERS:
                live_reasons = self._check_live_tier_admissibility(chosen, task, live["tiers"][chosen])
                if live_reasons:
                    for entry in ev["trace"]:
                        if entry["tier"] == chosen:
                            entry["admissible"] = False
                            merged = entry["reasons"] + live_reasons
                            entry["reasons"] = sorted(set(merged), key=merged.index)
                            break
                    chosen = TIER4
                    execution = None
                    reasons = sorted({r for e in ev["trace"][:-1] for r in e["reasons"]})
            live["route_count"] = live.get("route_count", 0) + 1
            route_id = f"r{live['route_count']:08d}"
            record = {
                "route_id": route_id,
                "at": self.now(),
                "tier": chosen,
                "task_id": str(task.get("task_id", ""))[:128],
                "reasons": reasons,
                "executed": execution is not None,
            }
            live["ledger"].append(record)
            del live["ledger"][: -self.config.ledger_max]
        return {
            "route_id": route_id,
            "tier": chosen,
            "auto_settle": chosen != TIER4,
            "escalation_reasons": record["reasons"],
            "trace": ev["trace"],
            "epistemic": ev["epistemic"],
            "biba": ev["biba"],
            "vitals": ev["vitals"],
            "ollama": ev["ollama"],
            "colab": ev["colab"],
            "execution": execution,
            "colab_spend_cu": 0.0,
        }

    def _execute(self, tier: str, task: dict) -> dict:
        if tier == TIER0:
            return {"ok": True, "tier": tier, "tokens": 0, "output": task["vitrified"]["output"]}
        if tier in LOCAL_TIERS:
            prompt = task.get("prompt")
            if not isinstance(prompt, str) or not prompt:
                return {"ok": False, "error": "execute requires a non-empty string 'prompt'"}
            model = getattr(self.config, LOCAL_TIERS[tier])
            num_predict = task.get("num_predict", self.config.num_predict)
            if isinstance(num_predict, bool) or not isinstance(num_predict, int) or not (1 <= num_predict <= 4096):
                return {"ok": False, "error": "num_predict must be an integer in [1, 4096]"}
            try:
                out = self.ollama.generate(model, prompt, num_predict)
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            return {"ok": True, "tier": tier, **out}
        if tier == TIER3:
            # Never provisions Colab: report the lease that *would* be requested.
            return {"ok": True, "tier": tier, "dry_run": True, "colab_spend_cu": 0.0,
                    "note": "tier3 execution is dry-run only; acquire a gpu-broker lease to run"}
        return {"ok": False, "error": f"cannot execute {tier}"}

    # -- feedback ---------------------------------------------------------------------------

    def record_outcome(self, outcome: dict) -> dict:
        if not isinstance(outcome, dict):
            raise ValueError("outcome must be a JSON object")
        tier = outcome.get("tier")
        if tier not in CALIBRATED_TIERS:
            raise ValueError(f"tier must be one of {list(CALIBRATED_TIERS)}, got {tier!r}")
        cfg = self.config
        conf = outcome.get("confidence")
        if not _is_real(conf) or not math.isfinite(conf):
            raise CalibrationError("confidence", f"must be finite, got {conf}")
        if "loss" in outcome:
            loss = outcome["loss"]
            if not _is_real(loss) or not math.isfinite(loss) or loss < 0.0 or loss > cfg.max_loss:
                raise CalibrationError("loss", f"must be finite and in [0.0, {cfg.max_loss}], got {loss}")
            loss = float(loss)
        elif isinstance(outcome.get("miss"), bool):
            loss = cfg.max_loss if outcome["miss"] else 0.0
        elif isinstance(outcome.get("correct"), bool):
            loss = 0.0 if outcome["correct"] else cfg.max_loss
        else:
            raise ValueError("outcome requires 'loss', or boolean 'miss' / 'correct'")
        kind = outcome.get("tremor_kind")
        brier = None
        if "wager" in outcome or "tau" in outcome:
            rule = ThresholdBrierRule(outcome.get("tau", DEFAULT_TBR_TAU))
            wager = outcome.get("wager")
            brier = rule.score_demoting(None if wager in (None, 0, 0.0) else wager, loss == 0.0)
        with self._transaction(write=True) as state:
            ts = state["tiers"][tier]
            mon = EValueMonitor.from_dict(ts["monitor"])
            x = loss / cfg.max_loss
            if kind is not None:
                step = mon.observe_tremor(x > 0.0, kind) if x in (0.0, 1.0) else None
                if step is None:
                    raise CalibrationError("tremor_kind", "tremor_kind requires a binary miss/correct outcome")
            else:
                step = mon.observe(x)
            ts["monitor"] = mon.to_dict()
            ts["history"].append([float(conf), loss])
            del ts["history"][: -cfg.history_max]
            ts["outcomes"] = ts.get("outcomes", 0) + 1
            state["outcome_count"] = state.get("outcome_count", 0) + 1
            view = self._tier_view(tier, ts)
        return {
            "tier": tier,
            "recorded": {"confidence": float(conf), "loss": loss, "route_id": outcome.get("route_id")},
            "brier_score": brier,
            "step": step,
            "tier_state": view,
        }


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(description="Cybernetic homeostat (standalone; see gpu-broker homeostat)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    r = sub.add_parser("route")
    r.add_argument("--json", default="{}")
    r.add_argument("--execute", action="store_true")
    o = sub.add_parser("outcome")
    o.add_argument("--json", required=True)
    args = p.parse_args(argv)
    h = Homeostat()
    if args.cmd == "status":
        out = h.status()
    elif args.cmd == "route":
        out = h.route(json.loads(args.json), execute=args.execute)
    else:
        out = h.record_outcome(json.loads(args.json))
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
