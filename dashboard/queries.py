from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
from typing import Any

import asyncpg

from dashboard.config import DashboardSettings

TIMEFRAME_ORDER = {"D": 0, "H4": 1, "H1": 2, "M15": 3, "M5": 4, "M1": 5}
STATUS_PRIORITY = {"unresolved_data_gap": 0, "tolerated_broker_gap": 1}


def _json_safe(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        try:
            return value.decode("utf-8")
        except Exception:
            return value.hex()
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _rows_to_dicts(rows: list[asyncpg.Record]) -> list[dict[str, Any]]:
    return [_json_safe(dict(row)) for row in rows]


def _sort_timeframes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda item: TIMEFRAME_ORDER.get(str(item.get("timeframe")), 99))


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


class DashboardQueryService:
    def __init__(self, pool: asyncpg.Pool, settings: DashboardSettings) -> None:
        self.pool = pool
        self.settings = settings

    @staticmethod
    def _live_execution_enabled() -> bool:
        requested = (os.getenv("LIVE_EXECUTION_MODE", "detect_only") or "").strip().lower()
        return requested == "execute_live"

    async def fetch_health(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT NOW()")
        return {
            "status": "ok",
            "strategy_code": self.settings.strategy_code,
            "symbol": self.settings.symbol,
            "database_time": _json_safe(db_now),
        }

    async def fetch_overview(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            deployment = await conn.fetchrow(
                """
                SELECT
                    d.deployment_key,
                    d.environment,
                    d.status,
                    d.started_at,
                    d.ended_at,
                    d.metadata,
                    ba.login_id,
                    ba.environment AS broker_environment,
                    ba.currency
                FROM deployments d
                JOIN strategies s ON s.strategy_id = d.strategy_id
                LEFT JOIN broker_accounts ba ON ba.broker_account_id = d.broker_account_id
                WHERE s.strategy_code = $1
                ORDER BY (d.ended_at IS NULL) DESC, d.started_at DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
            )
            runtime = await conn.fetchrow(
                """
                SELECT
                    rs.mode,
                    rs.snapshot_time,
                    rs.balance,
                    rs.initial_balance,
                    rs.open_trades_count,
                    rs.pending_sweeps_count,
                    rs.payload
                FROM strategy_runtime_snapshots rs
                JOIN strategies s ON s.strategy_id = rs.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = rs.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                ORDER BY rs.snapshot_time DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            handoff_rows = await conn.fetch(
                """
                SELECT timeframe, timeframe_role, replay_required, handoff_ready, live_lag_seconds
                FROM v_handoff_completeness
                WHERE strategy_code = $1 AND symbol = $2
                ORDER BY timeframe
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            position_summary = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) AS total_positions,
                    COUNT(*) FILTER (WHERE status = 'ACTIVE') AS active_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE') AS settled_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash > 0) AS winning_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash < 0) AS losing_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash = 0) AS flat_positions,
                    COALESCE(SUM(pnl_cash), 0) AS total_pnl,
                    COALESCE(AVG(pnl_cash) FILTER (WHERE status <> 'ACTIVE'), 0) AS avg_settled_pnl,
                    COALESCE(MAX(pnl_cash), 0) AS best_pnl,
                    COALESCE(MIN(pnl_cash), 0) AS worst_pnl
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            latest_signal = await conn.fetchrow(
                """
                SELECT
                    model_code,
                    timeframe,
                    mode,
                    latest_event_type,
                    latest_reason,
                    latest_event_time
                FROM v_signal_state
                WHERE strategy_code = $1
                  AND symbol = $2
                ORDER BY latest_event_time DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            latest_detector = await conn.fetchrow(
                """
                SELECT
                    detector_code,
                    timeframe,
                    mode,
                    observation_type,
                    observation_key,
                    observed_time
                FROM v_detector_state
                WHERE strategy_code = $1
                  AND symbol = $2
                ORDER BY observed_time DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            gap_counts = await conn.fetch(
                """
                SELECT gap_status, COUNT(*) AS total
                FROM v_candle_gap_status
                WHERE symbol = $1
                GROUP BY gap_status
                ORDER BY gap_status
                """,
                self.settings.symbol,
            )
            candle_readiness = await conn.fetch(
                """
                SELECT timeframe, row_count, latest_open_time
                FROM v_candle_readiness
                WHERE symbol = $1
                """,
                self.settings.symbol,
            )
            signal_breakdown = await conn.fetch(
                """
                SELECT
                    COALESCE(sm.model_code, 'unknown') AS model_code,
                    COUNT(*) AS total_events
                FROM strategy_signal_events sse
                JOIN strategies s ON s.strategy_id = sse.strategy_id
                LEFT JOIN strategy_models sm ON sm.model_id = sse.model_id
                LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                GROUP BY COALESCE(sm.model_code, 'unknown')
                ORDER BY total_events DESC, model_code ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            signal_state_mix = await conn.fetch(
                """
                SELECT latest_event_type, COUNT(*) AS total
                FROM v_signal_state
                WHERE strategy_code = $1
                  AND symbol = $2
                GROUP BY latest_event_type
                ORDER BY total DESC, latest_event_type ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
        handoff = _rows_to_dicts(handoff_rows)
        signal_breakdown_rows = _rows_to_dicts(signal_breakdown)
        signal_state_mix_rows = _rows_to_dicts(signal_state_mix)
        readiness_ready = sum(1 for row in handoff if row["handoff_ready"])
        readiness_waiting = len(handoff) - readiness_ready
        candle_rows = _sort_timeframes(_rows_to_dicts(candle_readiness))
        deployment_payload = _json_safe(dict(deployment)) if deployment else None
        runtime_payload = _json_safe(dict(runtime)) if runtime else None
        position_payload = _json_safe(dict(position_summary)) if position_summary else None
        if position_payload:
            settled_positions = int(position_payload.get("settled_positions") or 0)
            winning_positions = int(position_payload.get("winning_positions") or 0)
            position_payload["win_rate"] = round((winning_positions / settled_positions) * 100, 2) if settled_positions else 0.0
        runtime_snapshot_age_seconds = _seconds_since(runtime_payload["snapshot_time"]) if runtime_payload else None
        deployment_started_age_seconds = _seconds_since(deployment_payload["started_at"]) if deployment_payload else None
        required_frames = [row for row in handoff if row["timeframe_role"] == "strategy_required"]
        required_ready = sum(1 for row in required_frames if row["handoff_ready"])
        storage_frames = [row for row in handoff if row["timeframe_role"] != "strategy_required"]
        storage_ready = sum(1 for row in storage_frames if row["handoff_ready"])
        gap_counts_rows = _rows_to_dicts(gap_counts)
        tolerated_gaps = sum(int(row["total"]) for row in gap_counts_rows if row["gap_status"] == "tolerated_broker_gap")
        unresolved_gaps = sum(int(row["total"]) for row in gap_counts_rows if row["gap_status"] == "unresolved_data_gap")
        freshest_timeframe = None
        stalest_timeframe = None
        if candle_rows:
            candles_by_freshness = sorted(
                candle_rows,
                key=lambda item: item["latest_open_time"] or "",
                reverse=True,
            )
            freshest_timeframe = candles_by_freshness[0]
            stalest_timeframe = candles_by_freshness[-1]
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "deployment": deployment_payload,
            "runtime": runtime_payload,
            "position_summary": position_payload,
            "latest_signal": _json_safe(dict(latest_signal)) if latest_signal else None,
            "latest_detector": _json_safe(dict(latest_detector)) if latest_detector else None,
            "handoff": handoff,
            "gap_counts": gap_counts_rows,
            "candle_readiness": candle_rows,
            "signal_breakdown": signal_breakdown_rows,
            "signal_state_mix": signal_state_mix_rows,
            "summary": {
                "required_ready": required_ready,
                "required_total": len(required_frames),
                "storage_ready": storage_ready,
                "storage_total": len(storage_frames),
                "tolerated_gaps": tolerated_gaps,
                "unresolved_gaps": unresolved_gaps,
                "runtime_snapshot_age_seconds": runtime_snapshot_age_seconds,
                "deployment_started_age_seconds": deployment_started_age_seconds,
                "freshest_timeframe": freshest_timeframe,
                "stalest_timeframe": stalest_timeframe,
            },
            "charts": {
                "handoff": {
                    "type": "doughnut",
                    "labels": ["Ready", "Waiting"],
                    "datasets": [{
                        "data": [readiness_ready, readiness_waiting],
                        "backgroundColor": ["#4dd6c2", "#f3b34d"],
                        "borderColor": ["#0b1320", "#0b1320"],
                        "borderWidth": 2,
                    }],
                },
                "warehouse": {
                    "type": "bar",
                    "labels": [row["timeframe"] for row in candle_rows],
                    "datasets": [{
                        "label": "Rows stored",
                        "data": [row["row_count"] for row in candle_rows],
                        "backgroundColor": ["#d9a441", "#99b2ff", "#4dd6c2", "#2f7cf5", "#6bd16b", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
                "signals": {
                    "type": "bar",
                    "labels": [row["latest_event_type"] for row in signal_state_mix_rows],
                    "datasets": [{
                        "label": "Latest signal states",
                        "data": [row["total"] for row in signal_state_mix_rows],
                        "backgroundColor": ["#d9a441", "#4dd6c2", "#99b2ff", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
                "models": {
                    "type": "bar",
                    "labels": [row["model_code"] for row in signal_breakdown_rows],
                    "datasets": [{
                        "label": "Signal events by model",
                        "data": [row["total_events"] for row in signal_breakdown_rows],
                        "backgroundColor": ["#d9a441", "#4dd6c2", "#99b2ff", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
            },
        }

    async def fetch_startup(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            handoff_rows = await conn.fetch(
                "SELECT * FROM v_handoff_completeness WHERE strategy_code = $1 AND symbol = $2 ORDER BY timeframe",
                self.settings.strategy_code,
                self.settings.symbol,
            )
            replay_rows = await conn.fetch(
                "SELECT * FROM v_replay_readiness WHERE strategy_code = $1 AND symbol = $2 ORDER BY updated_at DESC, timeframe ASC",
                self.settings.strategy_code,
                self.settings.symbol,
            )
            candle_rows = await conn.fetch(
                "SELECT * FROM v_candle_readiness WHERE symbol = $1 ORDER BY timeframe",
                self.settings.symbol,
            )
            gap_rows = await conn.fetch(
                """
                SELECT *
                FROM v_candle_gap_status
                WHERE symbol = $1
                ORDER BY
                    CASE gap_status
                        WHEN 'unresolved_data_gap' THEN 0
                        ELSE 1
                    END,
                    updated_at DESC,
                    gap_seconds DESC
                LIMIT 20
                """,
                self.settings.symbol,
            )
            latest_snapshot = await conn.fetchrow(
                """
                SELECT snapshot_time, mode, balance, open_trades_count, pending_sweeps_count
                FROM strategy_runtime_snapshots rs
                JOIN strategies s ON s.strategy_id = rs.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = rs.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                ORDER BY snapshot_time DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
        handoff = _sort_timeframes(_rows_to_dicts(handoff_rows))
        replay = _sort_timeframes(_rows_to_dicts(replay_rows))
        candles = _sort_timeframes(_rows_to_dicts(candle_rows))
        gaps = sorted(
            _rows_to_dicts(gap_rows),
            key=lambda item: (STATUS_PRIORITY.get(str(item["gap_status"]), 9), TIMEFRAME_ORDER.get(str(item["timeframe"]), 99)),
        )
        required_frames = [row for row in handoff if row["timeframe_role"] == "strategy_required"]
        storage_frames = [row for row in handoff if row["timeframe_role"] != "strategy_required"]
        replay_required = [row for row in replay if row.get("mode") == "historical_replay"]
        replay_ready = [row for row in replay_required if row.get("status") == "READY"]
        unresolved_gaps = [row for row in gaps if row["gap_status"] == "unresolved_data_gap"]
        tolerated_gaps = [row for row in gaps if row["gap_status"] == "tolerated_broker_gap"]
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "handoff": handoff,
            "replay": replay,
            "candles": candles,
            "gaps": gaps,
            "latest_snapshot": _json_safe(dict(latest_snapshot)) if latest_snapshot else None,
            "summary": {
                "required_ready": sum(1 for row in required_frames if row["handoff_ready"]),
                "required_total": len(required_frames),
                "storage_ready": sum(1 for row in storage_frames if row["handoff_ready"]),
                "storage_total": len(storage_frames),
                "replay_ready": len(replay_ready),
                "replay_total": len(replay_required),
                "unresolved_gaps": len(unresolved_gaps),
                "tolerated_gaps": len(tolerated_gaps),
                "snapshot_age_seconds": _seconds_since(_json_safe(dict(latest_snapshot))["snapshot_time"]) if latest_snapshot else None,
            },
            "charts": {
                "readiness": {
                    "type": "bar",
                    "labels": ["Required", "Storage"],
                    "datasets": [
                        {
                            "label": "Ready",
                            "data": [
                                sum(1 for row in required_frames if row["handoff_ready"]),
                                sum(1 for row in storage_frames if row["handoff_ready"]),
                            ],
                            "backgroundColor": "#4dd6c2",
                            "borderRadius": 12,
                        },
                        {
                            "label": "Waiting",
                            "data": [
                                len(required_frames) - sum(1 for row in required_frames if row["handoff_ready"]),
                                len(storage_frames) - sum(1 for row in storage_frames if row["handoff_ready"]),
                            ],
                            "backgroundColor": "#f3b34d",
                            "borderRadius": 12,
                        },
                    ],
                },
                "gaps": {
                    "type": "doughnut",
                    "labels": ["Tolerated", "Unresolved"],
                    "datasets": [{
                        "data": [len(tolerated_gaps), len(unresolved_gaps)],
                        "backgroundColor": ["#4dd6c2", "#ff7c5c"],
                        "borderColor": ["#0b1320", "#0b1320"],
                        "borderWidth": 2,
                    }],
                },
            },
        }

    async def fetch_warehouse(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            readiness_rows = await conn.fetch(
                "SELECT * FROM v_candle_readiness WHERE symbol = $1 ORDER BY timeframe",
                self.settings.symbol,
            )
            gap_rows = await conn.fetch(
                "SELECT * FROM v_candle_gap_status WHERE symbol = $1 ORDER BY updated_at DESC, gap_seconds DESC LIMIT 30",
                self.settings.symbol,
            )
            gap_totals = await conn.fetch(
                """
                SELECT timeframe, gap_status, COUNT(*) AS total
                FROM v_candle_gap_status
                WHERE symbol = $1
                GROUP BY timeframe, gap_status
                ORDER BY timeframe, gap_status
                """,
                self.settings.symbol,
            )
        readiness = _sort_timeframes(_rows_to_dicts(readiness_rows))
        gap_summary = _rows_to_dicts(gap_totals)
        for row in readiness:
            earliest = row.get("earliest_open_time")
            latest = row.get("latest_open_time")
            coverage_days = None
            latest_age_seconds = None
            if earliest and latest:
                try:
                    earliest_dt = datetime.fromisoformat(str(earliest).replace("Z", "+00:00"))
                    latest_dt = datetime.fromisoformat(str(latest).replace("Z", "+00:00"))
                    coverage_days = max(0.0, round((latest_dt - earliest_dt).total_seconds() / 86400, 2))
                    latest_age_seconds = _seconds_since(latest_dt)
                except ValueError:
                    coverage_days = None
            row["coverage_days"] = coverage_days
            row["latest_age_seconds"] = latest_age_seconds
        tolerated_gap_total = sum(int(row["total"]) for row in gap_summary if row["gap_status"] == "tolerated_broker_gap")
        unresolved_gap_total = sum(int(row["total"]) for row in gap_summary if row["gap_status"] == "unresolved_data_gap")
        total_rows = sum(int(row["row_count"]) for row in readiness)
        freshest_timeframe = min(
            (row for row in readiness if row.get("latest_age_seconds") is not None),
            key=lambda item: item["latest_age_seconds"],
            default=None,
        )
        stalest_timeframe = max(
            (row for row in readiness if row.get("latest_age_seconds") is not None),
            key=lambda item: item["latest_age_seconds"],
            default=None,
        )
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "readiness": readiness,
            "gaps": _rows_to_dicts(gap_rows),
            "gap_summary": gap_summary,
            "summary": {
                "total_rows": total_rows,
                "storage_frames": len(readiness),
                "tolerated_gaps": tolerated_gap_total,
                "unresolved_gaps": unresolved_gap_total,
                "freshest_timeframe": freshest_timeframe,
                "stalest_timeframe": stalest_timeframe,
            },
            "charts": {
                "coverage": {
                    "type": "bar",
                    "labels": [row["timeframe"] for row in readiness],
                    "datasets": [{
                        "label": "Rows in warehouse",
                        "data": [row["row_count"] for row in readiness],
                        "backgroundColor": ["#d9a441", "#99b2ff", "#4dd6c2", "#2f7cf5", "#6bd16b", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
                "freshness": {
                    "type": "line",
                    "labels": [row["timeframe"] for row in readiness],
                    "datasets": [{
                        "label": "Lag seconds",
                        "data": [row["latest_age_seconds"] or 0 for row in readiness],
                        "borderColor": "#4dd6c2",
                        "backgroundColor": "rgba(77, 214, 194, 0.18)",
                        "fill": True,
                        "tension": 0.35,
                    }],
                },
                "gaps": {
                    "type": "bar",
                    "labels": [f"{row['timeframe']}:{row['gap_status']}" for row in gap_summary],
                    "datasets": [{
                        "label": "Gap audit rows",
                        "data": [row["total"] for row in gap_summary],
                        "backgroundColor": ["#4dd6c2" if row["gap_status"] == "tolerated_broker_gap" else "#ff7c5c" for row in gap_summary],
                        "borderRadius": 12,
                    }],
                },
            },
        }

    async def fetch_signals(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            signal_rows = await conn.fetch(
                """
                SELECT
                    vss.signal_ref,
                    vss.signal_id,
                    vss.strategy_code,
                    vss.model_code,
                    vss.symbol,
                    vss.timeframe,
                    vss.mode,
                    vss.latest_event_type,
                    vss.latest_reason,
                    vss.latest_event_time,
                    vss.payload,
                    COALESCE(
                        vss.payload ->> 'direction',
                        sp.metadata ->> 'direction',
                        sp.direction
                    ) AS direction,
                    NULLIF(vss.payload ->> 'signal_strength', '')::double precision AS signal_strength
                FROM v_signal_state vss
                LEFT JOIN strategy_positions sp ON sp.signal_id = vss.signal_id
                WHERE vss.strategy_code = $1
                  AND vss.symbol = $2
                ORDER BY vss.latest_event_time DESC
                LIMIT 40
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            detector_rows = await conn.fetch(
                "SELECT * FROM v_detector_state WHERE strategy_code = $1 AND symbol = $2 ORDER BY observed_time DESC LIMIT 40",
                self.settings.strategy_code,
                self.settings.symbol,
            )
            signal_types = await conn.fetch(
                """
                SELECT event_type, COUNT(*) AS total
                FROM strategy_signal_events sse
                JOIN strategies s ON s.strategy_id = sse.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                GROUP BY event_type
                ORDER BY total DESC, event_type ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            detector_types = await conn.fetch(
                """
                SELECT detector_code, COUNT(*) AS total
                FROM detector_state_events dse
                JOIN detectors d ON d.detector_id = dse.detector_id
                JOIN strategies s ON s.strategy_id = dse.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = dse.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                GROUP BY detector_code
                ORDER BY total DESC, detector_code ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            latest_signal_mix = await conn.fetch(
                """
                SELECT latest_event_type, COUNT(*) AS total
                FROM v_signal_state
                WHERE strategy_code = $1 AND symbol = $2
                GROUP BY latest_event_type
                ORDER BY total DESC, latest_event_type ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            signal_models = await conn.fetch(
                """
                SELECT COALESCE(model_code, 'unknown') AS model_code, COUNT(*) AS total
                FROM v_signal_state
                WHERE strategy_code = $1 AND symbol = $2
                GROUP BY COALESCE(model_code, 'unknown')
                ORDER BY total DESC, model_code ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            detector_observation_mix = await conn.fetch(
                """
                SELECT observation_type, COUNT(*) AS total
                FROM v_detector_state
                WHERE strategy_code = $1 AND symbol = $2
                GROUP BY observation_type
                ORDER BY total DESC, observation_type ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
        signal_rows_payload = _rows_to_dicts(signal_rows)
        detector_rows_payload = _rows_to_dicts(detector_rows)
        signal_event_mix = _rows_to_dicts(signal_types)
        detector_mix = _rows_to_dicts(detector_types)
        latest_signal_mix_rows = _rows_to_dicts(latest_signal_mix)
        signal_model_rows = _rows_to_dicts(signal_models)
        detector_observation_rows = _rows_to_dicts(detector_observation_mix)
        latest_signal = signal_rows_payload[0] if signal_rows_payload else None
        latest_detector = detector_rows_payload[0] if detector_rows_payload else None
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "signals": signal_rows_payload,
            "detectors": detector_rows_payload,
            "signal_event_mix": signal_event_mix,
            "detector_mix": detector_mix,
            "latest_signal_mix": latest_signal_mix_rows,
            "signal_model_mix": signal_model_rows,
            "detector_observation_mix": detector_observation_rows,
            "latest_signal": latest_signal,
            "latest_detector": latest_detector,
            "summary": {
                "signal_states": len(signal_rows_payload),
                "detector_states": len(detector_rows_payload),
                "latest_signal_age_seconds": _seconds_since(latest_signal["latest_event_time"]) if latest_signal else None,
                "latest_detector_age_seconds": _seconds_since(latest_detector["observed_time"]) if latest_detector else None,
            },
            "charts": {
                "signal_events": {
                    "type": "bar",
                    "labels": [row["event_type"] for row in signal_event_mix],
                    "datasets": [{
                        "label": "Signal event volume",
                        "data": [row["total"] for row in signal_event_mix],
                        "backgroundColor": "#d9a441",
                        "borderRadius": 12,
                    }],
                },
                "detectors": {
                    "type": "doughnut",
                    "labels": [row["detector_code"] for row in detector_mix],
                    "datasets": [{
                        "data": [row["total"] for row in detector_mix],
                        "backgroundColor": ["#4dd6c2", "#99b2ff", "#d9a441", "#ff7c5c", "#6bd16b", "#8d7cff"],
                        "borderColor": "#0b1320",
                        "borderWidth": 2,
                    }],
                },
                "latest_states": {
                    "type": "doughnut",
                    "labels": [row["latest_event_type"] for row in latest_signal_mix_rows],
                    "datasets": [{
                        "data": [row["total"] for row in latest_signal_mix_rows],
                        "backgroundColor": ["#4dd6c2", "#d9a441", "#99b2ff", "#ff7c5c", "#6bd16b", "#8d7cff"],
                        "borderColor": "#0b1320",
                        "borderWidth": 2,
                    }],
                },
                "models": {
                    "type": "bar",
                    "labels": [row["model_code"] for row in signal_model_rows],
                    "datasets": [{
                        "label": "Latest signal states by model",
                        "data": [row["total"] for row in signal_model_rows],
                        "backgroundColor": ["#d9a441", "#4dd6c2", "#99b2ff", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
            },
        }

    async def fetch_activity(self) -> dict[str, Any]:
        live_enabled = self._live_execution_enabled()
        async with self.pool.acquire() as conn:
            summary = await conn.fetchrow(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '48 hours' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                window_range AS (
                    SELECT window_end - INTERVAL '48 hours' AS window_start, window_end
                    FROM window_bounds
                ),
                signal_window AS (
                    SELECT sse.signal_ref, sse.event_type, sse.mode, sse.event_time
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= w.window_start
                      AND sse.event_time <= w.window_end
                ),
                trade_window AS (
                    SELECT tle.signal_id, tle.event_type, tle.mode, tle.event_time, sp.pnl_cash
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    LEFT JOIN strategy_positions sp ON sp.signal_id = tle.signal_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= w.window_start
                      AND tle.event_time <= w.window_end
                )
                SELECT
                    (SELECT COUNT(DISTINCT CONCAT(mode, ':', signal_ref)) FROM signal_window) AS signal_refs_48h,
                    (SELECT COUNT(*) FROM signal_window) AS signal_events_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE event_type = 'candidate') AS candidate_events_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE event_type = 'confirmed') AS confirmed_events_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE event_type = 'rejected') AS rejected_events_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE event_type = 'closed') AS closed_signal_events_48h,
                    (SELECT COUNT(*) FROM trade_window WHERE event_type = 'OPENED') AS trades_opened_48h,
                    (SELECT COUNT(*) FROM trade_window WHERE event_type = 'CLOSED') AS trades_closed_48h,
                    (SELECT COALESCE(SUM(pnl_cash), 0) FROM trade_window WHERE event_type = 'CLOSED') AS net_pnl_48h,
                    (SELECT COUNT(*) FROM trade_window WHERE event_type = 'CLOSED' AND COALESCE(pnl_cash, 0) > 0) AS winning_trades_48h,
                    (SELECT COUNT(*) FROM trade_window WHERE event_type = 'CLOSED' AND COALESCE(pnl_cash, 0) < 0) AS losing_trades_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE mode = 'historical_replay')
                        + (SELECT COUNT(*) FROM trade_window WHERE mode = 'historical_replay') AS replay_events_48h,
                    (SELECT COUNT(*) FROM signal_window WHERE mode <> 'historical_replay')
                        + (SELECT COUNT(*) FROM trade_window WHERE mode <> 'historical_replay') AS live_events_48h
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
            daily_rows = await conn.fetch(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '7 days' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                days AS (
                    SELECT generate_series(
                        timezone('UTC', window_bounds.window_end)::date - INTERVAL '6 days',
                        timezone('UTC', window_bounds.window_end)::date,
                        INTERVAL '1 day'
                    )::date AS activity_date
                    FROM window_bounds
                ),
                signal_daily AS (
                    SELECT
                        timezone('UTC', sse.event_time)::date AS activity_date,
                        COUNT(DISTINCT CONCAT(sse.mode, ':', sse.signal_ref)) AS signal_refs,
                        COUNT(*) FILTER (WHERE sse.event_type = 'candidate') AS candidates,
                        COUNT(*) FILTER (WHERE sse.event_type = 'confirmed') AS confirmed,
                        COUNT(*) FILTER (WHERE sse.event_type = 'rejected') AS rejected,
                        COUNT(*) FILTER (WHERE sse.event_type = 'closed') AS signal_closed
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    CROSS JOIN window_bounds
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= timezone('UTC', window_bounds.window_end)::date - INTERVAL '6 days'
                      AND sse.event_time <= window_bounds.window_end
                    GROUP BY 1
                ),
                trade_daily AS (
                    SELECT
                        timezone('UTC', tle.event_time)::date AS activity_date,
                        COUNT(*) FILTER (WHERE tle.event_type = 'OPENED') AS trades_opened,
                        COUNT(*) FILTER (WHERE tle.event_type = 'CLOSED') AS trades_closed,
                        COUNT(*) FILTER (WHERE tle.event_type = 'CLOSED' AND COALESCE(sp.pnl_cash, 0) > 0) AS wins,
                        COUNT(*) FILTER (WHERE tle.event_type = 'CLOSED' AND COALESCE(sp.pnl_cash, 0) < 0) AS losses,
                        COALESCE(SUM(sp.pnl_cash) FILTER (WHERE tle.event_type = 'CLOSED'), 0) AS net_pnl,
                        COALESCE(MAX(sp.pnl_cash) FILTER (WHERE tle.event_type = 'CLOSED'), 0) AS best_trade,
                        COALESCE(MIN(sp.pnl_cash) FILTER (WHERE tle.event_type = 'CLOSED'), 0) AS worst_trade
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    LEFT JOIN strategy_positions sp ON sp.signal_id = tle.signal_id
                    CROSS JOIN window_bounds
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= timezone('UTC', window_bounds.window_end)::date - INTERVAL '6 days'
                      AND tle.event_time <= window_bounds.window_end
                    GROUP BY 1
                )
                SELECT
                    d.activity_date,
                    COALESCE(sd.signal_refs, 0) AS signal_refs,
                    COALESCE(sd.candidates, 0) AS candidate_signals,
                    COALESCE(sd.confirmed, 0) AS confirmed_signals,
                    COALESCE(sd.rejected, 0) AS rejected_signals,
                    COALESCE(sd.signal_closed, 0) AS closed_signal_events,
                    COALESCE(td.trades_opened, 0) AS trades_opened,
                    COALESCE(td.trades_closed, 0) AS trades_closed,
                    COALESCE(td.wins, 0) AS wins,
                    COALESCE(td.losses, 0) AS losses,
                    COALESCE(td.net_pnl, 0) AS net_pnl,
                    COALESCE(td.best_trade, 0) AS best_trade,
                    COALESCE(td.worst_trade, 0) AS worst_trade
                FROM days d
                LEFT JOIN signal_daily sd ON sd.activity_date = d.activity_date
                LEFT JOIN trade_daily td ON td.activity_date = d.activity_date
                ORDER BY d.activity_date DESC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
            timeline_rows = await conn.fetch(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '48 hours' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                window_range AS (
                    SELECT window_end - INTERVAL '48 hours' AS window_start, window_end
                    FROM window_bounds
                )
                SELECT *
                FROM (
                    SELECT
                        sse.event_time AS activity_time,
                        'signal'::text AS source_kind,
                        sse.event_type AS activity_type,
                        sse.mode,
                        COALESCE(sm.model_code, 'unknown') AS model_code,
                        tf.code AS timeframe,
                        sse.signal_ref AS reference_id,
                        sse.reason AS detail,
                        COALESCE(
                            sse.payload ->> 'direction',
                            sse.payload ->> 'trade_direction',
                            sse.payload ->> 'side'
                        ) AS direction,
                        NULL::double precision AS pnl_cash
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN strategy_models sm ON sm.model_id = sse.model_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    LEFT JOIN timeframes tf ON tf.timeframe_id = sse.timeframe_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= w.window_start
                      AND sse.event_time <= w.window_end

                    UNION ALL

                    SELECT
                        tle.event_time AS activity_time,
                        'trade'::text AS source_kind,
                        tle.event_type AS activity_type,
                        tle.mode,
                        COALESCE(sm.model_code, 'unknown') AS model_code,
                        COALESCE(sig_tf.timeframe, sp.metadata ->> 'timeframe') AS timeframe,
                        tle.signal_id AS reference_id,
                        COALESCE(tle.status, sp.contract_id) AS detail,
                        sp.direction,
                        sp.pnl_cash
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN strategy_models sm ON sm.model_id = tle.model_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    LEFT JOIN strategy_positions sp ON sp.signal_id = tle.signal_id
                    CROSS JOIN window_range w
                    LEFT JOIN LATERAL (
                        SELECT tf.code AS timeframe
                        FROM strategy_signal_events sse_tf
                        LEFT JOIN timeframes tf ON tf.timeframe_id = sse_tf.timeframe_id
                        WHERE sse_tf.signal_id = tle.signal_id
                        ORDER BY sse_tf.event_time DESC NULLS LAST, sse_tf.signal_event_id DESC
                        LIMIT 1
                    ) sig_tf ON TRUE
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= w.window_start
                      AND tle.event_time <= w.window_end
                ) recent_activity
                ORDER BY activity_time DESC, source_kind ASC
                LIMIT 120
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
            hourly_rows = await conn.fetch(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '48 hours' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                window_range AS (
                    SELECT window_end - INTERVAL '48 hours' AS window_start, window_end
                    FROM window_bounds
                ),
                hours AS (
                    SELECT generate_series(
                        date_trunc('hour', timezone('UTC', window_range.window_end)) - INTERVAL '47 hours',
                        date_trunc('hour', timezone('UTC', window_range.window_end)),
                        INTERVAL '1 hour'
                    ) AS bucket
                    FROM window_range
                ),
                signal_hourly AS (
                    SELECT date_trunc('hour', timezone('UTC', sse.event_time)) AS bucket, COUNT(*) AS total
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= w.window_start
                      AND sse.event_time <= w.window_end
                    GROUP BY 1
                ),
                trade_hourly AS (
                    SELECT date_trunc('hour', timezone('UTC', tle.event_time)) AS bucket, COUNT(*) AS total
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= w.window_start
                      AND tle.event_time <= w.window_end
                    GROUP BY 1
                )
                SELECT
                    h.bucket,
                    TO_CHAR(h.bucket, 'MM-DD HH24:MI') AS bucket_label,
                    COALESCE(sh.total, 0) AS signal_events,
                    COALESCE(th.total, 0) AS trade_events
                FROM hours h
                LEFT JOIN signal_hourly sh ON sh.bucket = h.bucket
                LEFT JOIN trade_hourly th ON th.bucket = h.bucket
                ORDER BY h.bucket ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
            mode_mix_rows = await conn.fetch(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '48 hours' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                window_range AS (
                    SELECT window_end - INTERVAL '48 hours' AS window_start, window_end
                    FROM window_bounds
                )
                SELECT mode, COUNT(*) AS total
                FROM (
                    SELECT sse.mode
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= w.window_start
                      AND sse.event_time <= w.window_end
                    UNION ALL
                    SELECT tle.mode
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= w.window_start
                      AND tle.event_time <= w.window_end
                ) mode_events
                GROUP BY mode
                ORDER BY total DESC, mode ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
            event_mix_rows = await conn.fetch(
                """
                WITH latest_event AS (
                    SELECT MAX(event_time) AS latest_time
                    FROM (
                        SELECT sse.event_time AS event_time
                        FROM strategy_signal_events sse
                        JOIN strategies s ON s.strategy_id = sse.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                        UNION ALL
                        SELECT tle.event_time AS event_time
                        FROM trade_lifecycle_events tle
                        JOIN strategies s ON s.strategy_id = tle.strategy_id
                        LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                        WHERE s.strategy_code = $1
                          AND (i.symbol = $2 OR i.symbol IS NULL)
                    ) events
                ),
                window_bounds AS (
                    SELECT
                        CASE
                            WHEN $3 = FALSE THEN COALESCE(latest_time, NOW())
                            WHEN latest_time IS NULL THEN NOW()
                            WHEN latest_time < NOW() - INTERVAL '48 hours' THEN latest_time
                            ELSE NOW()
                        END AS window_end
                    FROM latest_event
                ),
                window_range AS (
                    SELECT window_end - INTERVAL '48 hours' AS window_start, window_end
                    FROM window_bounds
                )
                SELECT activity_type, COUNT(*) AS total
                FROM (
                    SELECT sse.event_type AS activity_type
                    FROM strategy_signal_events sse
                    JOIN strategies s ON s.strategy_id = sse.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND sse.event_time >= w.window_start
                      AND sse.event_time <= w.window_end
                    UNION ALL
                    SELECT LOWER(tle.event_type) AS activity_type
                    FROM trade_lifecycle_events tle
                    JOIN strategies s ON s.strategy_id = tle.strategy_id
                    LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                    CROSS JOIN window_range w
                    WHERE s.strategy_code = $1
                      AND (i.symbol = $2 OR i.symbol IS NULL)
                      AND tle.event_time >= w.window_start
                      AND tle.event_time <= w.window_end
                ) recent_events
                GROUP BY activity_type
                ORDER BY total DESC, activity_type ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
                live_enabled,
            )
        summary_payload = _json_safe(dict(summary)) if summary else None
        timeline_payload = _rows_to_dicts(timeline_rows)
        daily_payload = _rows_to_dicts(daily_rows)
        hourly_payload = _rows_to_dicts(hourly_rows)
        mode_mix_payload = _rows_to_dicts(mode_mix_rows)
        event_mix_payload = _rows_to_dicts(event_mix_rows)
        latest_activity = timeline_payload[0] if timeline_payload else None
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "summary": summary_payload,
            "timeline": timeline_payload,
            "daily_summary": daily_payload,
            "latest_activity": latest_activity,
            "mode_mix": mode_mix_payload,
            "event_mix": event_mix_payload,
            "charts": {
                "hourly": {
                    "type": "bar",
                    "labels": [row["bucket_label"] for row in hourly_payload],
                    "datasets": [
                        {
                            "label": "Signal events",
                            "data": [row["signal_events"] for row in hourly_payload],
                            "backgroundColor": "#d9a441",
                            "borderRadius": 10,
                        },
                        {
                            "label": "Trade events",
                            "data": [row["trade_events"] for row in hourly_payload],
                            "backgroundColor": "#4dd6c2",
                            "borderRadius": 10,
                        },
                    ],
                    "options": {
                        "scales": {
                            "x": {"stacked": True},
                            "y": {"stacked": True},
                        }
                    },
                },
                "daily_pnl": {
                    "type": "line",
                    "labels": [str(row["activity_date"]) for row in reversed(daily_payload)],
                    "datasets": [{
                        "label": "Daily net PnL",
                        "data": [row["net_pnl"] for row in reversed(daily_payload)],
                        "borderColor": "#4dd6c2",
                        "backgroundColor": "rgba(77, 214, 194, 0.18)",
                        "fill": True,
                        "tension": 0.35,
                    }],
                },
                "event_mix": {
                    "type": "doughnut",
                    "labels": [row["activity_type"] for row in event_mix_payload],
                    "datasets": [{
                        "data": [row["total"] for row in event_mix_payload],
                        "backgroundColor": ["#d9a441", "#4dd6c2", "#99b2ff", "#ff7c5c", "#6bd16b", "#8d7cff"],
                        "borderColor": "#0b1320",
                        "borderWidth": 2,
                    }],
                },
                "mode_mix": {
                    "type": "bar",
                    "labels": [row["mode"] for row in mode_mix_payload],
                    "datasets": [{
                        "label": "Events in last 48h",
                        "data": [row["total"] for row in mode_mix_payload],
                        "backgroundColor": ["#4dd6c2", "#99b2ff", "#d9a441", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
            },
        }

    async def fetch_trades(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            summary = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) AS total_positions,
                    COUNT(*) FILTER (WHERE status = 'ACTIVE') AS active_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE') AS settled_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash > 0) AS winning_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash < 0) AS losing_positions,
                    COUNT(*) FILTER (WHERE status <> 'ACTIVE' AND pnl_cash = 0) AS flat_positions,
                    COALESCE(SUM(pnl_cash), 0) AS total_pnl,
                    COALESCE(AVG(pnl_cash) FILTER (WHERE status <> 'ACTIVE'), 0) AS avg_settled_pnl,
                    COALESCE(MAX(pnl_cash), 0) AS best_pnl,
                    COALESCE(MIN(pnl_cash), 0) AS worst_pnl
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            positions = await conn.fetch(
                """
                SELECT
                    sp.signal_id,
                    COALESCE(sm.model_code, 'unknown') AS model_code,
                    sp.metadata->>'timeframe' AS timeframe,
                    sp.mode,
                    sp.direction,
                    sp.status,
                    sp.entry_time,
                    sp.exit_time,
                    sp.entry_price,
                    sp.exit_price,
                    sp.pnl_cash,
                    sp.contract_id,
                    sp.metadata
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN strategy_models sm ON sm.model_id = sp.model_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                ORDER BY sp.entry_time DESC NULLS LAST, sp.updated_at DESC NULLS LAST
                LIMIT 40
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            latest_snapshot = await conn.fetchrow(
                """
                SELECT
                    rs.mode,
                    rs.snapshot_time,
                    rs.balance,
                    rs.open_trades_count,
                    rs.pending_sweeps_count
                FROM strategy_runtime_snapshots rs
                JOIN strategies s ON s.strategy_id = rs.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = rs.instrument_id
                WHERE s.strategy_code = $1
                  AND (i.symbol = $2 OR i.symbol IS NULL)
                ORDER BY rs.snapshot_time DESC
                LIMIT 1
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            lifecycle = await conn.fetch(
                """
                SELECT
                    tle.signal_id,
                    COALESCE(sm.model_code, 'unknown') AS model_code,
                    tle.mode,
                    tle.event_type,
                    tle.event_time,
                    tle.status,
                    tle.payload
                FROM trade_lifecycle_events tle
                JOIN strategies s ON s.strategy_id = tle.strategy_id
                LEFT JOIN strategy_models sm ON sm.model_id = tle.model_id
                LEFT JOIN instruments i ON i.instrument_id = tle.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                ORDER BY tle.event_time DESC
                LIMIT 50
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            by_model = await conn.fetch(
                """
                SELECT
                    COALESCE(sm.model_code, 'unknown') AS model_code,
                    COUNT(*) AS total_positions,
                    COUNT(*) FILTER (WHERE sp.status = 'ACTIVE') AS active_positions,
                    COALESCE(SUM(sp.pnl_cash), 0) AS total_pnl
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN strategy_models sm ON sm.model_id = sp.model_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                GROUP BY COALESCE(sm.model_code, 'unknown')
                ORDER BY total_positions DESC, model_code ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
            by_status = await conn.fetch(
                """
                SELECT status, COUNT(*) AS total
                FROM strategy_positions sp
                JOIN strategies s ON s.strategy_id = sp.strategy_id
                LEFT JOIN instruments i ON i.instrument_id = sp.instrument_id
                WHERE s.strategy_code = $1 AND (i.symbol = $2 OR i.symbol IS NULL)
                GROUP BY status
                ORDER BY total DESC, status ASC
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
        model_mix = _rows_to_dicts(by_model)
        summary_payload = _json_safe(dict(summary)) if summary else None
        if summary_payload:
            settled_positions = int(summary_payload.get("settled_positions") or 0)
            winning_positions = int(summary_payload.get("winning_positions") or 0)
            summary_payload["win_rate"] = round((winning_positions / settled_positions) * 100, 2) if settled_positions else 0.0
        status_mix = _rows_to_dicts(by_status)
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "summary": summary_payload,
            "positions": _rows_to_dicts(positions),
            "latest_snapshot": _json_safe(dict(latest_snapshot)) if latest_snapshot else None,
            "lifecycle": _rows_to_dicts(lifecycle),
            "by_model": model_mix,
            "status_mix": status_mix,
            "charts": {
                "model_positions": {
                    "type": "bar",
                    "labels": [row["model_code"] for row in model_mix],
                    "datasets": [{
                        "label": "Positions",
                        "data": [row["total_positions"] for row in model_mix],
                        "backgroundColor": ["#d9a441", "#4dd6c2", "#99b2ff", "#ff7c5c"],
                        "borderRadius": 12,
                    }],
                },
                "model_pnl": {
                    "type": "line",
                    "labels": [row["model_code"] for row in model_mix],
                    "datasets": [{
                        "label": "PnL",
                        "data": [row["total_pnl"] for row in model_mix],
                        "borderColor": "#4dd6c2",
                        "backgroundColor": "rgba(77, 214, 194, 0.18)",
                        "fill": True,
                        "tension": 0.35,
                    }],
                },
                "status_mix": {
                    "type": "doughnut",
                    "labels": [row["status"] for row in status_mix],
                    "datasets": [{
                        "data": [row["total"] for row in status_mix],
                        "backgroundColor": ["#4dd6c2", "#99b2ff", "#d9a441", "#ff7c5c", "#6bd16b", "#8d7cff"],
                        "borderColor": "#0b1320",
                        "borderWidth": 2,
                    }],
                },
            },
        }

    async def fetch_persistence(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            offset_rows = await conn.fetch(
                "SELECT consumer_name, stream_name, last_stream_id, updated_at FROM consumer_offsets ORDER BY updated_at DESC"
            )
            event_mix = await conn.fetch(
                """
                SELECT event_type, COUNT(*) AS total, MAX(event_time) AS latest_event_time
                FROM persisted_events
                GROUP BY event_type
                ORDER BY total DESC, event_type ASC
                LIMIT 20
                """
            )
            event_counts = await conn.fetchrow(
                "SELECT COUNT(*) AS total_events, MAX(inserted_at) AS latest_inserted_at FROM persisted_events"
            )
            snapshot_rows = await conn.fetch(
                """
                SELECT
                    s.strategy_code,
                    rs.mode,
                    rs.snapshot_time,
                    rs.balance,
                    rs.open_trades_count,
                    rs.pending_sweeps_count
                FROM strategy_runtime_snapshots rs
                JOIN strategies s ON s.strategy_id = rs.strategy_id
                ORDER BY rs.snapshot_time DESC
                LIMIT 20
                """
            )
            integrity = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE handoff_ready IS FALSE) AS handoff_rows_not_ready,
                    (
                        SELECT COUNT(*)
                        FROM v_candle_gap_status
                        WHERE symbol = $2 AND gap_status = 'unresolved_data_gap'
                    ) AS unresolved_gap_audits
                FROM v_handoff_completeness
                WHERE strategy_code = $1 AND symbol = $2
                """,
                self.settings.strategy_code,
                self.settings.symbol,
            )
        event_summary = _rows_to_dicts(event_mix)
        offsets_payload = _rows_to_dicts(offset_rows)
        snapshots_payload = _rows_to_dicts(snapshot_rows)
        event_counts_payload = _json_safe(dict(event_counts)) if event_counts else None
        latest_offset = offsets_payload[0] if offsets_payload else None
        latest_snapshot = snapshots_payload[0] if snapshots_payload else None
        return {
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "offsets": offsets_payload,
            "events": event_counts_payload,
            "event_mix": event_summary,
            "snapshots": snapshots_payload,
            "integrity": _json_safe(dict(integrity)) if integrity else None,
            "summary": {
                "latest_event_age_seconds": _seconds_since(event_counts_payload["latest_inserted_at"]) if event_counts_payload and event_counts_payload.get("latest_inserted_at") else None,
                "latest_snapshot_age_seconds": _seconds_since(latest_snapshot["snapshot_time"]) if latest_snapshot else None,
                "latest_offset_age_seconds": _seconds_since(latest_offset["updated_at"]) if latest_offset else None,
                "offset_count": len(offsets_payload),
            },
            "charts": {
                "events": {
                    "type": "bar",
                    "labels": [row["event_type"] for row in event_summary],
                    "datasets": [{
                        "label": "Persisted events",
                        "data": [row["total"] for row in event_summary],
                        "backgroundColor": "#99b2ff",
                        "borderRadius": 12,
                    }],
                }
            },
        }

    async def fetch_integrity(self) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            handoff = await conn.fetchrow(
                "SELECT COUNT(*) FILTER (WHERE handoff_ready IS FALSE) AS handoff_rows_not_ready FROM v_handoff_completeness WHERE strategy_code = $1 AND symbol = $2",
                self.settings.strategy_code,
                self.settings.symbol,
            )
            gaps = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE gap_status = 'unresolved_data_gap') AS unresolved_gap_audits,
                    COUNT(*) FILTER (WHERE gap_status = 'tolerated_broker_gap') AS tolerated_gap_audits
                FROM v_candle_gap_status
                WHERE symbol = $1
                """,
                self.settings.symbol,
            )
            candles = await conn.fetch(
                "SELECT timeframe, row_count, earliest_open_time, latest_open_time FROM v_candle_readiness WHERE symbol = $1 ORDER BY timeframe",
                self.settings.symbol,
            )
            readiness = await conn.fetch(
                "SELECT timeframe, replay_status, handoff_ready, live_lag_seconds FROM v_handoff_completeness WHERE strategy_code = $1 AND symbol = $2 ORDER BY timeframe",
                self.settings.strategy_code,
                self.settings.symbol,
            )
        handoff_bad = int(handoff["handoff_rows_not_ready"] or 0) if handoff else 0
        unresolved = int(gaps["unresolved_gap_audits"] or 0) if gaps else 0
        status = "ok" if handoff_bad == 0 and unresolved == 0 else "issues_found"
        return {
            "status": status,
            "generated_at": _json_safe(datetime.now(timezone.utc)),
            "handoff_integrity": _json_safe(dict(handoff)) if handoff else None,
            "gap_integrity": _json_safe(dict(gaps)) if gaps else None,
            "candles": sorted(_rows_to_dicts(candles), key=lambda item: TIMEFRAME_ORDER.get(str(item["timeframe"]), 99)),
            "readiness": sorted(_rows_to_dicts(readiness), key=lambda item: TIMEFRAME_ORDER.get(str(item["timeframe"]), 99)),
        }

    async def record_admin_action_start(
        self,
        *,
        action: str,
        requested_by: str,
        meta: dict[str, Any] | None = None,
    ) -> int:
        meta_payload = json.dumps(_json_safe(meta or {}))
        async with self.pool.acquire() as conn:
            action_id = await conn.fetchval(
                """
                INSERT INTO admin_actions (action_code, requested_by, status, meta)
                VALUES ($1, $2, 'started', $3::jsonb)
                RETURNING admin_action_id
                """,
                action,
                requested_by,
                meta_payload,
            )
        return int(action_id or 0)

    async def record_admin_action_finish(
        self,
        *,
        action_id: int,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        result_payload = json.dumps(_json_safe(result or {}))
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE admin_actions
                SET status = $2,
                    result = $3::jsonb,
                    error = $4,
                    completed_at = NOW()
                WHERE admin_action_id = $1
                """,
                int(action_id),
                status,
                result_payload,
                error,
            )
