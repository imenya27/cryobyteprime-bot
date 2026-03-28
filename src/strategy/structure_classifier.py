"""
Project path: src/strategy/structure_classifier.py

Market Structure Classifier
============================
Implements blueprint Section 2.2 — BOS, CHoCH, and bias classification.

Responsibilities:
  - Accept confirmed swing highs and swing lows from swing_detector.py
  - Classify each new swing event as BOS or CHoCH relative to current bias
  - Maintain rolling bias state: BULLISH, BEARISH, or NEUTRAL
  - Expose the latest swing points, bias, and all structure events for
    downstream modules (state machine, Month 5)

Blueprint rules (Section 2.2):
  BULLISH structure: most recent swing HIGH above previous swing HIGH
                     AND most recent swing LOW above previous swing LOW
  BEARISH structure: most recent swing HIGH below previous swing HIGH
                     AND most recent swing LOW below previous swing LOW
  BOS:   candle closes beyond the most recent confirmed swing point
         IN the direction of prevailing structure — continuation signal
  CHoCH: BOS in the OPPOSITE direction of prevailing structure
         — institutional order flow reversal — primary setup trigger

Bias values:
  1  = BULLISH
  -1 = BEARISH
  0  = NEUTRAL (insufficient swing history or mixed signals)

Processing timeframes:
  15-min: HTF bias — updated on every 15m candle close
  5-min:  Setup timeframe — updated on every 5m candle close
  Both run the same classifier independently.

Section 7.3 asyncio lock usage:
  The 15m classifier must complete before the 5m classifier runs
  on any simultaneous close. The CandleHandler analysis locks from
  Month 2 enforce this ordering in main.py.
"""

from __future__ import annotations

import logging
import numpy as np
from dataclasses import dataclass, field
from typing import Optional

from src.strategy.swing_detector import detect_swings, compute_atr

try:
    import structlog
except ModuleNotFoundError:
    class _FallbackBoundLogger:
        """Small subset of structlog's bound logger API used in this project."""

        def __init__(self, logger: logging.Logger, context: Optional[dict] = None):
            self._logger = logger
            self._context = context or {}

        def bind(self, **kwargs):
            return _FallbackBoundLogger(self._logger, {**self._context, **kwargs})

        def _emit(self, level: int, event: str, **kwargs):
            payload = {**self._context, **kwargs}
            if payload:
                self._logger.log(level, "%s | %s", event, payload)
            else:
                self._logger.log(level, event)

        def info(self, event: str, **kwargs):
            self._emit(logging.INFO, event, **kwargs)

        def warning(self, event: str, **kwargs):
            self._emit(logging.WARNING, event, **kwargs)

        def error(self, event: str, **kwargs):
            self._emit(logging.ERROR, event, **kwargs)

        def exception(self, event: str, **kwargs):
            self._emit(logging.ERROR, event, **kwargs)

    fallback_logger = logging.getLogger("structure_classifier")
    if not fallback_logger.handlers:
        fallback_logger.addHandler(logging.NullHandler())
    fallback_logger.setLevel(logging.CRITICAL)
    log = _FallbackBoundLogger(fallback_logger)
else:
    log = structlog.get_logger()

# ── Bias constants ────────────────────────────────────────────────────────────

BULLISH = 1
BEARISH = -1
NEUTRAL = 0

BIAS_LABEL = {BULLISH: "BULLISH", BEARISH: "BEARISH", NEUTRAL: "NEUTRAL"}

# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class SwingPoint:
    """A single confirmed swing high or swing low."""
    index:     int
    epoch:     int
    price:     float
    direction: str   # 'HIGH' or 'LOW'


@dataclass
class StructureEvent:
    """
    A single BOS or CHoCH event.
    Recorded every time structure is broken — used by state machine (Month 5).

    Causing OB fields (blueprint Section 2.5 + Section 3 Step 6):
    The last candle of opposing colour in the displacement zone — from the
    broken swing point up to (but not including) the breaking candle.
    For a bullish break: last bearish candle (close < open).
    For a bearish break: last bullish candle (close > open).
    All three fields are None when no opposing candle exists in that zone.
    """
    event_type:   str    # 'BOS' or 'CHoCH'
    direction:    str    # 'BULLISH' or 'BEARISH' (direction of the break)
    broken_price: float  # swing level that was broken
    close_price:  float  # candle close that confirmed the break
    close_epoch:  int    # epoch of the confirming candle
    new_bias:     int    # resulting bias after this event
    ob_high:      Optional[float] = None   # Causing OB high boundary
    ob_low:       Optional[float] = None   # Causing OB low boundary
    ob_epoch:     Optional[int]   = None   # Causing OB candle epoch


@dataclass
class StructureState:
    """
    Complete structural state for one timeframe.
    Passed to downstream modules (state machine, zone detection).
    """
    bias:              int                    = NEUTRAL
    swing_highs:       list[SwingPoint]       = field(default_factory=list)
    swing_lows:        list[SwingPoint]       = field(default_factory=list)
    events:            list[StructureEvent]   = field(default_factory=list)
    last_sh:           Optional[SwingPoint]   = None
    last_sl:           Optional[SwingPoint]   = None
    prev_sh:           Optional[SwingPoint]   = None
    prev_sl:           Optional[SwingPoint]   = None
    current_atr:       float                  = 0.0
    candles_processed: int                    = 0

    # ── Deduplication: epoch of the last swing point that triggered an event ──
    # Prevents the same swing level from firing BOS/CHoCH on consecutive candles.
    # A new swing point (different epoch) will reset the gate.
    # Separate fields for swing-high events and swing-low events so that
    # a bullish BOS against SH_A does not suppress a later bearish CHoCH
    # against a different SH_B at the same price.
    _last_sh_event_epoch: Optional[int]       = field(default=None, repr=False)
    _last_sl_event_epoch: Optional[int]       = field(default=None, repr=False)

    # ── Minimum CHoCH gap: df length when last CHoCH fired ───────────────────
    # Compared against current df length in _detect_structure_break.
    # Suppresses rapid re-triggering on volatile instruments (R_75 §2.2).
    # Default 0 = no previous CHoCH (always allow on first event).
    _last_choch_df_len:   int                 = field(default=0, repr=False)


# ── Classifier ────────────────────────────────────────────────────────────────

class StructureClassifier:
    """
    Stateful market structure classifier for one timeframe.

    Usage:
        classifier = StructureClassifier(label="15m", swing_n=3, atr_period=14)

        # On each candle close — pass the full DataFrame
        state = classifier.update(df)
        if state.bias == BULLISH:
            ...
    """

    def __init__(
        self,
        label:           str,
        swing_n:         int,
        atr_period:      int,
        min_choch_gap:   int = 30,
    ):
        """
        Args:
            label:          Timeframe label for logging — '15m', '5m', etc.
            swing_n:        N candles each side for swing confirmation (config: 3)
            atr_period:     ATR period (config: 14)
            min_choch_gap:  Minimum candles between consecutive CHoCH events.
                            Suppresses rapid re-triggering in volatile markets.
                            Default 30 = 2.5 hours on 5-min chart (blueprint §2.2
                            specifies 30-80 candle CHoCH frequency on R_75 5m).
                            Set to 0 to disable the gate entirely.
        """
        self.label          = label
        self.swing_n        = swing_n
        self.atr_period     = atr_period
        self.min_choch_gap  = min_choch_gap
        self.state          = StructureState()
        self._log           = log.bind(timeframe=label)
        # Current df length — updated in update() before _detect_structure_break.
        # Used by _choch_gap_ok() to measure candles elapsed since last CHoCH.
        self._current_df_len: int = 0

    # ── Public interface ──────────────────────────────────────────────────────

    def update(self, df) -> StructureState:
        """
        Run full swing detection and structure classification on a candle
        DataFrame. Called on every confirmed candle close for this timeframe.

        Args:
            df: Pandas DataFrame with columns epoch, open, high, low, close.
                Must be sorted chronologically (ascending epoch).
                Must have at least 2*swing_n + 1 rows.

        Returns:
            StructureState — updated state for this timeframe.
        """
        if df is None or len(df) < 2 * self.swing_n + 1:
            return self.state

        opens  = df["open"].to_numpy(dtype=np.float64)
        highs  = df["high"].to_numpy(dtype=np.float64)
        lows   = df["low"].to_numpy(dtype=np.float64)
        closes = df["close"].to_numpy(dtype=np.float64)
        epochs = df["epoch"].to_numpy(dtype=np.int64)

        # ── Detect swing points ───────────────────────────────────────────
        sh_idx, sh_price, sl_idx, sl_price = detect_swings(
            highs, lows, self.swing_n
        )

        # ── Compute ATR — use latest value ────────────────────────────────
        atr_arr = compute_atr(highs, lows, closes, self.atr_period)
        self.state.current_atr = float(atr_arr[-1])

        # ── Build swing point lists ───────────────────────────────────────
        swing_highs = [
            SwingPoint(
                index=int(sh_idx[i]),
                epoch=int(epochs[sh_idx[i]]),
                price=float(sh_price[i]),
                direction="HIGH",
            )
            for i in range(len(sh_idx))
        ]
        swing_lows = [
            SwingPoint(
                index=int(sl_idx[i]),
                epoch=int(epochs[sl_idx[i]]),
                price=float(sl_price[i]),
                direction="LOW",
            )
            for i in range(len(sl_idx))
        ]

        self.state.swing_highs = swing_highs
        self.state.swing_lows  = swing_lows

        # ── Update last and previous swing references ─────────────────────
        if len(swing_highs) >= 2:
            self.state.last_sh = swing_highs[-1]
            self.state.prev_sh = swing_highs[-2]
        elif len(swing_highs) == 1:
            self.state.last_sh = swing_highs[-1]
            self.state.prev_sh = None
        else:
            self.state.last_sh = None
            self.state.prev_sh = None

        if len(swing_lows) >= 2:
            self.state.last_sl = swing_lows[-1]
            self.state.prev_sl = swing_lows[-2]
        elif len(swing_lows) == 1:
            self.state.last_sl = swing_lows[-1]
            self.state.prev_sl = None
        else:
            self.state.last_sl = None
            self.state.prev_sl = None

        # ── Classify bias from swing sequence ─────────────────────────────
        new_bias = self._classify_bias()

        # ── Track current df length for min_choch_gap check ──────────────
        self._current_df_len = len(df)

        # ── Detect BOS / CHoCH on the latest closed candle ───────────────
        latest_close = float(closes[-1])
        latest_epoch = int(epochs[-1])
        self._detect_structure_break(
            latest_close, latest_epoch, new_bias,
            opens, highs, lows, closes, epochs
        )

        self.state.bias            = new_bias
        self.state.candles_processed += 1

        self._log.info(
            "structure_updated",
            bias=BIAS_LABEL[new_bias],
            last_sh=round(self.state.last_sh.price, 4) if self.state.last_sh else None,
            last_sl=round(self.state.last_sl.price, 4) if self.state.last_sl else None,
            atr=round(self.state.current_atr, 4),
            swing_highs=len(swing_highs),
            swing_lows=len(swing_lows),
            candles=len(df),
        )

        return self.state

    def reset(self):
        """
        Clear all state. Called by main.py on reconnect before re-bootstrap.
        """
        self.state           = StructureState()
        self._current_df_len = 0
        self._log.info("structure_classifier_reset")

    # ── Bias classification ───────────────────────────────────────────────────

    def _classify_bias(self) -> int:
        """
        Section 2.2 bias rules:
          BULLISH: last_sh > prev_sh AND last_sl > prev_sl
          BEARISH: last_sh < prev_sh AND last_sl < prev_sl
          NEUTRAL: anything else (mixed, or insufficient swings)
        """
        if (self.state.last_sh is None or self.state.prev_sh is None
                or self.state.last_sl is None or self.state.prev_sl is None):
            return NEUTRAL

        sh_higher = self.state.last_sh.price > self.state.prev_sh.price
        sl_higher = self.state.last_sl.price > self.state.prev_sl.price
        sh_lower  = self.state.last_sh.price < self.state.prev_sh.price
        sl_lower  = self.state.last_sl.price < self.state.prev_sl.price

        if sh_higher and sl_higher:
            return BULLISH
        if sh_lower and sl_lower:
            return BEARISH
        return NEUTRAL

    # ── BOS / CHoCH detection ─────────────────────────────────────────────────

    def _choch_gap_ok(self) -> bool:
        """
        Return True if enough candles have elapsed since the last CHoCH.

        Prevents rapid back-to-back CHoCH events on volatile instruments.
        On R_75 5m, N=3 confirms a new swing every ~10 candles. Without this
        gate, multiple CHoCH events can fire in quick succession as each new
        swing confirmation introduces a fresh deduplication key.

        Blueprint §2.2 specifies median CHoCH gap of 30-80 candles on the
        R_75 5m development dataset. Setting min_choch_gap=30 (the default)
        guarantees the lower bound is never violated.

        Tracking is via df length (self._current_df_len), which increments by
        exactly 1 per streaming step — identical to a candle counter for the
        growing-window validation approach and live production streaming alike.
        """
        if self.min_choch_gap == 0:
            return True
        if self.state._last_choch_df_len == 0:
            return True
        return (self._current_df_len - self.state._last_choch_df_len) >= self.min_choch_gap

    def _detect_structure_break(
        self,
        close_price: float,
        close_epoch: int,
        new_bias:    int,
        opens:       np.ndarray,
        highs:       np.ndarray,
        lows:        np.ndarray,
        closes:      np.ndarray,
        epochs:      np.ndarray,
    ):
        """
        Check whether the latest candle close has broken a swing level.

        BOS:   close breaks the most recent swing point IN the direction
               of the prevailing bias — continuation.
        CHoCH: close breaks the most recent swing point OPPOSITE to the
               prevailing bias — reversal signal.

        Only fires when the previous bias was BULLISH or BEARISH.
        Does not fire from NEUTRAL — insufficient structural context.

        Deduplication (Section 2.2):
          Each confirmed swing point (identified by its epoch) may trigger
          AT MOST ONE event on the high side and one on the low side.
          Once a swing HIGH at epoch T has fired any SH-related event, it
          will not fire again until a NEW swing HIGH (different epoch) becomes
          the most recent.  Same rule applies to swing LOWs.  This prevents
          the classifier from emitting consecutive BOS/CHoCH on the same
          structural level when price consolidates above/below it for
          multiple candles — matching the blueprint's "CHoCH fires exactly
          once per structural reversal" requirement.

        Causing OB (blueprint Section 2.5 + Section 3 Step 6):
          On every confirmed break, _find_causing_ob scans the displacement
          zone for the last candle of opposing colour. Its high/low define
          the entry zone passed to the state machine in Month 5.
        """
        prev_bias = self.state.bias

        if prev_bias == NEUTRAL:
            return

        if prev_bias == BULLISH and self.state.last_sh is not None:
            # Bullish BOS: close above the most recent swing HIGH
            sh = self.state.last_sh
            if (close_price > sh.price
                    and sh.epoch != self.state._last_sh_event_epoch):
                self.state._last_sh_event_epoch = sh.epoch
                ob_h, ob_l, ob_ep = self._find_causing_ob(
                    "BULLISH", sh.index, opens, highs, lows, closes, epochs
                )
                self._record_event(
                    "BOS", "BULLISH",
                    sh.price, close_price, close_epoch, BULLISH,
                    ob_h, ob_l, ob_ep,
                )

        if prev_bias == BULLISH and self.state.last_sl is not None:
            # Bearish CHoCH from bullish bias: close below the most recent swing LOW
            sl = self.state.last_sl
            if (close_price < sl.price
                    and sl.epoch != self.state._last_sl_event_epoch
                    and self._choch_gap_ok()):
                self.state._last_sl_event_epoch  = sl.epoch
                self.state._last_choch_df_len    = self._current_df_len
                ob_h, ob_l, ob_ep = self._find_causing_ob(
                    "BEARISH", sl.index, opens, highs, lows, closes, epochs
                )
                self._record_event(
                    "CHoCH", "BEARISH",
                    sl.price, close_price, close_epoch, BEARISH,
                    ob_h, ob_l, ob_ep,
                )

        if prev_bias == BEARISH and self.state.last_sl is not None:
            # Bearish BOS: close below the most recent swing LOW
            sl = self.state.last_sl
            if (close_price < sl.price
                    and sl.epoch != self.state._last_sl_event_epoch):
                self.state._last_sl_event_epoch = sl.epoch
                ob_h, ob_l, ob_ep = self._find_causing_ob(
                    "BEARISH", sl.index, opens, highs, lows, closes, epochs
                )
                self._record_event(
                    "BOS", "BEARISH",
                    sl.price, close_price, close_epoch, BEARISH,
                    ob_h, ob_l, ob_ep,
                )

        if prev_bias == BEARISH and self.state.last_sh is not None:
            # Bullish CHoCH from bearish bias: close above the most recent swing HIGH
            sh = self.state.last_sh
            if (close_price > sh.price
                    and sh.epoch != self.state._last_sh_event_epoch
                    and self._choch_gap_ok()):
                self.state._last_sh_event_epoch  = sh.epoch
                self.state._last_choch_df_len    = self._current_df_len
                ob_h, ob_l, ob_ep = self._find_causing_ob(
                    "BULLISH", sh.index, opens, highs, lows, closes, epochs
                )
                self._record_event(
                    "CHoCH", "BULLISH",
                    sh.price, close_price, close_epoch, BULLISH,
                    ob_h, ob_l, ob_ep,
                )

    def _find_causing_ob(
        self,
        direction: str,
        swing_idx: int,
        opens:     np.ndarray,
        highs:     np.ndarray,
        lows:      np.ndarray,
        closes:    np.ndarray,
        epochs:    np.ndarray,
    ) -> tuple:
        """
        Find the Causing OB for a BOS or CHoCH event.

        Blueprint Section 2.5: the OB is the last candle of opposing colour
        immediately before the displacement move that creates the BOS or CHoCH.

        The displacement move originates AT the broken swing point. The OB is
        therefore the last opposing candle BEFORE that swing point index:

          BULLISH break -> last BEARISH candle (close < open) before swing_idx
          BEARISH break -> last BULLISH candle (close > open) before swing_idx

        This reliably finds an OB because any valid swing point is preceded by
        a pullback in the opposing direction — a swing high is always preceded
        by at least one bearish candle; a swing low by at least one bullish
        candle. The ob_epoch is always strictly less than close_epoch because
        swing_idx is always at least N candles before the current close.

        Returns (ob_high, ob_low, ob_epoch) or (None, None, None) if not found.
        """
        scan_end   = int(swing_idx) - 1  # one candle before the broken swing
        scan_start = 0

        if scan_end < scan_start:
            return None, None, None

        for i in range(scan_end, scan_start - 1, -1):
            if direction == "BULLISH" and closes[i] < opens[i]:
                return float(highs[i]), float(lows[i]), int(epochs[i])
            if direction == "BEARISH" and closes[i] > opens[i]:
                return float(highs[i]), float(lows[i]), int(epochs[i])

        return None, None, None

    def _record_event(
        self,
        event_type:   str,
        direction:    str,
        broken_price: float,
        close_price:  float,
        close_epoch:  int,
        new_bias:     int,
        ob_high:      Optional[float] = None,
        ob_low:       Optional[float] = None,
        ob_epoch:     Optional[int]   = None,
    ):
        event = StructureEvent(
            event_type=event_type,
            direction=direction,
            broken_price=broken_price,
            close_price=close_price,
            close_epoch=close_epoch,
            new_bias=new_bias,
            ob_high=ob_high,
            ob_low=ob_low,
            ob_epoch=ob_epoch,
        )
        self.state.events.append(event)

        self._log.info(
            "structure_event",
            event_type=event_type,
            direction=direction,
            broken_price=round(broken_price, 4),
            close_price=round(close_price, 4),
            close_epoch=close_epoch,
            new_bias=BIAS_LABEL[new_bias],
            ob_high=round(ob_high, 4) if ob_high is not None else None,
            ob_low=round(ob_low, 4) if ob_low is not None else None,
            ob_epoch=ob_epoch,
        )
