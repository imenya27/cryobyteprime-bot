"""
Project path: src/detection/zones.py

Zone Detection — FVG, IFVG, Order Block, and Zone Touch Scanner
=================================================================
Blueprint Sections 2.6, 2.7, 2.8, 2.9 — Month 4: Strategy Engine v2

Numba function registry (Section 5.3):
  scan_fvg()                  — detect Fair Value Gaps
  detect_ifvg_inversion()     — IFVG inversion by full body close only
  scan_ob_from_events()       — OB candidates from BOS/CHoCH events
  check_zone_reaction()       — zone reaction confirmation rule
  calculate_premium_discount()— premium / discount zone classifier
  batch_scan_zone_touches()   — parallel tick scan against all active zones
                                (parallel=True — called on every tick in live bot)

Blueprint rules implemented:
  Section 2.7  FVG detection (3-candle imbalance)
  Section 2.8  IFVG: inversion by candle BODY close only — wick not sufficient
  Section 2.6  OB: last opposing candle before displacement
  Section 2.6  Zone reaction: close back above/below midpoint within 2 candles
  Section 2.5  Premium/discount: 50% midpoint of swing range
  Section 5.3  batch_scan_zone_touches: parallel=True, called every tick
"""

from __future__ import annotations

import numpy as np
from numba import njit, prange
from dataclasses import dataclass, field
from typing import Optional


# ── Zone status constants ──────────────────────────────────────────────────────

STATUS_FRESH     = 0
STATUS_MITIGATED = 1
STATUS_INVALID   = 2
STATUS_BREAKER   = 3

DIRECTION_BULLISH = 1
DIRECTION_BEARISH = -1

STATUS_LABEL = {
    STATUS_FRESH:     "FRESH",
    STATUS_MITIGATED: "MITIGATED",
    STATUS_INVALID:   "INVALID",
    STATUS_BREAKER:   "BREAKER",
}


# ── Data structures ────────────────────────────────────────────────────────────

@dataclass
class FVGZone:
    """
    A single Fair Value Gap zone.

    Fields:
        top         : upper boundary of the gap
        bottom      : lower boundary of the gap
        direction   : DIRECTION_BULLISH or DIRECTION_BEARISH
        origin_idx  : index of candle[i] (first candle of 3-candle pattern)
        origin_epoch: epoch of the origin candle
        status      : STATUS_FRESH, MITIGATED, INVALID, or BREAKER
        inverted    : True if re-engineered as an IFVG
        midpoint    : (top + bottom) / 2.0 — cached at creation
    """
    top:          float
    bottom:       float
    direction:    int
    origin_idx:   int
    origin_epoch: int
    status:       int   = STATUS_FRESH
    inverted:     bool  = False
    midpoint:     float = field(init=False)

    def __post_init__(self):
        self.midpoint = (self.top + self.bottom) / 2.0


@dataclass
class OBZone:
    """
    A single Order Block zone.

    The OB is the last candle of opposing colour immediately before a
    displacement move that creates a BOS or CHoCH (Section 2.6).

    Fields:
        high         : OB candle high
        low          : OB candle low
        direction    : DIRECTION_BULLISH or DIRECTION_BEARISH
        origin_idx   : candle index of the OB
        origin_epoch : epoch of the OB candle
        is_causing   : True when this OB is the Causing OB for a CHoCH event
        status       : FRESH / MITIGATED / INVALID / BREAKER
        midpoint     : (high + low) / 2.0
    """
    high:         float
    low:          float
    direction:    int
    origin_idx:   int
    origin_epoch: int
    is_causing:   bool  = False
    status:       int   = STATUS_FRESH
    midpoint:     float = field(init=False)

    def __post_init__(self):
        self.midpoint = (self.high + self.low) / 2.0


# ── Numba: FVG scanner ────────────────────────────────────────────────────────

@njit(cache=True)
def scan_fvg(
    highs:  np.ndarray,
    lows:   np.ndarray,
    opens:  np.ndarray,
    closes: np.ndarray,
    epochs: np.ndarray,
) -> tuple:
    """
    Scan OHLCV arrays for all Fair Value Gaps.

    Blueprint Section 2.7:
      Bullish FVG: lows[i+2] > highs[i]   → gap = (highs[i], lows[i+2])
      Bearish FVG: highs[i+2] < lows[i]   → gap = (highs[i+2], lows[i])

    Only complete 3-candle patterns — the last 2 candles cannot form a new
    FVG because candle[i+2] has not yet closed. No lookahead.

    Returns six parallel arrays (index-aligned):
        fvg_tops      float64[M] — upper gap boundaries
        fvg_bots      float64[M] — lower gap boundaries
        fvg_dirs      int8[M]    — 1=bullish, -1=bearish
        fvg_origins   int64[M]   — index of candle[i]
        fvg_epochs    int64[M]   — epoch of candle[i]
        fvg_mids      float64[M] — midpoints (top+bot)/2
    """
    n = len(highs)
    max_fvg = n

    fvg_tops    = np.empty(max_fvg, dtype=np.float64)
    fvg_bots    = np.empty(max_fvg, dtype=np.float64)
    fvg_dirs    = np.empty(max_fvg, dtype=np.int8)
    fvg_origins = np.empty(max_fvg, dtype=np.int64)
    fvg_epochs  = np.empty(max_fvg, dtype=np.int64)
    fvg_mids    = np.empty(max_fvg, dtype=np.float64)

    count = 0

    for i in range(n - 2):
        if lows[i + 2] > highs[i]:
            top = lows[i + 2]
            bot = highs[i]
            fvg_tops[count]    = top
            fvg_bots[count]    = bot
            fvg_dirs[count]    = np.int8(1)
            fvg_origins[count] = np.int64(i)
            fvg_epochs[count]  = epochs[i]
            fvg_mids[count]    = (top + bot) * 0.5
            count += 1
        elif highs[i + 2] < lows[i]:
            top = lows[i]
            bot = highs[i + 2]
            fvg_tops[count]    = top
            fvg_bots[count]    = bot
            fvg_dirs[count]    = np.int8(-1)
            fvg_origins[count] = np.int64(i)
            fvg_epochs[count]  = epochs[i]
            fvg_mids[count]    = (top + bot) * 0.5
            count += 1

    return (
        fvg_tops[:count],
        fvg_bots[:count],
        fvg_dirs[:count],
        fvg_origins[:count],
        fvg_epochs[:count],
        fvg_mids[:count],
    )


# ── Numba: IFVG inversion detector ────────────────────────────────────────────

@njit(cache=True)
def detect_ifvg_inversion(
    fvg_top:   float,
    fvg_bot:   float,
    direction: np.int8,
    closes:    np.ndarray,
    start_idx: int,
) -> int:
    """
    Detect whether a FVG has been inverted by a full candle BODY close.

    Blueprint Section 2.8 CRITICAL RULE:
      Inversion requires a full close beyond the far boundary.
      Wick-only penetration does NOT invert the gap.

    Bullish FVG (direction=1):
      Inversion when closes[i] < fvg_bot (close below bottom boundary)
      Inverted zone now acts as resistance (bearish IFVG).

    Bearish FVG (direction=-1):
      Inversion when closes[i] > fvg_top (close above top boundary)
      Inverted zone now acts as support (bullish IFVG).

    Returns:
        Index of the inversion candle, or -1 if no inversion found.
    """
    n = len(closes)
    for i in range(start_idx, n):
        if direction == np.int8(1):
            if closes[i] < fvg_bot:
                return i
        else:
            if closes[i] > fvg_top:
                return i
    return -1


# ── Numba: OB scanner ─────────────────────────────────────────────────────────

@njit(cache=True)
def scan_ob_from_events(
    opens:        np.ndarray,
    highs:        np.ndarray,
    lows:         np.ndarray,
    closes:       np.ndarray,
    epochs:       np.ndarray,
    event_dirs:   np.ndarray,
    event_sw_idx: np.ndarray,
) -> tuple:
    """
    Extract Order Block candidates from a set of BOS/CHoCH displacement events.

    For each event, the OB is the last candle of opposing colour before the
    swing point that was broken (Section 2.6):
      BULLISH break → last bearish candle (close < open) before swing_idx
      BEARISH break → last bullish candle (close > open) before swing_idx

    Returns five parallel arrays:
        ob_highs   float64[M] — OB candle high  (NaN if not found)
        ob_lows    float64[M] — OB candle low   (NaN if not found)
        ob_epochs  int64[M]   — OB candle epoch (-1 if not found)
        ob_origins int64[M]   — OB candle index (-1 if not found)
        ob_dirs    int8[M]    — direction of the OB (same as event)
    """
    m = len(event_dirs)

    ob_highs   = np.full(m, np.nan, dtype=np.float64)
    ob_lows    = np.full(m, np.nan, dtype=np.float64)
    ob_epochs  = np.full(m, -1,    dtype=np.int64)
    ob_origins = np.full(m, -1,    dtype=np.int64)
    ob_dirs    = np.empty(m,       dtype=np.int8)

    for k in range(m):
        direction  = event_dirs[k]
        sw_idx     = int(event_sw_idx[k])
        ob_dirs[k] = direction

        scan_end = sw_idx - 1
        for i in range(scan_end, -1, -1):
            if direction == np.int8(1):
                if closes[i] < opens[i]:
                    ob_highs[k]   = highs[i]
                    ob_lows[k]    = lows[i]
                    ob_epochs[k]  = epochs[i]
                    ob_origins[k] = np.int64(i)
                    break
            else:
                if closes[i] > opens[i]:
                    ob_highs[k]   = highs[i]
                    ob_lows[k]    = lows[i]
                    ob_epochs[k]  = epochs[i]
                    ob_origins[k] = np.int64(i)
                    break

    return ob_highs, ob_lows, ob_epochs, ob_origins, ob_dirs


# ── Numba: zone reaction checker ──────────────────────────────────────────────

@njit(cache=True)
def check_zone_reaction(
    closes:      np.ndarray,
    zone_top:    float,
    zone_bot:    float,
    direction:   np.int8,
    entry_idx:   int,
    max_candles: int,
) -> bool:
    """
    Zone Reaction Confirmation Rule (Section 2.6 / Section 3.1 Step 10).

    When price enters the zone, it must close back above (bullish) or below
    (bearish) the zone's 50% midpoint within max_candles candles (config: 2).

    If price closes through the far boundary without this reaction: INVALID.

    Returns:
        True if reaction confirmed within max_candles, False otherwise.
    """
    midpoint = (zone_top + zone_bot) * 0.5
    n        = len(closes)
    end_idx  = min(entry_idx + max_candles + 1, n)

    for i in range(entry_idx, end_idx):
        if direction == np.int8(1):
            if closes[i] > midpoint:
                return True
            if closes[i] < zone_bot:
                return False
        else:
            if closes[i] < midpoint:
                return True
            if closes[i] > zone_top:
                return False

    return False


# ── Numba: premium/discount calculator ────────────────────────────────────────

@njit(cache=True)
def calculate_premium_discount(
    swing_high:    float,
    swing_low:     float,
    current_price: float,
) -> np.int8:
    """
    Calculate whether current price is in premium, discount, or equilibrium.

    Blueprint Section 2.5:
      Midpoint = (swing_high + swing_low) / 2.0
      PREMIUM      = price above midpoint  → int8(1)
      DISCOUNT     = price below midpoint  → int8(-1)
      EQUILIBRIUM  = price at midpoint     → int8(0)

    Returns:
        int8: 1 = premium, -1 = discount, 0 = equilibrium
    """
    if swing_high <= swing_low:
        return np.int8(0)
    midpoint = (swing_high + swing_low) * 0.5
    if current_price > midpoint:
        return np.int8(1)
    if current_price < midpoint:
        return np.int8(-1)
    return np.int8(0)


# ── Numba: batch zone touch scanner (parallel) ────────────────────────────────

@njit(cache=True, parallel=True)
def batch_scan_zone_touches(
    tick_price: float,
    zone_tops:  np.ndarray,
    zone_bots:  np.ndarray,
) -> np.ndarray:
    """
    Batch-scan all active zones for price touches at the current tick.

    Blueprint Section 5.3 — parallel=True:
      Called on every tick while the bot is in AWAITING_RETRACEMENT state.
      M zones are evaluated in parallel against the current tick price.
      parallel=True is justified because M can be 10-50 active zones and
      this function runs thousands of times per session.

    A zone is "touched" when the tick price is within or at the zone boundaries:
      tick_price >= zone_bot  AND  tick_price <= zone_top

    This is used by the state machine (Month 5) to trigger zone approach
    monitoring and eventual zone reaction confirmation.

    Args:
        tick_price : current bid/ask tick price (float64)
        zone_tops  : float64[M] — upper boundaries of all active zones
        zone_bots  : float64[M] — lower boundaries of all active zones

    Returns:
        bool[M] — True for each zone where the tick price is inside the zone.
    """
    m      = len(zone_tops)
    result = np.empty(m, dtype=np.bool_)

    for k in prange(m):
        result[k] = (tick_price >= zone_bots[k]) and (tick_price <= zone_tops[k])

    return result


# ── Python: FVG zone library (stateful wrapper) ───────────────────────────────

class FVGLibrary:
    """
    Stateful FVG zone manager for one timeframe.

    Maintains a list of FVGZone objects. On each candle close:
      1. Scan new candles for fresh FVGs (scan_fvg)
      2. Update existing zones: check for IFVG inversion, mitigation, invalidation
      3. Prune MITIGATED and INVALID zones from the active pool

    Usage:
        lib = FVGLibrary(label="5m")
        active = lib.update(df)  # returns list of active FVGZone objects
    """

    def __init__(self, label: str):
        self.label  = label
        self.zones: list[FVGZone] = []
        self._last_processed_idx: int = 0

    def update(self, df) -> list[FVGZone]:
        """
        Update the FVG library with new candles from df.

        Args:
            df: Pandas DataFrame with columns epoch, open, high, low, close.
                Sorted chronologically. Full dataset (not just new candles).

        Returns:
            List of currently active (FRESH or BREAKER) FVGZone objects.
        """
        if df is None or len(df) < 3:
            return self.zones

        opens  = df["open"].to_numpy(dtype=np.float64)
        highs  = df["high"].to_numpy(dtype=np.float64)
        lows   = df["low"].to_numpy(dtype=np.float64)
        closes = df["close"].to_numpy(dtype=np.float64)
        epochs = df["epoch"].to_numpy(dtype=np.int64)

        existing_origins = {z.origin_idx for z in self.zones}

        (fvg_tops, fvg_bots, fvg_dirs,
         fvg_origins, fvg_epochs, fvg_mids) = scan_fvg(
            highs, lows, opens, closes, epochs
        )

        for k in range(len(fvg_tops)):
            idx = int(fvg_origins[k])
            if idx not in existing_origins:
                zone = FVGZone(
                    top=float(fvg_tops[k]),
                    bottom=float(fvg_bots[k]),
                    direction=int(fvg_dirs[k]),
                    origin_idx=idx,
                    origin_epoch=int(fvg_epochs[k]),
                )
                self.zones.append(zone)
                existing_origins.add(idx)

        for zone in self.zones:
            if zone.status not in (STATUS_FRESH, STATUS_BREAKER):
                continue

            start_check = zone.origin_idx + 3

            for i in range(start_check, len(closes)):
                c = closes[i]
                h = highs[i]
                l = lows[i]

                if zone.direction == DIRECTION_BULLISH and not zone.inverted:
                    if c < zone.bottom:
                        zone.inverted  = True
                        zone.direction = DIRECTION_BEARISH
                        zone.status    = STATUS_BREAKER
                        break
                    if l <= zone.top and c > zone.midpoint:
                        zone.status = STATUS_MITIGATED
                        break
                    if c < zone.bottom:
                        zone.status = STATUS_INVALID
                        break

                elif zone.direction == DIRECTION_BEARISH and not zone.inverted:
                    if c > zone.top:
                        zone.inverted  = True
                        zone.direction = DIRECTION_BULLISH
                        zone.status    = STATUS_BREAKER
                        break
                    if h >= zone.bottom and c < zone.midpoint:
                        zone.status = STATUS_MITIGATED
                        break
                    if c > zone.top:
                        zone.status = STATUS_INVALID
                        break

        return [z for z in self.zones
                if z.status in (STATUS_FRESH, STATUS_BREAKER)]

    def reset(self):
        """Clear all tracked zones. Called after reconnect."""
        self.zones.clear()
        self._last_processed_idx = 0

    def get_active(self) -> list[FVGZone]:
        """Return all FRESH and BREAKER zones."""
        return [z for z in self.zones if z.status in (STATUS_FRESH, STATUS_BREAKER)]

    def get_by_direction(self, direction: int) -> list[FVGZone]:
        """Return active zones matching the given direction."""
        return [z for z in self.get_active() if z.direction == direction]


# ── Numba warm-up stubs (called from warmup.py) ───────────────────────────────

def _warmup_zones():
    """
    Pre-compile all @njit functions in this module.
    Called from src/detection/warmup.py at bot startup.
    Uses minimum-size dummy arrays of the correct dtype.
    """
    dummy_h  = np.array([1.0, 1.1, 1.2, 1.1, 1.0, 1.1, 1.2, 1.1, 1.0, 1.1],
                         dtype=np.float64)
    dummy_l  = np.array([0.9, 0.95, 1.05, 0.95, 0.85, 0.95, 1.05, 0.95, 0.85, 0.95],
                         dtype=np.float64)
    dummy_o  = np.array([0.95, 1.0, 1.1, 1.0, 0.9, 1.0, 1.1, 1.0, 0.9, 1.0],
                         dtype=np.float64)
    dummy_c  = np.array([1.0, 1.05, 1.15, 0.95, 0.88, 1.05, 1.15, 0.95, 0.88, 1.05],
                         dtype=np.float64)
    dummy_ep = np.arange(10, dtype=np.int64) * 300

    # scan_fvg
    scan_fvg(dummy_h, dummy_l, dummy_o, dummy_c, dummy_ep)

    # detect_ifvg_inversion
    detect_ifvg_inversion(1.15, 1.0, np.int8(1), dummy_c, 0)

    # scan_ob_from_events
    ev_dirs   = np.array([1, -1], dtype=np.int8)
    ev_sw_idx = np.array([3, 7],  dtype=np.int64)
    scan_ob_from_events(dummy_o, dummy_h, dummy_l, dummy_c, dummy_ep,
                        ev_dirs, ev_sw_idx)

    # check_zone_reaction
    check_zone_reaction(dummy_c, 1.15, 1.0, np.int8(1), 3, 2)

    # calculate_premium_discount
    calculate_premium_discount(1.2, 0.9, 1.05)

    # batch_scan_zone_touches (parallel) — warm up with 3 zones
    zone_tops = np.array([1.15, 1.20, 1.10], dtype=np.float64)
    zone_bots = np.array([1.05, 1.10, 1.00], dtype=np.float64)
    batch_scan_zone_touches(np.float64(1.12), zone_tops, zone_bots)
