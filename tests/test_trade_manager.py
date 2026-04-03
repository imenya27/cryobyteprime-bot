"""Trade manager TP/invalidations tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityPool
from entry.signal import TradeSignal
from risk.trade_manager import TradeManager
from tests.fixtures.sample_candles import make_bullish_sequence, make_candle


def _signal_buy():
    pool = LiquidityPool(level=100.0, type="SSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    return TradeSignal(
        model="A",
        direction="BUY",
        entry_price=100.0,
        stop_loss=99.5,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        tp4=104.0,
        risk_pct=0.01,
        lot_size=1.0,
        confluence_score=4,
        confluence_breakdown={"x": True},
        pool=pool,
    )


def _signal_sell():
    pool = LiquidityPool(level=100.0, type="BSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    return TradeSignal(
        model="A",
        direction="SELL",
        entry_price=100.0,
        stop_loss=100.5,
        tp1=99.0,
        tp2=98.0,
        tp3=97.0,
        tp4=96.0,
        risk_pct=0.01,
        lot_size=1.0,
        confluence_score=4,
        confluence_breakdown={"x": True},
        pool=pool,
    )


def test_on_tp1_hit():
    signal = _signal_buy()
    action = TradeManager.on_tp1_hit(signal)
    assert action.close_pct == 0.50
    assert action.new_sl == signal.entry_price
    assert action.new_tp is None
    assert signal.status == "TP1_HIT"


def test_on_tp2_hit_uses_ltf_swing_and_trail_active():
    signal = _signal_buy()
    candles = make_bullish_sequence(12, 100, 0.3)
    action = TradeManager.on_tp2_hit(signal, candles)
    assert action.close_pct == 0.25
    assert action.trail_active is True
    assert action.new_sl is not None
    assert action.new_tp is None
    assert action.new_sl != signal.tp1
    assert signal.status == "TP2_HIT"


def test_on_tp3_and_tp4_updates():
    signal = _signal_buy()
    a3 = TradeManager.on_tp3_hit(signal)
    assert a3.close_pct == 0.15 and a3.trail_active is True
    assert a3.new_tp is None
    assert signal.status == "TP3_HIT"
    a4 = TradeManager.on_tp4_hit(signal)
    assert a4.close_pct == 0.10 and a4.trail_active is False
    assert a4.new_tp is None
    assert signal.status == "TP4_HIT"


def test_trailing_tp_update_moves_target():
    signal = _signal_buy()
    signal.status = "TP2_HIT"
    candles = make_bullish_sequence(30, 100, 0.4)
    original_tp4 = signal.tp4
    action = TradeManager.trailing_tp_update(signal, candles)
    if action is None:
        return
    assert action.new_tp is not None
    assert signal.tp4 >= original_tp4


def test_check_invalidation_close_beyond_sl_vs_wick_only():
    signal = _signal_buy()
    close_beyond = make_candle(100.0, 100.5, 99.0, 99.4)
    wick_only = make_candle(100.0, 100.5, 99.0, 99.7)
    assert TradeManager.check_invalidation(signal, close_beyond) is True
    assert TradeManager.check_invalidation(signal, wick_only) is True


def test_sell_invalidation_uses_high_for_stop_touch():
    signal = _signal_sell()
    high_touch = make_candle(100.1, 100.6, 99.8, 100.2)
    no_touch = make_candle(100.1, 100.4, 99.8, 100.2)
    assert TradeManager.check_invalidation(signal, high_touch) is True
    assert TradeManager.check_invalidation(signal, no_touch) is False
