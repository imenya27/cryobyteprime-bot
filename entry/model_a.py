"""Model A: pre-sweep limit entry at mapped liquidity pools."""

from __future__ import annotations

from analysis.liquidity import LiquidityMapper, LiquidityPool
from entry.signal import TradeSignal
from risk.position_sizer import calculate_lot_size
from risk.stop_loss import compute_sl_model_a
from risk.take_profit import compute_tp_levels
from utils.logger import get_logger
from config import (
    CONFLUENCE_MIN,
    MODEL_A_MAX_RISK,
    SYMBOL,
)


logger = get_logger(__name__)


class ModelAEngine:
    """Generate model A trade signals from high-confluence pools."""

    @staticmethod
    def _target_context(entry: float, direction: str, mtf_candles):
        mapper = LiquidityMapper()
        bsl = mapper.map_bsl_pools(mtf_candles)
        ssl = mapper.map_ssl_pools(mtf_candles)
        if direction == "BUY":
            irl = [pool for pool in bsl if pool.level > entry]
            erl = max(irl, key=lambda p: p.level, default=LiquidityPool(entry * 1.01, "BSL", 1, 0, False, None, mtf_candles[-1].timeframe))
            return irl[:5], erl
        irl = [pool for pool in ssl if pool.level < entry]
        erl = min(irl, key=lambda p: p.level, default=LiquidityPool(entry * 0.99, "SSL", 1, 0, False, None, mtf_candles[-1].timeframe))
        return irl[:5], erl

    @staticmethod
    def _cap_tp_ladder(direction: str, entry: float, stop_loss: float, tp1: float, tp2: float, tp3: float, tp4: float):
        risk = abs(entry - stop_loss)
        if risk <= 0:
            return tp1, tp2, tp3, tp4
        if direction == "BUY":
            cap1 = entry + 3.0 * risk
            cap2 = entry + 5.0 * risk
            cap3 = entry + 8.0 * risk
            cap4 = entry + 12.0 * risk
            tp1 = min(tp1, cap1)
            tp2 = min(max(tp2, tp1 + 0.1 * risk), cap2)
            tp3 = min(max(tp3, tp2 + 0.1 * risk), cap3)
            tp4 = min(max(tp4, tp3 + 0.1 * risk), cap4)
        else:
            cap1 = entry - 3.0 * risk
            cap2 = entry - 5.0 * risk
            cap3 = entry - 8.0 * risk
            cap4 = entry - 12.0 * risk
            tp1 = max(tp1, cap1)
            tp2 = max(min(tp2, tp1 - 0.1 * risk), cap2)
            tp3 = max(min(tp3, tp2 - 0.1 * risk), cap3)
            tp4 = max(min(tp4, tp3 - 0.1 * risk), cap4)
        return tp1, tp2, tp3, tp4

    @classmethod
    def evaluate(
        cls,
        pool: LiquidityPool,
        confluence_result,
        htf_candles,
        mtf_candles,
        account_balance: float,
    ) -> TradeSignal | None:
        """Return a validated model-A signal or ``None`` when rejected."""
        if confluence_result.score < CONFLUENCE_MIN:
            return None
        if not mtf_candles:
            return None

        direction = "BUY" if pool.type.upper() == "SSL" else "SELL"
        entry_price = float(pool.level)

        # Model A keeps signal discovery broad; advanced filters apply in Model B only.
        stop_loss = compute_sl_model_a(pool, direction)
        irl, erl = cls._target_context(entry_price, direction, mtf_candles)
        tp1, tp2, tp3, tp4 = compute_tp_levels(entry_price, direction, irl, erl)
        tp1, tp2, tp3, tp4 = cls._cap_tp_ladder(direction, entry_price, stop_loss, tp1, tp2, tp3, tp4)

        try:
            lot_size = calculate_lot_size(
                account_balance=account_balance,
                risk_pct=MODEL_A_MAX_RISK,
                entry=entry_price,
                stop_loss=stop_loss,
            )
        except ValueError:
            return None

        signal = TradeSignal(
            model="A",
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            tp3=tp3,
            tp4=tp4,
            risk_pct=MODEL_A_MAX_RISK,
            lot_size=lot_size,
            confluence_score=confluence_result.score,
            confluence_breakdown=confluence_result.breakdown,
            pool=pool,
            symbol=SYMBOL,
        )
        if not signal.validate():
            logger.info("model_a_signal_invalid", pool_level=pool.level, direction=direction)
            return None
        return signal
