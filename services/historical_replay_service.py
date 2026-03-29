"""
Project path: services/historical_replay_service.py

Historical replay pipeline that scans stored candles and persists detector/signal state
up to live handoff.
"""

from __future__ import annotations

from typing import Any

import structlog

from backtest.engine import BacktestEngine
from core.candle import Candle


log = structlog.get_logger()


def _rows_to_candles(rows: list[dict[str, Any]], timeframe: str) -> list[Candle]:
    candles: list[Candle] = []
    for row in rows:
        candles.append(
            Candle(
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume", 1.0)),
                timestamp=int(row["open_time_ms"]),
                timeframe=timeframe,
            )
        )
    return candles


async def run_historical_replay_once(
    pg,
    *,
    symbol: str,
    strategy_code: str,
    required_timeframes: tuple[str, ...],
    initial_balance: float = 10000.0,
    mode: str = "historical_replay",
    persist_detector_records: bool = False,
) -> dict[str, Any]:
    coverage: dict[str, dict[str, int | None]] = {}
    for timeframe in required_timeframes:
        coverage[timeframe] = {
            "earliest_ms": await pg.get_earliest_candle_ts(symbol, timeframe),
            "latest_ms": await pg.get_latest_candle_ts(symbol, timeframe),
        }

    if any(v["earliest_ms"] is None or v["latest_ms"] is None for v in coverage.values()):
        return {
            "status": "skipped",
            "reason": "missing_candle_history",
            "coverage": coverage,
        }

    common_start_ms = max(int(v["earliest_ms"]) for v in coverage.values() if v["earliest_ms"] is not None)
    common_end_ms = min(int(v["latest_ms"]) for v in coverage.values() if v["latest_ms"] is not None)
    if common_start_ms >= common_end_ms:
        return {
            "status": "skipped",
            "reason": "invalid_common_window",
            "coverage": coverage,
        }

    current_watermark = await pg.get_replay_watermark(
        strategy_code=strategy_code,
        symbol=symbol,
        timeframe="M15",
        mode=mode,
    )
    if current_watermark and current_watermark.get("last_replayed_ms"):
        if int(current_watermark["last_replayed_ms"]) >= common_end_ms:
            return {
                "status": "ready",
                "reason": "watermark_current",
                "last_replayed_ms": int(current_watermark["last_replayed_ms"]),
                "common_end_ms": common_end_ms,
            }

    candles_by_tf: dict[str, list[Candle]] = {}
    for timeframe in required_timeframes:
        rows = await pg.fetch_candles(
            symbol=symbol,
            timeframe=timeframe,
            start_ms=common_start_ms,
            end_ms=common_end_ms,
        )
        candles_by_tf[timeframe] = _rows_to_candles(rows, timeframe)

    engine = BacktestEngine(candles_by_tf, initial_balance=initial_balance)
    result = engine.run()

    latest_signal_ms = None
    confirmed = [r for r in engine.signal_records if r["event_type"] == "confirmed"]
    if confirmed:
        latest_signal_ms = max(int(r["event_time_ms"]) for r in confirmed)

    pool = pg._require_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await pg.clear_mode_records(
                strategy_code=strategy_code,
                symbol=symbol,
                mode=mode,
                conn=conn,
            )

            if persist_detector_records:
                for record in engine.detector_records:
                    await pg.record_detector_observation(
                        detector_code=record["detector_code"],
                        timeframe=record["timeframe"],
                        observation_type=record["observation_type"],
                        observation_key=record["observation_key"],
                        observed_time_ms=int(record["observed_time_ms"]),
                        payload=record["payload"],
                        strategy_code=strategy_code,
                        symbol=symbol,
                        source="historical_replay",
                        mode=mode,
                        conn=conn,
                    )

            for record in engine.signal_records:
                await pg.record_signal_event(
                    signal_ref=record["signal_ref"],
                    signal_id=record.get("signal_id"),
                    event_type=record["event_type"],
                    event_time_ms=int(record["event_time_ms"]),
                    model_code=record["model_code"],
                    timeframe=record["timeframe"],
                    reason=record.get("reason"),
                    payload=record.get("payload", {}),
                    strategy_code=strategy_code,
                    symbol=symbol,
                    source="historical_replay",
                    mode=mode,
                    conn=conn,
                )

            for record in engine.trade_records:
                if record["event_type"] == "OPENED":
                    payload = dict(record.get("payload", {}))
                    await pg.upsert_trade_open(
                        signal_id=record["signal_id"],
                        model=record["model_code"],
                        direction=str(payload.get("direction", "BUY")),
                        entry_ts_ms=int(record["event_time_ms"]),
                        entry_price=float(payload.get("entry_price", 0.0)),
                        metadata=payload,
                        mode=mode,
                        strategy_id=strategy_code,
                        symbol=symbol,
                        source="historical_replay",
                        conn=conn,
                    )
                elif record["event_type"] == "CLOSED":
                    payload = dict(record.get("payload", {}))
                    await pg.close_trade(
                        signal_id=record["signal_id"],
                        status=str(payload.get("outcome", "CLOSED")),
                        exit_ts_ms=int(record["event_time_ms"]),
                        exit_price=float(payload.get("exit_price", 0.0)),
                        pnl_cash=float(payload.get("pnl_cash", 0.0)),
                        metadata=payload,
                        mode=mode,
                        conn=conn,
                    )

            for timeframe in required_timeframes:
                await pg.set_replay_watermark(
                    strategy_code=strategy_code,
                    symbol=symbol,
                    timeframe=timeframe,
                    mode=mode,
                    last_replayed_ms=common_end_ms,
                    last_signal_ms=latest_signal_ms,
                    status="READY",
                    details={
                        "rows": len(candles_by_tf.get(timeframe, [])),
                        "detector_records": len(engine.detector_records),
                        "persisted_detector_records": (
                            len(engine.detector_records) if persist_detector_records else 0
                        ),
                        "signal_records": len(engine.signal_records),
                        "trade_records": len(engine.trade_records),
                    },
                    conn=conn,
                )

            await pg.upsert_runtime_state(
                strategy_id=strategy_code,
                payload={
                    "updated_ms": common_end_ms,
                    "balance": round(result.final_balance, 4),
                    "initial_balance": round(result.initial_balance, 4),
                    "open_trades": 0,
                    "pending_sweeps": 0,
                    "diagnostics": result.diagnostics,
                    "replay_mode": mode,
                },
                updated_ms=common_end_ms,
                mode=mode,
                symbol=symbol,
                conn=conn,
            )

    summary = {
        "status": "ready",
        "common_start_ms": common_start_ms,
        "common_end_ms": common_end_ms,
        "detector_records": len(engine.detector_records),
        "persisted_detector_records": len(engine.detector_records) if persist_detector_records else 0,
        "signal_records": len(engine.signal_records),
        "trade_records": len(engine.trade_records),
        "closed_trades": len(result.trades),
        "final_balance": round(result.final_balance, 4),
    }
    log.info("historical_replay_complete", **summary)
    return summary
