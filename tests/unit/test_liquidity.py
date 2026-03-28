"""
Project path: tests/unit/test_liquidity.py

Unit Tests — Liquidity Sweep and PO3 Manipulation
===================================================
Blueprint Section 2.4 — Month 4 unit tests for liquidity detection.

Tests:
    1. Sweep confirmed: wick + close-back (bullish)
    2. Sweep confirmed: wick + close-back (bearish)
    3. Sweep rejected: wick penetration insufficient
    4. Sweep rejected: wick sufficient but NO close-back
    5. PO3 manipulation confirmed: sweep beyond accumulation range
    6. PO3 manipulation rejected: sweep inside accumulation range
    7. Equal highs detected within threshold
    8. Equal lows detected within threshold
    9. No equal levels when differences exceed threshold
   10. Draw on liquidity: nearest BSL in bullish bias

Usage:
    cd /path/to/r75_automation_trading
    python3 -m pytest tests/unit/test_liquidity.py -v
"""

import sys
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.liquidity import (
    check_liquidity_sweep, check_po3_manipulation,
    scan_equal_levels, compute_draw_on_liquidity,
)


def test_bullish_sweep_confirmed():
    """Wick below level + close-back above level within 2 candles."""
    level     = 100.0
    min_wick  = 3.0
    atr       = 10.0  # 0.5*ATR = 5.0 → threshold = min(3.0, 5.0) = 3.0

    # Last candle wicked below 100.0 by 4 points (low=96), closed back above 100
    highs  = np.array([101.0, 102.0, 103.0, 101.0, 101.5], dtype=np.float64)
    lows   = np.array([99.0,  100.5, 101.0,  96.0,  99.5], dtype=np.float64)
    closes = np.array([100.5, 101.5, 102.0, 101.0, 100.5], dtype=np.float64)

    result = check_liquidity_sweep(highs, lows, closes, level, np.int8(1),
                                   min_wick, atr, 2)
    assert result is True


def test_bearish_sweep_confirmed():
    """Wick above level + close-back below level."""
    level    = 105.0
    min_wick = 3.0
    atr      = 10.0

    # Last candle wicked above 105.0 by 4 points, then closed back below 105
    highs  = np.array([104.0, 104.5, 104.0, 109.0, 104.0], dtype=np.float64)
    lows   = np.array([103.0, 103.5, 103.0, 103.5, 103.0], dtype=np.float64)
    closes = np.array([103.5, 104.0, 103.5, 104.5, 103.5], dtype=np.float64)

    result = check_liquidity_sweep(highs, lows, closes, level, np.int8(-1),
                                   min_wick, atr, 2)
    assert result is True


def test_sweep_rejected_insufficient_wick():
    """Wick penetration less than threshold — sweep NOT confirmed."""
    level    = 100.0
    min_wick = 3.0
    atr      = 10.0

    # Low=99.0 → penetration = 100 - 99 = 1.0 < threshold 3.0
    highs  = np.array([100.5, 101.0, 101.5, 100.5, 100.0], dtype=np.float64)
    lows   = np.array([99.5,  100.0, 100.5,  99.0,  99.0], dtype=np.float64)
    closes = np.array([100.2, 100.5, 101.0, 100.5, 100.5], dtype=np.float64)

    result = check_liquidity_sweep(highs, lows, closes, level, np.int8(1),
                                   min_wick, atr, 2)
    assert result is False


def test_sweep_rejected_no_closeback():
    """Wick sufficient but price does NOT close back above level."""
    level    = 100.0
    min_wick = 3.0
    atr      = 10.0

    # Wick = 5 pts below level, but closes stay BELOW 100.0
    highs  = np.array([101.0, 101.5, 100.5, 100.0, 99.5], dtype=np.float64)
    lows   = np.array([99.0,  100.0,  99.0,  94.5, 94.0], dtype=np.float64)
    closes = np.array([100.0, 101.0, 99.5,   99.0, 97.0], dtype=np.float64)

    result = check_liquidity_sweep(highs, lows, closes, level, np.int8(1),
                                   min_wick, atr, 2)
    assert result is False


def test_po3_manipulation_confirmed_bullish():
    """Bullish sweep: wick below accumulation low → genuine Manipulation."""
    sweep_extreme = 98.0   # wick low
    accum_high    = 110.0
    accum_low     = 100.0  # sweep_extreme < accum_low → beyond range

    result = check_po3_manipulation(sweep_extreme, np.int8(1), accum_high, accum_low)
    assert result is True


def test_po3_manipulation_rejected_inside_range():
    """Bullish sweep: wick stayed inside accumulation range → range noise."""
    sweep_extreme = 101.0  # > accum_low → still inside range
    accum_high    = 110.0
    accum_low     = 100.0

    result = check_po3_manipulation(sweep_extreme, np.int8(1), accum_high, accum_low)
    assert result is False


def test_po3_manipulation_confirmed_bearish():
    """Bearish sweep: wick above accumulation high → genuine Manipulation."""
    sweep_extreme = 112.0  # > accum_high
    accum_high    = 110.0
    accum_low     = 100.0

    result = check_po3_manipulation(sweep_extreme, np.int8(-1), accum_high, accum_low)
    assert result is True


def test_po3_manipulation_rejected_bearish_inside():
    """Bearish sweep: wick inside accumulation range → range noise."""
    sweep_extreme = 108.0  # < accum_high
    accum_high    = 110.0
    accum_low     = 100.0

    result = check_po3_manipulation(sweep_extreme, np.int8(-1), accum_high, accum_low)
    assert result is False


def test_equal_highs_detected():
    """Two swing highs within 0.1% of each other → equal highs."""
    sh_prices = np.array([100.0, 100.05], dtype=np.float64)  # 0.05% diff
    sh_indices = np.array([5, 15], dtype=np.int64)
    sl_prices  = np.array([95.0, 94.5],   dtype=np.float64)
    sl_indices = np.array([3, 12],        dtype=np.int64)

    (eq_h, eq_h0, eq_h1, eq_l, eq_l0, eq_l1) = scan_equal_levels(
        sh_prices, sh_indices, sl_prices, sl_indices, atr=5.0, eq_threshold_pct=0.001
    )

    assert len(eq_h) >= 1, "Expected equal highs to be detected"
    expected_mid = (100.0 + 100.05) / 2.0
    assert eq_h[0] == pytest.approx(expected_mid)


def test_no_equal_levels_large_difference():
    """Swing points far apart → no equal levels."""
    sh_prices  = np.array([100.0, 105.0], dtype=np.float64)
    sh_indices = np.array([5, 15],        dtype=np.int64)
    sl_prices  = np.array([95.0, 90.0],   dtype=np.float64)
    sl_indices = np.array([3, 12],        dtype=np.int64)

    (eq_h, eq_h0, eq_h1, eq_l, eq_l0, eq_l1) = scan_equal_levels(
        sh_prices, sh_indices, sl_prices, sl_indices, atr=5.0, eq_threshold_pct=0.001
    )

    assert len(eq_h) == 0, "Expected no equal highs for widely separated prices"
    assert len(eq_l) == 0, "Expected no equal lows for widely separated prices"


def test_draw_on_liquidity_bullish():
    """In bullish bias, nearest BSL above current price is identified."""
    current_price = 100.0
    bias          = np.int8(1)  # bullish

    sh_prices  = np.array([102.0, 105.0, 98.0], dtype=np.float64)
    sh_indices = np.array([10, 20, 5],           dtype=np.int64)
    sl_prices  = np.array([95.0, 93.0],          dtype=np.float64)
    sl_indices = np.array([8, 15],               dtype=np.int64)

    target_price, target_idx, found = compute_draw_on_liquidity(
        current_price, bias, sh_prices, sh_indices, sl_prices, sl_indices,
        current_idx=25
    )

    assert found is True, "Expected a BSL target to be found"
    assert target_price == pytest.approx(102.0), \
        f"Nearest BSL should be 102.0, got {target_price}"


if __name__ == "__main__":
    test_bullish_sweep_confirmed()
    test_bearish_sweep_confirmed()
    test_sweep_rejected_insufficient_wick()
    test_sweep_rejected_no_closeback()
    test_po3_manipulation_confirmed_bullish()
    test_po3_manipulation_rejected_inside_range()
    test_po3_manipulation_confirmed_bearish()
    test_po3_manipulation_rejected_bearish_inside()
    test_equal_highs_detected()
    test_no_equal_levels_large_difference()
    test_draw_on_liquidity_bullish()
    print("All test_liquidity.py tests passed.")
