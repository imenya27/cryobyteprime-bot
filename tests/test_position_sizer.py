"""Position sizing tests."""

from __future__ import annotations

import pytest

from risk.position_sizer import calculate_lot_size


def test_correct_lot_size_for_known_inputs():
    # risk_amount=100, pip_distance=100 -> lot=1.0
    lot = calculate_lot_size(account_balance=10_000, risk_pct=0.01, entry=100.0, stop_loss=99.0)
    assert lot == pytest.approx(1.0)


def test_raises_value_error_for_subminimum_lot():
    with pytest.raises(ValueError):
        calculate_lot_size(account_balance=100, risk_pct=0.001, entry=100.0, stop_loss=99.0)

