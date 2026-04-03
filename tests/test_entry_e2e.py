from __future__ import annotations

from analysis.confluence import ConfluenceResult
from analysis.liquidity import LiquidityPool
from analysis.sweep_detector import SweepEvent
from entry.model_a import ModelAEngine
from entry.model_b import ModelBEngine
from tests.fixtures.sample_candles import make_bullish_sequence, make_candle


def test_entry_models_end_to_end():
    pool = LiquidityPool(level=100.0, type="SSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    confluence = ConfluenceResult(score=5, breakdown={"x": True}, pool=pool, recommendation="")
    mtf = make_bullish_sequence(60, 100, 0.3)
    htf = make_bullish_sequence(40, 100, 0.2)

    signal_a = ModelAEngine.evaluate(
        pool=pool,
        confluence_result=confluence,
        htf_candles=htf,
        mtf_candles=mtf,
        account_balance=10_000,
    )
    assert signal_a is not None

    ltf = [
        make_candle(100.3, 100.6, 99.8, 100.4),  # sweep candle
        make_candle(100.5, 101.0, 100.1, 100.8),
        make_candle(100.8, 102.0, 100.7, 101.5),
        make_candle(104.7, 106.0, 104.5, 105.2),
        make_candle(105.1, 106.2, 104.8, 105.9),
        make_candle(106.0, 111.0, 105.5, 110.5),  # CHoCH
        make_candle(110.2, 111.2, 109.9, 110.8),
    ]
    sweep = SweepEvent(
        pool=pool,
        sweep_candle_index=0,
        sweep_low=ltf[0].low,
        sweep_high=ltf[0].high,
        wick_size_pips=8.0,
        body_close=ltf[0].close,
        strength="MEDIUM",
        timestamp=ltf[0].timestamp,
    )
    signal_b = ModelBEngine.evaluate(
        sweep_event=sweep,
        ltf_candles=ltf,
        mtf_candles=mtf,
        htf_candles=htf,
        account_balance=10_000,
    )
    assert signal_b is not None
