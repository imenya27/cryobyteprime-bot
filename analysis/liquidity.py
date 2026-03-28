"""Liquidity pool mapping and sweep-state tracking."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from config import ENABLE_NUMBA_ACCELERATION, EQH_EQL_TOLERANCE
from core.candle import Candle

try:
    from numba import njit

    _NUMBA_READY = ENABLE_NUMBA_ACCELERATION
except Exception:  # pragma: no cover - fallback when numba is unavailable.
    njit = None
    _NUMBA_READY = False


if _NUMBA_READY:

    @njit(cache=True)
    def _cluster_levels_numba(levels: np.ndarray, tolerance: float):
        n = levels.shape[0]
        used = np.zeros(n, dtype=np.uint8)
        out_levels = np.empty(n, dtype=np.float64)
        out_strength = np.empty(n, dtype=np.int64)
        out_formed = np.empty(n, dtype=np.int64)
        out_count = 0

        for i in range(n):
            if used[i] == 1:
                continue
            base = levels[i]
            used[i] = 1
            total = base
            strength = 1
            formed = i

            for j in range(i + 1, n):
                if used[j] == 1:
                    continue
                other = levels[j]
                pct_delta = abs(other - base) / max(abs(base), 1e-9)
                if pct_delta <= tolerance:
                    used[j] = 1
                    total += other
                    strength += 1
                    if j < formed:
                        formed = j

            if strength >= 2:
                out_levels[out_count] = total / strength
                out_strength[out_count] = strength
                out_formed[out_count] = formed
                out_count += 1

        return (
            out_levels[:out_count],
            out_strength[:out_count],
            out_formed[:out_count],
        )
else:

    def _cluster_levels_numba(levels: np.ndarray, tolerance: float):
        """Pure-Python fallback mirroring the JIT contract."""
        used = [False] * len(levels)
        out_levels: list[float] = []
        out_strength: list[int] = []
        out_formed: list[int] = []
        for i, base in enumerate(levels):
            if used[i]:
                continue
            used[i] = True
            total = float(base)
            strength = 1
            formed = i
            for j in range(i + 1, len(levels)):
                if used[j]:
                    continue
                other = float(levels[j])
                pct_delta = abs(other - float(base)) / max(abs(float(base)), 1e-9)
                if pct_delta <= tolerance:
                    used[j] = True
                    total += other
                    strength += 1
                    if j < formed:
                        formed = j
            if strength >= 2:
                out_levels.append(total / strength)
                out_strength.append(strength)
                out_formed.append(formed)
        return (
            np.asarray(out_levels, dtype=np.float64),
            np.asarray(out_strength, dtype=np.int64),
            np.asarray(out_formed, dtype=np.int64),
        )


@dataclass
class LiquidityPool:
    level: float
    type: str
    strength: int
    formed_index: int
    is_swept: bool
    sweep_index: int | None
    timeframe: str


class LiquidityMapper:
    """Build BSL/SSL-style liquidity pools from candle data."""

    @staticmethod
    def _adaptive_tolerance(
        candles: list[Candle], base_tolerance: float = EQH_EQL_TOLERANCE
    ) -> float:
        """Derive tolerance from recent volatility so pools can be discovered in live data."""
        if not candles:
            return base_tolerance
        sample = candles[-50:]
        max_high = max(c.high for c in sample)
        min_low = min(c.low for c in sample)
        avg_price = sum(c.close for c in sample) / max(len(sample), 1)
        if avg_price <= 0:
            return base_tolerance
        recent_range_pct = (max_high - min_low) / avg_price
        adaptive = max(base_tolerance, recent_range_pct * 0.10)
        return min(0.0025, max(0.0010, adaptive))

    @staticmethod
    def _group_levels(
        levels: list[tuple[int, float]],
        pool_type: str,
        timeframe: str,
        tolerance: float,
    ) -> list[LiquidityPool]:
        pools: list[LiquidityPool] = []
        used = [False] * len(levels)

        for i, (idx, level) in enumerate(levels):
            if used[i]:
                continue
            cluster = [(idx, level)]
            used[i] = True
            for j in range(i + 1, len(levels)):
                if used[j]:
                    continue
                _, other_level = levels[j]
                pct_delta = abs(other_level - level) / max(abs(level), 1e-9)
                if pct_delta <= tolerance:
                    cluster.append(levels[j])
                    used[j] = True

            if len(cluster) >= 2:
                cluster_levels = [lvl for _, lvl in cluster]
                formed_index = min(k for k, _ in cluster)
                pools.append(
                    LiquidityPool(
                        level=sum(cluster_levels) / len(cluster_levels),
                        type=pool_type,
                        strength=len(cluster),
                        formed_index=formed_index,
                        is_swept=False,
                        sweep_index=None,
                        timeframe=timeframe,
                    )
                )
        return pools

    @staticmethod
    def _group_levels_accelerated(
        prices: np.ndarray,
        pool_type: str,
        timeframe: str,
        tolerance: float,
    ) -> list[LiquidityPool]:
        grouped_levels, strengths, formed_idx = _cluster_levels_numba(prices, tolerance)
        pools: list[LiquidityPool] = []
        for level, strength, formed in zip(grouped_levels, strengths, formed_idx):
            pools.append(
                LiquidityPool(
                    level=float(level),
                    type=pool_type,
                    strength=int(strength),
                    formed_index=int(formed),
                    is_swept=False,
                    sweep_index=None,
                    timeframe=timeframe,
                )
            )
        return pools

    @staticmethod
    def map_equal_highs(
        candles: list[Candle], tolerance: float = EQH_EQL_TOLERANCE
    ) -> list[LiquidityPool]:
        if not candles:
            return []
        if _NUMBA_READY:
            highs = np.asarray([c.high for c in candles], dtype=np.float64)
            return LiquidityMapper._group_levels_accelerated(
                highs,
                "BSL",
                candles[0].timeframe,
                tolerance,
            )
        levels = [(i, c.high) for i, c in enumerate(candles)]
        return LiquidityMapper._group_levels(
            levels, "BSL", candles[0].timeframe, tolerance
        )

    @staticmethod
    def map_equal_lows(
        candles: list[Candle], tolerance: float = EQH_EQL_TOLERANCE
    ) -> list[LiquidityPool]:
        if not candles:
            return []
        if _NUMBA_READY:
            lows = np.asarray([c.low for c in candles], dtype=np.float64)
            return LiquidityMapper._group_levels_accelerated(
                lows,
                "SSL",
                candles[0].timeframe,
                tolerance,
            )
        levels = [(i, c.low) for i, c in enumerate(candles)]
        return LiquidityMapper._group_levels(
            levels, "SSL", candles[0].timeframe, tolerance
        )

    @staticmethod
    def is_swept(
        pool: LiquidityPool,
        candles: list[Candle],
        tolerance: float = EQH_EQL_TOLERANCE,
    ) -> bool:
        if pool.type.upper() == "BSL":
            threshold = pool.level * (1.0 + tolerance)
            return any(c.high > threshold for c in candles[pool.formed_index :])
        threshold = pool.level * (1.0 - tolerance)
        return any(c.low < threshold for c in candles[pool.formed_index :])

    @staticmethod
    def mark_swept(pool: LiquidityPool, sweep_index: int | None = None) -> LiquidityPool:
        pool.is_swept = True
        pool.sweep_index = sweep_index
        return pool

    @staticmethod
    def map_bsl_pools(candles: list[Candle]) -> list[LiquidityPool]:
        if not candles:
            return []
        current_price = candles[-1].close
        tolerance = LiquidityMapper._adaptive_tolerance(candles)
        pools = LiquidityMapper.map_equal_highs(candles, tolerance=tolerance)
        filtered = []
        for pool in pools:
            pool.is_swept = LiquidityMapper.is_swept(pool, candles, tolerance=tolerance)
            if not pool.is_swept and pool.level > current_price:
                filtered.append(pool)
        filtered.sort(key=lambda p: abs(p.level - current_price))
        return filtered

    @staticmethod
    def map_ssl_pools(candles: list[Candle]) -> list[LiquidityPool]:
        if not candles:
            return []
        current_price = candles[-1].close
        tolerance = LiquidityMapper._adaptive_tolerance(candles)
        pools = LiquidityMapper.map_equal_lows(candles, tolerance=tolerance)
        filtered = []
        for pool in pools:
            pool.is_swept = LiquidityMapper.is_swept(pool, candles, tolerance=tolerance)
            if not pool.is_swept and pool.level < current_price:
                filtered.append(pool)
        filtered.sort(key=lambda p: abs(p.level - current_price))
        return filtered
