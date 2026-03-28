"""
Project path: src/detection/warmup.py

Numba Warm-Up Registry — Detection Layer (Month 4)
====================================================
Blueprint Section 5.3 / Section 9.1 Step 9 — Month 4: Strategy Engine v2

Every @njit function in src/detection/ must be pre-compiled at bot startup
before any live data arrives.

Functions pre-compiled here:
  From src/detection/atr.py:
    - calculate_atr()
    - calculate_atr_array()
  From src/detection/zones.py:
    - scan_fvg()
    - detect_ifvg_inversion()
    - scan_ob_from_events()
    - check_zone_reaction()
    - calculate_premium_discount()
    - batch_scan_zone_touches()     ← parallel=True — Section 5.3
  From src/detection/liquidity.py:
    - check_liquidity_sweep()
    - check_po3_manipulation()
    - scan_equal_levels()
    - compute_draw_on_liquidity()
    - track_distribution_progress()  ← v4.2 Section 5.3
  From src/detection/ote.py:
    - calculate_ote_levels()
    - check_ote_band()
    - get_ote_retracement_pct()
    - is_near_sweet_spot()

NOT included (backtest-only):
  - backtest_replay_signals() — pre-compiled when a backtest run starts,
    not at bot startup (Section 5.3 NOTE).

Usage (src/main.py startup sequence, Section 9.1):
    from src.detection.warmup import warmup_detection_layer
    warmup_detection_layer()
    log.info("numba_detection_warmup_complete")
"""

from __future__ import annotations

from src.detection.atr      import _warmup_atr
from src.detection.zones    import _warmup_zones
from src.detection.liquidity import _warmup_liquidity, _warmup_track_distribution
from src.detection.ote      import _warmup_ote


def warmup_detection_layer() -> None:
    """
    Pre-compile all @njit functions in the detection layer.

    Call once at bot startup (Section 9.1 Step 9) before any live data arrives.
    First call triggers JIT compilation (typically 3-8 seconds for all functions).
    All subsequent calls return in microseconds (compiled versions cached).

    Compilation errors here indicate a Numba version incompatibility or a
    dtype mismatch in the warm-up dummy arrays — fix before proceeding.
    """
    _warmup_atr()
    _warmup_zones()                    # includes batch_scan_zone_touches (parallel)
    _warmup_liquidity()
    _warmup_track_distribution()       # track_distribution_progress (v4.2 Section 5.3)
    _warmup_ote()
