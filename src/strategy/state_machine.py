"""
Project path: src/strategy/state_machine.py

Active State Machine (Base Layer v1.0)
======================================
This file now runs the Base Layer 4-state workflow from R75_Base_Layer_v1.0:
  SCANNING -> AWAITING_SWEEP -> AWAITING_ENTRY -> IN_TRADE

It keeps a compatibility surface for older callers that still invoke
`TradingStateMachine.on_5m_candle(...)`.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Optional

from src.strategy.state_machine_base import (
    BaseStateMachine,
    SCANNING,
    AWAITING_SWEEP,
    AWAITING_ENTRY,
    IN_TRADE,
    HALTED_DAILY,
    PAUSED_DRAWDOWN,
    EMERGENCY_HALT,
)

# Backward-compatible aliases for older imports/tests.
# Base Layer runtime only uses the 4 primary states above.
AWAITING_SETUP = AWAITING_SWEEP
AWAITING_CHOCH = AWAITING_ENTRY
AWAITING_RETRACEMENT = AWAITING_ENTRY
ORDER_PLACED = IN_TRADE
SHUTTING_DOWN = EMERGENCY_HALT


def _normalize_classifier_input(obj) -> SimpleNamespace:
    """
    Accept either a classifier object (with `.state`) or a raw state-like
    object and return a namespace with guaranteed `.state` fields required by
    BaseStateMachine.
    """
    if obj is None:
        state = SimpleNamespace()
    elif hasattr(obj, "state"):
        state = obj.state
    else:
        state = obj

    defaults = {
        "bias": 0,
        "events": [],
        "swing_highs": [],
        "swing_lows": [],
        "last_sh": None,
        "last_sl": None,
        "current_atr": 0.0,
    }
    for key, value in defaults.items():
        if not hasattr(state, key):
            # Always provide a fresh list instance for mutable defaults.
            setattr(state, key, list(value) if isinstance(value, list) else value)

    return SimpleNamespace(state=state)


class TradingStateMachine(BaseStateMachine):
    """
    Base-layer runtime state machine with legacy method compatibility.

    Constructor signature is kept compatible with previous runtime wiring:
      TradingStateMachine(redis_client, zone_library, emitter, config)
    """

    def __init__(
        self,
        redis_client,
        zone_library,
        emitter,
        config: dict,
    ):
        super().__init__(redis_client=redis_client, config=config, emitter=emitter)
        self._zl = zone_library
        self._emitter = emitter

    async def on_5m_candle(
        self,
        candle: dict,
        clf_state_15m,
        clf_state_5m,
        po3,
        atr_5m: float,
        new_sweep: Optional[dict] = None,
        new_choch_5m: Optional[dict] = None,
        new_choch_15m: Optional[dict] = None,
        new_choch_4h: Optional[dict] = None,
        new_choch_1h: Optional[dict] = None,
        df_1h=None,
    ) -> None:
        """
        Compatibility entry point.

        Base Layer logic uses M15 + M5 only.
        `df_1h` is treated as optional M15 dataframe context when supplied by
        older callers; it is ignored otherwise.

        If a detector pipeline already produced `new_sweep`, we accept it as an
        externally confirmed Step-3 sweep and advance to AWAITING_ENTRY.
        """
        clf15 = _normalize_classifier_input(clf_state_15m)
        clf5 = _normalize_classifier_input(clf_state_5m)

        state = await self.get_state()
        if state == AWAITING_SWEEP and new_sweep is not None:
            level = float(new_sweep.get("level", 0.0))
            if level > 0.0:
                async with self._lock:
                    # Re-check state under lock.
                    if await self.get_state() == AWAITING_SWEEP:
                        if not self._setup.bias:
                            ext_dir = str(new_sweep.get("direction", "")).upper()
                            if ext_dir in ("BULL", "BULLISH"):
                                self._setup.bias = "BULLISH"
                            elif ext_dir in ("BEAR", "BEARISH"):
                                self._setup.bias = "BEARISH"

                        self._setup.sweep_level = level
                        if self._setup.bias == "BEARISH":
                            self._setup.sweep_extreme = float(new_sweep.get("extreme", candle.get("high", level)))
                        else:
                            self._setup.sweep_extreme = float(new_sweep.get("extreme", candle.get("low", level)))
                        self._setup.candles_since_sweep = 0

                        q = str(new_sweep.get("quality", "STRONG")).upper()
                        self._setup.liquidity_quality = "WEAK" if q.startswith("W") else "STRONG"

                        await self._rc.set(
                            "base:sweep",
                            json.dumps(
                                {
                                    "level": self._setup.sweep_level,
                                    "extreme": self._setup.sweep_extreme,
                                    "candles_elapsed": 0,
                                    "quality": self._setup.liquidity_quality,
                                }
                            ),
                        )
                        await self._transition(
                            AWAITING_SWEEP,
                            AWAITING_ENTRY,
                            (
                                f"external_sweep_confirmed level={self._setup.sweep_level:.4f} "
                                f"quality={self._setup.liquidity_quality}"
                            ),
                        )

        await self.on_candle_close(
            label="5m",
            candle=candle,
            clf_m15=clf15,
            clf_m5=clf5,
            atr_m5=atr_5m,
            df_m15=df_1h,
            df_m5=None,
            new_choch_m15=new_choch_15m,
            new_choch_m5=new_choch_5m,
        )

    async def on_15m_candle(
        self,
        candle: dict,
        clf_state_15m,
        clf_state_5m,
        atr_5m: float,
        df_15m,
        new_choch_15m: Optional[dict] = None,
    ) -> None:
        """Optional explicit M15 close hook for top-down orchestration."""
        await self.on_candle_close(
            label="15m",
            candle=candle,
            clf_m15=_normalize_classifier_input(clf_state_15m),
            clf_m5=_normalize_classifier_input(clf_state_5m),
            atr_m5=atr_5m,
            df_m15=df_15m,
            df_m5=None,
            new_choch_m15=new_choch_15m,
            new_choch_m5=None,
        )
