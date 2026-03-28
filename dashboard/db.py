from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import asyncpg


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


def dsn_candidates(dsn: str) -> list[str]:
    parsed = urlparse(dsn)
    port = parsed.port if parsed.port is not None else 5433
    host = parsed.hostname or "localhost"
    candidates: list[str] = []
    seen: set[str] = set()

    def _append(candidate_host: str) -> None:
        candidate = _dsn_with_host_and_port(parsed, candidate_host, port)
        if candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    _append(host)
    if host in {"localhost", "127.0.0.1"} and _is_wsl():
        for candidate_host in filter(None, ["host.docker.internal", _wsl_nameserver_host()]):
            _append(candidate_host)
    return candidates


async def create_pool(dsn: str) -> asyncpg.Pool:
    if not dsn:
        raise RuntimeError("POSTGRES_URL is required for the dashboard service")
    last_error: Exception | None = None
    for candidate in dsn_candidates(dsn):
        try:
            return await asyncpg.create_pool(
                dsn=candidate,
                min_size=1,
                max_size=6,
                command_timeout=30,
            )
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("Could not connect to PostgreSQL")
