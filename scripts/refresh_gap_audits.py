"""
Recompute and persist candle gap audits using the current storage-gap policy.

Reads POSTGRES_URL from .env and refreshes backfill-worker startup history audits.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.candle_backfill_service import find_blocking_history_gaps
from src.persistence.candle_history import (
    DEFAULT_REQUIRED_TIMEFRAMES,
    DEFAULT_STORAGE_TIMEFRAMES,
    parse_timeframes,
)
from src.persistence.postgres_store import PostgresStore


async def _main() -> None:
    env = dotenv_values(".env")
    postgres_url = str(env.get("POSTGRES_URL") or "").strip()
    if not postgres_url:
        raise RuntimeError("POSTGRES_URL missing in .env")

    symbol = str(env.get("DERIV_SYMBOL") or "R_75").strip() or "R_75"
    history_days = max(1, int(os.getenv("CANDLE_HISTORY_DAYS", env.get("CANDLE_HISTORY_DAYS") or 365)))
    default_storage_only = tuple(
        tf for tf in DEFAULT_STORAGE_TIMEFRAMES if tf not in DEFAULT_REQUIRED_TIMEFRAMES
    )
    timeframes = parse_timeframes(
        os.getenv("CANDLE_GAP_AUDIT_TIMEFRAMES", env.get("CANDLE_GAP_AUDIT_TIMEFRAMES")),
        default=default_storage_only,
    )

    store = PostgresStore(dsn=postgres_url)
    await store.connect()
    await store.ensure_schema()
    try:
        for tf in DEFAULT_STORAGE_TIMEFRAMES:
            await store.replace_gap_audits(
                symbol=symbol,
                timeframe=tf,
                mode="startup_history",
                detected_by="backfill_worker",
                rows=[],
            )
        runtime_state = await store.get_runtime_state(
            "main_strategy_live",
            modes=("historical_replay", "live_detection", "live_execution"),
        )
        anchor_now_ms = None
        if runtime_state is not None:
            updated_ms = runtime_state.get("updated_ms")
            if updated_ms is not None:
                anchor_now_ms = int(updated_ms)
        blocking, tolerated = await find_blocking_history_gaps(
            store,
            symbol=symbol,
            history_days=history_days,
            timeframes=timeframes,
            now_ms=anchor_now_ms,
        )
        print(
            json.dumps(
                {
                    "symbol": symbol,
                    "history_days": history_days,
                    "anchor_now_ms": anchor_now_ms,
                    "timeframes": list(timeframes),
                    "blocking_gap_count": len(blocking),
                    "blocking_gap_timeframes": sorted({gap.timeframe for gap in blocking}),
                    "tolerated_gap_count": len(tolerated),
                }
            )
        )
    finally:
        await store.close()


if __name__ == "__main__":
    asyncio.run(_main())
