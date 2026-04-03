"""
Project path: src/strategy/entry_logic.py

Active Entry Logic (Base Layer v1.0)
====================================
This module keeps the public `evaluate_entry_sequence(...)` call surface but
executes the Base Layer 5-step logic from entry_logic_base.
"""

from __future__ import annotations

from typing import Optional

import numpy as np

from src.strategy.entry_logic_base import (
    BaseEntryDecision,
    evaluate_base_entry_sequence,
)


EntryDecision = BaseEntryDecision

# Base layer uses flat 1.0% risk. Keep key for compatibility with older imports.
RANK_RISK = {k: 0.010 for k in range(1, 9)}


def _bias_to_int(value: Optional[str]) -> int:
    if value is None:
        return 0
    v = str(value).upper()
    if v in ("BULL", "BULLISH", "LONG"):
        return 1
    if v in ("BEAR", "BEARISH", "SHORT"):
        return -1
    return 0


def _norm_dir(value: Optional[str], fallback_bias_int: int) -> Optional[str]:
    if value is None:
        if fallback_bias_int == 1:
            return "BULLISH"
        if fallback_bias_int == -1:
            return "BEARISH"
        return None

    v = str(value).upper()
    if v in ("BULL", "BULLISH", "LONG"):
        return "BULLISH"
    if v in ("BEAR", "BEARISH", "SHORT"):
        return "BEARISH"
    return None


def _pick_zone(
    h1_fvg_context: Optional[dict],
    h1_fvg_zones: list[dict],
    m5_fvg_zones: list[dict],
    current_price: float,
) -> tuple[float, float, str]:
    """Pick a working POI zone for base-step validation."""
    if h1_fvg_context:
        top = float(h1_fvg_context.get("top", 0.0))
        bot = float(h1_fvg_context.get("bottom", 0.0))
        if top > bot > 0:
            return top, bot, "FVG"

    for zones in (h1_fvg_zones or [], m5_fvg_zones or []):
        pass

    candidates: list[tuple[float, float]] = []
    for zones in (h1_fvg_zones or [], m5_fvg_zones or []):
        for z in zones:
            top = float(z.get("top", 0.0))
            bot = float(z.get("bottom", 0.0))
            if top > bot > 0:
                candidates.append((top, bot))

    if candidates:
        candidates.sort(key=lambda p: abs(((p[0] + p[1]) * 0.5) - current_price))
        top, bot = candidates[0]
        return top, bot, "FVG"

    return 0.0, 0.0, ""


def _infer_m5_structural_sl(
    direction: str,
    highs: np.ndarray,
    lows: np.ndarray,
    current_idx: int,
    lookback: int = 12,
) -> float:
    if len(highs) == 0 or len(lows) == 0:
        return 0.0

    idx = min(max(current_idx, 0), len(highs) - 1)
    start = max(0, idx - lookback)

    if direction == "BULLISH":
        return float(np.min(lows[start:idx + 1]))
    return float(np.max(highs[start:idx + 1]))


def _pick_draw_level(
    direction: str,
    current_price: float,
    highs: np.ndarray,
    lows: np.ndarray,
    h4_sh: Optional[float],
    h4_sl: Optional[float],
) -> tuple[float, str]:
    """
    Base layer TP is draw-on-liquidity (next EQH/EQL). When EQH/EQL metadata
    is absent in this compatibility call path, use nearest directional extreme.
    """
    if direction == "BULLISH":
        if h4_sh is not None and h4_sh > current_price:
            return float(h4_sh), "EQH"
        cands = [float(x) for x in highs if float(x) > current_price]
        return (float(min(cands)), "EQH") if cands else (0.0, "EQH")

    if h4_sl is not None and h4_sl < current_price:
        return float(h4_sl), "EQL"
    cands = [float(x) for x in lows if float(x) < current_price]
    return (float(max(cands)), "EQL") if cands else (0.0, "EQL")


def evaluate_entry_sequence(
    h4_bias: Optional[str],
    h1_bias: Optional[str],
    htf_bias_15m: Optional[str],
    po3_phase: Optional[str],
    swing_high_15m: float,
    swing_low_15m: float,
    current_price: float,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    epochs_5m: np.ndarray,
    sweep_level: float,
    sweep_direction: str,
    sweep_epoch: int,
    sweep_extreme: float,
    current_epoch: int,
    current_idx: int,
    atr: float,
    accum_high: float,
    accum_low: float,
    choch_direction: Optional[str],
    choch_close: Optional[float],
    choch_epoch: int,
    h1_fvg_zones: list[dict],
    m5_fvg_zones: list[dict],
    h4_sh: Optional[float],
    h4_sl: Optional[float],
    price_inside_fvg: bool,
    new_m5_choch: Optional[dict],
    h1_fvg_context: Optional[dict],
    account_balance: float,
    zone_entry_idx: int = 0,
    sweep_min_wick: float = 3.0,
    sweep_recency: int = 5,
    atr_buffer_mult: float = 0.5,
    min_rr: float = 3.0,
    reaction_candles: int = 2,
) -> EntryDecision:
    """
    Compatibility adapter: maps previous 10-step inputs into the Base Layer
    5-step decision engine.

    Notes:
      - Base layer ignores PO3/OTE/confluence-rank gating.
      - RR floor is enforced at 1:2 as specified by R75_Base_Layer_v1.0.
      - Risk is flat 1.0% per trade.
    """
    # Base layer master bias comes from H1, and M15 must align.
    master_bias_int = _bias_to_int(h1_bias)
    if master_bias_int == 0:
        return EntryDecision(
            all_passed=False,
            failed_step=0,
            reason="STEP0_FAIL: H1 bias NEUTRAL — wait for structure",
        )

    m15_bias_int = _bias_to_int(htf_bias_15m)
    if m15_bias_int == 0:
        return EntryDecision(
            all_passed=False,
            failed_step=1,
            reason="STEP1_FAIL: M15 bias NEUTRAL — wait for structure",
        )

    if m15_bias_int != master_bias_int:
        return EntryDecision(
            all_passed=False,
            failed_step=1,
            reason="STEP1_FAIL: M15 bias not aligned with H1 bias",
        )

    zone_top, zone_bottom, zone_type = _pick_zone(
        h1_fvg_context=h1_fvg_context,
        h1_fvg_zones=h1_fvg_zones,
        m5_fvg_zones=m5_fvg_zones,
        current_price=current_price,
    )

    if zone_top <= zone_bottom:
        return EntryDecision(
            all_passed=False,
            failed_step=2,
            reason="STEP2_FAIL: no active POI zone (OB/FVG) supplied",
        )

    live_choch = new_m5_choch or {}
    mapped_choch_dir = _norm_dir(live_choch.get("direction", choch_direction), m15_bias_int)
    mapped_choch_close = live_choch.get("close", choch_close)

    if sweep_epoch > 0 and current_epoch > 0 and current_epoch >= sweep_epoch:
        candles_since_sweep = int((current_epoch - sweep_epoch) // 300)
    else:
        candles_since_sweep = 0

    bias_dir = "BULLISH" if m15_bias_int == 1 else "BEARISH"

    if mapped_choch_close is not None:
        midpoint = (zone_top + zone_bottom) * 0.5
        if bias_dir == "BULLISH":
            zone_reaction_ok = bool(price_inside_fvg or float(mapped_choch_close) > midpoint)
        else:
            zone_reaction_ok = bool(price_inside_fvg or float(mapped_choch_close) < midpoint)
    else:
        zone_reaction_ok = bool(price_inside_fvg)

    m5_structural_sl = _infer_m5_structural_sl(
        direction=bias_dir,
        highs=highs,
        lows=lows,
        current_idx=current_idx,
    )

    draw_level, draw_type = _pick_draw_level(
        direction=bias_dir,
        current_price=float(mapped_choch_close) if mapped_choch_close is not None else current_price,
        highs=highs,
        lows=lows,
        h4_sh=h4_sh,
        h4_sl=h4_sl,
    )

    # Base-layer constants from the document.
    base_risk_pct = 0.010
    base_min_rr = 2.0

    return evaluate_base_entry_sequence(
        m15_bias_int=m15_bias_int,
        swing_high_m15=swing_high_15m,
        swing_low_m15=swing_low_15m,
        zone_top=zone_top,
        zone_bottom=zone_bottom,
        zone_type=zone_type,
        m5_highs=highs,
        m5_lows=lows,
        m5_closes=closes,
        sweep_level=sweep_level,
        atr=atr,
        candles_since_sweep=candles_since_sweep,
        sweep_min_wick=sweep_min_wick,
        sweep_recency=sweep_recency,
        liquidity_quality="STRONG",
        choch_direction=mapped_choch_dir,
        choch_close=float(mapped_choch_close) if mapped_choch_close is not None else None,
        zone_reaction_ok=zone_reaction_ok,
        m5_choch_swing_sl=m5_structural_sl,
        draw_level=draw_level,
        draw_type=draw_type,
        account_balance=account_balance,
        open_trade_count=0,
        max_concurrent=3,
        risk_pct=base_risk_pct,
        atr_buffer_mult=atr_buffer_mult,
        min_rr=base_min_rr,
        daily_loss_ok=True,
    )


# Backward-compatible alias for explicit base-layer callers.
evaluate_base_layer_entry_sequence = evaluate_entry_sequence
