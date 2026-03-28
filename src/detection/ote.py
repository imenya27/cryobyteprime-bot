"""
Project path: src/detection/ote.py

OTE — Optimal Trade Entry Fibonacci Calculator
===============================================
Blueprint Section 2.10 — Month 4: Strategy Engine v2

The OTE zone is the ICT precision entry filter added in v4.0.

After a confirmed CHoCH:
  Measure the Fibonacci retracement of the impulse move from the sweep
  extreme to the CHoCH candle close.
  Entry zone must fall within 62% to 79% of this retracement.
  Setups where the identified entry zone sits OUTSIDE this band are skipped
  regardless of OB or FVG quality.

Fibonacci levels (Section 2.10):
  62%   = OTE zone begins
  70.5% = optimal sweet spot — primary entry level
  79%   = OTE zone ends — last acceptable entry

OTE Calculation:
  BULLISH:
    impulse_range      = choch_close - sweep_low
    retracement_pct    = (choch_close - entry_price) / impulse_range
    valid if 0.62 <= retracement_pct <= 0.79

  BEARISH:
    impulse_range      = sweep_high - choch_close
    retracement_pct    = (entry_price - choch_close) / impulse_range
    valid if 0.62 <= retracement_pct <= 0.79

Maximum confluence:
  When the Causing OB midpoint aligns with the 70.5% Fibonacci level,
  this represents maximum achievable confluence (Rank 1 per Section 2.11).

Numba warm-up:
  Call warmup_ote() at startup — see src/detection/warmup.py.

FIX (v4.1.1):
  check_ote_band() previously used strict <= comparison against ote_max_fib.
  Floating-point arithmetic means (110 - 0.79*10) / 10 can compute as
  0.7900000000000002 due to IEEE-754 rounding, which fails a strict <= 0.79
  check. A small epsilon (1e-9) is now added to both boundary comparisons so
  that prices exactly on the 62% or 79% Fibonacci levels are correctly
  classified as inside the band, consistent with the blueprint's inclusive
  boundary definition.
"""

from __future__ import annotations

import numpy as np
from numba import njit

# Floating-point tolerance for OTE band boundary comparisons.
# Prices that compute within 1e-9 of the boundary are treated as on-boundary.
_OTE_EPSILON = 1e-9


# ── Numba: OTE level calculator ───────────────────────────────────────────────

@njit(cache=True)
def calculate_ote_levels(
    sweep_extreme: float,
    choch_close:   float,
    direction:     np.int8,
) -> tuple:
    """
    Calculate the three key OTE Fibonacci retracement price levels.

    Blueprint Section 2.10:
      62%   = OTE band begins
      70.5% = OTE sweet spot
      79%   = OTE band ends

    For a BULLISH trade:
      Impulse = choch_close - sweep_low
      OTE 62% price   = choch_close - 0.62  * impulse_range
      OTE 70.5% price = choch_close - 0.705 * impulse_range
      OTE 79% price   = choch_close - 0.79  * impulse_range

    For a BEARISH trade:
      Impulse = sweep_high - choch_close
      OTE 62% price   = choch_close + 0.62  * impulse_range
      OTE 70.5% price = choch_close + 0.705 * impulse_range
      OTE 79% price   = choch_close + 0.79  * impulse_range

    Args:
        sweep_extreme : sweep_low for bullish, sweep_high for bearish
        choch_close   : close price of the CHoCH confirmation candle
        direction     : 1=bullish, -1=bearish

    Returns:
        (ote_62, ote_705, ote_79, impulse_range)
        Returns (0, 0, 0, 0) if impulse_range is zero or negative.
    """
    if direction == np.int8(1):
        impulse_range = choch_close - sweep_extreme
    else:
        impulse_range = sweep_extreme - choch_close

    if impulse_range <= 0.0:
        return (np.float64(0.0), np.float64(0.0),
                np.float64(0.0), np.float64(0.0))

    if direction == np.int8(1):
        ote_62  = choch_close - 0.62  * impulse_range
        ote_705 = choch_close - 0.705 * impulse_range
        ote_79  = choch_close - 0.79  * impulse_range
    else:
        ote_62  = choch_close + 0.62  * impulse_range
        ote_705 = choch_close + 0.705 * impulse_range
        ote_79  = choch_close + 0.79  * impulse_range

    return ote_62, ote_705, ote_79, impulse_range


@njit(cache=True)
def check_ote_band(
    entry_price:   float,
    sweep_extreme: float,
    choch_close:   float,
    direction:     np.int8,
    ote_min_fib:   float,
    ote_max_fib:   float,
) -> bool:
    """
    Check whether an entry price is within the OTE Fibonacci band.

    Blueprint Section 2.10 / Section 3.1 Step 9:
      If the entry zone midpoint falls outside the OTE band,
      skip the trade entirely — do not lower the OTE standard.

    Boundary handling:
      The OTE band is inclusive on both ends (62% and 79% are valid).
      A small epsilon (1e-9) is used to absorb IEEE-754 floating-point
      rounding so that prices computed as exactly on the boundary are
      correctly classified as inside the band.

    Args:
        entry_price   : the entry zone midpoint (OB midpoint or FVG midpoint)
        sweep_extreme : sweep_low (bullish) or sweep_high (bearish)
        choch_close   : CHoCH confirmation candle close
        direction     : 1=bullish, -1=bearish
        ote_min_fib   : lower OTE boundary (config: 0.62)
        ote_max_fib   : upper OTE boundary (config: 0.79)

    Returns:
        True if entry_price is within [ote_min_fib, ote_max_fib] retracement.
    """
    if direction == np.int8(1):
        impulse_range = choch_close - sweep_extreme
    else:
        impulse_range = sweep_extreme - choch_close

    if impulse_range <= 0.0:
        return False

    if direction == np.int8(1):
        retracement_pct = (choch_close - entry_price) / impulse_range
    else:
        retracement_pct = (entry_price - choch_close) / impulse_range

    # Inclusive boundary check with epsilon tolerance for floating-point
    return (retracement_pct >= ote_min_fib - 1e-9 and
            retracement_pct <= ote_max_fib + 1e-9)


@njit(cache=True)
def get_ote_retracement_pct(
    entry_price:   float,
    sweep_extreme: float,
    choch_close:   float,
    direction:     np.int8,
) -> float:
    """
    Calculate the exact Fibonacci retracement percentage for an entry price.

    Used for logging, Unit Test 7 validation, and OTE audit trail.

    Returns:
        Retracement as a fraction (e.g. 0.705 for the sweet spot).
        Returns -1.0 if impulse_range is zero or negative.
    """
    if direction == np.int8(1):
        impulse_range = choch_close - sweep_extreme
    else:
        impulse_range = sweep_extreme - choch_close

    if impulse_range <= 0.0:
        return np.float64(-1.0)

    if direction == np.int8(1):
        return (choch_close - entry_price) / impulse_range
    else:
        return (entry_price - choch_close) / impulse_range


@njit(cache=True)
def is_near_sweet_spot(
    entry_price:   float,
    sweep_extreme: float,
    choch_close:   float,
    direction:     np.int8,
    tolerance:     float,
) -> bool:
    """
    Check whether entry_price is near the 70.5% OTE sweet spot.

    When the Causing OB midpoint aligns with the 70.5% level, this represents
    maximum achievable confluence (Section 2.10, Confluence Rank 2).

    Args:
        tolerance : acceptable distance from 70.5% as a fraction
                    (e.g. 0.02 = within 2% of the impulse range)

    Returns:
        True if within tolerance of the 70.5% sweet spot.
    """
    pct = get_ote_retracement_pct(entry_price, sweep_extreme, choch_close, direction)
    if pct < 0.0:
        return False
    diff = pct - 0.705
    if diff < 0.0:
        diff = -diff
    return diff <= tolerance


# ── Numba warm-up stub ────────────────────────────────────────────────────────

def _warmup_ote():
    """
    Pre-compile all @njit functions in this module.
    Called from src/detection/warmup.py at startup.
    """
    calculate_ote_levels(100.0, 110.0, np.int8(1))
    calculate_ote_levels(110.0, 100.0, np.int8(-1))

    check_ote_band(103.0, 100.0, 110.0, np.int8(1), 0.62, 0.79)
    check_ote_band(107.0, 110.0, 100.0, np.int8(-1), 0.62, 0.79)

    get_ote_retracement_pct(103.0, 100.0, 110.0, np.int8(1))
    is_near_sweet_spot(102.95, 100.0, 110.0, np.int8(1), 0.02)
