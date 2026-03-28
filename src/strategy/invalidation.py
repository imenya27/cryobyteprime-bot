"""
Project path: src/strategy/invalidation.py

Active Invalidation Rules (Base Layer v1.0)
===========================================
Primary runtime invalidations are sourced from `invalidation_base.py` and match
R75_Base_Layer_v1.0 Section 4.2.

Legacy v4.3 invalidation helpers are retained as compatibility no-ops so older
imports continue to resolve while Base Layer remains the active rule set.
"""

from __future__ import annotations

from typing import Optional

from src.strategy.invalidation_base import (
    check_htf_bias_flip,
    check_zone_invalid,
    check_zone_reaction_failed,
    zone_reaction_confirmed,
    check_sweep_stale,
    check_daily_circuit_breaker,
    check_rr_insufficient,
    check_max_drawdown_pause,
)


# ---------------------------------------------------------------------------
# Base-layer aliases (keep old function names where possible)
# ---------------------------------------------------------------------------

def check_htf_structure_shift(
    new_choch_direction: Optional[str],
    trade_direction: str,
) -> tuple[bool, str]:
    return check_htf_bias_flip(new_choch_direction, trade_direction)


def check_zone_far_boundary(
    current_close: float,
    zone_top: float,
    zone_bottom: float,
    zone_direction: str,
) -> tuple[bool, str]:
    return check_zone_invalid(current_close, zone_top, zone_bottom, zone_direction)


def check_zone_reaction_failure(
    current_close: float,
    zone_top: float,
    zone_bottom: float,
    zone_direction: str,
) -> tuple[bool, str]:
    # Base-layer failure window handling is performed in state machine using
    # candles_in_zone. This compatibility helper keeps the same import name.
    midpoint = (zone_top + zone_bottom) / 2.0
    if zone_direction == "BULLISH":
        if current_close <= midpoint:
            return True, (
                f"ZONE_REACTION_FAILED: close {current_close:.4f} <= midpoint {midpoint:.4f}"
            )
    else:
        if current_close >= midpoint:
            return True, (
                f"ZONE_REACTION_FAILED: close {current_close:.4f} >= midpoint {midpoint:.4f}"
            )
    return False, ""


def check_choch_timeout(
    candles_since_sweep: int,
    timeout_candles: int = 50,
) -> tuple[bool, str]:
    if candles_since_sweep >= timeout_candles:
        return True, (
            f"CHOCH_TIMEOUT: {candles_since_sweep} candles >= {timeout_candles}"
        )
    return False, ""


def check_price_extension(
    current_close: float,
    sweep_level: float,
    sweep_direction: str,
    atr: float,
) -> tuple[bool, str]:
    if atr <= 0:
        return False, ""

    if sweep_direction == "BULLISH":
        if current_close < (sweep_level - atr):
            return True, (
                f"PRICE_EXTENSION: close {current_close:.4f} < sweep-ATR {sweep_level - atr:.4f}"
            )
    else:
        if current_close > (sweep_level + atr):
            return True, (
                f"PRICE_EXTENSION: close {current_close:.4f} > sweep+ATR {sweep_level + atr:.4f}"
            )
    return False, ""


def check_opposite_sweep(
    new_sweep_direction: Optional[str],
    original_direction: str,
) -> tuple[bool, str]:
    if new_sweep_direction is None:
        return False, ""
    if new_sweep_direction != original_direction:
        return True, (
            f"OPPOSITE_SWEEP: new {new_sweep_direction} vs active {original_direction}"
        )
    return False, ""


def check_htf_bias_neutral(
    htf_bias_15m: Optional[str],
    htf_bias_4h: Optional[str],
) -> tuple[bool, str]:
    # Base layer uses M15 as active HTF bias.
    if htf_bias_15m == "NEUTRAL":
        return True, "HTF_BIAS_NEUTRAL: 15m bias NEUTRAL"
    return False, ""


def check_order_expiry(
    order_placed_epoch: int,
    current_epoch: int,
    expiry_minutes: int = 30,
    candle_seconds: int = 300,
) -> tuple[bool, str]:
    elapsed = current_epoch - order_placed_epoch
    expiry = expiry_minutes * 60
    if order_placed_epoch > 0 and elapsed >= expiry:
        return True, f"ORDER_EXPIRY: {elapsed}s >= {expiry}s"
    return False, ""


# ---------------------------------------------------------------------------
# Phase-gated v4.3 invalidations kept as no-op compatibility stubs
# ---------------------------------------------------------------------------

def check_ote_violation(
    current_close: float,
    choch_close: float,
    sweep_extreme: float,
    direction: str,
    ote_max_fib: float = 0.79,
) -> tuple[bool, str]:
    return False, "OTE_VIOLATION_DISABLED_IN_BASE_LAYER"


def check_htf_4h_flip(
    new_choch_4h_direction: Optional[str],
    trade_direction: str,
) -> tuple[bool, str]:
    return False, "HTF_4H_FLIP_DISABLED_IN_BASE_LAYER"


def check_htf_1h_flip(
    new_choch_1h_direction: Optional[str],
    trade_direction: str,
) -> tuple[bool, str]:
    return False, "HTF_1H_FLIP_DISABLED_IN_BASE_LAYER"


def check_po3_session_reset(
    po3_phase: Optional[str],
) -> tuple[bool, str]:
    return False, "PO3_SESSION_RESET_DISABLED_IN_BASE_LAYER"


def check_liquidity_target_consumed(
    current_close: float,
    target_level: float,
    target_direction: str,
) -> tuple[bool, str]:
    return False, "LIQUIDITY_TARGET_CONSUMED_DISABLED_IN_BASE_LAYER"


def check_distribution_stall(
    failed_cycles: int,
    stall_cycles: int = 2,
) -> tuple[bool, str]:
    return False, "DISTRIBUTION_STALL_DISABLED_IN_BASE_LAYER"
