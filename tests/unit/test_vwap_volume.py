from __future__ import annotations

from analysis.volume_delta import compute_volume_delta
from analysis.vwap import compute_vwap
from core.candle import Candle


def _candles(n: int, base: float = 100.0) -> list[Candle]:
    candles = []
    for i in range(n):
        price = base + i * 0.1
        candles.append(
            Candle(
                open=price,
                high=price + 0.2,
                low=price - 0.2,
                close=price + 0.05,
                volume=1.0,
                timestamp=1_700_000_000_000 + i * 60_000,
                timeframe="M1",
            )
        )
    return candles


def test_compute_vwap_returns_value():
    candles = _candles(10)
    vwap = compute_vwap(candles, lookback=5)
    assert vwap is not None
    assert vwap > 0


def test_volume_delta_ratio_bounds():
    candles = _candles(10)
    delta, ratio = compute_volume_delta(candles, lookback=10)
    assert delta >= 0
    assert -1.0 <= ratio <= 1.0
