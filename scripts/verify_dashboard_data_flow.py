"""
Verify that the local dashboard API is reflecting PostgreSQL correctly.

Checks a small set of truth-table metrics against dashboard endpoints so we can
trust local verification before moving to Railway.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import http.cookiejar
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen, build_opener, HTTPCookieProcessor, Request
from urllib.parse import urlparse, urlunparse, urlencode

import asyncpg
from dotenv import dotenv_values


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _is_wsl() -> bool:
    try:
        return "microsoft" in os.uname().release.lower()
    except AttributeError:
        return False


def _wsl_nameserver_host() -> str | None:
    resolv = Path("/etc/resolv.conf")
    if not resolv.exists():
        return None
    try:
        for line in resolv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line.startswith("nameserver "):
                continue
            host = line.split(None, 1)[1].strip()
            if host:
                return host
    except OSError:
        return None
    return None


def _dsn_with_host_and_port(parsed, host: str, port: int) -> str:
    auth = ""
    if parsed.username:
        auth = parsed.username
        if parsed.password:
            auth = f"{auth}:{parsed.password}"
        auth = f"{auth}@"
    netloc = f"{auth}{host}:{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _dsn_candidates(dsn: str) -> list[str]:
    parsed = urlparse(dsn)
    port = parsed.port if parsed.port is not None else 5433
    host = parsed.hostname or "localhost"
    candidates: list[str] = []
    seen: set[str] = set()

    for candidate_host in [host]:
        candidate = _dsn_with_host_and_port(parsed, candidate_host, port)
        if candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    if host in {"localhost", "127.0.0.1"} and _is_wsl():
        for candidate_host in filter(None, ["host.docker.internal", _wsl_nameserver_host()]):
            candidate = _dsn_with_host_and_port(parsed, candidate_host, port)
            if candidate not in seen:
                seen.add(candidate)
                candidates.append(candidate)

    return candidates


def _load_base_url(raw: str | None) -> str:
    if raw:
        return raw.rstrip("/")
    port = os.getenv("PORT", "8000")
    return f"http://127.0.0.1:{port}"


def _fetch_json(url: str, opener=None) -> dict[str, Any]:
    if opener is None:
        with urlopen(url, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    with opener.open(url, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _login_if_required(base_url: str):
    env = dotenv_values(".env")
    require_auth = str(env.get("DASHBOARD_REQUIRE_AUTH", "false")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not require_auth:
        return None

    username = (env.get("DASHBOARD_ADMIN_USERNAME") or "").strip()
    password = (env.get("DASHBOARD_ADMIN_PASSWORD") or "").strip()
    if not username or not password:
        raise RuntimeError("Dashboard auth required but admin credentials are missing in .env")

    jar = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    payload = urlencode(
        {
            "username": username,
            "password": password,
            "next": "/overview",
        }
    ).encode("utf-8")
    req = Request(f"{base_url}/login", data=payload, method="POST")
    with opener.open(req, timeout=20) as resp:
        resp.read()
    return opener


async def _connect_postgres(dsn: str) -> asyncpg.Connection:
    last_error: Exception | None = None
    for candidate in _dsn_candidates(dsn):
        try:
            return await asyncpg.connect(dsn=candidate, command_timeout=30)
        except Exception as exc:  # pragma: no cover - connection fallback
            last_error = exc
    raise last_error or RuntimeError("Could not connect to PostgreSQL")


async def _collect_db_truth(strategy_code: str, symbol: str) -> dict[str, Any]:
    env = dotenv_values(".env")
    dsn = (env.get("POSTGRES_URL") or "").strip()
    if not dsn:
        raise RuntimeError("POSTGRES_URL missing in .env")
    live_mode = str(env.get("LIVE_EXECUTION_MODE") or "").strip().lower()

    conn = await _connect_postgres(dsn)
    try:
        truth: dict[str, Any] = {}
        if live_mode == "execute_live":
            window_end = await conn.fetchval("SELECT NOW() AT TIME ZONE 'UTC'")
        else:
            window_end = await conn.fetchval(
                """
                SELECT MAX(event_time) FROM (
                    SELECT sse.event_time AS event_time
                    FROM strategy_signal_events sse
                    UNION ALL
                    SELECT tle.event_time AS event_time
                    FROM trade_lifecycle_events tle
                ) events
                """
            )
            if window_end is None:
                window_end = await conn.fetchval("SELECT NOW() AT TIME ZONE 'UTC'")
        truth["window_end"] = window_end
        truth["runtime_snapshot_count"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM strategy_runtime_snapshots rs
                JOIN strategies s ON s.strategy_id = rs.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = rs.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                """,
                strategy_code,
                symbol,
            )
        )
        truth["position_count"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                """,
                strategy_code,
                symbol,
            )
        )
        truth["signal_events_48h"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM strategy_signal_events sse
                JOIN strategies s ON s.strategy_id = sse.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                  AND sse.event_time >= $3::timestamptz - INTERVAL '48 hours'
                  AND sse.event_time <= $3::timestamptz
                """,
                strategy_code,
                symbol,
                window_end,
            )
        )
        truth["signal_refs_48h"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(DISTINCT CONCAT(sse.mode, ':', sse.signal_ref))
                FROM strategy_signal_events sse
                JOIN strategies s ON s.strategy_id = sse.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                  AND sse.event_time >= $3::timestamptz - INTERVAL '48 hours'
                  AND sse.event_time <= $3::timestamptz
                """,
                strategy_code,
                symbol,
                window_end,
            )
        )
        truth["trades_opened_48h"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM trade_lifecycle_events tle
                JOIN strategies s ON s.strategy_id = tle.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                  AND tle.event_type = 'OPENED'
                  AND tle.event_time >= $3::timestamptz - INTERVAL '48 hours'
                  AND tle.event_time <= $3::timestamptz
                """,
                strategy_code,
                symbol,
                window_end,
            )
        )
        truth["trades_closed_48h"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM trade_lifecycle_events tle
                JOIN strategies s ON s.strategy_id = tle.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                  AND tle.event_type = 'CLOSED'
                  AND tle.event_time >= $3::timestamptz - INTERVAL '48 hours'
                  AND tle.event_time <= $3::timestamptz
                """,
                strategy_code,
                symbol,
                window_end,
            )
        )
        truth["net_pnl_48h"] = float(
            await conn.fetchval(
                """
                SELECT COALESCE(SUM(sp.pnl_cash), 0)
                FROM trade_lifecycle_events tle
                JOIN strategies s ON s.strategy_id = tle.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                LEFT JOIN strategy_positions sp ON sp.signal_id = tle.signal_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                  AND tle.event_type = 'CLOSED'
                  AND tle.event_time >= $3::timestamptz - INTERVAL '48 hours'
                  AND tle.event_time <= $3::timestamptz
                """,
                strategy_code,
                symbol,
                window_end,
            )
            or 0.0
        )
        truth["handoff_rows"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM v_handoff_completeness
                WHERE strategy_code = $1 AND symbol = $2
                """,
                strategy_code,
                symbol,
            )
        )
        truth["handoff_ready_rows"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM v_handoff_completeness
                WHERE strategy_code = $1 AND symbol = $2 AND handoff_ready IS TRUE
                """,
                strategy_code,
                symbol,
            )
        )
        truth["unresolved_gap_audits"] = int(
            await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM v_candle_gap_status
                WHERE symbol = $1 AND gap_status = 'unresolved_data_gap'
                """,
                symbol,
            )
        )
        return truth
    finally:
        await conn.close()


async def _verify(args: argparse.Namespace) -> dict[str, Any]:
    base_url = _load_base_url(args.base_url)
    opener = _login_if_required(base_url)
    health = _fetch_json(f"{base_url}/health", opener)
    overview = _fetch_json(f"{base_url}/api/overview", opener)
    activity = _fetch_json(f"{base_url}/api/activity", opener)
    trades = _fetch_json(f"{base_url}/api/trades", opener)
    integrity = _fetch_json(f"{base_url}/api/integrity", opener)

    strategy_code = health["strategy_code"]
    symbol = health["symbol"]
    db_truth = await _collect_db_truth(strategy_code, symbol)

    checks: list[dict[str, Any]] = []

    def add_check(name: str, expected: Any, actual: Any, tolerance: float = 0.0) -> None:
        if isinstance(expected, float) or isinstance(actual, float):
            passed = abs(float(expected) - float(actual)) <= tolerance
        else:
            passed = expected == actual
        checks.append(
            {
                "name": name,
                "expected": expected,
                "actual": actual,
                "passed": passed,
            }
        )

    add_check("health.status", "ok", health.get("status"))
    add_check("overview.total_positions", db_truth["position_count"], int((overview.get("position_summary") or {}).get("total_positions") or 0))
    add_check("activity.signal_events_48h", db_truth["signal_events_48h"], int((activity.get("summary") or {}).get("signal_events_48h") or 0))
    add_check("activity.signal_refs_48h", db_truth["signal_refs_48h"], int((activity.get("summary") or {}).get("signal_refs_48h") or 0))
    add_check("activity.trades_opened_48h", db_truth["trades_opened_48h"], int((activity.get("summary") or {}).get("trades_opened_48h") or 0))
    add_check("activity.trades_closed_48h", db_truth["trades_closed_48h"], int((activity.get("summary") or {}).get("trades_closed_48h") or 0))
    add_check("activity.net_pnl_48h", round(db_truth["net_pnl_48h"], 6), round(float((activity.get("summary") or {}).get("net_pnl_48h") or 0.0), 6), tolerance=0.01)
    add_check("trades.total_positions", db_truth["position_count"], int((trades.get("summary") or {}).get("total_positions") or 0))
    add_check("integrity.unresolved_gap_audits", db_truth["unresolved_gap_audits"], int((integrity.get("gap_integrity") or {}).get("unresolved_gap_audits") or 0))
    add_check("integrity.handoff_rows_ready", db_truth["handoff_ready_rows"], sum(1 for row in integrity.get("readiness", []) if row.get("handoff_ready")))
    add_check("integrity.handoff_rows_total", db_truth["handoff_rows"], len(integrity.get("readiness", [])))

    passed = all(check["passed"] for check in checks)
    return {
        "status": "ok" if passed else "issues_found",
        "base_url": base_url,
        "strategy_code": strategy_code,
        "symbol": symbol,
        "dashboard_health": health,
        "db_truth": db_truth,
        "checks": checks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify dashboard data flow against PostgreSQL")
    parser.add_argument("--base-url", default=None, help="Dashboard base URL, e.g. http://127.0.0.1:8000")
    args = parser.parse_args()
    result = asyncio.run(_verify(args))
    print(json.dumps(_json_safe(result)))


if __name__ == "__main__":
    main()
