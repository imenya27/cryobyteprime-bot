"""
Project path: tests/unit/test_ote.py

Unit Tests — OTE Fibonacci Calculator
=======================================
Blueprint Section 2.10 — Month 4 unit tests for OTE precision filter.

Tests:
    1.  Bullish OTE levels: 62%, 70.5%, 79% calculated correctly
    2.  Bearish OTE levels: 62%, 70.5%, 79% calculated correctly
    3.  check_ote_band: price at 65% (inside) returns True
    4.  check_ote_band: price at 50% (outside, too shallow) returns False
    5.  check_ote_band: price at 85% (outside, too deep) returns False
    6.  check_ote_band: price exactly at 62% boundary → True
    7.  check_ote_band: price exactly at 79% boundary → True
    8.  get_ote_retracement_pct: returns correct fraction
    9.  is_near_sweet_spot: price close to 70.5% returns True
   10.  Zero impulse_range returns safe defaults (no division by zero)
   11.  Bearish OTE band correctly uses sweep_high > choch_close

Usage:
    cd /path/to/r75_automation_trading
    python3 -m pytest tests/unit/test_ote.py -v
"""

import sys
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.ote import (
    calculate_ote_levels, check_ote_band,
    get_ote_retracement_pct, is_near_sweet_spot,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

SWEEP_LOW    = 100.0
CHOCH_CLOSE  = 110.0
IMPULSE      = 10.0   # 110 - 100

SWEEP_HIGH   = 120.0
CHOCH_CLOSE_B = 110.0
IMPULSE_B    = 10.0   # 120 - 110


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_bullish_ote_levels():
    """Bullish OTE: levels calculated as choch_close - fib * impulse."""
    ote_62, ote_705, ote_79, imp = calculate_ote_levels(
        np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE), np.int8(1)
    )
    assert imp == pytest.approx(IMPULSE)
    assert ote_62  == pytest.approx(CHOCH_CLOSE - 0.62  * IMPULSE)   # 103.8
    assert ote_705 == pytest.approx(CHOCH_CLOSE - 0.705 * IMPULSE)   # 102.95
    assert ote_79  == pytest.approx(CHOCH_CLOSE - 0.79  * IMPULSE)   # 102.1


def test_bearish_ote_levels():
    """Bearish OTE: levels calculated as choch_close + fib * impulse."""
    ote_62, ote_705, ote_79, imp = calculate_ote_levels(
        np.float64(SWEEP_HIGH), np.float64(CHOCH_CLOSE_B), np.int8(-1)
    )
    assert imp == pytest.approx(IMPULSE_B)
    assert ote_62  == pytest.approx(CHOCH_CLOSE_B + 0.62  * IMPULSE_B)  # 116.2
    assert ote_705 == pytest.approx(CHOCH_CLOSE_B + 0.705 * IMPULSE_B)  # 117.05
    assert ote_79  == pytest.approx(CHOCH_CLOSE_B + 0.79  * IMPULSE_B)  # 117.9


def test_check_ote_band_inside():
    """Price at 65% retracement → inside OTE band → True."""
    entry_price = CHOCH_CLOSE - 0.65 * IMPULSE  # 103.5
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), 0.62, 0.79
    )
    assert result is True


def test_check_ote_band_too_shallow():
    """Price at 50% retracement → outside OTE band (too shallow) → False."""
    entry_price = CHOCH_CLOSE - 0.50 * IMPULSE  # 105.0
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), 0.62, 0.79
    )
    assert result is False


def test_check_ote_band_too_deep():
    """Price at 85% retracement → outside OTE band (too deep) → False."""
    entry_price = CHOCH_CLOSE - 0.85 * IMPULSE  # 101.5
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), 0.62, 0.79
    )
    assert result is False


def test_check_ote_band_exactly_at_62():
    """Price exactly at 62% boundary → inside → True."""
    entry_price = CHOCH_CLOSE - 0.62 * IMPULSE
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), 0.62, 0.79
    )
    assert result is True


def test_check_ote_band_exactly_at_79():
    """Price exactly at 79% boundary → inside → True."""
    entry_price = CHOCH_CLOSE - 0.79 * IMPULSE
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), 0.62, 0.79
    )
    assert result is True


def test_get_retracement_pct_bullish():
    """get_ote_retracement_pct returns correct fraction for bullish."""
    entry_price = CHOCH_CLOSE - 0.705 * IMPULSE  # sweet spot
    pct = get_ote_retracement_pct(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1)
    )
    assert pct == pytest.approx(0.705, rel=1e-6)


def test_is_near_sweet_spot():
    """Price very close to 70.5% sweet spot returns True."""
    entry_price = CHOCH_CLOSE - 0.708 * IMPULSE  # 0.3% away from 70.5%
    result = is_near_sweet_spot(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), tolerance=0.02
    )
    assert result is True


def test_is_near_sweet_spot_too_far():
    """Price far from 70.5% returns False."""
    entry_price = CHOCH_CLOSE - 0.62 * IMPULSE  # at 62% not 70.5%
    result = is_near_sweet_spot(
        np.float64(entry_price), np.float64(SWEEP_LOW), np.float64(CHOCH_CLOSE),
        np.int8(1), tolerance=0.02
    )
    assert result is False


def test_zero_impulse_returns_safe_defaults():
    """Zero impulse range returns safe defaults — no division by zero."""
    ote_62, ote_705, ote_79, imp = calculate_ote_levels(
        np.float64(100.0), np.float64(100.0), np.int8(1)
    )
    assert imp == pytest.approx(0.0)
    assert ote_62  == pytest.approx(0.0)
    assert ote_705 == pytest.approx(0.0)
    assert ote_79  == pytest.approx(0.0)

    result = check_ote_band(
        np.float64(100.0), np.float64(100.0), np.float64(100.0),
        np.int8(1), 0.62, 0.79
    )
    assert result is False

    pct = get_ote_retracement_pct(
        np.float64(100.0), np.float64(100.0), np.float64(100.0), np.int8(1)
    )
    assert pct == pytest.approx(-1.0)


def test_bearish_ote_band_inside():
    """Bearish price at 65% retracement upward → inside OTE band."""
    entry_price = CHOCH_CLOSE_B + 0.65 * IMPULSE_B  # 116.5
    result = check_ote_band(
        np.float64(entry_price), np.float64(SWEEP_HIGH), np.float64(CHOCH_CLOSE_B),
        np.int8(-1), 0.62, 0.79
    )
    assert result is True


if __name__ == "__main__":
    test_bullish_ote_levels()
    test_bearish_ote_levels()
    test_check_ote_band_inside()
    test_check_ote_band_too_shallow()
    test_check_ote_band_too_deep()
    test_check_ote_band_exactly_at_62()
    test_check_ote_band_exactly_at_79()
    test_get_retracement_pct_bullish()
    test_is_near_sweet_spot()
    test_is_near_sweet_spot_too_far()
    test_zero_impulse_returns_safe_defaults()
    test_bearish_ote_band_inside()
    print("All test_ote.py tests passed.")
