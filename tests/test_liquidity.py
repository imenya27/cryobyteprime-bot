"""Liquidity mapper tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityMapper, LiquidityPool
from tests.fixtures.sample_candles import make_equal_highs, make_equal_lows, make_candle


def test_map_equal_highs_groups_within_tolerance():
    candles = make_equal_highs(price=200.0, n=4, gap=1)
    pools = LiquidityMapper.map_equal_highs(candles, tolerance=0.01)
    assert len(pools) >= 1
    assert pools[0].type == "BSL"


def test_is_swept_true_only_on_wick_exceedance():
    pool = LiquidityPool(level=200.0, type="BSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")
    candles = [
        make_candle(198, 199.8, 197, 198.5),
        make_candle(198.5, 200.2, 198, 199.0),
    ]
    assert LiquidityMapper.is_swept(pool, candles) is True


def test_bsl_and_ssl_pool_positions():
    candles = (
        make_equal_highs(price=210.0, n=3, gap=2)
        + make_equal_lows(price=190.0, n=3, gap=2)
        + [make_candle(200, 201, 199, 200)]
    )
    bsl = LiquidityMapper.map_bsl_pools(candles)
    ssl = LiquidityMapper.map_ssl_pools(candles)
    current_price = candles[-1].close
    assert all(pool.level > current_price for pool in bsl)
    assert all(pool.level < current_price for pool in ssl)

