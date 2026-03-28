"""Swing, BOS, and CHoCH detection."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from core.candle import Candle


class TrendBias(Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    RANGING = "RANGING"


@dataclass
class SwingPoint:
    price: float
    index: int
    type: str
    timeframe: str


@dataclass
class BOS:
    level: float
    index: int
    direction: str
    candle_index: int
    strength: float


@dataclass
class CHoCH:
    level: float
    index: int
    direction: str
    candle_index: int
    prior_trend: TrendBias


class StructureAnalyzer:
    """Detect swing points and structural breaks from candle series."""

    @staticmethod
    def detect_swing_highs(candles: list[Candle], lookback: int = 5) -> list[SwingPoint]:
        swings: list[SwingPoint] = []
        if len(candles) < (lookback * 2 + 1):
            return swings

        timeframe = candles[0].timeframe if candles else ""
        for i in range(lookback, len(candles) - lookback):
            center = candles[i].high
            left = [candles[j].high for j in range(i - lookback, i)]
            right = [candles[j].high for j in range(i + 1, i + lookback + 1)]
            if center > max(left) and center > max(right):
                swings.append(SwingPoint(center, i, "HIGH", timeframe))
        return swings

    @staticmethod
    def detect_swing_lows(candles: list[Candle], lookback: int = 5) -> list[SwingPoint]:
        swings: list[SwingPoint] = []
        if len(candles) < (lookback * 2 + 1):
            return swings

        timeframe = candles[0].timeframe if candles else ""
        for i in range(lookback, len(candles) - lookback):
            center = candles[i].low
            left = [candles[j].low for j in range(i - lookback, i)]
            right = [candles[j].low for j in range(i + 1, i + lookback + 1)]
            if center < min(left) and center < min(right):
                swings.append(SwingPoint(center, i, "LOW", timeframe))
        return swings

    @staticmethod
    def classify_structure(swing_points: list[SwingPoint]) -> TrendBias:
        highs = [s for s in swing_points if s.type == "HIGH"]
        lows = [s for s in swing_points if s.type == "LOW"]

        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1].price > highs[-2].price and lows[-1].price > lows[-2].price:
                return TrendBias.BULLISH
            if highs[-1].price < highs[-2].price and lows[-1].price < lows[-2].price:
                return TrendBias.BEARISH
        return TrendBias.RANGING

    @staticmethod
    def _build_swings(candles: list[Candle], lookback: int = 5) -> list[SwingPoint]:
        highs = StructureAnalyzer.detect_swing_highs(candles, lookback=lookback)
        lows = StructureAnalyzer.detect_swing_lows(candles, lookback=lookback)
        return sorted(highs + lows, key=lambda s: s.index)

    @staticmethod
    def detect_bos(candles: list[Candle], swing_points: list[SwingPoint]) -> list[BOS]:
        breaks: list[BOS] = []
        if not candles:
            return breaks

        for swing in swing_points:
            start = max(0, swing.index + 1)
            if swing.type == "HIGH":
                for idx in range(start, len(candles)):
                    if candles[idx].close > swing.price:
                        breaks.append(
                            BOS(
                                level=swing.price,
                                index=swing.index,
                                direction="BULLISH",
                                candle_index=idx,
                                strength=abs(candles[idx].close - swing.price),
                            )
                        )
                        break
            elif swing.type == "LOW":
                for idx in range(start, len(candles)):
                    if candles[idx].close < swing.price:
                        breaks.append(
                            BOS(
                                level=swing.price,
                                index=swing.index,
                                direction="BEARISH",
                                candle_index=idx,
                                strength=abs(candles[idx].close - swing.price),
                            )
                        )
                        break
        return breaks

    @staticmethod
    def detect_choch(
        candles: list[Candle],
        swing_points: list[SwingPoint],
        trend_bias: TrendBias,
    ) -> list[CHoCH]:
        chochs: list[CHoCH] = []
        bos_events = StructureAnalyzer.detect_bos(candles, swing_points)
        for bos in bos_events:
            if trend_bias == TrendBias.BULLISH and bos.direction == "BEARISH":
                chochs.append(
                    CHoCH(
                        level=bos.level,
                        index=bos.index,
                        direction=bos.direction,
                        candle_index=bos.candle_index,
                        prior_trend=trend_bias,
                    )
                )
            if trend_bias == TrendBias.BEARISH and bos.direction == "BULLISH":
                chochs.append(
                    CHoCH(
                        level=bos.level,
                        index=bos.index,
                        direction=bos.direction,
                        candle_index=bos.candle_index,
                        prior_trend=trend_bias,
                    )
                )
        return chochs

