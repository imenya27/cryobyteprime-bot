"""
Project path: run_pg_writer.py

Entrypoint for PostgreSQL event-writer worker.
Consumes Redis streams and persists to PostgreSQL durably.
"""

from __future__ import annotations

import asyncio

from services.pg_writer_service import run


if __name__ == "__main__":
    asyncio.run(run())
