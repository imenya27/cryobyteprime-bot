"""
Project path: tests/unit/test_po3.py

Unit Tests — PO3 Manipulation Phase Classification
====================================================
Blueprint Section 2.2 (PO3) and Section 2.4 — Month 4: Strategy Engine v2

Tests the PO3 manipulation detection from src/detection/liquidity.py:
  check_po3_manipulation()

Blueprint rule (Section 2.2 / 2.4):
  The sweep wick must penetrate BEYOND the PO3 accumulation range boundary.
  A sweep that stays inside the range is NOT a Manipulation leg — it is
  range noise. Reject it.

  Accumulation range:
    Daily PO3: Asian session high/low (00:00–04:00 GMT) — stored in Redis
    4H PO3:    Prior 4H candle high/low — stored in Redis

  Manipulation trigger (bullish):
    sweep_wick_extreme < accum_low   → wick went BELOW the range boundary
  Manipulation trigger (bearish):
    sweep_wick_extreme > accum_high  → wick went ABOVE the range boundary

Also tests check_liquidity_sweep() for the sweep confirmation rule.

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/unit/test_po3.py
"""

import sys
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.liquidity import check_po3_manipulation, check_liquidity_sweep
from src.detection.warmup import warmup_detection_layer

warmup_detection_layer()

passed = failed = 0


def check(name: str, result, expected):
    global passed, failed
    if result == expected:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL  {name}")
        print(f"        expected={expected}  got={result}")


# ══════════════════════════════════════════════════════════════════════════════
# check_po3_manipulation() tests
# ══════════════════════════════════════════════════════════════════════════════

# ── Test 1: Bullish — wick broke below accumulation low → MANIPULATION ────────
result = check_po3_manipulation(
    sweep_wick_extreme=0.88,   # wick went to 0.88
    direction=np.int8(1),
    accum_high=1.20,
    accum_low=0.90,            # wick is BELOW accum_low → genuine Manipulation
)
check("bullish: wick below accum_low → confirmed Manipulation", result, True)

# ── Test 2: Bullish — wick inside range → NOT Manipulation (range noise) ──────
result = check_po3_manipulation(
    sweep_wick_extreme=0.92,   # wick stayed INSIDE the range (>= 0.90)
    direction=np.int8(1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bullish: wick inside range → NOT Manipulation (range noise)", result, False)

# ── Test 3: Bullish — wick exactly at accum_low → NOT Manipulation (strict <) ─
result = check_po3_manipulation(
    sweep_wick_extreme=0.90,   # exactly at boundary — must be strictly BELOW
    direction=np.int8(1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bullish: wick exactly at accum_low → NOT Manipulation (strict <)", result, False)

# ── Test 4: Bearish — wick broke above accumulation high → MANIPULATION ────────
result = check_po3_manipulation(
    sweep_wick_extreme=1.25,   # wick went to 1.25
    direction=np.int8(-1),
    accum_high=1.20,           # wick is ABOVE accum_high → genuine Manipulation
    accum_low=0.90,
)
check("bearish: wick above accum_high → confirmed Manipulation", result, True)

# ── Test 5: Bearish — wick inside range → NOT Manipulation ────────────────────
result = check_po3_manipulation(
    sweep_wick_extreme=1.18,   # wick stayed INSIDE the range (<= 1.20)
    direction=np.int8(-1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bearish: wick inside range → NOT Manipulation", result, False)

# ── Test 6: Bearish — wick exactly at accum_high → NOT Manipulation (strict >) ─
result = check_po3_manipulation(
    sweep_wick_extreme=1.20,   # exactly at boundary — must be strictly ABOVE
    direction=np.int8(-1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bearish: wick exactly at accum_high → NOT Manipulation (strict >)", result, False)

# ── Test 7: Bullish — large penetration far below boundary → MANIPULATION ─────
result = check_po3_manipulation(
    sweep_wick_extreme=0.50,   # extreme sweep far below
    direction=np.int8(1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bullish: extreme wick far below → confirmed Manipulation", result, True)

# ── Test 8: Bearish — small penetration just above boundary → MANIPULATION ────
result = check_po3_manipulation(
    sweep_wick_extreme=1.201,  # just 0.001 above accum_high
    direction=np.int8(-1),
    accum_high=1.20,
    accum_low=0.90,
)
check("bearish: wick 0.001 above accum_high → confirmed Manipulation", result, True)


# ══════════════════════════════════════════════════════════════════════════════
# check_liquidity_sweep() tests
# ══════════════════════════════════════════════════════════════════════════════

# ── Test 9: Bullish sweep — wick below level + same-candle close back above ───
# Level = 1.00, min_wick = 3.0 pts, ATR = 10.0 (half_atr = 5.0, threshold = 3.0)
highs  = np.array([1.05], dtype=np.float64)
lows   = np.array([0.95], dtype=np.float64)   # wick = 1.00 - 0.95 = 0.05 pts (raw)
closes = np.array([1.02], dtype=np.float64)   # closes above level

# Using price=1.0, wick penetration = 1.0 - 0.95 = 0.05 pts
# BUT min_wick=0.03 and atr=0.10 → threshold = min(0.03, 0.05) = 0.03
# penetration 0.05 >= threshold 0.03 AND close 1.02 > level 1.00 → CONFIRMED
result = check_liquidity_sweep(
    highs, lows, closes,
    level=1.00,
    direction=np.int8(1),
    min_wick=0.03,
    atr=0.10,
    check_candles=2,
)
check("bullish sweep: wick + same-candle close-back → confirmed", result, True)

# ── Test 10: Bullish sweep — wick insufficient → NOT confirmed ────────────────
highs2  = np.array([1.05], dtype=np.float64)
lows2   = np.array([0.999], dtype=np.float64)  # wick = 0.001 pts < threshold
closes2 = np.array([1.02],  dtype=np.float64)

result = check_liquidity_sweep(
    highs2, lows2, closes2,
    level=1.00,
    direction=np.int8(1),
    min_wick=0.03,
    atr=0.10,
    check_candles=2,
)
check("bullish sweep: wick too small → NOT confirmed", result, False)

# ── Test 11: Bullish sweep — wick ok but no close-back → NOT confirmed ────────
highs3  = np.array([1.05, 1.06, 1.07], dtype=np.float64)
lows3   = np.array([0.95, 0.96, 0.97], dtype=np.float64)  # wick ok
closes3 = np.array([0.98, 0.99, 0.98], dtype=np.float64)  # never closes above 1.00

result = check_liquidity_sweep(
    highs3, lows3, closes3,
    level=1.00,
    direction=np.int8(1),
    min_wick=0.03,
    atr=0.10,
    check_candles=2,
)
check("bullish sweep: wick ok but no close-back → NOT confirmed", result, False)

# ── Test 12: Bearish sweep — wick above level + close-back below ──────────────
highs4  = np.array([1.08], dtype=np.float64)  # wick = 1.08 - 1.05 = 0.03 pts
lows4   = np.array([1.00], dtype=np.float64)
closes4 = np.array([1.03], dtype=np.float64)  # closes below level=1.05

result = check_liquidity_sweep(
    highs4, lows4, closes4,
    level=1.05,
    direction=np.int8(-1),
    min_wick=0.02,
    atr=0.08,
    check_candles=2,
)
check("bearish sweep: wick + same-candle close-back → confirmed", result, True)

# ── Test 13: close-back on 2nd subsequent candle (within check_candles=2) ─────
# Sweep candle: closes below level (same candle doesn't close back)
# 1st candle after: also doesn't close back
# 2nd candle after: DOES close back — within check_candles=2 → CONFIRMED
highs5  = np.array([1.05, 1.04, 1.04, 1.06], dtype=np.float64)
lows5   = np.array([0.93, 0.98, 0.99, 1.00], dtype=np.float64)  # sweep candle=0
closes5 = np.array([0.98, 0.99, 1.02, 1.04], dtype=np.float64)  # close-back at idx 2

result = check_liquidity_sweep(
    highs5, lows5, closes5,
    level=1.00,
    direction=np.int8(1),
    min_wick=0.03,
    atr=0.10,
    check_candles=2,
)
check("bullish: close-back on 2nd subsequent candle → confirmed", result, True)

# ── Test 14: empty array → False ──────────────────────────────────────────────
result = check_liquidity_sweep(
    np.array([], dtype=np.float64),
    np.array([], dtype=np.float64),
    np.array([], dtype=np.float64),
    level=1.00, direction=np.int8(1), min_wick=3.0, atr=10.0, check_candles=2,
)
check("empty arrays → False (no sweep possible)", result, False)


# ── Summary ───────────────────────────────────────────────────────────────────

print()
if failed == 0:
    print(f"All test_po3.py tests passed. ({passed} tests)")
else:
    print(f"FAILED: {failed}/{passed + failed} tests failed.")
    sys.exit(1)
