"""Thin execution wrapper around existing Deriv connection code."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator

import websockets
from dotenv import load_dotenv

try:
    from src.connection.deriv_client import DerivClient as ExistingClient
except Exception:  # pragma: no cover - fallback when legacy module unavailable
    ExistingClient = object  # type: ignore[assignment]

from utils.logger import get_logger


logger = get_logger(__name__)


class DerivClient(ExistingClient):  # type: ignore[misc]
    """Execution-oriented client with request/response helpers."""

    def __init__(self) -> None:
        self._ws = None
        self._req_id = 0
        self._lock = asyncio.Lock()
        self._tick_queues: dict[str, asyncio.Queue] = {}

    async def connect(self) -> None:
        """Connect and authorize with Deriv websocket API."""
        load_dotenv()
        app_id = os.getenv("DERIV_APP_ID", "1089")
        token = os.getenv("DERIV_API_TOKEN")
        if not token:
            raise RuntimeError("DERIV_API_TOKEN is required")

        url = f"wss://ws.binaryws.com/websockets/v3?app_id={app_id}"
        self._ws = await websockets.connect(url)
        response = await self.send({"authorize": token})
        if "error" in response:
            raise RuntimeError(f"Authorization failed: {response['error']}")
        logger.info("execution_client_connected")

    async def send(self, payload: dict) -> dict:
        """Send request and wait for matching response by ``req_id``."""
        if self._ws is None:
            raise RuntimeError("Client is not connected")

        async with self._lock:
            self._req_id += 1
            req_id = self._req_id
            request = {**payload, "req_id": req_id}
            await self._ws.send(json.dumps(request))
            while True:
                raw = await self._ws.recv()
                response = json.loads(raw)
                if response.get("req_id") == req_id:
                    return response
                if "tick" in response and "symbol" in response["tick"]:
                    symbol = response["tick"]["symbol"]
                    queue = self._tick_queues.get(symbol)
                    if queue is not None:
                        await queue.put(response["tick"])

    async def buy(
        self, contract_type: str, amount: float, duration: int, symbol: str
    ) -> dict:
        """Place a market buy order."""
        payload = {
            "buy": 1,
            "price": amount,
            "parameters": {
                "amount": amount,
                "basis": "stake",
                "contract_type": contract_type,
                "currency": "USD",
                "duration": duration,
                "duration_unit": "m",
                "symbol": symbol,
            },
        }
        return await self.send(payload)

    async def sell(self, contract_id: str, price: float) -> dict:
        """Sell an open contract."""
        return await self.send({"sell": contract_id, "price": price})

    async def update_stop_loss(self, contract_id: str, stop_loss: float) -> dict:
        """Update stop-loss for an open contract."""
        payload = {
            "contract_update": 1,
            "contract_id": contract_id,
            "limit_order": {"stop_loss": float(stop_loss)},
        }
        return await self.send(payload)

    async def update_take_profit(self, contract_id: str, take_profit: float) -> dict:
        """Update take-profit for an open contract."""
        payload = {
            "contract_update": 1,
            "contract_id": contract_id,
            "limit_order": {"take_profit": float(take_profit)},
        }
        return await self.send(payload)

    async def get_open_contracts(self) -> list[dict]:
        """Fetch open positions/contracts."""
        response = await self.send({"portfolio": 1})
        return response.get("portfolio", {}).get("contracts", [])

    async def get_balance(self) -> float:
        """Fetch current account balance."""
        response = await self.send({"balance": 1})
        return float(response.get("balance", {}).get("balance", 0.0))

    async def subscribe_ticks(self, symbol: str) -> AsyncGenerator[dict, None]:
        """Yield live ticks for ``symbol``."""
        if self._ws is None:
            raise RuntimeError("Client is not connected")
        queue: asyncio.Queue = asyncio.Queue()
        self._tick_queues[symbol] = queue
        await self.send({"ticks": symbol, "subscribe": 1})
        try:
            while True:
                tick = await queue.get()
                yield tick
        finally:
            self._tick_queues.pop(symbol, None)

    async def disconnect(self) -> None:
        """Close websocket connection."""
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
            logger.info("execution_client_disconnected")
