"""
Project path: src/persistence/postgres_store.py

Async PostgreSQL persistence store for normalized runtime durability.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse, urlunparse

import asyncpg
import structlog

from src.persistence.candle_history import normalize_timeframe, timeframe_seconds
from src.persistence.migrations import MigrationRunner


log = structlog.get_logger()

WAREHOUSE_TABLE_BY_TF = {
    "D": "warehouse_candles_d1",
    "H4": "warehouse_candles_h4",
    "H1": "warehouse_candles_h1",
    "M15": "warehouse_candles_m15",
    "M5": "warehouse_candles_m5",
    "M1": "warehouse_candles_m1",
}

DEFAULT_MODELS = {
    "A": "Pre-sweep confluence entry model",
    "B": "Sweep plus CHoCH confirmation model",
}

DEFAULT_DETECTORS = {
    "structure": "Market structure bias and swing detection",
    "liquidity": "Liquidity pool discovery",
    "sweep": "Liquidity sweep detection",
    "imbalance": "Fair value gap / imbalance detection",
    "order_block": "Order block detection",
    "draw_on_liquidity": "Draw-on-liquidity state",
    "confluence": "Cross-detector confluence scoring",
    "runtime": "Runtime state snapshots",
    "execution": "Execution/order lifecycle telemetry",
}

DEFAULT_DATA_SOURCES = {
    "system": ("system", "Internal application writes"),
    "deriv_api": ("broker_api", "Historical candle extraction from Deriv"),
    "deriv_websocket": ("broker_websocket", "Live websocket candle stream from Deriv"),
    "historical_replay": ("replay", "Historical replay pipeline output"),
    "live_detection": ("strategy", "Live detector output before broker execution"),
    "live_execution": ("broker_execution", "Live broker execution output"),
    "redis_stream": ("queue", "Redis stream durability path"),
    "disk_log": ("disk", "Disk-backed event fallback log"),
    "csv_import": ("file", "CSV-based research import"),
}


class PostgresStore:
    """Durable normalized persistence layer for candles, events, replay, and trades."""

    def __init__(
        self,
        dsn: str,
        schema_path: str | Path | None = None,
        min_size: int = 1,
        max_size: int = 5,
        migrations_dir: str | Path | None = None,
    ) -> None:
        self._dsn = dsn
        self._schema_path = Path(schema_path or "src/persistence/schema.sql")
        self._migrations_dir = Path(migrations_dir or "src/persistence/migrations")
        self._min_size = int(min_size)
        self._max_size = int(max_size)
        self._command_timeout = float(os.getenv("POSTGRES_COMMAND_TIMEOUT_SEC", "30"))
        self._pool: Optional[asyncpg.Pool] = None
        self._log = log.bind(component="postgres_store")
        self._cache: dict[tuple[str, str], int] = {}
        self._default_strategy_code: str | None = None
        self._default_symbol: str | None = None
        self._default_broker_login_id: str | None = None
        self._default_deployment_id: int | None = None
        self._default_account_type: str | None = None
        self._default_currency: str | None = None

    async def connect(self) -> None:
        if self._pool is not None:
            return
        max_attempts = max(1, int(os.getenv("POSTGRES_CONNECT_RETRIES", "5")))
        base_delay = max(1.0, float(os.getenv("POSTGRES_CONNECT_BACKOFF_SEC", "2")))
        for attempt in range(1, max_attempts + 1):
            try:
                self._pool = await self._create_pool(self._dsn)
                self._log.info("postgres_connected", attempts=attempt)
                return
            except Exception as exc:
                if not self._is_missing_database_error(exc):
                    self._log.warning(
                        "postgres_connect_attempt_failed",
                        attempt=attempt,
                        error=str(exc),
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(base_delay * attempt + random.uniform(0.0, 0.5))
                    else:
                        raise
                else:
                    break

        target_db = self._database_from_dsn(self._dsn)
        if target_db in {"", "postgres", "template1"}:
            raise RuntimeError(
                f"Target database is missing and cannot be auto-created: {target_db!r}"
            )

        await self._create_database_if_missing(target_db)
        self._pool = await self._create_pool(self._dsn)
        self._log.info("postgres_connected", created_database=target_db)

    async def close(self) -> None:
        if self._pool is None:
            return
        await self._pool.close()
        self._pool = None
        self._log.info("postgres_closed")

    async def ensure_schema(self) -> None:
        pool = self._require_pool()
        runner = MigrationRunner(self._migrations_dir)
        async with pool.acquire() as conn:
            applied = await runner.apply(conn)
        self._log.info(
            "postgres_schema_ready",
            migrations_dir=str(self._migrations_dir),
            applied=len(applied),
        )

    async def bootstrap_metadata(
        self,
        *,
        symbol: str,
        strategy_code: str,
        account_login_id: str | None = None,
        account_type: str | None = None,
        currency: str | None = None,
        deployment_key: str | None = None,
    ) -> dict[str, Any]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                instrument_id = await self._ensure_instrument(conn, symbol)
                strategy_id = await self._ensure_strategy(conn, strategy_code)
                for timeframe in WAREHOUSE_TABLE_BY_TF:
                    await self._ensure_timeframe(conn, timeframe)
                for model_code, description in DEFAULT_MODELS.items():
                    await self._ensure_model(conn, strategy_id, model_code, description)
                for detector_code, description in DEFAULT_DETECTORS.items():
                    await self._ensure_detector(conn, detector_code, description)
                for source_code, source_meta in DEFAULT_DATA_SOURCES.items():
                    await self._ensure_source(conn, source_code, source_meta[0], source_meta[1])
                broker_account_id = None
                if account_login_id:
                    broker_account_id = await self._ensure_broker_account(
                        conn,
                        broker_name="deriv",
                        login_id=account_login_id,
                        environment=account_type,
                        currency=currency,
                        account_group=account_type,
                    )
                deployment_key = (
                    deployment_key
                    or f"{strategy_code}:{symbol}:{int(time.time())}"
                )
                deployment_metadata = {"symbol": symbol}
                if account_login_id:
                    deployment_metadata["broker_login_id"] = account_login_id
                if account_type:
                    deployment_metadata["account_type"] = account_type
                if currency:
                    deployment_metadata["currency"] = currency
                deployment_id = await self._ensure_deployment(
                    conn,
                    deployment_key=deployment_key,
                    strategy_id=strategy_id,
                    broker_account_id=broker_account_id,
                    environment=account_type,
                    metadata=deployment_metadata,
                )
                if broker_account_id is not None:
                    await self._backfill_broker_account_references(
                        conn,
                        strategy_id=strategy_id,
                        instrument_id=instrument_id,
                        broker_account_id=broker_account_id,
                        deployment_id=deployment_id,
                    )
        self._default_symbol = symbol
        self._default_strategy_code = strategy_code
        self._default_broker_login_id = account_login_id or self._default_broker_login_id
        self._default_deployment_id = deployment_id
        self._default_account_type = account_type or self._default_account_type
        self._default_currency = currency or self._default_currency
        return {
            "instrument_id": instrument_id,
            "strategy_id": strategy_id,
            "broker_account_id": broker_account_id,
            "deployment_id": deployment_id,
            "symbol": symbol,
            "strategy_code": strategy_code,
        }

    async def persist_event(
        self,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
        event_ts_ms: int | None = None,
        stream_name: str | None = None,
        source: str = "unknown",
        redis_msg_id: str | None = None,
        mode: str = "live_detection",
        strategy_code: str | None = None,
        symbol: str | None = None,
        timeframe: str | None = None,
        detector_code: str | None = None,
    ) -> None:
        pool = self._require_pool()
        ts_ms = int(event_ts_ms or int(time.time() * 1000))
        payload_json = json.dumps(payload, default=str)
        async with pool.acquire() as conn:
            strategy_id = None
            instrument_id = None
            timeframe_id = None
            detector_id = None
            source_id = await self._ensure_source(
                conn,
                self._normalize_source_code(source),
                source_kind=self._infer_source_kind(source),
                description=f"Auto-created source for {source}",
            )
            resolved_strategy = strategy_code or payload.get("strategy_id") or self._default_strategy_code
            resolved_symbol = symbol or payload.get("symbol") or self._default_symbol
            resolved_timeframe = timeframe or payload.get("timeframe")
            if resolved_strategy:
                strategy_id = await self._ensure_strategy(conn, str(resolved_strategy))
            if resolved_symbol:
                instrument_id = await self._ensure_instrument(conn, str(resolved_symbol))
            if resolved_timeframe:
                timeframe_id = await self._ensure_timeframe(conn, str(resolved_timeframe))
            resolved_detector = detector_code or self._infer_detector_from_event_type(event_type)
            if resolved_detector:
                detector_id = await self._ensure_detector(conn, resolved_detector)
            await conn.execute(
                """
                INSERT INTO persisted_events (
                    event_id, event_type, strategy_id, instrument_id, timeframe_id,
                    detector_id, source_id, mode, event_time, stream_name,
                    redis_msg_id, payload
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb)
                ON CONFLICT (event_id)
                DO UPDATE SET
                    event_type = EXCLUDED.event_type,
                    strategy_id = COALESCE(EXCLUDED.strategy_id, persisted_events.strategy_id),
                    instrument_id = COALESCE(EXCLUDED.instrument_id, persisted_events.instrument_id),
                    timeframe_id = COALESCE(EXCLUDED.timeframe_id, persisted_events.timeframe_id),
                    detector_id = COALESCE(EXCLUDED.detector_id, persisted_events.detector_id),
                    source_id = EXCLUDED.source_id,
                    mode = EXCLUDED.mode,
                    event_time = EXCLUDED.event_time,
                    stream_name = EXCLUDED.stream_name,
                    redis_msg_id = EXCLUDED.redis_msg_id,
                    payload = EXCLUDED.payload
                """,
                event_id,
                event_type,
                strategy_id,
                instrument_id,
                timeframe_id,
                detector_id,
                source_id,
                mode,
                self._ms_to_datetime(ts_ms),
                stream_name,
                redis_msg_id,
                payload_json,
            )

    async def persist_event_batch(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                for event in events:
                    event_id = str(event.get("event_id"))
                    event_type = str(event.get("event_type") or "unknown")
                    payload = event.get("payload") or {}
                    ts_ms = int(event.get("event_ts_ms") or int(time.time() * 1000))
                    payload_json = json.dumps(payload, default=str)
                    stream_name = event.get("stream_name")
                    source = event.get("source", "unknown")
                    redis_msg_id = event.get("redis_msg_id")
                    mode = event.get("mode", "live_detection")
                    strategy_code = event.get("strategy_code")
                    symbol = event.get("symbol")
                    timeframe = event.get("timeframe")
                    detector_code = event.get("detector_code")

                    strategy_id = None
                    instrument_id = None
                    timeframe_id = None
                    detector_id = None
                    source_id = await self._ensure_source(
                        conn,
                        self._normalize_source_code(source),
                        source_kind=self._infer_source_kind(source),
                        description=f"Auto-created source for {source}",
                    )
                    resolved_strategy = strategy_code or payload.get("strategy_id") or self._default_strategy_code
                    resolved_symbol = symbol or payload.get("symbol") or self._default_symbol
                    resolved_timeframe = timeframe or payload.get("timeframe")
                    if resolved_strategy:
                        strategy_id = await self._ensure_strategy(conn, str(resolved_strategy))
                    if resolved_symbol:
                        instrument_id = await self._ensure_instrument(conn, str(resolved_symbol))
                    if resolved_timeframe:
                        timeframe_id = await self._ensure_timeframe(conn, str(resolved_timeframe))
                    resolved_detector = detector_code or self._infer_detector_from_event_type(event_type)
                    if resolved_detector:
                        detector_id = await self._ensure_detector(conn, resolved_detector)
                    await conn.execute(
                        """
                        INSERT INTO persisted_events (
                            event_id, event_type, strategy_id, instrument_id, timeframe_id,
                            detector_id, source_id, mode, event_time, stream_name,
                            redis_msg_id, payload
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb)
                        ON CONFLICT (event_id)
                        DO UPDATE SET
                            event_type = EXCLUDED.event_type,
                            strategy_id = COALESCE(EXCLUDED.strategy_id, persisted_events.strategy_id),
                            instrument_id = COALESCE(EXCLUDED.instrument_id, persisted_events.instrument_id),
                            timeframe_id = COALESCE(EXCLUDED.timeframe_id, persisted_events.timeframe_id),
                            detector_id = COALESCE(EXCLUDED.detector_id, persisted_events.detector_id),
                            source_id = EXCLUDED.source_id,
                            mode = EXCLUDED.mode,
                            event_time = EXCLUDED.event_time,
                            stream_name = EXCLUDED.stream_name,
                            redis_msg_id = EXCLUDED.redis_msg_id,
                            payload = EXCLUDED.payload
                        """,
                        event_id,
                        event_type,
                        strategy_id,
                        instrument_id,
                        timeframe_id,
                        detector_id,
                        source_id,
                        mode,
                        self._ms_to_datetime(ts_ms),
                        stream_name,
                        redis_msg_id,
                        payload_json,
                    )

    async def upsert_runtime_state(
        self,
        strategy_id: str,
        payload: dict[str, Any],
        updated_ms: int | None = None,
        mode: str = "live_detection",
        symbol: str | None = None,
        broker_login_id: str | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        payload_json = json.dumps(payload, default=str)
        ts_ms = int(updated_ms or int(time.time() * 1000))
        async with self._connection(conn) as active_conn:
            strategy_fk = await self._ensure_strategy(active_conn, strategy_id)
            instrument_fk = None
            if symbol or self._default_symbol:
                instrument_fk = await self._ensure_instrument(
                    active_conn, symbol or self._default_symbol or ""
                )
            broker_fk = None
            login_id = broker_login_id or self._default_broker_login_id
            if login_id:
                broker_fk = await self._ensure_broker_account(
                    active_conn,
                    broker_name="deriv",
                    login_id=login_id,
                    environment=None,
                    currency=None,
                    account_group=None,
                )
            await active_conn.execute(
                """
                INSERT INTO strategy_runtime_snapshots (
                    strategy_id, deployment_id, broker_account_id, instrument_id,
                    mode, snapshot_time, balance, initial_balance,
                    open_trades_count, pending_sweeps_count, payload
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)
                ON CONFLICT (strategy_id, mode, snapshot_time)
                DO UPDATE SET
                    deployment_id = EXCLUDED.deployment_id,
                    broker_account_id = EXCLUDED.broker_account_id,
                    instrument_id = EXCLUDED.instrument_id,
                    balance = EXCLUDED.balance,
                    initial_balance = EXCLUDED.initial_balance,
                    open_trades_count = EXCLUDED.open_trades_count,
                    pending_sweeps_count = EXCLUDED.pending_sweeps_count,
                    payload = EXCLUDED.payload
                """,
                strategy_fk,
                self._default_deployment_id,
                broker_fk,
                instrument_fk,
                mode,
                self._ms_to_datetime(ts_ms),
                self._float_or_none(payload.get("balance")),
                self._float_or_none(payload.get("initial_balance")),
                int(payload.get("open_trades", 0) or 0),
                int(payload.get("pending_sweeps", 0) or 0),
                payload_json,
            )

    async def get_runtime_state(
        self,
        strategy_id: str,
        modes: tuple[str, ...] = ("live_detection", "live_execution"),
    ) -> dict[str, Any] | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            strategy_fk = await self._ensure_strategy(conn, strategy_id)
            row = await conn.fetchrow(
                """
                SELECT payload, snapshot_time
                FROM strategy_runtime_snapshots
                WHERE strategy_id = $1
                  AND mode = ANY($2::text[])
                ORDER BY snapshot_time DESC, snapshot_id DESC
                LIMIT 1
                """,
                strategy_fk,
                list(modes),
            )
        if not row:
            return None
        payload = row["payload"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload["updated_ms"] = self._datetime_to_ms(row["snapshot_time"])
        return payload
    async def upsert_trade_open(
        self,
        signal_id: str,
        model: str,
        direction: str,
        entry_ts_ms: int,
        entry_price: float,
        contract_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        *,
        mode: str = "live_detection",
        strategy_id: str | None = None,
        symbol: str | None = None,
        source: str = "system",
        broker_login_id: str | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        metadata_json = json.dumps(metadata or {}, default=str)
        async with self._connection(conn) as active_conn:
            strategy_fk = await self._ensure_strategy(
                active_conn,
                strategy_id or self._default_strategy_code or "main_strategy_live",
            )
            model_fk = await self._ensure_model(active_conn, strategy_fk, model)
            instrument_fk = None
            if symbol or self._default_symbol:
                instrument_fk = await self._ensure_instrument(
                    active_conn, symbol or self._default_symbol or ""
                )
            broker_fk = None
            login_id = broker_login_id or self._default_broker_login_id
            if login_id:
                broker_fk = await self._ensure_broker_account(
                    active_conn,
                    broker_name="deriv",
                    login_id=login_id,
                    environment=None,
                    currency=None,
                    account_group=None,
                )
            source_id = await self._ensure_source(
                active_conn,
                self._normalize_source_code(source),
                source_kind=self._infer_source_kind(source),
                description=f"Auto-created source for {source}",
            )
            await active_conn.execute(
                """
                INSERT INTO strategy_positions (
                    signal_id, strategy_id, model_id, instrument_id, broker_account_id,
                    source_id, mode, direction, status, entry_time, entry_price,
                    contract_id, metadata
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'ACTIVE', $9, $10, $11, $12::jsonb)
                ON CONFLICT (signal_id)
                DO UPDATE SET
                    strategy_id = EXCLUDED.strategy_id,
                    model_id = EXCLUDED.model_id,
                    instrument_id = EXCLUDED.instrument_id,
                    broker_account_id = EXCLUDED.broker_account_id,
                    source_id = EXCLUDED.source_id,
                    mode = EXCLUDED.mode,
                    direction = EXCLUDED.direction,
                    status = 'ACTIVE',
                    entry_time = EXCLUDED.entry_time,
                    entry_price = EXCLUDED.entry_price,
                    contract_id = EXCLUDED.contract_id,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
                """,
                signal_id,
                strategy_fk,
                model_fk,
                instrument_fk,
                broker_fk,
                source_id,
                mode,
                direction,
                self._ms_to_datetime(entry_ts_ms),
                float(entry_price),
                contract_id,
                metadata_json,
            )
            await self._insert_trade_lifecycle_event(
                active_conn,
                signal_id=signal_id,
                strategy_fk=strategy_fk,
                model_fk=model_fk,
                instrument_fk=instrument_fk,
                source_id=source_id,
                mode=mode,
                event_type="OPENED",
                event_time_ms=entry_ts_ms,
                status="ACTIVE",
                payload=metadata or {},
            )

    async def close_trade(
        self,
        signal_id: str,
        status: str,
        exit_ts_ms: int,
        exit_price: float,
        pnl_cash: float,
        contract_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        *,
        mode: str | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        metadata_json = json.dumps(metadata or {}, default=str)
        async with self._connection(conn) as active_conn:
            row = await active_conn.fetchrow(
                """
                SELECT signal_id, strategy_id, model_id, instrument_id, source_id, mode
                FROM strategy_positions
                WHERE signal_id = $1
                """,
                signal_id,
            )
            if not row:
                return
            resolved_mode = mode or str(row["mode"])
            await active_conn.execute(
                """
                UPDATE strategy_positions
                SET
                    status = $2,
                    exit_time = $3,
                    exit_price = $4,
                    pnl_cash = $5,
                    contract_id = COALESCE($6, contract_id),
                    metadata = CASE
                        WHEN metadata IS NULL THEN $7::jsonb
                        ELSE metadata || $7::jsonb
                    END,
                    mode = $8,
                    updated_at = NOW()
                WHERE signal_id = $1
                """,
                signal_id,
                status,
                self._ms_to_datetime(exit_ts_ms),
                float(exit_price),
                float(pnl_cash),
                contract_id,
                metadata_json,
                resolved_mode,
            )
            await self._insert_trade_lifecycle_event(
                active_conn,
                signal_id=signal_id,
                strategy_fk=int(row["strategy_id"]),
                model_fk=int(row["model_id"]) if row["model_id"] is not None else None,
                instrument_fk=int(row["instrument_id"]) if row["instrument_id"] is not None else None,
                source_id=int(row["source_id"]) if row["source_id"] is not None else None,
                mode=resolved_mode,
                event_type="CLOSED",
                event_time_ms=exit_ts_ms,
                status=status,
                payload=metadata or {},
            )

    async def list_open_trades(
        self,
        strategy_id: str | None = None,
        modes: tuple[str, ...] = ("live_detection", "live_execution"),
    ) -> list[dict[str, Any]]:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            if strategy_id:
                strategy_fk = await self._ensure_strategy(conn, strategy_id)
                rows = await conn.fetch(
                    """
                    SELECT
                        sp.signal_id,
                        sm.model_code AS model,
                        sp.direction,
                        sp.status,
                        (EXTRACT(EPOCH FROM sp.entry_time) * 1000)::BIGINT AS entry_ts_ms,
                        sp.entry_price,
                        sp.contract_id,
                        sp.metadata
                    FROM strategy_positions sp
                    LEFT JOIN strategy_models sm ON sm.model_id = sp.model_id
                    WHERE sp.status = 'ACTIVE'
                      AND sp.mode = ANY($2::text[])
                      AND sp.strategy_id = $1
                    ORDER BY sp.entry_time ASC NULLS LAST
                    """,
                    strategy_fk,
                    list(modes),
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT
                        sp.signal_id,
                        sm.model_code AS model,
                        sp.direction,
                        sp.status,
                        (EXTRACT(EPOCH FROM sp.entry_time) * 1000)::BIGINT AS entry_ts_ms,
                        sp.entry_price,
                        sp.contract_id,
                        sp.metadata
                    FROM strategy_positions sp
                    LEFT JOIN strategy_models sm ON sm.model_id = sp.model_id
                    WHERE sp.status = 'ACTIVE'
                      AND sp.mode = ANY($1::text[])
                    ORDER BY sp.entry_time ASC NULLS LAST
                    """,
                    list(modes),
                )
        result: list[dict[str, Any]] = []
        for row in rows:
            metadata = row["metadata"]
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except json.JSONDecodeError:
                    metadata = {}
            result.append(
                {
                    "signal_id": row["signal_id"],
                    "model": row["model"],
                    "direction": row["direction"],
                    "status": row["status"],
                    "entry_ts_ms": int(row["entry_ts_ms"]) if row["entry_ts_ms"] else None,
                    "entry_price": float(row["entry_price"]) if row["entry_price"] else None,
                    "contract_id": row["contract_id"],
                    "metadata": metadata if isinstance(metadata, dict) else {},
                }
            )
        return result

    async def record_signal_event(
        self,
        *,
        signal_ref: str,
        event_type: str,
        event_time_ms: int,
        model_code: str | None = None,
        timeframe: str | None = None,
        reason: str | None = None,
        payload: dict[str, Any] | None = None,
        signal_id: str | None = None,
        strategy_code: str | None = None,
        symbol: str | None = None,
        source: str = "system",
        mode: str = "live_detection",
        conn: asyncpg.Connection | None = None,
    ) -> None:
        async with self._connection(conn) as active_conn:
            strategy_fk = await self._ensure_strategy(
                active_conn,
                strategy_code or self._default_strategy_code or "main_strategy_live",
            )
            model_fk = None
            if model_code:
                model_fk = await self._ensure_model(active_conn, strategy_fk, model_code)
            instrument_fk = None
            if symbol or self._default_symbol:
                instrument_fk = await self._ensure_instrument(
                    active_conn, symbol or self._default_symbol or ""
                )
            timeframe_fk = None
            if timeframe:
                timeframe_fk = await self._ensure_timeframe(active_conn, timeframe)
            source_id = await self._ensure_source(
                active_conn,
                self._normalize_source_code(source),
                source_kind=self._infer_source_kind(source),
                description=f"Auto-created source for {source}",
            )
            await active_conn.execute(
                """
                INSERT INTO strategy_signal_events (
                    signal_ref, signal_id, strategy_id, model_id, instrument_id,
                    timeframe_id, source_id, mode, event_type, reason, event_time, payload
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb)
                ON CONFLICT (signal_ref, event_type, event_time, mode)
                DO UPDATE SET
                    signal_id = COALESCE(EXCLUDED.signal_id, strategy_signal_events.signal_id),
                    reason = EXCLUDED.reason,
                    payload = EXCLUDED.payload,
                    source_id = EXCLUDED.source_id
                """,
                signal_ref,
                signal_id,
                strategy_fk,
                model_fk,
                instrument_fk,
                timeframe_fk,
                source_id,
                mode,
                event_type,
                reason,
                self._ms_to_datetime(event_time_ms),
                json.dumps(payload or {}, default=str),
            )

    async def record_detector_observation(
        self,
        *,
        detector_code: str,
        timeframe: str,
        observation_type: str,
        observation_key: str,
        observed_time_ms: int,
        payload: dict[str, Any] | None = None,
        strategy_code: str | None = None,
        symbol: str | None = None,
        source: str = "system",
        mode: str = "live_detection",
        conn: asyncpg.Connection | None = None,
    ) -> None:
        async with self._connection(conn) as active_conn:
            detector_fk = await self._ensure_detector(active_conn, detector_code)
            strategy_fk = None
            resolved_strategy = strategy_code or self._default_strategy_code
            if resolved_strategy:
                strategy_fk = await self._ensure_strategy(active_conn, resolved_strategy)
            instrument_fk = None
            if symbol or self._default_symbol:
                instrument_fk = await self._ensure_instrument(
                    active_conn, symbol or self._default_symbol or ""
                )
            timeframe_fk = await self._ensure_timeframe(active_conn, timeframe)
            source_id = await self._ensure_source(
                active_conn,
                self._normalize_source_code(source),
                source_kind=self._infer_source_kind(source),
                description=f"Auto-created source for {source}",
            )
            await active_conn.execute(
                """
                INSERT INTO detector_state_events (
                    detector_id, strategy_id, instrument_id, timeframe_id,
                    source_id, mode, observation_type, observation_key,
                    observed_time, payload
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
                ON CONFLICT (detector_id, instrument_id, timeframe_id, mode, observation_type, observation_key)
                DO UPDATE SET
                    strategy_id = COALESCE(EXCLUDED.strategy_id, detector_state_events.strategy_id),
                    source_id = EXCLUDED.source_id,
                    observed_time = EXCLUDED.observed_time,
                    payload = EXCLUDED.payload
                """,
                detector_fk,
                strategy_fk,
                instrument_fk,
                timeframe_fk,
                source_id,
                mode,
                observation_type,
                observation_key,
                self._ms_to_datetime(observed_time_ms),
                json.dumps(payload or {}, default=str),
            )
    async def set_replay_watermark(
        self,
        *,
        strategy_code: str,
        symbol: str,
        timeframe: str,
        mode: str,
        last_replayed_ms: int | None,
        last_signal_ms: int | None = None,
        status: str = "READY",
        details: dict[str, Any] | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        async with self._connection(conn) as active_conn:
            strategy_fk = await self._ensure_strategy(active_conn, strategy_code)
            instrument_fk = await self._ensure_instrument(active_conn, symbol)
            timeframe_fk = await self._ensure_timeframe(active_conn, timeframe)
            await active_conn.execute(
                """
                INSERT INTO replay_watermarks (
                    strategy_id, instrument_id, timeframe_id, mode,
                    last_replayed_open_time, last_signal_time, status, details, updated_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, NOW())
                ON CONFLICT (strategy_id, instrument_id, timeframe_id, mode)
                DO UPDATE SET
                    last_replayed_open_time = EXCLUDED.last_replayed_open_time,
                    last_signal_time = EXCLUDED.last_signal_time,
                    status = EXCLUDED.status,
                    details = EXCLUDED.details,
                    updated_at = NOW()
                """,
                strategy_fk,
                instrument_fk,
                timeframe_fk,
                mode,
                self._ms_to_datetime(last_replayed_ms) if last_replayed_ms is not None else None,
                self._ms_to_datetime(last_signal_ms) if last_signal_ms is not None else None,
                status,
                json.dumps(details or {}, default=str),
            )

    async def replace_gap_audits(
        self,
        *,
        symbol: str,
        timeframe: str,
        mode: str,
        detected_by: str,
        rows: list[dict[str, Any]],
    ) -> None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                instrument_fk = await self._ensure_instrument(conn, symbol)
                timeframe_fk = await self._ensure_timeframe(conn, timeframe)
                await conn.execute(
                    """
                    DELETE FROM candle_gap_audits
                    WHERE instrument_id = $1
                      AND timeframe_id = $2
                      AND mode = $3
                      AND detected_by = $4
                    """,
                    instrument_fk,
                    timeframe_fk,
                    mode,
                    detected_by,
                )
                if not rows:
                    return

                payloads: list[tuple[Any, ...]] = []
                for row in rows:
                    supported_by = row.get("supported_by")
                    supported_fk = None
                    if supported_by:
                        supported_fk = await self._ensure_timeframe(conn, str(supported_by))
                    payloads.append(
                        (
                            instrument_fk,
                            timeframe_fk,
                            mode,
                            str(row["gap_kind"]),
                            str(row["gap_status"]),
                            self._ms_to_datetime(int(row["start_ms"])),
                            self._ms_to_datetime(int(row["end_ms"])),
                            int(row["gap_seconds"]),
                            supported_fk,
                            detected_by,
                            json.dumps(row.get("details") or {}, default=str),
                        )
                    )

                await conn.executemany(
                    """
                    INSERT INTO candle_gap_audits (
                        instrument_id, timeframe_id, mode, gap_kind, gap_status,
                        start_open_time, end_open_time, gap_seconds,
                        supported_by_timeframe_id, detected_by, details, updated_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, NOW())
                    """,
                    payloads,
                )

    async def get_replay_watermark(
        self,
        *,
        strategy_code: str,
        symbol: str,
        timeframe: str,
        mode: str,
    ) -> dict[str, Any] | None:
        pool = self._require_pool()
        async with pool.acquire() as conn:
            strategy_fk = await self._ensure_strategy(conn, strategy_code)
            instrument_fk = await self._ensure_instrument(conn, symbol)
            timeframe_fk = await self._ensure_timeframe(conn, timeframe)
            row = await conn.fetchrow(
                """
                SELECT last_replayed_open_time, last_signal_time, status, details, updated_at
                FROM replay_watermarks
                WHERE strategy_id = $1
                  AND instrument_id = $2
                  AND timeframe_id = $3
                  AND mode = $4
                """,
                strategy_fk,
                instrument_fk,
                timeframe_fk,
                mode,
            )
        if not row:
            return None
        details = row["details"]
        if isinstance(details, str):
            try:
                details = json.loads(details)
            except json.JSONDecodeError:
                details = {}
        return {
            "last_replayed_ms": self._datetime_to_ms(row["last_replayed_open_time"])
            if row["last_replayed_open_time"] is not None
            else None,
            "last_signal_ms": self._datetime_to_ms(row["last_signal_time"])
            if row["last_signal_time"] is not None
            else None,
            "status": row["status"],
            "details": details if isinstance(details, dict) else {},
            "updated_ms": self._datetime_to_ms(row["updated_at"]),
        }

    async def clear_mode_records(
        self,
        *,
        strategy_code: str,
        symbol: str,
        mode: str,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        async with self._connection(conn) as active_conn:
            strategy_fk = await self._ensure_strategy(active_conn, strategy_code)
            instrument_fk = await self._ensure_instrument(active_conn, symbol)
            await active_conn.execute(
                """
                DELETE FROM detector_state_events
                WHERE strategy_id = $1 AND instrument_id = $2 AND mode = $3
                """,
                strategy_fk,
                instrument_fk,
                mode,
            )
            await active_conn.execute(
                """
                DELETE FROM strategy_signal_events
                WHERE strategy_id = $1 AND instrument_id = $2 AND mode = $3
                """,
                strategy_fk,
                instrument_fk,
                mode,
            )
            await active_conn.execute(
                """
                DELETE FROM strategy_runtime_snapshots
                WHERE strategy_id = $1 AND instrument_id = $2 AND mode = $3
                """,
                strategy_fk,
                instrument_fk,
                mode,
            )
            await active_conn.execute(
                """
                DELETE FROM strategy_positions
                WHERE strategy_id = $1 AND instrument_id = $2 AND mode = $3
                """,
                strategy_fk,
                instrument_fk,
                mode,
            )

    async def upsert_candles(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        pool = self._require_pool()
        payload_by_tf: dict[str, list[tuple[Any, ...]]] = {}
        symbols_by_tf: dict[str, set[str]] = {}
        for row in rows:
            timeframe = self._normalize_candle_timeframe(str(row["timeframe"]))
            payload_by_tf.setdefault(timeframe, []).append(
                (
                    str(row["symbol"]),
                    str(row.get("source", "unknown")),
                    int(row["open_time_ms"]),
                    float(row["open"]),
                    float(row["high"]),
                    float(row["low"]),
                    float(row["close"]),
                    float(row.get("volume", 1.0)),
                )
            )
            symbols_by_tf.setdefault(timeframe, set()).add(str(row["symbol"]))

        inserted = 0
        async with pool.acquire() as conn:
            async with conn.transaction():
                for timeframe, payload in payload_by_tf.items():
                    table = self._warehouse_table_name(timeframe)
                    transformed: list[tuple[Any, ...]] = []
                    for symbol, source_code, open_time_ms, opn, high, low, close, volume in payload:
                        instrument_id = await self._ensure_instrument(conn, symbol)
                        source_id = await self._ensure_source(
                            conn,
                            self._normalize_source_code(source_code),
                            source_kind=self._infer_source_kind(source_code),
                            description=f"Auto-created source for {source_code}",
                        )
                        transformed.append(
                            (
                                instrument_id,
                                source_id,
                                self._ms_to_datetime(open_time_ms),
                                open_time_ms,
                                opn,
                                high,
                                low,
                                close,
                                volume,
                                open_time_ms,
                            )
                        )
                    query = f"""
                        INSERT INTO {table} (
                            instrument_id, source_id, open_time, open_time_ms,
                            open, high, low, close, volume, source_open_epoch_ms
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                        ON CONFLICT (instrument_id, open_time)
                        DO UPDATE SET
                            source_id = EXCLUDED.source_id,
                            open_time_ms = EXCLUDED.open_time_ms,
                            open = EXCLUDED.open,
                            high = EXCLUDED.high,
                            low = EXCLUDED.low,
                            close = EXCLUDED.close,
                            volume = EXCLUDED.volume,
                            source_open_epoch_ms = EXCLUDED.source_open_epoch_ms,
                            ingested_at = NOW()
                    """
                    await conn.executemany(query, transformed)
                    inserted += len(transformed)
                    for symbol in symbols_by_tf.get(timeframe, set()):
                        instrument_id = await self._ensure_instrument(conn, symbol)
                        await self._refresh_candle_coverage_watermark(conn, instrument_id, timeframe)
        return inserted

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        start_ms: int,
        end_ms: int,
    ) -> list[dict[str, Any]]:
        pool = self._require_pool()
        tf = self._normalize_candle_timeframe(timeframe)
        table = self._warehouse_table_name(tf)
        async with pool.acquire() as conn:
            instrument_id = await self._ensure_instrument(conn, symbol)
            rows = await conn.fetch(
                f"""
                SELECT
                    $1::TEXT AS symbol,
                    $2::TEXT AS timeframe,
                    wc.open_time_ms,
                    wc.open,
                    wc.high,
                    wc.low,
                    wc.close,
                    wc.volume,
                    ds.source_code AS source
                FROM {table} wc
                JOIN data_sources ds ON ds.source_id = wc.source_id
                WHERE wc.instrument_id = $3
                  AND wc.open_time >= $4
                  AND wc.open_time <= $5
                ORDER BY wc.open_time ASC
                """,
                symbol,
                tf,
                instrument_id,
                self._ms_to_datetime(start_ms),
                self._ms_to_datetime(end_ms),
            )
        return [
            {
                "symbol": row["symbol"],
                "timeframe": row["timeframe"],
                "open_time_ms": int(row["open_time_ms"]),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
                "source": row["source"],
            }
            for row in rows
        ]

    async def get_latest_candle_ts(self, symbol: str, timeframe: str) -> int | None:
        pool = self._require_pool()
        tf = self._normalize_candle_timeframe(timeframe)
        table = self._warehouse_table_name(tf)
        async with pool.acquire() as conn:
            instrument_id = await self._ensure_instrument(conn, symbol)
            row = await conn.fetchrow(
                f"""
                SELECT MAX(open_time) AS latest_time
                FROM {table}
                WHERE instrument_id = $1
                """,
                instrument_id,
            )
        if not row or row["latest_time"] is None:
            return None
        return self._datetime_to_ms(row["latest_time"])

    async def get_earliest_candle_ts(self, symbol: str, timeframe: str) -> int | None:
        pool = self._require_pool()
        tf = self._normalize_candle_timeframe(timeframe)
        table = self._warehouse_table_name(tf)
        async with pool.acquire() as conn:
            instrument_id = await self._ensure_instrument(conn, symbol)
            row = await conn.fetchrow(
                f"""
                SELECT MIN(open_time) AS earliest_time
                FROM {table}
                WHERE instrument_id = $1
                """,
                instrument_id,
            )
        if not row or row["earliest_time"] is None:
            return None
        return self._datetime_to_ms(row["earliest_time"])
    async def get_candle_coverage(
        self,
        *,
        symbol: str,
        timeframe: str,
        start_ms: int,
        end_ms: int,
        expected_step_ms: int,
    ) -> dict[str, int | None]:
        pool = self._require_pool()
        tf = self._normalize_candle_timeframe(timeframe)
        table = self._warehouse_table_name(tf)
        async with pool.acquire() as conn:
            instrument_id = await self._ensure_instrument(conn, symbol)
            row = await conn.fetchrow(
                f"""
                WITH frame AS (
                    SELECT
                        open_time,
                        LAG(open_time) OVER (ORDER BY open_time ASC) AS prev_time
                    FROM {table}
                    WHERE instrument_id = $1
                      AND open_time >= $2
                      AND open_time <= $3
                ),
                agg AS (
                    SELECT
                        COUNT(*)::BIGINT AS row_count,
                        MIN(open_time) AS min_time,
                        MAX(open_time) AS max_time
                    FROM frame
                ),
                gaps AS (
                    SELECT
                        COUNT(*) FILTER (
                            WHERE prev_time IS NOT NULL
                              AND EXTRACT(EPOCH FROM (open_time - prev_time)) * 1000 > $4
                        )::BIGINT AS gap_count,
                        MIN(prev_time) FILTER (
                            WHERE prev_time IS NOT NULL
                              AND EXTRACT(EPOCH FROM (open_time - prev_time)) * 1000 > $4
                        ) AS first_gap_prev_time,
                        MIN(open_time) FILTER (
                            WHERE prev_time IS NOT NULL
                              AND EXTRACT(EPOCH FROM (open_time - prev_time)) * 1000 > $4
                        ) AS first_gap_next_time
                    FROM frame
                )
                SELECT
                    agg.row_count,
                    agg.min_time,
                    agg.max_time,
                    gaps.gap_count,
                    gaps.first_gap_prev_time,
                    gaps.first_gap_next_time
                FROM agg, gaps
                """,
                instrument_id,
                self._ms_to_datetime(start_ms),
                self._ms_to_datetime(end_ms),
                int(expected_step_ms),
            )
        if not row:
            return {
                "row_count": 0,
                "min_ms": None,
                "max_ms": None,
                "gap_count": 0,
                "first_gap_prev_ms": None,
                "first_gap_next_ms": None,
            }
        return {
            "row_count": int(row["row_count"] or 0),
            "min_ms": self._datetime_to_ms(row["min_time"]) if row["min_time"] is not None else None,
            "max_ms": self._datetime_to_ms(row["max_time"]) if row["max_time"] is not None else None,
            "gap_count": int(row["gap_count"] or 0),
            "first_gap_prev_ms": self._datetime_to_ms(row["first_gap_prev_time"]) if row["first_gap_prev_time"] is not None else None,
            "first_gap_next_ms": self._datetime_to_ms(row["first_gap_next_time"]) if row["first_gap_next_time"] is not None else None,
        }

    async def prune_old_candles(
        self,
        symbol: str,
        timeframe: str,
        cutoff_ms: int,
    ) -> int:
        pool = self._require_pool()
        tf = self._normalize_candle_timeframe(timeframe)
        table = self._warehouse_table_name(tf)
        async with pool.acquire() as conn:
            instrument_id = await self._ensure_instrument(conn, symbol)
            result = await conn.execute(
                f"""
                DELETE FROM {table}
                WHERE instrument_id = $1
                  AND open_time < $2
                """,
                instrument_id,
                self._ms_to_datetime(cutoff_ms),
            )
            await self._refresh_candle_coverage_watermark(conn, instrument_id, tf)
        try:
            return int(str(result).split()[-1])
        except (ValueError, IndexError):
            return 0

    async def set_consumer_offset(
        self,
        consumer_name: str,
        stream_name: str,
        last_stream_id: str,
    ) -> None:
        pool = self._require_pool()
        query = """
            INSERT INTO consumer_offsets (consumer_name, stream_name, last_stream_id)
            VALUES ($1, $2, $3)
            ON CONFLICT (consumer_name, stream_name)
            DO UPDATE SET
                last_stream_id = EXCLUDED.last_stream_id,
                updated_at = NOW()
        """
        async with pool.acquire() as conn:
            await conn.execute(query, consumer_name, stream_name, last_stream_id)

    async def get_consumer_offset(
        self,
        consumer_name: str,
        stream_name: str,
        default: str = "0-0",
    ) -> str:
        pool = self._require_pool()
        query = """
            SELECT last_stream_id
            FROM consumer_offsets
            WHERE consumer_name = $1 AND stream_name = $2
        """
        async with pool.acquire() as conn:
            row = await conn.fetchrow(query, consumer_name, stream_name)
        if not row:
            return default
        return str(row["last_stream_id"])

    def _require_pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("PostgresStore is not connected. Call connect() first.")
        return self._pool

    @asynccontextmanager
    async def _connection(
        self,
        conn: asyncpg.Connection | None,
    ):
        if conn is not None:
            yield conn
            return
        pool = self._require_pool()
        async with pool.acquire() as acquired:
            yield acquired

    @staticmethod
    def _normalize_candle_timeframe(timeframe: str) -> str:
        return normalize_timeframe(timeframe)

    @staticmethod
    def _warehouse_table_name(timeframe: str) -> str:
        tf = normalize_timeframe(timeframe)
        table = WAREHOUSE_TABLE_BY_TF.get(tf)
        if table is None:
            raise ValueError(f"Unsupported candle timeframe for table mapping: {timeframe!r}")
        return table

    @staticmethod
    def _normalize_source_code(source: str) -> str:
        value = str(source or "system").strip().lower().replace("-", "_")
        if value in {"unknown", ""}:
            return "system"
        if value.startswith("deriv") and "websocket" in value:
            return "deriv_websocket"
        if value.startswith("deriv"):
            return "deriv_api"
        if value in {
            "live_detection",
            "live_execution",
            "historical_replay",
            "redis_stream",
            "disk_log",
            "csv_import",
            "system",
        }:
            return value
        return value

    @staticmethod
    def _infer_source_kind(source: str) -> str:
        value = str(source or "system").lower()
        if "websocket" in value:
            return "broker_websocket"
        if "deriv" in value or "api" in value:
            return "broker_api"
        if "redis" in value:
            return "queue"
        if "disk" in value or "log" in value:
            return "disk"
        if "replay" in value:
            return "replay"
        if "execution" in value:
            return "broker_execution"
        if "csv" in value:
            return "file"
        return "system"

    @staticmethod
    def _infer_detector_from_event_type(event_type: str) -> str | None:
        value = str(event_type or "").lower()
        if "sweep" in value:
            return "sweep"
        if "order" in value or "execution" in value or "trade_closed" in value:
            return "execution"
        if "model_a" in value or "model_b" in value or "signal" in value:
            return "confluence"
        return None

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        try:
            if value is None:
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _ms_to_datetime(value_ms: int) -> datetime:
        return datetime.fromtimestamp(int(value_ms) / 1000.0, tz=timezone.utc)

    @staticmethod
    def _datetime_to_ms(value: datetime) -> int:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)

    async def _insert_trade_lifecycle_event(
        self,
        conn: asyncpg.Connection,
        *,
        signal_id: str,
        strategy_fk: int,
        model_fk: int | None,
        instrument_fk: int | None,
        source_id: int | None,
        mode: str,
        event_type: str,
        event_time_ms: int,
        status: str | None,
        payload: dict[str, Any],
    ) -> None:
        await conn.execute(
            """
            INSERT INTO trade_lifecycle_events (
                signal_id, strategy_id, model_id, instrument_id, source_id,
                mode, event_type, event_time, status, payload
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
            """,
            signal_id,
            strategy_fk,
            model_fk,
            instrument_fk,
            source_id,
            mode,
            event_type,
            self._ms_to_datetime(event_time_ms),
            status,
            json.dumps(payload or {}, default=str),
        )

    async def _refresh_candle_coverage_watermark(
        self,
        conn: asyncpg.Connection,
        instrument_id: int,
        timeframe: str,
    ) -> None:
        timeframe_fk = await self._ensure_timeframe(conn, timeframe)
        table = self._warehouse_table_name(timeframe)
        row = await conn.fetchrow(
            f"""
            SELECT MIN(open_time) AS earliest_open_time,
                   MAX(open_time) AS latest_open_time,
                   COUNT(*)::BIGINT AS row_count
            FROM {table}
            WHERE instrument_id = $1
            """,
            instrument_id,
        )
        await conn.execute(
            """
            INSERT INTO candle_coverage_watermarks (
                instrument_id, timeframe_id, earliest_open_time,
                latest_open_time, row_count, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, NOW())
            ON CONFLICT (instrument_id, timeframe_id)
            DO UPDATE SET
                earliest_open_time = EXCLUDED.earliest_open_time,
                latest_open_time = EXCLUDED.latest_open_time,
                row_count = EXCLUDED.row_count,
                updated_at = NOW()
            """,
            instrument_id,
            timeframe_fk,
            row["earliest_open_time"] if row else None,
            row["latest_open_time"] if row else None,
            int(row["row_count"] or 0) if row else 0,
        )
    async def _ensure_instrument(self, conn: asyncpg.Connection, symbol: str) -> int:
        key = ("instrument", symbol)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        instrument_id = await conn.fetchval(
            """
            INSERT INTO instruments (symbol)
            VALUES ($1)
            ON CONFLICT (symbol)
            DO UPDATE SET symbol = EXCLUDED.symbol
            RETURNING instrument_id
            """,
            symbol,
        )
        if instrument_id is None:
            instrument_id = await conn.fetchval(
                "SELECT instrument_id FROM instruments WHERE symbol = $1",
                symbol,
            )
        instrument_id = int(instrument_id)
        self._cache[key] = instrument_id
        return instrument_id

    async def _ensure_timeframe(self, conn: asyncpg.Connection, timeframe: str) -> int:
        tf = normalize_timeframe(timeframe)
        key = ("timeframe", tf)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        label = {"D": "1d", "H4": "4h", "H1": "1h", "M15": "15m", "M5": "5m", "M1": "1m"}[tf]
        seconds = timeframe_seconds(tf)
        timeframe_id = await conn.fetchval(
            """
            INSERT INTO timeframes (code, label, seconds)
            VALUES ($1, $2, $3)
            ON CONFLICT (code)
            DO UPDATE SET label = EXCLUDED.label, seconds = EXCLUDED.seconds
            RETURNING timeframe_id
            """,
            tf,
            label,
            seconds,
        )
        if timeframe_id is None:
            timeframe_id = await conn.fetchval(
                "SELECT timeframe_id FROM timeframes WHERE code = $1",
                tf,
            )
        timeframe_id = int(timeframe_id)
        self._cache[key] = timeframe_id
        return timeframe_id

    async def _ensure_strategy(
        self,
        conn: asyncpg.Connection,
        strategy_code: str,
        description: str | None = None,
    ) -> int:
        key = ("strategy", strategy_code)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        strategy_id = await conn.fetchval(
            """
            INSERT INTO strategies (strategy_code, description)
            VALUES ($1, $2)
            ON CONFLICT (strategy_code)
            DO UPDATE SET description = COALESCE(EXCLUDED.description, strategies.description)
            RETURNING strategy_id
            """,
            strategy_code,
            description,
        )
        if strategy_id is None:
            strategy_id = await conn.fetchval(
                "SELECT strategy_id FROM strategies WHERE strategy_code = $1",
                strategy_code,
            )
        strategy_id = int(strategy_id)
        self._cache[key] = strategy_id
        return strategy_id

    async def _ensure_model(
        self,
        conn: asyncpg.Connection,
        strategy_id: int,
        model_code: str,
        description: str | None = None,
    ) -> int:
        key = ("model", f"{strategy_id}:{model_code}")
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        model_id = await conn.fetchval(
            """
            INSERT INTO strategy_models (strategy_id, model_code, description)
            VALUES ($1, $2, $3)
            ON CONFLICT (strategy_id, model_code)
            DO UPDATE SET description = COALESCE(EXCLUDED.description, strategy_models.description)
            RETURNING model_id
            """,
            strategy_id,
            model_code,
            description or DEFAULT_MODELS.get(model_code),
        )
        if model_id is None:
            model_id = await conn.fetchval(
                "SELECT model_id FROM strategy_models WHERE strategy_id = $1 AND model_code = $2",
                strategy_id,
                model_code,
            )
        model_id = int(model_id)
        self._cache[key] = model_id
        return model_id

    async def _ensure_detector(
        self,
        conn: asyncpg.Connection,
        detector_code: str,
        description: str | None = None,
    ) -> int:
        key = ("detector", detector_code)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        detector_id = await conn.fetchval(
            """
            INSERT INTO detectors (detector_code, description)
            VALUES ($1, $2)
            ON CONFLICT (detector_code)
            DO UPDATE SET description = COALESCE(EXCLUDED.description, detectors.description)
            RETURNING detector_id
            """,
            detector_code,
            description or DEFAULT_DETECTORS.get(detector_code),
        )
        if detector_id is None:
            detector_id = await conn.fetchval(
                "SELECT detector_id FROM detectors WHERE detector_code = $1",
                detector_code,
            )
        detector_id = int(detector_id)
        self._cache[key] = detector_id
        return detector_id

    async def _ensure_source(
        self,
        conn: asyncpg.Connection,
        source_code: str,
        source_kind: str,
        description: str | None = None,
    ) -> int:
        normalized = self._normalize_source_code(source_code)
        key = ("source", normalized)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        source_id = await conn.fetchval(
            """
            INSERT INTO data_sources (source_code, source_kind, description)
            VALUES ($1, $2, $3)
            ON CONFLICT (source_code)
            DO UPDATE SET
                source_kind = EXCLUDED.source_kind,
                description = COALESCE(EXCLUDED.description, data_sources.description)
            RETURNING source_id
            """,
            normalized,
            source_kind,
            description or DEFAULT_DATA_SOURCES.get(normalized, (source_kind, None))[1],
        )
        if source_id is None:
            source_id = await conn.fetchval(
                "SELECT source_id FROM data_sources WHERE source_code = $1",
                normalized,
            )
        source_id = int(source_id)
        self._cache[key] = source_id
        return source_id

    async def _ensure_broker_account(
        self,
        conn: asyncpg.Connection,
        *,
        broker_name: str,
        login_id: str,
        environment: str | None,
        currency: str | None,
        account_group: str | None,
    ) -> int:
        key = ("broker_account", f"{broker_name}:{login_id}")
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        broker_account_id = await conn.fetchval(
            """
            INSERT INTO broker_accounts (
                broker_name, login_id, environment, currency, account_group, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, NOW())
            ON CONFLICT (broker_name, login_id)
            DO UPDATE SET
                environment = COALESCE(EXCLUDED.environment, broker_accounts.environment),
                currency = COALESCE(EXCLUDED.currency, broker_accounts.currency),
                account_group = COALESCE(EXCLUDED.account_group, broker_accounts.account_group),
                updated_at = NOW()
            RETURNING broker_account_id
            """,
            broker_name,
            login_id,
            environment,
            currency,
            account_group,
        )
        if broker_account_id is None:
            broker_account_id = await conn.fetchval(
                "SELECT broker_account_id FROM broker_accounts WHERE broker_name = $1 AND login_id = $2",
                broker_name,
                login_id,
            )
        broker_account_id = int(broker_account_id)
        self._cache[key] = broker_account_id
        return broker_account_id

    async def _ensure_deployment(
        self,
        conn: asyncpg.Connection,
        *,
        deployment_key: str,
        strategy_id: int | None,
        broker_account_id: int | None,
        environment: str | None,
        metadata: dict[str, Any] | None,
    ) -> int:
        key = ("deployment", deployment_key)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        deployment_id = await conn.fetchval(
            """
            INSERT INTO deployments (
                deployment_key, strategy_id, broker_account_id, environment, status, metadata
            )
            VALUES ($1, $2, $3, $4, 'READY', $5::jsonb)
            ON CONFLICT (deployment_key)
            DO UPDATE SET
                strategy_id = COALESCE(EXCLUDED.strategy_id, deployments.strategy_id),
                broker_account_id = COALESCE(EXCLUDED.broker_account_id, deployments.broker_account_id),
                environment = COALESCE(EXCLUDED.environment, deployments.environment),
                status = 'READY',
                metadata = deployments.metadata || EXCLUDED.metadata
            RETURNING deployment_id
            """,
            deployment_key,
            strategy_id,
            broker_account_id,
            environment,
            json.dumps(metadata or {}, default=str),
        )
        if deployment_id is None:
            deployment_id = await conn.fetchval(
                "SELECT deployment_id FROM deployments WHERE deployment_key = $1",
                deployment_key,
            )
        deployment_id = int(deployment_id)
        self._cache[key] = deployment_id
        return deployment_id

    async def _backfill_broker_account_references(
        self,
        conn: asyncpg.Connection,
        *,
        strategy_id: int,
        instrument_id: int,
        broker_account_id: int,
        deployment_id: int,
    ) -> None:
        await conn.execute(
            """
            UPDATE deployments
            SET broker_account_id = COALESCE(broker_account_id, $1)
            WHERE deployment_id = $2
            """,
            broker_account_id,
            deployment_id,
        )
        await conn.execute(
            """
            UPDATE strategy_runtime_snapshots
            SET broker_account_id = COALESCE(broker_account_id, $1),
                deployment_id = COALESCE(deployment_id, $2)
            WHERE strategy_id = $3
              AND (instrument_id = $4 OR instrument_id IS NULL)
            """,
            broker_account_id,
            deployment_id,
            strategy_id,
            instrument_id,
        )
        await conn.execute(
            """
            UPDATE strategy_positions
            SET broker_account_id = COALESCE(broker_account_id, $1),
                updated_at = NOW()
            WHERE strategy_id = $2
              AND (instrument_id = $3 OR instrument_id IS NULL)
            """,
            broker_account_id,
            strategy_id,
            instrument_id,
        )

    async def _create_pool(self, dsn: str) -> asyncpg.Pool:
        return await asyncpg.create_pool(
            dsn=dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=self._command_timeout,
        )

    async def _create_database_if_missing(self, target_db: str) -> None:
        maintenance_dbs = ("postgres", "template1")
        last_error: Exception | None = None

        for maintenance_db in maintenance_dbs:
            admin_dsn = self._dsn_with_database(maintenance_db)
            conn = None
            try:
                conn = await asyncpg.connect(
                    dsn=admin_dsn,
                    command_timeout=self._command_timeout,
                )
                exists = await conn.fetchval(
                    "SELECT 1 FROM pg_database WHERE datname = $1",
                    target_db,
                )
                if exists:
                    self._log.info(
                        "postgres_database_exists",
                        database=target_db,
                        maintenance_db=maintenance_db,
                    )
                    return

                safe_target = target_db.replace('"', '""')
                query = f'CREATE DATABASE "{safe_target}"'
                await conn.execute(query)
                self._log.info(
                    "postgres_database_created",
                    database=target_db,
                    maintenance_db=maintenance_db,
                )
                return
            except Exception as exc:
                last_error = exc
            finally:
                if conn is not None:
                    await conn.close()

        raise RuntimeError(
            f"Failed to create missing database '{target_db}'. "
            f"Last error: {last_error}"
        ) from last_error

    @staticmethod
    def _is_missing_database_error(exc: Exception) -> bool:
        if isinstance(exc, asyncpg.InvalidCatalogNameError):
            return True
        message = str(exc).lower()
        return "database" in message and "does not exist" in message

    @staticmethod
    def _database_from_dsn(dsn: str) -> str:
        parsed = urlparse(dsn)
        return unquote((parsed.path or "").lstrip("/"))

    def _dsn_with_database(self, database: str) -> str:
        parsed = urlparse(self._dsn)
        updated = parsed._replace(path=f"/{database}")
        return urlunparse(updated)
