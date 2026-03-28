"""
Project path: src/persistence/emit_event.py

Dual-Write Event Emitter
=========================
Blueprint Section 15.2 — Month 5: State Machine + Redis

Every critical state-change event is written in this order:
  Layer 1 — Disk event log FIRST (survives all infrastructure failures)
  Layer 2 — Redis Stream + Redis state key simultaneously via asyncio.gather

Blueprint Section 15.2 pseudocode:
  async def emit_event(event_type, payload):
    event = {id, type, payload, timestamp}
    # Layer 1 — write to disk FIRST
    with open(DISK_EVENT_LOG, "a") as f:
        f.write(json.dumps(event) + "\\n")
    # Layer 2 — Redis Stream + Redis state simultaneously
    await asyncio.gather(
        redis.xadd("r75:events", event),
        redis.set(redis_key, payload_value)
    )

Critical events that must use emit_event (Section 15.5):
  sweep_confirmed    — Step 6 of entry sequence
  choch_confirmed    — Step 7, PO3 phase transition
  fill_confirmed     — trade journal entry
  circuit_breaker    — daily loss / drawdown halt
  po3_phase_change   — PO3 phase transitions must be durable
  state_transition   — every state machine state change

Non-critical events use structlog only (no stream, no disk journal):
  htf_update         — bias recalculated; retries on next candle
  zone_touched       — next tick re-evaluates

Usage:
    emitter = EventEmitter(redis_client=rc, log_path="logs/bot_events.log")
    await emitter.emit("sweep_confirmed", {
        "level": 1500.0, "direction": "BULLISH", "epoch": 1700000000
    })
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import TYPE_CHECKING

import structlog

from src.state.redis_client import (
    RedisClient,
    STREAM_MASTER,
    STREAM_SWEEP,
    STREAM_CHOCH,
    STREAM_FILL,
    STREAM_CIRCUIT,
    STREAM_PO3,
)

if TYPE_CHECKING:
    from src.persistence.postgres_store import PostgresStore

log = structlog.get_logger()

# ── Event type constants ────────────────────────────────────────────────────────

EV_SWEEP_CONFIRMED   = "sweep_confirmed"
EV_CHOCH_CONFIRMED   = "choch_confirmed"
EV_FILL_CONFIRMED    = "fill_confirmed"
EV_CIRCUIT_BREAKER   = "circuit_breaker"
EV_PO3_PHASE_CHANGE  = "po3_phase_change"
EV_STATE_TRANSITION  = "state_transition"
EV_ZONE_ARCHIVED     = "zone_archived"
EV_INVALIDATION      = "invalidation"
EV_TRADE_CLOSED      = "trade_closed"

# Map event type → dedicated Redis Stream channel
# Events not in this map are written to master stream only
_STREAM_MAP = {
    EV_SWEEP_CONFIRMED:  STREAM_SWEEP,
    EV_CHOCH_CONFIRMED:  STREAM_CHOCH,
    EV_FILL_CONFIRMED:   STREAM_FILL,
    EV_CIRCUIT_BREAKER:  STREAM_CIRCUIT,
    EV_PO3_PHASE_CHANGE: STREAM_PO3,
}


class EventEmitter:
    """
    Dual-write event emitter: disk log first, then Redis Stream.

    Blueprint Section 15.2:
      The bot never writes directly to PostgreSQL during live operation.
      It writes to Redis (fast decisions) and to the Redis Stream and disk log
      (for durability). PostgreSQL is populated by the PG Writer Service.

    Usage:
        emitter = EventEmitter(rc, log_path="logs/bot_events.log")
        await emitter.emit("sweep_confirmed", {...})
    """

    def __init__(
        self,
        redis_client: RedisClient,
        log_path: str = "logs/bot_events.log",
        pg_store: PostgresStore | None = None,
        persistence_mode: str = "shadow",
    ):
        self._rc       = redis_client
        self._log_path = log_path
        self._pg_store = pg_store
        self._persistence_mode = (persistence_mode or "shadow").strip().lower()
        self._log      = log.bind(component="event_emitter")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)

    async def emit(self, event_type: str, payload: dict) -> str:
        """
        Emit a critical state-change event.

        Execution order (Section 15.2):
          1. Write to disk log synchronously (survives all failures)
          2. Publish to master stream r75:events  ┐ simultaneously
          3. Publish to dedicated stream if mapped ┘ via asyncio.gather

        Args:
            event_type : one of the EV_* constants or any string label
            payload    : dict — all fields must be JSON-serialisable

        Returns:
            event_id string (UUID).
        """
        event_id = str(uuid.uuid4())
        event_ts_ms = int(time.time() * 1000)
        event    = {
            "id":        event_id,
            "type":      event_type,
            "payload":   payload,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ts_ms":     event_ts_ms,
        }

        # ── Layer 1: disk FIRST (synchronous write, survives Redis outage) ─────
        self._write_disk(event)

        # ── Layer 2: Redis Stream(s) ───────────────────────────────────────────
        fields = {
            "event_type": event_type,
            "payload":    json.dumps(payload),
            "event_id":   event_id,
            "ts":         str(int(time.time() * 1000)),
        }

        coros = [self._rc.client.xadd(STREAM_MASTER, fields)]

        # If this event type has a dedicated stream channel, publish there too
        if event_type in _STREAM_MAP:
            coros.append(self._rc.client.xadd(_STREAM_MAP[event_type], fields))

        redis_error: Exception | None = None
        try:
            await asyncio.gather(*coros)
            self._log.info(
                "event_emitted",
                event_type=event_type,
                event_id=event_id,
                write_path="redis_stream",
            )
            return event_id
        except Exception as exc:
            redis_error = exc
            self._log.warning(
                "event_emit_redis_failed",
                event_type=event_type,
                event_id=event_id,
                error=str(exc),
            )

        if self._should_write_pg_fallback():
            try:
                await self._pg_store.persist_event(
                    event_id=event_id,
                    event_type=event_type,
                    payload=event,
                    event_ts_ms=event_ts_ms,
                    stream_name=STREAM_MASTER,
                    source="postgres_fallback",
                    redis_msg_id=None,
                )
                self._log.info(
                    "event_emitted_pg_fallback",
                    event_type=event_type,
                    event_id=event_id,
                )
                return event_id
            except Exception as pg_exc:
                self._log.error(
                    "event_emit_pg_fallback_failed",
                    event_type=event_type,
                    event_id=event_id,
                    error=str(pg_exc),
                )
                raise RuntimeError(
                    f"event emit failed for {event_type} ({event_id}): "
                    f"redis={redis_error} pg={pg_exc}"
                ) from pg_exc

        if redis_error is not None:
            raise redis_error
        return event_id

    def _should_write_pg_fallback(self) -> bool:
        return (
            self._persistence_mode in {"shadow", "active"}
            and self._pg_store is not None
        )

    def _write_disk(self, event: dict) -> None:
        """
        Write event to disk log synchronously.
        Blueprint Section 15.2: disk write happens FIRST before any Redis write.
        Disk log is the ultimate fallback — survives Redis crash, process crash.
        """
        try:
            line = json.dumps(event, default=str) + "\n"
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError as exc:
            # Log the disk write failure but do not halt — Redis is the primary
            # state store during live operation. Disk log is the fallback.
            self._log.error("disk_event_log_write_failed", error=str(exc))

    # ── Convenience emitters for common events ─────────────────────────────────

    async def emit_sweep(
        self, level: float, direction: str, epoch: int, accum_high: float, accum_low: float
    ) -> str:
        """Emit sweep_confirmed event (Section 15.5 — cannot miss)."""
        return await self.emit(EV_SWEEP_CONFIRMED, {
            "level":      level,
            "direction":  direction,
            "epoch":      epoch,
            "accum_high": accum_high,
            "accum_low":  accum_low,
        })

    async def emit_choch(
        self, close: float, direction: str, epoch: int, sweep_extreme: float
    ) -> str:
        """Emit choch_confirmed event (Section 15.5 — cannot miss)."""
        return await self.emit(EV_CHOCH_CONFIRMED, {
            "close":         close,
            "direction":     direction,
            "epoch":         epoch,
            "sweep_extreme": sweep_extreme,
        })

    async def emit_po3_phase(self, phase: str, reason: str) -> str:
        """Emit po3_phase_change event (Section 15.5 — cannot miss)."""
        return await self.emit(EV_PO3_PHASE_CHANGE, {
            "phase":  phase,
            "reason": reason,
            "ts":     int(time.time()),
        })

    async def emit_state_transition(
        self, from_state: str, to_state: str, reason: str
    ) -> str:
        """Emit state_transition event for every state machine change."""
        return await self.emit(EV_STATE_TRANSITION, {
            "from":   from_state,
            "to":     to_state,
            "reason": reason,
            "ts":     int(time.time()),
        })

    async def emit_circuit_breaker(self, trigger: str, value: float) -> str:
        """Emit circuit_breaker event (Section 15.5 — cannot miss)."""
        return await self.emit(EV_CIRCUIT_BREAKER, {
            "trigger": trigger,  # "daily_loss" or "max_drawdown"
            "value":   value,
            "ts":      int(time.time()),
        })

    async def emit_invalidation(
        self, state: str, reason: str, epoch: int
    ) -> str:
        """Emit invalidation event when returning to SCANNING."""
        return await self.emit(EV_INVALIDATION, {
            "from_state": state,
            "reason":     reason,
            "epoch":      epoch,
            "ts":         int(time.time()),
        })
