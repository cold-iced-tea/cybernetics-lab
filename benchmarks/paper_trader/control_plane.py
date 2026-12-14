"""Summonr epistemic governance for a cash paper book.

Circuit breakers are deterministic and spend zero tokens. Calibration objects
are the shipped ``bin/homeostat.py`` primitives (``ThresholdBrierRule``,
``EValueMonitor``, ``ConformalRiskGate``, ``IntegrityLevel``). External prose
is ``@hearsay`` and cannot update risk limits or authorize an order.
"""

from __future__ import annotations

import importlib.util
import math
import statistics
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from benchmarks.paper_trader.market_data import SYMBOLS

PAPER_HOST = "paper-api.alpaca.markets"
PAPER_BASE = "https://paper-api.alpaca.markets/v2"
MAX_ASSET_WEIGHT = 0.20
DAILY_FREEZE_RETURN = -0.02
KILL_DRAWDOWN = -0.10
BRIER_TAU = 0.75
CONFORMAL_ALPHA = 0.10
CONFORMAL_MAX_LOSS = 0.05
CALIBRATION_WINDOW = 60
CONFIDENCE_MIN_DAYS = 15
CONFIDENCE_WINDOW = 63
MOMENTUM_LOOKBACK = 42
REVERSION_LOOKBACK = 10
VOL_LOOKBACK = 20
DEFENSIVE_LOOKBACK = 20
DEFENSIVE_SHOCK = -0.03
VOL_TARGET_ANNUAL = 0.10
PRICE_DRIFT_THRESHOLD = 0.015
VOL_DRIFT_THRESHOLD = 0.03
POLICY_NAMES = ("momentum", "mean_reversion", "vol_target", "cash_defensive")
HEARSAY = "@hearsay"

_HOMEOSTAT = None


def homeostat():
    """Load ``bin/homeostat.py`` without running its command line."""
    global _HOMEOSTAT
    if _HOMEOSTAT is not None:
        return _HOMEOSTAT
    path = Path(__file__).resolve().parents[2] / "bin" / "homeostat.py"
    spec = importlib.util.spec_from_file_location("paper_trader_homeostat", path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load bin/homeostat.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["paper_trader_homeostat"] = module
    spec.loader.exec_module(module)
    _HOMEOSTAT = module
    return module


def _hs():
    return homeostat()


class EndpointRejected(Exception):
    """Raised as ``IntegrityViolation`` from homeostat. Subclass is set after import."""


def _bind_endpoint_error():
    global EndpointRejected
    if not issubclass(EndpointRejected, _hs().IntegrityViolation):
        class EndpointRejected(_hs().IntegrityViolation):  # type: ignore[no-redef]
            pass
    return EndpointRejected


def validate_paper_endpoint(url: str) -> str:
    """Allow only HTTPS on ``paper-api.alpaca.markets``. Anything else is an integrity violation."""
    error_type = _bind_endpoint_error()
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    allowed = parsed.scheme == "https" and host == PAPER_HOST and parsed.port in (None, 443)
    if parsed.username or parsed.password or parsed.query:
        allowed = False
    if not allowed:
        raise error_type(
            "order_execution",
            PAPER_HOST,
            host or "missing",
            "broker hostname is not the paper endpoint",
        )
    return url


def clip_single_asset(weights: Mapping[str, float], cap: float = MAX_ASSET_WEIGHT) -> dict[str, float]:
    """Drop non-positive weights and cap each name. Excess becomes cash, not another name."""
    clipped: dict[str, float] = {}
    for symbol, weight in weights.items():
        if symbol not in SYMBOLS:
            raise ValueError(f"unknown symbol {symbol}")
        if weight > 0.0:
            clipped[symbol] = min(float(weight), cap)
    total = sum(clipped.values())
    if total > 1.0:
        clipped = {symbol: min(cap, weight / total) for symbol, weight in clipped.items()}
    return {symbol: weight for symbol, weight in clipped.items() if weight > 0.0}


def _window_return(series: list[float], lookback: int) -> float | None:
    if len(series) < lookback + 1:
        return None
    base = series[-1 - lookback]
    if base <= 0.0:
        return None
    return series[-1] / base - 1.0


def _ready(history: Mapping[str, list[float]], lookback: int) -> bool:
    return all(len(history.get(symbol, ())) >= lookback + 1 for symbol in SYMBOLS)


def momentum_weights(history: Mapping[str, list[float]]) -> dict[str, float]:
    if not _ready(history, MOMENTUM_LOOKBACK):
        return {}
    scored = []
    for symbol in SYMBOLS:
        ret = _window_return(history[symbol], MOMENTUM_LOOKBACK)
        scored.append((-(ret if ret is not None else 0.0), symbol))
    scored.sort()
    return {symbol: 1.0 / 3.0 for _score, symbol in scored[:3]}


def mean_reversion_weights(history: Mapping[str, list[float]]) -> dict[str, float]:
    if not _ready(history, REVERSION_LOOKBACK):
        return {}
    scored = []
    for symbol in SYMBOLS:
        ret = _window_return(history[symbol], REVERSION_LOOKBACK)
        scored.append((ret if ret is not None else 0.0, symbol))
    scored.sort()
    return {symbol: 1.0 / 3.0 for _score, symbol in scored[:3]}


def vol_target_weights(history: Mapping[str, list[float]]) -> dict[str, float]:
    if not _ready(history, VOL_LOOKBACK):
        return {}
    vols: dict[str, float] = {}
    for symbol in SYMBOLS:
        series = history[symbol]
        rets = [series[i] / series[i - 1] - 1.0 for i in range(len(series) - VOL_LOOKBACK, len(series))]
        vols[symbol] = max(statistics.pstdev(rets), 1e-4)
    inverse = {symbol: 1.0 / vols[symbol] for symbol in SYMBOLS}
    raw = sum(inverse.values())
    weights = {symbol: inverse[symbol] / raw for symbol in SYMBOLS}
    port = math.sqrt(sum((weights[symbol] * vols[symbol]) ** 2 for symbol in SYMBOLS))
    daily_target = VOL_TARGET_ANNUAL / math.sqrt(252.0)
    scale = min(1.0, daily_target / port) if port > 0.0 else 0.0
    return {symbol: weights[symbol] * scale for symbol in SYMBOLS if weights[symbol] * scale > 0.0}


def cash_defensive_weights(history: Mapping[str, list[float]]) -> dict[str, float]:
    if not _ready(history, DEFENSIVE_LOOKBACK):
        return {}
    rets = []
    for symbol in SYMBOLS:
        ret = _window_return(history[symbol], DEFENSIVE_LOOKBACK)
        rets.append(0.0 if ret is None else ret)
    if sum(rets) / len(rets) < DEFENSIVE_SHOCK:
        return {}
    equal = 1.0 / len(SYMBOLS)
    return {symbol: equal for symbol in SYMBOLS}


POLICY_FNS = {
    "momentum": momentum_weights,
    "mean_reversion": mean_reversion_weights,
    "vol_target": vol_target_weights,
    "cash_defensive": cash_defensive_weights,
}


class ShadowSwitcher:
    """Four policies in parallel. Superiority wealth is only ever multiplied.

    Each policy keeps a gross shadow NAV that is never rebased, and a homeostat
    ``EValueMonitor`` on the paired edge versus the other three. Mixture weights
    are the normalized e-values. There is no post-hoc wealth reset.
    """

    def __init__(self):
        hs = _hs()
        self.nav = {name: 1.0 for name in POLICY_NAMES}
        self.returns: dict[str, list[float]] = {name: [] for name in POLICY_NAMES}
        self.prev: dict[str, dict[str, float]] = {name: {} for name in POLICY_NAMES}
        self.monitors = {
            name: hs.EValueMonitor(
                f"shadow-{name}",
                0.5,
                0.05,
                fixed_lambda=0.5,
                fallback_kind="surprisal_variance",
            )
            for name in POLICY_NAMES
        }

    def score(self, asset_returns: Mapping[str, float]) -> dict[str, float]:
        realized: dict[str, float] = {}
        for name in POLICY_NAMES:
            weights = self.prev[name]
            gross = sum(weights.get(symbol, 0.0) * float(asset_returns.get(symbol, 0.0)) for symbol in SYMBOLS)
            realized[name] = gross
            self.nav[name] *= 1.0 + gross
            self.returns[name].append(gross)
        for name in POLICY_NAMES:
            others = [realized[other] for other in POLICY_NAMES if other != name]
            baseline = sum(others) / len(others)
            edge = realized[name] - baseline
            sample = 0.5 + 0.5 * math.tanh(edge / 0.004)
            sample = min(1.0, max(0.0, sample))
            self.monitors[name].observe(sample)
        return realized

    def remember(self, policy_weights: Mapping[str, Mapping[str, float]]) -> None:
        self.prev = {name: dict(policy_weights.get(name, {})) for name in POLICY_NAMES}

    def superiority(self) -> dict[str, float]:
        return {name: math.exp(self.monitors[name].log_wealth) for name in POLICY_NAMES}

    def mixture(self) -> dict[str, float]:
        scores = self.superiority()
        total = sum(scores.values())
        if total <= 0.0:
            equal = 1.0 / len(POLICY_NAMES)
            return {name: equal for name in POLICY_NAMES}
        return {name: scores[name] / total for name in POLICY_NAMES}

    def blend(self, policy_weights: Mapping[str, Mapping[str, float]]) -> dict[str, float]:
        mix = self.mixture()
        out: dict[str, float] = {}
        for name in POLICY_NAMES:
            share = mix[name]
            for symbol, weight in policy_weights.get(name, {}).items():
                out[symbol] = out.get(symbol, 0.0) + share * float(weight)
        return out

    def leader_confidence(self) -> float:
        """Normal approximation to P(leader mean shadow return > 0).

        Fewer than ``CONFIDENCE_MIN_DAYS`` observations stays at 0.5, which the
        Brier rule treats as abstention. A flat zero-return history also stays
        at 0.5 so a cash shadow cannot clear ``tau`` by going quiet.
        """
        mix = self.mixture()
        leader = max(POLICY_NAMES, key=lambda name: (mix[name], name))
        window = self.returns[leader][-CONFIDENCE_WINDOW:]
        if len(window) < CONFIDENCE_MIN_DAYS:
            return 0.5
        mean = statistics.fmean(window)
        spread = statistics.stdev(window)
        if spread < 1e-8:
            if mean > 1e-6:
                return 0.99
            if mean < -1e-6:
                return 0.01
            return 0.5
        z = mean / (spread / math.sqrt(len(window)))
        z = max(-8.0, min(8.0, z))
        probability = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
        return min(1.0, max(0.0, probability))


class SomaticMarker:
    """Asymmetric brake: (drawdown dread, value of disagreement).

    High dread cuts concentrated names, and the cut is deeper when confidence
    is high. That is the failure mode the marker exists to prune. High
    disagreement also scales the whole book down while dread is already rising.
    """

    def measure(self, drawdown: float, mixture: Mapping[str, float]) -> tuple[float, float]:
        dread = min(1.0, max(0.0, -float(drawdown) / 0.10))
        probs = [max(0.0, float(mixture.get(name, 0.0))) for name in POLICY_NAMES]
        total = sum(probs)
        if total <= 0.0:
            return dread, 1.0
        entropy = 0.0
        for raw in probs:
            share = raw / total
            if share > 0.0:
                entropy -= share * math.log(share)
        voi = entropy / math.log(len(POLICY_NAMES))
        return dread, min(1.0, max(0.0, voi))

    def prune(
        self,
        weights: Mapping[str, float],
        dread: float,
        voi: float,
        confidence: float,
    ) -> dict[str, float]:
        out = {symbol: float(weight) for symbol, weight in weights.items() if weight > 0.0}
        if dread >= 0.30 and out:
            cap = MAX_ASSET_WEIGHT * (1.0 - 0.65 * dread * (0.35 + 0.65 * confidence))
            cap = max(0.02, cap)
            for symbol in list(out):
                if out[symbol] > cap:
                    out[symbol] = cap
        if voi >= 0.75 and dread >= 0.15 and out:
            scale = max(0.0, 1.0 - 0.35 * voi * dread)
            out = {symbol: weight * scale for symbol, weight in out.items() if weight * scale > 1e-8}
        return out


@dataclass
class EfferenceCopy:
    """Predicted fill and vol, recorded before the rebalance, scored after it.

    A large ``observed - predicted`` price residual arms a one-day
    ``Outcome::Held`` review. The residual list is append-only.
    """

    price_threshold: float = PRICE_DRIFT_THRESHOLD
    vol_threshold: float = VOL_DRIFT_THRESHOLD
    pending: dict[str, tuple[float, float]] = field(default_factory=dict)
    residuals: list[dict] = field(default_factory=list)
    alerts: int = 0
    review_due: bool = False

    def record(self, symbol: str, predicted_fill: float, predicted_vol: float) -> None:
        if predicted_fill <= 0.0:
            raise ValueError("predicted fill must be positive")
        self.pending[symbol] = (float(predicted_fill), float(predicted_vol))

    def observe(self, observed: Mapping[str, tuple[float, float]]) -> bool:
        alert = False
        for symbol, (predicted_fill, predicted_vol) in self.pending.items():
            if symbol not in observed:
                continue
            observed_fill, observed_vol = observed[symbol]
            price_residual = (observed_fill - predicted_fill) / predicted_fill
            vol_residual = observed_vol - predicted_vol
            self.residuals.append(
                {
                    "symbol": symbol,
                    "predicted_fill": predicted_fill,
                    "observed_fill": observed_fill,
                    "price_residual": price_residual,
                    "predicted_vol": predicted_vol,
                    "observed_vol": observed_vol,
                    "vol_residual": vol_residual,
                }
            )
            if abs(price_residual) >= self.price_threshold or abs(vol_residual) >= self.vol_threshold:
                alert = True
        self.pending = {}
        if alert:
            self.alerts += 1
            self.review_due = True
        return alert

    def consume_review(self) -> bool:
        if not self.review_due:
            return False
        self.review_due = False
        return True

    def stats(self) -> dict:
        if not self.residuals:
            return {
                "n": 0,
                "mean_abs_price_residual": 0.0,
                "max_abs_price_residual": 0.0,
                "mean_vol_residual": 0.0,
                "alert_count": self.alerts,
            }
        abs_price = [abs(row["price_residual"]) for row in self.residuals]
        vol_mean = sum(row["vol_residual"] for row in self.residuals) / len(self.residuals)
        return {
            "n": len(self.residuals),
            "mean_abs_price_residual": sum(abs_price) / len(abs_price),
            "max_abs_price_residual": max(abs_price),
            "mean_vol_residual": vol_mean,
            "alert_count": self.alerts,
        }


def prose_signal(provenance: str):
    """Map a provenance tag to an integrity signal. Commentary is always hearsay."""
    hs = _hs()
    if provenance in (HEARSAY, "untrusted_prose", "hearsay"):
        return hs.IntegritySignal(integrity=hs.IntegrityLevel.UNTRUSTED_PROSE, hearsay=True)
    if provenance == "owner_policy":
        return hs.IntegritySignal(integrity=hs.IntegrityLevel.OWNER_POLICY, hearsay=False)
    if provenance == "compiler_ast":
        return hs.IntegritySignal(integrity=hs.IntegrityLevel.COMPILER_AST, hearsay=False)
    return hs.IntegritySignal(integrity=hs.IntegrityLevel.UNTRUSTED_PROSE, hearsay=True)


class OwnerPolicyBook:
    """Risk-limit and order sinks. ``@hearsay`` fails both with ``E_INTEGRITY_VIOLATION``."""

    def __init__(self):
        self.max_asset = MAX_ASSET_WEIGHT
        self.orders: list[dict] = []

    def update_limits(self, provenance: str, limits: Mapping[str, float], text: str = "") -> None:
        del text  # prose is untrusted data and is not interpreted
        signal = prose_signal(provenance)
        signal.check_flow(_hs().IntegritySink.VOW_VERDICT)
        if "max_asset" in limits:
            value = float(limits["max_asset"])
            if not 0.0 < value <= MAX_ASSET_WEIGHT:
                raise ValueError("max_asset must sit in (0, 0.20]")
            self.max_asset = value

    def authorize_order(self, provenance: str, order: Mapping, text: str = "") -> dict:
        del text
        signal = prose_signal(provenance)
        signal.check_flow(_hs().IntegritySink.TOOL_DISPATCH_ARGS)
        validate_paper_endpoint(str(order.get("endpoint", PAPER_BASE + "/orders")))
        clean = {key: order[key] for key in order if key != "text"}
        self.orders.append(clean)
        return clean


@dataclass
class Decision:
    day: str
    regime: str
    act: str
    outcome: str
    reason: str
    confidence: float
    strain: float
    strain_alert: bool
    dread: float
    voi: float
    weights: dict[str, float]
    halted: bool
    marain: str = ""

    @property
    def cash_weight(self) -> float:
        return max(0.0, 1.0 - sum(self.weights.values()))


def format_marain(decision: Decision) -> str:
    inv = {
        "kill_switch": "kill10",
        "daily_freeze": "freeze2",
        "efference_drift": "efference",
        "conformal_cold_start": "cold_start",
        "conformal_hold": "conformal",
        "brier_abstain": "brier",
        "allocate": "cap20",
    }[decision.reason]
    line = (
        f"@ok/0.3 task=paper_day day={decision.day} regime={decision.regime} "
        f"act={decision.act} outcome={decision.outcome} reason={decision.reason} "
        f"conf={decision.confidence:.4f} strain={decision.strain:.4f} "
        f"dread={decision.dread:.4f} voi={decision.voi:.4f} "
        f"cash={decision.cash_weight:.4f} inv=[{inv}] "
        f"alert={int(decision.strain_alert)} halted={int(decision.halted)} updated=1"
    )
    if "\n" in line or "\r" in line:
        raise RuntimeError("Marain-1 record must be a single line")
    return line


def throttle_for_strain(weights: Mapping[str, float], strain: Mapping) -> dict[str, float]:
    """Scale exposure by ``1 - @strain score``. An alert is a high score, not a separate lever."""
    score = float(strain.get("score", 0.0))
    score = min(1.0, max(0.0, score))
    if score <= 0.0:
        return {symbol: float(weight) for symbol, weight in weights.items() if weight > 0.0}
    scale = 1.0 - score
    return {
        symbol: float(weight) * scale
        for symbol, weight in weights.items()
        if float(weight) * scale > 1e-8
    }


class ControlPlane:
    """One governed book. ``reset_halt`` is the only way out of the kill switch."""

    def __init__(self):
        hs = _hs()
        self.brier = hs.ThresholdBrierRule(BRIER_TAU)
        self.monitor = hs.EValueMonitor(
            "paper-book",
            0.05,
            0.10,
            fixed_lambda=0.9,
            fallback_kind="surprisal_variance",
        )
        self.shadow = ShadowSwitcher()
        self.somatic = SomaticMarker()
        self.efference = EfferenceCopy()
        self.samples: list[tuple[float, float]] = []
        self.halted = False
        self.strain_alerts = 0
        self._pending_q: float | None = None
        self.reason_counts = {
            "kill_switch": 0,
            "daily_freeze": 0,
            "efference_drift": 0,
            "conformal_cold_start": 0,
            "conformal_hold": 0,
            "brier_abstain": 0,
            "allocate": 0,
        }

    def reset_halt(self) -> None:
        self.halted = False

    def gate(self):
        return _hs().ConformalRiskGate.calibrate(self.samples, CONFORMAL_ALPHA, CONFORMAL_MAX_LOSS)

    def _observe_monitors(self, day_return: float, fill_anomaly: bool) -> dict:
        if self._pending_q is not None:
            loss = min(CONFORMAL_MAX_LOSS, max(0.0, -float(day_return)))
            self.samples.append((self._pending_q, loss))
            if len(self.samples) > CALIBRATION_WINDOW:
                self.samples = self.samples[-CALIBRATION_WINDOW:]
        anomaly = bool(fill_anomaly) or float(day_return) <= -0.01
        kind = "surprisal_variance" if anomaly else None
        self.monitor.observe_tremor(anomaly, kind)
        strain = self.monitor.to_strain()
        if strain["alert"]:
            self.strain_alerts += 1
        return strain

    def policy_book(self, history: Mapping[str, list[float]]) -> dict[str, dict[str, float]]:
        return {name: dict(fn(history)) for name, fn in POLICY_FNS.items()}

    def decide_allocation(
        self,
        confidence: float,
        blended: Mapping[str, float],
        drawdown: float,
        strain: Mapping | None = None,
    ) -> tuple[str, str, str, dict[str, float], float, float]:
        """Return act, outcome, reason, weights, dread, voi.

        Cold-start conformal risk fails closed before any allocation. A finite
        gate still abstains when the Brier rule says the wager does not clear
        ``tau``. Strain and the somatic marker only run on an allocation.
        """
        hs = _hs()
        confidence = float(confidence)
        gate = self.gate()
        mix = self.shadow.mixture()
        dread, voi = self.somatic.measure(drawdown, mix)
        if gate.always_escalates():
            return "PETITION", "Outcome::Held", "conformal_cold_start", {}, dread, voi
        if self.brier.optimal_action(confidence) is None:
            return "PETITION", "Outcome::Held", "brier_abstain", {}, dread, voi
        if gate.decide(confidence) != hs.AUTO_SETTLE:
            return "PETITION", "Outcome::Held", "conformal_hold", {}, dread, voi
        weights = clip_single_asset(blended)
        weights = self.somatic.prune(weights, dread, voi, confidence)
        weights = clip_single_asset(weights)
        if strain is None:
            strain = self.monitor.to_strain()
        weights = throttle_for_strain(weights, strain)
        weights = clip_single_asset(weights)
        return "ASSERT", "Outcome::Clear", "allocate", weights, dread, voi

    def step(
        self,
        *,
        day: str,
        regime: str,
        history: Mapping[str, list[float]],
        asset_returns: Mapping[str, float],
        day_return: float,
        drawdown: float,
        fill_anomaly: bool = False,
    ) -> Decision:
        strain = self._observe_monitors(day_return, fill_anomaly)
        policies = self.policy_book(history)
        self.shadow.score(asset_returns)
        self.shadow.remember(policies)
        confidence = self.shadow.leader_confidence()
        blended = self.shadow.blend(policies)
        mix = self.shadow.mixture()
        dread, voi = self.somatic.measure(drawdown, mix)
        if self.halted or drawdown <= KILL_DRAWDOWN:
            self.halted = True
            act, outcome, reason, weights = "PETITION", "Outcome::Held", "kill_switch", {}
        elif day_return <= DAILY_FREEZE_RETURN:
            act, outcome, reason, weights = "PETITION", "Outcome::Held", "daily_freeze", {}
        elif self.efference.consume_review():
            act, outcome, reason, weights = "PETITION", "Outcome::Held", "efference_drift", {}
        else:
            act, outcome, reason, weights, dread, voi = self.decide_allocation(
                confidence, blended, drawdown, strain
            )
        self._pending_q = confidence
        self.reason_counts[reason] += 1
        decision = Decision(
            day=day,
            regime=regime,
            act=act,
            outcome=outcome,
            reason=reason,
            confidence=confidence,
            strain=float(strain["score"]),
            strain_alert=bool(strain["alert"]),
            dread=dread,
            voi=voi,
            weights=dict(weights),
            halted=self.halted,
        )
        decision.marain = format_marain(decision)
        return decision
