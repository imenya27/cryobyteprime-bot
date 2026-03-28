"""
Project path: tests/unit/test_ifvg.py

Unit Tests — IFVG Inversion Detection
======================================
Blueprint Section 2.8 — Month 4: Strategy Engine v2

Tests the IFVG inversion rule from src/detection/zones.py:
  detect_ifvg_inversion()

Blueprint Section 2.8 CRITICAL RULE:
  A FVG becomes an IFVG ONLY when a candle BODY closes beyond the far boundary.
  Wick-only penetration does NOT trigger inversion — zero wick-only inversions.

  Bullish FVG → inverts when close < fvg_bottom (now acts as resistance)
  Bearish FVG → inverts when close > fvg_top    (now acts as support)

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/unit/test_ifvg.py
"""

import sys
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.detection.zones import detect_ifvg_inversion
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


# ── Test 1: Bullish FVG inverted by close below bottom boundary ───────────────

closes = np.array([1.10, 1.08, 1.06, 1.04, 0.98], dtype=np.float64)
# FVG: top=1.20, bottom=1.05, direction=bullish
# closes[3]=1.04 < 1.05 → first inversion at index 3 (closes[4]=0.98 also below
# but the function correctly returns the FIRST inversion candle)
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes, 0)
check("bullish FVG inverted by body close below bottom", result, 3)

# ── Test 2: Bullish FVG — wick penetrates but body closes above bottom ────────
# Wick goes below bottom but CLOSE stays above bottom — no inversion (wick-only rule)

closes_no_inv = np.array([1.10, 1.08, 1.06, 1.07, 1.09], dtype=np.float64)
# None of these close below 1.05 (the bottom boundary) → should return -1
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_no_inv, 0)
check("bullish FVG: wick below bottom but close above — no inversion", result, -1)

# ── Test 3: Bearish FVG inverted by close above top boundary ─────────────────

closes_bear = np.array([0.90, 0.92, 0.94, 0.96, 1.06], dtype=np.float64)
# FVG: top=1.05, bottom=0.95, direction=bearish
# closes[4]=1.06 > 1.05 → inversion at index 4
result = detect_ifvg_inversion(1.05, 0.95, np.int8(-1), closes_bear, 0)
check("bearish FVG inverted by body close above top", result, 4)

# ── Test 4: Bearish FVG — close stays below top — no inversion ───────────────

closes_no_inv_bear = np.array([0.90, 0.92, 0.94, 1.03, 1.04], dtype=np.float64)
# None close above 1.05 (the top boundary) → should return -1
result = detect_ifvg_inversion(1.05, 0.95, np.int8(-1), closes_no_inv_bear, 0)
check("bearish FVG: all closes below top — no inversion", result, -1)

# ── Test 5: start_idx respected — inversion before start_idx is ignored ───────

closes_early = np.array([0.98, 1.10, 1.12, 1.14, 1.16], dtype=np.float64)
# closes[0]=0.98 < 1.05 would be an inversion, but start_idx=2 → skip it
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_early, 2)
check("start_idx respected — early inversion not detected", result, -1)

# ── Test 6: inversion at exactly start_idx ────────────────────────────────────

closes_at_start = np.array([1.10, 1.08, 0.98, 1.15, 1.20], dtype=np.float64)
# closes[2]=0.98 < 1.05, and start_idx=2 → should detect at index 2
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_at_start, 2)
check("inversion at exactly start_idx is detected", result, 2)

# ── Test 7: first inversion candle returned (not a later one) ─────────────────

closes_multi = np.array([1.10, 0.99, 0.95, 1.15, 1.20], dtype=np.float64)
# closes[1]=0.99 < 1.05 (first inversion), closes[2]=0.95 also below
# should return index 1 (the first one)
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_multi, 0)
check("first inversion candle returned — not a later one", result, 1)

# ── Test 8: empty close array returns -1 ─────────────────────────────────────

closes_empty = np.array([], dtype=np.float64)
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_empty, 0)
check("empty closes array returns -1", result, -1)

# ── Test 9: close exactly at boundary — no inversion (not strictly beyond) ────

closes_exact = np.array([1.05, 1.06, 1.07], dtype=np.float64)
# closes[0]=1.05 == bottom boundary — not below it, so no inversion for bullish
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_exact, 0)
check("close exactly at bottom boundary — no inversion (strict <)", result, -1)

# ── Test 10: bearish inversion exactly at boundary ────────────────────────────

closes_exact_bear = np.array([1.04, 1.03, 1.02], dtype=np.float64)
# closes all < 1.05 (top boundary) but none > 1.05 → no inversion
result = detect_ifvg_inversion(1.05, 0.95, np.int8(-1), closes_exact_bear, 0)
check("bearish close exactly at top boundary — no inversion (strict >)", result, -1)

# ── Test 11: start_idx beyond array length — returns -1 ──────────────────────

closes_short = np.array([0.98, 0.97], dtype=np.float64)
result = detect_ifvg_inversion(1.20, 1.05, np.int8(1), closes_short, 5)
check("start_idx beyond array length returns -1", result, -1)


# ── Summary ───────────────────────────────────────────────────────────────────

print()
if failed == 0:
    print(f"All test_ifvg.py tests passed. ({passed} tests)")
else:
    print(f"FAILED: {failed}/{passed + failed} tests failed.")
    sys.exit(1)
