"""
Project path: scripts/verify_pg_bootstrap.py

Verify PostgreSQL connectivity, migration bootstrap, and metadata seeding.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.persistence.postgres_store import PostgresStore


async def _run() -> dict:
    env = dotenv_values(".env")
    dsn = (env.get("POSTGRES_URL") or "").strip()
    if not dsn:
        raise RuntimeError("POSTGRES_URL missing in .env")

    symbol = (env.get("SYMBOL") or "R_75").strip() or "R_75"
    strategy_code = "main_strategy_live"

    pg = PostgresStore(dsn=dsn)
    await pg.connect()
    try:
        await pg.ensure_schema()
        seeded = await pg.bootstrap_metadata(
            symbol=symbol,
            strategy_code=strategy_code,
            deployment_key=f"{strategy_code}:{symbol}:verify_bootstrap",
        )
        return {
            "status": "ok",
            "symbol": symbol,
            "strategy_code": strategy_code,
            "seeded": seeded,
        }
    finally:
        await pg.close()


def main() -> None:
    print(json.dumps(asyncio.run(_run())))


if __name__ == "__main__":
    main()
