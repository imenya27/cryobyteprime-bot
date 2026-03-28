"""Model A signal tests."""

from __future__ import annotations

from analysis.confluence import ConfluenceResult
from analysis.liquidity import LiquidityPool
from config import CONFLUENCE_MIN
from entry.model_a import ModelAEngine
from tests.fixtures.sample_candles import make_bullish_sequence


def _pool_ssl():
    return LiquidityPool(level=100.0, type="SSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")


def _confluence(score: int):
    pool = _pool_ssl()
    return ConfluenceResult(
        score=score,
        breakdown={"x": True},
        pool=pool,
        recommendation="",
    )


def test_returns_none_when_confluence_below_min():
    pool = _pool_ssl()
    signal = ModelAEngine.evaluate(
        pool=pool,
        confluence_result=_confluence(CONFLUENCE_MIN - 1),
        htf_candles=make_bullish_sequence(20, 100, 0.2),
        mtf_candles=make_bullish_sequence(30, 100, 0.4),
        account_balance=10_000,
    )
    assert signal is None


def test_ssl_pool_direction_buy_and_sl_below_pool():
    pool = _pool_ssl()
    signal = ModelAEngine.evaluate(
        pool=pool,
        confluence_result=_confluence(CONFLUENCE_MIN),
        htf_candles=make_bullish_sequence(30, 100, 0.2),
        mtf_candles=make_bullish_sequence(40, 100, 0.5),
        account_balance=10_000,
    )
    assert signal is not None
    assert signal.direction == "BUY"
    assert signal.stop_loss < pool.level
    assert signal.tp1 < signal.tp2 < signal.tp3

