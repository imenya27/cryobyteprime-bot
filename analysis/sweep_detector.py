"""Liquidity sweep detection at bar close."""

from __future__ import annotations

from dataclasses import dataclass

from config import SWEEP_WICK_BUFFER
from core.candle import Candle
from utils.math_utils import price_to_pips, pips_to_price

from .liquidity import LiquidityPool


@dataclass
class SweepEvent:
    pool: LiquidityPool
    sweep_candle_index: int
    sweep_low: float
    sweep_high: float
    wick_size_pips: float
    body_close: float
    strength: str
    timestamp: int


class SweepDetector:
    """Detect valid wick sweeps with close-back confirmation."""

    @staticmethod
    def is_valid_sweep(candle: Candle, pool: LiquidityPool) -> bool:
        buffer_price = pips_to_price(SWEEP_WICK_BUFFER)
        if pool.type.upper() == "BSL":
            wick_exceeds = candle.high >= (pool.level + buffer_price)
            body_closed_back = candle.close < pool.level
            body_closed_through = candle.close > pool.level
            return wick_exceeds and body_closed_back and not body_closed_through

        wick_exceeds = candle.low <= (pool.level - buffer_price)
        body_closed_back = candle.close > pool.level
        body_closed_through = candle.close < pool.level
        return wick_exceeds and body_closed_back and not body_closed_through

    @staticmethod
    def detect_sweep(
        candle: Candle, pool: LiquidityPool, index: int = -1
    ) -> SweepEvent | None:
        if not SweepDetector.is_valid_sweep(candle, pool):
            return None

        if pool.type.upper() == "BSL":
            wick_price = max(0.0, candle.high - pool.level)
        else:
            wick_price = max(0.0, pool.level - candle.low)

        event = SweepEvent(
            pool=pool,
            sweep_candle_index=index,
            sweep_low=candle.low,
            sweep_high=candle.high,
            wick_size_pips=price_to_pips(wick_price),
            body_close=candle.close,
            strength="MEDIUM",
            timestamp=candle.timestamp,
        )
        event.strength = SweepDetector.classify_sweep_strength(event, [candle])
        return event

    @staticmethod
    def detect_sweep_on_bar_close(
        candles: list[Candle], pools: list[LiquidityPool]
    ) -> list[SweepEvent]:
        if not candles:
            return []
        last_index = len(candles) - 1
        last_candle = candles[last_index]
        events: list[SweepEvent] = []
        for pool in pools:
            if pool.is_swept:
                continue
            event = SweepDetector.detect_sweep(last_candle, pool, index=last_index)
            if event is not None:
                events.append(event)
        return events

    @staticmethod
    def classify_sweep_strength(sweep: SweepEvent, candles: list[Candle]) -> str:
        if sweep.wick_size_pips >= 10:
            return "STRONG"
        if sweep.wick_size_pips >= 6:
            return "MEDIUM"
        return "WEAK"

