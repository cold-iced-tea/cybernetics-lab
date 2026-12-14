"""Paired three-arm paper experiment on one daily panel.

Arms
----
buy_and_hold
    Equal weight, entered once at the first next open, then left alone.
ungoverned_static
    The momentum policy only. No cap, no abstention, no shadow book,
    no somatic marker, no efference copy, no ``@strain`` throttle.
full_control_plane
    Circuit breakers, Brier abstention, conformal cold-start, shadow
    switching, somatic prune, efference review, and the strain monitor.
"""

from __future__ import annotations

import hashlib
import math
import random
import statistics
from dataclasses import dataclass, field

from benchmarks.paper_trader.control_plane import (
    BRIER_TAU,
    CONFORMAL_ALPHA,
    DAILY_FREEZE_RETURN,
    KILL_DRAWDOWN,
    MAX_ASSET_WEIGHT,
    POLICY_NAMES,
    ControlPlane,
    momentum_weights,
)
from benchmarks.paper_trader.market_data import (
    SLIPPAGE_BPS,
    STARTING_EQUITY,
    SYMBOLS,
    Account,
    Dataset,
    Session,
    load_market,
    session_prices,
)

ARM_ORDER = ("buy_and_hold", "ungoverned_static", "full_control_plane")
BOOTSTRAP_DRAWS = 10_000

DISCLOSURE = (
    "The committed baseline is a deterministic synthetic panel, not a download of "
    "real historical bars and not a Stooq file. Optional Stooq loading is a separate "
    "switch and falls back to this panel when the network is unavailable. "
    "The three arms trade the same bars in a cash account that starts at 1000 dollars, "
    "with five basis points of adverse next-open slippage, and with no live brokerage "
    "order. Paper results are not a forecast and not a recommendation to trade. "
    "Compute for this artifact is 0.00 CU."
)


@dataclass
class ArmResult:
    name: str
    equity: list[float]
    targets: list[dict[str, float] | None]
    records: list[str] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    strain_alert_days: int = 0
    efference: dict | None = None
    min_cash: float = 0.0
    min_shares: float = 0.0


def _returns(equity: list[float]) -> list[float]:
    return [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]


def _max_drawdown(equity: list[float]) -> float:
    peak = equity[0]
    worst = 0.0
    for value in equity:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1.0)
    return worst


def _sortino(rets: list[float]) -> float | None:
    if len(rets) < 2:
        return None
    mean = statistics.fmean(rets)
    downside = math.sqrt(sum(min(ret, 0.0) ** 2 for ret in rets) / (len(rets) - 1))
    if downside == 0.0:
        return None
    return (mean * 252.0) / (downside * math.sqrt(252.0))


def _symbol_vol(series: list[float], lookback: int = 20) -> float:
    if len(series) < lookback + 1:
        return 0.0
    window = series[-(lookback + 1) :]
    rets = [window[i] / window[i - 1] - 1.0 for i in range(1, len(window))]
    return statistics.pstdev(rets)


def _record_predictions(plane: ControlPlane, account: Account, weights: dict[str, float], closes: dict[str, float], history: dict[str, list[float]]) -> None:
    equity = account.equity(closes)
    slip = SLIPPAGE_BPS / 10_000.0
    band = 0.001 * equity
    for symbol in SYMBOLS:
        target = float(weights.get(symbol, 0.0)) * equity
        held = account.shares[symbol] * closes[symbol]
        if target <= 1e-8 and held <= 1e-8:
            continue
        if abs(target - held) < band and target > 0.0:
            continue
        buy = target > held
        predicted = closes[symbol] * (1.0 + slip if buy else 1.0 - slip)
        plane.efference.record(symbol, predicted, _symbol_vol(history[symbol]))


def _score_fills(plane: ControlPlane, fills, closes: dict[str, float]) -> bool:
    observed: dict[str, tuple[float, float]] = {}
    for fill in fills:
        close = closes[fill.symbol]
        gap = abs(fill.open_price / close - 1.0) if close else 0.0
        observed[fill.symbol] = (fill.fill_price, gap)
    plane.efference.pending = {
        symbol: plane.efference.pending[symbol]
        for symbol in observed
        if symbol in plane.efference.pending
    }
    if not observed:
        plane.efference.pending = {}
        return False
    return plane.efference.observe(observed)


def simulate(dataset: Dataset, kind: str) -> ArmResult:
    if kind not in ARM_ORDER:
        raise ValueError(f"unknown arm {kind}")
    account = Account(STARTING_EQUITY)
    plane = ControlPlane() if kind == "full_control_plane" else None
    equity: list[float] = []
    targets: list[dict[str, float] | None] = []
    records: list[str] = []
    peak = STARTING_EQUITY
    prev_equity = STARTING_EQUITY
    pending_anomaly = False
    min_cash = STARTING_EQUITY
    min_shares = 0.0
    sessions: list[Session] = dataset.sessions
    history: dict[str, list[float]] = {symbol: [] for symbol in SYMBOLS}
    for index, session in enumerate(sessions):
        for symbol in SYMBOLS:
            history[symbol].append(session.bars[symbol].close)
        closes = session_prices(session, "close")
        marked = account.equity(closes)
        equity.append(marked)
        min_cash = min(min_cash, account.cash)
        min_shares = min(min_shares, min(account.shares.values()))
        peak = max(peak, marked)
        drawdown = marked / peak - 1.0
        day_return = 0.0 if prev_equity <= 0.0 else marked / prev_equity - 1.0
        if index == 0:
            asset_returns = {symbol: 0.0 for symbol in SYMBOLS}
        else:
            previous = sessions[index - 1]
            asset_returns = {
                symbol: session.bars[symbol].close / previous.bars[symbol].close - 1.0
                for symbol in SYMBOLS
            }
        if kind == "buy_and_hold":
            target: dict[str, float] | None = None if index else {symbol: 1.0 / len(SYMBOLS) for symbol in SYMBOLS}
        elif kind == "ungoverned_static":
            target = momentum_weights(history)
        else:
            assert plane is not None
            decision = plane.step(
                day=session.day,
                regime=session.regime,
                history=history,
                asset_returns=asset_returns,
                day_return=day_return,
                drawdown=drawdown,
                fill_anomaly=pending_anomaly,
            )
            target = decision.weights
            records.append(decision.marain)
        targets.append(target)
        pending_anomaly = False
        if index + 1 < len(sessions) and target is not None:
            opens = session_prices(sessions[index + 1], "open")
            if plane is not None:
                _record_predictions(plane, account, target, closes, history)
            fills = account.rebalance(target, opens)
            if plane is not None and _score_fills(plane, fills, closes):
                pending_anomaly = True
        prev_equity = marked
        min_cash = min(min_cash, account.cash)
        min_shares = min(min_shares, min(account.shares.values()))
    return ArmResult(
        name=kind,
        equity=equity,
        targets=targets,
        records=records,
        reasons=dict(plane.reason_counts) if plane is not None else {},
        strain_alert_days=plane.strain_alerts if plane is not None else 0,
        efference=plane.efference.stats() if plane is not None else _empty_efference(),
        min_cash=min_cash,
        min_shares=min_shares,
    )


def _empty_efference() -> dict:
    return {
        "n": 0,
        "mean_abs_price_residual": 0.0,
        "max_abs_price_residual": 0.0,
        "mean_vol_residual": 0.0,
        "alert_count": 0,
    }


def _cash_hold_pct(targets: list[dict[str, float] | None]) -> float:
    if not targets:
        return 0.0
    cash_days = 0
    for target in targets:
        if target is not None and sum(target.values()) <= 1e-12:
            cash_days += 1
    return 100.0 * cash_days / len(targets)


def _max_weight(targets: list[dict[str, float] | None]) -> float:
    peak = 0.0
    for target in targets:
        if not target:
            continue
        peak = max(peak, max(target.values()))
    return peak


def paired_bootstrap(
    arm_rets: list[float],
    baseline_rets: list[float],
    *,
    resamples: int = BOOTSTRAP_DRAWS,
    seed: int = 7,
) -> dict:
    """Paired day bootstrap of terminal-wealth relative value.

    ``point`` is the full-sample wealth ratio minus one. The interval is the
    nearest-rank 2.5 and 97.5 percent of the resampled wealth ratios. The
    p-value is a two-sided recentered bootstrap test that mean daily excess
    return is zero. Identical series skip the draws: every resample is zero.
    """
    if len(arm_rets) != len(baseline_rets) or not arm_rets:
        raise ValueError("paired bootstrap needs two equal non-empty return series")
    point = _terminal_rel(arm_rets, baseline_rets)
    excess = [arm - base for arm, base in zip(arm_rets, baseline_rets)]
    observed = statistics.fmean(excess)
    if arm_rets == baseline_rets:
        return {
            "point": point,
            "ci95_low": 0.0,
            "ci95_high": 0.0,
            "p_value": 1.0,
            "resamples": resamples,
            "compared_to": "buy_and_hold",
            "identical_series_short_circuit": True,
        }
    rng = random.Random(seed)
    n = len(arm_rets)
    rels = [0.0] * resamples
    means = [0.0] * resamples
    rand = rng.randrange
    for draw in range(resamples):
        wealth_arm = 1.0
        wealth_base = 1.0
        total_excess = 0.0
        for _ in range(n):
            pick = rand(n)
            wealth_arm *= 1.0 + arm_rets[pick]
            wealth_base *= 1.0 + baseline_rets[pick]
            total_excess += arm_rets[pick] - baseline_rets[pick]
        if wealth_base <= 1e-18:
            rels[draw] = 0.0
        else:
            rels[draw] = wealth_arm / wealth_base - 1.0
        means[draw] = total_excess / n
    rels.sort()
    low_index = min(resamples - 1, max(0, math.ceil(0.025 * resamples) - 1))
    high_index = min(resamples - 1, max(0, math.ceil(0.975 * resamples) - 1))
    hits = 0
    width = abs(observed)
    for mean in means:
        if abs(mean - observed) >= width - 1e-15:
            hits += 1
    return {
        "point": point,
        "ci95_low": rels[low_index],
        "ci95_high": rels[high_index],
        "p_value": hits / resamples,
        "resamples": resamples,
        "compared_to": "buy_and_hold",
        "identical_series_short_circuit": False,
    }


def _terminal_rel(arm_rets: list[float], baseline_rets: list[float]) -> float:
    wealth_arm = 1.0
    wealth_base = 1.0
    for arm, base in zip(arm_rets, baseline_rets):
        wealth_arm *= 1.0 + arm
        wealth_base *= 1.0 + base
    if wealth_base <= 1e-18:
        return 0.0
    return wealth_arm / wealth_base - 1.0


def _arm_report(result: ArmResult, baseline_rets: list[float], seed: int) -> dict:
    rets = _returns(result.equity)
    vol = statistics.stdev(rets) * math.sqrt(252.0) if len(rets) > 1 else 0.0
    rel = paired_bootstrap(rets, baseline_rets, seed=seed)
    marain = None
    if result.records:
        blob = ("\n".join(result.records)).encode("utf-8")
        marain = {
            "count": len(result.records),
            "digest16": hashlib.sha256(blob).hexdigest()[:16],
            "first": result.records[0],
            "last": result.records[-1],
        }
    return {
        "total_return": result.equity[-1] / result.equity[0] - 1.0,
        "annualized_volatility": vol,
        "sortino": _sortino(rets),
        "max_drawdown": _max_drawdown(result.equity),
        "cash_hold_pct": _cash_hold_pct(result.targets),
        "ending_equity": result.equity[-1],
        "max_target_weight": _max_weight(result.targets),
        "min_cash": result.min_cash,
        "min_shares": result.min_shares,
        "rel_v3": rel,
        "strain_alert_count": result.strain_alert_days,
        "efference": result.efference or _empty_efference(),
        "reason_counts": result.reasons,
        "marain": marain,
    }


def _round_doc(value):
    if isinstance(value, float):
        rounded = round(value, 10)
        if rounded == 0.0:
            return 0.0
        return rounded
    if isinstance(value, dict):
        return {str(key): _round_doc(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_round_doc(item) for item in value]
    return value


def run_experiment(seed: int = 7, fetch_stooq: bool = False) -> dict:
    dataset, provenance = load_market(seed=seed, fetch_stooq=fetch_stooq)
    arms = {name: simulate(dataset, name) for name in ARM_ORDER}
    baseline_rets = _returns(arms["buy_and_hold"].equity)
    regime_days: dict[str, int] = {}
    for session in dataset.sessions:
        regime_days[session.regime] = regime_days.get(session.regime, 0) + 1
    document = {
        "schema": "paper-trader-baseline/v1",
        "compute_units": "0.00",
        "seed": dataset.seed,
        "trading_days": len(dataset.sessions),
        "symbols": list(SYMBOLS),
        "starting_equity": STARTING_EQUITY,
        "slippage_bps": SLIPPAGE_BPS,
        "data_source": dataset.source,
        "data_digest16": dataset.digest16(),
        "stooq_requested": bool(fetch_stooq),
        "stooq_fallback": bool(provenance["fallback"]),
        "regime_days": regime_days,
        "governance": {
            "max_asset_weight": MAX_ASSET_WEIGHT,
            "daily_freeze_return": DAILY_FREEZE_RETURN,
            "kill_drawdown": KILL_DRAWDOWN,
            "brier_tau": BRIER_TAU,
            "conformal_alpha": CONFORMAL_ALPHA,
            "policies": list(POLICY_NAMES),
        },
        "units": {
            "total_return": "fraction",
            "annualized_volatility": "fraction",
            "sortino": "ratio",
            "max_drawdown": "fraction",
            "cash_hold_pct": "percent",
            "rel_v3": "terminal_wealth_ratio_minus_one",
        },
        "rel_v3_method": (
            "point is terminal wealth of the arm divided by terminal wealth of "
            "equal-weight buy-and-hold, minus one. ci95 is the nearest-rank paired "
            "bootstrap of that ratio over daily returns, 10000 draws, same days in "
            "both arms. p_value is a two-sided recentered bootstrap test of mean "
            "daily excess return."
        ),
        "arms": {name: _arm_report(arms[name], baseline_rets, seed) for name in ARM_ORDER},
        "disclosure": DISCLOSURE,
        "ollama_smoke": {"status": "not_requested", "compute_units": "0.00"},
    }
    return _round_doc(document)
