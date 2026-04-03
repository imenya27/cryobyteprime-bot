"""Trade lifecycle actions for staged TP management."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from config import (
    TRAILING_TP_ATR_MULT,
    TRAILING_TP_ATR_PERIOD,
    TRAILING_TP_ENABLED,
    TRAILING_TP_MAX_MULT,
)
from src.detection.atr import calculate_atr

from config import TP1_CLOSE_PCT, TP2_CLOSE_PCT, TP3_CLOSE_PCT, TP4_CLOSE_PCT
from core.candle import Candle


@dataclass
class TradeAction:
    close_pct: float
    new_sl: float | None
    new_tp: float | None
    action_type: str
    trail_active: bool = False


class TradeManager:
    """Apply TP hits and invalidation checks to active signals."""

    @staticmethod
    def _recent_swing_level(direction: str, ltf_candles: list[Candle]) -> float | None:
        if len(ltf_candles) < 3:
            return None
        window = ltf_candles[-8:]
        if direction.upper() == "BUY":
            return min(c.low for c in window[:-1])
        return max(c.high for c in window[:-1])

    @staticmethod
    def on_tp1_hit(signal) -> TradeAction:
        signal.status = "TP1_HIT"
        return TradeAction(
            close_pct=TP1_CLOSE_PCT,
            new_sl=signal.entry_price,
            new_tp=None,
            action_type="TP1_HIT",
            trail_active=False,
        )

    @staticmethod
    def on_tp2_hit(signal, ltf_candles: list[Candle]) -> TradeAction:
        swing_level = TradeManager._recent_swing_level(signal.direction, ltf_candles)
        signal.status = "TP2_HIT"
        return TradeAction(
            close_pct=TP2_CLOSE_PCT,
            new_sl=swing_level,
            new_tp=None,
            action_type="TP2_HIT",
            trail_active=True,
        )

    @staticmethod
    def on_tp3_hit(signal) -> TradeAction:
        signal.status = "TP3_HIT"
        return TradeAction(
            close_pct=TP3_CLOSE_PCT,
            new_sl=None,
            new_tp=None,
            action_type="TP3_HIT",
            trail_active=True,
        )

    @staticmethod
    def on_tp4_hit(signal) -> TradeAction:
        signal.status = "TP4_HIT"
        return TradeAction(
            close_pct=TP4_CLOSE_PCT,
            new_sl=None,
            new_tp=None,
            action_type="TP4_HIT",
            trail_active=False,
        )

    @staticmethod
    def has_stop_loss_hit(signal, latest_candle: Candle) -> bool:
        """Return True when price touches or breaches stop-loss intrabar."""
        if signal.direction.upper() == "BUY":
            return latest_candle.low <= signal.stop_loss
        return latest_candle.high >= signal.stop_loss

    @staticmethod
    def has_tp4_hit(signal, latest_candle: Candle) -> bool:
        """Return True when price touches the final target intrabar."""
        if signal.direction.upper() == "BUY":
            return latest_candle.high >= signal.tp4
        return latest_candle.low <= signal.tp4

    @staticmethod
    def has_tp1_hit(signal, latest_candle: Candle) -> bool:
        if signal.direction.upper() == "BUY":
            return latest_candle.high >= signal.tp1
        return latest_candle.low <= signal.tp1

    @staticmethod
    def has_tp2_hit(signal, latest_candle: Candle) -> bool:
        if signal.direction.upper() == "BUY":
            return latest_candle.high >= signal.tp2
        return latest_candle.low <= signal.tp2

    @staticmethod
    def has_tp3_hit(signal, latest_candle: Candle) -> bool:
        if signal.direction.upper() == "BUY":
            return latest_candle.high >= signal.tp3
        return latest_candle.low <= signal.tp3

    @staticmethod
    def _atr_value(ltf_candles: list[Candle], period: int) -> float:
        if len(ltf_candles) < period:
            return 0.0
        highs = np.asarray([c.high for c in ltf_candles], dtype=np.float64)
        lows = np.asarray([c.low for c in ltf_candles], dtype=np.float64)
        closes = np.asarray([c.close for c in ltf_candles], dtype=np.float64)
        return float(calculate_atr(highs, lows, closes, int(period)))

    @staticmethod
    def trailing_tp_update(signal, ltf_candles: list[Candle]) -> TradeAction | None:
        if not TRAILING_TP_ENABLED or not ltf_candles:
            return None
        atr = TradeManager._atr_value(ltf_candles, TRAILING_TP_ATR_PERIOD)
        if atr <= 0:
            return None
        latest = ltf_candles[-1].close
        risk = abs(signal.entry_price - signal.stop_loss)
        max_extension = signal.entry_price + (TRAILING_TP_MAX_MULT * risk) if signal.direction.upper() == "BUY" else signal.entry_price - (TRAILING_TP_MAX_MULT * risk)
        if signal.direction.upper() == "BUY":
            proposed = max(signal.tp4, latest + (TRAILING_TP_ATR_MULT * atr))
            proposed = min(proposed, max_extension)
            if proposed <= signal.tp4:
                return None
        else:
            proposed = min(signal.tp4, latest - (TRAILING_TP_ATR_MULT * atr))
            proposed = max(proposed, max_extension)
            if proposed >= signal.tp4:
                return None
        signal.tp4 = float(proposed)
        return TradeAction(
            close_pct=0.0,
            new_sl=None,
            new_tp=float(proposed),
            action_type="TRAIL_TP",
            trail_active=True,
        )

    @staticmethod
    def check_invalidation(signal, latest_candle: Candle) -> bool:
        """Compatibility wrapper: invalidation is stop-loss touch."""
        return TradeManager.has_stop_loss_hit(signal, latest_candle)
