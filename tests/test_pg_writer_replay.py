from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from uuid import uuid4

import pytest

# Lightweight shims for local environments without full deps.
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

from services.pg_writer_service import replay_disk_log


class _FakePg:
    def __init__(self) -> None:
        self.offsets: dict[tuple[str, str], str] = {}
        self.events: list[dict] = []

    async def get_consumer_offset(self, *, consumer_name: str, stream_name: str, default: str) -> str:
        return self.offsets.get((consumer_name, stream_name), default)

    async def set_consumer_offset(self, *, consumer_name: str, stream_name: str, last_stream_id: str) -> None:
        self.offsets[(consumer_name, stream_name)] = last_stream_id

    async def persist_event(self, **kwargs) -> None:
        self.events.append(kwargs)


def _make_log_file() -> Path:
    root = Path(".tmp") / "pg_writer_tests"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"events_{uuid4().hex}.log"
    lines = [
        json.dumps({"id": "e1", "type": "agent_signal", "ts_ms": 1000}),
        "not-json-line",
        json.dumps({"id": "e2", "type": "agent_trade_closed", "ts_ms": 2000}),
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


@pytest.mark.asyncio
async def test_replay_disk_log_is_idempotent() -> None:
    pg = _FakePg()
    log_path = _make_log_file()

    first = await replay_disk_log(
        pg,  # type: ignore[arg-type]
        consumer_name="pg_writer",
        log_path=log_path,
    )
    second = await replay_disk_log(
        pg,  # type: ignore[arg-type]
        consumer_name="pg_writer",
        log_path=log_path,
    )

    stream_name = f"disk_log:{log_path.name}"
    assert first == 2
    assert second == 0
    assert len(pg.events) == 2
    assert pg.offsets[("pg_writer", stream_name)] == "3"
