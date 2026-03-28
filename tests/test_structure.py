"""Structure analyzer tests."""

from __future__ import annotations

from analysis.structure import StructureAnalyzer, SwingPoint, TrendBias
from tests.fixtures.sample_candles import make_candle


def _candles_from_highs_lows(highs, lows):
    candles = []
    for i, (high, low) in enumerate(zip(highs, lows)):
        close = (high + low) / 2.0
        open_ = close - 0.1
        candles.append(make_candle(open_, high, low, close, timestamp_ms=1_700_000_000_000 + i * 60_000))
    return candles


def test_detect_swing_highs_returns_correct_indices():
    highs = [1, 2, 5, 2, 1, 2, 6, 2, 1]
    lows = [0.5] * len(highs)
    candles = _candles_from_highs_lows(highs, lows)
    swings = StructureAnalyzer.detect_swing_highs(candles, lookback=1)
    indices = [s.index for s in swings]
    assert indices == [2, 6]


def test_classify_structure_bullish_hh_hl():
    swings = [
        SwingPoint(price=100, index=1, type="LOW", timeframe="M15"),
        SwingPoint(price=110, index=2, type="HIGH", timeframe="M15"),
        SwingPoint(price=105, index=3, type="LOW", timeframe="M15"),
        SwingPoint(price=115, index=4, type="HIGH", timeframe="M15"),
    ]
    assert StructureAnalyzer.classify_structure(swings) == TrendBias.BULLISH


def test_detect_bos_fires_on_valid_close_beyond_swing():
    highs = [100, 101, 105, 102, 101, 103, 106, 108]
    lows = [99, 99.5, 100, 100, 99.8, 101, 103, 104]
    candles = _candles_from_highs_lows(highs, lows)
    swings = StructureAnalyzer.detect_swing_highs(candles, lookback=1)
    bos_events = StructureAnalyzer.detect_bos(candles, swings)
    assert any(event.direction == "BULLISH" for event in bos_events)


def test_detect_choch_only_counter_trend():
    highs = [110, 108, 106, 104, 102, 101, 99, 98]
    lows = [109, 107, 105, 103, 100, 98, 95, 94]
    candles = _candles_from_highs_lows(highs, lows)
    swings = StructureAnalyzer.detect_swing_lows(candles, lookback=1) + StructureAnalyzer.detect_swing_highs(candles, lookback=1)
    choch = StructureAnalyzer.detect_choch(candles, swings, TrendBias.BULLISH)
    assert all(event.direction == "BEARISH" for event in choch)

