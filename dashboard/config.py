from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


@dataclass(frozen=True)
class DashboardSettings:
    title: str = os.getenv("DASHBOARD_TITLE", "R75 Control Room")
    strategy_code: str = os.getenv("DASHBOARD_STRATEGY_CODE", "main_strategy_live")
    symbol: str = os.getenv("DASHBOARD_SYMBOL", "R_75")
    refresh_seconds: int = int(os.getenv("DASHBOARD_REFRESH_SECONDS", "30"))
    postgres_dsn: str = os.getenv("POSTGRES_URL", "")
    redis_url: str = os.getenv("REDIS_URL", "")


@lru_cache(maxsize=1)
def get_settings() -> DashboardSettings:
    return DashboardSettings()
