"""Math helpers used across analysis and risk modules."""

from __future__ import annotations

from config import PIP_VALUE


def fibonacci_levels(swing_low: float, swing_high: float) -> dict[str, float]:
    """Return key Fibonacci retracement levels between two swing points."""
    low = float(min(swing_low, swing_high))
    high = float(max(swing_low, swing_high))
    rng = high - low
    return {
        "0.0": low,
        "0.236": high - rng * 0.236,
        "0.382": high - rng * 0.382,
        "0.5": high - rng * 0.5,
        "0.618": high - rng * 0.618,
        "0.705": high - rng * 0.705,
        "0.786": high - rng * 0.786,
        "1.0": high,
    }


def ote_zone(swing_low: float, swing_high: float) -> tuple[float, float]:
    """Return the 62%-79% Optimal Trade Entry zone."""
    levels = fibonacci_levels(swing_low, swing_high)
    return levels["0.618"], levels["0.786"]


def calculate_rr(entry: float, sl: float, tp: float) -> float:
    """Calculate risk-to-reward ratio for one target."""
    risk = abs(entry - sl)
    if risk == 0:
        return 0.0
    reward = abs(tp - entry)
    return reward / risk


def pips_to_price(pips: float) -> float:
    """Convert pips to a price difference."""
    return float(pips) * PIP_VALUE


def price_to_pips(price_diff: float) -> float:
    """Convert a price difference to pips."""
    if PIP_VALUE == 0:
        return 0.0
    return float(price_diff) / PIP_VALUE

