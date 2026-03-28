"""
Project path: services/candle_backfill_service.py

Candle warehouse backfill utilities and service entrypoint.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

import pandas as pd
import structlog
import websockets
from dotenv import load_dotenv

from core.data_loader import CSVDataLoader
from src.data.integrity import has_critical_issues
from src.persistence.candle_history import (
    DEFAULT_STORAGE_TIMEFRAMES,
    DEFAULT_REQUIRED_TIMEFRAMES,
    GapInfo,
    STORAGE_TIMEFRAMES,
    TF_TO_LABEL,
    classify_tolerated_segments,
    detect_gaps,
    expand_timeframes_with_neighbors,
    history_missing_segments,
    normalize_timeframe,
    parse_timeframes,
    rows_to_dataframe,
    runtime_window_days,
    timeframe_seconds,
    validate_timeframe_rows,
    window_start_ms,
)
from src.symbols import normalize_runtime_symbol

if TYPE_CHECKING:
    from src.persistence.postgres_store import PostgresStore


load_dotenv()
log = structlog.get_logger()

DERIV_WS_URL = "wss://ws.derivws.com/websockets/v3?app_id={app_id}"


def _as_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return int(default)
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return float(default)
    return float(raw)


def _env_optional_float(name: str, default: float | None) -> float | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"none", "null", "off", "disable", "disabled"}:
        return None
    return float(raw)


def _deriv_backfill_ws_kwargs() -> dict[str, float | None]:
    return {
        "ping_interval": _env_optional_float("DERIV_BACKFILL_PING_INTERVAL_SEC", 30.0),
        "ping_timeout": _env_optional_float("DERIV_BACKFILL_PING_TIMEOUT_SEC", None),
        "open_timeout": _env_float("DERIV_BACKFILL_OPEN_TIMEOUT_SEC", 30.0),
        "close_timeout": _env_float("DERIV_BACKFILL_CLOSE_TIMEOUT_SEC", 10.0),
    }


def _page_recv_timeout_sec() -> float:
    return _env_float("DERIV_PAGE_RECV_TIMEOUT_SEC", 90.0)


def _history_window_bounds_s(*, now_s: int, timeframe: str, history_days: int) -> tuple[int, int]:
    step_s = timeframe_seconds(timeframe)
    end_s = (int(now_s) // step_s) * step_s - step_s
    start_s = end_s - int(history_days) * 24 * 3600 + step_s
    return int(start_s), int(end_s)


def _is_transient_deriv_error(exc: Exception) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, websockets.WebSocketException, ConnectionError)):
        return True
    message = str(exc)
    return any(
        token in message
        for token in (
            "WrongResponse",
            "keepalive ping timeout",
            "ConnectionClosed",
            "timed out",
        )
    )


async def _recv_deriv_message(ws) -> dict:
    raw = await asyncio.wait_for(ws.recv(), timeout=_page_recv_timeout_sec())
    return json.loads(raw)


async def _connect_authorized_deriv_ws(*, deriv_app_id: str, deriv_api_token: str):
    ws = await websockets.connect(
        DERIV_WS_URL.format(app_id=deriv_app_id),
        **_deriv_backfill_ws_kwargs(),
    )
    await _authorize(ws, deriv_api_token)
    return ws


async def _close_ws_quietly(ws) -> None:
    if ws is None:
        return
    try:
        await ws.close()
    except Exception:
        return


async def _authorize(ws, token: str) -> None:
    await ws.send(json.dumps({"authorize": token, "req_id": 1}))
    while True:
        msg = await _recv_deriv_message(ws)
        if msg.get("req_id") != 1:
            continue
        if "error" in msg:
            raise RuntimeError(f"Deriv auth failed: {msg['error']}")
        if "authorize" in msg:
            return


async def _fetch_candles_page(
    ws,
    *,
    symbol: str,
    granularity: int,
    end_epoch_s: int,
    count: int | None,
    req_id: int,
    start_epoch_s: int | None = None,
) -> list[dict]:
    request = {
        "ticks_history": symbol,
        "style": "candles",
        "granularity": granularity,
        "end": end_epoch_s,
        "req_id": req_id,
    }
    if count is not None:
        request["count"] = count
    if start_epoch_s is not None:
        request["start"] = start_epoch_s
    await ws.send(json.dumps(request))
    while True:
        msg = await _recv_deriv_message(ws)
        if msg.get("req_id") != req_id:
            continue
        if "error" in msg:
            raise RuntimeError(f"Deriv ticks_history failed: {msg['error']}")
        return list(msg.get("candles", []))


def _rows_from_deriv_candles(
    candles: Iterable[dict],
    *,
    symbol: str,
    timeframe: str,
    source: str,
) -> list[dict]:
    rows: list[dict] = []
    for c in candles:
        epoch_s = int(c["epoch"])
        rows.append(
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "open_time_ms": epoch_s * 1000,
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"]),
                "volume": 1.0,
                "source": source,
            }
        )
    return rows


def _drop_off_grid_rows(rows: list[dict], timeframe: str) -> tuple[list[dict], int]:
    granularity_ms = timeframe_seconds(timeframe) * 1000
    kept: list[dict] = []
    dropped = 0
    for row in rows:
        open_time_ms = int(row["open_time_ms"])
        if open_time_ms % granularity_ms != 0:
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


async def _fetch_and_store_deriv_range(
    pg: PostgresStore,
    *,
    symbol: str,
    timeframe: str,
    start_epoch_s: int,
    end_epoch_s: int,
    batch_size: int,
    source: str,
    deriv_app_id: str,
    deriv_api_token: str,
) -> int:
    tf = normalize_timeframe(timeframe)
    granularity = timeframe_seconds(tf)
    inserted = 0
    current_end = int(end_epoch_s)
    request_id = int(time.time() * 1000) % 1_000_000
    retry_max = max(1, _env_int("DERIV_PAGE_RETRY_MAX", 6))
    retry_backoff_sec = max(1, _env_int("DERIV_PAGE_RETRY_BACKOFF_SEC", 2))
    ws = None

    try:
        while current_end >= start_epoch_s:
            attempt = 0
            while True:
                try:
                    if ws is None or getattr(ws, "closed", False):
                        ws = await _connect_authorized_deriv_ws(
                            deriv_app_id=deriv_app_id,
                            deriv_api_token=deriv_api_token,
                        )
                    candles = await _fetch_candles_page(
                        ws,
                        symbol=symbol,
                        granularity=granularity,
                        end_epoch_s=current_end,
                        count=batch_size,
                        req_id=request_id,
                    )
                    request_id += 1
                    break
                except Exception as exc:
                    transient = _is_transient_deriv_error(exc)
                    if not transient or attempt >= retry_max:
                        raise
                    attempt += 1
                    request_id += 1
                    wait_s = retry_backoff_sec * attempt
                    log.warning(
                        "deriv_ticks_history_retrying",
                        timeframe=tf,
                        attempt=attempt,
                        max_retries=retry_max,
                        wait_sec=wait_s,
                        current_end_epoch_s=current_end,
                        error=str(exc),
                    )
                    await _close_ws_quietly(ws)
                    ws = None
                    await asyncio.sleep(wait_s)
            if not candles:
                break

            in_range = [
                c
                for c in candles
                if int(c["epoch"]) >= start_epoch_s and int(c["epoch"]) <= end_epoch_s
            ]
            if in_range:
                rows = _rows_from_deriv_candles(
                    in_range,
                    symbol=symbol,
                    timeframe=tf,
                    source=source,
                )
                rows, dropped = _drop_off_grid_rows(rows, tf)
                if dropped:
                    log.warning("deriv_rows_dropped_off_grid", timeframe=tf, dropped=dropped)
                if rows:
                    issues = validate_timeframe_rows(rows, tf)
                    if has_critical_issues(issues):
                        raise RuntimeError(
                            f"Critical integrity issue while fetching {tf} Deriv range: {issues}"
                        )
                    inserted += await pg.upsert_candles(rows)

            oldest_epoch = min(int(c["epoch"]) for c in candles)
            if oldest_epoch <= start_epoch_s:
                break
            next_end = oldest_epoch - granularity
            if next_end >= current_end:
                break
            current_end = next_end
            await asyncio.sleep(0.15)
    finally:
        await _close_ws_quietly(ws)

    return inserted


async def _fetch_and_store_deriv_exact_range(
    pg: PostgresStore,
    *,
    symbol: str,
    timeframe: str,
    start_epoch_s: int,
    end_epoch_s: int,
    batch_size: int,
    source: str,
    deriv_app_id: str,
    deriv_api_token: str,
) -> int:
    if end_epoch_s < start_epoch_s:
        return 0

    tf = normalize_timeframe(timeframe)
    granularity = timeframe_seconds(tf)
    request_id = int(time.time() * 1000) % 1_000_000
    retry_max = max(1, _env_int("DERIV_PAGE_RETRY_MAX", 6))
    retry_backoff_sec = max(1, _env_int("DERIV_PAGE_RETRY_BACKOFF_SEC", 2))
    approx_rows = max(1, int(((end_epoch_s - start_epoch_s) // granularity) + 1))
    request_count = min(batch_size, max(approx_rows + 2, 8))
    query_end_s = end_epoch_s + granularity
    ws = None

    try:
        attempt = 0
        while True:
            try:
                if ws is None or getattr(ws, "closed", False):
                    ws = await _connect_authorized_deriv_ws(
                        deriv_app_id=deriv_app_id,
                        deriv_api_token=deriv_api_token,
                    )
                candles = await _fetch_candles_page(
                    ws,
                    symbol=symbol,
                    granularity=granularity,
                    start_epoch_s=start_epoch_s,
                    end_epoch_s=query_end_s,
                    count=request_count,
                    req_id=request_id,
                )
                break
            except Exception as exc:
                if not _is_transient_deriv_error(exc) or attempt >= retry_max:
                    raise
                attempt += 1
                request_id += 1
                wait_s = retry_backoff_sec * attempt
                log.warning(
                    "deriv_exact_range_retrying",
                    timeframe=tf,
                    attempt=attempt,
                    max_retries=retry_max,
                    wait_sec=wait_s,
                    start_epoch_s=start_epoch_s,
                    end_epoch_s=end_epoch_s,
                    error=str(exc),
                )
                await _close_ws_quietly(ws)
                ws = None
                await asyncio.sleep(wait_s)

        if not candles:
            return 0

        in_range = [
            c
            for c in candles
            if int(c["epoch"]) >= start_epoch_s and int(c["epoch"]) <= end_epoch_s
        ]
        if not in_range:
            log.warning(
                "deriv_exact_range_empty",
                timeframe=tf,
                start_epoch_s=start_epoch_s,
                end_epoch_s=end_epoch_s,
                returned=len(candles),
            )
            return 0

        rows = _rows_from_deriv_candles(
            in_range,
            symbol=symbol,
            timeframe=tf,
            source=source,
        )
        rows, dropped = _drop_off_grid_rows(rows, tf)
        if dropped:
            log.warning("deriv_rows_dropped_off_grid", timeframe=tf, dropped=dropped)
        if not rows:
            return 0
        issues = validate_timeframe_rows(rows, tf)
        if has_critical_issues(issues):
            raise RuntimeError(
                f"Critical integrity issue while fetching exact {tf} Deriv range: {issues}"
            )
        return await pg.upsert_candles(rows)
    finally:
        await _close_ws_quietly(ws)


async def seed_from_csv(
    pg: PostgresStore,
    *,
    symbol: str = "R_75",
    timeframes: tuple[str, ...] = STORAGE_TIMEFRAMES,
    data_dirs: tuple[str, ...] = ("data/dev", "data/final", "data"),
) -> int:
    loader = CSVDataLoader()
    inserted_total = 0
    wanted = {normalize_timeframe(tf) for tf in timeframes}

    for raw_dir in data_dirs:
        data_dir = Path(raw_dir)
        if not data_dir.exists() or not data_dir.is_dir():
            continue
        try:
            loaded = loader.load_all(str(data_dir))
        except Exception as exc:
            log.warning("csv_seed_load_failed", data_dir=str(data_dir), error=str(exc))
            continue

        for tf, candles in loaded.items():
            try:
                tf_norm = normalize_timeframe(tf)
            except ValueError:
                log.info("csv_seed_skipped_timeframe", timeframe=str(tf), reason="unsupported")
                continue
            if tf_norm not in wanted or not candles:
                continue
            rows = []
            for candle in candles:
                rows.append(
                    {
                        "symbol": symbol,
                        "timeframe": tf_norm,
                        "open_time_ms": int(candle.timestamp),
                        "open": float(candle.open),
                        "high": float(candle.high),
                        "low": float(candle.low),
                        "close": float(candle.close),
                        "volume": float(candle.volume),
                        "source": f"csv:{data_dir.name}",
                    }
                )
            rows, dropped = _drop_off_grid_rows(rows, tf_norm)
            if dropped:
                log.warning(
                    "csv_seed_rows_dropped_off_grid",
                    timeframe=tf_norm,
                    dropped=dropped,
                    source_dir=str(data_dir),
                )
            if not rows:
                log.warning(
                    "csv_seed_rows_empty_after_filter",
                    timeframe=tf_norm,
                    source_dir=str(data_dir),
                )
                continue
            issues = validate_timeframe_rows(rows, tf_norm)
            if has_critical_issues(issues):
                raise RuntimeError(
                    f"Critical integrity issues in CSV seed for {tf_norm}: {issues}"
                )
            inserted = await pg.upsert_candles(rows)
            inserted_total += inserted
            log.info(
                "csv_seed_upserted",
                timeframe=tf_norm,
                rows=inserted,
                source_dir=str(data_dir),
            )

    return inserted_total


async def backfill_deriv_delta(
    pg: PostgresStore,
    *,
    symbol: str = "R_75",
    timeframes: tuple[str, ...] = STORAGE_TIMEFRAMES,
    history_days: int = 365,
    batch_size: int = 5000,
    deriv_app_id: str = "1089",
    deriv_api_token: str,
) -> int:
    if not deriv_api_token:
        raise RuntimeError("DERIV_API_TOKEN is required for Deriv candle delta backfill")

    now_s = int(time.time())
    inserted_total = 0
    for tf in timeframes:
        tf_norm = normalize_timeframe(tf)
        gran = timeframe_seconds(tf_norm)
        target_start_s, aligned_end_s = _history_window_bounds_s(
            now_s=now_s,
            timeframe=tf_norm,
            history_days=history_days,
        )
        inserted_backward = 0
        inserted_forward = 0

        earliest_ms = await pg.get_earliest_candle_ts(symbol=symbol, timeframe=tf_norm)
        latest_ms = await pg.get_latest_candle_ts(symbol=symbol, timeframe=tf_norm)

        if earliest_ms is None:
            inserted_backward = await _fetch_and_store_deriv_range(
                pg,
                symbol=symbol,
                timeframe=tf_norm,
                start_epoch_s=target_start_s,
                end_epoch_s=aligned_end_s,
                batch_size=batch_size,
                source="deriv_history_seed",
                deriv_app_id=deriv_app_id,
                deriv_api_token=deriv_api_token,
            )
        else:
            earliest_s = int(earliest_ms // 1000)
            if earliest_s > target_start_s:
                backfill_end_s = earliest_s - gran
                if backfill_end_s >= target_start_s:
                    inserted_backward = await _fetch_and_store_deriv_range(
                        pg,
                        symbol=symbol,
                        timeframe=tf_norm,
                        start_epoch_s=target_start_s,
                        end_epoch_s=backfill_end_s,
                        batch_size=batch_size,
                        source="deriv_history_backfill",
                        deriv_app_id=deriv_app_id,
                        deriv_api_token=deriv_api_token,
                    )

        latest_ms = await pg.get_latest_candle_ts(symbol=symbol, timeframe=tf_norm)
        if latest_ms is not None:
            start_s = int(latest_ms // 1000) + gran
            if start_s <= aligned_end_s:
                inserted_forward = await _fetch_and_store_deriv_range(
                    pg,
                    symbol=symbol,
                    timeframe=tf_norm,
                    start_epoch_s=start_s,
                    end_epoch_s=aligned_end_s,
                    batch_size=batch_size,
                    source="deriv_delta",
                    deriv_app_id=deriv_app_id,
                    deriv_api_token=deriv_api_token,
                )

        inserted = inserted_backward + inserted_forward
        inserted_total += int(inserted)
        log.info(
            "deriv_delta_backfill_complete",
            timeframe=tf_norm,
            inserted=inserted,
            inserted_backward=inserted_backward,
            inserted_forward=inserted_forward,
            target_start_epoch_s=target_start_s,
            end_epoch_s=aligned_end_s,
        )
    return inserted_total


async def load_runtime_dataframes(
    pg: PostgresStore,
    *,
    symbol: str = "R_75",
    history_days: int = 365,
    m1_runtime_window_days: int = 30,
    now_ms: int | None = None,
    timeframes: tuple[str, ...] = STORAGE_TIMEFRAMES,
) -> dict[str, pd.DataFrame]:
    current_ms = int(now_ms or int(time.time() * 1000))
    frames: dict[str, pd.DataFrame] = {}
    for tf in timeframes:
        start_ms = window_start_ms(
            now_ms=current_ms,
            timeframe=tf,
            history_days=history_days,
            m1_window_days=m1_runtime_window_days,
        )
        rows = await pg.fetch_candles(
            symbol=symbol,
            timeframe=tf,
            start_ms=start_ms,
            end_ms=current_ms,
        )
        frames[TF_TO_LABEL[tf]] = rows_to_dataframe(rows)
    return frames


async def load_history_dataframes(
    pg: PostgresStore,
    *,
    symbol: str = "R_75",
    history_days: int = 365,
    now_ms: int | None = None,
    timeframes: tuple[str, ...] = DEFAULT_REQUIRED_TIMEFRAMES,
) -> dict[str, pd.DataFrame]:
    current_ms = int(now_ms or int(time.time() * 1000))
    current_s = current_ms // 1000
    frames: dict[str, pd.DataFrame] = {}
    for tf in timeframes:
        tf_norm = normalize_timeframe(tf)
        start_s, end_s = _history_window_bounds_s(
            now_s=current_s,
            timeframe=tf_norm,
            history_days=history_days,
        )
        rows = await pg.fetch_candles(
            symbol=symbol,
            timeframe=tf_norm,
            start_ms=start_s * 1000,
            end_ms=end_s * 1000,
        )
        frames[tf_norm] = rows_to_dataframe(rows)
    return frames


async def heal_history_boundaries(
    pg: PostgresStore,
    *,
    symbol: str,
    history_days: int,
    timeframes: tuple[str, ...],
    deriv_app_id: str,
    deriv_api_token: str,
    batch_size: int,
    now_ms: int | None = None,
) -> int:
    current_ms = int(now_ms or int(time.time() * 1000))
    current_s = current_ms // 1000
    healed_total = 0
    for tf in timeframes:
        tf_norm = normalize_timeframe(tf)
        granularity = timeframe_seconds(tf_norm)
        start_s, end_s = _history_window_bounds_s(
            now_s=current_s,
            timeframe=tf_norm,
            history_days=history_days,
        )
        earliest_ms = await pg.get_earliest_candle_ts(symbol=symbol, timeframe=tf_norm)
        latest_ms = await pg.get_latest_candle_ts(symbol=symbol, timeframe=tf_norm)

        if earliest_ms is None or int(earliest_ms // 1000) > start_s:
            missing_end_s = (
                end_s
                if earliest_ms is None
                else min(end_s, int(earliest_ms // 1000) - granularity)
            )
            if missing_end_s >= start_s:
                healed_total += await _fetch_and_store_deriv_exact_range(
                    pg,
                    symbol=symbol,
                    timeframe=tf_norm,
                    start_epoch_s=start_s,
                    end_epoch_s=missing_end_s,
                    batch_size=batch_size,
                    source="deriv_boundary_heal",
                    deriv_app_id=deriv_app_id,
                    deriv_api_token=deriv_api_token,
                )

        if latest_ms is None or int(latest_ms // 1000) < end_s:
            missing_start_s = (
                start_s
                if latest_ms is None
                else max(start_s, int(latest_ms // 1000) + granularity)
            )
            if end_s >= missing_start_s:
                healed_total += await _fetch_and_store_deriv_exact_range(
                    pg,
                    symbol=symbol,
                    timeframe=tf_norm,
                    start_epoch_s=missing_start_s,
                    end_epoch_s=end_s,
                    batch_size=batch_size,
                    source="deriv_boundary_heal",
                    deriv_app_id=deriv_app_id,
                    deriv_api_token=deriv_api_token,
                )
    return healed_total


def find_runtime_gaps(frames: dict[str, pd.DataFrame]) -> list[GapInfo]:
    gaps: list[GapInfo] = []
    for label, df in frames.items():
        if label not in {"1h", "15m", "1m"}:
            continue
        gaps.extend(detect_gaps(df, label))
    return gaps


async def find_history_gaps(
    pg: PostgresStore,
    *,
    symbol: str,
    history_days: int,
    timeframes: tuple[str, ...],
    now_ms: int | None = None,
) -> list[GapInfo]:
    frames = await load_history_dataframes(
        pg,
        symbol=symbol,
        history_days=history_days,
        now_ms=now_ms,
        timeframes=timeframes,
    )
    gaps: list[GapInfo] = []
    for tf, df in frames.items():
        gaps.extend(detect_gaps(df, tf))
    return gaps


async def find_blocking_history_gaps(
    pg: PostgresStore,
    *,
    symbol: str,
    history_days: int,
    timeframes: tuple[str, ...],
    now_ms: int | None = None,
) -> tuple[list[GapInfo], list[dict]]:
    requested_timeframes = tuple(normalize_timeframe(tf) for tf in timeframes)
    support_timeframes = expand_timeframes_with_neighbors(requested_timeframes)
    frames = await load_history_dataframes(
        pg,
        symbol=symbol,
        history_days=history_days,
        now_ms=now_ms,
        timeframes=support_timeframes,
    )
    blocking_gaps: list[GapInfo] = []
    tolerated_details: list[dict] = []
    storage_only_timeframes = set(requested_timeframes) - set(DEFAULT_REQUIRED_TIMEFRAMES)
    for tf in requested_timeframes:
        df = frames.get(tf)
        current_ms = int(now_ms or int(time.time() * 1000))
        start_s, end_s = _history_window_bounds_s(
            now_s=current_ms // 1000,
            timeframe=tf,
            history_days=history_days,
        )
        expected_rows = int(((end_s - start_s) // timeframe_seconds(tf)) + 1)
        coverage = await pg.get_candle_coverage(
            symbol=symbol,
            timeframe=tf,
            start_ms=start_s * 1000,
            end_ms=end_s * 1000,
            expected_step_ms=timeframe_seconds(tf) * 1000,
        )
        latest_ms = await pg.get_latest_candle_ts(symbol=symbol, timeframe=tf)
        segments = history_missing_segments(
            df,
            tf,
            start_epoch_s=start_s,
            end_epoch_s=end_s,
        )
        tolerated, blocking_segments = classify_tolerated_segments(
            segments,
            frames_by_timeframe=frames,
            latest_epoch_s_by_timeframe={
                tf: None if latest_ms is None else int(latest_ms // 1000),
            },
            window_end_epoch_s_by_timeframe={tf: int(end_s)},
            row_count_by_timeframe={tf: int(coverage["row_count"] or 0)},
            expected_rows_by_timeframe={tf: expected_rows},
            allow_boundary_rollover_timeframes=storage_only_timeframes,
        )
        audit_rows: list[dict] = []
        for detail in tolerated:
            audit_rows.append(
                {
                    "gap_kind": str(detail["kind"]),
                    "gap_status": "tolerated_broker_gap",
                    "start_ms": int(detail["start_epoch_s"]) * 1000,
                    "end_ms": int(detail["end_epoch_s"]) * 1000,
                    "gap_seconds": int(detail["gap_seconds"]),
                    "supported_by": detail.get("supported_by"),
                    "details": {
                        "scope": "startup_history",
                        "source": "backfill_worker",
                        "reference_now_ms": int(current_ms),
                        "tolerance_reason": detail.get("tolerance_reason"),
                    },
                }
            )
        for segment in blocking_segments:
            audit_rows.append(
                {
                    "gap_kind": str(segment.kind),
                    "gap_status": "unresolved_data_gap",
                    "start_ms": int(segment.start_epoch_s) * 1000,
                    "end_ms": int(segment.end_epoch_s) * 1000,
                    "gap_seconds": int(segment.gap_seconds),
                    "supported_by": None,
                    "details": {
                        "scope": "startup_history",
                        "source": "backfill_worker",
                        "reference_now_ms": int(current_ms),
                    },
                }
            )
        await pg.replace_gap_audits(
            symbol=symbol,
            timeframe=tf,
            mode="startup_history",
            detected_by="backfill_worker",
            rows=audit_rows,
        )
        tolerated_details.extend(tolerated)
        segment_keys = {
            (int(seg.start_epoch_s), int(seg.end_epoch_s), seg.kind) for seg in blocking_segments
        }
        for gap in detect_gaps(df, tf):
            key = (int(gap.prev_epoch_s), int(gap.next_epoch_s), "internal")
            if key in segment_keys:
                blocking_gaps.append(gap)
    return blocking_gaps, tolerated_details


async def heal_gaps_from_deriv(
    pg: PostgresStore,
    *,
    symbol: str,
    gaps: list[GapInfo],
    deriv_app_id: str,
    deriv_api_token: str,
    batch_size: int,
) -> int:
    if not gaps:
        return 0
    if not deriv_api_token:
        raise RuntimeError("DERIV_API_TOKEN is required for gap healing")
    inserted_total = 0
    for gap in gaps:
        gran = timeframe_seconds(gap.timeframe)
        start_s = max(0, gap.prev_epoch_s - gran)
        end_s = gap.next_epoch_s + gran
        inserted = await _fetch_and_store_deriv_exact_range(
            pg,
            symbol=symbol,
            timeframe=gap.timeframe,
            start_epoch_s=start_s,
            end_epoch_s=end_s,
            batch_size=batch_size,
            source="deriv_gap_heal",
            deriv_app_id=deriv_app_id,
            deriv_api_token=deriv_api_token,
        )
        inserted_total += inserted
        log.info(
            "gap_healed",
            timeframe=gap.timeframe,
            start_epoch_s=start_s,
            end_epoch_s=end_s,
            inserted=inserted,
        )
    return inserted_total


async def apply_retention(
    pg: PostgresStore,
    *,
    symbol: str = "R_75",
    history_days: int = 365,
    timeframes: tuple[str, ...] = STORAGE_TIMEFRAMES,
) -> int:
    now_s = int(time.time())
    deleted_total = 0
    for tf in timeframes:
        tf_norm = normalize_timeframe(tf)
        cutoff_s, _ = _history_window_bounds_s(
            now_s=now_s,
            timeframe=tf_norm,
            history_days=history_days,
        )
        deleted = await pg.prune_old_candles(
            symbol=symbol,
            timeframe=tf_norm,
            cutoff_ms=cutoff_s * 1000,
        )
        deleted_total += deleted
    return deleted_total


async def run_backfill_once(
    pg: PostgresStore,
    *,
    symbol: str,
    history_days: int,
    batch_size: int,
    deriv_app_id: str,
    deriv_api_token: str,
    seed_csv: bool,
    timeframes: tuple[str, ...] = STORAGE_TIMEFRAMES,
) -> dict[str, int]:
    seeded = 0
    if seed_csv:
        seeded = await seed_from_csv(pg, symbol=symbol, timeframes=timeframes)
    delta = await backfill_deriv_delta(
        pg,
        symbol=symbol,
        timeframes=timeframes,
        history_days=history_days,
        batch_size=batch_size,
        deriv_app_id=deriv_app_id,
        deriv_api_token=deriv_api_token,
    )
    boundary_healed = await heal_history_boundaries(
        pg,
        symbol=symbol,
        history_days=history_days,
        timeframes=timeframes,
        deriv_app_id=deriv_app_id,
        deriv_api_token=deriv_api_token,
        batch_size=batch_size,
    )
    healed = 0
    gap_heal_rounds = max(0, _env_int("CANDLE_STARTUP_GAP_HEAL_ROUNDS", 3))
    for round_idx in range(1, gap_heal_rounds + 1):
        history_gaps, tolerated = await find_blocking_history_gaps(
            pg,
            symbol=symbol,
            history_days=history_days,
            timeframes=timeframes,
        )
        for detail in tolerated:
            log.info("startup_history_gap_tolerated", round=round_idx, **detail)
        if not history_gaps:
            break
        gap_timeframes = sorted({gap.timeframe for gap in history_gaps})
        log.warning(
            "startup_history_gaps_detected",
            round=round_idx,
            gap_count=len(history_gaps),
            timeframes=gap_timeframes,
        )
        inserted = await heal_gaps_from_deriv(
            pg,
            symbol=symbol,
            gaps=history_gaps,
            deriv_app_id=deriv_app_id,
            deriv_api_token=deriv_api_token,
            batch_size=batch_size,
        )
        healed += inserted
        if inserted <= 0:
            break
    pruned = await apply_retention(
        pg,
        symbol=symbol,
        history_days=history_days,
        timeframes=timeframes,
    )
    return {
        "seeded": seeded,
        "delta": delta,
        "boundary_healed": boundary_healed,
        "healed": healed,
        "pruned": pruned,
    }


async def run() -> None:
    from src.persistence.postgres_store import PostgresStore

    postgres_url = os.getenv("POSTGRES_URL", "").strip()
    if not postgres_url:
        raise RuntimeError("POSTGRES_URL is required for candle_backfill_service")

    persistence_mode = os.getenv("PERSISTENCE_MODE", "shadow").strip().lower()
    if persistence_mode == "off":
        log.info("candle_backfill_skipped", reason="persistence_mode_off")
        return

    history_days = max(1, int(os.getenv("CANDLE_HISTORY_DAYS", "365")))
    batch_size = max(100, int(os.getenv("CANDLE_BACKFILL_BATCH", "5000")))
    configured_symbol = os.getenv("SYMBOL", "R_75")
    symbol = normalize_runtime_symbol(configured_symbol, default="R_75")
    if symbol != configured_symbol:
        log.warning(
            "symbol_normalized",
            configured_symbol=configured_symbol,
            normalized_symbol=symbol,
        )
    deriv_app_id = os.getenv("DERIV_APP_ID", "1089")
    deriv_token = os.getenv("DERIV_API_TOKEN", "")
    seed_csv = _as_bool(os.getenv("CANDLE_BACKFILL_SEED_CSV"), default=False)
    configured_timeframes = parse_timeframes(
        os.getenv("CANDLE_STORAGE_TIMEFRAMES"),
        default=DEFAULT_STORAGE_TIMEFRAMES,
    )

    pg = PostgresStore(dsn=postgres_url)
    await pg.connect()
    await pg.ensure_schema()
    summary = await run_backfill_once(
        pg,
        symbol=symbol,
        history_days=history_days,
        batch_size=batch_size,
        deriv_app_id=deriv_app_id,
        deriv_api_token=deriv_token,
        seed_csv=seed_csv,
        timeframes=configured_timeframes,
    )
    await pg.close()
    log.info("candle_backfill_done", **summary)


if __name__ == "__main__":
    asyncio.run(run())
