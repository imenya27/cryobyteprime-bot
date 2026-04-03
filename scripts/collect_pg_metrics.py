"""
Collect PostgreSQL metrics for smoke-test validation.

Reads POSTGRES_URL from .env and prints one JSON object.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import asyncpg
from dotenv import dotenv_values

CANDLE_TABLES = {
    "D": "warehouse_candles_d1",
    "H4": "warehouse_candles_h4",
    "H1": "warehouse_candles_h1",
    "M15": "warehouse_candles_m15",
    "M5": "warehouse_candles_m5",
    "M1": "warehouse_candles_m1",
}


def _json_safe(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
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


def _dsn_candidates(dsn: str) -> tuple[object, list[str]]:
    parsed = urlparse(dsn)
    port = parsed.port if parsed.port is not None else 5433
    host = parsed.hostname or "localhost"
    primary = parsed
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

    return primary, candidates


async def _collect() -> dict:
    env = dotenv_values(".env")
    dsn = (env.get("POSTGRES_URL") or "").strip()
    if not dsn:
        raise RuntimeError("POSTGRES_URL missing in .env")

    parsed, dsn_candidates = _dsn_candidates(dsn)
    last_error = None
    conn = None
    for candidate in dsn_candidates:
        try:
            conn = await asyncpg.connect(dsn=candidate, command_timeout=30)
            parsed = urlparse(candidate)
            break
        except Exception as exc:
            last_error = exc
    if conn is None:
        raise last_error or RuntimeError("Could not connect to PostgreSQL")
    out: dict = {}
    out["dsn_host"] = parsed.hostname
    out["dsn_port"] = parsed.port if parsed.port is not None else 5433
    out["dsn_database"] = (parsed.path or "").lstrip("/")
    out["persisted_events_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM persisted_events")
    )
    out["runtime_snapshot_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM strategy_runtime_snapshots")
    )
    out["position_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM strategy_positions")
    )
    out["signal_event_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM strategy_signal_events")
    )
    out["detector_event_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM detector_state_events")
    )
    out["consumer_offsets_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM consumer_offsets")
    )
    out["broker_accounts_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM broker_accounts")
    )
    out["gap_audit_count"] = int(
        await conn.fetchval("SELECT COUNT(1) FROM candle_gap_audits")
    )
    candle_rows: list[dict] = []
    for timeframe, table in CANDLE_TABLES.items():
        row = await conn.fetchrow(
            f"""
            SELECT MAX(open_time_ms) AS max_ms, COUNT(1) AS n
            FROM {table}
            WHERE instrument_id = (SELECT instrument_id FROM instruments WHERE symbol = 'R_75')
            """
        )
        n = int(row["n"] or 0) if row else 0
        if n <= 0:
            continue
        candle_rows.append(
            {
                "timeframe": timeframe,
                "max_ms": int(row["max_ms"]) if row and row["max_ms"] is not None else None,
                "n": n,
            }
        )
    candle_rows.sort(key=lambda x: str(x["timeframe"]))
    out["candles"] = candle_rows
    runtime_latest = await conn.fetchrow(
        """
        SELECT
            s.strategy_code,
            (EXTRACT(EPOCH FROM rs.snapshot_time) * 1000)::BIGINT AS updated_ms,
            rs.mode
        FROM strategy_runtime_snapshots rs
        JOIN strategies s ON s.strategy_id = rs.strategy_id
        ORDER BY rs.snapshot_time DESC
        LIMIT 1
        """
    )
    out["latest_runtime_state"] = _json_safe(dict(runtime_latest)) if runtime_latest else None
    replay_latest = await conn.fetch(
        """
        SELECT strategy_code, symbol, timeframe, mode, last_replayed_open_time, status
        FROM v_replay_readiness
        ORDER BY updated_at DESC
        LIMIT 10
        """
    )
    out["replay_readiness"] = [_json_safe(dict(row)) for row in replay_latest]
    handoff_rows = await conn.fetch(
        """
        SELECT
            strategy_code, symbol, timeframe, timeframe_role, replay_required,
            latest_open_time, last_replayed_open_time, replay_status,
            readiness_basis, handoff_ready, live_lag_seconds
        FROM v_handoff_completeness
        ORDER BY timeframe
        """
    )
    out["handoff_readiness"] = [_json_safe(dict(row)) for row in handoff_rows]
    gap_rows = await conn.fetch(
        """
        SELECT
            symbol, timeframe, mode, detected_by, gap_kind, gap_status,
            start_open_time, end_open_time, gap_seconds, supported_by
        FROM v_candle_gap_status
        ORDER BY updated_at DESC, timeframe ASC
        LIMIT 20
        """
    )
    out["gap_status"] = [_json_safe(dict(row)) for row in gap_rows]
    writer_offset = await conn.fetchrow(
        """
        SELECT consumer_name, stream_name, last_stream_id
        FROM consumer_offsets
        WHERE consumer_name = 'pg_writer' AND stream_name = 'r75:events'
        """
    )
    out["pg_writer_offset"] = _json_safe(dict(writer_offset)) if writer_offset else None
    await conn.close()
    return out


def main() -> None:
    print(json.dumps(_json_safe(asyncio.run(_collect()))))


if __name__ == "__main__":
    main()
