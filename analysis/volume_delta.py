"""Volume delta utilities for model filters."""

from __future__ import annotations

from core.candle import Candle


def compute_volume_delta(candles: list[Candle], lookback: int = 20) -> tuple[float, float]:
    if not candles:
        return 0.0, 0.0
    window = candles[-int(lookback) :]
    up = 0.0
    down = 0.0
    for c in window:
        vol = float(c.volume or 1.0)
        if float(c.close) >= float(c.open):
            up += vol
        else:
            down += vol
    total = up + down
    if total <= 0:
        return 0.0, 0.0
    delta = up - down
    return delta, delta / total
