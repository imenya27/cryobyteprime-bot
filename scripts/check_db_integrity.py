"""
Run a read-only PostgreSQL integrity audit for the normalized warehouse.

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
    "D": ("warehouse_candles_d1", 86400),
    "H4": ("warehouse_candles_h4", 14400),
    "H1": ("warehouse_candles_h1", 3600),
    "M15": ("warehouse_candles_m15", 900),
    "M5": ("warehouse_candles_m5", 300),
    "M1": ("warehouse_candles_m1", 60),
}

TERMINAL_LIFECYCLE_EVENTS = ("trade_closed", "trade_stopped", "trade_invalidated")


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


async def _connect_from_env() -> tuple[asyncpg.Connection, object]:
    env = dotenv_values(".env")
    dsn = (env.get("POSTGRES_URL") or "").strip()
    if not dsn:
        raise RuntimeError("POSTGRES_URL missing in .env")

    parsed, dsn_candidates = _dsn_candidates(dsn)
    last_error = None
    for candidate in dsn_candidates:
        try:
            conn = await asyncpg.connect(dsn=candidate, command_timeout=30)
            return conn, urlparse(candidate)
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("Could not connect to PostgreSQL")


async def _fetchval(conn: asyncpg.Connection, query: str, *args):
    return await conn.fetchval(query, *args)


async def _collect_candle_integrity(
    conn: asyncpg.Connection,
    instrument_id: int,
) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for timeframe, (table, seconds) in CANDLE_TABLES.items():
        row = await conn.fetchrow(
            f"""
            SELECT
                COUNT(*) AS rows_total,
                COUNT(*) FILTER (
                    WHERE open_time_ms <>
                    ((EXTRACT(EPOCH FROM open_time AT TIME ZONE 'UTC')::BIGINT) * 1000)
                ) AS open_time_ms_mismatch,
                COUNT(*) FILTER (
                    WHERE MOD(EXTRACT(EPOCH FROM open_time AT TIME ZONE 'UTC')::BIGINT, {seconds}) <> 0
                ) AS off_grid_rows,
                COUNT(*) FILTER (
                    WHERE high < low
                       OR high < GREATEST(open, close)
                       OR low > LEAST(open, close)
                ) AS invalid_ohlc_rows,
                COUNT(*) FILTER (WHERE source_id IS NULL) AS missing_source_id_rows
            FROM {table}
            WHERE instrument_id = $1
            """,
            instrument_id,
        )
        duplicate_rows = await _fetchval(
            conn,
            f"""
            SELECT COUNT(*) FROM (
                SELECT open_time
                FROM {table}
                WHERE instrument_id = $1
                GROUP BY open_time
                HAVING COUNT(*) > 1
            ) dup
            """,
            instrument_id,
        )
        out[timeframe] = {
            "rows_total": int(row["rows_total"] or 0),
            "duplicate_open_time_keys": int(duplicate_rows or 0),
            "open_time_ms_mismatch": int(row["open_time_ms_mismatch"] or 0),
            "off_grid_rows": int(row["off_grid_rows"] or 0),
            "invalid_ohlc_rows": int(row["invalid_ohlc_rows"] or 0),
            "missing_source_id_rows": int(row["missing_source_id_rows"] or 0),
        }
    return out


async def _collect() -> dict:
    conn, parsed = await _connect_from_env()
    try:
        instrument_id = await _fetchval(
            conn,
            "SELECT instrument_id FROM instruments WHERE symbol = 'R_75'",
        )
        strategy_id = await _fetchval(
            conn,
            "SELECT strategy_id FROM strategies WHERE strategy_code = 'main_strategy_live'",
        )

        if instrument_id is None or strategy_id is None:
            raise RuntimeError("Expected instrument/strategy rows are missing")

        out: dict = {
            "dsn_host": parsed.hostname,
            "dsn_port": parsed.port if parsed.port is not None else 5433,
            "dsn_database": (parsed.path or "").lstrip("/"),
        }

        out["broker_fk_integrity"] = {
            "live_deployments_missing_broker_account": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM deployments
                    WHERE strategy_id = $1
                      AND ended_at IS NULL
                      AND COALESCE(metadata->>'broker_login_id', '') <> ''
                      AND broker_account_id IS NULL
                    """,
                    strategy_id,
                )
                or 0
            ),
            "live_runtime_snapshots_missing_broker_account": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_runtime_snapshots
                    WHERE strategy_id = $1
                      AND mode IN ('live_detection', 'live_execution')
                      AND broker_account_id IS NULL
                    """,
                    strategy_id,
                )
                or 0
            ),
            "live_positions_missing_broker_account": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions
                    WHERE strategy_id = $1
                      AND mode IN ('live_detection', 'live_execution')
                      AND broker_account_id IS NULL
                    """,
                    strategy_id,
                )
                or 0
            ),
        }
        out["broker_fk_context"] = {
            "historical_replay_runtime_snapshots_without_broker_account": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_runtime_snapshots
                    WHERE strategy_id = $1
                      AND mode = 'historical_replay'
                      AND broker_account_id IS NULL
                    """,
                    strategy_id,
                )
                or 0
            ),
            "historical_replay_positions_without_broker_account": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions
                    WHERE strategy_id = $1
                      AND mode = 'historical_replay'
                      AND broker_account_id IS NULL
                    """,
                    strategy_id,
                )
                or 0
            ),
        }

        runtime_snapshot_count = int(
            await _fetchval(
                conn,
                "SELECT COUNT(*) FROM strategy_runtime_snapshots WHERE strategy_id = $1",
                strategy_id,
            )
            or 0
        )
        position_count = int(
            await _fetchval(
                conn,
                "SELECT COUNT(*) FROM strategy_positions WHERE strategy_id = $1",
                strategy_id,
            )
            or 0
        )
        signal_event_count = int(
            await _fetchval(
                conn,
                "SELECT COUNT(*) FROM strategy_signal_events WHERE strategy_id = $1",
                strategy_id,
            )
            or 0
        )
        detector_event_count = int(
            await _fetchval(
                conn,
                "SELECT COUNT(*) FROM detector_state_events WHERE strategy_id = $1",
                strategy_id,
            )
            or 0
        )
        strategy_required_ready_watermarks = int(
            await _fetchval(
                conn,
                """
                SELECT COUNT(*)
                FROM v_replay_readiness
                WHERE strategy_code = 'main_strategy_live'
                  AND symbol = 'R_75'
                  AND timeframe IN ('H1', 'M15', 'M1')
                  AND mode = 'historical_replay'
                  AND status = 'READY'
                """,
            )
            or 0
        )
        out["replay_state_integrity"] = {
            "runtime_snapshot_count": runtime_snapshot_count,
            "position_count": position_count,
            "signal_event_count": signal_event_count,
            "detector_event_count": detector_event_count,
            "strategy_required_ready_watermarks": strategy_required_ready_watermarks,
        }
        out["replay_state_checks"] = {
            "runtime_snapshots_missing": 0 if runtime_snapshot_count > 0 else 1,
            "positions_missing": 0 if position_count > 0 else 1,
            "signal_events_missing": 0 if signal_event_count > 0 else 1,
            "detector_events_missing": 0 if detector_event_count > 0 else 1,
            "strategy_required_ready_watermarks_missing": max(0, 3 - strategy_required_ready_watermarks),
        }

        out["trade_integrity"] = {
            "positions_without_lifecycle": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions sp
                    WHERE sp.strategy_id = $1
                      AND NOT EXISTS (
                          SELECT 1
                          FROM trade_lifecycle_events tle
                          WHERE tle.signal_id = sp.signal_id
                      )
                    """,
                    strategy_id,
                )
                or 0
            ),
            "closed_positions_missing_terminal_event": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions sp
                    WHERE sp.strategy_id = $1
                      AND sp.status = 'CLOSED'
                      AND NOT EXISTS (
                          SELECT 1
                          FROM trade_lifecycle_events tle
                          WHERE tle.signal_id = sp.signal_id
                            AND tle.event_type = ANY($2::TEXT[])
                      )
                    """,
                    strategy_id,
                    TERMINAL_LIFECYCLE_EVENTS,
                )
                or 0
            ),
            "positions_missing_entry_fields": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions
                    WHERE strategy_id = $1
                      AND (entry_time IS NULL OR entry_price IS NULL)
                    """,
                    strategy_id,
                )
                or 0
            ),
            "positions_without_signal_event": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM strategy_positions sp
                    WHERE sp.strategy_id = $1
                      AND NOT EXISTS (
                          SELECT 1
                          FROM strategy_signal_events sse
                          WHERE sse.signal_id = sp.signal_id
                      )
                    """,
                    strategy_id,
                )
                or 0
            ),
        }

        out["handoff_integrity"] = {
            "handoff_rows_not_ready": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM v_handoff_completeness
                    WHERE strategy_code = 'main_strategy_live'
                      AND symbol = 'R_75'
                      AND handoff_ready = FALSE
                    """,
                )
                or 0
            ),
            "unresolved_gap_audits": int(
                await _fetchval(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM candle_gap_audits
                    WHERE gap_status = 'unresolved_data_gap'
                    """,
                )
                or 0
            ),
        }

        out["candle_integrity"] = await _collect_candle_integrity(conn, int(instrument_id))

        all_zero_checks = []
        for bucket in (
            "broker_fk_integrity",
            "trade_integrity",
            "handoff_integrity",
            "replay_state_checks",
        ):
            all_zero_checks.extend(out[bucket].values())
        for metrics in out["candle_integrity"].values():
            all_zero_checks.extend(list(metrics.values())[1:])

        out["status"] = "ok" if all(int(value) == 0 for value in all_zero_checks) else "issues_found"
        return _json_safe(out)
    finally:
        await conn.close()


def main() -> None:
    print(json.dumps(asyncio.run(_collect())))


if __name__ == "__main__":
    main()
