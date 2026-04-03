from __future__ import annotations

import asyncio
import re
import sys
import types
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

# Lightweight structlog shim for environments without full deps.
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

from dashboard.app import app
from dashboard.config import DashboardSettings


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str) -> None:
        self.store[key] = value


class _FakeQueries:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.finished: list[dict[str, Any]] = []
        self._next_id = 100

    async def record_admin_action_start(
        self,
        *,
        action: str,
        requested_by: str,
        meta: dict[str, Any] | None = None,
    ) -> int:
        action_id = self._next_id
        self._next_id += 1
        self.started.append(
            {
                "action_id": action_id,
                "action": action,
                "requested_by": requested_by,
                "meta": meta or {},
            }
        )
        return action_id

    async def record_admin_action_finish(
        self,
        *,
        action_id: int,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self.finished.append(
            {
                "action_id": action_id,
                "status": status,
                "result": result or {},
                "error": error,
            }
        )

    async def fetch_overview(self) -> dict[str, Any]:
        now_iso = "2026-04-02T00:00:00+00:00"
        return {
            "runtime": {"mode": "live", "snapshot_time": now_iso, "balance": 1000, "open_trades_count": 0, "pending_sweeps_count": 0},
            "position_summary": {"total_pnl": 0, "win_rate": 0},
            "latest_signal": {"model_code": "A", "timeframe": "M15", "latest_event_type": "confirmed", "latest_event_time": now_iso},
            "latest_detector": {"detector_code": "detector", "timeframe": "M15", "mode": "live"},
            "candle_readiness": [{"timeframe": "M15", "row_count": 10, "latest_open_time": now_iso}],
            "signal_breakdown": [{"model_code": "A", "total_events": 1}],
            "signal_state_mix": [{"latest_event_type": "confirmed", "total": 1}],
            "summary": {
                "unresolved_gaps": 0,
                "freshest_timeframe": {"timeframe": "M15", "latest_open_time": now_iso},
                "stalest_timeframe": {"timeframe": "M15", "latest_open_time": now_iso},
            },
            "charts": {
                "signals": {"type": "bar", "labels": ["confirmed"], "datasets": [{"data": [1]}]},
                "warehouse": {"type": "bar", "labels": ["M15"], "datasets": [{"data": [10]}]},
                "handoff": {"type": "doughnut", "labels": ["Ready"], "datasets": [{"data": [1]}]},
                "models": {"type": "bar", "labels": ["A"], "datasets": [{"data": [1]}]},
            },
        }


class _FakePg:
    async def close(self) -> None:
        return None


async def _setup_client(monkeypatch: pytest.MonkeyPatch) -> tuple[httpx.AsyncClient, str, _FakeQueries]:
    queries = _FakeQueries()
    redis = _FakeRedis()
    app.state.settings = DashboardSettings(
        admin_username="admin",
        admin_password="secret",
        require_auth=False,
        session_secret="unit-test-secret",
    )
    app.state.queries = queries
    app.state.redis = redis

    async def _fake_pg_store(settings: DashboardSettings) -> _FakePg:
        return _FakePg()

    async def _fake_find_gaps(*args, **kwargs):
        return [], []

    async def _fake_heal(*args, **kwargs):
        return 3

    async def _fake_replay(*args, **kwargs):
        return {"replayed": 1}

    async def _fake_backfill(*args, **kwargs):
        return 5

    monkeypatch.setattr("dashboard.app._pg_store", _fake_pg_store)
    monkeypatch.setattr("dashboard.app.find_blocking_history_gaps", _fake_find_gaps)
    monkeypatch.setattr("dashboard.app.heal_gaps_from_deriv", _fake_heal)
    monkeypatch.setattr("dashboard.app.run_historical_replay_once", _fake_replay)
    monkeypatch.setattr("dashboard.app.backfill_deriv_delta", _fake_backfill)

    @asynccontextmanager
    async def _noop_lifespan(app_instance):
        yield

    app.router.lifespan_context = _noop_lifespan
    transport = ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")

    await client.post(
        "/login",
        data={"username": "admin", "password": "secret"},
        follow_redirects=True,
    )
    overview = await client.get("/overview")
    match = re.search(r'name="csrf-token" content="([^"]+)"', overview.text)
    assert match, "CSRF meta tag missing on overview page"
    csrf_token = match.group(1)
    return client, csrf_token, queries


@pytest.mark.asyncio
async def test_admin_endpoints_require_csrf(monkeypatch: pytest.MonkeyPatch) -> None:
    client, csrf_token, _ = await _setup_client(monkeypatch)
    try:
        resp = await client.post("/api/admin/fix_gaps", json={})
        assert resp.status_code == 403

        resp = await client.post(
            "/api/admin/fix_gaps",
            json={},
            headers={"X-CSRF-Token": csrf_token},
        )
        assert resp.status_code == 202
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_admin_actions_queue_and_log(monkeypatch: pytest.MonkeyPatch) -> None:
    client, csrf_token, queries = await _setup_client(monkeypatch)
    headers = {"X-CSRF-Token": csrf_token}
    try:
        resp = await client.post("/api/admin/fix_gaps", json={}, headers=headers)
        assert resp.status_code == 202

        resp = await client.post("/api/admin/replay", json={}, headers=headers)
        assert resp.status_code == 202

        resp = await client.post("/api/admin/audit_integrity", json={}, headers=headers)
        assert resp.status_code == 202

        resp = await client.post("/api/admin/refresh_candles", json={"timeframe": "M15"}, headers=headers)
        assert resp.status_code == 202

        await asyncio.sleep(0.01)
        assert len(queries.started) >= 4
        assert all(item["action"] in {"fix_gaps", "replay", "audit_integrity", "refresh_candles"} for item in queries.started)
        assert queries.finished
        assert all(item["status"] == "success" for item in queries.finished)
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_kill_switch_toggle(monkeypatch: pytest.MonkeyPatch) -> None:
    client, csrf_token, queries = await _setup_client(monkeypatch)
    headers = {"X-CSRF-Token": csrf_token}
    try:
        resp = await client.post("/api/admin/kill_switch", json={"enabled": True}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["enabled"] is True

        resp = await client.post("/api/admin/kill_switch", json={"enabled": False}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["enabled"] is False

        assert queries.started
        assert queries.finished
    finally:
        await client.aclose()
