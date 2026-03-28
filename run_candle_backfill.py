"""
Project path: run_candle_backfill.py

Entrypoint for one-shot candle warehouse backfill.
Seeds CSV history, fetches Deriv delta, validates integrity, and persists to PostgreSQL.
"""

from __future__ import annotations

import asyncio

from services.candle_backfill_service import run


if __name__ == "__main__":
    asyncio.run(run())
