"""Model B: post-sweep confirmation entry."""

from __future__ import annotations

import numpy as np

from analysis.imbalance import FVGDetector
from analysis.liquidity import LiquidityMapper, LiquidityPool
from analysis.order_blocks import OrderBlockDetector
from analysis.sweep_detector import SweepEvent
from analysis.volume_delta import compute_volume_delta
from analysis.vwap import compute_vwap
from config import (
    CHOCH_WINDOW_MAX,
    CHOCH_WINDOW_MIN,
    ENABLE_NUMBA_ACCELERATION,
    MODEL_B_MAX_RISK,
    SYMBOL,
    VOLUME_DELTA_FILTER_ENABLED,
    VOLUME_DELTA_LOOKBACK,
    VOLUME_DELTA_MIN_RATIO,
    VWAP_FILTER_ENABLED,
    VWAP_LOOKBACK,
)
from entry.signal import TradeSignal
from risk.position_sizer import calculate_lot_size
from risk.stop_loss import compute_sl_model_b
from risk.take_profit import compute_tp_levels

try:
    from numba import njit

    _NUMBA_READY = ENABLE_NUMBA_ACCELERATION
except Exception:  # pragma: no cover - numba is optional at runtime.
    njit = None
    _NUMBA_READY = False


if _NUMBA_READY:

    @njit(cache=True)
    def _find_first_ge(values: np.ndarray, target: int) -> int:
        for i in range(values.shape[0]):
            if values[i] >= target:
                return i
        return -1

    @njit(cache=True)
    def _detect_choch_index_numba(
        timestamps: np.ndarray,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        sweep_timestamp: int,
        is_buy: bool,
        min_window: int,
        max_window: int,
    ) -> int:
        sweep_index = _find_first_ge(timestamps, sweep_timestamp)
        if sweep_index < 0:
            return -1

        start = sweep_index + min_window
        end = sweep_index + max_window
        last = closes.shape[0] - 1
        if start > last:
            return -1
        if end > last:
            end = last

        pre_start = sweep_index - 10
        if pre_start < 0:
            pre_start = 0
        ref_high = highs[sweep_index]
        ref_low = lows[sweep_index]
        for i in range(pre_start, sweep_index + 1):
            if highs[i] > ref_high:
                ref_high = highs[i]
            if lows[i] < ref_low:
                ref_low = lows[i]

        for i in range(start, end + 1):
            recent_start = i - 5
            if recent_start < 0:
                recent_start = 0
            if recent_start >= i:
                continue

            max_high = highs[recent_start]
            min_low = lows[recent_start]
            for j in range(recent_start + 1, i):
                if highs[j] > max_high:
                    max_high = highs[j]
                if lows[j] < min_low:
                    min_low = lows[j]

            close_price = closes[i]
            if is_buy:
                if close_price > max_high or close_price > ref_high:
                    return i
            else:
                if close_price < min_low or close_price < ref_low:
                    return i
        return -1


class ModelBEngine:
    """Generate model-B signals after sweep + CHoCH confirmation."""

    @staticmethod
    def _detect_choch_index(
        ltf_candles,
        sweep_timestamp: int,
        direction: str,
    ) -> int | None:
        if _NUMBA_READY and ltf_candles:
            timestamps = np.asarray([c.timestamp for c in ltf_candles], dtype=np.int64)
            highs = np.asarray([c.high for c in ltf_candles], dtype=np.float64)
            lows = np.asarray([c.low for c in ltf_candles], dtype=np.float64)
            closes = np.asarray([c.close for c in ltf_candles], dtype=np.float64)
            idx = _detect_choch_index_numba(
                timestamps=timestamps,
                highs=highs,
                lows=lows,
                closes=closes,
                sweep_timestamp=int(sweep_timestamp),
                is_buy=(direction == "BUY"),
                min_window=int(CHOCH_WINDOW_MIN),
                max_window=int(CHOCH_WINDOW_MAX),
            )
            if idx >= 0:
                return int(idx)

        sweep_index = next(
            (i for i, candle in enumerate(ltf_candles) if candle.timestamp >= sweep_timestamp),
            None,
        )
        if sweep_index is None:
            return None
        highs = [c.high for c in ltf_candles]
        lows = [c.low for c in ltf_candles]
        closes = [c.close for c in ltf_candles]
        start = sweep_index + CHOCH_WINDOW_MIN
        end = min(len(ltf_candles) - 1, sweep_index + CHOCH_WINDOW_MAX)
        if start >= len(ltf_candles):
            return None
        pre_start = max(0, sweep_index - 10)
        ref_high = max(highs[pre_start : sweep_index + 1])
        ref_low = min(lows[pre_start : sweep_index + 1])
        for i in range(start, end + 1):
            recent_start = max(0, i - 5)
            if recent_start >= i:
                continue
            if direction == "BUY":
                if closes[i] > max(highs[recent_start:i]):
                    return i
                if closes[i] > ref_high:
                    return i
            else:
                if closes[i] < min(lows[recent_start:i]):
                    return i
                if closes[i] < ref_low:
                    return i
        return None

    @staticmethod
    def _target_context(entry: float, direction: str, mtf_candles):
        mapper = LiquidityMapper()
        bsl = mapper.map_bsl_pools(mtf_candles)
        ssl = mapper.map_ssl_pools(mtf_candles)
        timeframe = mtf_candles[-1].timeframe
        if direction == "BUY":
            irl = [pool for pool in bsl if pool.level > entry]
            erl = max(irl, key=lambda p: p.level, default=LiquidityPool(entry * 1.01, "BSL", 1, 0, False, None, timeframe))
            return irl[:5], erl
        irl = [pool for pool in ssl if pool.level < entry]
        erl = min(irl, key=lambda p: p.level, default=LiquidityPool(entry * 0.99, "SSL", 1, 0, False, None, timeframe))
        return irl[:5], erl

    @staticmethod
    def _cap_tp_ladder(direction: str, entry: float, stop_loss: float, tp1: float, tp2: float, tp3: float, tp4: float):
        risk = abs(entry - stop_loss)
        if risk <= 0:
            return tp1, tp2, tp3, tp4
        if direction == "BUY":
            cap1 = entry + 2.5 * risk
            cap2 = entry + 4.0 * risk
            cap3 = entry + 6.0 * risk
            cap4 = entry + 10.0 * risk
            tp1 = min(tp1, cap1)
            tp2 = min(max(tp2, tp1 + 0.1 * risk), cap2)
            tp3 = min(max(tp3, tp2 + 0.1 * risk), cap3)
            tp4 = min(max(tp4, tp3 + 0.1 * risk), cap4)
        else:
            cap1 = entry - 2.5 * risk
            cap2 = entry - 4.0 * risk
            cap3 = entry - 6.0 * risk
            cap4 = entry - 10.0 * risk
            tp1 = max(tp1, cap1)
            tp2 = max(min(tp2, tp1 - 0.1 * risk), cap2)
            tp3 = max(min(tp3, tp2 - 0.1 * risk), cap3)
            tp4 = max(min(tp4, tp3 - 0.1 * risk), cap4)
        return tp1, tp2, tp3, tp4

    @classmethod
    def evaluate_with_reason(
        cls,
        sweep_event: SweepEvent,
        ltf_candles,
        mtf_candles,
        htf_candles,
        account_balance: float,
    ) -> tuple[TradeSignal | None, str]:
        """Return (signal, reason) for easier diagnostics in backtests."""
        if not ltf_candles or not mtf_candles:
            return None, "no_candles"
        if not any(c.timestamp >= sweep_event.timestamp for c in ltf_candles):
            return None, "sweep_out_of_window"

        direction = "BUY" if sweep_event.pool.type.upper() == "SSL" else "SELL"
        choch_idx = cls._detect_choch_index(
            ltf_candles=ltf_candles,
            sweep_timestamp=sweep_event.timestamp,
            direction=direction,
        )
        if choch_idx is None:
            return None, "no_choch"

        ltf_sweep_index = next(
            (i for i, candle in enumerate(ltf_candles) if candle.timestamp >= sweep_event.timestamp),
            0,
        )
        rejection_leg = ltf_candles[ltf_sweep_index : choch_idx + 1]
        if len(rejection_leg) < 3:
            return None, "short_rejection_leg"
        fvgs = FVGDetector.detect_fvgs(rejection_leg)
        nearest_fvg = FVGDetector.get_nearest_fvg(fvgs, rejection_leg[-1].close, direction)
        obs = OrderBlockDetector.detect_obs(rejection_leg)
        chosen_ob = obs[-1] if obs else None

        if nearest_fvg is not None:
            entry_price = nearest_fvg.midpoint
        elif chosen_ob is not None:
            entry_price = chosen_ob.midpoint
        else:
            return None, "no_fvg_or_ob"

        if VWAP_FILTER_ENABLED:
            vwap = compute_vwap(mtf_candles, lookback=VWAP_LOOKBACK)
            if vwap is None:
                return None, "vwap_unavailable"
            if direction == "BUY" and entry_price < vwap:
                return None, "vwap_below_entry"
            if direction == "SELL" and entry_price > vwap:
                return None, "vwap_above_entry"

        if VOLUME_DELTA_FILTER_ENABLED:
            _, ratio = compute_volume_delta(ltf_candles, lookback=VOLUME_DELTA_LOOKBACK)
            if direction == "BUY" and ratio < VOLUME_DELTA_MIN_RATIO:
                return None, "volume_delta_low"
            if direction == "SELL" and ratio > -VOLUME_DELTA_MIN_RATIO:
                return None, "volume_delta_low"

        stop_loss = compute_sl_model_b(sweep_event, direction)
        irl, erl = cls._target_context(entry_price, direction, mtf_candles)
        tp1, tp2, tp3, tp4 = compute_tp_levels(entry_price, direction, irl, erl)

        # Enforce minimum 2R on runner target so signal validation remains consistent.
        risk = abs(entry_price - stop_loss)
        if direction == "BUY":
            tp4 = max(tp4, entry_price + (2.0 * risk))
            tp3 = max(tp3, entry_price + (1.5 * risk))
            tp2 = max(tp2, entry_price + (1.0 * risk))
            tp1 = max(tp1, entry_price + (0.5 * risk))
        else:
            tp4 = min(tp4, entry_price - (2.0 * risk))
            tp3 = min(tp3, entry_price - (1.5 * risk))
            tp2 = min(tp2, entry_price - (1.0 * risk))
            tp1 = min(tp1, entry_price - (0.5 * risk))
        tp1, tp2, tp3, tp4 = cls._cap_tp_ladder(
            direction, entry_price, stop_loss, tp1, tp2, tp3, tp4
        )

        try:
            lot_size = calculate_lot_size(
                account_balance=account_balance,
                risk_pct=MODEL_B_MAX_RISK,
                entry=entry_price,
                stop_loss=stop_loss,
            )
        except ValueError:
            return None, "lot_size_invalid"

        signal = TradeSignal(
            model="B",
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            tp3=tp3,
            tp4=tp4,
            risk_pct=MODEL_B_MAX_RISK,
            lot_size=lot_size,
            confluence_score=3,
            confluence_breakdown={"sweep_confirmed": True, "choch_confirmed": True},
            pool=sweep_event.pool,
            fvg=nearest_fvg,
            ob=chosen_ob,
            symbol=SYMBOL,
        )
        if signal.validate():
            return signal, "ok"
        return None, "signal_validation_failed"

    @classmethod
    def evaluate(
        cls,
        sweep_event: SweepEvent,
        ltf_candles,
        mtf_candles,
        htf_candles,
        account_balance: float,
    ) -> TradeSignal | None:
        """Return model-B signal when sweep confirmation conditions are satisfied."""
        signal, _reason = cls.evaluate_with_reason(
            sweep_event=sweep_event,
            ltf_candles=ltf_candles,
            mtf_candles=mtf_candles,
            htf_candles=htf_candles,
            account_balance=account_balance,
        )
        return signal
