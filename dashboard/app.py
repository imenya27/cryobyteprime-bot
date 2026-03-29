from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from redis.asyncio import Redis

from dashboard.config import DashboardSettings, get_settings
from dashboard.db import create_pool
from dashboard.queries import DashboardQueryService

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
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
    except (TypeError, ValueError):
        return str(value)
    return f"{numeric:,.2f}"


def _fmt_int(value: Any) -> str:
    if value is None:
        return "0"
    try:
        numeric = int(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{numeric:,}"


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "-"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value)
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


PAGE_META = {
    "overview": {
        "title": "Overview",
        "summary": "Mission-control snapshot of deployment posture, signal cadence, warehouse readiness, and immediate operator confidence.",
    },
    "startup": {
        "title": "Startup",
        "summary": "Tracks replay-to-live handoff, candle gate posture, replay readiness, and gap tolerance before the strategy goes active.",
    },
    "warehouse": {
        "title": "Warehouse",
        "summary": "Monitors storage depth, freshness, and tolerated versus unresolved data gaps across all supported timeframes.",
    },
    "signals": {
        "title": "Signals",
        "summary": "Surfaces detector and signal-state behavior so we can see what the strategy knows, not just what it traded.",
    },
    "trades": {
        "title": "Trades",
        "summary": "Summarizes replay and live trade posture with model mix, lifecycle flow, win rate, and cash performance.",
    },
    "activity": {
        "title": "Activity",
        "summary": "Shows the last 48 hours of signals and trade events, plus daily summaries so recent behavior is readable at a glance.",
    },
    "infra": {
        "title": "Infra",
        "summary": "Checks event persistence, Redis and PostgreSQL health, offsets, snapshots, and integrity guardrails.",
    },
}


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


app = FastAPI(
    title=get_settings().title,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _base_context(request: Request, page: str) -> dict[str, Any]:
    settings: DashboardSettings = request.app.state.settings
    page_meta = PAGE_META.get(page, {"title": page.capitalize(), "summary": ""})
    return {
        "request": request,
        "title": settings.title,
        "page": page,
        "page_title": page_meta["title"],
        "page_summary": page_meta["summary"],
        "refresh_seconds": settings.refresh_seconds,
        "strategy_code": settings.strategy_code,
        "symbol": settings.symbol,
        "utc_now": datetime.now(timezone.utc),
        "inline_dashboard_css": INLINE_DASHBOARD_CSS,
    }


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
async def root() -> RedirectResponse:
    return RedirectResponse(url="/overview", status_code=307)


@app.get("/health")
async def health(request: Request) -> JSONResponse:
    queries: DashboardQueryService = request.app.state.queries
    payload = await queries.fetch_health()
    payload["redis"] = await _redis_health(request)
    return JSONResponse(payload)


@app.get("/overview", response_class=HTMLResponse)
async def overview_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_overview()
    context = _base_context(request, "overview")
    context["data"] = data
    return templates.TemplateResponse("overview.html", context)


@app.get("/startup", response_class=HTMLResponse)
async def startup_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_startup()
    context = _base_context(request, "startup")
    context["data"] = data
    return templates.TemplateResponse("startup.html", context)


@app.get("/warehouse", response_class=HTMLResponse)
async def warehouse_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_warehouse()
    context = _base_context(request, "warehouse")
    context["data"] = data
    return templates.TemplateResponse("warehouse.html", context)


@app.get("/signals", response_class=HTMLResponse)
async def signals_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_signals()
    context = _base_context(request, "signals")
    context["data"] = data
    return templates.TemplateResponse("signals.html", context)


@app.get("/trades", response_class=HTMLResponse)
async def trades_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_trades()
    context = _base_context(request, "trades")
    context["data"] = data
    return templates.TemplateResponse("trades.html", context)


@app.get("/activity", response_class=HTMLResponse)
async def activity_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    data = await queries.fetch_activity()
    context = _base_context(request, "activity")
    context["data"] = data
    return templates.TemplateResponse("activity.html", context)


@app.get("/infra", response_class=HTMLResponse)
async def infra_page(request: Request) -> HTMLResponse:
    queries: DashboardQueryService = request.app.state.queries
    persistence = await queries.fetch_persistence()
    integrity = await queries.fetch_integrity()
    context = _base_context(request, "infra")
    context["data"] = {"persistence": persistence, "integrity": integrity, "redis": await _redis_health(request)}
    return templates.TemplateResponse("infra.html", context)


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
