"""
Project path: src/strategy/swing_detector.py

Swing Point Detector
=====================
Implements blueprint Section 2.2 — Swing Point Detection.

Blueprint rule (Section 2.2):
  A swing HIGH is confirmed when a pivot candle has at least N candles
  with lower highs on both its left and right sides.
  A swing LOW is confirmed when a pivot candle has at least N candles
  with higher lows on both sides.
  Start with N=3. Optimise during unit backtesting.

No-lookahead guarantee:
  The detector scans range(n, length - n). A swing at index j is
  confirmed only once n candles to its right have been observed. The
  last n positions in any array can never contain a confirmed swing.
  At candle i, only candles 0..i are used. No future data ever used.

Numba warmup (Section 9.1 Step 9):
  Call warmup_swing_detector() at bot startup before live data arrives.
  This pre-compiles all @njit functions so the first real call has no
  compilation delay. Warmup uses dummy arrays of the correct dtype.

ATR (Section 8.1):
  Wilder's Average True Range with the standard period from config.
  Used by sweep detection, stop loss sizing, and zone distance checks.
  Included here because it depends on the same OHLCV arrays as swing
  detection and all callers import from one place.
"""

import numpy as np
from numba import njit

# ── Swing point detection ─────────────────────────────────────────────────────

@njit(cache=True)
def detect_swings(highs: np.ndarray, lows: np.ndarray, n: int):
    """
    Detect all confirmed swing highs and swing lows in OHLCV arrays.

    A swing HIGH at index i is confirmed when:
      highs[i] > highs[i-j]  for all j in 1..n  (left side)
      highs[i] > highs[i+j]  for all j in 1..n  (right side)

    A swing LOW at index i is confirmed when:
      lows[i] < lows[i-j]    for all j in 1..n  (left side)
      lows[i] < lows[i+j]    for all j in 1..n  (right side)

    Only strict inequality — equal values do not confirm a swing.
    This avoids marking flat tops/bottoms as multiple consecutive swings.

    Args:
        highs:  float64 array of candle high prices, chronological order
        lows:   float64 array of candle low prices, chronological order
        n:      number of candles required on each side (N=3 from config)

    Returns:
        sh_idx   : int64 array — indices of confirmed swing highs
        sh_price : float64 array — high prices at those indices
        sl_idx   : int64 array — indices of confirmed swing lows
        sl_price : float64 array — low prices at those indices
    """
    length = len(highs)

    # Pre-allocate output arrays at maximum possible size
    # Maximum swings possible = (length - 2*n) for each type
    max_swings = length

    sh_idx   = np.empty(max_swings, dtype=np.int64)
    sh_price = np.empty(max_swings, dtype=np.float64)
    sl_idx   = np.empty(max_swings, dtype=np.int64)
    sl_price = np.empty(max_swings, dtype=np.float64)

    sh_count = 0
    sl_count = 0

    # Scan only the range where both left and right windows fit
    for i in range(n, length - n):

        # ── Swing HIGH check ──────────────────────────────────────────────
        is_sh = True

        for j in range(1, n + 1):
            if highs[i - j] >= highs[i]:
                is_sh = False
                break

        if is_sh:
            for j in range(1, n + 1):
                if highs[i + j] >= highs[i]:
                    is_sh = False
                    break

        if is_sh:
            sh_idx[sh_count]   = i
            sh_price[sh_count] = highs[i]
            sh_count += 1

        # ── Swing LOW check ───────────────────────────────────────────────
        is_sl = True

        for j in range(1, n + 1):
            if lows[i - j] <= lows[i]:
                is_sl = False
                break

        if is_sl:
            for j in range(1, n + 1):
                if lows[i + j] <= lows[i]:
                    is_sl = False
                    break

        if is_sl:
            sl_idx[sl_count]   = i
            sl_price[sl_count] = lows[i]
            sl_count += 1

    return (
        sh_idx[:sh_count],
        sh_price[:sh_count],
        sl_idx[:sl_count],
        sl_price[:sl_count],
    )


# ── ATR — Wilder's Average True Range ────────────────────────────────────────

@njit(cache=True)
def compute_atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int):
    """
    Wilder's Average True Range (ATR).

    True Range at index i:
      TR[i] = max(high-low, |high-prev_close|, |low-prev_close|)

    ATR uses Wilder's smoothing (RMA):
      ATR[period-1] = mean(TR[0:period])
      ATR[i]        = (ATR[i-1] * (period-1) + TR[i]) / period

    Early values (index < period-1) are back-filled with the first
    valid ATR value. This avoids NaN in downstream calculations.

    Args:
        highs:   float64 array of high prices
        lows:    float64 array of low prices
        closes:  float64 array of close prices
        period:  ATR lookback period (14 from config)

    Returns:
        atr: float64 array, same length as input arrays
    """
    n   = len(closes)
    tr  = np.empty(n, dtype=np.float64)
    atr = np.empty(n, dtype=np.float64)

    # True Range — first candle has no previous close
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

    # Initial ATR — simple average of first 'period' true ranges
    init = 0.0
    for i in range(period):
        init += tr[i]
    atr[period - 1] = init / period

    # Wilder's smoothing for subsequent values
    for i in range(period, n):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period

    # Back-fill early positions with first valid ATR
    for i in range(period - 1):
        atr[i] = atr[period - 1]

    return atr


# ── Numba warmup — Section 9.1 Step 9 ────────────────────────────────────────

def warmup_swing_detector():
    """
    Pre-compile all @njit functions by calling them with minimal dummy arrays.
    Must be called at startup before live data arrives.
    First call triggers JIT compilation (1-3 seconds).
    All subsequent calls return immediately.
    """
    dummy_high  = np.array([1.0, 2.0, 3.0, 2.0, 1.0, 2.0, 3.0, 2.0, 1.0,
                             2.0, 3.0, 2.0, 1.0, 2.0], dtype=np.float64)
    dummy_low   = np.array([0.5, 1.5, 2.5, 1.5, 0.5, 1.5, 2.5, 1.5, 0.5,
                             1.5, 2.5, 1.5, 0.5, 1.5], dtype=np.float64)
    dummy_close = np.array([0.8, 1.8, 2.8, 1.8, 0.8, 1.8, 2.8, 1.8, 0.8,
                             1.8, 2.8, 1.8, 0.8, 1.8], dtype=np.float64)

    detect_swings(dummy_high, dummy_low, 3)
    compute_atr(dummy_high, dummy_low, dummy_close, 5)
