"""
Project path: tests/month2_gate_validation.py

Month 2 Gate Validation
========================
Validates all Month 2 completion criteria before Month 3 begins.

Month 2 scope (blueprint Section 12):
  Historical bootstrap sequence, multi-timeframe synchronisation with
  asyncio locks, data integrity validation, reconnection with re-bootstrap.

Gate criteria:
  1. All 6 integrity checks pass on dev dataset (all 5 timeframes)
  2. All 6 integrity checks pass on final dataset (4h, 1h, 15m, 5m)
  3. Integrity check correctly detects synthetic data corruption
  4. CandleHandler.reset() clears all state cleanly
  5. Analysis locks exist for all 5 timeframes and are asyncio.Lock instances
  6. on_reconnect callback is accepted by DerivClient

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month2_gate_validation.py
"""

import asyncio
import sys
import os
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime, timezone

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.data.integrity import (
    validate_candle_data,
    has_critical_issues,
    format_issues,
    CRITICAL,
    WARNING,
)
from src.connection.candle_handler import CandleHandler, MTF_PRIORITY, GRAN_TO_LABEL

# ── Timeframe config ──────────────────────────────────────────────────────────

TIMEFRAME_CONFIG = {
    "4h":  {"granularity": 14400, "file": "4h.csv"},
    "1h":  {"granularity": 3600,  "file": "1h.csv"},
    "15m": {"granularity": 900,   "file": "15m.csv"},
    "5m":  {"granularity": 300,   "file": "5m.csv"},
    "1m":  {"granularity": 60,    "file": "1m.csv"},
}

# Final dataset does not include 1m
FINAL_TIMEFRAMES = ["4h", "1h", "15m", "5m"]


# ── Helper ────────────────────────────────────────────────────────────────────

def load_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def make_dummy_candle_closed():
    async def _noop(label, candle):
        pass
    return _noop


# ── Gate 1 — Integrity checks pass on dev dataset ────────────────────────────

def gate_1_dev_dataset_integrity() -> bool:
    """All 6 integrity checks pass on all 5 dev timeframes."""
    print("\nGate 1: Dev dataset integrity")

    dev_path = Path("data/dev")
    passed = True

    for tf, cfg in TIMEFRAME_CONFIG.items():
        csv_path = dev_path / cfg["file"]
        if not csv_path.exists():
            print(f"  FAIL  {tf}: file not found at {csv_path}")
            passed = False
            continue

        df     = load_csv(csv_path)
        issues = validate_candle_data(df, cfg["granularity"])

        critical = [i for i in issues if i["severity"] == CRITICAL]
        warnings = [i for i in issues if i["severity"] == WARNING]

        if critical:
            print(f"  FAIL  {tf}: {len(critical)} critical issue(s)")
            for i in critical:
                print(f"         {i['check']}: {i['description']}")
            passed = False
        else:
            warn_str = f"  ({len(warnings)} warning(s))" if warnings else ""
            print(f"  PASS  {tf}: {len(df)} rows, 0 critical issues{warn_str}")
            for w in warnings:
                print(f"         [WARNING] {w['check']}: {w['description']}")

    return passed


# ── Gate 2 — Integrity checks pass on final dataset ──────────────────────────

def gate_2_final_dataset_integrity() -> bool:
    """All 6 integrity checks pass on all final dataset timeframes."""
    print("\nGate 2: Final dataset integrity")

    final_path = Path("data/final")
    passed = True

    for tf in FINAL_TIMEFRAMES:
        cfg      = TIMEFRAME_CONFIG[tf]
        csv_path = final_path / cfg["file"]

        if not csv_path.exists():
            print(f"  FAIL  {tf}: file not found at {csv_path}")
            passed = False
            continue

        df     = load_csv(csv_path)
        issues = validate_candle_data(df, cfg["granularity"])

        critical = [i for i in issues if i["severity"] == CRITICAL]
        warnings = [i for i in issues if i["severity"] == WARNING]

        if critical:
            print(f"  FAIL  {tf}: {len(critical)} critical issue(s)")
            for i in critical:
                print(f"         {i['check']}: {i['description']}")
            passed = False
        else:
            warn_str = f"  ({len(warnings)} warning(s))" if warnings else ""
            print(f"  PASS  {tf}: {len(df)} rows, 0 critical issues{warn_str}")
            for w in warnings:
                print(f"         [WARNING] {w['check']}: {w['description']}")

    return passed


# ── Gate 3 — Integrity correctly detects synthetic corruption ─────────────────

def gate_3_corruption_detection() -> bool:
    """
    Integrity module correctly identifies each of the 6 failure types
    when injected into a synthetic clean dataset.
    """
    print("\nGate 3: Corruption detection accuracy")

    # Build a clean synthetic 5m DataFrame — 300 rows
    gran = 300
    base_epoch = 1_770_000_000
    n = 300
    epochs = [base_epoch + i * gran for i in range(n)]
    opens  = [34000.0 + i * 0.5 for i in range(n)]
    highs  = [o + 50.0 for o in opens]
    lows   = [o - 50.0 for o in opens]
    closes = [o + 10.0 for o in opens]

    def clean_df():
        return pd.DataFrame({
            "epoch": epochs,
            "open":  opens,
            "high":  highs,
            "low":   lows,
            "close": closes,
        })

    results = {}

    # Check 1: time gap warning
    df = clean_df()
    df.at[50, "epoch"] = df.at[50, "epoch"] + gran * 10  # 10x gap
    issues = validate_candle_data(df, gran)
    results["1_time_gaps"] = any(i["check"] == "1_time_gaps" for i in issues)

    # Check 2: high < low critical
    df = clean_df()
    df.at[10, "high"] = df.at[10, "low"] - 1
    issues = validate_candle_data(df, gran)
    results["2_high_less_than_low"] = any(
        i["check"] == "2_high_less_than_low" and i["severity"] == CRITICAL
        for i in issues
    )

    # Check 3: open outside range critical
    df = clean_df()
    df.at[20, "open"] = df.at[20, "high"] + 100
    issues = validate_candle_data(df, gran)
    results["3_open_close_outside_range"] = any(
        i["check"] == "3_open_close_outside_range" and i["severity"] == CRITICAL
        for i in issues
    )

    # Check 4: zero price critical
    df = clean_df()
    df.at[30, "close"] = 0.0
    issues = validate_candle_data(df, gran)
    results["4_zero_or_negative_prices"] = any(
        i["check"] == "4_zero_or_negative_prices" and i["severity"] == CRITICAL
        for i in issues
    )

    # Check 5: duplicate epoch critical
    df = clean_df()
    df.at[40, "epoch"] = df.at[39, "epoch"]
    issues = validate_candle_data(df, gran)
    results["5_duplicate_epochs"] = any(
        i["check"] == "5_duplicate_epochs" and i["severity"] == CRITICAL
        for i in issues
    )

    # Check 6: non-monotonic epoch critical
    df = clean_df()
    df.at[60, "epoch"] = df.at[58, "epoch"] - 1  # goes backwards
    issues = validate_candle_data(df, gran)
    results["6_non_monotonic_epochs"] = any(
        i["check"] == "6_non_monotonic_epochs" and i["severity"] == CRITICAL
        for i in issues
    )

    # Also verify clean df produces zero issues
    clean_issues = validate_candle_data(clean_df(), gran)
    results["clean_df_zero_issues"] = len(clean_issues) == 0

    passed = True
    for check, result in results.items():
        status = "PASS" if result else "FAIL"
        if not result:
            passed = False
        print(f"  {status}  {check}")

    return passed


# ── Gate 4 — CandleHandler.reset() clears all state ──────────────────────────

async def gate_4_candle_handler_reset() -> bool:
    """CandleHandler.reset() clears all internal state correctly."""
    print("\nGate 4: CandleHandler.reset()")

    handler = CandleHandler(on_candle_closed=make_dummy_candle_closed())

    # Simulate loaded state
    gran = 300
    base = 1_770_000_000
    candles = [
        {"epoch": base + i * gran, "open": 34000.0, "high": 34100.0,
         "low": 33900.0, "close": 34050.0}
        for i in range(20)
    ]
    await handler.handle_historical_batch(candles, gran)

    # Verify state is populated
    pre_boot = handler._bootstrapped.get("5m")
    pre_df   = handler.get_dataframe("5m")

    if not pre_boot or pre_df is None:
        print("  FAIL  Bootstrap did not populate handler state")
        return False

    # Reset
    handler.reset()

    passed = True

    checks = {
        "all bootstrapped=False":    not any(handler._bootstrapped.values()),
        "all last_bucket=None":      all(v is None for v in handler._last_bucket.values()),
        "all forming=None":          all(v is None for v in handler._forming.values()),
        "all dataframes=None":       all(v is None for v in handler._dataframes.values()),
        "all closed_counts=0":       all(v == 0 for v in handler._closed_counts.values()),
        "all forming_updates=0":     all(v == 0 for v in handler._forming_updates.values()),
        "pending_closes empty":      len(handler._pending_closes) == 0,
        "drain_task is None":        handler._drain_task is None,
    }

    for desc, ok in checks.items():
        status = "PASS" if ok else "FAIL"
        if not ok:
            passed = False
        print(f"  {status}  {desc}")

    return passed


# ── Gate 5 — Analysis locks exist for all timeframes ─────────────────────────

async def gate_5_analysis_locks() -> bool:
    """asyncio.Lock exists for each of the 5 timeframes."""
    print("\nGate 5: Analysis locks")

    handler = CandleHandler(on_candle_closed=make_dummy_candle_closed())
    passed  = True

    for tf in MTF_PRIORITY:
        lock = handler.get_analysis_lock(tf)
        is_lock    = isinstance(lock, asyncio.Lock)
        not_locked = not lock.locked()

        if not is_lock:
            print(f"  FAIL  {tf}: not an asyncio.Lock")
            passed = False
        elif not not_locked:
            print(f"  FAIL  {tf}: lock is already acquired at init")
            passed = False
        else:
            # Verify acquire/release works
            await lock.acquire()
            locked_ok = lock.locked()
            lock.release()
            released_ok = not lock.locked()

            if locked_ok and released_ok:
                print(f"  PASS  {tf}: asyncio.Lock acquire/release correct")
            else:
                print(f"  FAIL  {tf}: lock acquire/release malfunction")
                passed = False

    return passed


# ── Gate 6 — DerivClient accepts on_reconnect ─────────────────────────────────

def gate_6_deriv_client_reconnect_param() -> bool:
    """DerivClient.__init__ accepts on_reconnect optional parameter."""
    print("\nGate 6: DerivClient on_reconnect parameter")

    try:
        from src.connection.deriv_client import DerivClient

        config = {
            "account":  {"type": "demo", "app_id": "1089"},
            "risk":     {},
            "strategy": {},
            "candles":  {"4h": 200, "1h": 300, "15m": 300, "5m": 300, "1m": 100},
        }

        async def noop(*a): pass

        # Should construct without error
        client = DerivClient(
            config=config,
            on_tick=noop,
            on_candle=noop,
            on_candle_historical_batch=noop,
            on_reconnect=noop,
        )

        has_attr   = hasattr(client, "on_reconnect")
        is_correct = client.on_reconnect is noop
        has_flag   = hasattr(client, "_is_first_connect")

        checks = {
            "on_reconnect attribute exists":    has_attr,
            "on_reconnect stores callable":     is_correct,
            "_is_first_connect flag exists":    has_flag,
        }

        passed = True
        for desc, ok in checks.items():
            status = "PASS" if ok else "FAIL"
            if not ok:
                passed = False
            print(f"  {status}  {desc}")

        # Also verify None is accepted (optional parameter)
        client2 = DerivClient(
            config=config,
            on_tick=noop,
            on_candle=noop,
            on_candle_historical_batch=noop,
        )
        no_reconnect_ok = client2.on_reconnect is None
        status = "PASS" if no_reconnect_ok else "FAIL"
        if not no_reconnect_ok:
            passed = False
        print(f"  {status}  on_reconnect=None accepted (optional)")

        return passed

    except Exception as e:
        print(f"  FAIL  Exception during DerivClient construction: {e}")
        return False


# ── Runner ────────────────────────────────────────────────────────────────────

async def run_all_gates():
    print("=" * 60)
    print("Month 2 Gate Validation")
    print("=" * 60)

    results = {}

    results["gate_1_dev_integrity"]        = gate_1_dev_dataset_integrity()
    results["gate_2_final_integrity"]      = gate_2_final_dataset_integrity()
    results["gate_3_corruption_detection"] = gate_3_corruption_detection()
    results["gate_4_handler_reset"]        = await gate_4_candle_handler_reset()
    results["gate_5_analysis_locks"]       = await gate_5_analysis_locks()
    results["gate_6_reconnect_param"]      = gate_6_deriv_client_reconnect_param()

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)

    all_passed = True
    for name, result in results.items():
        status = "PASS" if result else "FAIL"
        if not result:
            all_passed = False
        print(f"  {status}  {name}")

    print()
    if all_passed:
        print("Month 2 gate: ALL PASSED — ready for Month 3")
    else:
        failed = [n for n, r in results.items() if not r]
        print(f"Month 2 gate: FAILED — {len(failed)} criterion/criteria not met")
        print("Fix failing gates before proceeding to Month 3.")

    return all_passed


if __name__ == "__main__":
    passed = asyncio.run(run_all_gates())
    sys.exit(0 if passed else 1)
