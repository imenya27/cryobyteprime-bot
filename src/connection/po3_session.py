"""
Project path: src/connection/po3_session.py

PO3 Session Range Calculator
=============================
Implements blueprint Section 7.2 exactly.

Tracks the Asian session range (00:00 to 04:00 UTC) in real time from
tick data. At 04:00 UTC, writes the session high and low to Redis as
po3:accumulation_high and po3:accumulation_low, and resets po3:phase
to ACCUMULATION.

Also updates 4H range on every 4H candle close per Section 7.2:
  Store the closing candle high and low as po3:h4_range_high and
  po3:h4_range_low before processing the new candle.

Processing order in on_tick() — CRITICAL for boundary correctness:
    1. Session end check FIRST (04:00 UTC).
       If active and time is 04:00, close the session immediately
       WITHOUT including the 04:00 tick price. The session covers
       00:00:00 to 03:59:59 UTC inclusive. The 04:00 tick belongs
       to the next session.
    2. Session start check (00:00 UTC).
    3. High/low update — only reached if session is active and
       it is NOT 04:00 (end check already returned above).

This ordering matches the gate's expected calculation exactly:
    df["dt"] >= session_start AND df["dt"] < session_end (04:00:00)
"""

from datetime import datetime, timezone
from typing import Optional

import structlog

log = structlog.get_logger()


class PO3SessionCalculator:
    """
    Tracks the Asian session accumulation range in real time.

    In Month 1 this runs without Redis — it logs the calculated range
    so the Month 1 gate criterion can verify it against historical data.
    Redis integration is added in Month 5 when the state machine is built.
    """

    def __init__(self, redis_client=None):
        """
        Args:
            redis_client: Optional Redis client. None during Month 1 testing.
                          Connected in Month 5 when Redis state machine is built.
        """
        self._redis = redis_client

        # Blueprint Section 7.2 tracker structure
        self._asian_session_tracker = {
            "active": False,
            "high":   None,
            "low":    None,
        }

        # Current accumulation range — updated at 04:00 UTC each day
        self.accumulation_high: Optional[float] = None
        self.accumulation_low:  Optional[float] = None

        # Current 4H range — updated on every 4H candle close
        self.h4_range_high: Optional[float] = None
        self.h4_range_low:  Optional[float] = None

        # Current phase — ACCUMULATION / MANIPULATION / DISTRIBUTION
        self.phase: str = "ACCUMULATION"

        # Completed sessions for Month 1 gate verification
        self._completed_sessions: list[dict] = []

    # ── Tick handler — Section 7.2 ────────────────────────────────────────────

    async def on_tick(self, price: float, epoch: int):
        """
        Process every incoming tick for Asian session range tracking.

        Processing order:
          1. Session END check first — close session at 04:00 without
             including the 04:00 tick price.
          2. Session START check — initialise at 00:00.
          3. High/low UPDATE — only if session is active.

        This order is non-negotiable. Moving the end-check after the
        high/low update causes the 04:00 tick price to be included in
        the session range, producing a mismatch against any expected
        calculation that uses df["dt"] < 04:00:00.
        """
        utc_time = datetime.fromtimestamp(epoch, tz=timezone.utc)
        tracker  = self._asian_session_tracker

        # ── Step 1: Session end — check BEFORE high/low update ────────────────
        # The session covers 00:00:00 to 03:59:59 UTC inclusive.
        # At 04:00:00 the session closes. The 04:00 tick is NOT included.
        if utc_time.hour == 4 and utc_time.minute == 0 and tracker["active"]:
            self.accumulation_high = tracker["high"]
            self.accumulation_low  = tracker["low"]
            self.phase = "ACCUMULATION"

            session_range = self.accumulation_high - self.accumulation_low

            log.info(
                "po3_accumulation_set",
                date=utc_time.strftime("%Y-%m-%d"),
                high=self.accumulation_high,
                low=self.accumulation_low,
                range_points=round(session_range, 4),
            )

            await self._write_to_redis()

            self._completed_sessions.append({
                "date":  utc_time.strftime("%Y-%m-%d"),
                "high":  self.accumulation_high,
                "low":   self.accumulation_low,
                "range": session_range,
            })

            tracker["active"] = False
            return  # do not process further — this tick is not part of the session

        # ── Step 2: Session start — 00:00 UTC ─────────────────────────────────
        # not tracker["active"] guards against restarting the session on
        # ticks +15s, +30s, +59s within the same 00:00 minute. All four
        # synthetic ticks from the 00:00 candle share minute=0, so without
        # this guard each one resets high/low, overwriting the true high.
        if utc_time.hour == 0 and utc_time.minute == 0 and not tracker["active"]:
            self._asian_session_tracker = {
                "active": True,
                "high":   price,
                "low":    price,
            }
            log.info(
                "po3_session_started",
                date=utc_time.strftime("%Y-%m-%d"),
                open_price=price
            )
            return

        # ── Step 3: High/low update — session active, not start/end ───────────
        if tracker["active"]:
            if price > tracker["high"]:
                tracker["high"] = price
            if price < tracker["low"]:
                tracker["low"] = price

    # ── 4H candle close handler — Section 7.2 ────────────────────────────────

    async def on_4h_candle_close(self, candle: dict):
        """
        Store the closing 4H candle high and low as the 4H range.
        Section 7.2: update BEFORE processing the new candle.

        Called by the candle handler when a 4H candle is confirmed closed.
        """
        self.h4_range_high = float(candle["high"])
        self.h4_range_low  = float(candle["low"])

        log.debug(
            "po3_h4_range_updated",
            high=self.h4_range_high,
            low=self.h4_range_low,
            epoch=candle["epoch"]
        )

        if self._redis:
            await self._redis.set("po3:h4_range_high", self.h4_range_high)
            await self._redis.set("po3:h4_range_low",  self.h4_range_low)

    # ── Phase transitions ─────────────────────────────────────────────────────

    async def set_phase(self, phase: str):
        """
        Update the PO3 phase.
        Called by the state machine when sweep or CHoCH confirms a phase change.

        Valid phases: ACCUMULATION / MANIPULATION / DISTRIBUTION
        """
        valid = {"ACCUMULATION", "MANIPULATION", "DISTRIBUTION"}
        if phase not in valid:
            log.error("invalid_po3_phase", phase=phase)
            return

        old_phase  = self.phase
        self.phase = phase

        log.info("po3_phase_changed", from_phase=old_phase, to_phase=phase)

        if self._redis:
            await self._redis.set("po3:phase", phase)

    # ── Sweep range check — Section 3 Step 6 ─────────────────────────────────

    def sweep_breaks_range(self, price: float, direction: str) -> bool:
        """
        Check if a sweep price breaks beyond the accumulation range boundary.
        Section 3 Step 6: sweep must break PO3 accumulation range to qualify.

        Args:
            price:     The sweep wick price (low for bullish, high for bearish)
            direction: 'bullish' (SSL sweep) or 'bearish' (BSL sweep)

        Returns:
            True if sweep breaks outside the range boundary.
        """
        if self.accumulation_high is None or self.accumulation_low is None:
            log.warning("po3_range_not_set_for_sweep_check")
            return False

        if direction == "bullish":
            breaks = price < self.accumulation_low
        elif direction == "bearish":
            breaks = price > self.accumulation_high
        else:
            log.error("invalid_sweep_direction", direction=direction)
            return False

        log.debug(
            "po3_sweep_range_check",
            price=price,
            direction=direction,
            accum_high=self.accumulation_high,
            accum_low=self.accumulation_low,
            breaks_range=breaks
        )

        return breaks

    # ── Redis write ───────────────────────────────────────────────────────────

    async def _write_to_redis(self):
        """Write accumulation range and phase to Redis. Month 5+ only."""
        if not self._redis:
            return
        await self._redis.set("po3:accumulation_high", self.accumulation_high)
        await self._redis.set("po3:accumulation_low",  self.accumulation_low)
        await self._redis.set("po3:phase",             self.phase)

    # ── Status and gate verification ──────────────────────────────────────────

    def get_completed_sessions(self) -> list[dict]:
        """
        Return list of completed sessions for Month 1 gate verification.
        Each entry: {date, high, low, range}
        """
        return self._completed_sessions

    def log_status(self):
        """Log current PO3 state."""
        log.info(
            "po3_status",
            phase=self.phase,
            accum_high=self.accumulation_high,
            accum_low=self.accumulation_low,
            h4_high=self.h4_range_high,
            h4_low=self.h4_range_low,
            session_active=self._asian_session_tracker["active"],
            completed_sessions=len(self._completed_sessions)
        )
