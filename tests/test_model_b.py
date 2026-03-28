"""Model B confirmation-entry tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityPool
from analysis.sweep_detector import SweepEvent
from entry.model_b import ModelBEngine
from tests.fixtures.sample_candles import make_bullish_sequence, make_candle


def _base_pool():
    return LiquidityPool(level=100.0, type="SSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")


def _sweep_event(index: int, candles):
    return SweepEvent(
        pool=_base_pool(),
        sweep_candle_index=index,
        sweep_low=candles[index].low,
        sweep_high=candles[index].high,
        wick_size_pips=8.0,
        body_close=candles[index].close,
        strength="MEDIUM",
        timestamp=candles[index].timestamp,
    )


def test_returns_none_when_no_choch_after_sweep():
    ltf = make_bullish_sequence(20, 100, 0.01)  # tiny drift, no break
    event = _sweep_event(0, ltf)
    signal = ModelBEngine.evaluate(
        sweep_event=event,
        ltf_candles=ltf,
        mtf_candles=make_bullish_sequence(40, 100, 0.2),
        htf_candles=make_bullish_sequence(20, 100, 0.2),
        account_balance=10_000,
    )
    assert signal is None


def test_entry_at_fvg_midpoint_and_sl_beyond_sweep_wick():
    ltf = [
        make_candle(100.3, 100.6, 99.8, 100.4),   # sweep candle index 0
        make_candle(100.5, 101.0, 100.1, 100.8),
        make_candle(100.8, 102.0, 100.7, 101.5),
        make_candle(104.7, 106.0, 104.5, 105.2),  # creates bullish FVG vs index 1
        make_candle(105.1, 106.2, 104.8, 105.9),
        make_candle(106.0, 111.0, 105.5, 110.5),  # CHoCH at +5
        make_candle(110.2, 111.2, 109.9, 110.8),
    ]
    event = _sweep_event(0, ltf)
    mtf = make_bullish_sequence(60, 100, 0.3)
    htf = make_bullish_sequence(40, 100, 0.3)
    signal = ModelBEngine.evaluate(event, ltf, mtf, htf, account_balance=10_000)
    assert signal is not None
    assert signal.fvg is not None
    assert signal.entry_price == signal.fvg.midpoint
    assert signal.stop_loss < event.sweep_low


def test_uses_sweep_timestamp_not_stale_mtf_index():
    ltf = [
        make_candle(100.3, 100.6, 99.8, 100.4),   # sweep candle index 0
        make_candle(100.5, 101.0, 100.1, 100.8),
        make_candle(100.8, 102.0, 100.7, 101.5),
        make_candle(104.7, 106.0, 104.5, 105.2),
        make_candle(105.1, 106.2, 104.8, 105.9),
        make_candle(106.0, 111.0, 105.5, 110.5),  # CHoCH
        make_candle(110.2, 111.2, 109.9, 110.8),
    ]
    event = _sweep_event(0, ltf)
    # Backtest evaluation can happen on a later MTF window where this index is stale.
    event.sweep_candle_index = 999

    signal = ModelBEngine.evaluate(
        sweep_event=event,
        ltf_candles=ltf,
        mtf_candles=make_bullish_sequence(40, 100, 0.2),
        htf_candles=make_bullish_sequence(20, 100, 0.2),
        account_balance=10_000,
    )
    assert signal is not None
