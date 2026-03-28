"""In-memory active-order tracking."""

from __future__ import annotations

from entry.signal import TradeSignal


class OrderTracker:
    """Track active contracts and their originating trade signals."""

    def __init__(self) -> None:
        self._orders: dict[str, TradeSignal] = {}

    def add(self, contract_id: str, signal: TradeSignal) -> None:
        self._orders[contract_id] = signal

    def get(self, contract_id: str) -> TradeSignal | None:
        return self._orders.get(contract_id)

    def update_status(self, contract_id: str, new_status: str) -> None:
        signal = self._orders.get(contract_id)
        if signal is not None:
            signal.status = new_status

    def get_all_active(self) -> list[TradeSignal]:
        return [signal for signal in self._orders.values() if signal.status in {"PENDING", "ACTIVE", "TP1_HIT", "TP2_HIT", "TP3_HIT"}]

    def remove(self, contract_id: str) -> None:
        self._orders.pop(contract_id, None)

