"""
Project path: scripts/wipe_pg_storage.py

Wipe strategy persistence tables in PostgreSQL for a clean local validation run.
"""

from __future__ import annotations

from dotenv import dotenv_values
import asyncio
import asyncpg


async def _wipe() -> int:
    env = dotenv_values(".env")
    dsn = (env.get("POSTGRES_URL") or "").strip()
    if not dsn:
        raise RuntimeError("POSTGRES_URL missing in .env")

    tables = (
        "trade_journal",
        "runtime_state",
        "event_log",
        "candles",
        "candles_d1",
        "candles_h4",
        "candles_h1",
        "candles_m15",
        "candles_m5",
        "candles_m1",
        "trade_lifecycle_events",
        "strategy_signal_events",
        "detector_state_events",
        "strategy_positions",
        "strategy_runtime_snapshots",
        "persisted_events",
        "replay_watermarks",
        "candle_coverage_watermarks",
        "candle_gap_audits",
        "warehouse_candles_d1",
        "warehouse_candles_h4",
        "warehouse_candles_h1",
        "warehouse_candles_m15",
        "warehouse_candles_m5",
        "warehouse_candles_m1",
        "consumer_offsets",
        "deployments",
        "broker_accounts",
        "data_sources",
        "detectors",
        "strategy_models",
        "strategies",
        "timeframes",
        "instruments",
    )
    conn = await asyncpg.connect(dsn=dsn, command_timeout=30)
    try:
        existing = []
        for table in tables:
            exists = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = $1
                )
                """,
                table,
            )
            if exists:
                existing.append(table)
        if existing:
            truncate_sql = (
                "TRUNCATE TABLE " + ", ".join(existing) + " RESTART IDENTITY CASCADE"
            )
            await conn.execute(truncate_sql)
    finally:
        await conn.close()

    print({"status": "ok", "wiped_tables": existing})
    return 0


def main() -> int:
    return int(asyncio.run(_wipe()))


if __name__ == "__main__":
    raise SystemExit(main())
