"""
Project path: tests/unit/test_premium_discount.py

Unit Tests — Premium / Discount Zone Calculator
=================================================
Blueprint Section 2.5 — Month 4 unit tests.

Tests:
    1. Price above midpoint → PREMIUM (1)
    2. Price below midpoint → DISCOUNT (-1)
    3. Price exactly at midpoint → EQUILIBRIUM (0)
    4. Extreme premium (near swing high)
    5. Extreme discount (near swing low)
    6. Degenerate case: swing_high == swing_low → EQUILIBRIUM

Usage:
    cd /path/to/r75_automation_trading
    python3 -m pytest tests/unit/test_premium_discount.py -v
"""

import sys
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.zones import calculate_premium_discount


def test_price_above_midpoint_is_premium():
    result = calculate_premium_discount(
        np.float64(110.0), np.float64(90.0), np.float64(105.0)
    )
    assert result == np.int8(1), "Price above midpoint should be PREMIUM"


def test_price_below_midpoint_is_discount():
    result = calculate_premium_discount(
        np.float64(110.0), np.float64(90.0), np.float64(95.0)
    )
    assert result == np.int8(-1), "Price below midpoint should be DISCOUNT"


def test_price_at_midpoint_is_equilibrium():
    result = calculate_premium_discount(
        np.float64(110.0), np.float64(90.0), np.float64(100.0)
    )
    assert result == np.int8(0), "Price at midpoint should be EQUILIBRIUM"


def test_extreme_premium():
    result = calculate_premium_discount(
        np.float64(110.0), np.float64(90.0), np.float64(109.9)
    )
    assert result == np.int8(1)


def test_extreme_discount():
    result = calculate_premium_discount(
        np.float64(110.0), np.float64(90.0), np.float64(90.1)
    )
    assert result == np.int8(-1)


def test_degenerate_equal_swing_levels():
    """swing_high == swing_low → EQUILIBRIUM (avoid division by zero)."""
    result = calculate_premium_discount(
        np.float64(100.0), np.float64(100.0), np.float64(100.0)
    )
    assert result == np.int8(0)


if __name__ == "__main__":
    test_price_above_midpoint_is_premium()
    test_price_below_midpoint_is_discount()
    test_price_at_midpoint_is_equilibrium()
    test_extreme_premium()
    test_extreme_discount()
    test_degenerate_equal_swing_levels()
    print("All test_premium_discount.py tests passed.")
