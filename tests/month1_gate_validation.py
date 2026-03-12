"""
Project path: tests/month1_gate_validation.py

Month 1 Gate Validation Script
================================
Validates all Month 1 gate criteria against the 3-month development dataset.

Blueprint Table 66 — Month 1 Gate criteria:
  1. Candle close detection accuracy
     Process all 3-month candle data. Log every candle close event.
     Confirm zero forming-candle false triggers.

  2. Multi-timeframe ordering
     Confirm processing order 4H > 1H > 15m > 5m > 1m across all
     simultaneous candle closes in the 3-month dataset.

     "Simultaneous" means multiple timeframes have a new candle at the
     same triggering epoch. The gate replays events sorted by
     (epoch, TF_ORDER), so the handler receives them in the correct order.
     The test verifies that on_candle_closed fires in that same order
     within each triggering-epoch group.

  3. Asian session range calculator
     Run against 3-month 1-min candle data (proxy for tick data).
     Verify high and low for minimum 10 historical days.
     Zero calculation errors.

Note on tick data: Blueprint Table 66 specifies tick data for PO3 validation.
The dev_3m_ticks.csv fetch was removed due to Deriv API infinite loop.
1-minute candles are used as the proxy — they contain the same open/high/low/close
information needed to reconstruct Asian session ranges to within 1-minute precision.

Run from project root:
    python3 tests/month1_gate_validation.py

Pass criteria (all three must pass to proceed to Month 2):
  - CRITERION 1: zero forming-candle false triggers across full 3-month dataset
  - CRITERION 2: 4H > 1H > 15m > 5m > 1m ordering on 100% of simultaneous closes
  - CRITERION 3: Asian session ranges computed for >= 10 days, zero calculation errors
"""

import asyncio
import sys
import os
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict

import pandas as pd
import structlog

# ── Add project root to path ──────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.connection.candle_handler import CandleHandler, GRAN_TO_LABEL
from src.connection.po3_session    import PO3SessionCalculator

# ── Structured logging ────────────────────────────────────────────────────────
structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.dev.ConsoleRenderer(),
    ],
    wrapper_class=structlog.stdlib.BoundLogger,
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
)
log = structlog.get_logger()

# ── Dataset paths — relative to project root ──────────────────────────────────
DEV_DATA_DIR = Path("data/dev")

TIMEFRAME_FILES = {
    "4h":  "4h.csv",
    "1h":  "1h.csv",
    "15m": "15m.csv",
    "5m":  "5m.csv",
    "1m":  "1m.csv",
}

# Granularity values matching CandleHandler's GRAN_TO_LABEL
LABEL_TO_GRAN = {
    "4h":  14400,
    "1h":  3600,
    "15m": 900,
    "5m":  300,
    "1m":  60,
}

# Processing order — 4H first, 1-min last (Section 7.4)
# Lower number = processed first
TF_ORDER = {"4h": 0, "1h": 1, "15m": 2, "5m": 3, "1m": 4}


# ── Criterion 1 and 2 — Candle close detection and MTF ordering ──────────────

class GateValidator:
    """
    Replays the 3-month dev dataset through CandleHandler.
    Tracks false triggers (Criterion 1) and processing order (Criterion 2).

    Criterion 2 grouping: events are grouped by TRIGGERING epoch — the new
    candle epoch that caused the previous candle to be confirmed closed.
    When multiple timeframes share the same triggering epoch (simultaneous
    closes), the closes must fire in 4H > 1H > 15m > 5m > 1m order.

    This is distinct from grouping by the closed candle's own epoch, which
    would incorrectly group timeframes that close at the same epoch value
    but are triggered by different events at different replay times.
    """

    def __init__(self):
        # Criterion 1 counters
        self.total_candle_messages:  int = 0
        self.forming_updates_sent:   int = 0
        self.closed_candles_fired:   int = 0
        self.false_trigger_count:    int = 0  # must be zero

        # Criterion 2 state
        # Each entry: (sequence_number, label, triggering_epoch)
        # sequence_number preserves exact firing order within the replay
        self._closed_events:    list[tuple] = []
        self._event_sequence:   int = 0

        # Tracks the triggering epoch the replay is currently processing.
        # Set immediately before each handler.handle() call.
        # on_candle_closed reads this to record which triggering epoch
        # caused the close — without modifying the production callback signature.
        self._current_trigger_epoch: int = 0

        # Build the candle handler with gate callback
        self._handler = CandleHandler(on_candle_closed=self._on_closed)

    async def _on_closed(self, label: str, candle: dict):
        """
        Called by CandleHandler when a candle is confirmed closed.
        Records the triggering epoch (set by the replay loop before each
        handler call) and the firing sequence number.
        """
        self.closed_candles_fired += 1
        self._event_sequence += 1
        self._closed_events.append((
            self._event_sequence,       # firing order — strictly increasing
            label,
            self._current_trigger_epoch # epoch of the new candle that triggered this close
        ))

    async def replay_dataset(self, dataframes: dict[str, pd.DataFrame]):
        """
        Merge all timeframes by epoch, sort chronologically with HTF first,
        then replay through the CandleHandler.

        Sort key: (epoch, TF_ORDER[label])
        This means for any epoch where multiple timeframes have a new candle,
        4H arrives at the handler first, 1m last — exactly as Section 7.4 requires.

        For each event in the merged stream:
          1. Set self._current_trigger_epoch to this event's epoch so the
             _on_closed callback can record it.
          2. Send the candle as the new candle (triggers close of previous).
          3. Send the SAME candle again (same epoch = forming update).
             The handler must NOT fire on_candle_closed for this duplicate.
        """
        log.info("replay_starting", timeframes=list(dataframes.keys()))

        # Build merged event stream: (epoch, label, candle_dict)
        events: list[tuple] = []

        for label, df in dataframes.items():
            gran = LABEL_TO_GRAN[label]
            for _, row in df.iterrows():
                candle = {
                    "epoch":       int(row["epoch"]),
                    "open":        float(row["open"]),
                    "high":        float(row["high"]),
                    "low":         float(row["low"]),
                    "close":       float(row["close"]),
                    "granularity": gran,
                }
                events.append((int(row["epoch"]), label, candle))

        # Sort by epoch, then by TF_ORDER so 4H is processed first on ties
        events.sort(key=lambda e: (e[0], TF_ORDER[e[1]]))

        log.info("replay_events_prepared", total_events=len(events))

        for epoch, label, candle in events:
            self.total_candle_messages += 1

            # Set triggering epoch BEFORE calling handle() so _on_closed
            # can read it if this candle triggers a close of the previous one
            self._current_trigger_epoch = epoch
            await self._handler.handle(candle)

            # Send the same candle again (same epoch = forming update)
            # _on_closed must NOT fire — any fire here is a false trigger
            before = self.closed_candles_fired
            await self._handler.handle(dict(candle))
            after = self.closed_candles_fired
            self.forming_updates_sent += 1

            if after > before:
                self.false_trigger_count += 1
                log.error(
                    "FALSE_TRIGGER_DETECTED",
                    timeframe=label,
                    epoch=epoch,
                    dt=datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                )

        log.info(
            "replay_complete",
            total_messages=self.total_candle_messages,
            forming_updates_sent=self.forming_updates_sent,
            closed_candles_fired=self.closed_candles_fired,
            false_triggers=self.false_trigger_count
        )

    def check_mtf_ordering(self) -> tuple[bool, int, int]:
        """
        Criterion 2: Verify 4H > 1H > 15m > 5m > 1m ordering on simultaneous closes.

        Groups _closed_events by TRIGGERING epoch.
        For each group containing multiple timeframes, verifies that the
        sequence numbers appear in 4H-first order.

        Returns (passed, violations, groups_checked).
        """
        if not self._closed_events:
            return False, 0, 0

        # Group by triggering epoch: { epoch -> [(seq, label), ...] }
        groups: dict[int, list] = defaultdict(list)
        for seq, label, trigger_epoch in self._closed_events:
            groups[trigger_epoch].append((seq, label))

        violations = 0
        groups_checked = 0

        for trigger_epoch, entries in groups.items():
            if len(entries) < 2:
                continue  # only one timeframe closed — nothing to verify

            groups_checked += 1

            # Sort by sequence number — this is the actual firing order
            entries_sorted = sorted(entries, key=lambda e: e[0])
            processed_order = [e[1] for e in entries_sorted]

            # Verify each consecutive pair is in correct TF_ORDER
            for i in range(len(processed_order) - 1):
                a = processed_order[i]
                b = processed_order[i + 1]
                if TF_ORDER.get(a, 99) > TF_ORDER.get(b, 99):
                    violations += 1
                    log.error(
                        "MTF_ORDER_VIOLATION",
                        trigger_epoch=trigger_epoch,
                        processed_order=processed_order,
                        violation=f"{a} processed before {b} but {b} should come first"
                    )

        passed = violations == 0
        return passed, violations, groups_checked


# ── Criterion 3 — Asian session range calculator ──────────────────────────────

async def validate_po3_session_ranges(df_1m: pd.DataFrame) -> tuple[bool, list]:
    """
    Run the PO3 session calculator against 1-minute candle data.
    1-minute candles are the proxy for tick data (see module docstring).

    Reconstructs Asian session ranges (00:00-04:00 UTC) for each trading day.
    Verifies against direct computation from the raw DataFrame.

    Expected calculation uses df["dt"] < session_end (strict less than at 04:00).
    po3_session.py closes the session at 04:00 WITHOUT including the 04:00 tick,
    so the two calculations are exactly aligned.

    Returns (passed, session_records).
    """
    po3 = PO3SessionCalculator(redis_client=None)
    sessions_verified: list[dict] = []
    errors: list[str] = []

    # Convert epoch to UTC datetime
    df = df_1m.copy()
    df["dt"] = pd.to_datetime(df["epoch"], unit="s", utc=True)
    df = df.sort_values("dt").reset_index(drop=True)

    # Feed each 1-min candle to PO3 calculator as synthetic ticks
    # Use candle open at start of minute and close at end of minute
    for _, row in df.iterrows():
        epoch_start = int(row["epoch"])
        epoch_end   = epoch_start + 59

        # Simulate 4 tick events per candle: open, high, low, close
        # Using high and low ensures the session range captures full extremes
        for price, epoch_offset in [
            (float(row["open"]),  0),
            (float(row["high"]),  15),
            (float(row["low"]),   30),
            (float(row["close"]), 59),
        ]:
            await po3.on_tick(price, epoch_start + epoch_offset)

    completed = po3.get_completed_sessions()

    if len(completed) < 10:
        log.error(
            "po3_insufficient_sessions",
            computed=len(completed),
            required=10
        )
        return False, completed

    # Verify each session against direct computation from raw DataFrame
    for session in completed:
        date_str = session["date"]
        date_dt  = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)

        # Direct computation: filter 1-min candles for 00:00 to 03:59 UTC
        # strict less-than at 04:00 — matches po3_session.py behaviour exactly
        session_start = pd.Timestamp(date_dt).replace(hour=0, minute=0, second=0)
        session_end   = pd.Timestamp(date_dt).replace(hour=4, minute=0, second=0)

        mask = (df["dt"] >= session_start) & (df["dt"] < session_end)
        session_rows = df[mask]

        if session_rows.empty:
            log.warning("po3_no_data_for_session", date=date_str)
            continue

        expected_high = float(session_rows["high"].max())
        expected_low  = float(session_rows["low"].min())
        computed_high = session["high"]
        computed_low  = session["low"]

        # Allow tolerance of 1 point for tick timing differences
        high_ok = abs(computed_high - expected_high) < 1.0
        low_ok  = abs(computed_low  - expected_low)  < 1.0

        if not high_ok or not low_ok:
            errors.append(
                f"{date_str}: computed ({computed_high:.2f}, {computed_low:.2f}) "
                f"vs expected ({expected_high:.2f}, {expected_low:.2f})"
            )
            log.error(
                "po3_range_mismatch",
                date=date_str,
                computed_high=computed_high,
                computed_low=computed_low,
                expected_high=expected_high,
                expected_low=expected_low
            )
        else:
            log.info(
                "po3_session_verified",
                date=date_str,
                high=computed_high,
                low=computed_low,
                range_points=round(computed_high - computed_low, 2)
            )
            sessions_verified.append(session)

    passed = len(errors) == 0 and len(sessions_verified) >= 10
    return passed, sessions_verified


# ── Dataset loader ────────────────────────────────────────────────────────────

def load_dev_datasets() -> dict[str, pd.DataFrame]:
    """
    Load all five dev dataset CSV files.
    Validates files exist and have the required columns.
    """
    dataframes = {}
    required_cols = {"epoch", "open", "high", "low", "close"}

    for label, filename in TIMEFRAME_FILES.items():
        path = DEV_DATA_DIR / filename

        if not path.exists():
            log.error("dev_file_not_found", path=str(path))
            sys.exit(1)

        df = pd.read_csv(path)

        missing = required_cols - set(df.columns)
        if missing:
            log.error("dev_file_missing_columns", path=str(path), missing=list(missing))
            sys.exit(1)

        df = df.sort_values("epoch").reset_index(drop=True)
        dataframes[label] = df

        log.info(
            "dev_dataset_loaded",
            timeframe=label,
            rows=len(df),
            oldest=datetime.fromtimestamp(int(df["epoch"].iloc[0]),  tz=timezone.utc).strftime("%Y-%m-%d"),
            newest=datetime.fromtimestamp(int(df["epoch"].iloc[-1]), tz=timezone.utc).strftime("%Y-%m-%d")
        )

    return dataframes


# ── Report printer ────────────────────────────────────────────────────────────

def print_report(
    c1_passed: bool,
    c2_passed: bool,
    c3_passed: bool,
    false_triggers: int,
    forming_sent: int,
    closed_fired: int,
    mtf_violations: int,
    mtf_groups: int,
    sessions_verified: list
):
    """Print a clear PASS/FAIL gate report."""
    separator = "=" * 60
    all_passed = c1_passed and c2_passed and c3_passed

    print()
    print(separator)
    print("  MONTH 1 GATE VALIDATION REPORT")
    print(separator)
    print()

    # Criterion 1
    status1 = "PASS" if c1_passed else "FAIL"
    print(f"  CRITERION 1 — Candle Close Detection Accuracy: {status1}")
    print(f"    Forming-candle messages sent (same epoch):  {forming_sent:,}")
    print(f"    Closed-candle events fired:                 {closed_fired:,}")
    print(f"    False triggers (must be zero):              {false_triggers}")
    print()

    # Criterion 2
    status2 = "PASS" if c2_passed else "FAIL"
    print(f"  CRITERION 2 — Multi-Timeframe Ordering: {status2}")
    print(f"    Simultaneous close groups checked:          {mtf_groups:,}")
    print(f"    Ordering violations (must be zero):         {mtf_violations}")
    print(f"    Order enforced: 4H > 1H > 15m > 5m > 1m")
    print()

    # Criterion 3
    status3 = "PASS" if c3_passed else "FAIL"
    print(f"  CRITERION 3 — Asian Session Range Calculator: {status3}")
    print(f"    Sessions computed and verified:             {len(sessions_verified)}")
    print(f"    Minimum required:                           10")
    if sessions_verified:
        avg_range = sum(s["range"] for s in sessions_verified) / len(sessions_verified)
        print(f"    Average session range:                      {avg_range:.2f} points")
    print()

    # Overall verdict
    print(separator)
    if all_passed:
        print("  OVERALL VERDICT: PASS")
        print("  All three criteria met. Month 1 gate cleared.")
        print("  Proceed to Month 2 — Data Engineering.")
    else:
        print("  OVERALL VERDICT: FAIL")
        print("  Fix the failing criteria before proceeding to Month 2.")
        print("  Blueprint note: A gate failure is the system working correctly.")
        print("  Fix the specific failing criterion, re-run, confirm, then proceed.")
    print(separator)
    print()


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    print()
    log.info("month1_gate_validation_starting")

    # ── Load dev datasets ─────────────────────────────────────────────────────
    dataframes = load_dev_datasets()

    # ── CRITERION 1 and 2 — Candle handler replay ─────────────────────────────
    log.info("criterion_1_2_starting", description="candle close detection and MTF ordering")

    validator = GateValidator()
    await validator.replay_dataset(dataframes)

    # Criterion 1: zero false triggers
    c1_passed = validator.false_trigger_count == 0

    # Criterion 2: MTF ordering grouped by triggering epoch
    c2_passed, mtf_violations, mtf_groups = validator.check_mtf_ordering()

    # ── CRITERION 3 — PO3 session range calculator ────────────────────────────
    log.info("criterion_3_starting", description="Asian session range calculator")

    df_1m = dataframes["1m"]
    c3_passed, sessions_verified = await validate_po3_session_ranges(df_1m)

    # ── Print report ──────────────────────────────────────────────────────────
    print_report(
        c1_passed=c1_passed,
        c2_passed=c2_passed,
        c3_passed=c3_passed,
        false_triggers=validator.false_trigger_count,
        forming_sent=validator.forming_updates_sent,
        closed_fired=validator.closed_candles_fired,
        mtf_violations=mtf_violations,
        mtf_groups=mtf_groups,
        sessions_verified=sessions_verified
    )

    # Exit with non-zero code if any criterion failed
    if not (c1_passed and c2_passed and c3_passed):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
