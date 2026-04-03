"""
Project path: services/pg_writer_service.py

Background worker:
  - consumes Redis stream events from r75:events
  - writes idempotently to PostgreSQL event_log
  - optionally replays disk event log on startup
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog
from dotenv import load_dotenv

from src.state.redis_client import RedisClient, STREAM_MASTER

if TYPE_CHECKING:
    from src.persistence.postgres_store import PostgresStore


load_dotenv()
log = structlog.get_logger()


def _as_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _event_ts_ms_from_disk(event: dict[str, Any]) -> int:
    raw = event.get("ts_ms")
    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    return int(time.time() * 1000)


async def replay_disk_log(
    pg: PostgresStore,
    *,
    consumer_name: str,
    log_path: Path,
) -> int:
    if not log_path.exists():
        log.info("disk_replay_skipped_missing_file", path=str(log_path))
        return 0

    stream_name = f"disk_log:{log_path.name}"
    offset_raw = await pg.get_consumer_offset(
        consumer_name=consumer_name,
        stream_name=stream_name,
        default="0",
    )
    try:
        last_processed_line = int(offset_raw)
    except ValueError:
        last_processed_line = 0

    processed = 0
    newest_line = last_processed_line
    with log_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            if line_no <= last_processed_line:
                continue
            newest_line = line_no
            text = line.strip()
            if not text:
                continue
            try:
                event = json.loads(text)
            except json.JSONDecodeError:
                continue
            event_id = str(event.get("id") or f"disk-{line_no}")
            event_type = str(event.get("type") or "unknown")
            await pg.persist_event(
                event_id=event_id,
                event_type=event_type,
                payload=event,
                event_ts_ms=_event_ts_ms_from_disk(event),
                stream_name=STREAM_MASTER,
                source="disk_log",
                redis_msg_id=None,
            )
            processed += 1

    await pg.set_consumer_offset(
        consumer_name=consumer_name,
        stream_name=stream_name,
        last_stream_id=str(newest_line),
    )
    log.info(
        "disk_replay_complete",
        processed=processed,
        total_lines=newest_line,
        path=str(log_path),
    )
    return processed


async def run() -> None:
    from src.persistence.postgres_store import PostgresStore

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    postgres_url = os.getenv("POSTGRES_URL", "").strip()
    if not postgres_url:
        raise RuntimeError("POSTGRES_URL is required for pg_writer_service")

    stream_name = os.getenv("PG_WRITER_STREAM", STREAM_MASTER)
    consumer_name = os.getenv("PG_WRITER_CONSUMER", "pg_writer")
    batch_size = max(1, int(os.getenv("PG_WRITER_BATCH_SIZE", "200")))
    poll_ms = max(100, int(os.getenv("PG_WRITER_POLL_MS", "500")))
    replay_on_start = _as_bool(os.getenv("REPLAY_DISK_ON_STARTUP"), default=True)
    disk_path = Path(os.getenv("DISK_EVENT_LOG_PATH", "logs/agent_events.log"))

    rc = RedisClient(url=redis_url)
    pg = PostgresStore(dsn=postgres_url)
    await rc.connect()
    await pg.connect()
    await pg.ensure_schema()

    if replay_on_start:
        await replay_disk_log(pg, consumer_name=consumer_name, log_path=disk_path)

    last_id = await pg.get_consumer_offset(
        consumer_name=consumer_name,
        stream_name=stream_name,
        default="0-0",
    )

    log.info(
        "pg_writer_started",
        stream=stream_name,
        consumer=consumer_name,
        batch_size=batch_size,
        poll_ms=poll_ms,
        last_id=last_id,
    )

    try:
        while True:
            try:
                messages = await rc.client.xread(
                    {stream_name: last_id},
                    count=batch_size,
                    block=poll_ms,
                )
            except Exception as exc:
                log.warning("pg_writer_xread_failed", error=str(exc))
                await asyncio.sleep(1)
                try:
                    await rc.connect()
                except Exception as reconnect_exc:
                    log.warning("pg_writer_redis_reconnect_failed", error=str(reconnect_exc))
                continue

            if not messages:
                continue

            for received_stream, entries in messages:
                event_batch: list[dict[str, Any]] = []
                for msg_id, fields in entries:
                    payload_raw = fields.get("payload", "{}")
                    try:
                        payload = json.loads(payload_raw)
                    except (TypeError, json.JSONDecodeError):
                        payload = {}
                    event_id = str(fields.get("event_id") or f"{received_stream}:{msg_id}")
                    event_type = str(fields.get("event_type") or "unknown")
                    try:
                        event_ts_ms = int(fields.get("ts") or int(time.time() * 1000))
                    except (TypeError, ValueError):
                        event_ts_ms = int(time.time() * 1000)

                    envelope = {
                        "id": event_id,
                        "type": event_type,
                        "payload": payload,
                        "ts_ms": event_ts_ms,
                        "redis_msg_id": msg_id,
                    }
                    event_batch.append(
                        {
                            "event_id": event_id,
                            "event_type": event_type,
                            "payload": envelope,
                            "event_ts_ms": event_ts_ms,
                            "stream_name": received_stream,
                            "source": "redis_stream",
                            "redis_msg_id": msg_id,
                        }
                    )
                    last_id = msg_id

                if event_batch:
                    try:
                        await pg.persist_event_batch(event_batch)
                    except Exception as exc:
                        log.warning("pg_writer_persist_failed", error=str(exc))
                        try:
                            await pg.close()
                            await pg.connect()
                        except Exception as reconnect_exc:
                            log.warning("pg_writer_postgres_reconnect_failed", error=str(reconnect_exc))
                        continue

            await pg.set_consumer_offset(
                consumer_name=consumer_name,
                stream_name=stream_name,
                last_stream_id=last_id,
            )
    finally:
        await pg.close()
        await rc.close()


if __name__ == "__main__":
    asyncio.run(run())
