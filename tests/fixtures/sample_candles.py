"""Synthetic candle builders for deterministic unit tests."""

from __future__ import annotations

from core.candle import Candle


_LAST_TS = 1_700_000_000_000


def _tf_ms(timeframe: str) -> int:
    mapping = {"M1": 60_000, "M5": 300_000, "M15": 900_000, "H1": 3_600_000, "H4": 14_400_000}
    return mapping.get(timeframe.upper(), 900_000)


def make_candle(
    open: float,
    high: float,
    low: float,
    close: float,
    timestamp_ms: int | None = None,
    timeframe: str = "M15",
) -> Candle:
    """Create one candle, auto-incrementing timestamp when omitted."""
    global _LAST_TS
    if timestamp_ms is None:
        _LAST_TS += _tf_ms(timeframe)
        timestamp_ms = _LAST_TS
    return Candle(
        open=float(open),
        high=float(high),
        low=float(low),
        close=float(close),
        volume=1.0,
        timestamp=int(timestamp_ms),
        timeframe=timeframe,
    )


def make_bullish_sequence(n: int = 10, start_price: float = 100.0, step: float = 0.5) -> list[Candle]:
    """Create ascending candles with HH/HL structure."""
    candles: list[Candle] = []
    price = start_price
    for _ in range(n):
        o = price
        c = price + step * 0.7
        h = c + step * 0.6
        l = o - step * 0.4
        candles.append(make_candle(o, h, l, c))
        price += step
    return candles


def make_bearish_sequence(n: int = 10, start_price: float = 200.0, step: float = 0.5) -> list[Candle]:
    """Create descending candles with LH/LL structure."""
    candles: list[Candle] = []
    price = start_price
    for _ in range(n):
        o = price
        c = price - step * 0.7
        h = o + step * 0.4
        l = c - step * 0.6
        candles.append(make_candle(o, h, l, c))
        price -= step
    return candles


def make_equal_lows(price: float = 100.0, n: int = 3, gap: float = 5) -> list[Candle]:
    """Create candles sharing the same low level."""
    candles: list[Candle] = []
    for i in range(n):
        base = price + i * gap
        candles.append(make_candle(base + 0.8, base + 1.2, price, base + 1.0))
    return candles


def make_equal_highs(price: float = 200.0, n: int = 3, gap: float = 5) -> list[Candle]:
    """Create candles sharing the same high level."""
    candles: list[Candle] = []
    for i in range(n):
        base = price - i * gap
        candles.append(make_candle(base - 1.0, price, base - 1.4, base - 0.8))
    return candles


def make_fvg_sequence(direction: str = "bullish") -> list[Candle]:
    """Create 3 candles containing one valid FVG."""
    if direction.lower() == "bullish":
        c1 = make_candle(100.0, 101.0, 99.5, 100.8)
        c2 = make_candle(101.2, 102.0, 100.9, 101.8)
        c3 = make_candle(104.0, 105.0, 103.5, 104.8)
        return [c1, c2, c3]
    c1 = make_candle(105.0, 106.0, 104.8, 105.2)
    c2 = make_candle(104.5, 105.0, 103.8, 104.0)
    c3 = make_candle(101.0, 102.0, 100.5, 101.2)
    return [c1, c2, c3]


def make_sweep_candle(
    pool_level: float, direction: str = "bullish", wick_pips: float = 6
) -> Candle:
    """Create a valid sweep candle that wicks through then closes back inside."""
    wick = wick_pips * 0.01
    if direction.lower() == "bullish":
        return make_candle(pool_level + 0.3, pool_level + 0.6, pool_level - wick, pool_level + 0.2)
    return make_candle(pool_level - 0.3, pool_level + wick, pool_level - 0.6, pool_level - 0.2)

