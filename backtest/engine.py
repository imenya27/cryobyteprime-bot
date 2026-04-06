"""Replay engine for offline strategy evaluation."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Any

from analysis.confluence import ConfluenceScorer
from analysis.draw_on_liquidity import DOLAnalyzer
from analysis.imbalance import FVGDetector
from analysis.liquidity import LiquidityMapper
from analysis.order_blocks import OrderBlockDetector
from analysis.structure import StructureAnalyzer, TrendBias
from analysis.sweep_detector import SweepDetector, SweepEvent
from config import (
    BACKTEST_LOOKBACKS,
    BACKTEST_MAX_POOLS,
    BACKTEST_STRIDE_M15,
    CHOCH_WINDOW_MAX,
    CHOCH_WINDOW_MIN,
    CONFLUENCE_MIN,
)
from core.candle import Candle
from core.data_aligner import DataAligner
from entry.model_a import ModelAEngine
from entry.model_b import ModelBEngine
from entry.signal import TradeSignal
from risk.trade_manager import TradeManager


@dataclass
class TradeResult:
    signal: TradeSignal
    entry_ts: int
    exit_ts: int
    entry_price: float
    exit_price: float
    pnl: float
    pnl_pct: float
    outcome: str
    model: str
    confluence_score: int


@dataclass
class BacktestResult:
    start_ts: int
    end_ts: int
    initial_balance: float
    final_balance: float
    trades: list[TradeResult] = field(default_factory=list)
    diagnostics: dict[str, int] = field(default_factory=dict)

    @property
    def total_signals(self) -> int:
        return len(self.trades)

    @property
    def total_pnl(self) -> float:
        return self.final_balance - self.initial_balance

    @property
    def total_pnl_pct(self) -> float:
        if self.initial_balance == 0:
            return 0.0
        return (self.total_pnl / self.initial_balance) * 100.0


class BacktestEngine:
    """Run a simplified full-pipeline replay over M15 clock candles."""

    def __init__(
        self, candles_by_tf: dict[str, list[Candle]], initial_balance: float = 10000.0
    ) -> None:
        self.candles_by_tf = candles_by_tf
        self.initial_balance = float(initial_balance)
        self.balance = float(initial_balance)
        self.trade_manager = TradeManager()
        self.timestamp_index = DataAligner.build_timestamp_index(candles_by_tf)
        self.open_trades: list[tuple[TradeSignal, int]] = []
        self.closed_trades: list[TradeResult] = []
        self.pending_sweeps: list[SweepEvent] = []
        self._seen_sweeps: set[tuple[int, str, float]] = set()
        self.detector_records: list[dict[str, Any]] = []
        self.signal_records: list[dict[str, Any]] = []
        self.trade_records: list[dict[str, Any]] = []
        self.diagnostics: dict[str, int] = {
            "iterations_total": 0,
            "iterations_with_windows": 0,
            "iterations_with_pools": 0,
            "model_a_candidates": 0,
            "model_a_confluence_pass": 0,
            "model_a_signals": 0,
            "sweeps_detected": 0,
            "model_b_candidates": 0,
            "model_b_signals": 0,
            "model_b_reject_no_choch": 0,
            "model_b_reject_no_fvg_or_ob": 0,
            "model_b_reject_other": 0,
            "model_b_evaluations": 0,
            "sweeps_pending_added": 0,
            "sweeps_pending_expired": 0,
            "sweeps_pending_max_active": 0,
            "trades_closed_tp4": 0,
            "trades_closed_stopped": 0,
            "trades_closed_forced": 0,
        }

    @staticmethod
    def _pool_ref(pool) -> str:
        return f"{pool.type.upper()}:{round(float(pool.level), 5)}:{pool.timeframe}"

    @staticmethod
    def _signal_ref(model: str, timestamp: int, pool) -> str:
        return f"{model}:{int(timestamp)}:{BacktestEngine._pool_ref(pool)}"

    def _record_detector_event(
        self,
        *,
        detector_code: str,
        timeframe: str,
        observation_type: str,
        observation_key: str,
        observed_time_ms: int,
        payload: dict[str, Any],
    ) -> None:
        self.detector_records.append(
            {
                "detector_code": detector_code,
                "timeframe": timeframe,
                "observation_type": observation_type,
                "observation_key": observation_key,
                "observed_time_ms": int(observed_time_ms),
                "payload": payload,
            }
        )

    def _record_signal_event(
        self,
        *,
        signal_ref: str,
        event_type: str,
        event_time_ms: int,
        model_code: str,
        timeframe: str,
        reason: str | None,
        payload: dict[str, Any],
        signal_id: str | None = None,
    ) -> None:
        self.signal_records.append(
            {
                "signal_ref": signal_ref,
                "signal_id": signal_id,
                "event_type": event_type,
                "event_time_ms": int(event_time_ms),
                "model_code": model_code,
                "timeframe": timeframe,
                "reason": reason,
                "payload": payload,
            }
        )

    def _record_trade_event(
        self,
        *,
        signal_id: str,
        event_type: str,
        event_time_ms: int,
        model_code: str,
        payload: dict[str, Any],
    ) -> None:
        self.trade_records.append(
            {
                "signal_id": signal_id,
                "event_type": event_type,
                "event_time_ms": int(event_time_ms),
                "model_code": model_code,
                "payload": payload,
            }
        )

    def _close_trade(
        self,
        signal: TradeSignal,
        candle: Candle,
        outcome: str,
        opened_ts: int,
        exit_price: float | None = None,
    ) -> None:
        realised_exit = float(exit_price if exit_price is not None else candle.close)
        if signal.direction == "BUY":
            pnl = realised_exit - signal.entry_price
        else:
            pnl = signal.entry_price - realised_exit
        pnl_cash = pnl * signal.lot_size
        self.balance += pnl_cash
        self.closed_trades.append(
            TradeResult(
                signal=signal,
                entry_ts=opened_ts,
                exit_ts=candle.timestamp,
                entry_price=signal.entry_price,
                exit_price=realised_exit,
                pnl=pnl_cash,
                pnl_pct=(pnl_cash / max(self.initial_balance, 1.0)) * 100.0,
                outcome=outcome,
                model=signal.model,
                confluence_score=signal.confluence_score,
            )
        )
        if outcome == "TP4_HIT":
            self.diagnostics["trades_closed_tp4"] += 1
        elif outcome == "STOPPED":
            self.diagnostics["trades_closed_stopped"] += 1
        elif outcome == "FORCED_CLOSE":
            self.diagnostics["trades_closed_forced"] += 1
        self._record_signal_event(
            signal_ref=signal.signal_id,
            signal_id=signal.signal_id,
            event_type="closed",
            event_time_ms=candle.timestamp,
            model_code=signal.model,
            timeframe=signal.pool.timeframe,
            reason=outcome,
            payload={
                "outcome": outcome,
                "entry_price": signal.entry_price,
                "exit_price": realised_exit,
                "pnl_cash": pnl_cash,
            },
        )
        self._record_trade_event(
            signal_id=signal.signal_id,
            event_type="CLOSED",
            event_time_ms=candle.timestamp,
            model_code=signal.model,
            payload={
                "outcome": outcome,
                "entry_price": signal.entry_price,
                "exit_price": realised_exit,
                "pnl_cash": pnl_cash,
            },
        )

    def _open_trade(self, signal: TradeSignal, timestamp: int, reason: str) -> None:
        signal.status = "ACTIVE"
        self.open_trades.append((signal, timestamp))
        self._record_signal_event(
            signal_ref=signal.signal_id,
            signal_id=signal.signal_id,
            event_type="confirmed",
            event_time_ms=timestamp,
            model_code=signal.model,
            timeframe=signal.pool.timeframe,
            reason=reason,
            payload={
                "direction": signal.direction,
                "entry_price": signal.entry_price,
                "stop_loss": signal.stop_loss,
                "tp4": signal.tp4,
                "confluence_score": signal.confluence_score,
            },
        )
        self._record_trade_event(
            signal_id=signal.signal_id,
            event_type="OPENED",
            event_time_ms=timestamp,
            model_code=signal.model,
            payload={
                "direction": signal.direction,
                "entry_price": signal.entry_price,
                "stop_loss": signal.stop_loss,
                "tp4": signal.tp4,
                "reason": reason,
            },
        )

    def _manage_open_trades(
        self,
        current_candle: Candle,
        ltf_candles: list[Candle] | None = None,
    ) -> None:
        survivors: list[tuple[TradeSignal, int]] = []
        ltf_candles = ltf_candles or []
        for signal, opened_ts in self.open_trades:
            action = None
            stop_hit = self.trade_manager.has_stop_loss_hit(signal, current_candle)
            tp4_hit = self.trade_manager.has_tp4_hit(signal, current_candle)
            tp3_hit = self.trade_manager.has_tp3_hit(signal, current_candle)
            tp2_hit = self.trade_manager.has_tp2_hit(signal, current_candle)
            tp1_hit = self.trade_manager.has_tp1_hit(signal, current_candle)

            # Conservative intrabar policy: if both SL and TP are touched on the same
            # candle, assume SL was hit first.
            if stop_hit:
                signal.status = "STOPPED"
                self._close_trade(
                    signal,
                    current_candle,
                    "STOPPED",
                    opened_ts,
                    exit_price=signal.stop_loss,
                )
                continue

            if tp4_hit:
                self.trade_manager.on_tp4_hit(signal)
                self._close_trade(
                    signal,
                    current_candle,
                    "TP4_HIT",
                    opened_ts,
                    exit_price=signal.tp4,
                )
                continue
            if tp1_hit and signal.status == "ACTIVE":
                action = self.trade_manager.on_tp1_hit(signal)
            if tp2_hit and signal.status in {"ACTIVE", "TP1_HIT"}:
                action = self.trade_manager.on_tp2_hit(signal, ltf_candles)
            if tp3_hit and signal.status in {"ACTIVE", "TP1_HIT", "TP2_HIT"}:
                action = self.trade_manager.on_tp3_hit(signal)

            if action is not None and action.new_sl is not None:
                signal.stop_loss = float(action.new_sl)

            if signal.status in {"TP2_HIT", "TP3_HIT"}:
                self.trade_manager.trailing_tp_update(signal, ltf_candles)
            survivors.append((signal, opened_ts))
        self.open_trades = survivors

    @staticmethod
    def _sweep_key(sweep: SweepEvent) -> tuple[int, str, float]:
        return (
            int(sweep.timestamp),
            sweep.pool.type.upper(),
            round(float(sweep.pool.level), 6),
        )

    @staticmethod
    def _ltf_bars_after_sweep(ltf_timestamps: list[int], sweep_ts: int) -> int | None:
        if not ltf_timestamps:
            return None
        sweep_idx = bisect_left(ltf_timestamps, sweep_ts)
        if sweep_idx >= len(ltf_timestamps):
            return None
        return len(ltf_timestamps) - 1 - sweep_idx

    def _register_sweeps(self, sweeps: list[SweepEvent]) -> None:
        self.diagnostics["sweeps_detected"] += len(sweeps)
        for sweep in sweeps:
            key = self._sweep_key(sweep)
            if key in self._seen_sweeps:
                continue
            self._seen_sweeps.add(key)
            self.pending_sweeps.append(sweep)
            self.diagnostics["sweeps_pending_added"] += 1
            self._record_detector_event(
                detector_code="sweep",
                timeframe=sweep.pool.timeframe,
                observation_type="sweep_detected",
                observation_key=f"{sweep.timestamp}:{sweep.pool.type}:{round(float(sweep.pool.level), 5)}",
                observed_time_ms=sweep.timestamp,
                payload={
                    "pool_type": sweep.pool.type,
                    "pool_level": sweep.pool.level,
                    "strength": sweep.strength,
                    "wick_size_pips": sweep.wick_size_pips,
                    "body_close": sweep.body_close,
                },
            )
        self.diagnostics["sweeps_pending_max_active"] = max(
            self.diagnostics["sweeps_pending_max_active"],
            len(self.pending_sweeps),
        )

    def _evaluate_pending_sweeps(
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
            self._record_signal_event(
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
                self._open_trade(signal, timestamp, reason="post_sweep_choch")
                self.diagnostics["model_b_signals"] += 1
                remaining.extend(self.pending_sweeps[idx + 1 :])
                break

            if reject_reason == "no_choch" and bars_after < CHOCH_WINDOW_MAX:
                remaining.append(sweep)
                continue

            if reject_reason == "no_choch":
                self.diagnostics["model_b_reject_no_choch"] += 1
            elif reject_reason == "no_fvg_or_ob":
                self.diagnostics["model_b_reject_no_fvg_or_ob"] += 1
            else:
                self.diagnostics["model_b_reject_other"] += 1
            self._record_signal_event(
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

    def run(self) -> BacktestResult:
        mtf_all = self.candles_by_tf.get("M15", [])
        if len(mtf_all) < 50:
            return BacktestResult(
                0,
                0,
                self.initial_balance,
                self.balance,
                [],
                diagnostics=self.diagnostics,
            )

        for idx in range(50, len(mtf_all), BACKTEST_STRIDE_M15):
            self.diagnostics["iterations_total"] += 1
            mtf_clock = mtf_all[idx]
            timestamp = mtf_clock.timestamp

            aligned = DataAligner.align_all_timeframes(
                timestamp_ms=timestamp,
                candles_by_tf=self.candles_by_tf,
                lookbacks=BACKTEST_LOOKBACKS,
                timestamp_index=self.timestamp_index,
            )

            htf = aligned.get("H1", [])
            mtf = aligned.get("M15", [])
            ltf = aligned.get("M1", [])
            if len(htf) < 10 or len(mtf) < 10 or len(ltf) < 10:
                continue
            # Manage existing trades before evaluating new entries so new signals are
            # never filled and exited on the same candle.
            self._manage_open_trades(mtf_clock, ltf)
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
            self._record_detector_event(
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
            self._record_detector_event(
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
                continue
            if m15_bias == TrendBias.RANGING:
                continue
            if m15_bias != bias:
                continue

            mapper = LiquidityMapper()
            bsl = mapper.map_bsl_pools(mtf)
            ssl = mapper.map_ssl_pools(mtf)
            pools = (bsl + ssl)[:BACKTEST_MAX_POOLS]
            if pools:
                self.diagnostics["iterations_with_pools"] += 1
            self._record_detector_event(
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
            self._record_detector_event(
                detector_code="imbalance",
                timeframe="M15",
                observation_type="fvg_snapshot",
                observation_key=f"m15_fvg:{timestamp}",
                observed_time_ms=timestamp,
                payload={"count": len(fvgs)},
            )
            self._record_detector_event(
                detector_code="order_block",
                timeframe="M15",
                observation_type="ob_snapshot",
                observation_key=f"m15_ob:{timestamp}",
                observed_time_ms=timestamp,
                payload={"count": len(obs)},
            )
            self._record_detector_event(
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
            self._register_sweeps(sweeps)

            # Keep backtest exposure simple and realistic: one active trade at a time.
            if not self.open_trades:
                for pool in pools:
                    self.diagnostics["model_a_candidates"] += 1
                    signal_ref = self._signal_ref("A", timestamp, pool)
                    self._record_signal_event(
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
                        self._record_signal_event(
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
                    self._record_detector_event(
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
                        self._open_trade(signal, timestamp, reason="pre_sweep_confluence")
                        self.diagnostics["model_a_signals"] += 1
                        break
                    self._record_signal_event(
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
                self._evaluate_pending_sweeps(
                    timestamp=timestamp,
                    ltf=ltf,
                    mtf=mtf,
                    htf=htf,
                )

        if self.open_trades:
            last_candle = mtf_all[-1]
            for signal, opened_ts in self.open_trades:
                self._close_trade(signal, last_candle, "FORCED_CLOSE", opened_ts)
            self.open_trades = []

        return BacktestResult(
            start_ts=mtf_all[0].timestamp,
            end_ts=mtf_all[-1].timestamp,
            initial_balance=self.initial_balance,
            final_balance=self.balance,
            trades=self.closed_trades,
            diagnostics=self.diagnostics,
        )
