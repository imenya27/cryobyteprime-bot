"""Draw-on-liquidity (DOL), ERL, and IRL utilities."""

from __future__ import annotations

from analysis.liquidity import LiquidityMapper, LiquidityPool
from analysis.structure import StructureAnalyzer, TrendBias
from core.candle import Candle


class DOLAnalyzer:
    """Identify external/internal range liquidity targets."""

    @staticmethod
    def identify_erl(candles: list[Candle], bias: TrendBias) -> LiquidityPool | None:
        if not candles:
            return None
        mapper = LiquidityMapper()
        current = candles[-1].close
        bsl = mapper.map_bsl_pools(candles)
        ssl = mapper.map_ssl_pools(candles)

        if bias == TrendBias.BULLISH:
            candidates = [p for p in bsl if p.level > current]
            return max(candidates, key=lambda p: p.level, default=None)
        if bias == TrendBias.BEARISH:
            candidates = [p for p in ssl if p.level < current]
            return min(candidates, key=lambda p: p.level, default=None)
        return None

    @staticmethod
    def identify_irl(
        candles: list[Candle],
        bias: TrendBias,
        erl: LiquidityPool | None,
    ) -> list[LiquidityPool]:
        if not candles or erl is None:
            return []
        mapper = LiquidityMapper()
        current = candles[-1].close
        pools = mapper.map_bsl_pools(candles) + mapper.map_ssl_pools(candles)
        if bias == TrendBias.BULLISH:
            inside = [p for p in pools if current < p.level < erl.level]
            return sorted(inside, key=lambda p: p.level)
        if bias == TrendBias.BEARISH:
            inside = [p for p in pools if erl.level < p.level < current]
            return sorted(inside, key=lambda p: p.level, reverse=True)
        return []

    @staticmethod
    def get_draw_direction(htf_candles: list[Candle]) -> TrendBias:
        swings = (
            StructureAnalyzer.detect_swing_highs(htf_candles, lookback=3)
            + StructureAnalyzer.detect_swing_lows(htf_candles, lookback=3)
        )
        swings = sorted(swings, key=lambda s: s.index)
        return StructureAnalyzer.classify_structure(swings)

    @staticmethod
    def is_price_between(
        price: float, pool_a: LiquidityPool | None, pool_b: LiquidityPool | None
    ) -> bool:
        if pool_a is None or pool_b is None:
            return False
        low = min(pool_a.level, pool_b.level)
        high = max(pool_a.level, pool_b.level)
        return low <= price <= high

