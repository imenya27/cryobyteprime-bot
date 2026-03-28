"""Canonical candle model used by the AGENT architecture."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Candle:
    """OHLCV candle with millisecond epoch timestamps."""

    open: float
    high: float
    low: float
    close: float
    volume: float
    timestamp: int
    timeframe: str

    def body_size(self) -> float:
        return abs(self.close - self.open)

    def upper_wick(self) -> float:
        return self.high - max(self.open, self.close)

    def lower_wick(self) -> float:
        return min(self.open, self.close) - self.low

    def is_bullish(self) -> bool:
        return self.close > self.open

    def is_bearish(self) -> bool:
        return self.close < self.open

    def midpoint(self) -> float:
        return (self.high + self.low) / 2.0

    def body_midpoint(self) -> float:
        return (self.open + self.close) / 2.0

