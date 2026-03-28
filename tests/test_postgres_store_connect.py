from __future__ import annotations

import pytest

import src.persistence.postgres_store as pg_mod
from src.persistence.postgres_store import PostgresStore


class _DummyPool:
    async def close(self) -> None:
        return


@pytest.mark.asyncio
async def test_connect_auto_creates_missing_database(monkeypatch) -> None:
    calls: dict[str, object] = {
        "pool_calls": 0,
        "admin_dsns": [],
        "created_sql": [],
        "checked_db": None,
    }

    async def fake_create_pool(*, dsn, min_size, max_size, command_timeout):  # type: ignore[no-untyped-def]
        calls["pool_calls"] = int(calls["pool_calls"]) + 1
        if int(calls["pool_calls"]) == 1:
            raise RuntimeError('database "r75_bot" does not exist')
        return _DummyPool()

    class _AdminConn:
        async def fetchval(self, query, db_name):  # type: ignore[no-untyped-def]
            calls["checked_db"] = db_name
            return None

        async def execute(self, sql):  # type: ignore[no-untyped-def]
            calls["created_sql"].append(sql)  # type: ignore[arg-type]
            return "CREATE DATABASE"

        async def close(self) -> None:
            return

    async def fake_connect(*, dsn, command_timeout):  # type: ignore[no-untyped-def]
        calls["admin_dsns"].append(dsn)  # type: ignore[arg-type]
        return _AdminConn()

    monkeypatch.setattr(pg_mod.asyncpg, "create_pool", fake_create_pool)
    monkeypatch.setattr(pg_mod.asyncpg, "connect", fake_connect)

    store = PostgresStore("postgresql://postgres:pass@localhost:5433/r75_bot")
    await store.connect()

    assert calls["pool_calls"] == 2
    assert calls["checked_db"] == "r75_bot"
    assert calls["admin_dsns"]  # type: ignore[truthy-function]
    assert "postgres" in str(calls["admin_dsns"][0])  # type: ignore[index]
    assert calls["created_sql"] == ['CREATE DATABASE "r75_bot"']


@pytest.mark.asyncio
async def test_connect_does_not_swallow_non_missing_database_errors(monkeypatch) -> None:
    async def fake_create_pool(*, dsn, min_size, max_size, command_timeout):  # type: ignore[no-untyped-def]
        raise RuntimeError("password authentication failed")

    monkeypatch.setattr(pg_mod.asyncpg, "create_pool", fake_create_pool)

    store = PostgresStore("postgresql://postgres:pass@localhost:5433/r75_bot")
    with pytest.raises(RuntimeError, match="password authentication failed"):
        await store.connect()
