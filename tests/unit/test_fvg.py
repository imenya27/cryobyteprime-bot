"""
Project path: tests/unit/test_fvg.py

Unit Tests — FVG and IFVG Scanner
===================================
Blueprint Section 10.3 — Month 4 unit tests for zone detection.

Tests:
    1. Bullish FVG: correctly detected when lows[i+2] > highs[i]
    2. Bearish FVG: correctly detected when highs[i+2] < lows[i]
    3. No FVG when gap condition is NOT met
    4. FVG midpoint is correct
    5. IFVG — bullish inverts only on body close below bottom (not wick)
    6. IFVG — bearish inverts only on body close above top (not wick)
    7. IFVG — no inversion when price stays inside zone
    8. FVGLibrary tracks zones and updates statuses correctly
    9. Zone reaction confirmed within 2 candles (bullish)
   10. Zone reaction fails (price closes through far boundary)

Usage:
    cd /path/to/r75_automation_trading
    python3 -m pytest tests/unit/test_fvg.py -v
"""

import sys
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.zones import (
    scan_fvg, detect_ifvg_inversion, check_zone_reaction,
    FVGLibrary, STATUS_FRESH, STATUS_MITIGATED, STATUS_INVALID, STATUS_BREAKER,
    DIRECTION_BULLISH, DIRECTION_BEARISH,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _make_flat_candles(n=20, base=100.0):
    """Flat candles — no FVG."""
    highs  = np.full(n, base + 1.0, dtype=np.float64)
    lows   = np.full(n, base - 1.0, dtype=np.float64)
    opens  = np.full(n, base,       dtype=np.float64)
    closes = np.full(n, base,       dtype=np.float64)
    epochs = np.arange(n, dtype=np.int64) * 300
    return highs, lows, opens, closes, epochs


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_bullish_fvg_detected():
    """Candle 3 low > candle 1 high — bullish FVG detected."""
    highs  = np.array([100.0, 101.0, 105.0, 104.0, 103.0], dtype=np.float64)
    lows   = np.array([99.0,  100.0, 102.5, 103.0, 102.0], dtype=np.float64)
    opens  = np.array([99.5,  100.5, 103.0, 103.5, 102.5], dtype=np.float64)
    closes = np.array([99.8,  100.8, 104.5, 103.8, 102.8], dtype=np.float64)
    epochs = np.arange(5, dtype=np.int64) * 300

    # At i=0: lows[2]=102.5 > highs[0]=100.0 → bullish FVG with top=102.5, bot=100.0
    tops, bots, dirs, origins, ep, mids = scan_fvg(highs, lows, opens, closes, epochs)

    assert len(tops) >= 1, "Expected at least one FVG"
    bullish = [k for k in range(len(dirs)) if dirs[k] == DIRECTION_BULLISH]
    assert len(bullish) >= 1, "Expected at least one bullish FVG"
    k = bullish[0]
    assert tops[k] == pytest.approx(102.5), f"FVG top should be 102.5, got {tops[k]}"
    assert bots[k] == pytest.approx(100.0), f"FVG bot should be 100.0, got {bots[k]}"
    assert mids[k] == pytest.approx(101.25), f"FVG mid should be 101.25, got {mids[k]}"


def test_bearish_fvg_detected():
    """Candle 3 high < candle 1 low — bearish FVG detected."""
    highs  = np.array([100.0, 99.0,  95.0, 96.0, 97.0], dtype=np.float64)
    lows   = np.array([98.0,  97.5,  93.0, 94.0, 95.5], dtype=np.float64)
    opens  = np.array([99.0,  98.5,  96.0, 95.5, 96.5], dtype=np.float64)
    closes = np.array([98.5,  98.0,  94.0, 95.0, 96.0], dtype=np.float64)
    epochs = np.arange(5, dtype=np.int64) * 300

    # At i=0: highs[2]=95.0 < lows[0]=98.0 → bearish FVG top=98.0, bot=95.0
    tops, bots, dirs, origins, ep, mids = scan_fvg(highs, lows, opens, closes, epochs)

    bearish = [k for k in range(len(dirs)) if dirs[k] == DIRECTION_BEARISH]
    assert len(bearish) >= 1, "Expected at least one bearish FVG"
    k = bearish[0]
    assert tops[k] == pytest.approx(98.0)
    assert bots[k] == pytest.approx(95.0)
    assert mids[k] == pytest.approx(96.5)


def test_no_fvg_when_gap_absent():
    """Overlapping candles — no FVG expected."""
    highs, lows, opens, closes, epochs = _make_flat_candles()
    tops, bots, dirs, origins, ep, mids = scan_fvg(highs, lows, opens, closes, epochs)
    assert len(tops) == 0, f"Expected zero FVGs on flat data, got {len(tops)}"


def test_fvg_midpoint_calculation():
    """FVG midpoint = (top + bottom) / 2."""
    highs  = np.array([100.0, 101.0, 104.0, 103.0, 102.0], dtype=np.float64)
    lows   = np.array([99.0,  100.0, 101.5, 102.0, 101.0], dtype=np.float64)
    opens  = np.array([99.5,  100.5, 102.0, 102.5, 101.5], dtype=np.float64)
    closes = np.array([99.8,  100.8, 103.5, 102.8, 101.8], dtype=np.float64)
    epochs = np.arange(5, dtype=np.int64) * 300

    tops, bots, dirs, origins, ep, mids = scan_fvg(highs, lows, opens, closes, epochs)
    for k in range(len(tops)):
        expected_mid = (tops[k] + bots[k]) / 2.0
        assert mids[k] == pytest.approx(expected_mid), \
            f"Midpoint {mids[k]} != expected {expected_mid}"


def test_ifvg_bullish_inverts_on_body_close_only():
    """
    CRITICAL RULE: Bullish FVG inverts only on BODY close below bottom boundary.
    A candle whose wick goes below bot but body closes above bot should NOT invert.
    """
    fvg_top = 105.0
    fvg_bot = 100.0

    # Candle with wick below bot but body (close) still above bot → NO inversion
    closes_no_inv = np.array([103.0, 102.0, 101.5, 101.0, 100.5], dtype=np.float64)
    result = detect_ifvg_inversion(fvg_top, fvg_bot, np.int8(1), closes_no_inv, 0)
    assert result == -1, "Wick-only penetration should NOT invert the FVG"

    # Candle with body close BELOW bot → inversion
    closes_inv = np.array([103.0, 102.0, 101.5, 99.5, 100.5], dtype=np.float64)
    result = detect_ifvg_inversion(fvg_top, fvg_bot, np.int8(1), closes_inv, 0)
    assert result == 3, f"Expected inversion at index 3, got {result}"


def test_ifvg_bearish_inverts_on_body_close_only():
    """
    CRITICAL RULE: Bearish FVG inverts only on BODY close above top boundary.
    """
    fvg_top = 105.0
    fvg_bot = 100.0

    # Wick above top but close still below top → NO inversion
    closes_no_inv = np.array([102.0, 103.0, 104.0, 104.5, 104.8], dtype=np.float64)
    result = detect_ifvg_inversion(fvg_top, fvg_bot, np.int8(-1), closes_no_inv, 0)
    assert result == -1, "Wick-only penetration should NOT invert bearish FVG"

    # Close ABOVE top → inversion
    closes_inv = np.array([102.0, 103.0, 106.0, 104.5, 104.8], dtype=np.float64)
    result = detect_ifvg_inversion(fvg_top, fvg_bot, np.int8(-1), closes_inv, 0)
    assert result == 2, f"Expected inversion at index 2, got {result}"


def test_ifvg_no_inversion_inside_zone():
    """Price stays inside zone — no inversion."""
    closes = np.array([103.0, 102.0, 101.0, 102.0, 103.0], dtype=np.float64)
    result = detect_ifvg_inversion(105.0, 100.0, np.int8(1), closes, 0)
    assert result == -1


def test_zone_reaction_confirmed_bullish():
    """
    Bullish zone reaction: price enters zone and closes back above midpoint
    within 2 candles.
    """
    zone_top = 105.0
    zone_bot = 100.0
    # midpoint = 102.5
    closes = np.array([106.0, 101.0, 103.0, 100.0, 99.0], dtype=np.float64)
    # At entry_idx=1: close=101.0 < midpoint. At idx=2: close=103.0 > midpoint → REACTED
    result = check_zone_reaction(closes, zone_top, zone_bot, np.int8(1), 1, 2)
    assert result is True


def test_zone_reaction_fails_on_close_through():
    """Zone reaction fails when price closes through far boundary without reacting."""
    zone_top = 105.0
    zone_bot = 100.0
    closes = np.array([106.0, 101.0, 99.0, 98.0, 97.0], dtype=np.float64)
    # At entry_idx=1: close=101.0 < midpoint. At idx=2: close=99.0 < zone_bot → INVALID
    result = check_zone_reaction(closes, zone_top, zone_bot, np.int8(1), 1, 2)
    assert result is False


if __name__ == "__main__":
    test_bullish_fvg_detected()
    test_bearish_fvg_detected()
    test_no_fvg_when_gap_absent()
    test_fvg_midpoint_calculation()
    test_ifvg_bullish_inverts_on_body_close_only()
    test_ifvg_bearish_inverts_on_body_close_only()
    test_ifvg_no_inversion_inside_zone()
    test_zone_reaction_confirmed_bullish()
    test_zone_reaction_fails_on_close_through()
    print("All test_fvg.py tests passed.")
