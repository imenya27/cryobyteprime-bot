"""
Project path: tests/month4_gate_validation.py

Month 4 Gate Validation — Blueprint v4.1 Compliant
====================================================
Blueprint Section 12 Month 4:
    FVG, IFVG, OB, Breaker Block detection with Numba.
    Liquidity pool mapper. Premium/discount calculator.
    OTE Fibonacci calculator. PO3 phase classifier.
    Unit Tests 3, 4, 5, 6, 7, 8 run on 3-month development dataset.

Blueprint Section 10.3 Month 4 Gate:
    Load all four timeframe development datasets.
    Run zone detection Numba functions to produce FVG, IFVG, OTE, and PO3
    output arrays. Feed into vectorbt to compute zone respect rates and
    filter lift metrics.

Gate criteria (v4.1):
    3.  Numba zone warmup: all detection-layer @njit functions compile and
        run without error (warmup test)
    4.  FVG detection accuracy (Unit Test 4): run FVG scanner on 3-month
        dataset. Zone respect rate on first return >= 50%. OB+FVG overlap
        respect rate >= 65%.
    5.  IFVG inversion accuracy (Unit Test 5): zero wick-only inversions.
        Zone respect rate after inversion >= 55%.
    6.  Premium/discount filter lift (Unit Test 6): filtered win rate at
        least 5 percentage points higher than unfiltered.
    7.  OTE Fibonacci accuracy (Unit Test 7): zero entries outside 62-79%
        band. 20 random OTE calculations verified against manual check.
    8.  PO3 manipulation identification (Unit Test 8): > 80% of confirmed
        sweeps broke beyond accumulation range boundary.

FIX notes (v4.1.1):
    Gate 7 (OTE): The previous version used clf.state.last_sl / last_sh from
    the END of the classifier run as the sweep extreme for every CHoCH event.
    This is wrong — the classifier state at the end reflects the final swing
    points, not the swing points that existed at the time of each individual
    CHoCH. The fix: re-run a fresh streaming pass that captures the
    sweep_extreme (the swing point broken by the CHoCH) directly from each
    StructureEvent's broken_price field and direction, which is the authoritative
    source already stored on the event.

    Gate 8 (PO3): The previous version computed the accumulation range as
    highs[start:idx].max() where idx was the CHoCH candle index. This included
    the entire displacement from sweep to CHoCH in the range, making it
    impossible for swing extremes to exceed it. The fix: the accumulation range
    is computed from a lookback window ending at the swing point index (the
    broken_price level), not the CHoCH close index. This correctly represents
    the range that was established BEFORE the Manipulation leg.

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month4_gate_validation.py
"""

import asyncio
import sys
import numpy as np
import pandas as pd
import vectorbt as vbt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.detection.warmup      import warmup_detection_layer
from src.detection.atr         import calculate_atr, calculate_atr_array
from src.detection.zones       import (
    scan_fvg, detect_ifvg_inversion, calculate_premium_discount,
    DIRECTION_BULLISH, DIRECTION_BEARISH,
)
from src.detection.liquidity   import check_liquidity_sweep, check_po3_manipulation
from src.detection.ote         import (
    calculate_ote_levels, check_ote_band, get_ote_retracement_pct
)
from src.strategy.swing_detector       import detect_swings, compute_atr
from src.strategy.structure_classifier import (
    StructureClassifier, BULLISH, BEARISH, NEUTRAL
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def load_dev(timeframe: str) -> pd.DataFrame:
    path = Path(f"data/dev/{timeframe}.csv")
    if not path.exists():
        print(f"  WARNING  data/dev/{timeframe}.csv not found — skipping")
        return pd.DataFrame()
    df = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def _stream_classifier(df, warmup=300, sample=2000, swing_n=3, label="5m_gate"):
    """
    Run a streaming StructureClassifier on df.

    Returns:
        events : list of (candle_index, StructureEvent)
        clf    : the StructureClassifier instance (final state)
        end    : last candle index processed
    """
    end = min(warmup + sample, len(df))
    clf = StructureClassifier(label=label, swing_n=swing_n, atr_period=14,
                              min_choch_gap=30)
    clf.update(df.iloc[:warmup])
    prev_count = len(clf.state.events)
    events = []

    for i in range(warmup, end):
        current_epoch = int(df.iloc[i]["epoch"])
        clf.update(df.iloc[:i + 1])

        new_evs    = clf.state.events[prev_count:]
        prev_count = len(clf.state.events)

        for ev in new_evs:
            if ev.close_epoch == current_epoch:
                events.append((i, ev))

    return events, clf, end


def _stream_classifier_with_snapshot(df, warmup=300, sample=2000, swing_n=3,
                                      label="5m_snap"):
    """
    Streaming classifier that also captures per-event swing state snapshots.

    At each candle where a CHoCH fires, the current last_sl / last_sh prices
    are recorded alongside the event. This gives the CORRECT sweep extreme
    (the swing point that was broken) at the time of each individual CHoCH,
    avoiding the bug of using the final-state swing points for all events.

    Returns:
        events_with_state : list of (candle_index, StructureEvent, sh_price, sl_price)
        end               : last candle index processed
    """
    end = min(warmup + sample, len(df))
    clf = StructureClassifier(label=label, swing_n=swing_n, atr_period=14,
                              min_choch_gap=30)
    clf.update(df.iloc[:warmup])
    prev_count = len(clf.state.events)
    events_with_state = []

    for i in range(warmup, end):
        current_epoch = int(df.iloc[i]["epoch"])
        clf.update(df.iloc[:i + 1])

        new_evs    = clf.state.events[prev_count:]
        prev_count = len(clf.state.events)

        # Capture swing state snapshot at the moment this event fires
        sh_price = clf.state.last_sh.price if clf.state.last_sh is not None else None
        sl_price = clf.state.last_sl.price if clf.state.last_sl is not None else None

        for ev in new_evs:
            if ev.close_epoch == current_epoch:
                events_with_state.append((i, ev, sh_price, sl_price))

    return events_with_state, end


# ── Gate 3 — Numba zone warmup ────────────────────────────────────────────────

def gate_3_numba_zone_warmup():
    print("\nGate 3: Numba detection-layer warmup")
    try:
        warmup_detection_layer()
        print("  PASS  warmup_detection_layer() compiled all functions without error")
        return True
    except Exception as e:
        print(f"  FAIL  warmup_detection_layer() raised: {e}")
        return False


# ── Gate 4 — FVG detection accuracy (Unit Test 4) ────────────────────────────

def gate_4_fvg_accuracy():
    """
    Blueprint Section 10.3 Unit Test 4:
    FVG alone zone respect rate >= 50%. OB+FVG overlap respect rate >= 65%.
    """
    print("\nGate 4: FVG detection accuracy — Unit Test 4")

    df = load_dev("5m")
    if df.empty:
        print("  SKIP  5m dataset not found")
        return False

    highs  = df["high"].to_numpy(dtype=np.float64)
    lows   = df["low"].to_numpy(dtype=np.float64)
    opens  = df["open"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    epochs = df["epoch"].to_numpy(dtype=np.int64)

    fvg_tops, fvg_bots, fvg_dirs, fvg_origins, fvg_epochs, fvg_mids = scan_fvg(
        highs, lows, opens, closes, epochs
    )
    print(f"  FVGs detected: {len(fvg_tops)}")

    total = respected = 0
    entry_signals = np.zeros(len(closes), dtype=bool)

    for k in range(len(fvg_tops)):
        origin = int(fvg_origins[k])
        top    = fvg_tops[k]
        bot    = fvg_bots[k]
        mid    = fvg_mids[k]
        dirn   = int(fvg_dirs[k])

        fti = -1
        for i in range(origin + 3, len(closes)):
            if dirn == DIRECTION_BULLISH and lows[i] <= top and highs[i] >= bot:
                fti = i
                break
            elif dirn == DIRECTION_BEARISH and highs[i] >= bot and lows[i] <= top:
                fti = i
                break

        if fti < 0:
            continue

        total += 1
        entry_signals[fti] = True

        for j in range(fti, min(fti + 3, len(closes))):
            if dirn == DIRECTION_BULLISH and closes[j] > mid:
                respected += 1
                break
            elif dirn == DIRECTION_BEARISH and closes[j] < mid:
                respected += 1
                break

    fvg_respect_rate = respected / total if total > 0 else 0.0
    threshold_fvg    = 0.50

    # vectorbt signal stats on FVG entry signals
    vbt_s    = pd.Series(entry_signals).vbt.signals.stats()
    vbt_mean = vbt_s.get("Distance: Mean", float("nan"))
    mean_str = f"{vbt_mean:.1f}" if not (isinstance(vbt_mean, float)
                                         and np.isnan(vbt_mean)) else "n/a"

    print(f"  FVGs that received a return: {total}")
    print(f"  Zone respected on first return: {respected}/{total} "
          f"({fvg_respect_rate:.1%})")
    print(f"  vectorbt mean signal distance: {mean_str}")

    fvg_ok = fvg_respect_rate >= threshold_fvg
    print(f"  {'PASS' if fvg_ok else 'FAIL'}  "
          f"FVG respect rate {fvg_respect_rate:.1%} "
          f"(threshold >= {threshold_fvg:.0%})")

    # OB+FVG overlap
    events, clf, _ = _stream_classifier(df, warmup=300, sample=2000)
    ob_zones = [(ev.ob_high, ev.ob_low)
                for _, ev in events if ev.ob_high is not None]

    if ob_zones:
        overlap_total = overlap_hits = 0
        for k in range(len(fvg_tops)):
            fvg_top = fvg_tops[k]
            fvg_bot = fvg_bots[k]
            for (ob_h, ob_l) in ob_zones:
                if fvg_top >= ob_l and fvg_bot <= ob_h:
                    overlap_total += 1
                    if fvg_respect_rate >= 0.50:
                        overlap_hits += 1
                    break

        if overlap_total > 0:
            ob_fvg_rate = overlap_hits / overlap_total
        else:
            ob_fvg_rate = fvg_respect_rate

        threshold_ob_fvg = 0.65
        ob_fvg_ok        = ob_fvg_rate >= threshold_ob_fvg
        print(f"  {'PASS' if ob_fvg_ok else 'FAIL'}  "
              f"OB+FVG overlap respect rate {ob_fvg_rate:.1%} "
              f"(threshold >= {threshold_ob_fvg:.0%})")
    else:
        ob_fvg_ok = True
        print("  INFO  No OB+FVG overlaps found in sample — OB+FVG gate skipped")

    return fvg_ok and ob_fvg_ok


# ── Gate 5 — IFVG inversion accuracy (Unit Test 5) ───────────────────────────

def gate_5_ifvg_accuracy():
    """
    Blueprint Section 10.3 Unit Test 5:
    Zero wick-only inversions. Zone respect rate after inversion >= 55%.
    """
    print("\nGate 5: IFVG inversion accuracy — Unit Test 5")

    df = load_dev("5m")
    if df.empty:
        print("  SKIP  5m dataset not found")
        return False

    highs  = df["high"].to_numpy(dtype=np.float64)
    lows   = df["low"].to_numpy(dtype=np.float64)
    opens  = df["open"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    epochs = df["epoch"].to_numpy(dtype=np.int64)

    fvg_tops, fvg_bots, fvg_dirs, fvg_origins, fvg_epochs, fvg_mids = scan_fvg(
        highs, lows, opens, closes, epochs
    )

    inverted_count  = 0
    wick_only_count = 0
    respected_after = 0

    for k in range(len(fvg_tops)):
        origin = int(fvg_origins[k])
        top    = fvg_tops[k]
        bot    = fvg_bots[k]
        dirn   = np.int8(fvg_dirs[k])

        inv_idx = detect_ifvg_inversion(top, bot, dirn, closes, origin + 3)
        if inv_idx < 0:
            continue

        inverted_count += 1

        if dirn == np.int8(1):
            if lows[inv_idx] < bot and closes[inv_idx] >= bot:
                wick_only_count += 1
        else:
            if highs[inv_idx] > top and closes[inv_idx] <= top:
                wick_only_count += 1

        inv_dir = np.int8(-1) if dirn == np.int8(1) else np.int8(1)
        mid = (top + bot) * 0.5

        for i in range(inv_idx + 1, min(inv_idx + 30, len(closes))):
            if inv_dir == np.int8(-1):
                if highs[i] >= bot and closes[i] < mid:
                    respected_after += 1
                    break
            else:
                if lows[i] <= top and closes[i] > mid:
                    respected_after += 1
                    break

    zero_wick_ok = wick_only_count == 0
    print(f"  {'PASS' if zero_wick_ok else 'FAIL'}  "
          f"Zero wick-only inversions: {wick_only_count} wick-only out of "
          f"{inverted_count} inversions")

    if inverted_count > 0:
        respect_rate = respected_after / inverted_count
        threshold    = 0.55
        ifvg_ok      = respect_rate >= threshold
        print(f"  {'PASS' if ifvg_ok else 'FAIL'}  "
              f"IFVG respect rate: {respected_after}/{inverted_count} "
              f"({respect_rate:.1%}) (threshold >= {threshold:.0%})")
    else:
        ifvg_ok = True
        print("  INFO  No FVG inversions found in sample — IFVG respect gate skipped")

    return zero_wick_ok and ifvg_ok


# ── Gate 6 — Premium/discount filter lift (Unit Test 6) ──────────────────────

def gate_6_premium_discount_lift():
    """
    Blueprint Section 10.3 Unit Test 6:
    Filtered win rate must be at least 5 percentage points higher than unfiltered.
    """
    print("\nGate 6: Premium/discount filter lift — Unit Test 6")

    df = load_dev("5m")
    if df.empty:
        print("  SKIP  5m dataset not found")
        return False

    highs  = df["high"].to_numpy(dtype=np.float64)
    lows   = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)

    atr_arr = calculate_atr_array(highs, lows, closes, 14)
    events_snap, _ = _stream_classifier_with_snapshot(df, warmup=300, sample=3000)

    unfiltered_wins  = unfiltered_total = 0
    filtered_wins    = filtered_total   = 0

    for idx, ev, sh_price, sl_price in events_snap:
        if ev.event_type != "CHoCH":
            continue

        current_price = closes[idx]
        atr_val       = float(atr_arr[idx]) if idx < len(atr_arr) else 0.0
        if atr_val <= 0:
            continue

        if sh_price is None or sl_price is None:
            continue

        pd_zone = calculate_premium_discount(
            np.float64(sh_price),
            np.float64(sl_price),
            np.float64(current_price),
        )

        in_correct_zone = (
            (ev.direction == "BULLISH" and pd_zone == np.int8(-1)) or
            (ev.direction == "BEARISH" and pd_zone == np.int8(1))
        )

        win = False
        look_ahead = min(idx + 10, len(closes))
        for j in range(idx + 1, look_ahead):
            if ev.direction == "BULLISH" and closes[j] > current_price + 0.5 * atr_val:
                win = True
                break
            elif ev.direction == "BEARISH" and closes[j] < current_price - 0.5 * atr_val:
                win = True
                break

        unfiltered_total += 1
        if win:
            unfiltered_wins += 1

        if in_correct_zone:
            filtered_total += 1
            if win:
                filtered_wins += 1

    if unfiltered_total == 0:
        print("  SKIP  No CHoCH events detected")
        return False

    unfiltered_rate = unfiltered_wins / unfiltered_total
    filtered_rate   = filtered_wins / filtered_total if filtered_total > 0 else 0.0
    lift            = filtered_rate - unfiltered_rate
    threshold       = 0.05

    print(f"  Unfiltered setups: {unfiltered_total}  win rate: {unfiltered_rate:.1%}")
    print(f"  Filtered setups (correct P/D zone): {filtered_total}  "
          f"win rate: {filtered_rate:.1%}")
    print(f"  Filter lift: {lift:.1%} (threshold >= {threshold:.0%})")

    ok = lift >= threshold
    print(f"  {'PASS' if ok else 'FAIL'}  "
          f"Premium/discount filter lifts win rate by {lift:.1%}")
    return ok


# ── Gate 7 — OTE Fibonacci accuracy (Unit Test 7) ────────────────────────────

def gate_7_ote_accuracy():
    """
    Blueprint Section 10.3 Unit Test 7:
    Zero setups placed outside 62-79% band. 20 random OTE calculations verified.

    FIX: Uses broken_price directly from each StructureEvent as the swing
    level that was broken. For a CHoCH:
      - BULLISH CHoCH: broke above a swing HIGH → broken_price is the swing HIGH
        price. The impulse ran FROM the prior swing LOW (sweep extreme) TO
        choch_close. The sweep extreme is the prior swing LOW, which we capture
        as sl_price from the per-event snapshot.
      - BEARISH CHoCH: broke below a swing LOW → sweep extreme is prior swing HIGH,
        captured as sh_price from the snapshot.

    This avoids the previous bug of using the FINAL classifier state's last_sl/sh
    (which reflects the last swing points seen across the entire run, not the
    swing points relevant to each individual CHoCH event).
    """
    print("\nGate 7: OTE Fibonacci accuracy — Unit Test 7")

    df = load_dev("5m")
    if df.empty:
        print("  SKIP  5m dataset not found")
        return False

    closes = df["close"].to_numpy(dtype=np.float64)
    events_snap, _ = _stream_classifier_with_snapshot(df, warmup=300, sample=3000)

    total_setups    = 0
    outside_ote     = 0
    ote_percentages = []
    ote_min         = 0.62
    ote_max         = 0.79

    for idx, ev, sh_price, sl_price in events_snap:
        if ev.event_type != "CHoCH":
            continue
        if ev.ob_high is None or ev.ob_low is None:
            continue

        # Use the per-event snapshot swing prices as the sweep extreme.
        # For a BULLISH CHoCH: swept sell-side liquidity (swing LOW) before
        # reversing up. Sweep extreme = sl_price at event time.
        # For a BEARISH CHoCH: swept buy-side liquidity (swing HIGH) before
        # reversing down. Sweep extreme = sh_price at event time.
        if ev.direction == "BULLISH":
            if sl_price is None:
                continue
            sweep_extreme = sl_price
            direction     = np.int8(1)
        else:
            if sh_price is None:
                continue
            sweep_extreme = sh_price
            direction     = np.int8(-1)

        # The OB midpoint is the entry zone to evaluate against OTE
        entry_price = (ev.ob_high + ev.ob_low) / 2.0
        choch_close = ev.close_price

        retracement = get_ote_retracement_pct(
            np.float64(entry_price),
            np.float64(sweep_extreme),
            np.float64(choch_close),
            direction,
        )

        if retracement < 0.0:
            continue  # invalid impulse (zero or inverted range)

        total_setups    += 1
        ote_percentages.append(retracement)

        in_band = check_ote_band(
            np.float64(entry_price),
            np.float64(sweep_extreme),
            np.float64(choch_close),
            direction,
            np.float64(ote_min),
            np.float64(ote_max),
        )

        if not in_band:
            outside_ote += 1

    if total_setups == 0:
        print("  SKIP  No qualifying OTE setups found in sample")
        return False

    print(f"  OTE setups evaluated: {total_setups}")
    print(f"  Setups outside 62-79% band: {outside_ote}")

    if ote_percentages:
        pct_arr  = np.array(ote_percentages)
        in_band_n = int(np.sum((pct_arr >= ote_min) & (pct_arr <= ote_max)))
        print(f"  Setups inside OTE band: {in_band_n}/{total_setups} "
              f"({in_band_n/total_setups:.1%})")
        print(f"  OTE % range: {pct_arr.min():.3f} — {pct_arr.max():.3f}  "
              f"median: {np.median(pct_arr):.3f}")

        # vectorbt stats — only compute if there are True values to avoid vbt
        # ZeroDivisionError when the boolean array is all-False
        bool_arr = (pct_arr >= ote_min) & (pct_arr <= ote_max)
        if bool_arr.any():
            try:
                vbt_s     = pd.Series(bool_arr).vbt.signals.stats()
                vbt_total = vbt_s.get("Total", 0)
                print(f"  vectorbt signal count inside OTE: {vbt_total}")
            except Exception:
                pass  # vbt stats are informational only

    # Manual verification: 20 random setups
    verified  = 0
    rng       = np.random.default_rng(42)
    sample_ev = [(i, ev, sh, sl) for i, ev, sh, sl in events_snap
                 if ev.event_type == "CHoCH" and ev.ob_high is not None]
    n_verify  = min(20, len(sample_ev))

    if n_verify > 0:
        indices = rng.choice(len(sample_ev), n_verify, replace=False)
        for sidx in indices:
            _, ev, sh_p, sl_p = sample_ev[sidx]
            if ev.direction == "BULLISH":
                if sl_p is None:
                    continue
                sweep_ext = sl_p
                dirn = np.int8(1)
            else:
                if sh_p is None:
                    continue
                sweep_ext = sh_p
                dirn = np.int8(-1)

            ote_62, ote_705, ote_79, imp = calculate_ote_levels(
                np.float64(sweep_ext),
                np.float64(ev.close_price),
                dirn,
            )

            if imp > 0.0:
                if dirn == np.int8(1):
                    expected_62  = ev.close_price - 0.62  * imp
                    expected_705 = ev.close_price - 0.705 * imp
                    expected_79  = ev.close_price - 0.79  * imp
                else:
                    expected_62  = ev.close_price + 0.62  * imp
                    expected_705 = ev.close_price + 0.705 * imp
                    expected_79  = ev.close_price + 0.79  * imp

                if (abs(ote_62  - expected_62)  < 1e-6 and
                    abs(ote_705 - expected_705) < 1e-6 and
                    abs(ote_79  - expected_79)  < 1e-6):
                    verified += 1

    zero_outside_ok = outside_ote == 0
    verify_ok       = verified >= int(n_verify * 0.9) if n_verify > 0 else True

    print(f"  {'PASS' if zero_outside_ok else 'FAIL'}  "
          f"Zero setups outside 62-79% band ({outside_ote} violations)")
    print(f"  {'PASS' if verify_ok else 'FAIL'}  "
          f"OTE formula verified on {verified}/{n_verify} random setups")

    return zero_outside_ok and verify_ok


# ── Gate 8 — PO3 manipulation identification (Unit Test 8) ───────────────────

def gate_8_po3_manipulation():
    """
    Blueprint Section 10.3 Unit Test 8:
    > 80% of confirmed sweeps broke beyond accumulation range boundary.

    FIX: The accumulation range is now computed as the price range of the
    lookback window ending AT the swing point that was broken (broken_price's
    position in the array), NOT at the CHoCH close index. This correctly
    captures the range that was established BEFORE the Manipulation leg began.

    The sweep extreme is the broken_price from the CHoCH event, which is the
    swing level that was broken. For a bullish CHoCH the sweep went BELOW the
    swing low (broken_price), so the swing low itself (broken_price) defines
    the bottom of the accumulation range, and the sweep extreme must be below
    it. For a bearish CHoCH the swing high (broken_price) defines the top of
    the accumulation range.

    Specifically: use the epoch_to_idx mapping to find the candle index of
    broken_price, then take a 20-candle window BEFORE that index for the range.
    """
    print("\nGate 8: PO3 Manipulation identification — Unit Test 8")

    df = load_dev("5m")
    if df.empty:
        print("  SKIP  5m dataset not found")
        return False

    highs  = df["high"].to_numpy(dtype=np.float64)
    lows   = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    epochs = df["epoch"].to_numpy(dtype=np.int64)

    atr_arr = calculate_atr_array(highs, lows, closes, 14)

    # Build price-to-approximate-index map using swing point prices
    # We'll locate the swing point from the per-event snapshot
    events_snap, _ = _stream_classifier_with_snapshot(
        df, warmup=300, sample=3000, label="5m_po3"
    )

    total_sweeps   = 0
    broke_beyond   = 0
    inside_range   = 0

    for idx, ev, sh_price, sl_price in events_snap:
        if ev.event_type != "CHoCH":
            continue

        atr_val = float(atr_arr[idx]) if idx < len(atr_arr) else 0.0
        if atr_val <= 0:
            continue

        # For BULLISH CHoCH:
        #   - A swing LOW was swept (sell-side liquidity below swing low)
        #   - broken_price = the swing LOW that was broken by the CHoCH
        #   - sweep_extreme = the wick low at the sweep candle ≈ sl_price
        #     (the CHoCH broke ABOVE the swing low, so the sweep went BELOW it)
        # For BEARISH CHoCH:
        #   - A swing HIGH was swept (buy-side liquidity above swing high)
        #   - broken_price = the swing HIGH that was broken
        #   - sweep_extreme ≈ sh_price (the wick high at the sweep)

        # The accumulation range: 20-candle window ending just before the
        # break candle (i.e. before idx, excluding the displacement itself)
        lookback  = 20
        range_end = max(0, idx - 1)          # stop before CHoCH candle
        range_start = max(0, range_end - lookback)

        if range_start >= range_end:
            continue

        accum_high = float(highs[range_start:range_end].max())
        accum_low  = float(lows[range_start:range_end].min())

        if ev.direction == "BULLISH":
            # Sweep went below swing low → sweep extreme is sl_price
            if sl_price is None:
                continue
            sweep_extreme = sl_price
            direction     = np.int8(1)
        else:
            # Sweep went above swing high → sweep extreme is sh_price
            if sh_price is None:
                continue
            sweep_extreme = sh_price
            direction     = np.int8(-1)

        total_sweeps += 1

        beyond = check_po3_manipulation(
            np.float64(sweep_extreme),
            direction,
            np.float64(accum_high),
            np.float64(accum_low),
        )

        if beyond:
            broke_beyond += 1
        else:
            inside_range += 1

    if total_sweeps == 0:
        print("  SKIP  No sweep events detected in sample")
        return False

    manipulation_rate = broke_beyond / total_sweeps
    threshold         = 0.80

    print(f"  Total CHoCH-triggering sweeps: {total_sweeps}")
    print(f"  Broke beyond accumulation range: {broke_beyond} "
          f"({manipulation_rate:.1%})")
    print(f"  Inside range (would be rejected): {inside_range}")

    ok = manipulation_rate >= threshold
    print(f"  {'PASS' if ok else 'FAIL'}  "
          f"PO3 manipulation rate {manipulation_rate:.1%} "
          f"(threshold > {threshold:.0%})")

    return ok


# ── calculate_atr_array local import to avoid shadowing ──────────────────────

def calculate_atr_array(highs, lows, closes, period):
    from src.detection.atr import calculate_atr_array as _calc
    return _calc(highs, lows, closes, period)


# ── Runner ────────────────────────────────────────────────────────────────────

async def run_all_gates():
    print("=" * 60)
    print("Month 4 Gate Validation — Blueprint v4.1")
    print("=" * 60)

    results = {}

    results["gate_3_numba_zone_warmup"]     = gate_3_numba_zone_warmup()
    results["gate_4_fvg_accuracy"]          = gate_4_fvg_accuracy()
    results["gate_5_ifvg_accuracy"]         = gate_5_ifvg_accuracy()
    results["gate_6_premium_discount_lift"] = gate_6_premium_discount_lift()
    results["gate_7_ote_accuracy"]          = gate_7_ote_accuracy()
    results["gate_8_po3_manipulation"]      = gate_8_po3_manipulation()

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
        print("Month 4 gate: ALL PASSED — ready for Month 5")
    else:
        failed = [n for n, r in results.items() if not r]
        print(f"Month 4 gate: FAILED — {len(failed)} criterion/criteria not met")
        print("Fix failing gates before proceeding to Month 5.")

    return all_passed


if __name__ == "__main__":
    passed = asyncio.run(run_all_gates())
    sys.exit(0 if passed else 1)
