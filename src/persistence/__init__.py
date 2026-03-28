"""Project path: src/persistence/__init__.py."""

from __future__ import annotations

from typing import Any

__all__ = ["PostgresStore"]


def __getattr__(name: str) -> Any:
    """
    Lazy-export PostgresStore so importing non-PG helpers from this package
    does not require asyncpg at import time.
    """
    if name == "PostgresStore":
        from .postgres_store import PostgresStore

        return PostgresStore
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
