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
    env: str = os.getenv("DASHBOARD_ENV", "live").strip().lower() or "live"
    require_auth: bool = os.getenv("DASHBOARD_REQUIRE_AUTH", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    admin_username: str = os.getenv("DASHBOARD_ADMIN_USERNAME", "").strip()
    admin_password: str = os.getenv("DASHBOARD_ADMIN_PASSWORD", "")
    admin_display_name: str = os.getenv("DASHBOARD_ADMIN_DISPLAY_NAME", "Administrator").strip() or "Administrator"
    session_secret: str = os.getenv(
        "DASHBOARD_SESSION_SECRET",
        "change-me-dashboard-session-secret",
    )
    session_ttl_seconds: int = int(os.getenv("DASHBOARD_SESSION_TTL_SECONDS", "43200"))
    remember_ttl_seconds: int = int(os.getenv("DASHBOARD_REMEMBER_TTL_SECONDS", "2592000"))
    session_https_only: bool = os.getenv("DASHBOARD_SESSION_HTTPS_ONLY", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    use_react_ui: bool = os.getenv("DASHBOARD_USE_REACT_UI", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@lru_cache(maxsize=1)
def get_settings() -> DashboardSettings:
    return DashboardSettings()
