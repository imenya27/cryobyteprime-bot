"""Layered TP target calculation."""

from __future__ import annotations


def _pool_level(pool) -> float:
    return float(getattr(pool, "level", pool))


def compute_tp_levels(
    entry: float,
    direction: str,
    irl_list: list,
    erl,
    weekly_monthly_pool=None,
) -> tuple[float, float, float, float]:
    """Compute TP1-TP4 from IRL/ERL and optional higher-timeframe pool."""
    entry = float(entry)
    erl_level = _pool_level(erl)
    levels = sorted([_pool_level(pool) for pool in irl_list])

    if direction.upper() == "BUY":
        forward = [lvl for lvl in levels if lvl > entry]
        tp1 = forward[0] if forward else entry + abs(erl_level - entry) * 0.33
        tp3 = erl_level
        if len(forward) >= 2:
            tp2 = forward[1]
        else:
            tp2 = tp1 + (tp3 - tp1) * 0.5
        if weekly_monthly_pool is None:
            tp4 = tp3 + abs(tp3 - entry) * 0.5
        else:
            tp4 = _pool_level(weekly_monthly_pool)
        if not (tp1 > entry and tp2 > entry and tp3 > entry and tp4 > entry):
            raise ValueError("BUY TP levels must be above entry")
    else:
        backward = [lvl for lvl in levels if lvl < entry]
        backward.sort(reverse=True)
        tp1 = backward[0] if backward else entry - abs(entry - erl_level) * 0.33
        tp3 = erl_level
        if len(backward) >= 2:
            tp2 = backward[1]
        else:
            tp2 = tp1 - abs(tp1 - tp3) * 0.5
        if weekly_monthly_pool is None:
            tp4 = tp3 - abs(entry - tp3) * 0.5
        else:
            tp4 = _pool_level(weekly_monthly_pool)
        if not (tp1 < entry and tp2 < entry and tp3 < entry and tp4 < entry):
            raise ValueError("SELL TP levels must be below entry")

    return float(tp1), float(tp2), float(tp3), float(tp4)

