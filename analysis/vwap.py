"""VWAP utilities for model filters."""

from __future__ import annotations

from core.candle import Candle


def compute_vwap(candles: list[Candle], lookback: int = 20) -> float | None:
    if not candles:
        return None
    window = candles[-int(lookback) :]
    if not window:
        return None
    total_vol = 0.0
    total_pv = 0.0
    for c in window:
        vol = float(c.volume or 1.0)
        price = (float(c.high) + float(c.low) + float(c.close)) / 3.0
        total_vol += vol
        total_pv += price * vol
    if total_vol <= 0:
        return None
    return total_pv / total_vol
