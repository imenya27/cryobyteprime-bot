"""
Project path: src/strategy/entry_logic_base.py

Base Layer 5-Step Entry Logic — Section 3
==========================================
Implements the exact pseudocode from Section 3.1 character by character.

Section 3.1 Pseudocode (Bullish) — complete:
  IF m15_bias == BULLISH
  AND m15_poi_in_discount_zone == TRUE
  AND (ob_valid == TRUE OR fvg_valid == TRUE)
  AND liquidity_swept == TRUE
  AND sweep_recency <= 5_candles
  AND m5_choch_bullish_inside_m15_poi == TRUE
  AND zone_reaction_confirmed == TRUE
  AND risk_reward >= 2.0
  AND daily_loss_remaining > 0
  AND open_trade_count < 3
  THEN
    entry_price   = m5_choch_candle_close
    stop_loss     = m5_choch_swing_low - (0.5 * atr)     ← M5 CHoCH swing LOW
    take_profit   = next_eqh_level                         ← EQH specifically
    position_size = (account_balance * risk_pct) / (entry_price - stop_loss)

Key corrections from previous version:
  - SL is M5 CHoCH swing LOW (not sweep extreme)
  - TP is specifically EQH above (bull) or EQL below (bear) — not general swing
  - zone_reaction_confirmed is a REQUIRED condition before IN_TRADE
  - open_trade_count < 3 is checked in pseudocode — enforced here

Detection functions used (Section 7.1 — Base Layer):
  detect_swing_points       — M15 and M5
  classify_bos_choch        — M15 and M5
  scan_fvg                  — M15 zone identification
  calculate_atr             — M5 SL buffer
  check_liquidity_sweep     — M5 sweep confirmation
  calculate_premium_discount — M15 zone P/D check
  scan_equal_levels         — M15 EQH/EQL for draw on liquidity + M5 liquidity pools
  batch_scan_zone_touches   — tick-level zone monitoring (called from main_base.py)
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Optional, Tuple

import numpy as np
try:
    import structlog
except ModuleNotFoundError:
    structlog = None

from src.detection.zones     import (
    scan_fvg, calculate_premium_discount,
    DIRECTION_BULLISH, DIRECTION_BEARISH,
)
from src.detection.liquidity import (
    check_liquidity_sweep, scan_equal_levels,
)

if structlog is None:
    _fallback_logger = logging.getLogger("entry_logic_base")
    if not _fallback_logger.handlers:
        _fallback_logger.addHandler(logging.NullHandler())
    _fallback_logger.setLevel(logging.CRITICAL)

    class _FallbackBoundLogger:
        def __init__(self, logger: logging.Logger, context: Optional[dict] = None):
            self._logger = logger
            self._context = context or {}

        def bind(self, **kwargs):
            return _FallbackBoundLogger(self._logger, {**self._context, **kwargs})

        def _emit(self, level: int, event: str, **kwargs):
            payload = {**self._context, **kwargs}
            if payload:
                self._logger.log(level, "%s | %s", event, payload)
            else:
                self._logger.log(level, event)

        def info(self, event: str, **kwargs):
            self._emit(logging.INFO, event, **kwargs)

        def warning(self, event: str, **kwargs):
            self._emit(logging.WARNING, event, **kwargs)

        def error(self, event: str, **kwargs):
            self._emit(logging.ERROR, event, **kwargs)

    log = _FallbackBoundLogger(_fallback_logger)
else:
    log = structlog.get_logger()


# ── Entry Decision dataclass ───────────────────────────────────────────────

@dataclass
class BaseEntryDecision:
    """
    Complete decision from evaluate_base_entry_sequence().
    all_passed=True → all 5 steps + pseudocode conditions cleared.
    """
    all_passed:       bool  = False
    failed_step:      int   = 0       # 1-5; 0 = not evaluated
    reason:           str   = ""

    # Setup context
    direction:        str   = ""      # 'BULLISH' or 'BEARISH'
    zone_type:        str   = ""      # 'OB', 'FVG', 'OB_FVG'
    zone_top:         float = 0.0
    zone_bottom:      float = 0.0
    zone_midpoint:    float = 0.0

    # Liquidity
    sweep_level:      float = 0.0     # EQH (bear) or EQL (bull) that was swept
    liquidity_quality: str  = "STRONG" # 'STRONG' or 'WEAK' — journal note

    # Trade levels — from Section 3.1 pseudocode exactly
    entry_price:      float = 0.0     # m5_choch_candle_close
    stop_loss:        float = 0.0     # m5_choch_swing_low - (0.5 * atr)
    take_profit:      float = 0.0     # next_eqh_level (bull) or next_eql_level (bear)
    risk_reward:      float = 0.0
    position_size:    float = 0.0
    risk_pct:         float = 0.010

    # Draw on liquidity metadata
    draw_type:        str   = ""      # 'EQH' or 'EQL'
    draw_level:       float = 0.0


# ── POI identification helpers ─────────────────────────────────────────────

def find_m15_poi(
    clf_m15_state,
    m15_highs:   np.ndarray,
    m15_lows:    np.ndarray,
    m15_opens:   np.ndarray,
    m15_closes:  np.ndarray,
    m15_epochs:  np.ndarray,
    bias_int:    int,
) -> Optional[dict]:
    """
    Identify the best POI (OB, FVG, or OB+FVG overlap) on M15.

    Section 2, Step 2: "Identify OB and FVG in the correct premium/discount zone."
    Section 3, Step 2: "POI priority: OB+FVG overlap > OB alone > Fresh FVG alone.
    Always use the freshest zone — closest to the most recent BOS or CHoCH."

    Returns dict: {type, top, bottom, midpoint} or None.
    """
    ob = _find_m15_ob(clf_m15_state)
    fvg = _find_m15_fvg(m15_highs, m15_lows, m15_opens, m15_closes, m15_epochs,
                         bias_int)

    if ob and fvg:
        # Check OB+FVG overlap — highest priority
        overlap = (fvg["top"] >= ob["bottom"] and fvg["bottom"] <= ob["top"])
        if overlap:
            merged_top = min(ob["top"], fvg["top"])
            merged_bot = max(ob["bottom"], fvg["bottom"])
            return {
                "type":     "OB_FVG",
                "top":      merged_top,
                "bottom":   merged_bot,
                "midpoint": (merged_top + merged_bot) / 2.0,
            }

    if ob:
        return ob   # OB alone — second priority

    if fvg:
        return fvg  # Fresh FVG alone — acceptable per document

    return None


def _find_m15_ob(clf_m15_state) -> Optional[dict]:
    """
    Extract OB from the most recent M15 CHoCH event.
    Section 1.3: OB is ONLY valid if accompanied by BOS or CHoCH.
    Uses the Causing OB already identified by structure_classifier.
    """
    for ev in reversed(clf_m15_state.events):
        if ev.event_type in ("CHoCH", "BOS"):
            if ev.ob_high is not None and ev.ob_low is not None:
                return {
                    "type":     "OB",
                    "top":      float(ev.ob_high),
                    "bottom":   float(ev.ob_low),
                    "midpoint": (float(ev.ob_high) + float(ev.ob_low)) / 2.0,
                    "direction": ev.direction,
                }
    return None


def _find_m15_fvg(
    highs:  np.ndarray,
    lows:   np.ndarray,
    opens:  np.ndarray,
    closes: np.ndarray,
    epochs: np.ndarray,
    bias_int: int,
) -> Optional[dict]:
    """
    Scan M15 for the most recent FRESH FVG in the bias direction.
    Section 1.5: FVG is MITIGATED when price fully closes through boundary.
    """
    if len(highs) < 3:
        return None

    tops, bots, dirs, origins, fvg_epochs, mids = scan_fvg(
        highs, lows, opens, closes, epochs
    )

    target_dir = np.int8(1) if bias_int == 1 else np.int8(-1)

    # Walk backwards — freshest zone first
    for k in range(len(tops) - 1, -1, -1):
        if dirs[k] != target_dir:
            continue

        # Check FRESH status: no candle has fully closed through the boundary
        origin = int(origins[k])
        top    = float(tops[k])
        bot    = float(bots[k])

        mitigated = False
        for i in range(origin + 3, len(closes)):
            if target_dir == np.int8(1):
                if closes[i] < bot:       # full body close below bottom
                    mitigated = True; break
            else:
                if closes[i] > top:       # full body close above top
                    mitigated = True; break
        if mitigated:
            continue

        return {
            "type":     "FVG",
            "top":      top,
            "bottom":   bot,
            "midpoint": float(mids[k]),
            "direction": "BULLISH" if bias_int == 1 else "BEARISH",
        }

    return None


# ── Draw on liquidity — EQH/EQL specifically ──────────────────────────────

def find_draw_on_liquidity(
    swing_highs_prices: np.ndarray,
    swing_highs_idx:    np.ndarray,
    swing_lows_prices:  np.ndarray,
    swing_lows_idx:     np.ndarray,
    bias_int:           int,
    current_price:      float,
    atr:                float,
    eq_threshold:       float = 0.001,
) -> Tuple[float, str]:
    """
    Section 2.1 Step 3: "Mark the draw on liquidity target —
    next EQH (bullish) or EQL (bearish)."

    Section 5 Step 5: "Take Profit: the draw on liquidity identified
    in Step 2 — the next EQH above (long) or EQL below (short)."

    Uses scan_equal_levels (Section 7.1 — Base Layer active) to find
    equal high or equal low clusters. If no EQH/EQL exists, falls back
    to the nearest swing high/low as a proxy.

    Returns: (price_level, type_str) where type_str is 'EQH', 'EQL', or 'SH'/'SL'
    """
    if len(swing_highs_prices) >= 2 and len(swing_lows_prices) >= 2:
        eq_h_p, _, _, eq_l_p, _, _ = scan_equal_levels(
            swing_highs_prices, swing_highs_idx,
            swing_lows_prices,  swing_lows_idx,
            atr, eq_threshold,
        )

        if bias_int == 1:
            # Nearest EQH ABOVE current price
            candidates = [p for p in eq_h_p if p > current_price]
            if candidates:
                return float(min(candidates)), "EQH"
        else:
            # Nearest EQL BELOW current price
            candidates = [p for p in eq_l_p if p < current_price]
            if candidates:
                return float(max(candidates)), "EQL"

    # Fallback: nearest swing high/low
    if bias_int == 1:
        candidates = [p for p in swing_highs_prices if p > current_price]
        if candidates:
            return float(min(candidates)), "SH"
    else:
        candidates = [p for p in swing_lows_prices if p < current_price]
        if candidates:
            return float(max(candidates)), "SL"

    return 0.0, ""


# ── Liquidity pool detection (Step 3 first check) ─────────────────────────

def find_liquidity_pools_before_poi(
    swing_highs_prices: np.ndarray,
    swing_highs_idx:    np.ndarray,
    swing_lows_prices:  np.ndarray,
    swing_lows_idx:     np.ndarray,
    bias_int:           int,
    current_price:      float,
    zone_boundary:      float,
    atr:                float,
    eq_threshold:       float = 0.001,
) -> Tuple[bool, str, list]:
    """
    Section 3, Step 3: "Liquidity must have formed BEFORE the POI."

    Checks whether at least one EQH, EQL, or swing high/low exists
    BETWEEN current price and the zone boundary (the POI approach path).

    Section 3 Table:
      "At least one of: EQH, EQL, TLL, Asian session high/low is visible
       between current price and the POI."
      "Lower probability setup. Proceed but note in journal as WEAK liquidity."
       ← Not a hard fail. Bot proceeds but marks setup WEAK in journal.

    Returns:
        (found: bool, quality: str, levels: list)
        quality: 'STRONG' (EQH/EQL found) or 'WEAK' (only swing levels found)
    """
    if len(swing_highs_prices) < 2 or len(swing_lows_prices) < 2:
        return False, "WEAK", []

    eq_h_p, _, _, eq_l_p, _, _ = scan_equal_levels(
        swing_highs_prices, swing_highs_idx,
        swing_lows_prices,  swing_lows_idx,
        atr, eq_threshold,
    )

    if bias_int == 1:
        # Bullish: looking for EQL BELOW current price but ABOVE zone top
        # (liquidity between current price and POI approached from above)
        eql_between = [p for p in eq_l_p
                       if zone_boundary <= p <= current_price]
        if eql_between:
            return True, "STRONG", list(eql_between)

        # Trendline liquidity proxy: ascending swing lows into the POI.
        tl_levels = []
        for i in range(2, len(swing_lows_prices)):
            a = float(swing_lows_prices[i - 2])
            b = float(swing_lows_prices[i - 1])
            c = float(swing_lows_prices[i])
            if a < b < c and zone_boundary <= c <= current_price:
                tl_levels.append(c)
        if tl_levels:
            return True, "STRONG", tl_levels[-3:]

        # Fallback to swing lows
        sl_between = [p for p in swing_lows_prices
                      if zone_boundary <= p <= current_price]
        if sl_between:
            return True, "WEAK", list(sl_between)

    else:
        # Bearish: looking for EQH ABOVE current price but BELOW zone bottom
        eqh_between = [p for p in eq_h_p
                       if current_price <= p <= zone_boundary]
        if eqh_between:
            return True, "STRONG", list(eqh_between)

        # Trendline liquidity proxy: descending swing highs into the POI.
        tl_levels = []
        for i in range(2, len(swing_highs_prices)):
            a = float(swing_highs_prices[i - 2])
            b = float(swing_highs_prices[i - 1])
            c = float(swing_highs_prices[i])
            if a > b > c and current_price <= c <= zone_boundary:
                tl_levels.append(c)
        if tl_levels:
            return True, "STRONG", tl_levels[-3:]

        sh_between = [p for p in swing_highs_prices
                      if current_price <= p <= zone_boundary]
        if sh_between:
            return True, "WEAK", list(sh_between)

    return False, "WEAK", []


# ── Step functions ─────────────────────────────────────────────────────────

def step1_m15_bias(bias_int: int) -> tuple[bool, str]:
    """
    Step 1: M15 bias must be BULLISH or BEARISH.
    NEUTRAL = wait. BULLISH = longs only. BEARISH = shorts only.
    Section 1.1 CRITICAL: master filter, never overridden.
    """
    if bias_int == 1:
        return True, "M15_BIAS=BULLISH"
    if bias_int == -1:
        return True, "M15_BIAS=BEARISH"
    return False, "STEP1_FAIL: M15 bias NEUTRAL — wait for structure"


def step2_poi_in_zone(
    bias_int:       int,
    swing_high_m15: float,
    swing_low_m15:  float,
    zone_top:       float,
    zone_bottom:    float,
    zone_type:      str,
) -> tuple[bool, str]:
    """
    Step 2: POI midpoint must be in DISCOUNT (bullish) or PREMIUM (bearish).

    Section 1.2 Practical rule: "The POI for your entry must sit below that
    midpoint for longs or above it for shorts."
    Section 3, Step 2: OB + FVG overlap > OB alone > Fresh FVG alone.
    """
    if swing_high_m15 <= swing_low_m15:
        return False, "STEP2_FAIL: invalid M15 swing range"

    zone_mid = (zone_top + zone_bottom) / 2.0
    pd = calculate_premium_discount(
        np.float64(swing_high_m15),
        np.float64(swing_low_m15),
        np.float64(zone_mid),
    )
    range_mid = (swing_high_m15 + swing_low_m15) / 2.0

    if bias_int == 1 and pd == np.int8(-1):
        return True, (
            f"STEP2_OK: {zone_type} [{zone_bottom:.4f},{zone_top:.4f}] "
            f"in DISCOUNT (range mid={range_mid:.4f})"
        )
    if bias_int == -1 and pd == np.int8(1):
        return True, (
            f"STEP2_OK: {zone_type} [{zone_bottom:.4f},{zone_top:.4f}] "
            f"in PREMIUM (range mid={range_mid:.4f})"
        )

    pd_label = {np.int8(1): "PREMIUM", np.int8(-1): "DISCOUNT", np.int8(0): "EQUILIBRIUM"}
    need = "DISCOUNT" if bias_int == 1 else "PREMIUM"
    return False, (
        f"STEP2_FAIL: {zone_type} midpoint {zone_mid:.4f} is in "
        f"{pd_label.get(pd, '?')} — need {need}. Wait for new setup."
    )


def step3_liquidity_sweep(
    m5_highs:            np.ndarray,
    m5_lows:             np.ndarray,
    m5_closes:           np.ndarray,
    sweep_level:         float,
    bias_int:            int,
    atr:                 float,
    sweep_min_wick:      float = 3.0,
    candles_since_sweep: int   = 0,
    sweep_recency:       int   = 5,
    liquidity_quality:   str   = "STRONG",
) -> tuple[bool, str]:
    """
    Step 3: Liquidity sweep confirmed on M5.

    Section 3, Step 3 Table:
      Sweep confirmed: "Price wick through liquidity level + close back on
      original side within 2 candles. A wick that does not close back does
      not confirm the sweep." — Section 1.4

    Recency: "Sweep occurred within the last 5 x 5-min candles (~25 min)."
    """
    from src.strategy.invalidation_base import check_sweep_stale
    stale, reason = check_sweep_stale(candles_since_sweep, sweep_recency)
    if stale:
        return False, f"STEP3_FAIL: {reason}"

    sweep_ok = check_liquidity_sweep(
        m5_highs, m5_lows, m5_closes,
        sweep_level, np.int8(bias_int), sweep_min_wick, atr, 2
    )
    if not sweep_ok:
        return False, (
            f"STEP3_FAIL: no confirmed sweep at {sweep_level:.4f} "
            f"({'BULLISH' if bias_int == 1 else 'BEARISH'}). "
            f"Wick penetration without close-back does not confirm."
        )

    quality_note = "" if liquidity_quality == "STRONG" else " [WEAK_LIQUIDITY — journal note]"
    return True, (
        f"STEP3_OK: sweep confirmed at {sweep_level:.4f}"
        f"{quality_note}"
    )


def step4_choch_inside_zone(
    choch_direction:  Optional[str],
    choch_close:      Optional[float],
    zone_top:         float,
    zone_bottom:      float,
    zone_direction:   str,
    zone_reaction_ok: bool,
) -> tuple[bool, str]:
    """
    Step 4: M5 CHoCH fires inside M15 POI zone AND zone reaction confirmed.

    Section 3.1 pseudocode requires ALL of:
      - m5_choch_bullish_inside_m15_poi == TRUE
      - zone_reaction_confirmed == TRUE   ← required condition

    Section 1.6 NOTE: "Shift to LTF, wait for CHoCH inside the zone,
    enter at that CHoCH candle close." — confirmation entry default.

    Section 4 Step 4 Zone reaction rule: "price must close back above
    (bullish) or below (bearish) the zone 50% midpoint within 2 candles."
    """
    if choch_direction is None or choch_close is None:
        return False, "STEP4_FAIL: no M5 CHoCH confirmed yet"

    if choch_direction != zone_direction:
        return False, (
            f"STEP4_FAIL: CHoCH direction {choch_direction} "
            f"!= zone direction {zone_direction}"
        )

    if not (zone_bottom <= choch_close <= zone_top):
        return False, (
            f"STEP4_FAIL: CHoCH close {choch_close:.4f} outside "
            f"zone [{zone_bottom:.4f}, {zone_top:.4f}]"
        )

    if not zone_reaction_ok:
        return False, (
            f"STEP4_FAIL: zone_reaction_confirmed=FALSE — "
            f"price has not closed back above/below 50% midpoint within 2 candles. "
            f"Required by Section 3.1 pseudocode."
        )

    return True, (
        f"STEP4_OK: {zone_direction} CHoCH at {choch_close:.4f} "
        f"inside zone [{zone_bottom:.4f}, {zone_top:.4f}] "
        f"with zone reaction confirmed"
    )


def step5_risk_validation(
    direction:         str,
    entry_price:       float,
    m5_choch_swing_sl: float,    # M5 CHoCH swing low (bull) or swing high (bear)
    atr:               float,
    atr_buffer_mult:   float,
    draw_level:        float,
    draw_type:         str,
    account_balance:   float,
    open_trade_count:  int,
    max_concurrent:    int        = 3,
    risk_pct:          float      = 0.010,
    min_rr:            float      = 2.0,
    daily_loss_ok:     bool       = True,
) -> tuple[bool, str, float, float, float, float, float]:
    """
    Step 5: Risk/Reward validation and position sizing.

    From Section 3.1 pseudocode exactly:
      stop_loss     = m5_choch_swing_low - (0.5 * atr)       ← NOT sweep extreme
      take_profit   = next_eqh_level                          ← EQH/EQL specifically
      position_size = (account_balance * risk_pct) / (entry - stop_loss)

    Also checks:
      AND daily_loss_remaining > 0    ← from pseudocode
      AND open_trade_count < 3        ← from pseudocode + Section 3.2

    Returns:
        (passed, reason, entry, stop_loss, take_profit, risk_reward, position_size)
    """
    # Pseudocode: daily_loss_remaining > 0
    if not daily_loss_ok:
        return False, "STEP5_FAIL: daily loss limit reached", 0., 0., 0., 0., 0.

    # Section 3.2: max_concurrent trades
    if open_trade_count >= max_concurrent:
        return False, (
            f"STEP5_FAIL: open_trade_count={open_trade_count} >= "
            f"max_concurrent={max_concurrent}"
        ), 0., 0., 0., 0., 0.

    # Draw on liquidity required for TP
    if draw_level <= 0:
        return False, "STEP5_FAIL: no EQH/EQL draw on liquidity identified", \
               0., 0., 0., 0., 0.

    # SL = m5_choch_swing_low - (0.5 * atr)  — Section 3.1 pseudocode
    atr_buf = atr * atr_buffer_mult
    if direction == "BULLISH":
        stop_loss = m5_choch_swing_sl - atr_buf
    else:
        stop_loss = m5_choch_swing_sl + atr_buf

    stop_dist = abs(entry_price - stop_loss)
    if stop_dist <= 0:
        return False, "STEP5_FAIL: zero stop distance", 0., 0., 0., 0., 0.

    tp_dist = abs(draw_level - entry_price)
    rr      = tp_dist / stop_dist

    # Section 4.2: RR_INSUFFICIENT
    if rr < min_rr:
        return False, (
            f"STEP5_FAIL: RR={rr:.2f} < {min_rr:.1f}. "
            f"Skip — do not lower the standard."
        ), 0., 0., 0., rr, 0.

    # Position size — Section 5.1 formula
    risk_amount   = account_balance * risk_pct
    position_size = risk_amount / stop_dist

    return True, (
        f"STEP5_OK: entry={entry_price:.4f} SL={stop_loss:.4f} "
        f"TP({draw_type})={draw_level:.4f} RR={rr:.2f} "
        f"size={position_size:.4f} risk={risk_pct:.1%}"
    ), entry_price, stop_loss, draw_level, rr, position_size


# ── Full 5-step evaluation ─────────────────────────────────────────────────

def evaluate_base_entry_sequence(
    # Step 1
    m15_bias_int:         int,
    # Step 2
    swing_high_m15:       float,
    swing_low_m15:        float,
    zone_top:             float,
    zone_bottom:          float,
    zone_type:            str,
    # Step 3
    m5_highs:             np.ndarray,
    m5_lows:              np.ndarray,
    m5_closes:            np.ndarray,
    sweep_level:          float,
    atr:                  float,
    candles_since_sweep:  int         = 0,
    sweep_min_wick:       float       = 3.0,
    sweep_recency:        int         = 5,
    liquidity_quality:    str         = "STRONG",
    # Step 4
    choch_direction:      Optional[str]   = None,
    choch_close:          Optional[float] = None,
    zone_reaction_ok:     bool            = False,
    # Step 5
    m5_choch_swing_sl:    float       = 0.0,  # M5 CHoCH swing low (bull) / high (bear)
    draw_level:           float       = 0.0,
    draw_type:            str         = "EQH",
    account_balance:      float       = 10000.0,
    open_trade_count:     int         = 0,
    max_concurrent:       int         = 3,
    risk_pct:             float       = 0.010,
    atr_buffer_mult:      float       = 0.5,
    min_rr:               float       = 2.0,
    daily_loss_ok:        bool        = True,
) -> BaseEntryDecision:
    """
    Run all 5 steps in sequence. Stop at first failure.
    Implements Section 3.1 pseudocode exactly.
    """
    dec = BaseEntryDecision()
    direction = "BULLISH" if m15_bias_int == 1 else "BEARISH"

    # Step 1
    ok, msg = step1_m15_bias(m15_bias_int)
    if not ok:
        dec.failed_step = 1; dec.reason = msg; return dec
    dec.direction = direction

    # Step 2
    ok, msg = step2_poi_in_zone(
        m15_bias_int, swing_high_m15, swing_low_m15,
        zone_top, zone_bottom, zone_type
    )
    if not ok:
        dec.failed_step = 2; dec.reason = msg; return dec
    dec.zone_type     = zone_type
    dec.zone_top      = zone_top
    dec.zone_bottom   = zone_bottom
    dec.zone_midpoint = (zone_top + zone_bottom) / 2.0

    # Step 3
    ok, msg = step3_liquidity_sweep(
        m5_highs, m5_lows, m5_closes,
        sweep_level, m15_bias_int, atr,
        sweep_min_wick, candles_since_sweep, sweep_recency, liquidity_quality
    )
    if not ok:
        dec.failed_step = 3; dec.reason = msg; return dec
    dec.sweep_level      = sweep_level
    dec.liquidity_quality = liquidity_quality

    # Step 4
    ok, msg = step4_choch_inside_zone(
        choch_direction, choch_close,
        zone_top, zone_bottom, direction, zone_reaction_ok
    )
    if not ok:
        dec.failed_step = 4; dec.reason = msg; return dec

    # Step 5
    ok, msg, entry, sl, tp, rr, size = step5_risk_validation(
        direction, choch_close, m5_choch_swing_sl, atr, atr_buffer_mult,
        draw_level, draw_type, account_balance,
        open_trade_count, max_concurrent, risk_pct, min_rr, daily_loss_ok
    )
    if not ok:
        dec.failed_step = 5; dec.reason = msg
        dec.risk_reward = rr; return dec

    dec.entry_price   = entry
    dec.stop_loss     = sl
    dec.take_profit   = tp
    dec.draw_level    = draw_level
    dec.draw_type     = draw_type
    dec.risk_reward   = rr
    dec.position_size = size
    dec.risk_pct      = risk_pct
    dec.all_passed    = True
    dec.reason        = msg

    log.info(
        "base_entry_sequence_passed",
        direction=dec.direction,
        zone_type=dec.zone_type,
        entry=round(dec.entry_price, 4),
        sl=round(dec.stop_loss, 4),
        tp=round(dec.take_profit, 4),
        draw_type=dec.draw_type,
        rr=round(dec.risk_reward, 2),
        risk_pct=f"{dec.risk_pct:.1%}",
        position_size=round(dec.position_size, 4),
        liquidity_quality=dec.liquidity_quality,
    )
    return dec
