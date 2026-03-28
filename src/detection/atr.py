"""
Project path: src/detection/atr.py

ATR — Detection Layer Average True Range
==========================================
Blueprint Section 5.3 Numba Function Registry — Month 4: Strategy Engine v2

Standalone ATR module for the detection layer (src/detection/).

The live bot uses two ATR sources:
  1. src/strategy/swing_detector.py — compute_atr() used by StructureClassifier
  2. src/detection/atr.py           — calculate_atr() used by zone detection and
                                       liquidity sweep evaluation

Both implement Wilder's ATR identically. Two separate modules exist because:
  - swing_detector.py is imported by structure_classifier.py (Month 3)
  - detection/atr.py is imported by zones.py, liquidity.py, and ote.py (Month 4)
  - Keeping them separate avoids circular imports between src/strategy/ and
    src/detection/ as those layers grow.

Blueprint Numba registry entry (Section 5.3):
  Function: calculate_atr
  Input:    highs: float64[N], lows: float64[N], closes: float64[N], period: int64
  Output:   float64 — current ATR value (the most recent ATR in the array)
  parallel: No
  Called:   on every candle close

Numba warm-up:
  Call warmup_atr() at startup — see src/detection/warmup.py.
"""

from __future__ import annotations

import numpy as np
from numba import njit


@njit(cache=True)
def calculate_atr(
    highs:   np.ndarray,
    lows:    np.ndarray,
    closes:  np.ndarray,
    period:  int,
) -> float:
    """
    Wilder's Average True Range — returns the CURRENT (most recent) ATR value.

    This matches the blueprint function signature: returns float64 (single value),
    not an array. Use compute_atr() from swing_detector.py when an array is needed.

    True Range at index i:
      TR[i] = max(high - low,  |high - prev_close|,  |low - prev_close|)

    ATR uses Wilder's smoothing (RMA):
      ATR[period-1] = mean(TR[0:period])
      ATR[i]        = (ATR[i-1] * (period-1) + TR[i]) / period

    Early values are back-filled with the first valid ATR value.

    Args:
        highs   : float64 array of candle highs
        lows    : float64 array of candle lows
        closes  : float64 array of candle closes
        period  : ATR lookback period (config: 14)

    Returns:
        Current ATR as a single float64 value (closes[-1] ATR).
        Returns 0.0 if array is too short to compute ATR.
    """
    n = len(closes)
    if n < period:
        return np.float64(0.0)

    # Compute TR array
    tr = np.empty(n, dtype=np.float64)
    tr[0] = highs[0] - lows[0]

    for i in range(1, n):
        hl = highs[i] - lows[i]
        hc = highs[i] - closes[i - 1]
        lc = lows[i]  - closes[i - 1]
        if hc < 0.0:
            hc = -hc
        if lc < 0.0:
            lc = -lc
        tr[i] = hl if hl > hc else hc
        if lc > tr[i]:
            tr[i] = lc

    # Seed ATR with simple average of first period
    atr_val = 0.0
    for i in range(period):
        atr_val += tr[i]
    atr_val /= period

    # Wilder's smoothing for the rest
    for i in range(period, n):
        atr_val = (atr_val * (period - 1) + tr[i]) / period

    return np.float64(atr_val)


@njit(cache=True)
def calculate_atr_array(
    highs:  np.ndarray,
    lows:   np.ndarray,
    closes: np.ndarray,
    period: int,
) -> np.ndarray:
    """
    Wilder's Average True Range — returns full ATR array.

    Used by the backtest replay and gate validation scripts where per-candle
    ATR values are needed for the full 3-month dataset.

    Returns:
        float64 array of ATR values, same length as input arrays.
        Early values (before period) are back-filled with the first valid ATR.
    """
    n   = len(closes)
    atr = np.empty(n, dtype=np.float64)

    if n < period:
        for i in range(n):
            atr[i] = np.float64(0.0)
        return atr

    tr = np.empty(n, dtype=np.float64)
    tr[0] = highs[0] - lows[0]

    for i in range(1, n):
        hl = highs[i] - lows[i]
        hc = highs[i] - closes[i - 1]
        lc = lows[i]  - closes[i - 1]
        if hc < 0.0:
            hc = -hc
        if lc < 0.0:
            lc = -lc
        tr[i] = hl if hl > hc else hc
        if lc > tr[i]:
            tr[i] = lc

    init = 0.0
    for i in range(period):
        init += tr[i]
    atr[period - 1] = init / period

    for i in range(period, n):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period

    # Back-fill early positions
    for i in range(period - 1):
        atr[i] = atr[period - 1]

    return atr


# ── Numba warm-up stub ────────────────────────────────────────────────────────

def _warmup_atr():
    """
    Pre-compile all @njit ATR functions in this module.
    Called from src/detection/warmup.py at startup.
    """
    dummy_h = np.array([1.0, 1.1, 1.2, 1.1, 1.0, 1.1, 1.2, 1.1, 1.0, 1.1,
                         1.2, 1.1, 1.0, 1.1, 1.2, 1.1], dtype=np.float64)
    dummy_l = np.array([0.9, 1.0, 1.1, 1.0, 0.9, 1.0, 1.1, 1.0, 0.9, 1.0,
                         1.1, 1.0, 0.9, 1.0, 1.1, 1.0], dtype=np.float64)
    dummy_c = np.array([0.95, 1.05, 1.15, 1.05, 0.95, 1.05, 1.15, 1.05, 0.95, 1.05,
                         1.15, 1.05, 0.95, 1.05, 1.15, 1.05], dtype=np.float64)

    calculate_atr(dummy_h, dummy_l, dummy_c, 14)
    calculate_atr_array(dummy_h, dummy_l, dummy_c, 14)
