"""
Project path: src/strategy/state_machine_base.py

Base Layer 4-State Machine â€” Section 4
=======================================
Implements Section 4 exactly. Four states, six invalidation conditions,
zone reaction confirmation, breakeven at 1R, batch zone touch on every tick.

Section 4 States:
  SCANNING       â€” evaluating M15 bias, identifying OBs/FVGs, mapping EQH/EQL
  AWAITING_SWEEP â€” POI found, monitoring EQH/EQL/TLL sweep on M5 before POI
  AWAITING_ENTRY â€” sweep confirmed, waiting for M5 CHoCH inside zone
  IN_TRADE       â€” monitoring SL/TP, breakeven at 1R, early exit on CHoCH

Section 4.1 Transitions:
  SCANNING       â†’ AWAITING_SWEEP : M15 bias + fresh POI in P/D zone + draw identified
  AWAITING_SWEEP â†’ AWAITING_ENTRY : liquidity swept (EQH/EQL) within 5 candles
  AWAITING_ENTRY â†’ IN_TRADE       : M5 CHoCH inside zone + zone_reaction + RR>=2.0
  IN_TRADE       â†’ SCANNING       : TP hit OR SL hit

Section 4.2 Invalidations (all six from table):
  1. HTF_BIAS_FLIP        â€” M15 CHoCH opposite direction
  2. ZONE_INVALID         â€” price closes beyond far boundary
  3. ZONE_REACTION_FAILED â€” no 50% midpoint close-back within 2 candles
  4. SWEEP_STALE          â€” sweep older than 5 candles
  5. DAILY_CIRCUIT_BREAKER â€” 6% daily loss
  6. RR_INSUFFICIENT      â€” RR < 1:2

Section 3.2 Open Trade Management:
  Breakeven: move SL to entry when profit reaches 1R. No exceptions.
  No early exits unless M5 CHoCH fires against trade direction.
  Max 3 concurrent trades.

Section 7.1 Numba â€” batch_scan_zone_touches:
  Called on every tick to detect when price enters the active M15 zone.
  Used in AWAITING_ENTRY to trigger zone reaction monitoring.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Optional, TYPE_CHECKING

import numpy as np
try:
    import structlog
except ModuleNotFoundError:
    structlog = None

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
from src.detection.liquidity import (
    check_liquidity_sweep, scan_equal_levels,
)
from src.detection.zones import (
    batch_scan_zone_touches, calculate_premium_discount,
)
from src.strategy.entry_logic_base import (
    find_m15_poi, find_draw_on_liquidity,
    find_liquidity_pools_before_poi,
)
from detectors.ent01_choch_idm import evaluate_ent01
from detectors.ent02_flip import evaluate_ent02
from detectors.ent03_04_05 import (
    evaluate_ent03,
    evaluate_ent04,
    evaluate_ent05,
    ob_has_left_liquidity,
)
from detectors.det11_12_13_liquidity import detect_eqh_eql

if structlog is None:
    _fallback_logger = logging.getLogger("state_machine_base")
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

if TYPE_CHECKING:
    from src.persistence.emit_event import EventEmitter

# â”€â”€ State constants â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

SCANNING        = "SCANNING"
AWAITING_SWEEP  = "AWAITING_SWEEP"
AWAITING_ENTRY  = "AWAITING_ENTRY"
IN_TRADE        = "IN_TRADE"
HALTED_DAILY    = "HALTED_DAILY"
PAUSED_DRAWDOWN = "PAUSED_DRAWDOWN"
EMERGENCY_HALT  = "EMERGENCY_HALT"


@dataclass
class ActiveSetup:
    """All context for the current setup. Reset to default on return to SCANNING."""
    # Bias and zone
    bias:              str   = ""
    zone_type:         str   = ""
    zone_top:          float = 0.0
    zone_bottom:       float = 0.0
    zone_midpoint:     float = 0.0

    # Liquidity
    sweep_level:       float = 0.0
    sweep_extreme:     float = 0.0
    liquidity_quality: str   = "STRONG"
    candles_since_sweep: int = 0

    # Draw on liquidity â€” EQH/EQL
    draw_level:        float = 0.0
    draw_type:         str   = ""     # 'EQH' or 'EQL'

    # Zone reaction tracking
    price_in_zone:     bool  = False
    candles_in_zone:   int   = 0
    zone_reaction_ok:  bool  = False

    # M5 CHoCH context at entry
    choch_close:       float = 0.0
    m5_choch_swing_sl: float = 0.0   # M5 CHoCH swing low (bull) / high (bear)
    entry_type:        str   = ""
    entry_reason:      str   = ""

    # Open trade
    entry_price:       float = 0.0
    stop_loss:         float = 0.0
    take_profit:       float = 0.0
    position_size:     float = 0.0
    risk_reward:       float = 0.0
    breakeven_moved:   bool  = False  # True once SL moved to entry at 1R


class BaseStateMachine:
    """
    4-state asyncio state machine for Base Layer v1.0.
    All persistent state in Redis. In-memory for current-session context.
    asyncio.Lock prevents concurrent writes from M15 and M5 close events.
    """

    def __init__(self, redis_client, config: dict, emitter: "EventEmitter | None" = None):
        self._rc     = redis_client
        self._config = config
        self._lock   = asyncio.Lock()
        self._log    = log.bind(component="base_sm")
        self._setup  = ActiveSetup()
        self._emitter = emitter

        r = config.get("risk", {})
        s = config.get("strategy", {})
        self._daily_limit    = r.get("daily_loss_limit", 0.06)
        self._max_dd         = r.get("max_drawdown", 0.15)
        self._min_rr         = r.get("min_rr", 2.0)
        self._risk_pct       = r.get("risk_per_trade", 0.010)
        self._max_concurrent = r.get("max_concurrent", 3)
        self._breakeven_r    = r.get("breakeven_r", 1.0)
        self._sweep_min_wick = s.get("sweep_min_wick", 3.0)
        self._sweep_recency  = s.get("sweep_recency_candles", 5)
        self._atr_buf        = s.get("atr_buffer_mult", 0.5)
        self._zone_react     = s.get("zone_reaction_candles", 2)
        self._eq_threshold   = s.get("equal_hl_threshold", 0.001)

    @staticmethod
    def _bias_to_int(value: Optional[str]) -> int:
        if value is None:
            return 0
        v = str(value).upper()
        if v in ("BULL", "BULLISH", "LONG"):
            return 1
        if v in ("BEAR", "BEARISH", "SHORT"):
            return -1
        return 0

    async def _get_h1_bias(self) -> Optional[str]:
        bias = None
        try:
            bias = await self._rc.get("htf:bias_1h")
        except Exception:
            bias = None
        if bias:
            return str(bias)
        try:
            bias = await self._rc.get("agent:bias_h1")
        except Exception:
            bias = None
        return str(bias) if bias else None

    async def _enforce_h1_master_bias(self, current_state: str) -> bool:
        h1_bias = await self._get_h1_bias()
        h1_bias_int = self._bias_to_int(h1_bias)
        if h1_bias_int == 0:
            if current_state != SCANNING:
                await self._reset_to_scanning(current_state, "H1_BIAS_NEUTRAL")
            return False
        if self._setup.bias:
            setup_int = self._bias_to_int(self._setup.bias)
            if setup_int != 0 and setup_int != h1_bias_int:
                await self._reset_to_scanning(current_state, "H1_BIAS_MISMATCH")
                return False
        return True

    # â”€â”€ State persistence â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def load_state(self) -> str:
        v = await self._rc.get("state:machine")
        if v is None:
            v = SCANNING
            await self._rc.set("state:machine", v)
        self._log.info("base_sm_loaded", state=v)
        return v

    async def get_state(self) -> str:
        v = await self._rc.get("state:machine")
        return v if v else SCANNING

    async def _set_state(self, s: str) -> None:
        await self._rc.set("state:machine", s)

    async def _emit_state_transition(self, from_s: str, to_s: str, reason: str) -> None:
        if self._emitter is None:
            return
        try:
            await self._emitter.emit_state_transition(from_s, to_s, reason)
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="state_transition",
                error=str(exc),
            )

    async def _emit_sweep_confirmed(self, level: float, direction: str, epoch: int) -> None:
        if self._emitter is None:
            return
        try:
            await self._emitter.emit_sweep(
                level=level,
                direction=direction,
                epoch=epoch,
                accum_high=float(self._setup.zone_top or 0.0),
                accum_low=float(self._setup.zone_bottom or 0.0),
            )
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="sweep_confirmed",
                error=str(exc),
            )

    async def _emit_choch_confirmed(self, close: float, direction: str, epoch: int) -> None:
        if self._emitter is None:
            return
        try:
            await self._emitter.emit_choch(
                close=close,
                direction=direction,
                epoch=epoch,
                sweep_extreme=float(self._setup.sweep_extreme or 0.0),
            )
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="choch_confirmed",
                error=str(exc),
            )

    async def _emit_circuit_breaker(self, trigger: str, value: float) -> None:
        if self._emitter is None:
            return
        try:
            await self._emitter.emit_circuit_breaker(trigger=trigger, value=value)
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="circuit_breaker",
                error=str(exc),
            )

    async def _emit_invalidation(self, state: str, reason: str, epoch: int) -> None:
        if self._emitter is None:
            return
        try:
            await self._emitter.emit_invalidation(state=state, reason=reason, epoch=epoch)
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="invalidation",
                error=str(exc),
            )

    async def _emit_trade_closed(self, reason: str, epoch: int) -> None:
        if self._emitter is None:
            return
        payload = {
            "reason": reason,
            "epoch": epoch,
            "direction": self._setup.bias,
            "entry": self._setup.entry_price,
            "stop_loss": self._setup.stop_loss,
            "take_profit": self._setup.take_profit,
            "rr": self._setup.risk_reward,
            "entry_type": self._setup.entry_type,
        }
        try:
            await self._emitter.emit("trade_closed", payload)
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "event_emit_failed",
                event_type="trade_closed",
                error=str(exc),
            )

    # â”€â”€ Tick handler â€” batch_scan_zone_touches â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def on_tick(self, price: float) -> None:
        """
        Section 7.1: batch_scan_zone_touches is listed as Base Layer active.
        Called on every incoming tick. Monitors when price enters the active
        M15 OB or FVG zone so zone reaction tracking can begin.
        """
        state = await self.get_state()
        if state != AWAITING_ENTRY:
            return
        if self._setup.zone_top <= 0:
            return

        zone_tops = np.array([self._setup.zone_top],    dtype=np.float64)
        zone_bots = np.array([self._setup.zone_bottom], dtype=np.float64)
        touches   = batch_scan_zone_touches(np.float64(price), zone_tops, zone_bots)

        if touches[0] and not self._setup.price_in_zone:
            self._setup.price_in_zone   = True
            self._setup.candles_in_zone = 0
            self._log.info("zone_touched_tick",
                           price=price, zone=[self._setup.zone_bottom,
                                              self._setup.zone_top])

    # â”€â”€ Main candle close entry point â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def on_candle_close(
        self,
        label:         str,
        candle:        dict,
        clf_m15,
        clf_m5,
        atr_m5:        float,
        df_m15,
        df_m5=None,
        new_choch_m15: Optional[dict] = None,
        new_choch_m5:  Optional[dict] = None,
    ) -> None:
        """
        Process a confirmed candle close. Called from main_base.py.
        M15 fires first. M5 fires second (after M15 analysis completes).
        """
        async with self._lock:
            state = await self.get_state()

            # Kill switch
            kill = await self._rc.get("control:kill_switch")
            if kill == "1":
                await self._transition(state, EMERGENCY_HALT, "kill_switch")
                return

            if state in (EMERGENCY_HALT, PAUSED_DRAWDOWN):
                return

            if not await self._enforce_h1_master_bias(state):
                return

            # Circuit breaker â€” all states
            daily_raw  = await self._rc.get("risk:daily_loss")
            daily_loss = float(daily_raw) if daily_raw else 0.0
            cb, reason = check_daily_circuit_breaker(daily_loss, self._daily_limit)
            if cb and state != HALTED_DAILY:
                await self._emit_circuit_breaker("daily_loss", daily_loss)
                await self._transition(state, HALTED_DAILY, reason)
                return

            if state == HALTED_DAILY:
                return  # auto-lifts externally at daily reset

            # Max drawdown
            hwm_raw = await self._rc.get("risk:hwm")
            bal_raw = await self._rc.get("account:balance")
            hwm     = float(hwm_raw) if hwm_raw else 0.0
            balance = float(bal_raw) if bal_raw else 10000.0
            mdd, reason = check_max_drawdown_pause(balance, hwm, self._max_dd)
            if mdd and state != PAUSED_DRAWDOWN:
                await self._emit_circuit_breaker("max_drawdown", balance)
                await self._transition(state, PAUSED_DRAWDOWN, reason)
                return

            # Route by state
            if state == SCANNING:
                await self._eval_scanning(label, candle, clf_m15, df_m15)

            elif state == AWAITING_SWEEP:
                await self._eval_awaiting_sweep(
                    label, candle, clf_m15, clf_m5, atr_m5,
                    df_m15, new_choch_m15
                )

            elif state == AWAITING_ENTRY:
                await self._eval_awaiting_entry(
                    label, candle, clf_m15, clf_m5, atr_m5,
                    df_m15, df_m5, new_choch_m15, new_choch_m5,
                    daily_loss, balance
                )

            elif state == IN_TRADE:
                await self._eval_in_trade(
                    label, candle, atr_m5, new_choch_m15, new_choch_m5
                )

    # â”€â”€ SCANNING â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _eval_scanning(self, label, candle, clf_m15, df_m15) -> None:
        """
        SCANNING â†’ AWAITING_SWEEP

        Section 4.1: "M15 bias is BULLISH or BEARISH AND fresh OB/FVG
        identified in correct premium/discount zone AND draw on liquidity identified."

        Section 4 description: "Evaluating M15 bias on every candle close.
        Identifying fresh OBs and FVGs in the correct zone. Mapping draw on liquidity."
        """
        # Prefer explicit 15m closes, but allow 5m-driven re-evaluation in
        # compatibility mode when callers only route 5m candles.
        if label not in ("15m", "5m"):
            return

        bias = clf_m15.state.bias
        if bias == 0:
            return

        h1_bias = await self._get_h1_bias()
        h1_bias_int = self._bias_to_int(h1_bias)
        if h1_bias_int == 0:
            return
        if h1_bias_int != bias:
            return

        # Need at least last_sh and last_sl for swing range
        if not clf_m15.state.last_sh or not clf_m15.state.last_sl:
            return

        sh_price = clf_m15.state.last_sh.price
        sl_price = clf_m15.state.last_sl.price

        # Find best POI. If full 15m dataframe is unavailable, still allow OB
        # selection from structure events (FVG fallback disabled in this mode).
        if df_m15 is None or len(df_m15) < 3:
            H = np.array([], np.float64)
            L = np.array([], np.float64)
            O = np.array([], np.float64)
            C = np.array([], np.float64)
            E = np.array([], np.int64)
        else:
            H = df_m15["high"].to_numpy(np.float64)
            L = df_m15["low"].to_numpy(np.float64)
            O = df_m15["open"].to_numpy(np.float64)
            C = df_m15["close"].to_numpy(np.float64)
            E = df_m15["epoch"].to_numpy(np.int64)

        poi = find_m15_poi(clf_m15.state, H, L, O, C, E, bias)
        if poi is None:
            return

        # POI must be in correct P/D zone
        zone_mid = poi["midpoint"]
        pd_zone  = calculate_premium_discount(
            np.float64(sh_price), np.float64(sl_price), np.float64(zone_mid)
        )
        if bias == 1 and pd_zone != np.int8(-1):
            return  # OB not in discount
        if bias == -1 and pd_zone != np.int8(1):
            return  # OB not in premium

        # Find draw on liquidity â€” EQH/EQL
        sh_prices = np.array([s.price for s in clf_m15.state.swing_highs], np.float64)
        sh_idx    = np.array([s.index for s in clf_m15.state.swing_highs], np.int64)
        sl_prices = np.array([s.price for s in clf_m15.state.swing_lows],  np.float64)
        sl_idx    = np.array([s.index for s in clf_m15.state.swing_lows],  np.int64)

        atr_m15   = clf_m15.state.current_atr
        cur_price = float(candle["close"])

        if len(sh_prices) == 0 or len(sl_prices) == 0:
            return

        draw_level, draw_type = find_draw_on_liquidity(
            sh_prices, sh_idx, sl_prices, sl_idx,
            bias, cur_price, atr_m15, self._eq_threshold
        )
        if draw_level <= 0:
            return

        bias_str = "BULLISH" if bias == 1 else "BEARISH"
        self._setup = ActiveSetup(
            bias          = bias_str,
            zone_type     = poi["type"],
            zone_top      = poi["top"],
            zone_bottom   = poi["bottom"],
            zone_midpoint = poi["midpoint"],
            draw_level    = draw_level,
            draw_type     = draw_type,
        )

        # Persist zone + draw to Redis (Section 7.2)
        await self._rc.set("htf:bias_m15", bias_str)
        await self._rc.set("zone:active_ob" if "OB" in poi["type"]
                           else "zone:active_fvg",
                           json.dumps({
                               "top":      poi["top"],
                               "bottom":   poi["bottom"],
                               "midpoint": poi["midpoint"],
                               "status":   "FRESH",
                               "direction": bias_str,
                           }))
        await self._rc.set("zone:draw_on_liq", json.dumps({
            "level":     draw_level,
            "direction": bias_str,
            "type":      draw_type,
        }))

        await self._transition(SCANNING, AWAITING_SWEEP, (
            f"poi={poi['type']} [{poi['bottom']:.4f},{poi['top']:.4f}] "
            f"bias={bias_str} draw={draw_type}@{draw_level:.4f}"
        ))

    # â”€â”€ AWAITING_SWEEP â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _eval_awaiting_sweep(
        self, label, candle, clf_m15, clf_m5, atr_m5,
        df_m15, new_choch_m15
    ) -> None:
        """
        AWAITING_SWEEP â†’ AWAITING_ENTRY: EQH/EQL/TLL swept on M5.
        AWAITING_SWEEP â†’ SCANNING: M15 CHoCH bias flip.

        Section 4 description: "Monitoring for EQH/EQL/TLL sweep on M5
        BEFORE the identified M15 POI. Checking M15 bias on every candle."
        """
        # Invalidation 1: M15 bias flip (every candle)
        if new_choch_m15 is not None:
            inv, reason = check_htf_bias_flip(
                new_choch_m15.get("direction"), self._setup.bias
            )
            if inv:
                await self._reset_to_scanning(AWAITING_SWEEP, reason)
                return

        # Only evaluate sweep on M5 closes
        if label != "5m":
            return

        # Re-check M15 bias still intact
        if clf_m15.state.bias == 0:
            await self._reset_to_scanning(AWAITING_SWEEP,
                                          "M15 bias became NEUTRAL")
            return

        bias_int  = 1 if self._setup.bias == "BULLISH" else -1
        cur_close = float(candle["close"])
        atr       = atr_m5

        # Get swing arrays for EQH/EQL detection
        sh_prices = np.array([s.price for s in clf_m5.state.swing_highs], np.float64) \
                    if clf_m5.state.swing_highs else np.array([], np.float64)
        sh_idx    = np.array([s.index for s in clf_m5.state.swing_highs], np.int64) \
                    if clf_m5.state.swing_highs else np.array([], np.int64)
        sl_prices = np.array([s.price for s in clf_m5.state.swing_lows],  np.float64) \
                    if clf_m5.state.swing_lows else np.array([], np.float64)
        sl_idx    = np.array([s.index for s in clf_m5.state.swing_lows],  np.int64) \
                    if clf_m5.state.swing_lows else np.array([], np.int64)

        # Section 3, Step 3 first check: liquidity formation before POI
        zone_boundary = self._setup.zone_top if bias_int == 1 \
                        else self._setup.zone_bottom
        liq_found, liq_quality, liq_levels = find_liquidity_pools_before_poi(
            sh_prices, sh_idx, sl_prices, sl_idx,
            bias_int, cur_close, zone_boundary, atr, self._eq_threshold
        )

        if not liq_found:
            # No liquidity pool visible â€” lower probability, but NOT a hard fail
            # per Section 3 table: "Proceed but note as WEAK liquidity"
            self._setup.liquidity_quality = "WEAK"
        else:
            self._setup.liquidity_quality = liq_quality

        # Determine sweep level: use the nearest EQH/EQL in the approach path
        # or fall back to the M15 swing high/low
        if liq_levels:
            # Use the most recent liquidity level in the approach path
            if bias_int == 1:
                sweep_level = min(liq_levels)   # nearest EQL above zone
            else:
                sweep_level = max(liq_levels)   # nearest EQH below zone
        else:
            # Fallback: use M15 swing as sweep level
            if bias_int == 1:
                sweep_level = clf_m15.state.last_sl.price \
                              if clf_m15.state.last_sl else 0.0
            else:
                sweep_level = clf_m15.state.last_sh.price \
                              if clf_m15.state.last_sh else 0.0

        if sweep_level <= 0:
            return

        # Check sweep confirmation: window of last 3 candles
        H = np.array([float(candle["high"])],  np.float64)
        L = np.array([float(candle["low"])],   np.float64)
        C = np.array([float(candle["close"])], np.float64)

        sweep_ok = check_liquidity_sweep(
            H, L, C, sweep_level, np.int8(bias_int),
            self._sweep_min_wick, atr, 2
        )
        if not sweep_ok:
            return

        # Sweep confirmed
        sweep_extreme = float(candle["low"]) if bias_int == 1 \
                        else float(candle["high"])

        self._setup.sweep_level          = sweep_level
        self._setup.sweep_extreme        = sweep_extreme
        self._setup.candles_since_sweep  = 0

        await self._rc.set("base:sweep", json.dumps({
            "level":            sweep_level,
            "extreme":          sweep_extreme,
            "candles_elapsed":  0,
            "quality":          self._setup.liquidity_quality,
        }))

        await self._emit_sweep_confirmed(
            level=sweep_level,
            direction=self._setup.bias,
            epoch=int(candle.get("epoch", 0) or 0),
        )

        await self._transition(AWAITING_SWEEP, AWAITING_ENTRY, (
            f"sweep confirmed: level={sweep_level:.4f} "
            f"extreme={sweep_extreme:.4f} "
            f"quality={self._setup.liquidity_quality}"
        ))

    # â”€â”€ AWAITING_ENTRY â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @staticmethod
    def _to_short_dir(direction: Optional[str]) -> Optional[str]:
        if direction is None:
            return None
        d = str(direction).upper()
        if d in ("BULL", "BULLISH", "LONG"):
            return "BULL"
        if d in ("BEAR", "BEARISH", "SHORT"):
            return "BEAR"
        return None

    @staticmethod
    def _to_long_dir(direction: Optional[str]) -> Optional[str]:
        if direction is None:
            return None
        d = str(direction).upper()
        if d in ("BULL", "BULLISH", "LONG"):
            return "BULLISH"
        if d in ("BEAR", "BEARISH", "SHORT"):
            return "BEARISH"
        return None

    def _select_detector_entry(
        self,
        candle: dict,
        clf_m5,
        atr_m5: float,
        df_m5,
        new_choch_m5: Optional[dict],
    ) -> tuple[Optional[dict], dict[str, str]]:
        """
        Evaluate ENT-01..ENT-05 and return first valid setup in priority order.
        """
        reasons: dict[str, str] = {}
        bias_long = self._setup.bias
        bias_short = self._to_short_dir(bias_long)
        if bias_short is None:
            return None, reasons

        cur_close = float(candle["close"])
        atr = float(max(atr_m5, 0.0))

        if bias_long == "BULLISH":
            structural_sl = float(clf_m5.state.last_sl.price) if clf_m5.state.last_sl else 0.0
        else:
            structural_sl = float(clf_m5.state.last_sh.price) if clf_m5.state.last_sh else 0.0
        if structural_sl <= 0:
            structural_sl = self._setup.zone_bottom if bias_long == "BULLISH" else self._setup.zone_top

        ob_top = self._setup.zone_top
        ob_bottom = self._setup.zone_bottom
        if new_choch_m5 is not None:
            ob_h = float(new_choch_m5.get("ob_high", 0.0) or 0.0)
            ob_l = float(new_choch_m5.get("ob_low", 0.0) or 0.0)
            if ob_h > ob_l > 0:
                ob_top = ob_h
                ob_bottom = ob_l

        ob_idx = -1
        opens = highs = lows = closes = None
        if df_m5 is not None and len(df_m5) >= 3:
            opens = df_m5["open"].to_numpy(np.float64)
            highs = df_m5["high"].to_numpy(np.float64)
            lows = df_m5["low"].to_numpy(np.float64)
            closes = df_m5["close"].to_numpy(np.float64)
            ob_idx = len(closes) - 2

        ob_zone = {
            "type": bias_short,
            "high": float(ob_top),
            "low": float(ob_bottom),
            "valid": True,
            "softened": bool(self._setup.price_in_zone),
            "index": ob_idx,
        }

        choch_short = self._to_short_dir(new_choch_m5.get("direction")) if new_choch_m5 else None
        choch_close = float(new_choch_m5.get("close")) if (new_choch_m5 and new_choch_m5.get("close") is not None) else cur_close

        ent01 = evaluate_ent01(
            htf_poi_active=True,
            ltf_idm_swept=self._setup.sweep_level > 0.0,
            ltf_choch_fired=choch_short is not None,
            ltf_choch_direction=choch_short,
            htf_bias=bias_short,
            ob_zone=ob_zone,
            current_price=choch_close,
            ltf_sl_level=structural_sl,
            erl_target=self._setup.draw_level,
        )
        reasons["ENT-01"] = str(ent01.get("reason", ""))
        if bool(ent01.get("valid")):
            direction = self._to_long_dir(ent01.get("direction"))
            if direction == bias_long:
                return {
                    "entry_type": "ENT-01",
                    "entry_label": str(ent01.get("type", "CHOCH_IDM")),
                    "direction": direction,
                    "entry_price": float(ent01.get("entryPrice", choch_close)),
                    "sl_level": float(ent01.get("slLevel", structural_sl)),
                    "tp_target": float(ent01.get("tpTarget", self._setup.draw_level)),
                    "reason": str(ent01.get("reason", "")),
                }, reasons

        zone_mid = (ob_top + ob_bottom) * 0.5
        reaction_pts = abs(cur_close - zone_mid)
        post_idm_ob = None
        if choch_short is not None:
            post_idm_ob = {
                "type": choch_short,
                "high": float(ob_top),
                "low": float(ob_bottom),
                "valid": True,
                "softened": False,
                "index": ob_idx + 1 if ob_idx >= 0 else 0,
            }

        ent02 = evaluate_ent02(
            ob_zone=ob_zone,
            price_reaction_pts=float(reaction_pts),
            price_reversed=(choch_short == bias_short),
            ltf_idm_swept=self._setup.sweep_level > 0.0,
            first_ob_after_idm=post_idm_ob,
            current_price=cur_close,
            ltf_sl_level=structural_sl,
            erl_target=self._setup.draw_level,
            reversal_threshold=max(atr * 0.1, 0.0),
        )
        reasons["ENT-02"] = str(ent02.get("reason", ""))
        if bool(ent02.get("valid")):
            flip_type = str(ent02.get("flipType", "")).upper()
            flip_short = "BEAR" if flip_type == "D2S" else "BULL" if flip_type == "S2D" else None
            direction = self._to_long_dir(flip_short)
            if direction == bias_long:
                return {
                    "entry_type": "ENT-02",
                    "entry_label": f"FLIP_{flip_type or 'UNK'}",
                    "direction": direction,
                    "entry_price": float(ent02.get("entryPrice", cur_close)),
                    "sl_level": float(ent02.get("slLevel", structural_sl)),
                    "tp_target": float(ent02.get("tpTarget", self._setup.draw_level)),
                    "reason": str(ent02.get("reason", "")),
                }, reasons

        ob_left_has_liq = False
        if highs is not None and lows is not None and ob_idx >= 1:
            ob_left_has_liq = ob_has_left_liquidity(ob_zone, highs, lows)
        if not ob_left_has_liq and self._setup.sweep_level > 0:
            ob_left_has_liq = True

        ent03 = evaluate_ent03(
            ltf_choch_fired=choch_short is not None,
            ltf_choch_direction=choch_short,
            ob_left_has_liq=ob_left_has_liq,
            is_reversal_context=(choch_short == bias_short),
            ob_left=ob_zone,
            current_price=choch_close,
            ltf_sl_level=structural_sl,
            erl_target=self._setup.draw_level,
        )
        reasons["ENT-03"] = str(ent03.get("reason", ""))
        if bool(ent03.get("valid")):
            direction = self._to_long_dir(ent03.get("direction"))
            if direction == bias_long:
                return {
                    "entry_type": "ENT-03",
                    "entry_label": str(ent03.get("type", "CHOCH_NO_IDM")),
                    "direction": direction,
                    "entry_price": float(ent03.get("entryPrice", choch_close)),
                    "sl_level": float(ent03.get("slLevel", structural_sl)),
                    "tp_target": float(ent03.get("tpTarget", self._setup.draw_level)),
                    "reason": str(ent03.get("reason", "")),
                }, reasons

        ent04_reason = "FAIL: no M5 context"
        ent04_valid = False
        if opens is not None and highs is not None and lows is not None and closes is not None and len(closes) >= 3:
            sweep_idx = len(closes) - 2
            in_poi = self._setup.zone_bottom <= float(closes[sweep_idx]) <= self._setup.zone_top
            ent04 = evaluate_ent04(
                candle_idx=sweep_idx,
                opens=opens,
                highs=highs,
                lows=lows,
                closes=closes,
                in_poi=in_poi,
                ltf_sl_level=structural_sl,
                erl_target=self._setup.draw_level,
            )
            ent04_reason = str(ent04.get("reason", ""))
            ent04_valid = bool(ent04.get("valid"))
            if ent04_valid:
                direction = self._to_long_dir(ent04.get("direction"))
                if direction == bias_long:
                    return {
                        "entry_type": "ENT-04",
                        "entry_label": str(ent04.get("type", "ONE_CANDLE")),
                        "direction": direction,
                        "entry_price": float(ent04.get("entryAtNextOpen", cur_close)),
                        "sl_level": float(ent04.get("slLevel", structural_sl)),
                        "tp_target": float(ent04.get("tpTarget", self._setup.draw_level)),
                        "reason": ent04_reason,
                    }, reasons
        reasons["ENT-04"] = ent04_reason

        ent05_reason = "FAIL: no M5 context"
        if highs is not None and lows is not None and closes is not None and len(closes) >= 5:
            liq_levels = detect_eqh_eql(highs, lows)
            recent_sweep = None
            cur_idx = len(closes) - 1
            for lvl in liq_levels:
                if not lvl.get("swept"):
                    continue
                swept_at = int(lvl.get("swept_at", -1))
                if swept_at < 0:
                    continue
                if 0 <= cur_idx - swept_at <= self._sweep_recency:
                    recent_sweep = lvl

            liq_level_identified = len(liq_levels) > 0
            liq_level_swept = recent_sweep is not None
            ltf_confirm_ready = (choch_short is not None) or ent04_valid
            near_level = False
            if recent_sweep is not None:
                near_level = abs(float(recent_sweep["level"]) - zone_mid) <= max(atr * 6.0, 1e-6)

            ent05 = evaluate_ent05(
                liq_level_identified=liq_level_identified,
                liq_level_swept=liq_level_swept,
                ltf_confirm_ready=ltf_confirm_ready,
                at_ob_near_sweep=near_level,
                current_price=cur_close,
                ltf_sl_level=structural_sl,
                erl_target=self._setup.draw_level,
                can_add_positions=False,
                major_low_broken=False,
            )
            ent05_reason = str(ent05.get("reason", ""))
            if bool(ent05.get("valid")):
                return {
                    "entry_type": "ENT-05",
                    "entry_label": str(ent05.get("type", "LQD_SWEEP")),
                    "direction": bias_long,
                    "entry_price": float(ent05.get("entryPrice", cur_close)),
                    "sl_level": float(ent05.get("slLevel", structural_sl)),
                    "tp_target": float(ent05.get("tpTarget", self._setup.draw_level)),
                    "reason": ent05_reason,
                }, reasons
        reasons["ENT-05"] = ent05_reason

        return None, reasons

    async def _eval_awaiting_entry(
        self, label, candle, clf_m15, clf_m5, atr_m5,
        df_m15, df_m5, new_choch_m15, new_choch_m5,
        daily_loss: float, balance: float
    ) -> None:
        """
        AWAITING_ENTRY -> IN_TRADE: one of ENT-01..ENT-05 passes, then risk checks.
        """
        cur_close = float(candle["close"])

        if new_choch_m15 is not None:
            inv, reason = check_htf_bias_flip(
                new_choch_m15.get("direction"), self._setup.bias
            )
            if inv:
                await self._reset_to_scanning(AWAITING_ENTRY, reason)
                return

        inv, reason = check_zone_invalid(
            cur_close, self._setup.zone_top,
            self._setup.zone_bottom, self._setup.bias
        )
        if inv:
            await self._reset_to_scanning(AWAITING_ENTRY, reason)
            return

        if label == "5m":
            self._setup.candles_since_sweep += 1

        inv, reason = check_sweep_stale(
            self._setup.candles_since_sweep, self._sweep_recency
        )
        if inv:
            await self._reset_to_scanning(AWAITING_ENTRY, reason)
            return

        if label == "5m":
            in_zone = (self._setup.zone_bottom <= cur_close <= self._setup.zone_top)
            if in_zone:
                if not self._setup.price_in_zone:
                    self._setup.price_in_zone = True
                    self._setup.candles_in_zone = 0
                self._setup.candles_in_zone += 1

                if zone_reaction_confirmed(
                    cur_close, self._setup.zone_top,
                    self._setup.zone_bottom, self._setup.bias
                ):
                    self._setup.zone_reaction_ok = True

                if not self._setup.zone_reaction_ok:
                    inv, reason = check_zone_reaction_failed(
                        cur_close, self._setup.zone_top, self._setup.zone_bottom,
                        self._setup.bias, self._setup.candles_in_zone,
                        self._zone_react
                    )
                    if inv:
                        await self._reset_to_scanning(AWAITING_ENTRY, reason)
                        return

        if label != "5m":
            return

        if not self._setup.zone_reaction_ok:
            return

        selected, reasons = self._select_detector_entry(
            candle=candle,
            clf_m5=clf_m5,
            atr_m5=atr_m5,
            df_m5=df_m5,
            new_choch_m5=new_choch_m5,
        )
        if selected is None:
            if new_choch_m5 is not None:
                self._log.info("detector_entry_rejected", **reasons)
            return

        entry_dir = str(selected["direction"])
        if entry_dir != self._setup.bias:
            self._log.info(
                "detector_entry_direction_mismatch",
                setup_bias=self._setup.bias,
                entry_dir=entry_dir,
                entry_type=selected["entry_type"],
            )
            return

        entry_price = float(selected["entry_price"])
        sl_level = float(selected["sl_level"])
        if sl_level <= 0:
            return

        atr_buf = atr_m5 * self._atr_buf
        stop_loss = (sl_level - atr_buf) if entry_dir == "BULLISH" else (sl_level + atr_buf)

        stop_dist = abs(entry_price - stop_loss)
        if stop_dist <= 0:
            return

        draw_level = float(selected.get("tp_target", 0.0) or 0.0)
        if draw_level <= 0:
            draw_level = self._setup.draw_level
        if draw_level <= 0:
            return

        tp_dist = abs(draw_level - entry_price)
        rr = tp_dist / stop_dist if stop_dist > 0 else 0.0

        inv, reason = check_rr_insufficient(rr, self._min_rr)
        if inv:
            await self._reset_to_scanning(AWAITING_ENTRY, reason)
            return

        open_raw = await self._rc.get("risk:open_trades")
        open_count = int(open_raw) if open_raw else 0
        if open_count >= self._max_concurrent:
            self._log.info("max_concurrent_reached", open=open_count, max=self._max_concurrent)
            return

        risk_amount = balance * self._risk_pct
        position_size = risk_amount / stop_dist

        self._setup.choch_close = entry_price
        self._setup.m5_choch_swing_sl = sl_level
        self._setup.entry_price = entry_price
        self._setup.stop_loss = stop_loss
        self._setup.take_profit = draw_level
        self._setup.position_size = position_size
        self._setup.risk_reward = rr
        self._setup.entry_type = str(selected["entry_type"])
        self._setup.entry_reason = str(selected.get("reason", ""))

        trade_data = {
            "entry": entry_price,
            "sl": stop_loss,
            "tp": draw_level,
            "direction": self._setup.bias,
            "zone_type": self._setup.zone_type,
            "position_size": position_size,
            "rr": round(rr, 2),
            "risk_pct": self._risk_pct,
            "draw_type": self._setup.draw_type,
            "liq_quality": self._setup.liquidity_quality,
            "entry_type": self._setup.entry_type,
            "entry_label": str(selected.get("entry_label", "")),
            "entry_reason": self._setup.entry_reason,
        }
        await self._rc.set("base:trade", json.dumps(trade_data))

        self._log.info(
            "base_entry_decision_passed",
            direction=self._setup.bias,
            zone_type=self._setup.zone_type,
            entry_type=self._setup.entry_type,
            entry=round(entry_price, 4),
            sl=round(stop_loss, 4),
            tp=round(draw_level, 4),
            draw_type=self._setup.draw_type,
            rr=round(rr, 2),
            risk_pct=f"{self._risk_pct:.1%}",
            liq_quality=self._setup.liquidity_quality,
            detector_reason=self._setup.entry_reason,
            note="Phase 7 will execute the order - decision logged now",
        )

        await self._emit_choch_confirmed(
            close=float(self._setup.choch_close),
            direction=self._setup.bias,
            epoch=int(candle.get("epoch", 0) or 0),
        )

        await self._transition(AWAITING_ENTRY, IN_TRADE, (
            f"{self._setup.entry_type}: {self._setup.bias} entry={entry_price:.4f} "
            f"SL={stop_loss:.4f} TP({self._setup.draw_type})={draw_level:.4f} "
            f"RR={rr:.2f}"
        ))

    # â”€â”€ IN_TRADE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _eval_in_trade(
        self, label, candle, atr_m5, new_choch_m15, new_choch_m5
    ) -> None:
        """
        IN_TRADE: Section 4 description:
        "Monitoring SL and TP levels. Applying breakeven at 1R.
        Watching for 5-min CHoCH against the trade direction as early exit trigger."

        Section 3.2 management rules:
          Breakeven: move stop to entry when trade reaches 1R profit.
          No early exits unless M5 CHoCH fires against trade direction.
          No TP extension ever.
        """
        if label != "5m":
            return

        cur_close = float(candle["close"])
        direction = self._setup.bias
        entry     = self._setup.entry_price
        sl        = self._setup.stop_loss
        tp        = self._setup.take_profit
        rr_target = abs(entry - sl)  # 1R in price terms

        # Invalidation 1: M15 CHoCH against trade â€” early exit SIGNAL
        # Section 4.2: "IN_TRADE (early exit)" â€” log for Phase 7 execution
        if new_choch_m15 is not None:
            inv, reason = check_htf_bias_flip(
                new_choch_m15.get("direction"), direction
            )
            if inv:
                self._log.warning(
                    "base_early_exit_signal_m15",
                    reason=reason,
                    note="M15 CHoCH against trade â€” Phase 7 will close position",
                )
                await self._reset_to_scanning(IN_TRADE, reason)
                return

        # Section 3.2: M5 CHoCH against trade direction = early exit
        if new_choch_m5 is not None:
            choch_dir = self._to_long_dir(new_choch_m5.get("direction"))
            if choch_dir and choch_dir != direction:
                self._log.info(
                    "base_early_exit_m5_choch",
                    trade_dir=direction, choch_dir=choch_dir,
                    note="M5 CHoCH against trade â€” Phase 7 will close position",
                )
                await self._reset_to_scanning(IN_TRADE,
                                              f"M5_CHOCH_EXIT: {choch_dir}")
                return

        # Breakeven â€” Section 3.2 and Section 5.2
        # "Move stop to entry price when trade reaches 1R profit. No exceptions."
        if not self._setup.breakeven_moved and rr_target > 0:
            if direction == "BULLISH":
                profit = cur_close - entry
                if profit >= rr_target * self._breakeven_r:
                    self._setup.stop_loss       = entry
                    self._setup.breakeven_moved = True
                    self._log.info(
                        "base_breakeven_moved",
                        entry=entry,
                        profit=round(profit, 4),
                        new_sl=entry,
                    )
            else:
                profit = entry - cur_close
                if profit >= rr_target * self._breakeven_r:
                    self._setup.stop_loss       = entry
                    self._setup.breakeven_moved = True
                    self._log.info(
                        "base_breakeven_moved",
                        entry=entry,
                        profit=round(profit, 4),
                        new_sl=entry,
                    )

        # TP / SL monitoring (price-based; actual order close at Phase 7)
        sl_now = self._setup.stop_loss
        if direction == "BULLISH":
            if cur_close >= tp:
                self._log.info("base_tp_reached", close=cur_close, tp=tp)
                await self._reset_to_scanning(IN_TRADE, "TP_HIT")
            elif cur_close <= sl_now:
                self._log.info("base_sl_hit", close=cur_close, sl=sl_now)
                await self._reset_to_scanning(IN_TRADE, "SL_HIT")
        else:
            if cur_close <= tp:
                self._log.info("base_tp_reached", close=cur_close, tp=tp)
                await self._reset_to_scanning(IN_TRADE, "TP_HIT")
            elif cur_close >= sl_now:
                self._log.info("base_sl_hit", close=cur_close, sl=sl_now)
                await self._reset_to_scanning(IN_TRADE, "SL_HIT")

    # â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _transition(self, from_s: str, to_s: str, reason: str) -> None:
        await self._set_state(to_s)
        self._log.info("base_state_transition",
                       from_state=from_s, to_state=to_s, reason=reason)
        await self._emit_state_transition(from_s, to_s, reason)

    async def _reset_to_scanning(self, from_s: str, reason: str) -> None:
        """Clear all setup context and return to SCANNING."""
        epoch = int(time.time())
        if from_s == IN_TRADE:
            await self._emit_trade_closed(reason=reason, epoch=epoch)
        else:
            await self._emit_invalidation(state=from_s, reason=reason, epoch=epoch)
        self._setup = ActiveSetup()
        # Clear Redis context keys
        for key in [
            "zone:active_ob", "zone:active_fvg", "zone:draw_on_liq",
            "base:sweep", "base:trade",
        ]:
            await self._rc.delete(key)
        await self._transition(from_s, SCANNING, reason)
