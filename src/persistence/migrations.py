"""
Project path: src/persistence/migrations.py

Migration runner for PostgreSQL persistence schema.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import asyncpg
import structlog


log = structlog.get_logger()

MIGRATION_LOCK_KEY = 750047510021


class MigrationRunner:
    """Apply ordered SQL migrations with advisory-lock protection."""

    def __init__(self, migrations_dir: str | Path) -> None:
        self._migrations_dir = Path(migrations_dir)
        self._log = log.bind(component="pg_migrations")

    async def apply(self, conn: asyncpg.Connection) -> list[str]:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        await conn.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
        applied: list[str] = []
        try:
            existing = {
                str(row["version"]): str(row["checksum"])
                for row in await conn.fetch(
                    "SELECT version, checksum FROM schema_migrations"
                )
            }
            for path in self._migration_files():
                version = path.name
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                if version in existing:
                    if existing[version] != checksum:
                        raise RuntimeError(
                            f"Migration checksum mismatch for {version}. "
                            "Refusing to continue."
                        )
                    continue
                async with conn.transaction():
                    await conn.execute(sql)
                    await conn.execute(
                        """
                        INSERT INTO schema_migrations (version, checksum)
                        VALUES ($1, $2)
                        """,
                        version,
                        checksum,
                    )
                applied.append(version)
                self._log.info("pg_migration_applied", version=version)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
        return applied

    def _migration_files(self) -> list[Path]:
        if not self._migrations_dir.exists():
            raise RuntimeError(
                f"Migration directory does not exist: {self._migrations_dir}"
            )
        return sorted(
            path
            for path in self._migrations_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".sql"
        )
