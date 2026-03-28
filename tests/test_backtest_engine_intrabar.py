"""Backtest engine intrabar execution behavior tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityPool
from backtest.engine import BacktestEngine
from entry.signal import TradeSignal
from tests.fixtures.sample_candles import make_candle


def _buy_signal() -> TradeSignal:
    pool = LiquidityPool(
        level=100.0,
        type="SSL",
        strength=2,
        formed_index=0,
        is_swept=False,
        sweep_index=None,
        timeframe="M15",
    )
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


def test_intrabar_conflict_sl_and_tp4_prefers_stop():
    engine = BacktestEngine(candles_by_tf={"H1": [], "M15": [], "M1": []})
    signal = _buy_signal()
    engine.open_trades = [(signal, 1_700_000_000_000)]

    # Candle touches both SL and TP4; conservative rule should realize stop-loss.
    candle = make_candle(
        open=100.0,
        high=104.2,
        low=99.4,
        close=103.5,
    )
    engine._manage_open_trades(candle)

    assert len(engine.open_trades) == 0
    assert len(engine.closed_trades) == 1
    closed = engine.closed_trades[0]
    assert closed.outcome == "STOPPED"
    assert closed.exit_price == signal.stop_loss

