"""Thin execution wrapper around existing Deriv connection code."""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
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
        self._legacy_mode = False
        self._rest_base = os.getenv("DERIV_OPTIONS_REST_BASE", "https://api.derivws.com").rstrip("/")
        self._public_ws_url = os.getenv(
            "DERIV_OPTIONS_WS_PUBLIC",
            "wss://api.derivws.com/trading/v1/options/ws/public",
        )

    def _rest_request(
        self,
        method: str,
        path: str,
        *,
        token: str,
        app_id: str,
        payload: dict | None = None,
    ) -> dict:
        url = f"{self._rest_base}{path}"
        data = None
        headers = {
            "Deriv-App-ID": app_id,
            "Accept": "application/json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8")
                details = json.loads(body)
            except Exception:
                details = {"error": body if "body" in locals() else str(exc)}
            raise RuntimeError(f"Deriv REST error: {details}") from exc

    def _select_account_id(self, response: dict, account_type: str) -> str:
        accounts = (
            response.get("data")
            or response.get("accounts")
            or response.get("data", {}).get("accounts")
            or response.get("account")
        )
        if isinstance(accounts, dict):
            accounts = [accounts]
        if not isinstance(accounts, list):
            accounts = []
        for account in accounts:
            acct_type = (
                str(account.get("account_type") or account.get("type") or "").strip().lower()
            )
            if acct_type == account_type:
                account_id = account.get("account_id") or account.get("id")
                if account_id:
                    return str(account_id)
        if accounts:
            account_id = accounts[0].get("account_id") or accounts[0].get("id")
            if account_id:
                return str(account_id)
        raise RuntimeError("No matching Options account found for Deriv OTP flow.")

    async def connect(self) -> None:
        """Connect and authorize with Deriv websocket API."""
        load_dotenv()
        app_id = (os.getenv("DERIV_APP_ID", "1089") or "1089").strip()
        token = os.getenv("DERIV_API_TOKEN", "").strip()
        if not token:
            raise RuntimeError("DERIV_API_TOKEN is required for authenticated trading.")

        legacy_flag = (os.getenv("DERIV_USE_LEGACY_WS") or "").strip().lower()
        self._legacy_mode = legacy_flag in {"1", "true", "yes", "on"}

        if self._legacy_mode:
            url = f"wss://ws.derivws.com/websockets/v3?app_id={app_id}"
            self._ws = await websockets.connect(url)
            response = await self.send({"authorize": token})
            if "error" in response:
                raise RuntimeError(f"Authorization failed: {response['error']}")
            logger.info("execution_client_connected", mode="legacy")
            return

        account_type = (
            os.getenv("DERIV_ACCOUNT_TYPE")
            or os.getenv("ACCOUNT_TYPE")
            or "demo"
        ).strip().lower()
        account_id = (os.getenv("DERIV_OPTIONS_ACCOUNT_ID") or "").strip()
        if not account_id:
            accounts = self._rest_request(
                "GET",
                "/trading/v1/options/accounts",
                token=token,
                app_id=app_id,
            )
            account_id = self._select_account_id(accounts, account_type)

        otp_payload = self._rest_request(
            "POST",
            f"/trading/v1/options/accounts/{account_id}/otp",
            token=token,
            app_id=app_id,
        )
        otp_data = otp_payload.get("data") or otp_payload
        ws_url = otp_data.get("url") or otp_data.get("websocket_url")
        if not ws_url:
            raise RuntimeError(f"OTP response missing WebSocket URL: {otp_payload}")

        self._ws = await websockets.connect(ws_url)
        logger.info("execution_client_connected", account_id=account_id, account_type=account_type)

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
        self,
        contract_type: str,
        amount: float,
        duration: int | None,
        symbol: str,
        *,
        duration_unit: str = "m",
        multiplier: float | None = None,
        limit_order: dict | None = None,
    ) -> dict:
        """Place a market buy order."""
        currency = (os.getenv("DERIV_CURRENCY") or "USD").strip()
        payload = {
            "buy": 1,
            "price": amount,
            "parameters": {
                "amount": amount,
                "contract_type": contract_type,
                "currency": currency,
            },
        }
        if self._legacy_mode:
            payload["parameters"]["symbol"] = symbol
        else:
            payload["parameters"]["underlying_symbol"] = symbol
        basis = (os.getenv("DERIV_CONTRACT_BASIS") or "stake").strip()
        if basis:
            payload["parameters"]["basis"] = basis
        if duration is not None:
            payload["parameters"]["duration"] = duration
            payload["parameters"]["duration_unit"] = duration_unit
        if multiplier is not None:
            payload["parameters"]["multiplier"] = float(multiplier)
        if limit_order:
            payload["parameters"]["limit_order"] = limit_order
        return await self.send(payload)

    async def get_minimum_stake(
        self,
        *,
        symbol: str,
        contract_type: str,
        currency: str | None = None,
    ) -> float | None:
        """Return the minimum stake for a given contract type if available."""
        currency = (currency or os.getenv("DERIV_CURRENCY") or "USD").strip()
        if not self._legacy_mode:
            logger.warning(
                "minimum_stake_lookup_unavailable",
                mode="options_ws",
                symbol=symbol,
                contract_type=contract_type,
            )
            return None

        response = await self.send({"contracts_for": symbol, "currency": currency})
        available = response.get("contracts_for", {}).get("available", [])
        if not isinstance(available, list):
            available = []

        min_stakes: list[float] = []
        for entry in available:
            if entry.get("contract_type") != contract_type:
                continue
            min_stake = entry.get("min_stake")
            try:
                if min_stake is not None:
                    min_stakes.append(float(min_stake))
            except (TypeError, ValueError):
                continue

        if min_stakes:
            return min(min_stakes)

        # Fallback: probe proposal to extract minimum stake from error message.
        try:
            probe = await self.send(
                {
                    "proposal": 1,
                    "amount": 0.01,
                    "basis": "stake",
                    "contract_type": contract_type,
                    "currency": currency,
                    "symbol": symbol,
                    "multiplier": float(os.getenv("DEMO_TEST_MULTIPLIER") or 50.0),
                }
            )
            error = probe.get("error") or {}
            message = str(error.get("message") or "")
            if message:
                import re

                match = re.search(r"at least\s+([0-9]+(?:\.[0-9]+)?)", message)
                if match:
                    return float(match.group(1))
        except Exception:
            return None

        return None

    async def get_maximum_stake(
        self,
        *,
        symbol: str,
        contract_type: str,
        currency: str | None = None,
    ) -> float | None:
        """Return the maximum stake for a given contract type if available."""
        currency = (currency or os.getenv("DERIV_CURRENCY") or "USD").strip()
        if not self._legacy_mode:
            logger.warning(
                "maximum_stake_lookup_unavailable",
                mode="options_ws",
                symbol=symbol,
                contract_type=contract_type,
            )
            return None

        response = await self.send({"contracts_for": symbol, "currency": currency})
        available = response.get("contracts_for", {}).get("available", [])
        if not isinstance(available, list):
            available = []

        max_stakes: list[float] = []
        for entry in available:
            if entry.get("contract_type") != contract_type:
                continue
            max_stake = entry.get("max_stake")
            try:
                if max_stake is not None:
                    max_stakes.append(float(max_stake))
            except (TypeError, ValueError):
                continue

        if max_stakes:
            return max(max_stakes)

        # Fallback: probe proposal to extract maximum stake from error message.
        try:
            probe = await self.send(
                {
                    "proposal": 1,
                    "amount": 100000.0,
                    "basis": "stake",
                    "contract_type": contract_type,
                    "currency": currency,
                    "symbol": symbol,
                    "multiplier": float(os.getenv("DEMO_TEST_MULTIPLIER") or 50.0),
                }
            )
            error = probe.get("error") or {}
            message = str(error.get("message") or "")
            if message:
                import re

                for pattern in (
                    r"at most\s+([0-9]+(?:\.[0-9]+)?)",
                    r"no more than\s+([0-9]+(?:\.[0-9]+)?)",
                    r"maximum(?: stake)?(?: is|:)?\s*([0-9]+(?:\.[0-9]+)?)",
                    r"between\s+([0-9]+(?:\.[0-9]+)?)\s+and\s+([0-9]+(?:\.[0-9]+)?)",
                ):
                    match = re.search(pattern, message, re.IGNORECASE)
                    if match:
                        return float(match.group(match.lastindex or 1))
        except Exception:
            return None

        return None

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

    async def get_tick(self, symbol: str) -> dict:
        """Fetch a single latest tick without a streaming subscription."""
        response = await self.send({"ticks": symbol, "subscribe": 0})
        return response.get("tick", {})

    async def disconnect(self) -> None:
        """Close websocket connection."""
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
            logger.info("execution_client_disconnected")
