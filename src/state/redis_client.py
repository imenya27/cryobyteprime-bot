"""
Project path: src/state/redis_client.py

Redis Client — State Layer
===========================
Blueprint Section 5.4 / Section 15 — Month 5: State Machine + Redis

Responsibilities:
  - Single shared async Redis 7 connection for the entire bot
  - Typed helpers for every Redis key in the schema (Sections 5.4, 15.3)
  - AOF persistence check at startup (Section 15.4)
  - Kill switch check (Section 8.2 / 9.1 Step 2)
  - Redis Stream publish/read helpers (Section 15.5)

Redis key schema (Section 5.4 + Section 15.3):
  state:machine         — SCANNING / AWAITING_SETUP / AWAITING_CHOCH /
                          AWAITING_RETRACEMENT / ORDER_PLACED / IN_TRADE /
                          EMERGENCY_HALT / HALTED_DAILY / PAUSED_DRAWDOWN
  htf:bias_4h/1h/15m/5m — BULLISH / BEARISH / NEUTRAL
  po3:phase             — ACCUMULATION / MANIPULATION / DISTRIBUTION
  po3:accumulation_high — Daily PO3 Asian session high (04:00 GMT reset)
  po3:accumulation_low  — Daily PO3 Asian session low  (04:00 GMT reset)
  po3:h4_range_high     — Prior 4H candle high (updated on each 4H close)
  po3:h4_range_low      — Prior 4H candle low
  risk:daily_loss       — Cumulative daily loss as fraction of opening balance
  risk:hwm              — Account balance high water mark
  risk:open_trades      — Current count of open positions
  control:kill_switch   — "1" = immediate emergency halt
  control:pause         — "1" = stop new entries, leave open trades
  sweep:level/direction/epoch
  choch:close/direction/epoch/sweep_extreme
  draw:level/direction  — Current draw on liquidity target

Redis Streams (Section 15.5) — cannot miss:
  sweep_confirmed, choch_confirmed, fill_confirmed,
  circuit_breaker, po3_phase_change
  r75:events            — master event stream (all events)
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Optional

import redis.asyncio as aioredis
import structlog

log = structlog.get_logger()

VALID_STATES = {
    "SCANNING", "AWAITING_SETUP", "AWAITING_CHOCH",
    "AWAITING_RETRACEMENT", "ORDER_PLACED", "IN_TRADE",
    "EMERGENCY_HALT", "HALTED_DAILY", "PAUSED_DRAWDOWN", "SHUTTING_DOWN",
}
VALID_BIASES = {"BULLISH", "BEARISH", "NEUTRAL"}
VALID_PO3    = {"ACCUMULATION", "MANIPULATION", "DISTRIBUTION"}
VALID_TF     = {"4h", "1h", "15m", "5m"}

STREAM_MASTER  = "r75:events"
STREAM_SWEEP   = "sweep_confirmed"
STREAM_CHOCH   = "choch_confirmed"
STREAM_FILL    = "fill_confirmed"
STREAM_CIRCUIT = "circuit_breaker"
STREAM_PO3     = "po3_phase_change"


class RedisClient:
    """
    Async Redis 7 client for the R75 trading bot state layer.

    All writes are atomic and logged. The raw .client property is exposed
    for zone_library.py and emit_event.py which need pipeline access.

    Usage:
        rc = RedisClient(url="redis://localhost:6379")
        await rc.connect()
        await rc.set_state("SCANNING")
    """

    def __init__(self, url: str = "redis://localhost:6379"):
        self._url    = url
        self._client: Optional[aioredis.Redis] = None
        self._log    = log.bind(component="redis_client")

    # ── Connection ─────────────────────────────────────────────────────────────

    async def connect(self) -> None:
        """
        Open the Redis connection and verify it is reachable.
        Blueprint Section 9.1 Step 2: halt if Redis is unreachable.
        Retries 3x with exponential backoff before raising ConnectionError.
        """
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
        for attempt in range(1, 4):
            try:
                self._client = aioredis.from_url(
                    self._url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_connect_timeout=5,
                    socket_timeout=5,
                )
                await self._client.ping()
                self._log.info("redis_connected", url=self._url)
                await self._check_aof()
                return
            except Exception as exc:
                self._log.warning("redis_connect_attempt_failed",
                                  attempt=attempt, error=str(exc))
                if attempt < 3:
                    await asyncio.sleep(2 ** attempt)
        raise ConnectionError(
            f"Redis unreachable at {self._url} after 3 attempts."
        )

    async def close(self) -> None:
        """Close the Redis connection cleanly on shutdown."""
        if self._client:
            await self._client.aclose()
            self._log.info("redis_closed")

    async def _check_aof(self) -> None:
        """
        Log AOF persistence status (Section 15.4).
        Warns if appendonly is not enabled — does not halt (local dev may
        not have AOF configured; Railway Redis plugin enables it by default).
        """
        try:
            info = await self._client.config_get("appendonly")
            if info.get("appendonly", "no") == "yes":
                self._log.info("redis_aof_enabled")
            else:
                self._log.warning(
                    "redis_aof_disabled",
                    note="Enable AOF in production for Section 15.4 durability"
                )
        except Exception:
            pass  # CONFIG GET may be restricted on managed Redis — not fatal

    # ── Kill switch / pause (Section 8.2) ─────────────────────────────────────

    async def check_kill_switch(self) -> bool:
        """Return True if control:kill_switch == '1'."""
        val = await self._client.get("control:kill_switch")
        return val == "1"

    async def check_pause(self) -> bool:
        """Return True if control:pause == '1'."""
        val = await self._client.get("control:pause")
        return val == "1"

    # ── State machine ──────────────────────────────────────────────────────────

    async def get_state(self) -> Optional[str]:
        """Return current state machine state."""
        return await self._client.get("state:machine")

    async def set_state(self, state: str) -> None:
        """Set state machine state. Validates and logs every transition."""
        if state not in VALID_STATES:
            raise ValueError(f"Invalid state: {state!r}")
        await self._client.set("state:machine", state)
        self._log.info("state_set", state=state)

    # ── HTF bias ───────────────────────────────────────────────────────────────

    async def get_htf_bias(self, timeframe: str) -> Optional[str]:
        if timeframe not in VALID_TF:
            raise ValueError(f"Invalid timeframe: {timeframe!r}")
        return await self._client.get(f"htf:bias_{timeframe}")

    async def set_htf_bias(self, timeframe: str, bias: str) -> None:
        if timeframe not in VALID_TF:
            raise ValueError(f"Invalid timeframe: {timeframe!r}")
        if bias not in VALID_BIASES:
            raise ValueError(f"Invalid bias: {bias!r}")
        await self._client.set(f"htf:bias_{timeframe}", bias)
        self._log.info("htf_bias_updated", timeframe=timeframe, bias=bias)

    async def get_all_biases(self) -> dict:
        """Return dict of all 4 timeframe biases in one pipeline call."""
        pipe = self._client.pipeline()
        for tf in ("4h", "1h", "15m", "5m"):
            pipe.get(f"htf:bias_{tf}")
        results = await pipe.execute()
        return {tf: results[i] for i, tf in enumerate(("4h", "1h", "15m", "5m"))}

    # ── PO3 ────────────────────────────────────────────────────────────────────

    async def get_po3_phase(self) -> Optional[str]:
        return await self._client.get("po3:phase")

    async def set_po3_phase(self, phase: str) -> None:
        if phase not in VALID_PO3:
            raise ValueError(f"Invalid PO3 phase: {phase!r}")
        await self._client.set("po3:phase", phase)
        self._log.info("po3_phase_set", phase=phase)

    async def get_po3_accumulation_range(self) -> tuple[Optional[float], Optional[float]]:
        pipe = self._client.pipeline()
        pipe.get("po3:accumulation_high")
        pipe.get("po3:accumulation_low")
        h, l = await pipe.execute()
        return (float(h) if h else None), (float(l) if l else None)

    async def set_po3_accumulation_range(self, high: float, low: float) -> None:
        pipe = self._client.pipeline()
        pipe.set("po3:accumulation_high", str(high))
        pipe.set("po3:accumulation_low",  str(low))
        await pipe.execute()
        self._log.info("po3_accumulation_range_set", high=high, low=low)

    async def get_po3_h4_range(self) -> tuple[Optional[float], Optional[float]]:
        pipe = self._client.pipeline()
        pipe.get("po3:h4_range_high")
        pipe.get("po3:h4_range_low")
        h, l = await pipe.execute()
        return (float(h) if h else None), (float(l) if l else None)

    async def set_po3_h4_range(self, high: float, low: float) -> None:
        pipe = self._client.pipeline()
        pipe.set("po3:h4_range_high", str(high))
        pipe.set("po3:h4_range_low",  str(low))
        await pipe.execute()

    # ── Sweep context ──────────────────────────────────────────────────────────

    async def set_sweep_context(self, level: float, direction: str, epoch: int) -> None:
        pipe = self._client.pipeline()
        pipe.set("sweep:level",     str(level))
        pipe.set("sweep:direction", direction)
        pipe.set("sweep:epoch",     str(epoch))
        await pipe.execute()
        self._log.info("sweep_context_set",
                       level=level, direction=direction, epoch=epoch)

    async def get_sweep_context(self) -> dict:
        pipe = self._client.pipeline()
        pipe.get("sweep:level")
        pipe.get("sweep:direction")
        pipe.get("sweep:epoch")
        lv, dr, ep = await pipe.execute()
        return {
            "level":     float(lv) if lv else None,
            "direction": dr,
            "epoch":     int(ep)   if ep else None,
        }

    async def clear_sweep_context(self) -> None:
        await self._client.delete("sweep:level", "sweep:direction", "sweep:epoch")

    # ── CHoCH context ──────────────────────────────────────────────────────────

    async def set_choch_context(
        self, close: float, direction: str, epoch: int, sweep_extreme: float
    ) -> None:
        pipe = self._client.pipeline()
        pipe.set("choch:close",        str(close))
        pipe.set("choch:direction",     direction)
        pipe.set("choch:epoch",         str(epoch))
        pipe.set("choch:sweep_extreme", str(sweep_extreme))
        await pipe.execute()
        self._log.info("choch_context_set",
                       close=close, direction=direction, epoch=epoch)

    async def get_choch_context(self) -> dict:
        pipe = self._client.pipeline()
        pipe.get("choch:close")
        pipe.get("choch:direction")
        pipe.get("choch:epoch")
        pipe.get("choch:sweep_extreme")
        cl, dr, ep, sx = await pipe.execute()
        return {
            "close":         float(cl) if cl else None,
            "direction":     dr,
            "epoch":         int(ep)   if ep else None,
            "sweep_extreme": float(sx) if sx else None,
        }

    async def clear_choch_context(self) -> None:
        await self._client.delete(
            "choch:close", "choch:direction",
            "choch:epoch", "choch:sweep_extreme"
        )

    # ── Draw on liquidity ──────────────────────────────────────────────────────

    async def set_draw_on_liquidity(self, level: float, direction: str) -> None:
        pipe = self._client.pipeline()
        pipe.set("draw:level",     str(level))
        pipe.set("draw:direction", direction)
        await pipe.execute()

    async def get_draw_on_liquidity(self) -> dict:
        pipe = self._client.pipeline()
        pipe.get("draw:level")
        pipe.get("draw:direction")
        lv, dr = await pipe.execute()
        return {"level": float(lv) if lv else None, "direction": dr}

    # ── Risk counters ──────────────────────────────────────────────────────────

    async def get_daily_loss(self) -> float:
        val = await self._client.get("risk:daily_loss")
        return float(val) if val else 0.0

    async def set_daily_loss(self, fraction: float) -> None:
        await self._client.set("risk:daily_loss", str(fraction))

    async def get_hwm(self) -> Optional[float]:
        val = await self._client.get("risk:hwm")
        return float(val) if val else None

    async def set_hwm(self, balance: float) -> None:
        await self._client.set("risk:hwm", str(balance))

    async def get_open_trades(self) -> int:
        val = await self._client.get("risk:open_trades")
        return int(val) if val else 0

    async def set_open_trades(self, count: int) -> None:
        await self._client.set("risk:open_trades", str(count))

    async def increment_open_trades(self) -> int:
        return await self._client.incr("risk:open_trades")

    async def decrement_open_trades(self) -> int:
        val = await self._client.decr("risk:open_trades")
        if val < 0:
            await self._client.set("risk:open_trades", "0")
            return 0
        return val

    # ── Redis Streams (Section 15.5) ───────────────────────────────────────────

    async def stream_publish(
        self, stream: str, event_type: str, payload: dict
    ) -> str:
        """
        Publish an event to a named Redis Stream.
        Used by emit_event.py for durable critical events.
        Returns the Redis-assigned message ID.
        """
        fields = {
            "event_type": event_type,
            "payload":    json.dumps(payload),
            "ts":         str(int(time.time() * 1000)),
        }
        return await self._client.xadd(stream, fields)

    async def stream_length(self, stream: str) -> int:
        """Return current length of a Redis Stream."""
        return await self._client.xlen(stream)

    async def stream_read(
        self, stream: str, count: int = 100, last_id: str = "0-0"
    ) -> list[dict]:
        """
        Read messages from a Redis Stream starting from last_id.
        Returns list of dicts: id, event_type, payload, ts.
        """
        messages = await self._client.xread({stream: last_id}, count=count)
        result = []
        if messages:
            for _stream_name, entries in messages:
                for msg_id, fields in entries:
                    try:
                        payload = json.loads(fields.get("payload", "{}"))
                    except json.JSONDecodeError:
                        payload = {}
                    result.append({
                        "id":         msg_id,
                        "event_type": fields.get("event_type", ""),
                        "payload":    payload,
                        "ts":         fields.get("ts", ""),
                    })
        return result

    # ── Raw access ─────────────────────────────────────────────────────────────

    @property
    def client(self) -> aioredis.Redis:
        """Raw redis.asyncio client for zone_library and emit_event."""
        if self._client is None:
            raise RuntimeError("RedisClient not connected. Call connect() first.")
        return self._client

    async def get(self, key: str) -> Optional[str]:
        return await self._client.get(key)

    async def set(self, key: str, value: str, ex: Optional[int] = None) -> None:
        await self._client.set(key, value, ex=ex)

    async def delete(self, *keys: str) -> None:
        await self._client.delete(*keys)

    async def exists(self, key: str) -> bool:
        return bool(await self._client.exists(key))

    async def keys(self, pattern: str) -> list[str]:
        return await self._client.keys(pattern)

    async def hset(self, name: str, mapping: dict) -> None:
        await self._client.hset(name, mapping=mapping)

    async def hgetall(self, name: str) -> dict:
        return await self._client.hgetall(name)

    async def hdel(self, name: str, *fields: str) -> None:
        await self._client.hdel(name, *fields)

    def pipeline(self):
        """Return a Redis pipeline for batched atomic writes."""
        return self._client.pipeline()

    # ── Order context — v4.2 Section 5.4 new order:* keys ─────────────────────

    async def set_order_mode(self, mode: str) -> None:
        """Set order entry mode: DIRECT (Mode A) or NESTED (Mode B)."""
        if mode not in ("DIRECT", "NESTED"):
            raise ValueError(f"Invalid order mode: {mode!r}")
        await self._client.set("order:mode", mode)

    async def get_order_mode(self) -> Optional[str]:
        """Return current order mode: DIRECT, NESTED, or None."""
        return await self._client.get("order:mode")

    async def set_draw_on_liquidity_target(
        self, level: float, direction: str, epoch: int
    ) -> None:
        """Store draw on liquidity target at order placement (Condition 8)."""
        import json
        payload = json.dumps({"level": level, "direction": direction, "epoch": epoch})
        await self._client.set("order:draw_on_liquidity_target", payload)

    async def get_draw_on_liquidity_target(self) -> Optional[dict]:
        """Return draw on liquidity target dict or None."""
        import json
        val = await self._client.get("order:draw_on_liquidity_target")
        return json.loads(val) if val else None

    async def set_progress_marker(self, price: float) -> None:
        """Update Distribution Progress Marker."""
        await self._client.set("order:progress_marker", str(price))

    async def get_progress_marker(self) -> Optional[float]:
        """Return current Distribution Progress Marker or None."""
        val = await self._client.get("order:progress_marker")
        return float(val) if val else None

    async def increment_stall_count(self) -> int:
        """Atomically increment Distribution Stall counter. Returns new value."""
        return await self._client.incr("order:stall_count")

    async def get_stall_count(self) -> int:
        """Return current stall count (0, 1, or 2)."""
        val = await self._client.get("order:stall_count")
        return int(val) if val else 0

    async def reset_stall_count(self) -> None:
        """Reset stall count to 0 when new progress marker confirmed."""
        await self._client.set("order:stall_count", "0")

    async def set_mode_b_internal_ssl(self, level: float) -> None:
        """Mode B: store internal equal low detected inside OTE zone."""
        await self._client.set("order:internal_ssl", str(level))

    async def set_mode_b_internal_bsl(self, level: float) -> None:
        """Mode B: store internal equal high detected inside OTE zone."""
        await self._client.set("order:internal_bsl", str(level))

    async def set_mode_b_internal_sweep(self, confirmed: bool) -> None:
        """Mode B: mark internal liquidity sweep confirmed inside OTE zone."""
        await self._client.set("order:internal_sweep", "TRUE" if confirmed else "FALSE")

    async def get_mode_b_internal_sweep(self) -> bool:
        """Return True if Mode B internal sweep is confirmed."""
        val = await self._client.get("order:internal_sweep")
        return val == "TRUE"

    async def set_mode_b_nested_choch(self, confirmed: bool) -> None:
        """Mode B: mark micro-CHoCH confirmed in trade direction after internal sweep."""
        await self._client.set("order:nested_choch", "TRUE" if confirmed else "FALSE")

    async def get_mode_b_nested_choch(self) -> bool:
        """Return True if Mode B nested CHoCH is confirmed."""
        val = await self._client.get("order:nested_choch")
        return val == "TRUE"

    async def clear_order_context(self) -> None:
        """
        Clear all order:* keys on return to SCANNING.
        Blueprint Section 5.4: called by state machine on every invalidation.
        v4.3: added order:h1_fvg, order:price_inside_fvg, order:entry_context.
        """
        order_keys = [
            "order:mode", "order:draw_on_liquidity_target",
            "order:progress_marker", "order:stall_count",
            "order:internal_ssl", "order:internal_bsl",
            "order:internal_sweep", "order:nested_choch",
            "order:h1_fvg",            # v4.3 — active H1 Fresh FVG context
            "order:price_inside_fvg",  # v4.3 — price position flag
            "order:entry_context",     # v4.3 — M5 CHoCH entry decision
        ]
        await self._client.delete(*order_keys)
        self._log.info("order_context_cleared")

    # ── H1 FVG context — v4.3 (Blueprint Section 5.4) ────────────────────────
    # Stores the FRESH H1 FVG identified in Step 8 across multiple candle closes.
    # Lives in Redis so the context survives between asyncio candle-close calls
    # while the state machine sits in AWAITING_RETRACEMENT.

    async def set_h1_fvg_context(
        self,
        top:          float,
        bottom:       float,
        origin_epoch: int,
        tp1:          float = 0.0,
        tp2:          float = 0.0,
    ) -> None:
        """
        Store the active H1 Fresh FVG from Step 8 v4.3.

        Persists across candle closes while in AWAITING_RETRACEMENT.
        Cleared automatically by clear_order_context() on every invalidation
        and by clear_h1_fvg_context() when the zone is specifically violated.

        Fields stored:
            top, bottom, midpoint — zone boundaries
            origin_epoch          — H1 candle where the FVG was formed
            tp1                   — TP1 price (M5 FVG in OTE band), 0 if not yet set
            tp2                   — TP2 price (H4 liquidity target), 0 if not yet set
            status                — always "FRESH" at storage time
        """
        import json
        payload = json.dumps({
            "top":          top,
            "bottom":       bottom,
            "midpoint":     (top + bottom) / 2.0,
            "origin_epoch": origin_epoch,
            "tp1":          tp1,
            "tp2":          tp2,
            "status":       "FRESH",
        })
        await self._client.set("order:h1_fvg", payload)
        self._log.info(
            "h1_fvg_context_set",
            top=round(top, 4),
            bottom=round(bottom, 4),
            origin_epoch=origin_epoch,
        )

    async def get_h1_fvg_context(self) -> dict | None:
        """
        Return stored H1 FVG dict or None if Step 8 has not fired yet.

        Keys: top, bottom, midpoint, origin_epoch, tp1, tp2, status.
        Returns None if key does not exist (Step 8 not yet complete).
        """
        import json
        val = await self._client.get("order:h1_fvg")
        if val is None:
            return None
        try:
            return json.loads(val)
        except Exception:
            return None

    async def clear_h1_fvg_context(self) -> None:
        """
        Clear H1 FVG context when the zone is invalidated or mitigated.

        Called by the state machine when:
          - H1 FVG far boundary is breached (ZONE_INVALID)
          - Entry timeout fires (price never entered the zone)
          - _reset_to_scanning() runs (all 8 hard structural conditions)
        clear_order_context() also deletes this key as part of full reset.
        """
        await self._client.delete("order:h1_fvg")
        self._log.info("h1_fvg_context_cleared")

    async def set_price_inside_fvg(self, inside: bool) -> None:
        """
        Track whether the current price is inside the H1 FVG zone.

        Updated on every 5m candle close and on every tick while in
        AWAITING_RETRACEMENT state. Used by the state machine Sub-phase B
        to know when to start monitoring for an M5 CHoCH entry trigger.

        Args:
            inside: True if current price is between fvg_bot and fvg_top.
        """
        await self._client.set(
            "order:price_inside_fvg", "TRUE" if inside else "FALSE"
        )

    async def get_price_inside_fvg(self) -> bool:
        """
        Return True if the current price is inside the H1 FVG zone.

        Returns False if key does not exist (default — price not yet inside).
        """
        val = await self._client.get("order:price_inside_fvg")
        return val == "TRUE"
