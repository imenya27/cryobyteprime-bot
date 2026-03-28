"""Fair Value Gap detection and mitigation checks."""

from __future__ import annotations

from dataclasses import dataclass

from config import FVG_MIN_SIZE_PIPS
from core.candle import Candle
from utils.math_utils import price_to_pips


@dataclass
class FVG:
    top: float
    bottom: float
    midpoint: float
    direction: str
    candle_index: int
    is_mitigated: bool
    size_pips: float
    timeframe: str


class FVGDetector:
    """Detect and score fair value gaps."""

    @staticmethod
    def detect_fvgs(candles: list[Candle]) -> list[FVG]:
        fvgs: list[FVG] = []
        if len(candles) < 3:
            return fvgs

        timeframe = candles[0].timeframe
        for i in range(1, len(candles) - 1):
            prev_candle = candles[i - 1]
            next_candle = candles[i + 1]

            if next_candle.low > prev_candle.high:
                gap = next_candle.low - prev_candle.high
                size_pips = price_to_pips(gap)
                if size_pips >= FVG_MIN_SIZE_PIPS:
                    top = next_candle.low
                    bottom = prev_candle.high
                    fvgs.append(
                        FVG(
                            top=top,
                            bottom=bottom,
                            midpoint=(top + bottom) / 2.0,
                            direction="BULLISH",
                            candle_index=i,
                            is_mitigated=False,
                            size_pips=size_pips,
                            timeframe=timeframe,
                        )
                    )

            if next_candle.high < prev_candle.low:
                gap = prev_candle.low - next_candle.high
                size_pips = price_to_pips(gap)
                if size_pips >= FVG_MIN_SIZE_PIPS:
                    top = prev_candle.low
                    bottom = next_candle.high
                    fvgs.append(
                        FVG(
                            top=top,
                            bottom=bottom,
                            midpoint=(top + bottom) / 2.0,
                            direction="BEARISH",
                            candle_index=i,
                            is_mitigated=False,
                            size_pips=size_pips,
                            timeframe=timeframe,
                        )
                    )
        return fvgs

    @staticmethod
    def is_mitigated(fvg: FVG, candles: list[Candle]) -> bool:
        midpoint = FVGDetector.get_fvg_midpoint(fvg)
        search = candles[fvg.candle_index + 1 :]
        if fvg.direction == "BULLISH":
            return any(c.low <= midpoint for c in search)
        return any(c.high >= midpoint for c in search)

    @staticmethod
    def get_fvg_midpoint(fvg: FVG) -> float:
        return (fvg.top + fvg.bottom) / 2.0

    @staticmethod
    def get_nearest_fvg(fvgs: list[FVG], price: float, direction: str) -> FVG | None:
        side = direction.upper()
        candidates = []
        for fvg in fvgs:
            if fvg.is_mitigated:
                continue
            if side in {"BUY", "BULLISH"} and fvg.direction == "BULLISH":
                candidates.append(fvg)
            elif side in {"SELL", "BEARISH"} and fvg.direction == "BEARISH":
                candidates.append(fvg)
        if not candidates:
            return None
        return min(candidates, key=lambda x: abs(x.midpoint - price))

