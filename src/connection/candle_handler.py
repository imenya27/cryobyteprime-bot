"""
Project path: src/connection/candle_handler.py

Candle Handler
==============
Implements blueprint Section 7.1 — The Repainting Problem.

Core rule from Section 7.1:
  Every structural signal must be evaluated ONLY on candles whose close
  has been confirmed. A candle is confirmed closed when a new candle epoch
  begins on the same timeframe.

Candle identity — bucket epoch:
  Deriv's live OHLC stream uses the current TICK time as the epoch field
  in every update message. This epoch advances every ~2 seconds as ticks
  arrive. The raw epoch CANNOT be used to detect candle boundaries.

  The correct identifier is the BUCKET EPOCH:
    bucket = (tick_epoch // granularity) * granularity

  This is the candle's open time — the floor of the tick epoch to the
  nearest candle boundary. Two messages belong to the same candle if and
  only if their bucket epochs are equal. A bucket change signals a
  confirmed candle close.

  Example — 4H granularity (14400 seconds):
    tick epoch 1773252642  ->  bucket 1773244800  (same 4H candle)
    tick epoch 1773252644  ->  bucket 1773244800  (same 4H candle)
    tick epoch 1773258001  ->  bucket 1773258000  (new 4H candle — close fires)

  Using raw epochs: false close fires every ~2 seconds.
  Using bucket epochs: zero false closes. Close fires only at real boundary.

Multi-timeframe ordering — Section 7.3:
  Deriv delivers OHLC updates for all five timeframes in bursts. Under
  normal conditions all five arrive within ~10ms. Under network stress
  (WSL, high latency) separate timeframe updates arrive in separate
  bursts 50–200ms apart. Processing callbacks immediately on arrival
  violates the required ordering: 4H > 1H > 15m > 5m > 1m.

  Fix: debounce drain. When a close is detected, the pending close is
  queued and the drain timer is reset to DRAIN_DELAY_S from now. Every
  subsequent close arrival cancels the previous timer and restarts it.
  The drain fires only after DRAIN_DELAY_S seconds of silence — meaning
  all close updates that arrive within any DRAIN_DELAY_S window are
  batched together before the drain fires callbacks in MTF priority order.

  DRAIN_DELAY_S = 0.3 seconds (300ms) is safe because:
    - Accommodates Deriv burst spread up to ~250ms under network stress
    - The minimum candle interval is 60 seconds (1m)
    - A 300ms window cannot bridge two distinct real candle boundaries
    - Adds at most 300ms latency to close detection — acceptable for
      structural analysis (no sub-second decisions at Month 1 scope)
"""

import asyncio
import pandas as pd
from datetime import datetime, timezone
from typing import Callable, Optional

import structlog

log = structlog.get_logger()

# ── Granularity to label mapping — Section 6.2 ───────────────────────────────
GRAN_TO_LABEL = {
    86400: "1d",
    14400: "4h",
    3600:  "1h",
    900:   "15m",
    300:   "5m",
    60:    "1m",
}

# Required processing order — Section 7.3
# 4H analysis must complete before 1H uses HTF bias output
MTF_PRIORITY = ["1d", "4h", "1h", "15m", "5m", "1m"]

# Debounce window for drain — Section 7.3.
# Drain fires this many seconds after the LAST close detected in a burst.
# 300ms accommodates Deriv burst spread under high-latency conditions (WSL,
# network jitter) while remaining well under the 60s minimum candle interval.
DRAIN_DELAY_S = 0.3


class CandleHandler:
    """
    Manages OHLCV data for all five timeframes.
    Detects confirmed candle closes and routes them in MTF priority order.

    The on_candle_closed callback receives confirmed closed candles only —
    never a forming candle update. This is the repainting guard.

    Ordering guarantee: when multiple timeframes close simultaneously (or
    within DRAIN_DELAY_S of each other), the callback fires in
    4H > 1H > 15m > 5m > 1m order. The debounce drain resets its timer
    on every new close arrival, so all closes within any DRAIN_DELAY_S
    window are batched together before the drain runs.
    """

    def __init__(
        self,
        on_candle_closed: Callable,
        max_rows_by_label: dict[str, int] | None = None,
    ):
        """
        Args:
            on_candle_closed: Called with (label, closed_candle_dict) when
                              a candle is confirmed closed. Callbacks fire in
                              MTF priority order: 4H first, 1m last.
            max_rows_by_label: Optional hard memory cap per timeframe label.
                              Example: {"1m": 45000, "15m": 36000, "1h": 9000}
        """
        self.on_candle_closed = on_candle_closed
        self._max_rows_by_label = {
            str(k): int(v)
            for k, v in (max_rows_by_label or {}).items()
            if int(v) > 0
        }

        # Last-seen bucket epoch per timeframe — candle identity
        # bucket = (tick_epoch // granularity) * granularity
        self._last_bucket: dict[str, Optional[int]] = {
            "1d":  None,
            "4h":  None,
            "1h":  None,
            "15m": None,
            "5m":  None,
            "1m":  None,
        }

        # Current forming candle per timeframe — updated on every message
        # Stored with bucket epoch (candle open time), not raw tick epoch
        self._forming: dict[str, Optional[dict]] = {
            "1d":  None,
            "4h":  None,
            "1h":  None,
            "15m": None,
            "5m":  None,
            "1m":  None,
        }

        # Historical candle DataFrames per timeframe
        self._dataframes: dict[str, Optional[pd.DataFrame]] = {
            "1d":  None,
            "4h":  None,
            "1h":  None,
            "15m": None,
            "5m":  None,
            "1m":  None,
        }

        # Bootstrap tracking
        self._bootstrap_counts: dict[str, int] = {k: 0 for k in GRAN_TO_LABEL.values()}
        self._bootstrapped:     dict[str, bool] = {k: False for k in GRAN_TO_LABEL.values()}

        # Closed candle event counters — for gate logging
        self._closed_counts:   dict[str, int] = {k: 0 for k in GRAN_TO_LABEL.values()}
        self._forming_updates: dict[str, int] = {k: 0 for k in GRAN_TO_LABEL.values()}

        # Pending closes waiting for drain — label -> closed candle dict
        self._pending_closes: dict[str, dict] = {}

        # Handle to the scheduled drain task — None when no drain is pending.
        # Kept as a Task reference so it can be cancelled and rescheduled on
        # every new close arrival (debounce pattern).
        self._drain_task: Optional[asyncio.Task] = None

        # Analysis locks — Section 7.3.
        # One asyncio.Lock per timeframe. Detection coroutines (Month 3+) must
        # acquire the higher-timeframe lock before running analysis that depends
        # on it. Specifically: 5-min analysis must acquire the 15m lock and wait
        # for it to be released before running, ensuring the 15m bias update
        # completes first.
        # The drain already fires callbacks in MTF order sequentially. These
        # locks are for the concurrent analysis coroutines inside each callback.
        self._analysis_locks: dict[str, asyncio.Lock] = {
            tf: asyncio.Lock() for tf in MTF_PRIORITY
        }

    # ── Main entry point — called by DerivClient on every OHLC message ───────

    async def handle(self, candle: dict):
        """
        Process one incoming OHLC message from Deriv.

        Candle identity uses bucket epoch, not raw tick epoch.
        Confirmed closes are queued for ordered drain, not fired immediately.
        """
        gran = int(candle.get("granularity", 0))
        label = GRAN_TO_LABEL.get(gran)

        if label is None:
            log.warning("unknown_granularity", granularity=gran)
            return

        tick_epoch = int(candle["epoch"])

        # Derive bucket epoch — this is the candle's open time
        # Two ticks produce the same bucket iff they belong to the same candle
        bucket = (tick_epoch // gran) * gran

        # Build OHLCV with bucket epoch as the candle identifier
        ohlcv = {
            "epoch": bucket,
            "open":  float(candle["open"]),
            "high":  float(candle["high"]),
            "low":   float(candle["low"]),
            "close": float(candle["close"]),
        }

        last_bucket = self._last_bucket[label]

        if last_bucket is None:
            # First message for this timeframe — initialise, no close yet
            self._last_bucket[label] = bucket
            self._forming[label]    = ohlcv
            log.info(
                "candle_initialised",
                timeframe=label,
                bucket=bucket,
                dt=_epoch_to_str(bucket)
            )
            return

        if bucket == last_bucket:
            # Same candle — update forming OHLCV, do NOT trigger analysis
            # Section 7.1: this is the repainting guard
            self._forming[label] = ohlcv
            self._forming_updates[label] += 1
            return

        if bucket > last_bucket:
            # New bucket — previous candle is now confirmed closed
            closed_candle = self._forming[label]

            if closed_candle is not None:
                self._closed_counts[label] += 1
                self._append_to_dataframe(label, closed_candle)

                log.info(
                    "candle_closed",
                    timeframe=label,
                    epoch=closed_candle["epoch"],
                    dt=_epoch_to_str(closed_candle["epoch"]),
                    close=closed_candle["close"],
                    closed_count=self._closed_counts[label]
                )

                # Queue close for ordered drain — do not fire immediately.
                # If this timeframe already has a pending close that was not
                # yet drained (two boundaries arrived in one drain window),
                # fire the older one immediately before queueing the new one.
                if label in self._pending_closes:
                    await self.on_candle_closed(label, self._pending_closes.pop(label))

                self._pending_closes[label] = closed_candle

                # Debounce drain — cancel any existing drain task and
                # reschedule from now. The drain fires DRAIN_DELAY_S seconds
                # after the LAST close detected, so all closes that arrive
                # within one DRAIN_DELAY_S window are batched together.
                # This correctly handles Deriv bursts that are spread across
                # multiple network packets under high-latency conditions.
                if self._drain_task is not None and not self._drain_task.done():
                    self._drain_task.cancel()

                self._drain_task = asyncio.ensure_future(
                    self._drain_pending_closes()
                )

            # Advance state to the new forming candle
            self._last_bucket[label] = bucket
            self._forming[label]    = ohlcv

        else:
            # bucket < last_bucket — out-of-order message, ignore
            log.warning(
                "out_of_order_candle",
                timeframe=label,
                received_bucket=bucket,
                last_bucket=last_bucket
            )

    async def _drain_pending_closes(self):
        """
        Debounce drain — fires DRAIN_DELAY_S seconds after the last detected
        close. If a new close arrives before the timer expires, this task is
        cancelled and a new one is scheduled from the new arrival time.

        On firing, drains all queued pending closes in MTF priority order:
        4H > 1H > 15m > 5m > 1m. This guarantees correct ordering regardless
        of the order Deriv delivers OHLC updates across separate network bursts.
        """
        try:
            await asyncio.sleep(DRAIN_DELAY_S)
        except asyncio.CancelledError:
            # A newer close arrived — the caller has already scheduled a
            # replacement drain task. Pending closes remain in _pending_closes
            # for the new drain to collect. Do not fire callbacks here.
            return

        # Clear task handle — drain is now running
        self._drain_task = None

        # Snapshot and clear before firing to avoid re-entry issues
        pending = dict(self._pending_closes)
        self._pending_closes.clear()

        # Fire in required MTF order — Section 7.3
        for label in MTF_PRIORITY:
            if label in pending:
                await self.on_candle_closed(label, pending[label])

    # ── Historical data bootstrap — Section 7.2 ──────────────────────────────

    async def handle_historical_batch(self, candles: list[dict], granularity: int):
        """
        Process the initial historical candle batch received on subscription.
        These are confirmed closed candles — store in DataFrame.
        Does NOT fire on_candle_closed — historical candles are bootstrap
        context, not live signals.
        """
        label = GRAN_TO_LABEL.get(granularity)
        if label is None:
            return

        if not candles:
            log.warning("empty_historical_batch", timeframe=label)
            return

        rows = []
        for c in candles:
            # Historical candles from ticks_history have epoch = candle open time
            # No bucket calculation needed — these are already candle-open epochs
            rows.append({
                "epoch": int(c["epoch"]),
                "open":  float(c["open"]),
                "high":  float(c["high"]),
                "low":   float(c["low"]),
                "close": float(c["close"]),
            })

        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset="epoch").sort_values("epoch").reset_index(drop=True)
        if self._dataframes[label] is not None and not self._dataframes[label].empty:
            df = pd.concat([self._dataframes[label], df], ignore_index=True)
            df = df.drop_duplicates(subset="epoch", keep="last").sort_values("epoch")
            df = df.reset_index(drop=True)
        self._dataframes[label] = df
        self._trim_dataframe(label)
        df = self._dataframes[label]
        self._bootstrap_counts[label] = len(df)
        self._bootstrapped[label] = True

        # Initialise last bucket from the most recent historical candle
        # epoch from ticks_history is already the candle open time (bucket)
        last_epoch = int(df["epoch"].iloc[-1])
        self._last_bucket[label] = last_epoch
        self._forming[label] = df.iloc[-1].to_dict()

        log.info(
            "historical_batch_loaded",
            timeframe=label,
            candles=len(df),
            oldest=_epoch_to_str(int(df["epoch"].iloc[0])),
            newest=_epoch_to_str(int(df["epoch"].iloc[-1]))
        )

    # ── DataFrame management ──────────────────────────────────────────────────

    def _append_to_dataframe(self, label: str, candle: dict):
        """Append a confirmed closed candle to the timeframe DataFrame."""
        new_row = pd.DataFrame([candle])

        if self._dataframes[label] is None:
            self._dataframes[label] = new_row
        else:
            current = self._dataframes[label]
            if current.empty or int(current["epoch"].iloc[-1]) < int(candle["epoch"]):
                self._dataframes[label] = pd.concat([current, new_row], ignore_index=True)
            else:
                merged = pd.concat([current, new_row], ignore_index=True)
                merged = merged.drop_duplicates(subset="epoch", keep="last")
                merged = merged.sort_values("epoch").reset_index(drop=True)
                self._dataframes[label] = merged
        self._trim_dataframe(label)

    def seed_dataframe(self, label: str, df: pd.DataFrame) -> None:
        """
        Seed an existing timeframe dataframe (used for Postgres warm-start).

        The seed is merged with any existing rows and becomes the current
        bootstrap base for the timeframe.
        """
        if label not in self._dataframes:
            raise ValueError(f"Unknown timeframe label: {label!r}")
        if df is None or df.empty:
            return
        required = {"epoch", "open", "high", "low", "close"}
        missing = sorted(required - set(df.columns))
        if missing:
            raise ValueError(f"Seed dataframe missing required columns: {missing}")

        clean = (
            df[["epoch", "open", "high", "low", "close"]]
            .copy()
            .dropna()
            .astype({"epoch": "int64"})
            .drop_duplicates(subset="epoch", keep="last")
            .sort_values("epoch")
            .reset_index(drop=True)
        )

        if self._dataframes[label] is not None and not self._dataframes[label].empty:
            clean = pd.concat([self._dataframes[label], clean], ignore_index=True)
            clean = clean.drop_duplicates(subset="epoch", keep="last")
            clean = clean.sort_values("epoch").reset_index(drop=True)

        self._dataframes[label] = clean
        self._trim_dataframe(label)
        seeded = self._dataframes[label]
        if seeded is None or seeded.empty:
            return
        self._bootstrap_counts[label] = len(seeded)
        self._bootstrapped[label] = True
        self._last_bucket[label] = int(seeded["epoch"].iloc[-1])
        self._forming[label] = seeded.iloc[-1].to_dict()
        log.info(
            "historical_seed_loaded",
            timeframe=label,
            rows=len(seeded),
            oldest=_epoch_to_str(int(seeded["epoch"].iloc[0])),
            newest=_epoch_to_str(int(seeded["epoch"].iloc[-1])),
        )

    def _trim_dataframe(self, label: str) -> None:
        limit = self._max_rows_by_label.get(label)
        if not limit:
            return
        df = self._dataframes.get(label)
        if df is None or len(df) <= limit:
            return
        self._dataframes[label] = df.tail(limit).reset_index(drop=True)

    def get_dataframe(self, label: str) -> Optional[pd.DataFrame]:
        """Return the DataFrame for a timeframe. Used by detection modules."""
        return self._dataframes.get(label)

    def get_closes(self, label: str):
        """Return close price array as numpy float64. Used by Numba functions."""
        df = self._dataframes.get(label)
        if df is None or df.empty:
            return None
        return df["close"].to_numpy(dtype="float64")

    def get_ohlcv(self, label: str):
        """Return full OHLCV as numpy float64 array shape (N, 5)."""
        df = self._dataframes.get(label)
        if df is None or df.empty:
            return None
        return df[["open", "high", "low", "close", "epoch"]].to_numpy(dtype="float64")

    # ── Reset — called on reconnect before re-bootstrap ─────────────────────

    def reset(self):
        """
        Clear all candle state. Called before re-bootstrap on reconnect.

        Section 9.3 step d/e: on reconnect, re-fetch historical candles and
        re-run bootstrap analysis on updated data. The reset ensures the fresh
        historical batch replaces stale pre-disconnect state rather than
        merging with it.

        Cancels any pending drain task. Analysis locks are NOT reset — any
        coroutine waiting on a lock will still get it once released, which is
        the correct behaviour during reconnect.
        """
        for tf in MTF_PRIORITY:
            self._last_bucket[tf]      = None
            self._forming[tf]          = None
            self._dataframes[tf]       = None
            self._bootstrapped[tf]     = False
            self._bootstrap_counts[tf] = 0
            self._closed_counts[tf]    = 0
            self._forming_updates[tf]  = 0

        self._pending_closes.clear()

        if self._drain_task is not None and not self._drain_task.done():
            self._drain_task.cancel()
        self._drain_task = None

        log.info("candle_handler_reset")

    # ── Analysis lock access — Section 7.3 ───────────────────────────────────

    def get_analysis_lock(self, label: str) -> asyncio.Lock:
        """
        Return the asyncio.Lock for a given timeframe label.

        Detection coroutines (Month 3+) acquire this lock while running
        structural analysis for that timeframe. A lower-timeframe coroutine
        that depends on a higher-timeframe result acquires the higher-tf lock
        first, ensuring the HTF update completes before the LTF analysis runs.

        Example usage in Month 3 (15m/5m ordering):
            async with candle_handler.get_analysis_lock("15m"):
                # 15m analysis runs here — lock held
                pass  # lock released

            async with candle_handler.get_analysis_lock("15m"):
                # 5m coroutine waits here if 15m analysis is still running
                pass  # proceeds only after 15m lock is free
        """
        return self._analysis_locks[label]

    # ── Status reporting ──────────────────────────────────────────────────────

    def log_status(self):
        """Log current state of all timeframes. Called periodically."""
        for label in MTF_PRIORITY:
            df = self._dataframes.get(label)
            rows = len(df) if df is not None else 0
            log.info(
                "candle_handler_status",
                timeframe=label,
                bootstrapped=self._bootstrapped[label],
                historical_rows=rows,
                closed_count=self._closed_counts[label],
                forming_updates=self._forming_updates[label],
                last_bucket=self._last_bucket[label],
            )

    def all_bootstrapped(self) -> bool:
        """Return True when all five timeframes have received historical data."""
        return all(self._bootstrapped.values())


# ── Utility ───────────────────────────────────────────────────────────────────

def _epoch_to_str(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
