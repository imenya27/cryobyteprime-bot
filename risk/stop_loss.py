"""Stop-loss placement rules for Model A and Model B."""

from __future__ import annotations

from config import PIP_VALUE, SL_BUFFER_PIPS_A, SL_BUFFER_PIPS_B


def compute_sl_model_a(pool, direction: str) -> float:
    """Compute model A stop loss relative to target pool level."""
    if direction.upper() == "BUY":
        return pool.level - (SL_BUFFER_PIPS_A * PIP_VALUE)
    return pool.level + (SL_BUFFER_PIPS_A * PIP_VALUE)


def compute_sl_model_b(sweep_event, direction: str) -> float:
    """Compute model B stop loss beyond the sweep wick extreme."""
    if direction.upper() == "BUY":
        return sweep_event.sweep_low - (SL_BUFFER_PIPS_B * PIP_VALUE)
    return sweep_event.sweep_high + (SL_BUFFER_PIPS_B * PIP_VALUE)

