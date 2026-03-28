"""Timeframe helpers and conversions."""

from __future__ import annotations

from enum import Enum


class Timeframe(Enum):
    M1 = 60
    M5 = 300
    M15 = 900
    H1 = 3600
    H4 = 14400

    @classmethod
    def from_seconds(cls, seconds: int) -> "Timeframe":
        for timeframe in cls:
            if timeframe.value == int(seconds):
                return timeframe
        raise ValueError(f"Unsupported timeframe seconds: {seconds}")

    @classmethod
    def to_label(cls, timeframe: "Timeframe") -> str:
        labels = {
            cls.M1: "1m",
            cls.M5: "5m",
            cls.M15: "15m",
            cls.H1: "1H",
            cls.H4: "4H",
        }
        return labels[timeframe]

