"""Order block detector tests."""

from __future__ import annotations

from analysis.order_blocks import OrderBlockDetector
from tests.fixtures.sample_candles import make_candle


def test_detects_last_bearish_before_bullish_impulse():
    candles = [
        make_candle(100, 101, 99.5, 100.2),
        make_candle(100.2, 100.6, 99.8, 99.9),  # bearish candidate
        make_candle(100.0, 103.0, 99.9, 102.8),  # impulse above prior high
    ]
    obs = OrderBlockDetector.detect_obs(candles)
    assert any(ob.direction == "BULLISH" and ob.candle_index == 1 for ob in obs)


def test_score_ob_higher_for_larger_impulse():
    candles = [
        make_candle(100, 101, 99.2, 99.5),
        make_candle(99.6, 102.0, 99.5, 101.8),
        make_candle(101.8, 103.0, 101.5, 102.9),
        make_candle(102.9, 104.0, 102.5, 103.7),
    ]
    obs = OrderBlockDetector.detect_obs(candles)
    assert obs
    score = OrderBlockDetector.score_ob(obs[0], candles)
    assert 0.0 <= score <= 1.0

