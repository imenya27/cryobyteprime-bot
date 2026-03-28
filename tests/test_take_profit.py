"""Take-profit ladder tests."""

from __future__ import annotations

from analysis.liquidity import LiquidityPool
from risk.take_profit import compute_tp_levels


def test_tp_levels_direction_and_targets_buy():
    irl = [
        LiquidityPool(level=102.0, type="BSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15"),
        LiquidityPool(level=104.0, type="BSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15"),
    ]
    erl = LiquidityPool(level=108.0, type="BSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="H1")
    weekly = LiquidityPool(level=112.0, type="BSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="H4")
    tp1, tp2, tp3, tp4 = compute_tp_levels(100.0, "BUY", irl, erl, weekly)
    assert tp1 == 102.0
    assert tp3 == 108.0
    assert tp4 == 112.0
    assert tp1 > 100 and tp2 > 100 and tp3 > 100 and tp4 > 100


def test_tp4_fallback_when_weekly_missing():
    irl = [LiquidityPool(level=98.0, type="SSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")]
    erl = LiquidityPool(level=95.0, type="SSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="H1")
    tp1, tp2, tp3, tp4 = compute_tp_levels(100.0, "SELL", irl, erl, None)
    assert tp3 == 95.0
    assert tp4 < 95.0
    assert tp1 < 100 and tp2 < 100 and tp3 < 100 and tp4 < 100

