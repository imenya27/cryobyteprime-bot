from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Any
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.status import HTTP_202_ACCEPTED, HTTP_400_BAD_REQUEST, HTTP_401_UNAUTHORIZED, HTTP_403_FORBIDDEN, HTTP_503_SERVICE_UNAVAILABLE

from dashboard.config import DashboardSettings, get_settings
from dashboard.db import create_pool
from dashboard.queries import DashboardQueryService
from execution.deriv_client import DerivClient as ExecutionDerivClient
from services.candle_backfill_service import (
    backfill_deriv_delta,
    find_blocking_history_gaps,
    find_runtime_gaps,
    heal_gaps_from_deriv,
    load_runtime_dataframes,
)
from services.historical_replay_service import run_historical_replay_once
from src.persistence.candle_history import (
    DEFAULT_REQUIRED_TIMEFRAMES,
    LABEL_TO_TF,
    MissingSegment,
    classify_tolerated_segments,
    detect_gaps,
    normalize_timeframe,
    parse_timeframes,
)
from src.persistence.postgres_store import PostgresStore

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
REACT_DIST_DIR = BASE_DIR / "react_app" / "dist" / "public"
REACT_ASSETS_DIR = REACT_DIST_DIR / "assets"
INLINE_DASHBOARD_CSS = (
    (STATIC_DIR / "dashboard.css").read_text(encoding="utf-8")
    if (STATIC_DIR / "dashboard.css").exists()
    else ""
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _fmt_dt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return str(value)


def _fmt_money(value: Any) -> str:
    if value is None:
        return "-"
    try:
        numeric = float(value)
    except Exception:
        return "-"
    return f"{numeric:,.2f}"


def _fmt_int(value: Any) -> str:
    if value is None:
        return "0"
    try:
        numeric = int(value)
    except Exception:
        return "0"
    return f"{numeric:,}"


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "-"
    try:
        numeric = float(value)
    except Exception:
        return "-"
    return f"{numeric:.2f}%"


def _payload_excerpt(value: Any) -> str:
    if value is None:
        return "-"
    raw = json.dumps(value, default=str, sort_keys=True)
    return raw if len(raw) <= 180 else f"{raw[:177]}..."


templates.env.filters["fmt_dt"] = _fmt_dt
templates.env.filters["fmt_money"] = _fmt_money
templates.env.filters["fmt_int"] = _fmt_int
templates.env.filters["fmt_pct"] = _fmt_pct
templates.env.filters["payload_excerpt"] = _payload_excerpt

SESSION_KEY = "dashboard_admin"
CSRF_SESSION_KEY = "dashboard_csrf_token"
PUBLIC_PATH_PREFIXES = (
    "/static",
    "/assets",
    "/favicon",
    "/health",
    "/login",
    "/logout",
    "/unauthorized",
)


PAGE_META = {
    "overview": {"title": "Overview", "summary": ""},
    "startup": {"title": "Startup", "summary": ""},
    "warehouse": {"title": "Warehouse", "summary": ""},
    "signals": {"title": "Signals", "summary": ""},
    "trades": {"title": "Trades", "summary": ""},
    "activity": {"title": "Activity", "summary": ""},
    "infra": {"title": "Infra", "summary": ""},
    "about": {
        "title": "About",
        "summary": "Reference guide for the control room pages, metrics, and chart meanings.",
    },
}

ABOUT_SECTIONS = [
    {
        "title": "Overview",
        "summary": "Mission-control snapshot of deployment posture, signal cadence, warehouse readiness, and immediate operator confidence.",
        "href": "/overview",
    },
    {
        "title": "Startup & Gaps",
        "summary": "Tracks replay-to-live handoff, candle gate posture, replay readiness, and gap tolerance before the strategy goes active.",
        "href": "/startup",
    },
    {
        "title": "Warehouse",
        "summary": "Monitors storage depth, freshness, and tolerated versus unresolved data gaps across all supported timeframes.",
        "href": "/warehouse",
    },
    {
        "title": "Signals",
        "summary": "Surfaces detector and signal-state behavior so we can see what the strategy knows, not just what it traded.",
        "href": "/signals",
    },
    {
        "title": "Trades",
        "summary": "Summarizes replay and live trade posture with model mix, lifecycle flow, win rate, and cash performance.",
        "href": "/trades",
    },
    {
        "title": "Activity",
        "summary": "Shows the last 48 hours of signals and trade events, plus daily summaries so recent behavior is readable at a glance.",
        "href": "/activity",
    },
    {
        "title": "Infrastructure",
        "summary": "Checks event persistence, Redis and PostgreSQL health, offsets, snapshots, and integrity guardrails.",
        "href": "/infra",
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.settings = settings
    app.state.pool = await create_pool(settings.postgres_dsn)
    app.state.queries = DashboardQueryService(app.state.pool, settings)
    app.state.redis = Redis.from_url(settings.redis_url) if settings.redis_url else None
    try:
        yield
    finally:
        redis_client: Redis | None = app.state.redis
        if redis_client is not None:
            await redis_client.close()
        await app.state.pool.close()


class AuthGateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        settings = getattr(request.app.state, "settings", get_settings())
        if not settings.require_auth:
            return await call_next(request)

        path = request.url.path
        if path.startswith(PUBLIC_PATH_PREFIXES):
            return await call_next(request)

        had_session = SESSION_KEY in request.session
        current_user = _current_user(request)
        if current_user is not None:
            return await call_next(request)

        if path.startswith("/api/"):
            return JSONResponse({"detail": "Authentication required"}, status_code=401)

        next_path = _safe_next_path(path)
        login_url = "/login"
        session_expired = "&session_expired=1" if had_session else ""
        return RedirectResponse(url=f"{login_url}?next={quote(next_path)}{session_expired}", status_code=307)


app = FastAPI(
    title=get_settings().title,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)
app.add_middleware(AuthGateMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=get_settings().session_secret,
    session_cookie="r75_dashboard_session",
    same_site="lax",
    https_only=get_settings().session_https_only,
    max_age=max(get_settings().session_ttl_seconds, get_settings().remember_ttl_seconds),
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.mount("/assets", StaticFiles(directory=str(REACT_ASSETS_DIR), check_dir=False), name="react-assets")


def _auth_is_available(settings: DashboardSettings) -> bool:
    return bool(settings.admin_username and settings.admin_password)


def _initials(value: str) -> str:
    tokens = [token for token in value.replace("@", " ").replace(".", " ").replace("_", " ").split() if token]
    if not tokens:
        return "OP"
    return "".join(token[0].upper() for token in tokens[:2])


def _safe_next_path(value: str | None) -> str:
    if not value:
        return "/overview"
    if not value.startswith("/") or value.startswith("//"):
        return "/overview"
    return value


def _default_landing(settings: DashboardSettings) -> str:
    return "/" if _react_ui_enabled(settings) else "/overview"


def _build_session_user(settings: DashboardSettings, username: str, remember: bool) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    ttl_seconds = settings.remember_ttl_seconds if remember else settings.session_ttl_seconds
    email = username if "@" in username else settings.admin_username or f"{username}@local"
    return {
        "username": username,
        "display_name": settings.admin_display_name,
        "email": email,
        "role": "admin",
        "initials": _initials(settings.admin_display_name or username),
        "remember": remember,
        "session_start": now.isoformat(),
        "expires_at": int(now.timestamp()) + ttl_seconds,
    }


def _current_user(request: Request) -> dict[str, Any] | None:
    session_user = request.session.get(SESSION_KEY)
    if not isinstance(session_user, dict):
        return None
    expires_at = session_user.get("expires_at")
    if expires_at is not None:
        try:
            if int(expires_at) <= int(datetime.now(timezone.utc).timestamp()):
                request.session.pop(SESSION_KEY, None)
                return None
        except (TypeError, ValueError):
            request.session.pop(SESSION_KEY, None)
            return None
    return session_user


def _ensure_csrf_token(request: Request) -> str:
    token = request.session.get(CSRF_SESSION_KEY)
    if not token:
        token = token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return str(token)


def _extract_csrf_token(request: Request, payload: dict[str, Any] | None = None) -> str | None:
    header_token = request.headers.get("X-CSRF-Token") or request.headers.get("X-CSRFToken")
    if header_token:
        return header_token
    if payload and payload.get("csrf_token"):
        return str(payload["csrf_token"])
    return None


def _validate_csrf(request: Request, payload: dict[str, Any] | None = None) -> bool:
    expected = request.session.get(CSRF_SESSION_KEY)
    if not expected:
        return False
    provided = _extract_csrf_token(request, payload)
    if not provided:
        return False
    return compare_digest(str(expected), str(provided))


def _require_admin(request: Request) -> dict[str, Any] | None:
    current_user = _current_user(request)
    if not current_user:
        return None
    role = str(current_user.get("role", "")).lower()
    return current_user if role == "admin" else None


def _react_ui_enabled(settings: DashboardSettings) -> bool:
    return settings.use_react_ui and REACT_DIST_DIR.exists()


def _react_index_response() -> HTMLResponse | None:
    index_path = REACT_DIST_DIR / "index.html"
    if not index_path.exists():
        return None
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


def _react_file_response(path: str) -> Response | None:
    if not path:
        return None
    target = (REACT_DIST_DIR / path).resolve()
    try:
        if target.is_file() and target.is_relative_to(REACT_DIST_DIR):
            return FileResponse(target)
    except ValueError:
        return None
    return None


async def _kill_switch_state(request: Request) -> dict[str, Any]:
    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return {"enabled": False, "status": "disabled"}
    try:
        val = await redis_client.get("control:kill_switch")
        return {"enabled": val == b"1" or val == "1", "status": "ok"}
    except Exception as exc:
        return {"enabled": False, "status": "error", "error": str(exc)}


def _credentials_match(settings: DashboardSettings, username: str, password: str) -> bool:
    if not _auth_is_available(settings):
        return False
    return compare_digest(username.casefold(), settings.admin_username.casefold()) and compare_digest(
        password,
        settings.admin_password,
    )


def _login_context(
    request: Request,
    *,
    error: dict[str, str] | None = None,
    session_expired: bool = False,
    require_2fa: bool = False,
    prefill_username: str = "",
    remember: bool = False,
    next_path: str | None = None,
) -> dict[str, Any]:
    settings: DashboardSettings = request.app.state.settings
    csrf_token = _ensure_csrf_token(request)
    return {
        "request": request,
        "title": settings.title,
        "inline_dashboard_css": INLINE_DASHBOARD_CSS,
        "env": settings.env,
        "csrf_token": csrf_token,
        "error": error,
        "session_expired": session_expired,
        "require_2fa": require_2fa,
        "prefill_username": prefill_username,
        "remember": remember,
        "next_path": _safe_next_path(next_path),
    }


def _coalesce(mapping: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    if not mapping:
        return default
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return default


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _normalize_direction(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if text == "BUY":
        return "LONG"
    if text == "SELL":
        return "SHORT"
    return text


def _extract_signal_direction(row: dict[str, Any]) -> str:
    payload = _as_dict(row.get("payload"))
    direction = _normalize_direction(
        _coalesce(
            row,
            "direction",
            default=(
                payload.get("direction")
                or payload.get("trade_direction")
                or payload.get("side")
            ),
        )
    )
    if direction:
        return direction
    event_type = str(_coalesce(row, "latest_event_type", "event_type", default="")).strip().lower()
    if event_type in {"candidate", "rejected", "screened_out"}:
        return "Not applicable"
    return "N/A"


def _extract_signal_strength(row: dict[str, Any]) -> float | None:
    payload = _as_dict(row.get("payload"))
    raw = _coalesce(row, "signal_strength", default=payload.get("signal_strength"))
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _seconds_since(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return max(0, int((datetime.now(timezone.utc) - value.astimezone(timezone.utc)).total_seconds()))


def _seconds_from_iso(value: Any) -> int | None:
    return _seconds_since(value)


def _normalize_overview_payload(data: dict[str, Any]) -> dict[str, Any]:
    runtime = data.get("runtime") or {}
    position_summary = data.get("position_summary") or {}
    latest_signal = data.get("latest_signal") or {}
    latest_detector = data.get("latest_detector") or {}
    candle_readiness = data.get("candle_readiness") or []
    signal_breakdown = data.get("signal_breakdown") or []
    signal_state_mix = data.get("signal_state_mix") or []
    summary = data.get("summary") or {}

    total_signal_events = sum(int(row.get("total_events") or 0) for row in signal_breakdown)
    confirmed = sum(int(row.get("total") or 0) for row in signal_state_mix if row.get("latest_event_type") == "confirmed")
    rejected = sum(int(row.get("total") or 0) for row in signal_state_mix if row.get("latest_event_type") == "rejected")
    total_refs = sum(int(row.get("total") or 0) for row in signal_state_mix)
    freshest = summary.get("freshest_timeframe") or {}
    stalest = summary.get("stalest_timeframe") or {}

    warehouse = {
        "total_rows": sum(int(row.get("row_count") or 0) for row in candle_readiness),
        "frame_count": len(candle_readiness),
        "freshest_frame": freshest.get("timeframe"),
        "freshest_age_seconds": _seconds_from_iso(freshest.get("latest_open_time")),
        "stalest_frame": stalest.get("timeframe"),
        "stalest_age_seconds": _seconds_from_iso(stalest.get("latest_open_time")),
        "unresolved_gaps": int(summary.get("unresolved_gaps") or 0),
    }
    is_live = str(runtime.get("mode") or "").lower() != "historical_replay"
    balance = runtime.get("balance")
    initial_balance = runtime.get("initial_balance")
    total_pnl = position_summary.get("total_pnl")
    total_amount = None
    capital_base = initial_balance if initial_balance is not None else balance
    if capital_base is not None:
        try:
            total_amount = float(capital_base) + float(total_pnl or 0)
        except (TypeError, ValueError):
            total_amount = capital_base

    latest_signal_direction = _extract_signal_direction(latest_signal) if latest_signal else "N/A"
    latest_signal_strength = _extract_signal_strength(latest_signal) if latest_signal else None

    return {
        "summary": {
            "is_live": is_live,
            "headline": "Live monitoring active." if is_live else "Replay posture visible.",
            "subline": "Runtime, signal, and warehouse posture are available from the current persistence snapshot.",
            "total_pnl": total_pnl,
            "total_amount": total_amount,
            "win_rate": position_summary.get("win_rate"),
        },
        "latest_snapshot": runtime or None,
        "signals": {
            "total_24h": total_signal_events or total_refs,
            "active_detectors": 1 if latest_detector else 0,
            "model_count": len(signal_breakdown),
            "confirm_rate": round((confirmed / total_refs) * 100, 2) if total_refs else 0.0,
            "confirmed_24h": confirmed,
            "rejected_24h": rejected,
        },
        "warehouse": warehouse,
        "infra": {
            "status": "healthy" if int(summary.get("unresolved_gaps") or 0) == 0 else "attention",
        },
        "active_models": [
            {
                "model_code": row.get("model_code"),
                "timeframe": latest_signal.get("timeframe") or "-",
                "mode": runtime.get("mode") or latest_signal.get("mode") or "live",
            }
            for row in signal_breakdown
        ],
        "recent_signals": [
            {
                "signal_time": latest_signal.get("latest_event_time"),
                "model_code": latest_signal.get("model_code"),
                "timeframe": latest_signal.get("timeframe") or "-",
                "direction": latest_signal_direction,
                "state": latest_signal.get("latest_event_type"),
                "signal_strength": latest_signal_strength,
            }
        ]
        if latest_signal
        else [],
        "open_trades": [],
        "charts": data.get("charts") or {},
    }


def _normalize_startup_payload(data: dict[str, Any]) -> dict[str, Any]:
    handoff = data.get("handoff") or []
    gaps = data.get("gaps") or []
    candles = data.get("candles") or []
    tolerated_gaps = int(_coalesce(data.get("summary"), "tolerated_gaps", default=0) or 0)
    unresolved_gaps = int(_coalesce(data.get("summary"), "unresolved_gaps", default=0) or 0)
    total_audits = len(gaps)
    total_frames = len(handoff)

    timeframe_seconds = {
        "D": 86400,
        "H4": 14400,
        "H1": 3600,
        "M15": 900,
        "M5": 300,
        "M1": 60,
    }

    def _normalize_tf(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        try:
            return normalize_timeframe(text)
        except ValueError:
            return text

    def _normalize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for row in rows:
            tf_norm = _normalize_tf(row.get("timeframe"))
            if tf_norm and tf_norm != row.get("timeframe"):
                row = {**row, "timeframe": tf_norm}
            normalized.append(row)
        return normalized

    handoff = _normalize_rows(handoff)
    gaps = _normalize_rows(gaps)

    def _gap_bars(row: dict[str, Any]) -> int | None:
        bars = _coalesce(row, "gap_bars", "missing_bars")
        if bars is not None:
            return bars
        gap_seconds = _coalesce(row, "gap_seconds")
        tf = _normalize_tf(row.get("timeframe"))
        if gap_seconds is None or tf not in timeframe_seconds:
            return None
        step = timeframe_seconds[tf]
        return max(int(int(gap_seconds) // step), 0)

    gap_audits = [
        {
            "detected_at": _coalesce(row, "updated_at", "detected_at"),
            "timeframe": row.get("timeframe"),
            "gap_start": _coalesce(
                row,
                "gap_start",
                "gap_start_time",
                "start_open_time",
                "start_time",
            ),
            "gap_end": _coalesce(
                row,
                "gap_end",
                "gap_end_time",
                "end_open_time",
                "end_time",
            ),
            "gap_bars": _gap_bars(row),
            "status": (
                "unresolved"
                if row.get("gap_status") == "unresolved_data_gap"
                else "tolerated"
                if row.get("gap_status") == "tolerated_broker_gap"
                else row.get("status") or "resolved"
            ),
            "resolution_method": row.get("resolution_method"),
        }
        for row in gaps
    ]

    startup_events = [
        {
            "event_time": row.get("updated_at"),
            "event_type": row.get("replay_status") or "handoff_check",
            "timeframe": row.get("timeframe"),
            "detail": (
                f"lag={int(row['live_lag_seconds'])}s"
                if row.get("live_lag_seconds") is not None
                else "lag=n/a"
            ),
            "mode": row.get("mode") or "live",
        }
        for row in handoff
    ]

    def _role_value(row: dict[str, Any]) -> str:
        return str(row.get("timeframe_role") or "").strip().lower()

    handoff_timeframes = {row.get("timeframe") for row in handoff if row.get("timeframe")}
    role_required = [row for row in handoff if _role_value(row) == "strategy_required"]
    if role_required:
        required_timeframes = {row.get("timeframe") for row in role_required if row.get("timeframe")}
    else:
        required_timeframes = set(DEFAULT_REQUIRED_TIMEFRAMES)

    if not required_timeframes:
        required_timeframes = set(DEFAULT_REQUIRED_TIMEFRAMES)

    required_ready = sum(
        1 for row in handoff
        if row.get("timeframe") in required_timeframes and row.get("handoff_ready")
    )
    required_total = len(required_timeframes)

    storage_timeframes = handoff_timeframes.difference(required_timeframes)
    storage_ready_now = sum(
        1 for row in handoff
        if row.get("timeframe") in storage_timeframes and row.get("handoff_ready")
    )
    storage_ready_total = len(storage_timeframes)

    strategy_unresolved = len(
        [
            row for row in gaps
            if row.get("gap_status") == "unresolved_data_gap"
            and row.get("timeframe") in required_timeframes
        ]
    )
    strategy_tolerated = len(
        [
            row for row in gaps
            if row.get("gap_status") == "tolerated_broker_gap"
            and row.get("timeframe") in required_timeframes
        ]
    )
    storage_unresolved = len(
        [
            row for row in gaps
            if row.get("gap_status") == "unresolved_data_gap"
            and row.get("timeframe") in storage_timeframes
        ]
    )
    storage_tolerated = len(
        [
            row for row in gaps
            if row.get("gap_status") == "tolerated_broker_gap"
            and row.get("timeframe") in storage_timeframes
        ]
    )

    return {
        "summary": {
            # Readiness is driven by handoff availability; gap audits are advisory only.
            "all_ready": required_total == 0 or (required_ready == required_total),
            "frames_ready": required_ready + storage_ready_now,
            "resolved_gaps": max(total_audits - tolerated_gaps - unresolved_gaps, 0),
            "tolerated_gaps": tolerated_gaps,
            "total_audits": total_audits,
            "total_frames": total_frames,
            "unresolved_gaps": unresolved_gaps,
            "required_ready": required_ready,
            "required_total": required_total,
            "strategy_ready": (required_total == 0 or (required_ready == required_total)),
            "strategy_unresolved_gaps": strategy_unresolved,
            "strategy_tolerated_gaps": strategy_tolerated,
            "warehouse_ready": (
                storage_ready_total == 0
                or (storage_ready_now == storage_ready_total)
            ),
            "warehouse_frames_ready": storage_ready_now,
            "warehouse_frames_total": storage_ready_total,
            "warehouse_unresolved_gaps": storage_unresolved,
            "warehouse_tolerated_gaps": storage_tolerated,
        },
        "latest_gap": gap_audits[0] if gap_audits else None,
        "frame_readiness": [{"timeframe": row.get("timeframe"), "is_ready": bool(row.get("handoff_ready"))} for row in handoff],
        "gap_audits": gap_audits,
        "startup_events": startup_events,
        "charts": data.get("charts") or {},
    }


def _normalize_warehouse_payload(data: dict[str, Any]) -> dict[str, Any]:
    readiness = data.get("readiness") or []
    summary = data.get("summary") or {}
    frame_stats = [
        {
            **row,
            "age_seconds": _coalesce(row, "latest_age_seconds", "age_seconds", default=0),
        }
        for row in readiness
    ]
    freshest = summary.get("freshest_timeframe") or {}
    stalest = summary.get("stalest_timeframe") or {}
    return {
        "summary": {
            "all_fresh": int(summary.get("unresolved_gaps") or 0) == 0,
            "total_rows": int(summary.get("total_rows") or 0),
            "storage_frames": int(summary.get("storage_frames") or len(frame_stats)),
            "freshest_timeframe": freshest,
            "stalest_timeframe": stalest,
        },
        "frame_stats": frame_stats,
        "ingestion_events": [],
        "charts": {
            "rows": _coalesce(data.get("charts"), "coverage", default={"type": "bar", "data": {"labels": [], "datasets": []}}),
            "age": _coalesce(data.get("charts"), "freshness", default={"type": "line", "data": {"labels": [], "datasets": []}}),
        },
    }


def _normalize_signals_payload(data: dict[str, Any]) -> dict[str, Any]:
    signals = data.get("signals") or []
    detectors = data.get("detectors") or []
    latest_signal = data.get("latest_signal") or {}

    model_rollup: dict[tuple[str, str], dict[str, Any]] = {}
    candidates = confirmed = rejected = screened_out = 0
    for row in signals:
        model_code = row.get("model_code") or "unknown"
        timeframe = row.get("timeframe") or "-"
        key = (model_code, timeframe)
        event_type = row.get("latest_event_type") or row.get("state")
        bucket = model_rollup.setdefault(
            key,
            {
                "model_code": model_code,
                "timeframe": timeframe,
                "total_refs": 0,
                "confirmed": 0,
                "rejected": 0,
                "avg_strength_values": [],
            },
        )
        bucket["total_refs"] += 1
        if event_type == "candidate":
            candidates += 1
        elif event_type == "confirmed":
            confirmed += 1
            bucket["confirmed"] += 1
        elif event_type == "rejected":
            rejected += 1
            bucket["rejected"] += 1
        elif event_type == "screened_out":
            screened_out += 1
        strength = row.get("signal_strength")
        if strength is not None:
            bucket["avg_strength_values"].append(float(strength))

    model_stats = []
    for bucket in model_rollup.values():
        total_refs = bucket["total_refs"]
        strengths = bucket.pop("avg_strength_values")
        bucket["confirm_rate"] = round((bucket["confirmed"] / total_refs) * 100, 2) if total_refs else 0.0
        bucket["avg_strength"] = round(sum(strengths) / len(strengths), 2) if strengths else None
        model_stats.append(bucket)

    signal_log = [
        {
            "signal_time": row.get("latest_event_time"),
            "model_code": row.get("model_code") or "unknown",
            "timeframe": row.get("timeframe") or "-",
            "direction": _extract_signal_direction(row),
            "state": row.get("latest_event_type"),
            "signal_strength": _extract_signal_strength(row),
            "mode": row.get("mode") or "live",
            "signal_ref": row.get("signal_ref") or "-",
        }
        for row in signals
    ]
    total_refs = len(signals)
    return {
        "summary": {
            "pipeline_healthy": total_refs > 0 or len(detectors) > 0,
            "active_detectors": len(detectors),
            "total_refs": total_refs,
            "candidates": candidates,
            "confirmed": confirmed,
            "rejected": rejected,
            "screened_out": screened_out,
            "passed_to_confirm": confirmed + rejected,
            "confirm_rate": round((confirmed / total_refs) * 100, 2) if total_refs else 0.0,
            "model_count": len(model_stats),
        },
        "latest_signal": {
            "signal_time": latest_signal.get("latest_event_time"),
            "signal_ref": latest_signal.get("signal_ref") or "-",
            "model_code": latest_signal.get("model_code") or "unknown",
            "timeframe": latest_signal.get("timeframe") or "-",
            "direction": _extract_signal_direction(latest_signal),
            "state": latest_signal.get("latest_event_type"),
            "signal_strength": _extract_signal_strength(latest_signal),
            "mode": latest_signal.get("mode") or "live",
        }
        if latest_signal
        else None,
        "model_stats": model_stats,
        "signal_log": signal_log,
        "charts": data.get("charts") or {},
    }


def _normalize_trades_payload(data: dict[str, Any]) -> dict[str, Any]:
    summary = dict(data.get("summary") or {})
    positions = data.get("positions") or []
    latest_snapshot = data.get("latest_snapshot") or None
    open_positions = []
    recent_closed = []
    wins: list[float] = []
    losses: list[float] = []
    hold_minutes: list[float] = []

    for row in positions:
        metadata = _as_dict(row.get("metadata"))
        pnl = row.get("pnl_cash")
        if pnl is not None:
            pnl = float(pnl)
            if pnl > 0:
                wins.append(pnl)
            elif pnl < 0:
                losses.append(pnl)
        entry_time = row.get("entry_time")
        exit_time = row.get("exit_time")
        if entry_time and exit_time:
            try:
                start = datetime.fromisoformat(str(entry_time).replace("Z", "+00:00"))
                end = datetime.fromisoformat(str(exit_time).replace("Z", "+00:00"))
                hold_minutes.append(max((end - start).total_seconds() / 60, 0))
            except ValueError:
                pass

        direction = _normalize_direction(
            _coalesce(
                row,
                "direction",
                default=(
                    metadata.get("direction")
                    or metadata.get("side")
                    or metadata.get("trade_direction")
                ),
            )
        ) or "N/A"

        normalized = {
            "open_time": entry_time,
            "close_time": exit_time,
            "model_code": row.get("model_code") or "unknown",
            "timeframe": row.get("timeframe") or metadata.get("timeframe") or "-",
            "direction": direction,
            "entry_price": row.get("entry_price"),
            "stake_amount": _coalesce(row, "stake_amount", default=metadata.get("stake_amount")),
            "requested_lot_size": metadata.get("requested_lot_size"),
            "executed_lot_size": metadata.get("executed_lot_size"),
            "unrealised_pnl": row.get("pnl_cash"),
            "pnl_cash": row.get("pnl_cash"),
            "result": "win" if (row.get("pnl_cash") or 0) > 0 else "loss" if (row.get("pnl_cash") or 0) < 0 else "flat",
            "contract_id": row.get("contract_id"),
        }
        if row.get("status") == "ACTIVE":
            open_positions.append(normalized)
        else:
            recent_closed.append(normalized)

    summary.setdefault("avg_win", round(sum(wins) / len(wins), 2) if wins else None)
    summary.setdefault("avg_loss", round(sum(losses) / len(losses), 2) if losses else None)
    summary.setdefault("avg_hold_minutes", round(sum(hold_minutes) / len(hold_minutes), 2) if hold_minutes else None)
    return {
        "summary": summary,
        "latest_snapshot": latest_snapshot,
        "open_positions": open_positions,
        "recent_closed": recent_closed[:20],
        "charts": data.get("charts") or {},
    }


def _normalize_activity_payload(data: dict[str, Any]) -> dict[str, Any]:
    daily_summary = []
    for row in data.get("daily_summary") or []:
        daily_summary.append(
            {
                **row,
                "confirmed_signals": row.get("confirmed"),
                "rejected_signals": row.get("rejected"),
                "wins": row.get("wins"),
                "losses": row.get("losses"),
            }
        )
    timeline = []
    for row in data.get("timeline") or []:
        direction = row.get("direction")
        if not direction:
            direction = "Not applicable" if row.get("source_kind") == "signal" else "N/A"
        timeline.append(
            {
                **row,
                "timeframe": row.get("timeframe") or ("Not applicable" if row.get("source_kind") == "signal" else "N/A"),
                "direction": direction,
                "detail": row.get("detail") or _payload_excerpt(row.get("payload")),
            }
        )
    latest_activity = data.get("latest_activity") or (timeline[0] if timeline else None)
    return {
        "summary": data.get("summary") or {},
        "latest_activity": latest_activity,
        "timeline": timeline,
        "daily_summary": daily_summary,
        "charts": data.get("charts") or {},
    }


def _base_context(request: Request, page: str) -> dict[str, Any]:
    settings: DashboardSettings = request.app.state.settings
    page_meta = PAGE_META.get(page, {"title": page.capitalize(), "summary": ""})
    page_summary = page_meta["summary"] if page == "about" else ""
    return {
        "request": request,
        "title": settings.title,
        "page": page,
        "page_title": page_meta["title"],
        "page_summary": page_summary,
        "refresh_seconds": settings.refresh_seconds,
        "strategy_code": settings.strategy_code,
        "symbol": settings.symbol,
        "env": settings.env,
        "current_user": _current_user(request),
        "utc_now": datetime.now(timezone.utc),
        "inline_dashboard_css": INLINE_DASHBOARD_CSS,
        "csrf_token": _ensure_csrf_token(request),
        "about_sections": ABOUT_SECTIONS if page == "about" else [],
    }


async def _control_state(request: Request) -> dict[str, Any]:
    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return {"enabled": False, "status": "disabled"}
    try:
        def _decode(val: Any) -> str | None:
            if val is None:
                return None
            if isinstance(val, (bytes, bytearray)):
                return val.decode("utf-8", errors="ignore")
            return str(val)

        execution_mode = _decode(await redis_client.get("control:execution_mode"))
        execution_effective = _decode(await redis_client.get("control:execution_effective"))
        execution_enabled = _decode(await redis_client.get("control:execution_enabled"))
        kill_switch = _decode(await redis_client.get("control:kill_switch"))
        pause = _decode(await redis_client.get("control:pause"))
        return {
            "enabled": True,
            "status": "ok",
            "execution_mode": execution_mode or "detect_only",
            "execution_effective": execution_effective or execution_mode or "detect_only",
            "execution_enabled": execution_enabled == "1",
            "kill_switch": kill_switch == "1",
            "pause": pause == "1",
        }
    except Exception as exc:
        return {"enabled": True, "status": "error", "error": str(exc)}


async def _redis_health(request: Request) -> dict[str, Any]:
    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return {"enabled": False, "status": "disabled"}
    try:
        pong = await redis_client.ping()
        return {"enabled": True, "status": "ok" if pong else "degraded"}
    except Exception as exc:
        return {"enabled": True, "status": "error", "error": str(exc)}


@app.get("/", include_in_schema=False)
async def root(request: Request) -> Response:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    return RedirectResponse(url="/overview", status_code=307)


@app.get("/health", name="health")
async def health(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    payload = await queries.fetch_health()
    payload["redis"] = await _redis_health(request)
    return JSONResponse(payload)


@app.get("/login", response_class=HTMLResponse, name="login")
async def login(request: Request) -> Response:
    settings: DashboardSettings = request.app.state.settings
    if _current_user(request) is not None:
        return RedirectResponse(
            url=_safe_next_path(request.query_params.get("next") or _default_landing(settings)),
            status_code=303,
        )
    context = _login_context(
        request,
        session_expired=request.query_params.get("session_expired") == "1",
        next_path=request.query_params.get("next") or _default_landing(settings),
    )
    if not _auth_is_available(settings):
        context["error"] = {
            "title": "Authentication not configured",
            "message": "Set DASHBOARD_ADMIN_USERNAME and DASHBOARD_ADMIN_PASSWORD before enabling protected access.",
        }
    return templates.TemplateResponse("login.html", context)


@app.post("/login", response_class=HTMLResponse, name="login_post")
async def login_post(request: Request) -> Response:
    settings: DashboardSettings = request.app.state.settings
    raw_form = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    username = raw_form.get("username", [""])[0].strip()
    password = raw_form.get("password", [""])[0]
    remember = "remember" in raw_form
    next_path = _safe_next_path(
        raw_form.get("next", [""])[0]
        or request.query_params.get("next", "")
        or _default_landing(settings)
    )

    if _credentials_match(settings, username, password):
        request.session.clear()
        request.session[SESSION_KEY] = _build_session_user(settings, username, remember)
        return RedirectResponse(url=next_path, status_code=303)

    context = _login_context(
        request,
        error={
            "title": "Access denied",
            "message": "The username or password you entered is incorrect. Please try again.",
        },
        prefill_username=username,
        remember=remember,
        next_path=next_path,
    )
    if not _auth_is_available(settings):
        context["error"] = {
            "title": "Authentication not configured",
            "message": "Set DASHBOARD_ADMIN_USERNAME and DASHBOARD_ADMIN_PASSWORD before enabling protected access.",
        }
    return templates.TemplateResponse("login.html", context, status_code=401)


@app.post("/login/2fa", response_class=HTMLResponse, name="login_2fa")
async def login_2fa(request: Request) -> HTMLResponse:
    context = _login_context(
        request,
        error={
            "title": "Two-factor verification is not enabled",
            "message": "This dashboard currently uses single-factor admin login only.",
        },
        require_2fa=False,
        next_path=request.query_params.get("next"),
    )
    return templates.TemplateResponse("login.html", context, status_code=400)


@app.get("/forgot-password", include_in_schema=False, name="forgot_password")
async def forgot_password() -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=303)


@app.get("/logout", include_in_schema=False, name="logout")
async def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    settings: DashboardSettings = request.app.state.settings
    target = "/login" if settings.require_auth else _default_landing(settings)
    return RedirectResponse(url=target, status_code=303)


@app.get("/unauthorized", response_class=HTMLResponse, name="unauthorized")
async def unauthorized_page(request: Request) -> HTMLResponse:
    context = {
        "request": request,
        "inline_dashboard_css": INLINE_DASHBOARD_CSS,
        "utc_now": datetime.now(timezone.utc),
        "state": request.query_params.get("state", "denied"),
        "maintenance_eta": request.query_params.get("eta"),
    }
    return templates.TemplateResponse("unauthorized.html", context)


@app.get("/overview", response_class=HTMLResponse, name="overview")
async def overview_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_overview_payload(await queries.fetch_overview())
    context = _base_context(request, "overview")
    context["control_state"] = await _control_state(request)
    context["kill_switch"] = await _kill_switch_state(request)
    context["data"] = data
    return templates.TemplateResponse("overview.html", context)


@app.get("/startup", response_class=HTMLResponse, name="startup")
async def startup_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_startup_payload(await queries.fetch_startup())
    context = _base_context(request, "startup")
    context["control_state"] = await _control_state(request)
    context["data"] = data
    return templates.TemplateResponse("startup.html", context)


@app.get("/warehouse", response_class=HTMLResponse, name="warehouse")
async def warehouse_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_warehouse_payload(await queries.fetch_warehouse())
    context = _base_context(request, "warehouse")
    context["control_state"] = await _control_state(request)
    context["data"] = data
    return templates.TemplateResponse("warehouse.html", context)


@app.get("/signals", response_class=HTMLResponse, name="signals")
async def signals_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_signals_payload(await queries.fetch_signals())
    context = _base_context(request, "signals")
    context["control_state"] = await _control_state(request)
    context["data"] = data
    return templates.TemplateResponse("signals.html", context)


@app.get("/trades", response_class=HTMLResponse, name="trades")
async def trades_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_trades_payload(await queries.fetch_trades())
    context = _base_context(request, "trades")
    context["control_state"] = await _control_state(request)
    context["data"] = data
    return templates.TemplateResponse("trades.html", context)


@app.get("/activity", response_class=HTMLResponse, name="activity")
async def activity_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    data = _normalize_activity_payload(await queries.fetch_activity())
    context = _base_context(request, "activity")
    context["control_state"] = await _control_state(request)
    context["data"] = data
    return templates.TemplateResponse("activity.html", context)


@app.get("/infra", response_class=HTMLResponse, name="infra")
async def infra_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    queries: DashboardQueryService = request.app.state.queries
    persistence = await queries.fetch_persistence()
    integrity = await queries.fetch_integrity()
    context = _base_context(request, "infra")
    context["control_state"] = await _control_state(request)
    context["data"] = {"persistence": persistence, "integrity": integrity, "redis": await _redis_health(request)}
    return templates.TemplateResponse("infra.html", context)


@app.get("/about", response_class=HTMLResponse, name="about")
async def about_page(request: Request) -> HTMLResponse:
    settings: DashboardSettings = request.app.state.settings
    if _react_ui_enabled(settings):
        index = _react_index_response()
        if index is not None:
            return index
    context = _base_context(request, "about")
    context["control_state"] = await _control_state(request)
    return templates.TemplateResponse("about.html", context)


def _admin_action_response(message: str, *, action_id: int | None = None, status_code: int = HTTP_202_ACCEPTED) -> JSONResponse:
    payload: dict[str, Any] = {"status": "accepted", "message": message}
    if action_id is not None:
        payload["action_id"] = action_id
    return JSONResponse(payload, status_code=status_code)


async def _run_admin_action(
    request: Request,
    *,
    action: str,
    payload: dict[str, Any],
    runner: callable,
) -> JSONResponse:
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    queries: DashboardQueryService = request.app.state.queries
    action_id = await queries.record_admin_action_start(
        action=action,
        requested_by=str(admin.get("username") or admin.get("email") or "admin"),
        meta=payload,
    )

    async def _task() -> None:
        try:
            result = await runner()
            await queries.record_admin_action_finish(action_id=action_id, status="success", result=result)
        except Exception as exc:  # pragma: no cover - logging only
            await queries.record_admin_action_finish(action_id=action_id, status="error", error=str(exc))

    asyncio.create_task(_task())
    return _admin_action_response(f"{action.replace('_', ' ').title()} started.", action_id=action_id)


async def _pg_store(settings: DashboardSettings) -> PostgresStore:
    if not settings.postgres_dsn:
        raise RuntimeError("POSTGRES_URL is required")
    pg = PostgresStore(dsn=settings.postgres_dsn)
    await pg.connect()
    await pg.ensure_schema()
    return pg


@app.post("/api/admin/fix_gaps")
async def admin_fix_gaps(request: Request) -> JSONResponse:
    payload = await request.json()
    settings: DashboardSettings = request.app.state.settings

    async def runner() -> dict[str, Any]:
        pg = await _pg_store(settings)
        try:
            history_days = max(1, int(payload.get("history_days") or int(payload.get("CANDLE_HISTORY_DAYS", 365))))
            timeframes = parse_timeframes(payload.get("timeframes"), default=DEFAULT_REQUIRED_TIMEFRAMES)
            gaps, tolerated = await find_blocking_history_gaps(
                pg,
                symbol=settings.symbol,
                history_days=history_days,
                timeframes=timeframes,
            )
            deriv_app_id = payload.get("DERIV_APP_ID") or os.getenv("DERIV_APP_ID") or "1089"
            deriv_api_token = payload.get("DERIV_API_TOKEN") or os.getenv("DERIV_API_TOKEN") or ""
            healed = await heal_gaps_from_deriv(
                pg,
                symbol=settings.symbol,
                gaps=gaps,
                deriv_app_id=deriv_app_id,
                deriv_api_token=deriv_api_token,
                batch_size=int(payload.get("CANDLE_BACKFILL_BATCH") or 5000),
            )
            return {
                "gaps_found": len(gaps),
                "tolerated": len(tolerated),
                "healed": healed,
            }
        finally:
            await pg.close()

    return await _run_admin_action(request, action="fix_gaps", payload=payload, runner=runner)


@app.post("/api/admin/heal_runtime_gaps")
async def admin_heal_runtime_gaps(request: Request) -> JSONResponse:
    payload = await request.json()
    settings: DashboardSettings = request.app.state.settings

    async def runner() -> dict[str, Any]:
        pg = await _pg_store(settings)
        try:
            history_days = max(1, int(payload.get("history_days") or int(os.getenv("CANDLE_HISTORY_DAYS", 365))))
            m1_runtime_window_days = max(
                1, int(payload.get("M1_RUNTIME_WINDOW_DAYS") or int(os.getenv("M1_RUNTIME_WINDOW_DAYS", 30)))
            )
            timeframes = parse_timeframes(payload.get("timeframes"), default=DEFAULT_REQUIRED_TIMEFRAMES)
            frames = await load_runtime_dataframes(
                pg,
                symbol=settings.symbol,
                history_days=history_days,
                m1_runtime_window_days=m1_runtime_window_days,
                timeframes=timeframes,
            )
            gaps = find_runtime_gaps(frames)
            deriv_app_id = payload.get("DERIV_APP_ID") or os.getenv("DERIV_APP_ID") or "1089"
            deriv_api_token = payload.get("DERIV_API_TOKEN") or os.getenv("DERIV_API_TOKEN") or ""
            healed = await heal_gaps_from_deriv(
                pg,
                symbol=settings.symbol,
                gaps=gaps,
                deriv_app_id=deriv_app_id,
                deriv_api_token=deriv_api_token,
                batch_size=int(payload.get("CANDLE_BACKFILL_BATCH") or 5000),
            )

            frames_after = await load_runtime_dataframes(
                pg,
                symbol=settings.symbol,
                history_days=history_days,
                m1_runtime_window_days=m1_runtime_window_days,
                timeframes=timeframes,
            )
            frames_by_tf: dict[str, Any] = {}
            for label, df in frames_after.items():
                tf = LABEL_TO_TF.get(label)
                if not tf:
                    continue
                frames_by_tf[normalize_timeframe(tf)] = df

            audit_summary: dict[str, dict[str, int]] = {}
            for tf in timeframes:
                tf_norm = normalize_timeframe(tf)
                df = frames_by_tf.get(tf_norm)
                gaps_tf = detect_gaps(df, tf_norm) if df is not None else []
                segments = [
                    MissingSegment(
                        timeframe=tf_norm,
                        start_epoch_s=int(gap.prev_epoch_s),
                        end_epoch_s=int(gap.next_epoch_s),
                        kind="internal",
                        gap_seconds=int(gap.gap_seconds),
                    )
                    for gap in gaps_tf
                ]
                tolerated, blocking = classify_tolerated_segments(
                    segments,
                    frames_by_timeframe=frames_by_tf,
                )
                rows: list[dict[str, Any]] = []
                for detail in tolerated:
                    rows.append(
                        {
                            "gap_kind": "runtime_gap",
                            "gap_status": "tolerated_broker_gap",
                            "start_ms": int(detail["start_epoch_s"]) * 1000,
                            "end_ms": int(detail["end_epoch_s"]) * 1000,
                            "gap_seconds": int(detail["gap_seconds"]),
                            "supported_by": detail.get("supported_by"),
                            "details": {
                                "scope": "runtime",
                                "bucket": "admin",
                                "reason": "dashboard_heal_runtime_gaps",
                                "tolerance_reason": detail.get("tolerance_reason"),
                            },
                        }
                    )
                for segment in blocking:
                    rows.append(
                        {
                            "gap_kind": "runtime_gap",
                            "gap_status": "unresolved_data_gap",
                            "start_ms": int(segment.start_epoch_s) * 1000,
                            "end_ms": int(segment.end_epoch_s) * 1000,
                            "gap_seconds": int(segment.gap_seconds),
                            "supported_by": None,
                            "details": {
                                "scope": "runtime",
                                "bucket": "admin",
                                "reason": "dashboard_heal_runtime_gaps",
                            },
                        }
                    )
                await pg.replace_gap_audits(
                    symbol=settings.symbol,
                    timeframe=tf_norm,
                    mode="live_detection",
                    detected_by="runtime_gap_check",
                    rows=rows,
                )
                audit_summary[tf_norm] = {"tolerated": len(tolerated), "blocking": len(blocking)}

            return {
                "gaps_found": len(gaps),
                "healed": healed,
                "audit": audit_summary,
            }
        finally:
            await pg.close()

    return await _run_admin_action(request, action="heal_runtime_gaps", payload=payload, runner=runner)


@app.post("/api/admin/replay")
async def admin_replay(request: Request) -> JSONResponse:
    payload = await request.json()
    settings: DashboardSettings = request.app.state.settings

    async def runner() -> dict[str, Any]:
        pg = await _pg_store(settings)
        try:
            required = parse_timeframes(payload.get("timeframes"), default=DEFAULT_REQUIRED_TIMEFRAMES)
            summary = await run_historical_replay_once(
                pg,
                symbol=settings.symbol,
                strategy_code=settings.strategy_code,
                required_timeframes=required,
                initial_balance=float(payload.get("initial_balance") or 10000.0),
                mode=str(payload.get("mode") or "historical_replay"),
                persist_detector_records=bool(payload.get("persist_detectors") or False),
            )
            return summary
        finally:
            await pg.close()

    return await _run_admin_action(request, action="replay", payload=payload, runner=runner)


@app.post("/api/admin/kill_switch")
async def admin_kill_switch(request: Request) -> JSONResponse:
    payload = await request.json()
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return JSONResponse({"detail": "Redis is not configured"}, status_code=HTTP_503_SERVICE_UNAVAILABLE)

    enabled = bool(payload.get("enabled"))
    await redis_client.set("control:kill_switch", "1" if enabled else "0")

    queries: DashboardQueryService = request.app.state.queries
    action_id = await queries.record_admin_action_start(
        action="kill_switch",
        requested_by=str(admin.get("username") or admin.get("email") or "admin"),
        meta={"enabled": enabled},
    )
    await queries.record_admin_action_finish(
        action_id=action_id,
        status="success",
        result={"enabled": enabled},
    )
    return JSONResponse({"status": "success", "enabled": enabled})


@app.post("/api/admin/pause")
async def admin_pause(request: Request) -> JSONResponse:
    payload = await request.json()
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return JSONResponse({"detail": "Redis is not configured"}, status_code=HTTP_503_SERVICE_UNAVAILABLE)

    enabled = bool(payload.get("enabled"))
    await redis_client.set("control:pause", "1" if enabled else "0")

    queries: DashboardQueryService = request.app.state.queries
    action_id = await queries.record_admin_action_start(
        action="pause",
        requested_by=str(admin.get("username") or admin.get("email") or "admin"),
        meta={"enabled": enabled},
    )
    await queries.record_admin_action_finish(
        action_id=action_id,
        status="success",
        result={"enabled": enabled},
    )
    return JSONResponse({"status": "success", "enabled": enabled})


@app.post("/api/admin/execution_mode")
async def admin_execution_mode(request: Request) -> JSONResponse:
    payload = await request.json()
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    redis_client: Redis | None = request.app.state.redis
    if redis_client is None:
        return JSONResponse({"detail": "Redis is not configured"}, status_code=HTTP_503_SERVICE_UNAVAILABLE)

    mode = str(payload.get("mode") or "detect_only").strip().lower()
    await redis_client.set("control:execution_mode", mode)

    queries: DashboardQueryService = request.app.state.queries
    action_id = await queries.record_admin_action_start(
        action="execution_mode",
        requested_by=str(admin.get("username") or admin.get("email") or "admin"),
        meta={"mode": mode},
    )
    await queries.record_admin_action_finish(
        action_id=action_id,
        status="success",
        result={"mode": mode},
    )
    return JSONResponse({"status": "success", "mode": mode})


@app.post("/api/admin/contract_proposals")
async def admin_contract_proposals(request: Request) -> JSONResponse:
    payload = await request.json()
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    contract_ids = payload.get("contract_ids") or []
    if not isinstance(contract_ids, list):
        return JSONResponse({"detail": "contract_ids must be a list"}, status_code=HTTP_400_BAD_REQUEST)

    client = ExecutionDerivClient()
    await client.connect()
    try:
        results: dict[str, Any] = {}
        for contract_id in contract_ids:
            cid = str(contract_id)
            response = await client.send({"proposal_open_contract": 1, "contract_id": cid})
            if "error" in response:
                results[cid] = {"error": response["error"]}
            else:
                results[cid] = response.get("proposal_open_contract") or {}
        return JSONResponse({"status": "success", "contracts": results})
    finally:
        await client.disconnect()


@app.post("/api/admin/stake_limits")
async def admin_stake_limits(request: Request) -> JSONResponse:
    payload = await request.json()
    admin = _require_admin(request)
    if not admin:
        return JSONResponse({"detail": "Admin authentication required"}, status_code=HTTP_401_UNAUTHORIZED)
    if not _validate_csrf(request, payload):
        return JSONResponse({"detail": "Invalid CSRF token"}, status_code=HTTP_403_FORBIDDEN)

    settings: DashboardSettings = request.app.state.settings
    symbol = str(payload.get("symbol") or settings.symbol).strip().upper()
    contract_types = payload.get("contract_types") or ["CALL", "PUT", "MULTUP", "MULTDOWN"]
    if not isinstance(contract_types, list):
        return JSONResponse({"detail": "contract_types must be a list"}, status_code=HTTP_400_BAD_REQUEST)

    client = ExecutionDerivClient()
    await client.connect()
    try:
        limits: dict[str, dict[str, Any]] = {}
        for contract_type in contract_types:
            ct = str(contract_type).strip().upper()
            limits[ct] = {
                "min": await client.get_minimum_stake(symbol=symbol, contract_type=ct),
                "max": await client.get_maximum_stake(symbol=symbol, contract_type=ct),
            }
        return JSONResponse(
            {
                "status": "success",
                "symbol": symbol,
                "limits": limits,
            }
        )
    finally:
        await client.disconnect()


@app.post("/api/admin/audit_integrity")
async def admin_audit_integrity(request: Request) -> JSONResponse:
    payload = await request.json()
    settings: DashboardSettings = request.app.state.settings

    async def runner() -> dict[str, Any]:
        pg = await _pg_store(settings)
        try:
            history_days = max(1, int(payload.get("history_days") or int(payload.get("CANDLE_HISTORY_DAYS", 365))))
            timeframes = parse_timeframes(payload.get("timeframes"), default=DEFAULT_REQUIRED_TIMEFRAMES)
            gaps, tolerated = await find_blocking_history_gaps(
                pg,
                symbol=settings.symbol,
                history_days=history_days,
                timeframes=timeframes,
            )
            return {
                "gaps_found": len(gaps),
                "tolerated": len(tolerated),
            }
        finally:
            await pg.close()

    return await _run_admin_action(request, action="audit_integrity", payload=payload, runner=runner)


@app.post("/api/admin/refresh_candles")
async def admin_refresh_candles(request: Request) -> JSONResponse:
    payload = await request.json()
    settings: DashboardSettings = request.app.state.settings
    timeframe = normalize_timeframe(str(payload.get("timeframe") or "M15"))

    async def runner() -> dict[str, Any]:
        pg = await _pg_store(settings)
        try:
            history_days = max(1, int(payload.get("history_days") or int(payload.get("CANDLE_HISTORY_DAYS", 365))))
            inserted = await backfill_deriv_delta(
                pg,
                symbol=settings.symbol,
                timeframes=(timeframe,),
                history_days=history_days,
                batch_size=int(payload.get("CANDLE_BACKFILL_BATCH") or 5000),
                deriv_app_id=payload.get("DERIV_APP_ID") or "1089",
                deriv_api_token=payload.get("DERIV_API_TOKEN") or "",
            )
            return {"timeframe": timeframe, "inserted": inserted}
        finally:
            await pg.close()

    return await _run_admin_action(request, action="refresh_candles", payload=payload, runner=runner)


@app.get("/api/session")
async def session_api(request: Request) -> JSONResponse:
    settings: DashboardSettings = request.app.state.settings
    return JSONResponse(
        {
            "csrf_token": _ensure_csrf_token(request),
            "user": _current_user(request),
            "env": settings.env,
            "symbol": settings.symbol,
            "strategy_code": settings.strategy_code,
            "control_state": await _control_state(request),
        }
    )


@app.get("/api/overview")
async def overview_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    return JSONResponse(await queries.fetch_overview())


@app.get("/api/startup")
async def startup_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    return JSONResponse(await queries.fetch_startup())


@app.get("/api/candles")
async def candles_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    return JSONResponse(await queries.fetch_warehouse())


@app.get("/api/gaps")
async def gaps_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    warehouse = await queries.fetch_warehouse()
    return JSONResponse({"generated_at": warehouse["generated_at"], "gaps": warehouse["gaps"], "gap_summary": warehouse["gap_summary"]})


@app.get("/api/detectors")
async def detectors_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_signals()
    return JSONResponse({"generated_at": data["generated_at"], "detectors": data["detectors"], "detector_mix": data["detector_mix"]})


@app.get("/api/signals")
async def signals_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_signals()
    return JSONResponse({"generated_at": data["generated_at"], "signals": data["signals"], "signal_event_mix": data["signal_event_mix"]})


@app.get("/api/trades")
async def trades_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    return JSONResponse(await queries.fetch_trades())


@app.get("/api/activity")
async def activity_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    return JSONResponse(await queries.fetch_activity())


@app.get("/api/persistence")
async def persistence_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_persistence()
    data["redis"] = await _redis_health(request)
    return JSONResponse(data)


@app.get("/api/integrity")
async def integrity_api(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_integrity()
    data["redis"] = await _redis_health(request)
    return JSONResponse(data)


@app.get("/ui")
@app.get("/ui/{full_path:path}")
async def react_ui(request: Request, full_path: str = "") -> Response:
    settings: DashboardSettings = request.app.state.settings
    if not _react_ui_enabled(settings):
        return RedirectResponse(url=_default_landing(settings), status_code=307)

    file_response = _react_file_response(full_path)
    if file_response is not None:
        return file_response

    index = _react_index_response()
    if index is not None:
        return index
    return RedirectResponse(url=_default_landing(settings), status_code=307)


@app.get("/{full_path:path}", include_in_schema=False)
async def react_fallback(request: Request, full_path: str) -> Response:
    settings: DashboardSettings = request.app.state.settings
    if not _react_ui_enabled(settings):
        return RedirectResponse(url="/overview", status_code=307)

    if full_path.startswith(("api", "static", "assets")):
        return RedirectResponse(url="/overview", status_code=307)

    file_response = _react_file_response(full_path)
    if file_response is not None:
        return file_response

    index = _react_index_response()
    if index is not None:
        return index
    return RedirectResponse(url="/overview", status_code=307)
