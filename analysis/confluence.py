"""Confluence scoring for liquidity pools."""

from __future__ import annotations

from dataclasses import dataclass

from config import CONFLUENCE_MIN
from core.candle import Candle
from utils.math_utils import fibonacci_levels, price_to_pips

from .imbalance import FVG
from .liquidity import LiquidityPool
from .order_blocks import OrderBlock
from .structure import TrendBias


@dataclass
class ConfluenceResult:
    score: int
    breakdown: dict[str, bool]
    pool: LiquidityPool
    recommendation: str


class ConfluenceScorer:
    """Score liquidity pools using six independent detector checks."""

    @staticmethod
    def htf_draw_confirmed(
        pool: LiquidityPool,
        erl: LiquidityPool | None,
        htf_bias: TrendBias,
        current_price: float | None = None,
    ) -> bool:
        if erl is None:
            return False
        if current_price is None:
            current_price = pool.level
        if htf_bias == TrendBias.BULLISH:
            return current_price <= pool.level <= erl.level
        if htf_bias == TrendBias.BEARISH:
            return erl.level <= pool.level <= current_price
        return False

    @staticmethod
    def imbalance_on_other_side(pool: LiquidityPool, fvgs: list[FVG]) -> bool:
        for fvg in fvgs:
            if fvg.is_mitigated:
                continue
            distance_pips = abs(price_to_pips(fvg.midpoint - pool.level))
            if distance_pips > 10:
                continue
            if pool.type == "SSL" and fvg.midpoint < pool.level:
                return True
            if pool.type == "BSL" and fvg.midpoint > pool.level:
                return True
        return False

    @staticmethod
    def is_inducement(pool: LiquidityPool, irl_list: list[LiquidityPool]) -> bool:
        if not irl_list:
            return False
        shallowest = min(irl_list, key=lambda p: p.strength)
        return shallowest.level == pool.level

    @staticmethod
    def mss_with_unmitigated_ob(
        pool: LiquidityPool, obs: list[OrderBlock], candles: list[Candle]
    ) -> bool:
        if len(candles) < 5:
            return False
        mss = abs(candles[-1].close - candles[-4].close) > abs(candles[-4].close - candles[-5].close)
        if not mss:
            return False
        if pool.type == "SSL":
            return any(ob.direction == "BULLISH" and not ob.is_mitigated for ob in obs)
        return any(ob.direction == "BEARISH" and not ob.is_mitigated for ob in obs)

    @staticmethod
    def power_of_three_context(candles: list[Candle]) -> bool:
        if len(candles) < 10:
            return False
        window = candles[-10:]
        highs = [c.high for c in window]
        lows = [c.low for c in window]
        closes = [c.close for c in window]
        rng = max(highs) - min(lows)
        avg_close = max(sum(closes) / len(closes), 1e-9)
        return (rng / avg_close) < 0.02

    @staticmethod
    def ote_zone_alignment(pool: LiquidityPool, swing_low: float, swing_high: float) -> bool:
        levels = fibonacci_levels(swing_low, swing_high)
        low = min(levels["0.618"], levels["0.786"])
        high = max(levels["0.618"], levels["0.786"])
        return low <= pool.level <= high

    @staticmethod
    def _recommendation(score: int) -> str:
        if score >= 5:
            return "STRONG - Model A full size"
        if score == 4:
            return "GOOD - Model A half size"
        if score == 3:
            return "MINIMUM - Model A quarter size or Model B"
        return "SKIP - wait for Model B post-sweep"

    @classmethod
    def score_pool(
        cls,
        pool: LiquidityPool,
        htf_candles: list[Candle],
        mtf_candles: list[Candle],
        ltf_candles: list[Candle],
        fvgs: list[FVG],
        obs: list[OrderBlock],
        irl_list: list[LiquidityPool],
        erl: LiquidityPool | None,
    ) -> ConfluenceResult:
        current_price = mtf_candles[-1].close if mtf_candles else pool.level
        htf_bias = TrendBias.RANGING
        if len(htf_candles) >= 2:
            htf_bias = TrendBias.BULLISH if htf_candles[-1].close >= htf_candles[0].close else TrendBias.BEARISH

        swing_low = min((c.low for c in mtf_candles[-20:]), default=pool.level)
        swing_high = max((c.high for c in mtf_candles[-20:]), default=pool.level)

        breakdown = {
            "htf_draw_confirmed": cls.htf_draw_confirmed(pool, erl, htf_bias, current_price),
            "imbalance_on_other_side": cls.imbalance_on_other_side(pool, fvgs),
            "is_inducement": cls.is_inducement(pool, irl_list),
            "mss_with_unmitigated_ob": cls.mss_with_unmitigated_ob(pool, obs, ltf_candles),
            "power_of_three_context": cls.power_of_three_context(mtf_candles),
            "ote_zone_alignment": cls.ote_zone_alignment(pool, swing_low, swing_high),
        }
        score = sum(1 for passed in breakdown.values() if passed)
        return ConfluenceResult(
            score=score,
            breakdown=breakdown,
            pool=pool,
            recommendation=cls._recommendation(score),
        )

