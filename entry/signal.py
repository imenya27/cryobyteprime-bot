"""Trade signal data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from time import time
from uuid import uuid4

from analysis.imbalance import FVG
from analysis.liquidity import LiquidityPool
from analysis.order_blocks import OrderBlock
from config import SYMBOL
from utils.math_utils import calculate_rr


@dataclass
class TradeSignal:
    """Validated signal payload for order execution/backtesting."""

    model: str
    direction: str
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    tp4: float
    risk_pct: float
    lot_size: float
    confluence_score: int
    confluence_breakdown: dict
    pool: LiquidityPool
    fvg: FVG | None = None
    ob: OrderBlock | None = None
    timestamp: int = field(default_factory=lambda: int(time() * 1000))
    status: str = "PENDING"
    rr_ratio: float = 0.0
    signal_id: str = field(default_factory=lambda: str(uuid4()))
    symbol: str = SYMBOL

    def __post_init__(self) -> None:
        if self.rr_ratio == 0.0:
            self.rr_ratio = calculate_rr(self.entry_price, self.stop_loss, self.tp4)

    def validate(self) -> bool:
        """Return ``True`` when signal fields satisfy trade constraints."""
        if self.entry_price == 0 or self.stop_loss == 0:
            return False
        if self.lot_size <= 0:
            return False
        if self.direction.upper() == "BUY":
            if not (self.tp1 > self.entry_price):
                return False
        else:
            if not (self.tp1 < self.entry_price):
                return False
        return self.rr_ratio >= 2.0
