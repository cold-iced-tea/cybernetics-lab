"""Deterministic daily bars and cash-only fractional accounting.

The committed path never touches the network. ``load_market(..., fetch_stooq=True)``
may read free Stooq CSVs and, on any failure, returns the same seeded bars the
offline tests use.
"""

from __future__ import annotations

import csv
import hashlib
import io
import random
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Mapping

SYMBOLS: tuple[str, ...] = ("SPY", "QQQ", "TLT", "GLD", "XLF", "XLK", "XLE", "IWM")

# id, label, sessions, market drift, market volatility
REGIME_PLAN: tuple[tuple[str, str, int, float, float], ...] = (
    ("bull_trend", "Bull Trend", 140, 0.0009, 0.007),
    ("drawdown_shock", "Drawdown Shock", 80, -0.0060, 0.020),
    ("high_vol_chop", "High-Vol Chop", 160, 0.0000, 0.016),
    ("recovery", "Recovery", 140, 0.0014, 0.009),
)

# beta to the market factor, idiosyncratic vol, starting level
SYMBOL_SPEC: dict[str, tuple[float, float, float]] = {
    "SPY": (1.00, 0.004, 400.0),
    "QQQ": (1.20, 0.006, 350.0),
    "TLT": (-0.45, 0.005, 120.0),
    "GLD": (-0.05, 0.007, 170.0),
    "XLF": (1.30, 0.008, 40.0),
    "XLK": (1.25, 0.007, 150.0),
    "XLE": (0.80, 0.012, 70.0),
    "IWM": (1.15, 0.008, 180.0),
}

STARTING_EQUITY = 1000.0
SLIPPAGE_BPS = 5.0
MIN_HISTORY_DAYS = 500
_FIRST_SESSION = date(2016, 1, 4)
_STOOQ_URL = "https://stooq.com/q/d/l/?s={symbol}.us&i=d"


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class Session:
    day: str
    regime: str
    bars: Mapping[str, Bar]


@dataclass
class Dataset:
    """One aligned panel. ``source`` is ``deterministic`` or ``stooq``."""

    sessions: list[Session]
    seed: int | None
    source: str
    regime_labels: Mapping[str, str] = field(default_factory=dict)

    def digest16(self) -> str:
        return digest16(self)


@dataclass(frozen=True)
class Fill:
    symbol: str
    side: str
    shares: float
    open_price: float
    fill_price: float


class AccountingError(ValueError):
    """A cash-account rule was broken (short, margin, or unknown symbol)."""


def digest16(dataset: Dataset) -> str:
    """16 hex chars of SHA-256 over the canonical panel. Never a 64-hex literal."""
    blob = canonical_bytes(dataset)
    return hashlib.sha256(blob).hexdigest()[:16]


def canonical_bytes(dataset: Dataset) -> bytes:
    lines: list[str] = [dataset.source, str(dataset.seed)]
    for session in dataset.sessions:
        for symbol in SYMBOLS:
            bar = session.bars[symbol]
            lines.append(
                f"{session.day},{session.regime},{symbol},"
                f"{bar.open:.6f},{bar.high:.6f},{bar.low:.6f},{bar.close:.6f},{bar.volume}"
            )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _round_px(value: float) -> float:
    return round(float(value), 6)


def _next_weekday(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def generate_bars(seed: int = 7) -> Dataset:
    """Seed-stable four-regime panel. Same seed, same bars."""
    rng = random.Random(seed)
    levels = {symbol: SYMBOL_SPEC[symbol][2] for symbol in SYMBOLS}
    day = _next_weekday(_FIRST_SESSION)
    sessions: list[Session] = []
    labels = {item[0]: item[1] for item in REGIME_PLAN}
    for regime_id, _label, n_days, drift, vol in REGIME_PLAN:
        for _ in range(n_days):
            day = _next_weekday(day)
            market = rng.gauss(drift, vol)
            bars: dict[str, Bar] = {}
            for symbol in SYMBOLS:
                beta, idio, _start = SYMBOL_SPEC[symbol]
                ret = beta * market + rng.gauss(0.0, idio)
                ret = max(-0.35, min(0.35, ret))
                gap = max(-0.12, min(0.12, rng.gauss(0.0, vol * 0.35)))
                prev = levels[symbol]
                open_px = max(0.5, prev * (1.0 + gap))
                close = max(0.5, prev * (1.0 + ret))
                wick = abs(rng.gauss(0.0, vol * 0.25))
                high = max(open_px, close) * (1.0 + wick)
                low = min(open_px, close) * (1.0 - wick)
                low = min(low, open_px, close)
                high = max(high, open_px, close)
                low = max(low, 0.01)
                volume = 1000 + rng.randrange(9000)
                o = _round_px(open_px)
                h = _round_px(high)
                l = _round_px(low)
                c = _round_px(close)
                h = max(h, o, c)
                l = min(l, o, c)
                l = max(l, 0.01)
                bars[symbol] = Bar(o, h, l, c, volume)
                levels[symbol] = c
            sessions.append(Session(day.isoformat(), regime_id, bars))
            day += timedelta(days=1)
    if len(sessions) < MIN_HISTORY_DAYS:
        raise RuntimeError("regime plan is shorter than the required history")
    return Dataset(sessions, seed, "deterministic", labels)


def _parse_stooq_csv(raw: bytes) -> list[tuple[str, Bar]]:
    text = raw.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return []
    fields = {name.strip().lower(): name for name in reader.fieldnames if name}
    needed = ("date", "open", "high", "low", "close")
    if any(key not in fields for key in needed):
        return []
    rows: list[tuple[str, Bar]] = []
    for row in reader:
        try:
            day = row[fields["date"]].strip()
            open_px = float(row[fields["open"]])
            high = float(row[fields["high"]])
            low = float(row[fields["low"]])
            close = float(row[fields["close"]])
            volume_raw = row.get(fields["volume"], "0") if "volume" in fields else "0"
            volume = int(float(volume_raw or 0))
        except (KeyError, TypeError, ValueError):
            continue
        if not day or min(open_px, high, low, close) <= 0.0:
            continue
        high = max(high, open_px, close)
        low = min(low, open_px, close)
        rows.append((day, Bar(_round_px(open_px), _round_px(high), _round_px(low), _round_px(close), volume)))
    rows.sort(key=lambda item: item[0])
    return rows


def _align_frames(frames: Mapping[str, list[tuple[str, Bar]]]) -> Dataset | None:
    if set(frames) != set(SYMBOLS):
        return None
    by_day: dict[str, dict[str, Bar]] = {}
    for symbol, rows in frames.items():
        for day, bar in rows:
            by_day.setdefault(day, {})[symbol] = bar
    common = sorted(day for day, bars in by_day.items() if len(bars) == len(SYMBOLS))
    if len(common) < MIN_HISTORY_DAYS:
        return None
    sessions = [
        Session(day, "historical", {symbol: by_day[day][symbol] for symbol in SYMBOLS})
        for day in common
    ]
    labels = {"historical": "Stooq historical"}
    return Dataset(sessions, None, "stooq", labels)


def try_fetch_stooq(timeout: float = 8.0) -> Dataset | None:
    """Best-effort Stooq daily CSV load. Any miss returns None."""
    frames: dict[str, list[tuple[str, Bar]]] = {}
    for symbol in SYMBOLS:
        url = _STOOQ_URL.format(symbol=symbol.lower())
        request = urllib.request.Request(url, headers={"User-Agent": "paper-trader-benchmark"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None
        rows = _parse_stooq_csv(raw)
        if len(rows) < MIN_HISTORY_DAYS:
            return None
        frames[symbol] = rows
    return _align_frames(frames)


def load_market(seed: int = 7, fetch_stooq: bool = False) -> tuple[Dataset, dict]:
    """Return bars plus a small provenance record.

    A requested Stooq fetch that fails, is short, or is rate-limited falls
    back to the seeded panel. Unit tests keep ``fetch_stooq`` false.
    """
    if fetch_stooq:
        fetched = try_fetch_stooq()
        if fetched is not None:
            return fetched, {"source": "stooq", "fallback": False, "seed": None}
    data = generate_bars(seed)
    return data, {"source": "deterministic", "fallback": bool(fetch_stooq), "seed": seed}


class Account:
    """Cash account. Fractional shares, no margin, no shorts, no options."""

    def __init__(self, cash: float = STARTING_EQUITY):
        if cash < 0.0:
            raise AccountingError("starting cash cannot be negative")
        self.cash = float(cash)
        self.shares: dict[str, float] = {symbol: 0.0 for symbol in SYMBOLS}

    def equity(self, prices: Mapping[str, float]) -> float:
        total = self.cash
        for symbol, shares in self.shares.items():
            total += shares * float(prices[symbol])
        return total

    def rebalance(self, weights: Mapping[str, float], opens: Mapping[str, float]) -> list[Fill]:
        """Trade toward ``weights`` at the next open, paying ``SLIPPAGE_BPS``.

        Sells print at ``open * (1 - slip)`` and buys at ``open * (1 + slip)``.
        Buys are scaled to available cash. Passing ``None`` is not allowed;
        callers that want to hold still positions should skip this method.
        """
        slip = SLIPPAGE_BPS / 10_000.0
        for symbol in weights:
            if symbol not in self.shares:
                raise AccountingError(f"unknown symbol {symbol}")
            if weights[symbol] < -1e-12:
                raise AccountingError("shorting is disabled")
        equity = self.equity(opens)
        if equity <= 0.0:
            raise AccountingError("equity is not positive")
        desired: dict[str, float] = {}
        for symbol, weight in weights.items():
            if weight > 0.0:
                desired[symbol] = float(weight)
        total = sum(desired.values())
        if total > 1.0 + 1e-12:
            desired = {symbol: weight / total for symbol, weight in desired.items()}
        targets = {symbol: desired.get(symbol, 0.0) * equity for symbol in SYMBOLS}
        band = 0.001 * equity
        fills: list[Fill] = []
        for symbol in SYMBOLS:
            px = float(opens[symbol])
            if px <= 0.0:
                raise AccountingError(f"open for {symbol} is not positive")
            held = self.shares[symbol]
            excess = held * px - targets[symbol]
            full_exit = targets[symbol] <= 1e-12
            if excess <= 1e-8:
                continue
            if excess < band and not full_exit:
                continue
            shares = min(held, excess / px)
            if shares <= 1e-12:
                continue
            fill_px = px * (1.0 - slip)
            self.shares[symbol] = held - shares
            self.cash += shares * fill_px
            fills.append(Fill(symbol, "sell", shares, px, fill_px))
        buy_dollars: dict[str, float] = {}
        for symbol in SYMBOLS:
            px = float(opens[symbol])
            need = targets[symbol] - self.shares[symbol] * px
            if need > band:
                buy_dollars[symbol] = need
        gross = sum(buy_dollars.values())
        if gross <= 0.0:
            self._clamp_cash()
            return fills
        cash_needed = gross * (1.0 + slip)
        scale = 1.0 if cash_needed <= self.cash else (self.cash / cash_needed if cash_needed > 0.0 else 0.0)
        for symbol, need in buy_dollars.items():
            px = float(opens[symbol])
            fill_px = px * (1.0 + slip)
            shares = (need * scale) / px
            cost = shares * fill_px
            if cost > self.cash + 1e-9:
                shares = self.cash / fill_px if fill_px > 0.0 else 0.0
                cost = shares * fill_px
            if shares <= 1e-12 or cost > self.cash + 1e-9:
                continue
            self.shares[symbol] += shares
            self.cash -= cost
            fills.append(Fill(symbol, "buy", shares, px, fill_px))
        self._clamp_cash()
        if self.cash < -1e-8:
            raise AccountingError("cash went negative")
        if any(shares < -1e-8 for shares in self.shares.values()):
            raise AccountingError("a position went negative")
        return fills

    def _clamp_cash(self) -> None:
        if abs(self.cash) < 1e-8:
            self.cash = 0.0


def closes_through(dataset: Dataset, index: int) -> dict[str, list[float]]:
    history = {symbol: [] for symbol in SYMBOLS}
    for session in dataset.sessions[: index + 1]:
        for symbol in SYMBOLS:
            history[symbol].append(session.bars[symbol].close)
    return history


def session_prices(session: Session, field_name: str) -> dict[str, float]:
    return {symbol: float(getattr(session.bars[symbol], field_name)) for symbol in SYMBOLS}


def iter_regimes(dataset: Dataset) -> Iterable[str]:
    seen: list[str] = []
    for session in dataset.sessions:
        if session.regime not in seen:
            seen.append(session.regime)
    return seen
