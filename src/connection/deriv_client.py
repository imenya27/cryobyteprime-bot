"""
Project path: src/connection/deriv_client.py

Deriv WebSocket Client
=======================
Implements blueprint Sections 6.1, 6.2, 9.2, 9.3.

Responsibilities:
  - Open and maintain a single persistent WebSocket connection (Section 5.2)
  - Authenticate before any subscription (Section 6.1)
  - Validate account type matches config — demo vs real (Section 6.1)
  - Subscribe to tick stream and all five candle streams (Section 6.2)
  - Route incoming messages to the correct handler (candle, tick, system)
  - Reconnect with exponential backoff on disconnect (Section 9.3)
  - Shut down gracefully on SIGTERM (Section 9.2)

Connection rules from Section 5.2:
  - Never close and reopen the WebSocket per tick
  - Establish once at startup and maintain indefinitely
  - Ping/pong managed by websockets library
"""

import asyncio
import json
import signal
import os
from datetime import datetime, timezone
from typing import Callable, Optional

import websockets
import structlog

log = structlog.get_logger()

# ── Constants — from Section 6.2 ─────────────────────────────────────────────

DERIV_WS_URL = "wss://ws.derivws.com/websockets/v3?app_id={app_id}"

# Five candle timeframes: 4H, 1H, 15-min, 5-min, 1-min
# Section 3 Step 3 requires 15-min. Section 6.2 defines the counts.
CANDLE_STREAMS = [
    {"granularity": 86400, "label": "1d",  "count": 320},
    {"granularity": 14400, "label": "4h",  "count": 200},
    {"granularity": 3600,  "label": "1h",  "count": 300},
    {"granularity": 900,   "label": "15m", "count": 300},
    {"granularity": 300,   "label": "5m",  "count": 300},
    {"granularity": 60,    "label": "1m",  "count": 100},
]

# Reconnection — Section 9.3: exponential backoff 1s, 2s, 4s ... max 60s
RECONNECT_BASE_DELAY = 1
RECONNECT_MAX_DELAY  = 60


class DerivClient:
    """
    Persistent WebSocket client for Deriv API.

    Usage:
        client = DerivClient(config, on_tick, on_candle)
        await client.run()
    """

    def __init__(
        self,
        config: dict,
        on_tick:                    Callable,
        on_candle:                  Callable,
        on_candle_historical_batch: Callable,
        on_reconnect:               Optional[Callable] = None,
        on_authorized:              Optional[Callable] = None,
    ):
        self.config                     = config
        self.on_tick                    = on_tick
        self.on_candle                  = on_candle
        self.on_candle_historical_batch = on_candle_historical_batch
        # Called after every successful reconnection (not the first connect).
        # Section 9.3 step d: re-fetch historical candles to fill the gap.
        # main.py uses this to trigger candle_handler.reset() before the
        # fresh historical batches arrive.
        self.on_reconnect               = on_reconnect
        self.on_authorized              = on_authorized

        self._ws:               Optional[websockets.WebSocketClientProtocol] = None
        self._running:          bool = False
        self._shutting_down:    bool = False
        self._reconnect_count:  int  = 0
        self._account_info:     dict = {}
        self._is_first_connect: bool = True
        from src.runtime_symbol import validate_runtime_symbol
        self.symbol = validate_runtime_symbol(os.getenv("SYMBOL", self.config.get("symbol", "R_75")))

    # ── Public interface ──────────────────────────────────────────────────────

    async def run(self):
        """
        Main entry point. Connects, authenticates, subscribes, and
        maintains the connection indefinitely. Handles reconnection.
        Called once from main.py.
        """
        self._running = True
        self._register_shutdown_handler()

        while self._running and not self._shutting_down:
            try:
                await self._connect_and_run()
            except Exception as e:
                if self._shutting_down:
                    break
                log.error(
                    "connection_error",
                    error=str(e),
                    reconnect_count=self._reconnect_count
                )
                await self._reconnect_wait()

        log.info("client_stopped")

    async def send(self, payload: dict):
        """Send a message to Deriv. Used by order execution and other modules."""
        if self._ws is None:
            raise RuntimeError("WebSocket not connected")
        await self._ws.send(json.dumps(payload))

    def stop(self):
        """Signal graceful shutdown. Called by SIGTERM handler."""
        self._shutting_down = True
        self._running = False
        log.info("shutdown_signal_received")

    # ── Connection lifecycle ──────────────────────────────────────────────────

    async def _connect_and_run(self):
        """
        Opens WebSocket, authenticates, subscribes, then enters the
        message receive loop. Any exception here triggers reconnection.
        """
        app_id = os.getenv("DERIV_APP_ID", self.config["account"].get("app_id", "1089"))
        token  = os.getenv("DERIV_API_TOKEN")

        if not token:
            raise RuntimeError(
                "DERIV_API_TOKEN not set in environment. "
                "Cannot connect without a valid API token."
            )

        url = DERIV_WS_URL.format(app_id=app_id)

        log.info("connecting", url=url, reconnect_count=self._reconnect_count)

        async with websockets.connect(
            url,
            ping_interval=30,
            ping_timeout=10,
            open_timeout=30,
        ) as ws:
            self._ws = ws
            self._reconnect_count = 0

            # Step 1 — Authorize (Section 6.1)
            await self._authorize(ws, token)

            # Step 2 — Validate account type (Section 6.1)
            self._validate_account_type()

            if self.on_authorized is not None:
                callback_result = self.on_authorized(dict(self._account_info))
                if asyncio.iscoroutine(callback_result):
                    await callback_result

            # Step 3 — Subscribe to all streams (Section 6.2)
            await self._subscribe_all(ws)

            log.info(
                "connected_and_subscribed",
                loginid=self._account_info.get("loginid"),
                account_type=self.config["account"]["type"],
                streams=len(CANDLE_STREAMS) + 1  # candles + tick
            )

            # Fire on_reconnect callback on every reconnect (not first connect).
            # Section 9.3 step d: main.py uses this to reset candle handler
            # state before the fresh historical batches arrive.
            if not self._is_first_connect and self.on_reconnect is not None:
                log.info("reconnect_bootstrap_triggered")
                await self.on_reconnect()
            self._is_first_connect = False

            # Step 4 — Enter receive loop
            await self._receive_loop(ws)

    async def _authorize(self, ws, token: str):
        """
        Send authorize request and wait for response.
        Blueprint Section 6.1: authorize BEFORE any subscription.
        Halt immediately on failure — do not retry authorization.
        """
        await ws.send(json.dumps({"authorize": token}))

        while True:
            msg = json.loads(await ws.recv())

            if "authorize" in msg:
                if "error" in msg:
                    # Section 6.1: authorization failure = immediate halt
                    raise RuntimeError(
                        f"Authorization failed: {msg['error']['message']}. "
                        "Check DERIV_API_TOKEN in .env"
                    )
                self._account_info = msg["authorize"]
                log.info(
                    "authorized",
                    loginid=self._account_info.get("loginid"),
                    balance=self._account_info.get("balance"),
                    currency=self._account_info.get("currency"),
                    account_type=self._account_info.get("account_type", "unknown"),
                )
                return

            if "error" in msg:
                raise RuntimeError(
                    f"Authorization error: {msg['error']['message']}"
                )

    def _validate_account_type(self):
        """
        Section 6.1: Validate authorized account type matches config.
        Demo token on real config or vice versa = immediate halt.
        Never trade real money with a demo-configured system.
        """
        configured = self.config["account"]["type"].lower()

        # Deriv returns loginid prefixed with VR for demo, CR/MF for real
        loginid = self._account_info.get("loginid", "")
        is_demo = loginid.startswith("VR")

        if configured == "demo" and not is_demo:
            raise RuntimeError(
                f"ACCOUNT TYPE MISMATCH: config says 'demo' but authorized "
                f"account {loginid} is a REAL account. "
                "Update config.yaml account.type or use a demo token."
            )

        if configured == "real" and is_demo:
            raise RuntimeError(
                f"ACCOUNT TYPE MISMATCH: config says 'real' but authorized "
                f"account {loginid} is a DEMO account. "
                "Update config.yaml account.type or use a real account token."
            )

        log.info(
            "account_type_validated",
            configured=configured,
            loginid=loginid,
        )

    async def _subscribe_all(self, ws):
        """
        Subscribe to tick stream and all five candle streams.
        Section 6.2: tick subscription + candle subscription per timeframe.
        Section 5.2: dual subscription covers all four candle timeframes
        plus tick stream simultaneously.
        """
        # Tick subscription — Section 6.2
        await ws.send(json.dumps({
            "ticks": self.symbol,
            "subscribe": 1
        }))
        log.info("subscribed_ticks", symbol=self.symbol)

        # Candle subscriptions — Section 6.2
        # Five timeframes: 4H, 1H, 15-min, 5-min, 1-min
        for stream in CANDLE_STREAMS:
            await ws.send(json.dumps({
                "ticks_history": self.symbol,
                "style":         "candles",
                "granularity":   stream["granularity"],
                "count":         stream["count"],
                "subscribe":     1,
                "end":           "latest"
            }))
            log.info(
                "subscribed_candles",
                timeframe=stream["label"],
                granularity=stream["granularity"],
                count=stream["count"]
            )
            # Brief pause between subscriptions — avoid rate limit (error 5100)
            await asyncio.sleep(0.2)

    # ── Message receive loop ──────────────────────────────────────────────────

    async def _receive_loop(self, ws):
        """
        Receive all incoming messages and route to correct handler.
        Runs indefinitely until disconnect or shutdown.

        Message routing:
          - tick      -> on_tick callback
          - ohlc      -> on_candle callback (forming or closed — handler decides)
          - candles   -> on_candle callback (initial historical batch)
          - balance   -> log balance update
          - error     -> log and handle per error type
        """
        async for raw in ws:
            if self._shutting_down:
                break

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                log.warning("invalid_json_received")
                continue

            msg_type = msg.get("msg_type")

            if msg_type == "tick":
                # Real-time price update — route to tick handler
                tick = msg.get("tick", {})
                await self.on_tick(tick)

            elif msg_type == "ohlc":
                # Candle update — may be forming or closed
                # Section 7.1: the candle handler decides based on epoch comparison
                ohlc = msg.get("ohlc", {})
                await self.on_candle(ohlc)

            elif msg_type == "candles":
                # Initial historical candle batch on subscription.
                # Section 7.2: these are confirmed closed historical candles.
                # Must go to handle_historical_batch(), NOT handle().
                # Routing to handle() fires on_candle_closed for every historical
                # candle on startup — the live close callback must never receive
                # historical candles.
                candles = msg.get("candles", [])
                gran    = msg.get("echo_req", {}).get("granularity", 0)
                await self.on_candle_historical_batch(candles, gran)

            elif msg_type == "balance":
                # Balance update — log for risk manager
                balance = msg.get("balance", {})
                log.info(
                    "balance_update",
                    balance=balance.get("balance"),
                    currency=balance.get("currency"),
                )

            elif "error" in msg:
                await self._handle_error(msg)

    # ── Error handling ────────────────────────────────────────────────────────

    async def _handle_error(self, msg: dict):
        """
        Handle API error responses per Section 6.5 and Section 8.1.
        Error 5100 = rate limit — back off immediately.
        Auth errors = halt.
        Other errors = log and continue.
        """
        error   = msg.get("error", {})
        code    = error.get("code", "")
        message = error.get("message", "")

        log.error("api_error", code=code, message=message)

        if code == "5100":
            # Rate limit exceeded — Section 8.1
            log.warning("rate_limit_hit", action="backing_off_1s")
            await asyncio.sleep(1)

        elif code in ("AuthorizationRequired", "InvalidToken", "DisabledClient"):
            # Authorization errors — Section 6.1: halt immediately
            raise RuntimeError(
                f"Authorization error {code}: {message}. Bot halting."
            )

    # ── Reconnection — Section 9.3 ────────────────────────────────────────────

    async def _reconnect_wait(self):
        """
        Exponential backoff wait before reconnection attempt.
        Section 9.3: 1s, 2s, 4s, ... capped at 60s.
        """
        self._reconnect_count += 1
        delay = min(
            RECONNECT_BASE_DELAY * (2 ** (self._reconnect_count - 1)),
            RECONNECT_MAX_DELAY
        )
        log.info(
            "reconnecting",
            attempt=self._reconnect_count,
            wait_seconds=delay
        )
        await asyncio.sleep(delay)

    # ── Graceful shutdown — Section 9.2 ──────────────────────────────────────

    def _register_shutdown_handler(self):
        """
        Register SIGTERM and SIGINT handlers for graceful shutdown.
        Section 9.2: receive shutdown signal, stop evaluating new setups.
        Railway sends SIGTERM on deployment stop.
        """
        loop = asyncio.get_event_loop()
        if os.name == "nt":
            log.warning("shutdown_handlers_unavailable", reason="windows_event_loop")
            return

        try:
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self.stop)
        except NotImplementedError:
            log.warning("shutdown_handlers_unavailable", reason="loop_does_not_support_signals")
            return

        log.info("shutdown_handlers_registered", signals=["SIGTERM", "SIGINT"])
