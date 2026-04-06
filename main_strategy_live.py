"""
Project path: main_strategy_live.py

Live runner for the new backtest-aligned strategy pipeline.

This entrypoint keeps the proven live connectivity stack from `src/connection`
(Deriv websocket + candle close confirmation), while running the same strategy
detectors used in `backtest/engine.py` for live development validation.

Default mode is detection/paper only:
  - No broker order submission
  - Signals + diagnostics are published to Redis and logs

Demo auto-execution can be enabled with:
  - LIVE_EXECUTION_MODE=detect_only
  - AUTO_EXECUTE_ON_DEMO=true

Run:
    python3 main_strategy_live.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from analysis.confluence import ConfluenceScorer
from analysis.draw_on_liquidity import DOLAnalyzer
from analysis.imbalance import FVGDetector
from analysis.liquidity import LiquidityMapper, LiquidityPool
from analysis.order_blocks import OrderBlockDetector
from analysis.structure import StructureAnalyzer, TrendBias
from analysis.sweep_detector import SweepDetector, SweepEvent
from config import (
    BACKTEST_LOOKBACKS,
    BACKTEST_MAX_POOLS,
    CHOCH_WINDOW_MAX,
    CHOCH_WINDOW_MIN,
    CONFLUENCE_MIN,
)
from core.candle import Candle
from core.data_aligner import DataAligner
from entry.model_a import ModelAEngine
from entry.model_b import ModelBEngine
from entry.signal import TradeSignal
from execution.deriv_client import DerivClient as ExecutionDerivClient
from execution.order_executor import OrderExecutor
from execution.order_tracker import OrderTracker
from risk.trade_manager import TradeManager
from src.connection.candle_handler import GRAN_TO_LABEL, CandleHandler
from src.connection.deriv_client import DerivClient
from src.data.integrity import format_issues, has_critical_issues, validate_candle_data
from src.persistence.candle_history import (
    DEFAULT_STORAGE_TIMEFRAMES,
    DEFAULT_REQUIRED_TIMEFRAMES,
    GapInfo,
    candle_row_from_stream,
    classify_tolerated_segments,
    expand_timeframes_with_neighbors,
    history_missing_segments,
    parse_timeframes,
    summarize_frame_coverage,
)
from src.persistence.detector_state import compact_observation_key
from src.persistence.emit_event import EventEmitter
from src.persistence.postgres_store import PostgresStore
from src.runtime_symbol import validate_runtime_symbol
from src.state.redis_client import RedisClient
from services.candle_backfill_service import (
    apply_retention,
    find_runtime_gaps,
    heal_gaps_from_deriv,
    load_history_dataframes,
    load_runtime_dataframes,
    run_backfill_once,
)
from services.historical_replay_service import run_historical_replay_once


load_dotenv()

LABEL_TO_TF = {"1d": "D", "4h": "H4", "1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}
TF_TO_LABEL = {"D": "1d", "H4": "4h", "H1": "1h", "M15": "15m", "M5": "5m", "M1": "1m"}

VALID_PERSISTENCE_MODES = {"off", "shadow", "active"}
LIVE_STRATEGY_ID = "main_strategy_live"
GAP_SECONDS_BY_LABEL = {"1d": 86400, "4h": 14400, "1h": 3600, "15m": 900, "5m": 300, "1m": 60}
STORAGE_TF_SECONDS = {"D": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300, "M1": 60}
VALID_STARTUP_CANDLE_SOURCES = {"pg_first", "websocket_first"}
STRATEGY_MANDATORY_TFS = ("H1", "M15", "M1")


def configure_logging() -> None:
    on_railway = os.environ.get("RAILWAY_ENVIRONMENT") is not None
    shared = [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.ExceptionRenderer(),
    ]
    structlog.configure(
        processors=shared + [structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)

    stream = logging.StreamHandler(sys.stdout)
    stream.setLevel(logging.INFO)
    stream_renderer = (
        structlog.processors.JSONRenderer()
        if on_railway
        else structlog.dev.ConsoleRenderer()
    )
    stream.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                stream_renderer,
            ],
            foreign_pre_chain=shared,
        )
    )
    root.addHandler(stream)

    if not on_railway:
        log_dir = Path("logs/structured")
        log_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        file_handler = logging.FileHandler(
            log_dir / f"strategy_live_{day}.log", mode="a", encoding="utf-8"
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                processors=[
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                    structlog.processors.JSONRenderer(),
                ],
                foreign_pre_chain=shared,
            )
        )
        root.addHandler(file_handler)


def load_runtime_config() -> dict:
    log = structlog.get_logger()
    candidates = [
        Path("config/config.yaml"),
        Path("config_base.yaml"),
        Path("config/config_base.yaml"),
    ]
    for path in candidates:
        if not path.exists():
            continue
        with open(path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        if "account" in cfg and "type" in cfg["account"]:
            log.info("runtime_config_loaded", path=str(path))
            return cfg

    raise RuntimeError(
        "No runtime config with account.type found. Checked: "
        "config/config.yaml, config_base.yaml, config/config_base.yaml"
    )


def _epoch_to_ms(epoch_value: int | float) -> int:
    epoch_int = int(epoch_value)
    return epoch_int if epoch_int > 1_000_000_000_000 else epoch_int * 1000


def _df_to_candles(df, timeframe: str, max_rows: int) -> list[Candle]:
    if df is None or len(df) == 0:
        return []

    compact = (
        df[["epoch", "open", "high", "low", "close"]]
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
    )
    if max_rows > 0:
        compact = compact.tail(max_rows)

    candles: list[Candle] = []
    for row in compact.itertuples(index=False):
        candles.append(
            Candle(
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=1.0,
                timestamp=_epoch_to_ms(row.epoch),
                timeframe=timeframe,
            )
        )
    return candles


def _as_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(raw: str | None, default: int, minimum: int = 0) -> int:
    try:
        value = int(raw) if raw is not None else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(minimum, value)


def _normalize_persistence_mode(raw: str | None) -> str:
    mode = (raw or "shadow").strip().lower()
    if mode not in VALID_PERSISTENCE_MODES:
        return "shadow"
    return mode


def _normalize_startup_candle_source(raw: str | None) -> str:
    source = (raw or "pg_first").strip().lower()
    if source not in VALID_STARTUP_CANDLE_SOURCES:
        return "pg_first"
    return source


def _row_limits(history_days: int, m1_runtime_window_days: int) -> dict[str, int]:
    d1_rows = max(260, history_days + 32)
    h4_rows = max(260, history_days * 6 + 96)
    h1_rows = max(260, history_days * 24 + 256)
    m15_rows = max(260, history_days * 96 + 512)
    m5_rows = max(260, history_days * 288 + 768)
    m1_rows = max(260, m1_runtime_window_days * 1440 + 1024)
    return {
        "1d": d1_rows,
        "4h": h4_rows,
        "1h": h1_rows,
        "15m": m15_rows,
        "5m": m5_rows,
        "1m": m1_rows,
    }


def _critical_lookback_bars_by_label() -> dict[str, int]:
    return {
        "1h": max(24, int(BACKTEST_LOOKBACKS.get("H1", 180))),
        "15m": max(24, int(BACKTEST_LOOKBACKS.get("M15", 180))),
        "1m": max(24, int(BACKTEST_LOOKBACKS.get("M1", 120))),
    }


def _partition_runtime_gaps(
    *,
    gaps: list[GapInfo],
    frames: dict[str, object],
    lookback_bars_by_label: dict[str, int],
    tail_buffer_bars: int,
) -> tuple[list[GapInfo], list[GapInfo]]:
    cutoff_by_tf: dict[str, int] = {}
    for label, lookback_bars in lookback_bars_by_label.items():
        frame = frames.get(label)
        if frame is None or len(frame) == 0:
            continue
        latest_epoch = int(frame["epoch"].iloc[-1])
        step = GAP_SECONDS_BY_LABEL[label]
        required_bars = max(1, int(lookback_bars) + int(tail_buffer_bars))
        cutoff_by_tf[LABEL_TO_TF[label]] = latest_epoch - (required_bars * step)

    critical: list[GapInfo] = []
    historical: list[GapInfo] = []
    for gap in gaps:
        cutoff = cutoff_by_tf.get(gap.timeframe)
        if cutoff is None:
            critical.append(gap)
            continue
        if int(gap.next_epoch_s) >= int(cutoff):
            critical.append(gap)
        else:
            historical.append(gap)
    return critical, historical


def _filter_historical_gaps_for_heal(
    *,
    gaps: list[GapInfo],
    frames: dict[str, object],
    window_hours: int,
) -> list[GapInfo]:
    if not gaps:
        return []
    latest_epoch_s = 0
    for frame in frames.values():
        if frame is None or len(frame) == 0:
            continue
        latest_epoch_s = max(latest_epoch_s, int(frame["epoch"].iloc[-1]))
    if latest_epoch_s <= 0:
        return []
    cutoff = latest_epoch_s - int(window_hours) * 3600
    return [gap for gap in gaps if int(gap.next_epoch_s) >= int(cutoff)]


def _history_window_bounds_ms(
    *,
    now_ms: int,
    timeframe: str,
    history_days: int,
) -> tuple[int, int, int]:
    step_s = STORAGE_TF_SECONDS[timeframe]
    step_ms = step_s * 1000
    end_ms = (int(now_ms) // step_ms) * step_ms - step_ms
    start_ms = end_ms - int(history_days) * 24 * 3600 * 1000 + step_ms
    expected_rows = max(1, int(((end_ms - start_ms) // step_ms) + 1))
    return start_ms, end_ms, expected_rows


def _required_timeframes_from_env(raw: str | None) -> tuple[str, ...]:
    configured = list(
        parse_timeframes(
            raw,
            default=DEFAULT_REQUIRED_TIMEFRAMES,
        )
    )
    missing_strategy = [tf for tf in STRATEGY_MANDATORY_TFS if tf not in configured]
    if missing_strategy:
        configured.extend(missing_strategy)
    seen: set[str] = set()
    ordered: list[str] = []
    for tf in configured:
        if tf in seen:
            continue
        seen.add(tf)
        ordered.append(tf)
    return tuple(ordered)


def _storage_timeframes_from_env(raw: str | None) -> tuple[str, ...]:
    return parse_timeframes(
        raw,
        default=DEFAULT_STORAGE_TIMEFRAMES,
    )


def _build_deriv_candle_streams(storage_timeframes: tuple[str, ...]) -> list[dict]:
    tf_to_granularity = {
        "D": 86400,
        "H4": 14400,
        "H1": 3600,
        "M15": 900,
        "M5": 300,
        "M1": 60,
    }
    streams: list[dict] = []
    for tf in storage_timeframes:
        label = TF_TO_LABEL[tf]
        streams.append(
            {
                "granularity": tf_to_granularity[tf],
                "label": label,
                "count": 320,
            }
        )
    streams.sort(key=lambda s: s["granularity"], reverse=True)
    return streams


def resolve_execution_policy(
    account_type: str,
    requested_mode: str | None,
    auto_execute_on_demo: bool,
    allow_live_execution: bool = False,
) -> tuple[str, bool, str]:
    """
    Resolve final execution mode.

    Modes:
      - detect_only: strategy detects and tracks, but places no broker orders
      - execute_live: strategy also places/cancels broker orders
    """
    account = (account_type or "").strip().lower()
    requested = (requested_mode or "detect_only").strip().lower()
    mode_aliases = {
        "demo": "demo_execution",
        "demo_execution": "demo_execution",
        "execute_demo": "demo_execution",
        "live": "live_execution",
        "live_execution": "live_execution",
        "execute_live": "demo_execution",
        "detect_only": "detect_only",
    }
    requested = mode_aliases.get(requested, requested)

    if requested not in {"detect_only", "demo_execution", "live_execution"}:
        return "detect_only", False, f"invalid_mode_{requested}"

    if requested == "demo_execution":
        if account != "demo":
            return "detect_only", False, "blocked_non_demo_account"
        return "execute_live", True, "explicit_execute_live_demo"

    if requested == "live_execution":
        if account == "demo":
            return "detect_only", False, "blocked_demo_account_live_request"
        if not allow_live_execution:
            return "detect_only", False, "live_execution_not_armed"
        return "execute_live", True, "explicit_execute_live"

    if auto_execute_on_demo and account == "demo":
        return "execute_live", True, "auto_execute_on_demo"

    return "detect_only", False, "detect_only_default"


class LiveExecutionGateway:
    """Broker execution bridge for detected trade signals."""

    def __init__(self, enabled: bool, reason: str) -> None:
        self.enabled = bool(enabled)
        self.reason = reason
        self.client: ExecutionDerivClient | None = None
        self.tracker = OrderTracker()
        self.signal_to_contract: dict[str, str] = {}
        self.log = structlog.get_logger().bind(component="live_execution_gateway")

    async def start(self) -> None:
        if not self.enabled:
            self.log.info("execution_disabled", reason=self.reason)
            return
        try:
            self.client = ExecutionDerivClient()
            await self.client.connect()
            self.log.info("execution_client_ready")
        except Exception as exc:
            self.enabled = False
            self.reason = "execution_client_connect_failed"
            self.log.error("execution_client_connect_failed", error=str(exc))

    async def stop(self) -> None:
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception as exc:  # pragma: no cover - best-effort shutdown
                self.log.warning("execution_client_disconnect_failed", error=str(exc))
        self.client = None

    async def set_enabled(self, enabled: bool, reason: str) -> None:
        if enabled:
            if self.enabled and self.client is not None:
                self.reason = reason
                return
            self.enabled = True
            self.reason = reason
            await self.start()
            return

        if self.enabled:
            self.enabled = False
            self.reason = reason
            await self.stop()

    def reset_runtime_state(self, reason: str) -> None:
        self.tracker = OrderTracker()
        self.signal_to_contract.clear()
        self.log.warning("execution_runtime_reset", reason=reason)

    def contract_for_signal(self, signal_id: str) -> str | None:
        return self.signal_to_contract.get(signal_id)

    async def place_signal(self, signal: TradeSignal) -> str | None:
        if not self.enabled or self.client is None:
            return None

        try:
            contract_id = await OrderExecutor.execute_signal(signal, self.client)
        except Exception as exc:
            self.log.error(
                "order_placement_failed",
                signal_id=signal.signal_id,
                model=signal.model,
                error=str(exc),
            )
            return None

        self.tracker.add(contract_id, signal)
        self.signal_to_contract[signal.signal_id] = contract_id
        self.log.info(
            "order_placed",
            signal_id=signal.signal_id,
            contract_id=contract_id,
            model=signal.model,
            direction=signal.direction,
        )
        return contract_id

    async def close_signal(self, signal: TradeSignal, reason: str) -> str | None:
        if not self.enabled or self.client is None:
            return None

        contract_id = self.signal_to_contract.get(signal.signal_id)
        if contract_id is None:
            return None

        try:
            await OrderExecutor.cancel_pending(contract_id, self.client)
            self.log.info(
                "order_close_sent",
                contract_id=contract_id,
                signal_id=signal.signal_id,
                reason=reason,
            )
        except Exception as exc:
            self.log.warning(
                "order_close_failed",
                contract_id=contract_id,
                signal_id=signal.signal_id,
                reason=reason,
                error=str(exc),
            )
        finally:
            self.tracker.remove(contract_id)
            self.signal_to_contract.pop(signal.signal_id, None)

        return contract_id


class LiveStrategyDetector:
    """Stateful live evaluator that mirrors backtest signal logic."""

    def __init__(
        self,
        redis_client: RedisClient,
        event_emitter: EventEmitter,
        execution_gateway: LiveExecutionGateway,
        initial_balance: float,
        symbol: str,
        m15_stride: int = 1,
        pg_store: PostgresStore | None = None,
        strategy_id: str = LIVE_STRATEGY_ID,
    ) -> None:
        self.rc = redis_client
        self.emitter = event_emitter
        self.execution = execution_gateway
        self.pg = pg_store
        self.strategy_id = strategy_id
        self.symbol = symbol
        self.initial_balance = float(initial_balance)
        self.balance = float(initial_balance)
        self.m15_stride = max(1, int(m15_stride))
        self.trade_manager = TradeManager()
        self.open_trades: list[tuple[TradeSignal, int]] = []
        self.pending_sweeps: list[SweepEvent] = []
        self.seen_sweeps: set[tuple[int, str, float]] = set()
        self.m15_iterations = 0
        self.diagnostics: dict[str, int] = {
            "m15_closes_seen": 0,
            "iterations_with_windows": 0,
            "iterations_with_pools": 0,
            "model_a_candidates": 0,
            "model_a_confluence_pass": 0,
            "model_a_signals": 0,
            "sweeps_detected": 0,
            "sweeps_pending_added": 0,
            "sweeps_pending_expired": 0,
            "sweeps_pending_max_active": 0,
            "model_b_candidates": 0,
            "model_b_evaluations": 0,
            "model_b_signals": 0,
            "model_b_reject_no_choch": 0,
            "model_b_reject_no_fvg_or_ob": 0,
            "model_b_reject_other": 0,
            "trades_closed_tp4": 0,
            "trades_closed_stopped": 0,
        }
        self.log = structlog.get_logger().bind(component="strategy_live_detector")

    def reset_runtime_state(self, reason: str) -> None:
        self.open_trades.clear()
        self.pending_sweeps.clear()
        self.seen_sweeps.clear()
        self.execution.reset_runtime_state(reason=reason)
        self.log.info("detector_runtime_reset", reason=reason)

    @staticmethod
    def _signal_from_trade_row(row: dict) -> TradeSignal | None:
        metadata = row.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        pool_meta = metadata.get("pool") or {}
        if not isinstance(pool_meta, dict):
            pool_meta = {}
        try:
            pool = LiquidityPool(
                level=float(pool_meta.get("level", metadata.get("entry_price", 0.0))),
                type=str(pool_meta.get("type", "N/A")),
                strength=int(pool_meta.get("strength", 0)),
                formed_index=int(pool_meta.get("formed_index", 0)),
                is_swept=bool(pool_meta.get("is_swept", False)),
                sweep_index=pool_meta.get("sweep_index"),
                timeframe=str(pool_meta.get("timeframe", "N/A")),
            )
            entry_price = float(metadata.get("entry_price"))
            stop_loss = float(metadata.get("stop_loss"))
            signal = TradeSignal(
                model=str(row.get("model") or metadata.get("model") or "UNKNOWN"),
                direction=str(row.get("direction") or metadata.get("direction") or "BUY"),
                entry_price=entry_price,
                stop_loss=stop_loss,
                tp1=float(metadata.get("tp1", entry_price)),
                tp2=float(metadata.get("tp2", entry_price)),
                tp3=float(metadata.get("tp3", entry_price)),
                tp4=float(metadata.get("tp4", entry_price)),
                risk_pct=float(metadata.get("risk_pct", 0.0)),
                lot_size=float(metadata.get("lot_size", 0.0)),
                confluence_score=int(metadata.get("confluence_score", 0)),
                confluence_breakdown=metadata.get("confluence_breakdown", {}),
                pool=pool,
                timestamp=int(row.get("entry_ts_ms") or metadata.get("timestamp") or 0),
                status="ACTIVE",
                rr_ratio=float(metadata.get("rr_ratio", 0.0)),
                signal_id=str(row.get("signal_id")),
            )
            return signal
        except Exception:
            return None

    async def restore_from_persisted_state(self) -> None:
        if self.pg is None:
            return
        runtime = await self.pg.get_runtime_state(self.strategy_id)
        if runtime:
            try:
                self.balance = float(runtime.get("balance", self.balance))
            except (TypeError, ValueError):
                pass
        open_rows = await self.pg.list_open_trades(strategy_id=self.strategy_id)
        restored: list[tuple[TradeSignal, int]] = []
        for row in open_rows:
            signal = self._signal_from_trade_row(row)
            if signal is None:
                continue
            opened_ts = int(row.get("entry_ts_ms") or signal.timestamp or 0)
            restored.append((signal, opened_ts))
        self.open_trades = restored
        self.log.info(
            "detector_persisted_state_restored",
            balance=round(self.balance, 4),
            open_trades=len(self.open_trades),
        )

    @staticmethod
    def _sweep_key(sweep: SweepEvent) -> tuple[int, str, float]:
        return (
            int(sweep.timestamp),
            sweep.pool.type.upper(),
            round(float(sweep.pool.level), 6),
        )

    @staticmethod
    def _pool_ref(pool: LiquidityPool) -> str:
        return f"{pool.type.upper()}:{round(float(pool.level), 5)}:{pool.timeframe}"

    @classmethod
    def _candidate_ref(cls, model_code: str, timestamp: int, pool: LiquidityPool) -> str:
        return f"{model_code}:{int(timestamp)}:{cls._pool_ref(pool)}"

    @staticmethod
    def _ltf_bars_after_sweep(ltf_timestamps: list[int], sweep_ts: int) -> int | None:
        if not ltf_timestamps:
            return None
        idx = bisect_left(ltf_timestamps, sweep_ts)
        if idx >= len(ltf_timestamps):
            return None
        return len(ltf_timestamps) - 1 - idx

    async def _emit_event(self, event_type: str, payload: dict) -> None:
        try:
            await self.emitter.emit(event_type, payload)
        except Exception as exc:  # pragma: no cover - non-fatal telemetry path
            self.log.warning(
                "emit_event_failed",
                event_type=event_type,
                error=str(exc),
            )

    async def _store_runtime_snapshot(self) -> None:
        payload = {
            "updated_ms": int(datetime.now(tz=timezone.utc).timestamp() * 1000),
            "balance": round(self.balance, 4),
            "initial_balance": round(self.initial_balance, 4),
            "open_trades": len(self.open_trades),
            "pending_sweeps": len(self.pending_sweeps),
            "execution_enabled": self.execution.enabled,
            "execution_contracts": len(self.execution.signal_to_contract),
            "m15_stride": self.m15_stride,
            "diagnostics": self.diagnostics,
        }
        try:
            await self.rc.set("agent:runtime_snapshot", json.dumps(payload))
        except Exception as exc:
            self.log.warning("runtime_snapshot_redis_write_failed", error=str(exc))
        if self.pg is not None:
            try:
                await self.pg.upsert_runtime_state(
                    strategy_id=self.strategy_id,
                    payload=payload,
                    updated_ms=int(payload["updated_ms"]),
                    mode="live_detection",
                    symbol=self.symbol,
                )
            except Exception as exc:
                self.log.warning("runtime_snapshot_pg_write_failed", error=str(exc))

    async def _persist_signal_event(
        self,
        *,
        signal_ref: str,
        event_type: str,
        event_time_ms: int,
        model_code: str,
        timeframe: str,
        reason: str | None,
        payload: dict,
        signal_id: str | None = None,
    ) -> None:
        if self.pg is None:
            return
        try:
            await self.pg.record_signal_event(
                signal_ref=signal_ref,
                signal_id=signal_id,
                event_type=event_type,
                event_time_ms=event_time_ms,
                model_code=model_code,
                timeframe=timeframe,
                reason=reason,
                payload=payload,
                strategy_code=self.strategy_id,
                symbol=self.symbol,
                source="live_detection",
                mode="live_detection",
            )
        except Exception as exc:
            self.log.warning("signal_event_pg_write_failed", error=str(exc))

    async def _persist_detector_event(
        self,
        *,
        detector_code: str,
        timeframe: str,
        observation_type: str,
        observation_key: str,
        observed_time_ms: int,
        payload: dict,
    ) -> None:
        if self.pg is None:
            return
        try:
            compacted_key = compact_observation_key(observation_type, observation_key)
            await self.pg.record_detector_observation(
                detector_code=detector_code,
                timeframe=timeframe,
                observation_type=observation_type,
                observation_key=compacted_key,
                observed_time_ms=observed_time_ms,
                payload=payload,
                strategy_code=self.strategy_id,
                symbol=self.symbol,
                source="live_detection",
                mode="live_detection",
            )
        except Exception as exc:
            self.log.warning("detector_event_pg_write_failed", error=str(exc))

    @staticmethod
    def _signal_payload(signal: TradeSignal, reason: str) -> dict:
        return {
            "signal_id": signal.signal_id,
            "model": signal.model,
            "reason": reason,
            "direction": signal.direction,
            "entry": round(signal.entry_price, 5),
            "stop_loss": round(signal.stop_loss, 5),
            "tp1": round(signal.tp1, 5),
            "tp2": round(signal.tp2, 5),
            "tp3": round(signal.tp3, 5),
            "tp4": round(signal.tp4, 5),
            "risk_pct": signal.risk_pct,
            "lot_size": signal.lot_size,
            "rr_ratio": round(signal.rr_ratio, 4),
            "confluence_score": signal.confluence_score,
            "pool": {
                "type": signal.pool.type,
                "level": round(signal.pool.level, 5),
                "strength": signal.pool.strength,
                "timeframe": signal.pool.timeframe,
            },
            "timestamp": signal.timestamp,
        }

    async def _activate_signal(
        self,
        signal: TradeSignal,
        timestamp: int,
        reason: str,
        event_name: str,
        diagnostics_key: str,
    ) -> bool:
        payload = self._signal_payload(signal, reason=reason)
        contract_id = None

        pause_flag = await self.rc.get("control:pause")
        if pause_flag == "1":
            await self._emit_event(
                "agent_execution_paused",
                {
                    "reason": "paused_by_operator",
                    "mode": "detect_only",
                    "signal_id": signal.signal_id,
                    "model": signal.model,
                    "direction": signal.direction,
                },
            )
            return False

        if self.execution.enabled:
            contract_id = await self.execution.place_signal(signal)
            if not contract_id:
                await self._emit_event(
                    "agent_execution_failed",
                    {
                        "reason": "order_placement_failed",
                        "mode": "execute_live",
                        "signal_id": signal.signal_id,
                        "model": signal.model,
                        "direction": signal.direction,
                    },
                )
                return False
            payload["contract_id"] = contract_id
            await self._emit_event(
                "agent_order_placed",
                {
                    "contract_id": contract_id,
                    "signal_id": signal.signal_id,
                    "model": signal.model,
                    "direction": signal.direction,
                },
            )

        signal.status = "ACTIVE"
        self.open_trades.append((signal, timestamp))
        self.diagnostics[diagnostics_key] += 1
        try:
            await self.rc.set("agent:latest_signal", json.dumps(payload))
        except Exception as exc:
            self.log.warning("latest_signal_redis_write_failed", error=str(exc))
        if self.pg is not None:
            try:
                trade_meta = {
                    "model": signal.model,
                    "direction": signal.direction,
                    "entry_price": signal.entry_price,
                    "stop_loss": signal.stop_loss,
                    "tp1": signal.tp1,
                    "tp2": signal.tp2,
                    "tp3": signal.tp3,
                    "tp4": signal.tp4,
                    "risk_pct": signal.risk_pct,
                    "lot_size": signal.lot_size,
                    "requested_lot_size": getattr(signal, "requested_lot_size", signal.lot_size),
                    "executed_lot_size": getattr(signal, "executed_lot_size", signal.lot_size),
                    "rr_ratio": signal.rr_ratio,
                    "confluence_score": signal.confluence_score,
                    "confluence_breakdown": signal.confluence_breakdown,
                    "pool": {
                        "type": signal.pool.type,
                        "level": signal.pool.level,
                        "strength": signal.pool.strength,
                        "formed_index": signal.pool.formed_index,
                        "is_swept": signal.pool.is_swept,
                        "sweep_index": signal.pool.sweep_index,
                        "timeframe": signal.pool.timeframe,
                    },
                    "timestamp": signal.timestamp,
                    "entry_reason": reason,
                }
                await self.pg.upsert_trade_open(
                    signal_id=signal.signal_id,
                    model=signal.model,
                    direction=signal.direction,
                    entry_ts_ms=timestamp,
                    entry_price=signal.entry_price,
                    contract_id=contract_id,
                    metadata=trade_meta,
                    mode="live_execution" if contract_id else "live_detection",
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    source="live_execution" if contract_id else "live_detection",
                )
            except Exception as exc:
                self.log.warning(
                    "trade_journal_open_write_failed",
                    signal_id=signal.signal_id,
                    error=str(exc),
                )
        await self._persist_signal_event(
            signal_ref=signal.signal_id,
            signal_id=signal.signal_id,
            event_type="confirmed",
            event_time_ms=timestamp,
            model_code=signal.model,
            timeframe=signal.pool.timeframe,
            reason=reason,
            payload=payload,
        )
        await self._emit_event(event_name, payload)
        return True

    async def _close_trade(
        self,
        signal: TradeSignal,
        candle: Candle,
        outcome: str,
        opened_ts: int,
        exit_price: float | None = None,
        contract_id: str | None = None,
    ) -> None:
        realised_exit = float(exit_price if exit_price is not None else candle.close)
        pnl = (
            realised_exit - signal.entry_price
            if signal.direction == "BUY"
            else signal.entry_price - realised_exit
        )
        pnl_cash = pnl * signal.lot_size
        self.balance += pnl_cash
        if outcome == "STOPPED":
            self.diagnostics["trades_closed_stopped"] += 1
        elif outcome == "TP4_HIT":
            self.diagnostics["trades_closed_tp4"] += 1

        resolved_contract_id = contract_id or self.execution.contract_for_signal(
            signal.signal_id
        )
        await self._emit_event(
            "agent_trade_closed",
            {
                "signal_id": signal.signal_id,
                "contract_id": resolved_contract_id,
                "model": signal.model,
                "direction": signal.direction,
                "entry_ts": opened_ts,
                "exit_ts": candle.timestamp,
                "entry_price": signal.entry_price,
                "exit_price": realised_exit,
                "outcome": outcome,
                "pnl_cash": round(pnl_cash, 6),
                "balance_after": round(self.balance, 4),
            },
        )
        if self.pg is not None:
            try:
                await self.pg.close_trade(
                    signal_id=signal.signal_id,
                    status=outcome,
                    exit_ts_ms=candle.timestamp,
                    exit_price=realised_exit,
                    pnl_cash=pnl_cash,
                    contract_id=resolved_contract_id,
                    metadata={
                        "outcome": outcome,
                        "balance_after": round(self.balance, 4),
                    },
                    mode="live_execution" if resolved_contract_id else "live_detection",
                )
            except Exception as exc:
                self.log.warning(
                    "trade_journal_close_write_failed",
                    signal_id=signal.signal_id,
                    error=str(exc),
                )
        await self._persist_signal_event(
            signal_ref=signal.signal_id,
            signal_id=signal.signal_id,
            event_type="closed",
            event_time_ms=candle.timestamp,
            model_code=signal.model,
            timeframe=signal.pool.timeframe,
            reason=outcome,
            payload={
                "entry_price": signal.entry_price,
                "exit_price": realised_exit,
                "pnl_cash": round(pnl_cash, 6),
                "outcome": outcome,
            },
        )

    async def _manage_open_trades(
        self,
        mtf_clock: Candle,
        ltf_candles: list[Candle] | None = None,
    ) -> None:
        survivors: list[tuple[TradeSignal, int]] = []
        for signal, opened_ts in self.open_trades:
            action = None

            stop_hit = self.trade_manager.has_stop_loss_hit(signal, mtf_clock)
            tp4_hit = self.trade_manager.has_tp4_hit(signal, mtf_clock)
            tp3_hit = self.trade_manager.has_tp3_hit(signal, mtf_clock)
            tp2_hit = self.trade_manager.has_tp2_hit(signal, mtf_clock)
            tp1_hit = self.trade_manager.has_tp1_hit(signal, mtf_clock)

            if stop_hit:
                signal.status = "STOPPED"
                contract_id = self.execution.contract_for_signal(signal.signal_id)
                if self.execution.enabled:
                    await self.execution.close_signal(signal, reason="STOPPED")
                await self._close_trade(
                    signal,
                    mtf_clock,
                    "STOPPED",
                    opened_ts,
                    exit_price=signal.stop_loss,
                    contract_id=contract_id,
                )
                continue

            if tp1_hit and signal.status == "ACTIVE":
                action = self.trade_manager.on_tp1_hit(signal)

            if tp2_hit and signal.status in {"ACTIVE", "TP1_HIT"}:
                action = self.trade_manager.on_tp2_hit(signal, ltf_candles or [])

            if tp3_hit and signal.status in {"ACTIVE", "TP1_HIT", "TP2_HIT"}:
                action = self.trade_manager.on_tp3_hit(signal)

            if tp4_hit:
                self.trade_manager.on_tp4_hit(signal)
                contract_id = self.execution.contract_for_signal(signal.signal_id)
                if self.execution.enabled:
                    await self.execution.close_signal(signal, reason="TP4_HIT")
                await self._close_trade(
                    signal,
                    mtf_clock,
                    "TP4_HIT",
                    opened_ts,
                    exit_price=signal.tp4,
                    contract_id=contract_id,
                )
                continue

            if action is not None:
                if action.new_sl is not None:
                    signal.stop_loss = float(action.new_sl)
                contract_id = self.execution.contract_for_signal(signal.signal_id)
                if self.execution.enabled and contract_id and self.execution.client is not None:
                    await OrderExecutor.execute_trade_action(action, contract_id, self.execution.client)

            if ltf_candles and signal.status in {"TP2_HIT", "TP3_HIT"}:
                trailing = self.trade_manager.trailing_tp_update(signal, ltf_candles)
                if trailing is not None:
                    contract_id = self.execution.contract_for_signal(signal.signal_id)
                    if self.execution.enabled and contract_id and self.execution.client is not None:
                        await OrderExecutor.execute_trade_action(trailing, contract_id, self.execution.client)

            survivors.append((signal, opened_ts))

        self.open_trades = survivors

    async def _register_sweeps(self, sweeps: list[SweepEvent]) -> None:
        self.diagnostics["sweeps_detected"] += len(sweeps)
        for sweep in sweeps:
            key = self._sweep_key(sweep)
            if key in self.seen_sweeps:
                continue
            self.seen_sweeps.add(key)
            self.pending_sweeps.append(sweep)
            self.diagnostics["sweeps_pending_added"] += 1
            await self._emit_event(
                "agent_sweep_detected",
                {
                    "timestamp": sweep.timestamp,
                    "pool_type": sweep.pool.type,
                    "pool_level": round(sweep.pool.level, 5),
                    "wick_size_pips": round(sweep.wick_size_pips, 4),
                    "strength": sweep.strength,
                    "body_close": round(sweep.body_close, 5),
                },
            )
            await self._persist_detector_event(
                detector_code="sweep",
                timeframe=sweep.pool.timeframe,
                observation_type="sweep_detected",
                observation_key=f"{sweep.timestamp}:{sweep.pool.type}:{round(float(sweep.pool.level), 5)}",
                observed_time_ms=sweep.timestamp,
                payload={
                    "pool_type": sweep.pool.type,
                    "pool_level": sweep.pool.level,
                    "wick_size_pips": sweep.wick_size_pips,
                    "strength": sweep.strength,
                    "body_close": sweep.body_close,
                },
            )

        self.diagnostics["sweeps_pending_max_active"] = max(
            self.diagnostics["sweeps_pending_max_active"],
            len(self.pending_sweeps),
        )

    async def _evaluate_pending_sweeps(
        self,
        timestamp: int,
        ltf: list[Candle],
        mtf: list[Candle],
        htf: list[Candle],
    ) -> None:
        if not self.pending_sweeps:
            return

        ltf_timestamps = [c.timestamp for c in ltf]
        remaining: list[SweepEvent] = []

        for idx, sweep in enumerate(self.pending_sweeps):
            if self.open_trades:
                remaining.extend(self.pending_sweeps[idx:])
                break

            if timestamp <= sweep.timestamp:
                remaining.append(sweep)
                continue

            bars_after = self._ltf_bars_after_sweep(ltf_timestamps, sweep.timestamp)
            if bars_after is None:
                self.diagnostics["sweeps_pending_expired"] += 1
                self.diagnostics["model_b_reject_other"] += 1
                continue

            if bars_after < CHOCH_WINDOW_MIN:
                remaining.append(sweep)
                continue

            self.diagnostics["model_b_candidates"] += 1
            self.diagnostics["model_b_evaluations"] += 1
            signal_ref = f"B:{int(sweep.timestamp)}:{self._pool_ref(sweep.pool)}"
            await self._persist_signal_event(
                signal_ref=signal_ref,
                event_type="candidate",
                event_time_ms=timestamp,
                model_code="B",
                timeframe=sweep.pool.timeframe,
                reason="post_sweep_choch",
                payload={
                    "bars_after_sweep": bars_after,
                    "pool_type": sweep.pool.type,
                    "pool_level": sweep.pool.level,
                },
            )

            signal, reject_reason = ModelBEngine.evaluate_with_reason(
                sweep_event=sweep,
                ltf_candles=ltf,
                mtf_candles=mtf,
                htf_candles=htf,
                account_balance=self.balance,
            )
            if signal:
                activated = await self._activate_signal(
                    signal=signal,
                    timestamp=timestamp,
                    reason="post_sweep_choch",
                    event_name="agent_model_b_signal",
                    diagnostics_key="model_b_signals",
                )
                if activated:
                    remaining.extend(self.pending_sweeps[idx + 1 :])
                    break
                self.diagnostics["model_b_reject_other"] += 1
                continue

            if reject_reason == "no_choch" and bars_after < CHOCH_WINDOW_MAX:
                remaining.append(sweep)
                continue

            if reject_reason == "no_choch":
                self.diagnostics["model_b_reject_no_choch"] += 1
            elif reject_reason == "no_fvg_or_ob":
                self.diagnostics["model_b_reject_no_fvg_or_ob"] += 1
            else:
                self.diagnostics["model_b_reject_other"] += 1
            await self._persist_signal_event(
                signal_ref=signal_ref,
                event_type="rejected",
                event_time_ms=timestamp,
                model_code="B",
                timeframe=sweep.pool.timeframe,
                reason=reject_reason,
                payload={
                    "bars_after_sweep": bars_after,
                    "pool_type": sweep.pool.type,
                    "pool_level": sweep.pool.level,
                },
            )

        self.pending_sweeps = remaining

    async def on_m15_close(self, candles_by_tf: dict[str, list[Candle]]) -> None:
        mtf_all = candles_by_tf.get("M15", [])
        if len(mtf_all) < 50:
            return

        self.diagnostics["m15_closes_seen"] += 1
        self.m15_iterations += 1
        mtf_clock = mtf_all[-1]
        timestamp = mtf_clock.timestamp
        timestamp_index = DataAligner.build_timestamp_index(candles_by_tf)
        aligned = DataAligner.align_all_timeframes(
            timestamp_ms=timestamp,
            candles_by_tf=candles_by_tf,
            lookbacks=BACKTEST_LOOKBACKS,
            timestamp_index=timestamp_index,
        )
        ltf_for_trades = aligned.get("M1", [])

        # Trade lifecycle checks happen every M15 close (intrabar-aware by wick).
        await self._manage_open_trades(mtf_clock, ltf_for_trades)

        if self.m15_iterations % self.m15_stride != 0:
            await self._store_runtime_snapshot()
            return

        htf = aligned.get("H1", [])
        mtf = aligned.get("M15", [])
        ltf = ltf_for_trades
        if len(htf) < 10 or len(mtf) < 10 or len(ltf) < 10:
            return
        self.diagnostics["iterations_with_windows"] += 1

        swings = (
            StructureAnalyzer.detect_swing_highs(htf, lookback=3)
            + StructureAnalyzer.detect_swing_lows(htf, lookback=3)
        )
        swings = sorted(swings, key=lambda s: s.index)
        bias = StructureAnalyzer.classify_structure(swings)

        mtf_swings = (
            StructureAnalyzer.detect_swing_highs(mtf, lookback=3)
            + StructureAnalyzer.detect_swing_lows(mtf, lookback=3)
        )
        mtf_swings = sorted(mtf_swings, key=lambda s: s.index)
        m15_bias = StructureAnalyzer.classify_structure(mtf_swings)
        try:
            await self.rc.set_htf_bias("1h", bias.value)
            await self.rc.set_htf_bias("15m", m15_bias.value)
            await self.rc.set("agent:bias_h1", bias.value)
        except Exception as exc:
            self.log.warning("bias_redis_write_failed", error=str(exc))
        await self._persist_detector_event(
            detector_code="structure",
            timeframe="H1",
            observation_type="bias_snapshot",
            observation_key=f"h1_bias:{timestamp}",
            observed_time_ms=timestamp,
            payload={
                "bias": bias.value,
                "swing_count": len(swings),
            },
        )
        await self._persist_detector_event(
            detector_code="structure",
            timeframe="M15",
            observation_type="bias_snapshot",
            observation_key=f"m15_bias:{timestamp}",
            observed_time_ms=timestamp,
            payload={
                "bias": m15_bias.value,
                "swing_count": len(mtf_swings),
            },
        )

        if bias == TrendBias.RANGING:
            self.log.info("bias_gate_blocked", timeframe="H1", bias=bias.value)
            await self._store_runtime_snapshot()
            return
        if m15_bias == TrendBias.RANGING:
            self.log.info("bias_gate_blocked", timeframe="M15", bias=m15_bias.value)
            await self._store_runtime_snapshot()
            return
        if m15_bias != bias:
            self.log.info(
                "bias_gate_mismatch",
                h1_bias=bias.value,
                m15_bias=m15_bias.value,
            )
            await self._store_runtime_snapshot()
            return

        mapper = LiquidityMapper()
        bsl = mapper.map_bsl_pools(mtf)
        ssl = mapper.map_ssl_pools(mtf)
        pools = (bsl + ssl)[:BACKTEST_MAX_POOLS]
        if pools:
            self.diagnostics["iterations_with_pools"] += 1
        await self._persist_detector_event(
            detector_code="liquidity",
            timeframe="M15",
            observation_type="pool_snapshot",
            observation_key=f"m15_pools:{timestamp}",
            observed_time_ms=timestamp,
            payload={
                "pool_count": len(pools),
                "pools": [
                    {
                        "type": pool.type,
                        "level": pool.level,
                        "strength": pool.strength,
                        "timeframe": pool.timeframe,
                    }
                    for pool in pools[:10]
                ],
            },
        )

        fvgs = FVGDetector.detect_fvgs(mtf)
        obs = OrderBlockDetector.detect_obs(mtf)
        erl = DOLAnalyzer.identify_erl(htf, bias)
        irls = DOLAnalyzer.identify_irl(mtf, bias, erl)
        await self._persist_detector_event(
            detector_code="imbalance",
            timeframe="M15",
            observation_type="fvg_snapshot",
            observation_key=f"m15_fvg:{timestamp}",
            observed_time_ms=timestamp,
            payload={"count": len(fvgs)},
        )
        await self._persist_detector_event(
            detector_code="order_block",
            timeframe="M15",
            observation_type="ob_snapshot",
            observation_key=f"m15_ob:{timestamp}",
            observed_time_ms=timestamp,
            payload={"count": len(obs)},
        )
        await self._persist_detector_event(
            detector_code="draw_on_liquidity",
            timeframe="M15",
            observation_type="dol_snapshot",
            observation_key=f"m15_dol:{timestamp}",
            observed_time_ms=timestamp,
            payload={
                "erl": getattr(erl, "level", None),
                "irl_count": len(irls),
            },
        )

        sweeps = SweepDetector.detect_sweep_on_bar_close(mtf, pools)
        await self._register_sweeps(sweeps)

        if not self.open_trades:
            for pool in pools:
                self.diagnostics["model_a_candidates"] += 1
                signal_ref = self._candidate_ref("A", timestamp, pool)
                await self._persist_signal_event(
                    signal_ref=signal_ref,
                    event_type="candidate",
                    event_time_ms=timestamp,
                    model_code="A",
                    timeframe=pool.timeframe,
                    reason="pre_sweep_confluence",
                    payload={
                        "pool_type": pool.type,
                        "pool_level": pool.level,
                        "pool_strength": pool.strength,
                    },
                )
                confluence = ConfluenceScorer.score_pool(
                    pool=pool,
                    htf_candles=htf,
                    mtf_candles=mtf,
                    ltf_candles=ltf,
                    fvgs=fvgs,
                    obs=obs,
                    irl_list=irls,
                    erl=erl,
                )
                if confluence.score < CONFLUENCE_MIN:
                    await self._persist_signal_event(
                        signal_ref=signal_ref,
                        event_type="rejected",
                        event_time_ms=timestamp,
                        model_code="A",
                        timeframe=pool.timeframe,
                        reason="confluence_below_min",
                        payload={
                            "score": confluence.score,
                            "breakdown": confluence.breakdown,
                        },
                    )
                    continue
                self.diagnostics["model_a_confluence_pass"] += 1
                await self._persist_detector_event(
                    detector_code="confluence",
                    timeframe="M15",
                    observation_type="pool_score",
                    observation_key=f"confluence:{signal_ref}",
                    observed_time_ms=timestamp,
                    payload={
                        "score": confluence.score,
                        "breakdown": confluence.breakdown,
                        "pool_level": pool.level,
                        "pool_type": pool.type,
                    },
                )
                signal = ModelAEngine.evaluate(
                    pool=pool,
                    confluence_result=confluence,
                    htf_candles=htf,
                    mtf_candles=mtf,
                    account_balance=self.balance,
                )
                if signal:
                    activated = await self._activate_signal(
                        signal=signal,
                        timestamp=timestamp,
                        reason="pre_sweep_confluence",
                        event_name="agent_model_a_signal",
                        diagnostics_key="model_a_signals",
                    )
                    if activated:
                        break
                await self._persist_signal_event(
                    signal_ref=signal_ref,
                    event_type="rejected",
                    event_time_ms=timestamp,
                    model_code="A",
                    timeframe=pool.timeframe,
                    reason="signal_validation_failed",
                    payload={
                        "score": confluence.score,
                        "breakdown": confluence.breakdown,
                    },
                )

        if not self.open_trades:
            await self._evaluate_pending_sweeps(
                timestamp=timestamp,
                ltf=ltf,
                mtf=mtf,
                htf=htf,
            )

        await self._store_runtime_snapshot()


async def main() -> None:
    configure_logging()
    log = structlog.get_logger()
    log.info("strategy_live_starting")

    config = load_runtime_config()
    symbol = validate_runtime_symbol(os.getenv("SYMBOL", "R_75"))
    requested_mode = os.getenv("LIVE_EXECUTION_MODE", "detect_only")
    auto_execute_on_demo = _as_bool(os.getenv("AUTO_EXECUTE_ON_DEMO"), default=False)
    persistence_mode = _normalize_persistence_mode(os.getenv("PERSISTENCE_MODE", "shadow"))
    history_days = _as_int(os.getenv("CANDLE_HISTORY_DAYS"), default=365, minimum=1)
    ensure_history_on_startup = _as_bool(
        os.getenv("CANDLE_ENSURE_HISTORY_ON_STARTUP"),
        default=True,
    )
    history_required_on_startup = _as_bool(
        os.getenv("CANDLE_HISTORY_REQUIRED"),
        default=True,
    )
    m1_runtime_window_days = _as_int(
        os.getenv("M1_RUNTIME_WINDOW_DAYS"),
        default=30,
        minimum=1,
    )
    gap_policy = (os.getenv("CANDLE_GAP_POLICY", "block").strip().lower() or "block")
    backfill_on_startup = _as_bool(os.getenv("CANDLE_BACKFILL_ON_STARTUP"), default=True)
    backfill_batch = _as_int(
        os.getenv("CANDLE_BACKFILL_BATCH"),
        default=5000,
        minimum=100,
    )
    startup_candle_source = _normalize_startup_candle_source(
        os.getenv("CANDLE_STARTUP_SOURCE", "pg_first")
    )
    requested_strategy_timeframes = parse_timeframes(
        os.getenv("CANDLE_REQUIRED_TIMEFRAMES"),
        default=DEFAULT_REQUIRED_TIMEFRAMES,
    )
    required_history_timeframes = _required_timeframes_from_env(
        os.getenv("CANDLE_REQUIRED_TIMEFRAMES")
    )
    storage_timeframes = _storage_timeframes_from_env(
        os.getenv("CANDLE_STORAGE_TIMEFRAMES")
    )
    strategy_labels = {TF_TO_LABEL[tf] for tf in required_history_timeframes}
    storage_labels = {TF_TO_LABEL[tf] for tf in storage_timeframes}
    extra_storage_timeframes = tuple(
        tf for tf in storage_timeframes if tf not in required_history_timeframes
    )
    if set(requested_strategy_timeframes) != set(required_history_timeframes):
        log.warning(
            "required_timeframes_adjusted_for_strategy",
            requested=requested_strategy_timeframes,
            effective=required_history_timeframes,
            mandatory=STRATEGY_MANDATORY_TFS,
        )
    seed_csv_requested = _as_bool(os.getenv("CANDLE_BACKFILL_SEED_CSV"), default=False)
    if seed_csv_requested:
        log.warning(
            "startup_csv_seed_ignored",
            reason="production_mimic_deriv_only",
            note="Live startup backfill always uses Deriv websocket/API candles.",
        )
    deriv_app_id = os.getenv("DERIV_APP_ID", "1089")
    deriv_api_token = os.getenv("DERIV_API_TOKEN", "")
    allow_live_execution = _as_bool(os.getenv("ALLOW_LIVE_EXECUTION"), default=False)

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    rc = RedisClient(url=redis_url)
    await rc.connect()
    log.info("redis_connected", url=redis_url)

    execution_mode_override = await rc.get("control:execution_mode")
    if execution_mode_override:
        requested_mode = str(execution_mode_override)

    effective_mode, execution_enabled, mode_reason = resolve_execution_policy(
        account_type=str(config.get("account", {}).get("type", "")),
        requested_mode=requested_mode,
        auto_execute_on_demo=auto_execute_on_demo,
        allow_live_execution=allow_live_execution,
    )

    if not execution_mode_override:
        await rc.set("control:execution_mode", effective_mode)
    await rc.set("control:execution_effective", effective_mode)
    await rc.set("control:execution_enabled", "1" if execution_enabled else "0")

    if await rc.check_kill_switch():
        raise SystemExit("[BLOCKED] Kill switch is active.")

    postgres_url = os.getenv("POSTGRES_URL", "").strip()
    pg_store: PostgresStore | None = None
    deployment_key = (
        os.getenv("RAILWAY_DEPLOYMENT_ID")
        or os.getenv("HOSTNAME")
        or f"{LIVE_STRATEGY_ID}:{symbol}:local"
    )
    if persistence_mode != "off":
        if not postgres_url:
            raise RuntimeError(
                "POSTGRES_URL is required when PERSISTENCE_MODE is shadow/active"
            )
        pg_store = PostgresStore(dsn=postgres_url)
        await pg_store.connect()
        await pg_store.ensure_schema()
        await pg_store.bootstrap_metadata(
            symbol=symbol,
            strategy_code=LIVE_STRATEGY_ID,
            account_type=str(config.get("account", {}).get("type", "")),
            deployment_key=deployment_key,
        )
        log.info("postgres_ready", persistence_mode=persistence_mode)

    event_emitter = EventEmitter(
        redis_client=rc,
        log_path=os.getenv("DISK_EVENT_LOG_PATH", "logs/agent_events.log"),
        pg_store=pg_store,
        persistence_mode=persistence_mode,
    )
    execution_gateway = LiveExecutionGateway(
        enabled=execution_enabled,
        reason=mode_reason,
    )
    await execution_gateway.start()

    live_balance = float(os.getenv("LIVE_INITIAL_BALANCE", "10000"))
    m15_stride = int(os.getenv("LIVE_M15_STRIDE", "1"))
    detector = LiveStrategyDetector(
        redis_client=rc,
        event_emitter=event_emitter,
        execution_gateway=execution_gateway,
        initial_balance=live_balance,
        symbol=symbol,
        m15_stride=m15_stride,
        pg_store=pg_store,
        strategy_id=LIVE_STRATEGY_ID,
    )

    row_limits = _row_limits(history_days=history_days, m1_runtime_window_days=m1_runtime_window_days)
    max_rows = {"H1": row_limits["1h"], "M15": row_limits["15m"], "M1": row_limits["1m"]}
    critical_lookbacks = _critical_lookback_bars_by_label()
    gap_tail_buffer_bars = _as_int(
        os.getenv("CANDLE_GAP_CRITICAL_BUFFER_BARS"),
        default=24,
        minimum=1,
    )
    gap_heal_retries = _as_int(os.getenv("CANDLE_GAP_HEAL_RETRIES"), default=4, minimum=1)
    gap_heal_backoff_sec = _as_int(
        os.getenv("CANDLE_GAP_HEAL_BACKOFF_SEC"),
        default=2,
        minimum=1,
    )
    gap_heal_cooldown_sec = _as_int(
        os.getenv("CANDLE_GAP_HEAL_COOLDOWN_SEC"),
        default=60,
        minimum=1,
    )
    gap_heal_historical_on_reconnect = _as_bool(
        os.getenv("CANDLE_GAP_HEAL_HISTORICAL_ON_RECONNECT"),
        default=True,
    )
    gap_heal_historical_window_hours = _as_int(
        os.getenv("CANDLE_GAP_HEAL_HISTORICAL_WINDOW_HOURS"),
        default=48,
        minimum=1,
    )
    historical_replay_persist_detectors = _as_bool(
        os.getenv("HISTORICAL_REPLAY_PERSIST_DETECTORS"),
        default=False,
    )
    gap_blocked = False
    gap_healing_lock = asyncio.Lock()
    last_gap_heal_attempt_monotonic = 0.0
    required_bootstrap_labels = set(strategy_labels)
    websocket_bootstrapped_labels: set[str] = set()
    websocket_bootstrap_ready = startup_candle_source != "websocket_first"

    async def _on_deriv_authorized(account_info: dict) -> None:
        if pg_store is None or persistence_mode == "off":
            return
        login_id = str(account_info.get("loginid") or "").strip()
        if not login_id:
            return
        await pg_store.bootstrap_metadata(
            symbol=symbol,
            strategy_code=LIVE_STRATEGY_ID,
            account_login_id=login_id,
            account_type=str(config.get("account", {}).get("type", "")),
            currency=str(account_info.get("currency") or "").strip() or None,
            deployment_key=deployment_key,
        )
        log.info(
            "postgres_broker_account_bound",
            loginid=login_id,
            currency=account_info.get("currency"),
            deployment_key=deployment_key,
        )

    async def _persist_history_gap_audits(
        *,
        timeframe: str,
        tolerated_segments: list[dict],
        blocking_segments: list,
        reference_now_ms: int,
    ) -> None:
        if pg_store is None or persistence_mode == "off":
            return
        rows: list[dict] = []
        for detail in tolerated_segments:
            rows.append(
                {
                    "gap_kind": str(detail["kind"]),
                    "gap_status": "tolerated_broker_gap",
                    "start_ms": int(detail["start_epoch_s"]) * 1000,
                    "end_ms": int(detail["end_epoch_s"]) * 1000,
                    "gap_seconds": int(detail["gap_seconds"]),
                    "supported_by": detail.get("supported_by"),
                    "details": {
                        "scope": "startup_history",
                        "reference_now_ms": int(reference_now_ms),
                        "tolerance_reason": detail.get("tolerance_reason"),
                    },
                }
            )
        for segment in blocking_segments:
            rows.append(
                {
                    "gap_kind": str(segment.kind),
                    "gap_status": "unresolved_data_gap",
                    "start_ms": int(segment.start_epoch_s) * 1000,
                    "end_ms": int(segment.end_epoch_s) * 1000,
                    "gap_seconds": int(segment.gap_seconds),
                    "supported_by": None,
                    "details": {
                        "scope": "startup_history",
                        "reference_now_ms": int(reference_now_ms),
                    },
                }
            )
        await pg_store.replace_gap_audits(
            symbol=symbol,
            timeframe=timeframe,
            mode="startup_history",
            detected_by="startup_history_check",
            rows=rows,
        )

    async def _persist_runtime_gap_audits(
        *,
        critical_gaps: list[GapInfo],
        historical_gaps: list[GapInfo],
        reason: str,
    ) -> None:
        if pg_store is None or persistence_mode != "active":
            return
        grouped: dict[str, list[dict]] = {tf: [] for tf in STRATEGY_MANDATORY_TFS}
        for bucket, gaps in (("critical", critical_gaps), ("historical", historical_gaps)):
            for gap in gaps:
                grouped.setdefault(gap.timeframe, []).append(
                    {
                        "gap_kind": "runtime_gap",
                        "gap_status": "unresolved_data_gap",
                        "start_ms": int(gap.prev_epoch_s) * 1000,
                        "end_ms": int(gap.next_epoch_s) * 1000,
                        "gap_seconds": int(gap.gap_seconds),
                        "supported_by": None,
                        "details": {
                            "scope": "runtime",
                            "bucket": bucket,
                            "reason": reason,
                        },
                    }
                )
        for tf in STRATEGY_MANDATORY_TFS:
            await pg_store.replace_gap_audits(
                symbol=symbol,
                timeframe=tf,
                mode="live_detection",
                detected_by="runtime_gap_check",
                rows=grouped.get(tf, []),
            )

    async def _check_history_coverage(reference_now_ms: int | None = None) -> list[dict]:
        if pg_store is None:
            return []
        now_ms = int(reference_now_ms or int(datetime.now(tz=timezone.utc).timestamp() * 1000))
        support_timeframes = expand_timeframes_with_neighbors(required_history_timeframes)
        frames = await load_history_dataframes(
            pg_store,
            symbol=symbol,
            history_days=history_days,
            now_ms=now_ms,
            timeframes=support_timeframes,
        )
        failures: list[dict] = []
        for tf in required_history_timeframes:
            start_ms, end_ms, expected_rows = _history_window_bounds_ms(
                now_ms=now_ms,
                timeframe=tf,
                history_days=history_days,
            )
            frame = frames.get(tf)
            segments = history_missing_segments(
                frame,
                tf,
                start_epoch_s=start_ms // 1000,
                end_epoch_s=end_ms // 1000,
            )
            tolerated_segments, blocking_segments = classify_tolerated_segments(
                segments,
                frames_by_timeframe=frames,
            )
            await _persist_history_gap_audits(
                timeframe=tf,
                tolerated_segments=tolerated_segments,
                blocking_segments=blocking_segments,
                reference_now_ms=now_ms,
            )
            coverage = summarize_frame_coverage(frame, tf)
            row_count = int(coverage["row_count"] or 0)
            min_ms = coverage["min_ms"]
            max_ms = coverage["max_ms"]
            gap_count = int(coverage["gap_count"] or 0)
            complete = len(blocking_segments) == 0
            if complete:
                for detail in tolerated_segments:
                    log.info("startup_history_gap_tolerated", **detail)
                log.info(
                    "startup_history_coverage_ok",
                    timeframe=tf,
                    row_count=row_count,
                    expected_rows=expected_rows,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    tolerated_segments=len(tolerated_segments),
                )
                continue
            failure = {
                "timeframe": tf,
                "row_count": row_count,
                "expected_rows": expected_rows,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "min_ms": min_ms,
                "max_ms": max_ms,
                "gap_count": gap_count,
                "first_gap_prev_ms": coverage["first_gap_prev_ms"],
                "first_gap_next_ms": coverage["first_gap_next_ms"],
                "blocking_segments": [
                    {
                        "kind": segment.kind,
                        "start_epoch_s": int(segment.start_epoch_s),
                        "end_epoch_s": int(segment.end_epoch_s),
                        "gap_seconds": int(segment.gap_seconds),
                    }
                    for segment in blocking_segments
                ],
                "tolerated_segments": tolerated_segments,
            }
            failures.append(failure)
            log.warning("startup_history_coverage_missing", **failure)
        return failures

    async def _ensure_required_history_ready() -> bool:
        if pg_store is None or persistence_mode == "off":
            return False
        reference_now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
        missing = await _check_history_coverage(reference_now_ms)
        if not missing:
            log.info("startup_history_gate_passed", history_days=history_days, reference_now_ms=reference_now_ms)
            return False

        if not ensure_history_on_startup:
            log.warning(
                "startup_history_gate_bypass",
                history_days=history_days,
                missing_timeframes=[m["timeframe"] for m in missing],
            )
            if history_required_on_startup:
                raise RuntimeError(
                    "Startup history coverage is incomplete and "
                    "CANDLE_HISTORY_REQUIRED=true while "
                    "CANDLE_ENSURE_HISTORY_ON_STARTUP=false."
                )
            return False

        summary = await run_backfill_once(
            pg_store,
            symbol=symbol,
            timeframes=required_history_timeframes,
            history_days=history_days,
            batch_size=backfill_batch,
            deriv_app_id=deriv_app_id,
            deriv_api_token=deriv_api_token,
            seed_csv=False,
        )
        log.info("startup_history_backfill_complete", **summary)

        missing_after = await _check_history_coverage(reference_now_ms)
        if missing_after:
            log.warning(
                "startup_history_gate_failed",
                history_days=history_days,
                reference_now_ms=reference_now_ms,
                missing_timeframes=[m["timeframe"] for m in missing_after],
            )
            if history_required_on_startup:
                raise RuntimeError(
                    "Required candle history coverage is incomplete after startup backfill."
                )
            return True

        log.info(
            "startup_history_gate_passed_after_backfill",
            history_days=history_days,
            reference_now_ms=reference_now_ms,
        )
        return True

    async def _ensure_historical_replay_ready() -> dict | None:
        if pg_store is None or persistence_mode == "off":
            return None
        replay = await run_historical_replay_once(
            pg_store,
            symbol=symbol,
            strategy_code=LIVE_STRATEGY_ID,
            required_timeframes=required_history_timeframes,
            initial_balance=live_balance,
            mode="historical_replay",
            persist_detector_records=historical_replay_persist_detectors,
        )
        log.info("startup_historical_replay_status", **replay)
        return replay

    async def _backfill_extra_storage_timeframes(reason: str) -> None:
        if (
            pg_store is None
            or persistence_mode == "off"
            or not extra_storage_timeframes
        ):
            return
        try:
            summary = await run_backfill_once(
                pg_store,
                symbol=symbol,
                timeframes=extra_storage_timeframes,
                history_days=history_days,
                batch_size=backfill_batch,
                deriv_app_id=deriv_app_id,
                deriv_api_token=deriv_api_token,
                seed_csv=False,
            )
            log.info(
                "storage_history_backfill_complete",
                reason=reason,
                timeframes=extra_storage_timeframes,
                **summary,
            )
        except Exception as exc:
            log.warning(
                "storage_history_backfill_failed",
                reason=reason,
                timeframes=extra_storage_timeframes,
                error=str(exc),
            )

    async def _persist_live_candle(label: str, candle: dict) -> None:
        if pg_store is None or persistence_mode == "off":
            return
        if label not in storage_labels:
            return
        try:
            row = candle_row_from_stream(
                symbol=symbol,
                label=label,
                candle=candle,
                source="live_stream",
            )
            await pg_store.upsert_candles([row])
        except Exception as exc:
            log.warning(
                "live_candle_pg_write_failed",
                timeframe=label,
                epoch=candle.get("epoch"),
                error=str(exc),
            )

    async def _hydrate_candle_windows_from_pg(reason: str) -> list:
        if pg_store is None or persistence_mode != "active":
            return []
        frames = await load_runtime_dataframes(
            pg_store,
            symbol=symbol,
            history_days=history_days,
            m1_runtime_window_days=m1_runtime_window_days,
            timeframes=required_history_timeframes,
        )
        for label, df in frames.items():
            candle_handler.seed_dataframe(label, df)
        gaps = find_runtime_gaps(frames)
        h1_df = frames.get("1h")
        m15_df = frames.get("15m")
        m1_df = frames.get("1m")
        log.info(
            "candle_windows_hydrated_from_pg",
            reason=reason,
            rows_h1=len(h1_df) if h1_df is not None else 0,
            rows_m15=len(m15_df) if m15_df is not None else 0,
            rows_m1=len(m1_df) if m1_df is not None else 0,
            gaps=len(gaps),
        )
        return gaps

    async def _reconcile_open_trades_with_broker() -> None:
        if pg_store is None or persistence_mode != "active":
            return
        rows = await pg_store.list_open_trades()
        if not rows:
            return
        signal_map = {signal.signal_id: (signal, opened_ts) for signal, opened_ts in detector.open_trades}
        if execution_gateway.enabled and execution_gateway.client is not None:
            try:
                open_contracts = await execution_gateway.client.get_open_contracts()
                broker_ids = {
                    str(c.get("contract_id"))
                    for c in open_contracts
                    if c.get("contract_id") is not None
                }
            except Exception as exc:
                log.warning("broker_reconciliation_skipped", error=str(exc))
                return

            survivors: list[tuple[TradeSignal, int]] = []
            now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
            for row in rows:
                signal_id = str(row.get("signal_id"))
                pair = signal_map.get(signal_id)
                if pair is None:
                    continue
                contract_id = row.get("contract_id")
                if contract_id:
                    if str(contract_id) in broker_ids:
                        execution_gateway.signal_to_contract[signal_id] = str(contract_id)
                        survivors.append(pair)
                    else:
                        await pg_store.close_trade(
                            signal_id=signal_id,
                            status="RECONCILED_CLOSED",
                            exit_ts_ms=now_ms,
                            exit_price=float(row.get("entry_price") or 0.0),
                            pnl_cash=0.0,
                            contract_id=str(contract_id),
                            metadata={"reason": "contract_missing_on_broker_reconcile"},
                        )
                else:
                    survivors.append(pair)
            detector.open_trades = survivors
            log.info(
                "broker_reconciliation_complete",
                active_trades=len(detector.open_trades),
                mapped_contracts=len(execution_gateway.signal_to_contract),
            )

    async def _reconstruct_critical_gaps_from_lower_tf(gaps: list[GapInfo]) -> int:
        if pg_store is None or not gaps:
            return 0

        fallback_specs = {
            "M15": {
                "lower_tf": "M1",
                "target_step_s": 900,
                "lower_step_s": 60,
                "required_parts": 15,
            },
            "H1": {
                "lower_tf": "M15",
                "target_step_s": 3600,
                "lower_step_s": 900,
                "required_parts": 4,
            },
        }

        repaired = 0
        for gap in gaps:
            spec = fallback_specs.get(gap.timeframe)
            if spec is None:
                continue
            target_step_s = int(spec["target_step_s"])
            lower_step_s = int(spec["lower_step_s"])
            required_parts = int(spec["required_parts"])
            lower_tf = str(spec["lower_tf"])
            for missing_epoch_s in range(
                int(gap.prev_epoch_s) + target_step_s,
                int(gap.next_epoch_s),
                target_step_s,
            ):
                open_time_ms = int(missing_epoch_s * 1000)
                existing = await pg_store.fetch_candles(
                    symbol=symbol,
                    timeframe=gap.timeframe,
                    start_ms=open_time_ms,
                    end_ms=open_time_ms,
                )
                if existing:
                    continue

                end_ms = open_time_ms + (required_parts - 1) * lower_step_s * 1000
                lower_rows = await pg_store.fetch_candles(
                    symbol=symbol,
                    timeframe=lower_tf,
                    start_ms=open_time_ms,
                    end_ms=end_ms,
                )
                if len(lower_rows) != required_parts:
                    continue

                expected = [open_time_ms + i * lower_step_s * 1000 for i in range(required_parts)]
                actual = [int(row["open_time_ms"]) for row in lower_rows]
                if actual != expected:
                    continue

                row = {
                    "symbol": symbol,
                    "timeframe": gap.timeframe,
                    "open_time_ms": open_time_ms,
                    "open": float(lower_rows[0]["open"]),
                    "high": max(float(item["high"]) for item in lower_rows),
                    "low": min(float(item["low"]) for item in lower_rows),
                    "close": float(lower_rows[-1]["close"]),
                    "volume": float(sum(float(item.get("volume", 1.0)) for item in lower_rows)),
                    "source": f"reconstructed_from_{lower_tf.lower()}",
                }
                await pg_store.upsert_candles([row])
                repaired += 1
                log.info(
                    "runtime_gap_reconstructed",
                    timeframe=gap.timeframe,
                    lower_timeframe=lower_tf,
                    open_time_ms=open_time_ms,
                )
        return repaired

    async def _ensure_runtime_gaps_healed(
        reason: str,
        *,
        heal_historical: bool = False,
        force_heal: bool = False,
    ) -> bool:
        nonlocal gap_blocked, last_gap_heal_attempt_monotonic
        if pg_store is None or persistence_mode != "active":
            return True
        frames = {
            "1h": candle_handler.get_dataframe("1h"),
            "15m": candle_handler.get_dataframe("15m"),
            "1m": candle_handler.get_dataframe("1m"),
        }
        all_gaps = find_runtime_gaps(frames)
        critical_gaps, historical_gaps = _partition_runtime_gaps(
            gaps=all_gaps,
            frames=frames,
            lookback_bars_by_label=critical_lookbacks,
            tail_buffer_bars=gap_tail_buffer_bars,
        )
        await _persist_runtime_gap_audits(
            critical_gaps=critical_gaps,
            historical_gaps=historical_gaps,
            reason=reason,
        )

        historical_heal_enabled = bool(heal_historical)
        historical_heal_gaps: list[GapInfo] = []
        if historical_heal_enabled and historical_gaps:
            historical_heal_gaps = _filter_historical_gaps_for_heal(
                gaps=historical_gaps,
                frames=frames,
                window_hours=gap_heal_historical_window_hours,
            )
            if historical_heal_gaps:
                log.info(
                    "runtime_historical_gap_heal_requested",
                    reason=reason,
                    gaps=len(historical_heal_gaps),
                    window_hours=gap_heal_historical_window_hours,
                )

        if historical_gaps:
            log.warning(
                "runtime_historical_gaps_detected",
                reason=reason,
                gaps=len(historical_gaps),
                oldest_epoch_s=min(int(g.prev_epoch_s) for g in historical_gaps),
                newest_epoch_s=max(int(g.next_epoch_s) for g in historical_gaps),
                timeframes=sorted({g.timeframe for g in historical_gaps}),
            )

        if not critical_gaps and not historical_heal_gaps:
            if gap_blocked:
                log.info("runtime_gap_gate_cleared", reason=reason)
            gap_blocked = False
            return True

        blocking_required = gap_policy == "block" and bool(critical_gaps)
        if not blocking_required:
            log.warning(
                "runtime_critical_gaps_non_blocking",
                reason=reason,
                critical_gaps=len(critical_gaps),
                historical_gaps=len(historical_gaps),
            )
            if not force_heal and not historical_heal_gaps:
                return True
            gap_blocked = False
        else:
            gap_blocked = True
            log.warning(
                "runtime_gap_gate_blocked",
                reason=reason,
                critical_gaps=len(critical_gaps),
                historical_gaps=len(historical_gaps),
            )
        if gap_healing_lock.locked():
            if blocking_required:
                return False
            log.info("runtime_gap_heal_skipped_lock", reason=reason)
            return True
        loop = asyncio.get_running_loop()
        now_monotonic = loop.time()
        elapsed = now_monotonic - last_gap_heal_attempt_monotonic
        if last_gap_heal_attempt_monotonic > 0 and elapsed < gap_heal_cooldown_sec:
            log.info(
                "runtime_gap_heal_cooldown_active",
                reason=reason,
                wait_seconds=round(gap_heal_cooldown_sec - elapsed, 2),
                critical_gaps=len(critical_gaps),
            )
            return False if blocking_required else True

        async with gap_healing_lock:
            last_gap_heal_attempt_monotonic = loop.time()
            backoff_seconds = int(gap_heal_backoff_sec)
            total_inserted = 0
            total_reconstructed = 0
            remaining_critical = list(critical_gaps)
            remaining_historical = list(historical_gaps)
            remaining_historical_heal = list(historical_heal_gaps)

            for attempt in range(1, gap_heal_retries + 1):
                inserted = 0
                try:
                    gaps_to_heal = remaining_critical + remaining_historical_heal
                    if not gaps_to_heal:
                        return True
                    inserted = await heal_gaps_from_deriv(
                        pg_store,
                        symbol=symbol,
                        gaps=gaps_to_heal,
                        deriv_app_id=deriv_app_id,
                        deriv_api_token=deriv_api_token,
                        batch_size=backfill_batch,
                    )
                except Exception as exc:
                    log.warning(
                        "runtime_gap_heal_attempt_failed",
                        attempt=attempt,
                        retries=gap_heal_retries,
                        critical_gaps=len(remaining_critical),
                        error=str(exc),
                    )

                total_inserted += int(inserted)
                reconstructed = await _reconstruct_critical_gaps_from_lower_tf(remaining_critical)
                total_reconstructed += int(reconstructed)

                if inserted or reconstructed:
                    await _hydrate_candle_windows_from_pg(f"gap_heal_attempt_{attempt}")

                frames_after = {
                    "1h": candle_handler.get_dataframe("1h"),
                    "15m": candle_handler.get_dataframe("15m"),
                    "1m": candle_handler.get_dataframe("1m"),
                }
                all_after = find_runtime_gaps(frames_after)
                remaining_critical, remaining_historical = _partition_runtime_gaps(
                    gaps=all_after,
                    frames=frames_after,
                    lookback_bars_by_label=critical_lookbacks,
                    tail_buffer_bars=gap_tail_buffer_bars,
                )
                if historical_heal_enabled:
                    remaining_historical_heal = _filter_historical_gaps_for_heal(
                        gaps=remaining_historical,
                        frames=frames_after,
                        window_hours=gap_heal_historical_window_hours,
                    )
                else:
                    remaining_historical_heal = []
                await _persist_runtime_gap_audits(
                    critical_gaps=remaining_critical,
                    historical_gaps=remaining_historical,
                    reason=f"{reason}_attempt_{attempt}",
                )
                if not remaining_critical:
                    gap_blocked = False
                    log.info(
                        "runtime_gap_healed",
                        attempts=attempt,
                        inserted=total_inserted,
                        reconstructed=total_reconstructed,
                        historical_gaps=len(remaining_historical),
                    )
                    return True

                if attempt < gap_heal_retries:
                    await asyncio.sleep(backoff_seconds)
                    backoff_seconds = min(backoff_seconds * 2, 60)

            if blocking_required:
                gap_blocked = True
                log.warning(
                    "runtime_gap_gate_still_blocked",
                    critical_gaps=len(remaining_critical),
                    historical_gaps=len(remaining_historical),
                    retries=gap_heal_retries,
                    inserted=total_inserted,
                    reconstructed=total_reconstructed,
                )
                return False

            log.warning(
                "runtime_gap_heal_incomplete_non_blocking",
                critical_gaps=len(remaining_critical),
                historical_gaps=len(remaining_historical),
                retries=gap_heal_retries,
                inserted=total_inserted,
                reconstructed=total_reconstructed,
            )
            return True

    async def _on_candle_closed(label: str, candle: dict):
        await _persist_live_candle(label, candle)

        if label != "15m":
            return

        if startup_candle_source == "websocket_first" and not websocket_bootstrap_ready:
            log.info(
                "m15_detection_skipped_waiting_websocket_bootstrap",
                bootstrapped_labels=sorted(websocket_bootstrapped_labels),
            )
            return

        mtf_clock = Candle(
            open=float(candle["open"]),
            high=float(candle["high"]),
            low=float(candle["low"]),
            close=float(candle["close"]),
            volume=1.0,
            timestamp=_epoch_to_ms(candle["epoch"]),
            timeframe="M15",
        )

        if await rc.check_kill_switch():
            log.warning("kill_switch_active_runtime", action="skip_detection")
            if detector.open_trades:
                await detector._manage_open_trades(mtf_clock)
                await detector._store_runtime_snapshot()
            return
        if not await _ensure_runtime_gaps_healed("m15_pre_detection"):
            if detector.open_trades:
                await detector._manage_open_trades(mtf_clock)
                await detector._store_runtime_snapshot()
            return

        async with candle_handler.get_analysis_lock("1h"):
            pass
        async with candle_handler.get_analysis_lock("15m"):
            df_h1 = candle_handler.get_dataframe("1h")
            df_m15 = candle_handler.get_dataframe("15m")
            df_m1 = candle_handler.get_dataframe("1m")
            candles_by_tf = {
                "H1": _df_to_candles(df_h1, "H1", max_rows["H1"]),
                "M15": _df_to_candles(df_m15, "M15", max_rows["M15"]),
                "M1": _df_to_candles(df_m1, "M1", max_rows["M1"]),
            }
            await detector.on_m15_close(candles_by_tf)
            log.info(
                "m15_detection_complete",
                epoch=candle["epoch"],
                open_trades=len(detector.open_trades),
                pending_sweeps=len(detector.pending_sweeps),
                model_a_signals=detector.diagnostics["model_a_signals"],
                model_b_signals=detector.diagnostics["model_b_signals"],
            )

    candle_handler = CandleHandler(
        on_candle_closed=_on_candle_closed,
        max_rows_by_label=row_limits,
    )

    history_backfill_performed = False
    if pg_store is not None and persistence_mode != "off":
        history_backfill_performed = await _ensure_required_history_ready()
        await _ensure_historical_replay_ready()

    storage_backfill_task: asyncio.Task | None = None
    if pg_store is not None and backfill_on_startup and extra_storage_timeframes:
        log.info(
            "storage_history_backfill_started",
            reason="startup_background",
            timeframes=extra_storage_timeframes,
        )
        storage_backfill_task = asyncio.create_task(
            _backfill_extra_storage_timeframes("startup_background")
        )

    if persistence_mode == "active" and pg_store is not None:
        if startup_candle_source == "pg_first":
            await _hydrate_candle_windows_from_pg("startup")
            await _ensure_runtime_gaps_healed("startup")
        else:
            log.info(
                "startup_pg_hydration_skipped",
                reason="websocket_first",
                note="Waiting for websocket historical bootstrap before first scan.",
            )
        await detector.restore_from_persisted_state()
        await _reconcile_open_trades_with_broker()

    async def _on_tick(_tick: dict):
        return

    async def _on_candle(ohlc: dict):
        await candle_handler.handle(ohlc)

    async def _on_candle_historical_batch(candles: list, granularity: int):
        nonlocal websocket_bootstrap_ready
        await candle_handler.handle_historical_batch(candles, granularity)
        label = GRAN_TO_LABEL.get(granularity)
        if label is None:
            return
        df = candle_handler.get_dataframe(label)
        if df is None:
            return
        issues = validate_candle_data(df, granularity_seconds=granularity)
        if has_critical_issues(issues):
            log.error(
                "integrity_critical_halt",
                timeframe=label,
                summary=format_issues(issues),
            )
            raise SystemExit(1)
        log.info(
            "integrity_passed",
            timeframe=label,
            rows=len(df),
        )

        if startup_candle_source == "websocket_first" and label in required_bootstrap_labels:
            websocket_bootstrapped_labels.add(label)
            if not websocket_bootstrap_ready and required_bootstrap_labels.issubset(
                websocket_bootstrapped_labels
            ):
                websocket_bootstrap_ready = True
                log.info(
                    "startup_websocket_bootstrap_complete",
                    labels=sorted(websocket_bootstrapped_labels),
                )
                await _ensure_runtime_gaps_healed("websocket_bootstrap")

        if pg_store is not None and persistence_mode != "off" and label in storage_labels:
            try:
                rows = []
                for row in df.tail(backfill_batch).itertuples(index=False):
                    rows.append(
                        {
                            "symbol": symbol,
                            "timeframe": LABEL_TO_TF[label],
                            "open_time_ms": int(row.epoch) * 1000,
                            "open": float(row.open),
                            "high": float(row.high),
                            "low": float(row.low),
                            "close": float(row.close),
                            "volume": 1.0,
                            "source": "historical_batch",
                        }
                    )
                await pg_store.upsert_candles(rows)
            except Exception as exc:
                log.warning(
                    "historical_batch_pg_write_failed",
                    timeframe=label,
                    error=str(exc),
                )

    async def _on_reconnect():
        candle_handler.reset()
        if persistence_mode == "active" and pg_store is not None:
            await _hydrate_candle_windows_from_pg("reconnect")
            await _ensure_runtime_gaps_healed(
                "reconnect",
                heal_historical=gap_heal_historical_on_reconnect,
                force_heal=True,
            )
        if execution_gateway.enabled and detector.open_trades:
            detector.pending_sweeps.clear()
            detector.seen_sweeps.clear()
            log.warning(
                "live_reconnect_preserving_open_trades",
                open_trades=len(detector.open_trades),
            )
        else:
            detector.reset_runtime_state(reason="deriv_reconnect")
            if persistence_mode == "active" and pg_store is not None:
                await detector.restore_from_persisted_state()
                await _reconcile_open_trades_with_broker()
        log.warning("live_runner_reconnect_reset")

    # Subscribe only required strategy/storage timeframes.
    import src.connection.deriv_client as dc_mod

    dc_mod.CANDLE_STREAMS = _build_deriv_candle_streams(storage_timeframes)
    log.info(
        "candle_streams_configured",
        streams=[s["label"] for s in dc_mod.CANDLE_STREAMS],
    )

    client = DerivClient(
        config=config,
        on_tick=_on_tick,
        on_candle=_on_candle,
        on_candle_historical_batch=_on_candle_historical_batch,
        on_reconnect=_on_reconnect,
        on_authorized=_on_deriv_authorized,
    )

    execution_mode_request = requested_mode

    async def _refresh_execution_mode() -> None:
        nonlocal effective_mode, mode_reason, execution_enabled, execution_mode_request
        override = await rc.get("control:execution_mode")
        if override:
            execution_mode_request = str(override)
        new_mode, new_enabled, new_reason = resolve_execution_policy(
            account_type=str(config.get("account", {}).get("type", "")),
            requested_mode=execution_mode_request,
            auto_execute_on_demo=auto_execute_on_demo,
            allow_live_execution=allow_live_execution,
        )
        if new_enabled != execution_gateway.enabled or new_reason != execution_gateway.reason:
            await execution_gateway.set_enabled(new_enabled, new_reason)
        execution_enabled = new_enabled
        effective_mode = new_mode
        mode_reason = new_reason
        await rc.set("control:execution_effective", effective_mode)
        await rc.set("control:execution_enabled", "1" if execution_enabled else "0")

    async def _status_loop():
        retention_tick = 0
        while True:
            await _refresh_execution_mode()
            await asyncio.sleep(300)
            retention_tick += 1
            if pg_store is not None and persistence_mode != "off" and retention_tick % 12 == 0:
                try:
                    pruned = await apply_retention(
                        pg_store,
                        symbol=symbol,
                        history_days=history_days,
                        timeframes=storage_timeframes,
                    )
                    log.info("candle_retention_applied", pruned=pruned)
                except Exception as exc:
                    log.warning("candle_retention_failed", error=str(exc))
            snapshot = {
                "open_trades": len(detector.open_trades),
                "pending_sweeps": len(detector.pending_sweeps),
                "execution_enabled": execution_gateway.enabled,
                "execution_contracts": len(execution_gateway.signal_to_contract),
                "model_a_signals": detector.diagnostics["model_a_signals"],
                "model_b_signals": detector.diagnostics["model_b_signals"],
                "stopped": detector.diagnostics["trades_closed_stopped"],
                "tp4_hit": detector.diagnostics["trades_closed_tp4"],
                "gap_blocked": gap_blocked,
                "persistence_mode": persistence_mode,
            }
            log.info("strategy_live_status", **snapshot)

    log.info(
        "strategy_live_ready",
        symbol=symbol,
        mode=effective_mode,
        execution_enabled=execution_gateway.enabled,
        mode_reason=mode_reason,
        auto_execute_on_demo=auto_execute_on_demo,
        stride_m15=m15_stride,
        persistence_mode=persistence_mode,
        history_days=history_days,
        m1_runtime_window_days=m1_runtime_window_days,
        gap_policy=gap_policy,
        gap_critical_buffer_bars=gap_tail_buffer_bars,
        gap_heal_retries=gap_heal_retries,
        gap_heal_backoff_sec=gap_heal_backoff_sec,
        gap_heal_cooldown_sec=gap_heal_cooldown_sec,
        startup_candle_source=startup_candle_source,
        ensure_history_on_startup=ensure_history_on_startup,
        history_required_on_startup=history_required_on_startup,
        strategy_timeframes=required_history_timeframes,
        storage_timeframes=storage_timeframes,
        note="Using backtest-aligned Model A/B detection sequence.",
    )
    try:
        await asyncio.gather(client.run(), _status_loop())
    finally:
        if storage_backfill_task is not None and not storage_backfill_task.done():
            storage_backfill_task.cancel()
        await execution_gateway.stop()
        await rc.close()
        if pg_store is not None:
            await pg_store.close()


if __name__ == "__main__":
    asyncio.run(main())
