"""
Project path: src/strategy/invalidation_base.py

Base Layer Invalidation Conditions — Section 4.2
==================================================
ALL SIX conditions from the Section 4.2 table are implemented here.

The document NOTE says "Three conditions only at this stage" — this refers
to the three PRIMARY structural conditions (HTF_BIAS_FLIP, ZONE_INVALID,
DAILY_CIRCUIT_BREAKER). However, the TABLE in Section 4.2 lists six, and
all six must be evaluated by the state machine. The other three
(ZONE_REACTION_FAILED, SWEEP_STALE, RR_INSUFFICIENT) are practical entry
validation conditions that are inherent to the 5-step sequence.

Section 4.2 Table — complete:
  1. M15 CHoCH fires in opposite direction      → HTF_BIAS_FLIP
     Applies: AWAITING_SWEEP, AWAITING_ENTRY, IN_TRADE (early exit)
  2. Price closes fully beyond POI far boundary → ZONE_INVALID
     Applies: AWAITING_ENTRY
  3. Zone reaction fails (no 50% close-back)    → ZONE_REACTION_FAILED
     Applies: AWAITING_ENTRY
  4. Sweep older than 5 x 5-min candles         → SWEEP_STALE
     Applies: AWAITING_ENTRY
  5. Daily loss reaches 6%                       → DAILY_CIRCUIT_BREAKER
     Applies: ALL states
  6. RR below 1:2 at moment of placement        → RR_INSUFFICIENT
     Applies: AWAITING_ENTRY

The full 8-condition structural invalidation framework from v4.3
Section 4.4 is added at Phase 6 of the Reintroduction Roadmap.

All functions are pure predicates: (invalidated: bool, reason: str).
"""

from __future__ import annotations
from typing import Optional


# ── Condition 1: HTF Bias Flip ─────────────────────────────────────────────
# Applies: AWAITING_SWEEP, AWAITING_ENTRY, IN_TRADE (early exit signal)

def check_htf_bias_flip(
    new_choch_direction: Optional[str],
    active_bias:         str,
) -> tuple[bool, str]:
    """
    Section 4.2 — HTF_BIAS_FLIP

    A new M15 CHoCH has fired in the OPPOSITE direction to the active
    setup bias. Structural foundation is invalidated.

    For IN_TRADE: this is the early exit SIGNAL, not immediate close.
    Execution of the actual close is handled by the order manager (Phase 7).
    """
    if new_choch_direction is None:
        return False, ""
    if new_choch_direction != active_bias:
        return True, (
            f"HTF_BIAS_FLIP: M15 CHoCH fired {new_choch_direction} against "
            f"active {active_bias} bias. Return to SCANNING."
        )
    return False, ""


# ── Condition 2: Zone Invalid ──────────────────────────────────────────────
# Applies: AWAITING_ENTRY

def check_zone_invalid(
    current_close:  float,
    zone_top:       float,
    zone_bottom:    float,
    zone_direction: str,
) -> tuple[bool, str]:
    """
    Section 4.2 — ZONE_INVALID

    Price closed FULLY beyond the far boundary of the OB or FVG zone.
    Zone has structurally failed — no valid entry. No re-entry.

    Section 1.3: "INVALID: Price closed fully beyond OB far boundary —
    remove immediately. No re-entry."
    Section 1.5: FVG is MITIGATED when price fully closes through boundary
    (full candle body close — not wick).

    For BULLISH zone: far boundary is zone_bottom (below).
    For BEARISH zone: far boundary is zone_top (above).
    """
    if zone_direction == "BULLISH":
        if current_close < zone_bottom:
            return True, (
                f"ZONE_INVALID: close {current_close:.4f} < "
                f"zone bottom {zone_bottom:.4f}. Zone failed — no re-entry."
            )
    else:
        if current_close > zone_top:
            return True, (
                f"ZONE_INVALID: close {current_close:.4f} > "
                f"zone top {zone_top:.4f}. Zone failed — no re-entry."
            )
    return False, ""


# ── Condition 3: Zone Reaction Failed ─────────────────────────────────────
# Applies: AWAITING_ENTRY

def check_zone_reaction_failed(
    current_close:   float,
    zone_top:        float,
    zone_bottom:     float,
    zone_direction:  str,
    candles_in_zone: int,
    max_candles:     int = 2,
) -> tuple[bool, str]:
    """
    Section 4.2 — ZONE_REACTION_FAILED

    Section 4 (Step 4) Zone reaction rule:
    "When price enters the M15 OB or FVG, it must close back above (bullish)
    or below (bearish) the zone 50% midpoint within 2 candles."

    Section 3.1 pseudocode: zone_reaction_confirmed == TRUE is a required
    condition before transitioning to IN_TRADE.

    This condition fires when the 2-candle window expires without the
    required close-back above/below the 50% midpoint.

    Different from ZONE_INVALID: that fires when price closes THROUGH the
    far boundary. This fires when time runs out without the reaction.
    """
    if candles_in_zone < max_candles:
        return False, ""

    midpoint = (zone_top + zone_bottom) / 2.0

    if zone_direction == "BULLISH":
        if current_close <= midpoint:
            return True, (
                f"ZONE_REACTION_FAILED: {candles_in_zone} candles in zone, "
                f"close {current_close:.4f} did not close above midpoint "
                f"{midpoint:.4f}. Return to SCANNING."
            )
    else:
        if current_close >= midpoint:
            return True, (
                f"ZONE_REACTION_FAILED: {candles_in_zone} candles in zone, "
                f"close {current_close:.4f} did not close below midpoint "
                f"{midpoint:.4f}. Return to SCANNING."
            )
    return False, ""


def zone_reaction_confirmed(
    current_close:  float,
    zone_top:       float,
    zone_bottom:    float,
    zone_direction: str,
) -> bool:
    """
    Positive check: has price closed back above/below the 50% midpoint?
    Used as the affirmative gate in the AWAITING_ENTRY → IN_TRADE transition.
    Required condition from Section 3.1 pseudocode.
    """
    midpoint = (zone_top + zone_bottom) / 2.0
    if zone_direction == "BULLISH":
        return current_close > midpoint
    else:
        return current_close < midpoint


# ── Condition 4: Sweep Stale ───────────────────────────────────────────────
# Applies: AWAITING_ENTRY

def check_sweep_stale(
    candles_since_sweep: int,
    sweep_recency:       int = 5,
) -> tuple[bool, str]:
    """
    Section 4.2 — SWEEP_STALE

    Section 3, Step 3: "Sweep recency — sweep occurred within the last
    5 x 5-min candles (~25 minutes). If stale: return to SCANNING."

    A stale sweep means the institutional momentum has dissipated.
    The entry thesis is no longer fresh.
    """
    if candles_since_sweep > sweep_recency:
        return True, (
            f"SWEEP_STALE: {candles_since_sweep} candles since sweep "
            f"> {sweep_recency} candle limit (~{sweep_recency * 5} min). "
            f"Return to SCANNING."
        )
    return False, ""


# ── Condition 5: Daily Circuit Breaker ────────────────────────────────────
# Applies: ALL states

def check_daily_circuit_breaker(
    daily_loss_fraction: float,
    daily_loss_limit:    float = 0.06,
) -> tuple[bool, str]:
    """
    Section 4.2 — DAILY_CIRCUIT_BREAKER
    Section 5.3 — Daily Loss Circuit Breaker

    "If net losses on the current calendar day reach 6% of the opening
    balance for that day, the bot sets state to HALTED_DAILY. All pending
    limit orders are cancelled. Existing open trades continue managed by
    their SL and TP. Auto-lifts at the start of the next calendar day."
    """
    if daily_loss_fraction >= daily_loss_limit:
        return True, (
            f"DAILY_CIRCUIT_BREAKER: daily loss {daily_loss_fraction:.1%} "
            f">= {daily_loss_limit:.1%}. HALTED_DAILY — "
            f"no new entries until next calendar day."
        )
    return False, ""


# ── Condition 6: RR Insufficient ──────────────────────────────────────────
# Applies: AWAITING_ENTRY

def check_rr_insufficient(
    risk_reward: float,
    min_rr:      float = 2.0,
) -> tuple[bool, str]:
    """
    Section 4.2 — RR_INSUFFICIENT
    Section 5.2 — Minimum RR: 1:2

    "If RR is below 1:2 — skip the trade entirely. Do not lower the standard."
    Section 3.1 pseudocode: risk_reward >= 2.0

    Never adjust SL or TP to manufacture a passing RR. If the structural
    levels do not produce a 1:2, skip the setup and wait for the next one.
    """
    if risk_reward < min_rr:
        return True, (
            f"RR_INSUFFICIENT: RR={risk_reward:.2f} < min_rr={min_rr:.1f}. "
            f"Skip trade — do not lower the standard."
        )
    return False, ""


# ── Max Drawdown Pause ─────────────────────────────────────────────────────
# Not in the Section 4.2 table but required by Section 5.3

def check_max_drawdown_pause(
    current_balance: float,
    hwm:             float,
    max_drawdown:    float = 0.15,
) -> tuple[bool, str]:
    """
    Section 5.3 — Maximum Drawdown Pause.

    "If current balance falls 15% below HWM, bot enters PAUSED_DRAWDOWN.
    Does NOT automatically reset. Requires operator review."

    Separate from HALTED_DAILY — this does not auto-lift.
    """
    if hwm <= 0:
        return False, ""
    drawdown = (hwm - current_balance) / hwm
    if drawdown >= max_drawdown:
        return True, (
            f"MAX_DRAWDOWN: balance {current_balance:.2f} is {drawdown:.1%} "
            f"below HWM {hwm:.2f} (limit {max_drawdown:.0%}). "
            f"PAUSED_DRAWDOWN — requires manual review."
        )
    return False, ""
