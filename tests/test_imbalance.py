"""FVG detection tests."""

from __future__ import annotations

from analysis.imbalance import FVG, FVGDetector
from tests.fixtures.sample_candles import make_fvg_sequence, make_candle


def test_detect_fvgs_bullish_and_bearish():
    bullish = FVGDetector.detect_fvgs(make_fvg_sequence("bullish"))
    bearish = FVGDetector.detect_fvgs(make_fvg_sequence("bearish"))
    assert any(f.direction == "BULLISH" for f in bullish)
    assert any(f.direction == "BEARISH" for f in bearish)


def test_rejects_small_gaps():
    candles = [
        make_candle(100, 101, 99.5, 100.5),
        make_candle(100.5, 101.2, 100.1, 100.8),
        make_candle(101.1, 101.4, 101.01, 101.2),  # tiny gap
    ]
    fvgs = FVGDetector.detect_fvgs(candles)
    assert len(fvgs) == 0


def test_is_mitigated_after_price_hits_50pct():
    fvg = FVG(
        top=110.0,
        bottom=100.0,
        midpoint=105.0,
        direction="BULLISH",
        candle_index=0,
        is_mitigated=False,
        size_pips=100.0,
        timeframe="M15",
    )
    candles = [
        make_candle(111, 112, 110, 111),
        make_candle(110, 111, 104.8, 105.2),
    ]
    assert FVGDetector.is_mitigated(fvg, candles) is True

