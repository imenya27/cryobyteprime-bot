from __future__ import annotations

from pathlib import Path

import pytest

from dashboard.config import DashboardSettings
from dashboard.queries import DashboardQueryService


class _FakeConn:
    def __init__(self) -> None:
        self.fetchval_calls: list[tuple[str, tuple[object, ...]]] = []
        self.execute_calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchval(self, query: str, *args: object) -> int:
        self.fetchval_calls.append((query, args))
        return 41

    async def execute(self, query: str, *args: object) -> str:
        self.execute_calls.append((query, args))
        return "OK"


class _FakeAcquire:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self.conn

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.conn)


@pytest.mark.asyncio
async def test_record_admin_action_start_inserts_row() -> None:
    conn = _FakeConn()
    pool = _FakePool(conn)
    service = DashboardQueryService(pool, DashboardSettings())

    action_id = await service.record_admin_action_start(
        action="fix_gaps",
        requested_by="admin",
        meta={"origin": "dashboard"},
    )

    assert action_id == 41
    assert conn.fetchval_calls
    query, args = conn.fetchval_calls[0]
    assert "INSERT INTO admin_actions" in query
    assert args[0] == "fix_gaps"
    assert args[1] == "admin"
    assert args[2] == '{"origin": "dashboard"}'


@pytest.mark.asyncio
async def test_record_admin_action_finish_updates_row() -> None:
    conn = _FakeConn()
    pool = _FakePool(conn)
    service = DashboardQueryService(pool, DashboardSettings())

    await service.record_admin_action_finish(
        action_id=41,
        status="error",
        result={"rows": 3},
        error="boom",
    )

    assert conn.execute_calls
    query, args = conn.execute_calls[0]
    assert "UPDATE admin_actions" in query
    assert args[0] == 41
    assert args[1] == "error"
    assert args[2] == '{"rows": 3}'
    assert args[3] == "boom"


def test_admin_action_markup_has_confirm_prompts() -> None:
    overview = (Path("dashboard/templates/overview.html")).read_text(encoding="utf-8")
    startup = (Path("dashboard/templates/startup.html")).read_text(encoding="utf-8")
    infra = (Path("dashboard/templates/infra.html")).read_text(encoding="utf-8")
    warehouse = (Path("dashboard/templates/warehouse.html")).read_text(encoding="utf-8")

    assert 'data-admin-action="fix_gaps"' in overview
    assert 'data-confirm="Run gap healing from Deriv now?"' in overview
    assert 'data-admin-action="kill_switch"' in overview
    assert 'data-confirm="Toggle the kill switch?"' in overview

    assert 'data-admin-action="replay"' in startup
    assert 'data-confirm="Trigger historical replay now?"' in startup

    assert 'data-admin-action="audit_integrity"' in infra
    assert 'data-confirm="Run integrity audit now?"' in infra

    assert 'data-admin-action="refresh_candles"' in warehouse
    assert 'data-confirm="Refresh candles for selected timeframe?"' in warehouse


def test_csrf_meta_and_toast_container_present() -> None:
    base_html = (Path("dashboard/templates/base.html")).read_text(encoding="utf-8")
    dashboard_js = (Path("dashboard/static/dashboard.js")).read_text(encoding="utf-8")

    assert 'meta name="csrf-token"' in base_html
    assert 'id="toast-container"' in base_html
    assert "X-CSRF-Token" in dashboard_js
    assert "showToast" in dashboard_js
