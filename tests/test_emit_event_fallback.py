from __future__ import annotations

from pathlib import Path
import sys
import types
from uuid import uuid4

import pytest

# Lightweight structlog shim for local environments missing optional deps.
if "structlog" not in sys.modules:
    class _DummyLogger:
        def bind(self, **kwargs):
            return self

        def info(self, *args, **kwargs):
            return None

        def warning(self, *args, **kwargs):
            return None

        def error(self, *args, **kwargs):
            return None

    sys.modules["structlog"] = types.SimpleNamespace(
        get_logger=lambda *args, **kwargs: _DummyLogger()
    )

if "redis.asyncio" not in sys.modules:
    redis_module = types.ModuleType("redis")
    redis_asyncio_module = types.ModuleType("redis.asyncio")

    class _DummyRedis:
        @classmethod
        def from_url(cls, *args, **kwargs):
            return cls()

    redis_asyncio_module.Redis = _DummyRedis
    redis_asyncio_module.from_url = _DummyRedis.from_url
    redis_module.asyncio = redis_asyncio_module
    sys.modules["redis"] = redis_module
    sys.modules["redis.asyncio"] = redis_asyncio_module

from src.persistence.emit_event import EventEmitter


class _RedisBackend:
    def __init__(self, *, fail: bool) -> None:
        self.fail = fail
        self.writes: list[tuple[str, dict]] = []

    async def xadd(self, stream: str, fields: dict) -> str:
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.writes.append((stream, dict(fields)))
        return "1-0"


class _RedisClient:
    def __init__(self, *, fail: bool) -> None:
        self.client = _RedisBackend(fail=fail)


class _PgStore:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def persist_event(self, **kwargs) -> None:
        self.events.append(kwargs)


def _test_log_path() -> Path:
    root = Path(".tmp") / "emit_event_tests"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"events_{uuid4().hex}.log"


@pytest.mark.asyncio
async def test_emit_event_uses_pg_fallback_when_redis_fails() -> None:
    redis_client = _RedisClient(fail=True)
    pg_store = _PgStore()
    log_path = _test_log_path()
    emitter = EventEmitter(
        redis_client=redis_client,  # type: ignore[arg-type]
        log_path=str(log_path),
        pg_store=pg_store,  # type: ignore[arg-type]
        persistence_mode="shadow",
    )

    event_id = await emitter.emit("agent_test_event", {"x": 1})

    assert event_id
    assert len(pg_store.events) == 1
    assert pg_store.events[0]["event_id"] == event_id
    assert log_path.exists()


@pytest.mark.asyncio
async def test_emit_event_prefers_redis_when_available() -> None:
    redis_client = _RedisClient(fail=False)
    pg_store = _PgStore()
    log_path = _test_log_path()
    emitter = EventEmitter(
        redis_client=redis_client,  # type: ignore[arg-type]
        log_path=str(log_path),
        pg_store=pg_store,  # type: ignore[arg-type]
        persistence_mode="shadow",
    )

    event_id = await emitter.emit("agent_test_event", {"x": 2})
    assert event_id
    assert len(redis_client.client.writes) >= 1
    assert pg_store.events == []
