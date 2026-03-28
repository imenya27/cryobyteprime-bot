"""
Project path: src/detection/liquidity.py

Liquidity Sweep Detection
==========================
Blueprint Section 2.4 — Month 4: Strategy Engine v2

Responsibilities:
  - check_liquidity_sweep()  : confirm a liquidity sweep event (wick + close-back)
  - check_po3_manipulation() : confirm sweep broke BEYOND the PO3 accumulation range
  - scan_equal_levels()      : identify equal highs / equal lows (dense liquidity pools)
  - compute_draw_on_liquidity(): return nearest BSL (bullish) or SSL (bearish) target

Blueprint rules (Section 2.4):
  Sweep Confirmation Rule:
    CONFIRMED only when BOTH conditions met:
    (1) Price wicks through a flagged liquidity level by min_wick points OR 0.5x ATR
        (whichever is smaller)
    (2) Price closes BACK on the original side within the same candle or 2 subsequent
        candles. Wick-only penetration WITHOUT close-back does NOT confirm a sweep.

  PO3 Manipulation rule (v4.0 NEW — Section 2.4 / Step 6):
    The sweep wick must penetrate BEYOND the PO3 accumulation range boundary
    (Asian session range high/low or prior 4H candle high/low).
    A sweep that stays inside the accumulation range = range noise, not Manipulation.

  Equal Highs/Lows (Section 2.4):
    Two swing points are equal when within 0.1% of price OR 0.5x ATR.
    These represent the densest liquidity pools — highest priority targets.

  Sweep staleness (config: sweep_recency_candles = 5):
    A sweep older than 5 x 5-min candles (~25 min) is stale and rejected.

Numba warm-up:
  Call warmup_liquidity() at startup — see src/detection/warmup.py.

FIX (v4.1.1):
  check_liquidity_sweep() previously only examined the LAST candle in the
  provided array as the potential sweep candle. This was wrong — the sweep
  candle may occur anywhere in the window. The function now scans every candle
  in the array for a valid wick penetration, then checks close-back on that
  candle and the next check_candles candles. The first confirmed sweep found
  is returned True. This matches the blueprint rule which says "within the same
  candle or 2 subsequent candles" — it doesn't restrict which candle in the
  window performs the sweep.
"""

from __future__ import annotations

import numpy as np
from numba import njit


# ── Numba: liquidity sweep confirmation ───────────────────────────────────────

@njit(cache=True)
def check_liquidity_sweep(
    highs:         np.ndarray,
    lows:          np.ndarray,
    closes:        np.ndarray,
    level:         float,
    direction:     np.int8,
    min_wick:      float,
    atr:           float,
    check_candles: int,
) -> bool:
    """
    Confirm a liquidity sweep event within the provided candle window.

    Blueprint Section 2.4 — Sweep Confirmation Rule:
      A sweep is CONFIRMED when BOTH:
        (1) A candle's wick penetrates the liquidity level by at least
            min(min_wick, 0.5 * atr) price points
        (2) Price closes BACK on the original side of the level within
            the same candle or the next check_candles candles

    The function scans ALL candles in the provided array for a sweep candle,
    not only the last candle. This is correct because the caller may pass a
    window where the sweep occurred at any position, and close-back may be
    confirmed on a subsequent candle within the same window.

    Args:
        highs, lows, closes : float64 OHLCV arrays for the window being evaluated
        level        : the liquidity level to check (swing high or swing low price)
        direction    : 1  = bullish sweep (swept SSL below level, then closed above)
                      -1 = bearish sweep (swept BSL above level, then closed below)
        min_wick     : minimum wick penetration in price points (config: 3.0)
        atr          : current ATR value — used to compute 0.5x ATR threshold
        check_candles: max subsequent candles to check for close-back (config: 2)

    Returns:
        True if any candle in the array produces a confirmed sweep.
    """
    n = len(closes)
    if n < 1:
        return False

    # Effective wick threshold: smaller of min_wick and 0.5 * ATR
    wick_threshold = min_wick
    if atr > 0.0:
        half_atr = atr * 0.5
        if half_atr < wick_threshold:
            wick_threshold = half_atr

    for i in range(n):
        if direction == np.int8(1):
            # Bullish sweep: wick went BELOW the level
            penetration = level - lows[i]
            if penetration < wick_threshold:
                continue  # this candle's wick is insufficient

            # Close-back check: same candle or next check_candles
            end = min(i + check_candles + 1, n)
            for j in range(i, end):
                if closes[j] > level:
                    return True  # confirmed

        else:
            # Bearish sweep: wick went ABOVE the level
            penetration = highs[i] - level
            if penetration < wick_threshold:
                continue

            end = min(i + check_candles + 1, n)
            for j in range(i, end):
                if closes[j] < level:
                    return True  # confirmed

    return False


# ── Numba: PO3 manipulation filter ───────────────────────────────────────────

@njit(cache=True)
def check_po3_manipulation(
    sweep_wick_extreme: float,
    direction:          np.int8,
    accum_high:         float,
    accum_low:          float,
) -> bool:
    """
    Confirm the sweep penetrated BEYOND the PO3 accumulation range boundary.

    Blueprint Section 2.4 / Section 3.1 Step 6 (v4.0 NEW):
      The sweep wick must break BEYOND the accumulation range boundary.
      A sweep that stays inside the accumulation range is range noise, not
      a genuine Manipulation leg. Reject it.

    Args:
        sweep_wick_extreme: the extreme wick price of the sweep candle
                            (lows[i] for bullish sweep, highs[i] for bearish sweep)
        direction     : 1  = bullish (sweep went below accum_low)
                       -1 = bearish (sweep went above accum_high)
        accum_high    : PO3 accumulation range high (Asian session or prior 4H high)
        accum_low     : PO3 accumulation range low  (Asian session or prior 4H low)

    Returns:
        True if the sweep wick extended beyond the accumulation range boundary.
    """
    if direction == np.int8(1):
        # Bullish: wick must go below accumulation low
        return sweep_wick_extreme < accum_low
    else:
        # Bearish: wick must go above accumulation high
        return sweep_wick_extreme > accum_high


# ── Numba: equal highs / equal lows detector ─────────────────────────────────

@njit(cache=True)
def scan_equal_levels(
    sh_prices:        np.ndarray,
    sh_indices:       np.ndarray,
    sl_prices:        np.ndarray,
    sl_indices:       np.ndarray,
    atr:              float,
    eq_threshold_pct: float,
) -> tuple:
    """
    Identify equal highs and equal lows — densest liquidity pools.

    Blueprint Section 2.4:
      Two swing points are EQUAL when within 0.1% of price OR 0.5x ATR
      (whichever is smaller).

    Args:
        sh_prices   : float64 array of confirmed swing high prices
        sh_indices  : int64 array of corresponding swing high indices
        sl_prices   : float64 array of confirmed swing low prices
        sl_indices  : int64 array of corresponding swing low indices
        atr         : current ATR value
        eq_threshold_pct: equality threshold as a fraction (config: 0.001 = 0.1%)

    Returns six parallel arrays:
        eq_high_prices  float64[K] — equal high levels (mean of paired prices)
        eq_high_idx0    int64[K]   — first swing high index in each pair
        eq_high_idx1    int64[K]   — second swing high index in each pair
        eq_low_prices   float64[L] — equal low levels
        eq_low_idx0     int64[L]
        eq_low_idx1     int64[L]
    """
    def _threshold(ref_price):
        pct_thr = ref_price * eq_threshold_pct
        atr_thr = atr * 0.5 if atr > 0.0 else pct_thr
        return pct_thr if pct_thr < atr_thr else atr_thr

    n_sh   = len(sh_prices)
    max_eq = n_sh * n_sh
    eq_h_prices = np.empty(max_eq, dtype=np.float64)
    eq_h_idx0   = np.empty(max_eq, dtype=np.int64)
    eq_h_idx1   = np.empty(max_eq, dtype=np.int64)
    eh_count    = 0

    for i in range(n_sh):
        for j in range(i + 1, n_sh):
            diff = sh_prices[i] - sh_prices[j]
            if diff < 0.0:
                diff = -diff
            thr = _threshold(sh_prices[i])
            if diff <= thr:
                eq_h_prices[eh_count] = (sh_prices[i] + sh_prices[j]) * 0.5
                eq_h_idx0[eh_count]   = sh_indices[i]
                eq_h_idx1[eh_count]   = sh_indices[j]
                eh_count += 1

    n_sl   = len(sl_prices)
    max_el = n_sl * n_sl
    eq_l_prices = np.empty(max_el, dtype=np.float64)
    eq_l_idx0   = np.empty(max_el, dtype=np.int64)
    eq_l_idx1   = np.empty(max_el, dtype=np.int64)
    el_count    = 0

    for i in range(n_sl):
        for j in range(i + 1, n_sl):
            diff = sl_prices[i] - sl_prices[j]
            if diff < 0.0:
                diff = -diff
            thr = _threshold(sl_prices[i])
            if diff <= thr:
                eq_l_prices[el_count] = (sl_prices[i] + sl_prices[j]) * 0.5
                eq_l_idx0[el_count]   = sl_indices[i]
                eq_l_idx1[el_count]   = sl_indices[j]
                el_count += 1

    return (
        eq_h_prices[:eh_count],
        eq_h_idx0[:eh_count],
        eq_h_idx1[:eh_count],
        eq_l_prices[:el_count],
        eq_l_idx0[:el_count],
        eq_l_idx1[:el_count],
    )


# ── Numba: draw on liquidity ──────────────────────────────────────────────────

@njit(cache=True)
def compute_draw_on_liquidity(
    current_price: float,
    bias:          np.int8,
    sh_prices:     np.ndarray,
    sh_indices:    np.ndarray,
    sl_prices:     np.ndarray,
    sl_indices:    np.ndarray,
    current_idx:   int,
) -> tuple:
    """
    Identify the nearest draw on liquidity target.

    Blueprint Section 2.4:
      BULLISH structure: nearest BSL above current price (buy-side = swing highs)
      BEARISH structure: nearest SSL below current price (sell-side = swing lows)

    Args:
        current_price : current market price
        bias          : 1=bullish, -1=bearish, 0=neutral
        sh_prices, sh_indices: confirmed swing high arrays
        sl_prices, sl_indices: confirmed swing low arrays
        current_idx   : current candle index

    Returns:
        (target_price, target_index, found)
        found=False means no valid draw on liquidity target exists.
    """
    if bias == np.int8(1):
        best_price = np.float64(1e18)
        best_idx   = np.int64(-1)
        for k in range(len(sh_prices)):
            if sh_prices[k] > current_price and sh_indices[k] <= current_idx:
                if sh_prices[k] < best_price:
                    best_price = sh_prices[k]
                    best_idx   = sh_indices[k]
        if best_idx >= 0:
            return best_price, best_idx, True
        return np.float64(0.0), np.int64(-1), False

    elif bias == np.int8(-1):
        best_price = np.float64(-1e18)
        best_idx   = np.int64(-1)
        for k in range(len(sl_prices)):
            if sl_prices[k] < current_price and sl_indices[k] <= current_idx:
                if sl_prices[k] > best_price:
                    best_price = sl_prices[k]
                    best_idx   = sl_indices[k]
        if best_idx >= 0:
            return best_price, best_idx, True
        return np.float64(0.0), np.int64(-1), False

    return np.float64(0.0), np.int64(-1), False


# ── Numba warm-up stub ────────────────────────────────────────────────────────

def _warmup_liquidity():
    """
    Pre-compile all @njit functions in this module.
    Called from src/detection/warmup.py at startup.
    """
    h  = np.array([1.1, 1.2, 1.15, 1.1, 1.05], dtype=np.float64)
    l  = np.array([0.9, 1.0, 1.05, 0.95, 0.85], dtype=np.float64)
    c  = np.array([1.0, 1.15, 1.1, 1.0, 0.9],   dtype=np.float64)

    check_liquidity_sweep(h, l, c, 1.0, np.int8(1), 3.0, 5.0, 2)
    check_po3_manipulation(0.88, np.int8(1), 1.2, 0.9)

    sh_p = np.array([1.1, 1.15], dtype=np.float64)
    sh_i = np.array([2, 4],      dtype=np.int64)
    sl_p = np.array([0.9, 0.92], dtype=np.float64)
    sl_i = np.array([1, 3],      dtype=np.int64)

    scan_equal_levels(sh_p, sh_i, sl_p, sl_i, 5.0, 0.001)
    compute_draw_on_liquidity(1.0, np.int8(1), sh_p, sh_i, sl_p, sl_i, 4)


# ── Numba: Distribution Progress Tracker (v4.2 NEW — Section 5.3) ─────────────

@njit(cache=True)
def track_distribution_progress(
    swing_highs:     np.ndarray,
    swing_lows:      np.ndarray,
    choch_indices:   np.ndarray,
    direction:       np.int8,
    progress_marker: float,
) -> np.int8:
    """
    Track distribution progress marker and return failed cycle count.

    Blueprint Section 5.3 (v4.2) exact signature:
      Input:  swing_highs: float64[N], swing_lows: float64[N],
              choch_indices: int64[M], direction: int8,
              progress_marker: float64
      Output: int8 — current failed cycle count: 0, 1, or 2

    Blueprint Section 4.4 logic:
      A Distribution Progress Marker tracks the furthest price point reached
      in the distribution direction after CHoCH.
      A failed cycle is defined as: counter-CHoCH fires AND recovery CHoCH
      fires back in trade direction BUT recovery fails to set a new progress
      marker beyond the stored marker.

      This function checks whether any CHoCH event in choch_indices that
      aligns with the trade direction set a new price extreme beyond the
      current progress_marker. If it did not, it represents a failed cycle.

      Returns the count of failed cycles detected (0, 1, or 2).
      When count reaches distribution_stall_cycles → DISTRIBUTION_STALL.

    Called: on every 5-min candle close while ORDER_PLACED and
            order:mode == DIRECT and price has NOT yet entered the OTE zone.
            Suspended once price enters the OTE zone (Mode B takes over).

    Args:
        swing_highs     : float64[N] — confirmed swing high prices
        swing_lows      : float64[N] — confirmed swing low prices
        choch_indices   : int64[M]   — indices of recent CHoCH events
        direction       : int8 — 1=BULLISH, -1=BEARISH trade direction
        progress_marker : float64 — furthest price reached in distribution direction

    Returns:
        int8 — number of failed distribution cycles detected (0, 1, or 2)
    """
    m = len(choch_indices)
    if m == 0:
        return np.int8(0)

    failed_cycles = np.int8(0)

    for k in range(m):
        idx = int(choch_indices[k])
        if direction == np.int8(1):
            # BULLISH: look at swing high at this CHoCH index
            if idx < len(swing_highs):
                price_at_choch = swing_highs[idx]
                if price_at_choch <= progress_marker:
                    # Recovery CHoCH fired but did NOT set new progress marker
                    failed_cycles += np.int8(1)
                    if failed_cycles >= np.int8(2):
                        return np.int8(2)
        else:
            # BEARISH: look at swing low at this CHoCH index
            if idx < len(swing_lows):
                price_at_choch = swing_lows[idx]
                if price_at_choch >= progress_marker:
                    # Recovery CHoCH fired but did NOT set new progress marker
                    failed_cycles += np.int8(1)
                    if failed_cycles >= np.int8(2):
                        return np.int8(2)

    return failed_cycles


def _warmup_track_distribution():
    """
    Pre-compile track_distribution_progress.
    Called from warmup_detection_layer() at startup.
    Uses exact blueprint dtypes: float64[N], float64[N], int64[M], int8, float64.
    """
    dummy_sh  = np.array([1.1, 1.15, 1.2], dtype=np.float64)
    dummy_sl  = np.array([0.9, 0.88, 0.85], dtype=np.float64)
    dummy_idx = np.array([0, 1], dtype=np.int64)
    track_distribution_progress(dummy_sh, dummy_sl, dummy_idx, np.int8(1), 1.1)
    track_distribution_progress(dummy_sh, dummy_sl, dummy_idx, np.int8(-1), 0.9)
