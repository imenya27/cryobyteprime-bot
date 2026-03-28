"""Fixed-fractional position sizing."""

from __future__ import annotations

import math

from config import PIP_VALUE, PIP_VALUE_PER_LOT


def calculate_lot_size(
    account_balance: float,
    risk_pct: float,
    entry: float,
    stop_loss: float,
) -> float:
    """Compute lot size from risk percentage and stop distance."""
    risk_amount = float(account_balance) * float(risk_pct)
    pip_distance = abs(float(entry) - float(stop_loss)) / PIP_VALUE
    if pip_distance <= 0:
        raise ValueError("Entry and stop loss cannot be equal")

    raw_lot = risk_amount / (pip_distance * PIP_VALUE_PER_LOT)
    lot_size = math.floor(raw_lot * 100) / 100.0
    if lot_size < 0.01:
        raise ValueError("Calculated lot size is below minimum 0.01")
    return lot_size

