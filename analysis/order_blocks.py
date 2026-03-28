"""Order block detection and scoring utilities."""

from __future__ import annotations

from dataclasses import dataclass

from core.candle import Candle


@dataclass
class OrderBlock:
    top: float
    bottom: float
    midpoint: float
    direction: str
    candle_index: int
    is_mitigated: bool
    strength_score: float
    timeframe: str


class OrderBlockDetector:
    """Detect classic ICT-style order blocks."""

    @staticmethod
    def detect_obs(candles: list[Candle]) -> list[OrderBlock]:
        obs: list[OrderBlock] = []
        if len(candles) < 3:
            return obs

        timeframe = candles[0].timeframe
        for i in range(len(candles) - 1):
            current = candles[i]
            nxt = candles[i + 1]

            bullish_impulse = current.is_bearish() and nxt.close > current.high
            bearish_impulse = current.is_bullish() and nxt.close < current.low

            if bullish_impulse:
                top = max(current.open, current.close)
                bottom = min(current.open, current.close)
                obs.append(
                    OrderBlock(
                        top=top,
                        bottom=bottom,
                        midpoint=(top + bottom) / 2.0,
                        direction="BULLISH",
                        candle_index=i,
                        is_mitigated=False,
                        strength_score=0.0,
                        timeframe=timeframe,
                    )
                )

            if bearish_impulse:
                top = max(current.open, current.close)
                bottom = min(current.open, current.close)
                obs.append(
                    OrderBlock(
                        top=top,
                        bottom=bottom,
                        midpoint=(top + bottom) / 2.0,
                        direction="BEARISH",
                        candle_index=i,
                        is_mitigated=False,
                        strength_score=0.0,
                        timeframe=timeframe,
                    )
                )
        return obs

    @staticmethod
    def is_mitigated(ob: OrderBlock, candles: list[Candle]) -> bool:
        search = candles[ob.candle_index + 1 :]
        if ob.direction == "BULLISH":
            return any(c.low <= ob.midpoint for c in search)
        return any(c.high >= ob.midpoint for c in search)

    @staticmethod
    def score_ob(ob: OrderBlock, candles: list[Candle]) -> float:
        impulse_window = candles[ob.candle_index + 1 : ob.candle_index + 6]
        if not impulse_window:
            return 0.0

        if ob.direction == "BULLISH":
            impulse = max(c.high for c in impulse_window) - ob.top
            respects = sum(
                1
                for c in candles[ob.candle_index + 1 :]
                if c.low <= ob.top and c.close >= ob.bottom
            )
        else:
            impulse = ob.bottom - min(c.low for c in impulse_window)
            respects = sum(
                1
                for c in candles[ob.candle_index + 1 :]
                if c.high >= ob.bottom and c.close <= ob.top
            )

        raw = impulse + (respects * 0.25)
        score = max(0.0, min(1.0, raw))
        ob.strength_score = score
        return score

