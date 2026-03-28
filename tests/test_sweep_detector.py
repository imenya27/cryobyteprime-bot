"""Sweep detection tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityPool
from analysis.sweep_detector import SweepDetector
from tests.fixtures.sample_candles import make_candle


def test_returns_sweepevent_on_valid_wick_closeback():
    pool = LiquidityPool(level=100.0, type="SSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    candle = make_candle(100.2, 100.6, 99.8, 100.3)
    event = SweepDetector.detect_sweep(candle, pool, index=5)
    assert event is not None
    assert event.sweep_candle_index == 5


def test_returns_none_when_body_closes_through_pool():
    pool = LiquidityPool(level=100.0, type="SSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    candle = make_candle(100.2, 100.5, 99.7, 99.8)  # closes below SSL level
    assert SweepDetector.detect_sweep(candle, pool) is None


def test_classify_sweep_strength_values():
    pool = LiquidityPool(level=100.0, type="BSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    strong = make_candle(99.5, 100.25, 99.4, 99.8)
    weak = make_candle(99.5, 100.05, 99.4, 99.8)
    e1 = SweepDetector.detect_sweep(strong, pool)
    e2 = SweepDetector.detect_sweep(weak, pool)
    assert e1 is not None and e1.strength in {"STRONG", "MEDIUM", "WEAK"}
    assert e2 is not None and e2.strength in {"STRONG", "MEDIUM", "WEAK"}

