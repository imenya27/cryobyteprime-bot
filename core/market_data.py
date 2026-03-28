"""Live market-data facade for rolling multi-timeframe candles."""

from __future__ import annotations

import asyncio
import os
from collections import defaultdict, deque
from collections.abc import Callable

from dotenv import load_dotenv

from config import CANDLE_HISTORY, LTF, MTF, HTF
from core.candle import Candle
from utils.logger import get_logger


logger = get_logger(__name__)


class MarketData:
    """Maintain rolling candle windows per timeframe for live orchestration."""

    def __init__(self, max_history: int = CANDLE_HISTORY) -> None:
        self.max_history = int(max_history)
        self._connected = False
        self._callbacks: list[Callable[[str, Candle], None]] = []
        self._candles: dict[str, deque[Candle]] = defaultdict(
            lambda: deque(maxlen=self.max_history)
        )
        self._subscribed: set[str] = set()

    async def connect(self) -> None:
        """Initialize the market-data service and environment context."""
        load_dotenv()
        _ = os.getenv("DERIV_APP_ID")
        _ = os.getenv("DERIV_API_TOKEN")
        self._connected = True
        logger.info("market_data_connected", max_history=self.max_history)

    async def subscribe_candles(self, timeframe: str) -> None:
        """Track a timeframe stream in the in-memory cache."""
        if not self._connected:
            raise RuntimeError("MarketData.connect() must be called first")
        self._subscribed.add(timeframe.upper())
        logger.info("market_data_subscribed", timeframe=timeframe.upper())

    def get_candles(self, timeframe: str) -> list[Candle]:
        """Return a snapshot of cached candles for a timeframe."""
        return list(self._candles[timeframe.upper()])

    def register_callback(self, callback: Callable[[str, Candle], None]) -> None:
        """Register callback invoked when a new candle is ingested."""
        self._callbacks.append(callback)

    async def ingest_candle(self, candle: Candle) -> None:
        """Ingest one candle and emit callback events to consumers."""
        tf = candle.timeframe.upper()
        if tf not in self._subscribed and self._subscribed:
            return
        self._candles[tf].append(candle)
        for callback in self._callbacks:
            maybe_coro = callback(tf, candle)
            if asyncio.iscoroutine(maybe_coro):
                await maybe_coro

    async def disconnect(self) -> None:
        """Disconnect and clear subscription state."""
        self._connected = False
        self._subscribed.clear()
        logger.info("market_data_disconnected")

