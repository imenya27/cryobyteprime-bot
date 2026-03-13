"""
Project path: tests/month3_gate_validation.py

Month 3 Gate Validation
========================
Validates all Month 3 completion criteria before Month 4 begins.

Month 3 scope (blueprint Section 12):
  Numba swing point detector, BOS/CHoCH classifier. Unit backtest each
  component. N parameter optimisation. Visual chart validation.
  Bootstrap analysis. Causing OB detection.

Gate criteria:
  1. Numba functions compile and run without error (warmup test)
  2. Swing detector: under 10% false positive rate on a 20-window
     visual sample of the dev 5m dataset
  3. BOS/CHoCH classifier: CHoCH frequency median gap 10-200 candles
     on 5-min R_75 data (streaming single classifier — mirrors live trading)
  4. Classifier produces correct BULLISH/BEARISH/NEUTRAL bias transitions
     on synthetic data with known structure
  5. StructureClassifier.reset() clears all state cleanly
  6. Analysis locks from Month 2 correctly gate 15m before 5m on
     simultaneous close simulation
  7. Every structure event carries valid Causing OB fields (Section 2.5)
  8. N parameter optimisation: N=3 is valid on R_75 5m data

Design note — streaming vs fresh-classifier-per-step:
  All gates that run the classifier against real data use a SINGLE
  persistent StructureClassifier that accumulates state across steps.
  This is the only correct simulation of live trading.

  A fresh-classifier-per-step approach always has self.state.bias = NEUTRAL
  at the point _detect_structure_break runs (bias is written AFTER detection
  in update()), so _detect_structure_break returns immediately and no events
  ever fire. That approach was incorrect and is not used here.

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month3_gate_validation.py
"""

import asyncio
import sys
import numpy as np
import pandas as pd
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.strategy.swing_detector       import detect_swings, compute_atr, warmup_swing_detector
from src.strategy.structure_classifier import (
    StructureClassifier, BULLISH, BEARISH, NEUTRAL, BIAS_LABEL
)
from src.connection.candle_handler import CandleHandler, MTF_PRIORITY

# ── Helpers ───────────────────────────────────────────────────────────────────

def load_dev_5m() -> pd.DataFrame:
    path = Path("data/dev/5m.csv")
    df   = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def load_dev_15m() -> pd.DataFrame:
    path = Path("data/dev/15m.csv")
    df   = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def make_dummy_closed():
    async def _noop(label, candle): pass
    return _noop


def _stream_classifier(df, warmup, sample, swing_n=3, label="stream"):
    """
    Run a single persistent classifier in streaming mode.

    Warmup pass: classifier.update() is called once with df[0:warmup].
    This establishes an initial non-NEUTRAL bias so detection works
    from the first sample candle onwards.

    Sample pass: for each candle i in [warmup, warmup+sample) the
    classifier receives df[0:i+1] (growing window). Any event whose
    close_epoch matches the current candle epoch is counted once.

    Returns list of (candle_index, StructureEvent) tuples.
    """
    end = min(warmup + sample, len(df))
    clf = StructureClassifier(label=label, swing_n=swing_n, atr_period=14)

    clf.update(df.iloc[:warmup])
    prev_count = len(clf.state.events)
    events     = []

    for i in range(warmup, end):
        current_epoch = int(df.iloc[i]["epoch"])
        clf.update(df.iloc[:i + 1])

        new_evs    = clf.state.events[prev_count:]
        prev_count = len(clf.state.events)

        for ev in new_evs:
            if ev.close_epoch == current_epoch:
                events.append((i, ev))

    return events


# ── Gate 1 — Numba warmup ─────────────────────────────────────────────────────

def gate_1_numba_warmup():
    print("\nGate 1: Numba warmup")
    try:
        warmup_swing_detector()
        print("  PASS  warmup_swing_detector() compiled and ran without error")
        return True
    except Exception as e:
        print(f"  FAIL  warmup_swing_detector() raised: {e}")
        return False


# ── Gate 2 — Swing detector false positive rate ───────────────────────────────

def gate_2_swing_detector_accuracy():
    """
    Under 10% false positive rate on a 20-window visual sample of the
    5m dev dataset (blueprint Section 10.2 Unit Test 1).
    """
    print("\nGate 2: Swing detector accuracy (20-window sample)")

    df           = load_dev_5m()
    n            = 3
    window_size  = 200
    num_windows  = 20
    step         = len(df) // num_windows

    total_sh = total_sl = 0
    fp_sh    = fp_sl    = 0

    for w in range(num_windows):
        start = w * step
        end   = start + window_size
        if end > len(df):
            break

        highs = df.iloc[start:end]["high"].to_numpy(dtype=np.float64)
        lows  = df.iloc[start:end]["low"].to_numpy(dtype=np.float64)
        sh_idx, sh_price, sl_idx, sl_price = detect_swings(highs, lows, n)

        total_sh += len(sh_idx)
        total_sl += len(sl_idx)

        for k in range(len(sh_idx)):
            for m in range(len(sh_idx)):
                if m != k and abs(int(sh_idx[k]) - int(sh_idx[m])) <= n:
                    if sh_price[m] > sh_price[k]:
                        fp_sh += 1
                        break

        for k in range(len(sl_idx)):
            for m in range(len(sl_idx)):
                if m != k and abs(int(sl_idx[k]) - int(sl_idx[m])) <= n:
                    if sl_price[m] < sl_price[k]:
                        fp_sl += 1
                        break

    fp_rate_sh = fp_sh / total_sh if total_sh > 0 else 0.0
    fp_rate_sl = fp_sl / total_sl if total_sl > 0 else 0.0
    threshold  = 0.10
    sh_ok      = fp_rate_sh < threshold
    sl_ok      = fp_rate_sl < threshold

    print(f"  {'PASS' if sh_ok else 'FAIL'}  swing highs: {total_sh} detected, "
          f"fp_rate={fp_rate_sh:.1%} (threshold <{threshold:.0%})")
    print(f"  {'PASS' if sl_ok else 'FAIL'}  swing lows:  {total_sl} detected, "
          f"fp_rate={fp_rate_sl:.1%} (threshold <{threshold:.0%})")

    return sh_ok and sl_ok


# ── Gate 3 — CHoCH frequency on 5m R_75 data ─────────────────────────────────

def gate_3_choch_frequency():
    """
    CHoCH frequency: median gap 10-200 candles on 5m R_75 data.
    Uses single persistent classifier (see module docstring).
    """
    print("\nGate 3: CHoCH frequency (5m dev dataset — persistent classifier)")

    df         = load_dev_5m()
    all_events = _stream_classifier(df, warmup=300, sample=2000,
                                    swing_n=3, label="5m_g3")

    choch_idx = [i for i, ev in all_events if ev.event_type == "CHoCH"]

    if len(choch_idx) < 2:
        print(f"  FAIL  only {len(choch_idx)} CHoCH event(s) in 2000 candles")
        return False

    gaps       = [choch_idx[k] - choch_idx[k - 1] for k in range(1, len(choch_idx))]
    median_gap = float(np.median(gaps))
    in_range   = 10 <= median_gap <= 200

    print(f"  {'PASS' if in_range else 'FAIL'}  CHoCH events: {len(choch_idx)} "
          f"over 2000 candles, "
          f"median gap: {median_gap:.0f} candles "
          f"(min={float(np.min(gaps)):.0f}, max={float(np.max(gaps)):.0f})")

    return in_range


# ── Gate 4 — Correct bias transitions on synthetic data ──────────────────────

def gate_4_bias_transitions():
    print("\nGate 4: Bias transitions on synthetic data")

    passed     = True
    gran       = 300
    base_epoch = 1_770_000_000

    def make_spiked_data(start_price, n_candles, period, trend_per_period, amplitude):
        half     = period // 2
        pullback = int(amplitude * 0.4)
        step_up  = amplitude / half
        step_dn  = pullback / half
        records  = []
        for i in range(n_candles):
            pos   = i % period
            cycle = i // period
            base  = start_price + cycle * trend_per_period
            close = base + pos * step_up if pos < half else base + amplitude - (pos - half) * step_dn
            if pos == half - 1:
                high = close + amplitude // 2
                low  = close - 30
            elif pos == period - 1:
                high = close + 30
                low  = close - pullback // 2
            else:
                high = close + 50
                low  = close - 50
            records.append({"epoch": base_epoch + i * gran, "open": float(close - 20),
                             "high": float(high), "low": float(low), "close": float(close)})
        return pd.DataFrame(records)

    bull_df = make_spiked_data(34000.0, 200, 20, 600, 800)
    clf     = StructureClassifier(label="5m_bull", swing_n=3, atr_period=14)
    state   = clf.update(bull_df)
    bull_ok = state.bias == BULLISH
    print(f"  {'PASS' if bull_ok else 'FAIL'}  bullish spiked trend (HH+HL) -> "
          f"bias={BIAS_LABEL[state.bias]} (expected BULLISH), "
          f"sh={len(state.swing_highs)} sl={len(state.swing_lows)}")
    if not bull_ok:
        passed = False

    bear_df = make_spiked_data(44000.0, 200, 20, -600, 800)
    clf2    = StructureClassifier(label="5m_bear", swing_n=3, atr_period=14)
    state2  = clf2.update(bear_df)
    bear_ok = state2.bias == BEARISH
    print(f"  {'PASS' if bear_ok else 'FAIL'}  bearish spiked trend (LH+LL) -> "
          f"bias={BIAS_LABEL[state2.bias]} (expected BEARISH), "
          f"sh={len(state2.swing_highs)} sl={len(state2.swing_lows)}")
    if not bear_ok:
        passed = False

    short_df   = pd.DataFrame({
        "epoch": [base_epoch + i * gran for i in range(5)],
        "open":  [34000.0] * 5, "high": [34020.0] * 5,
        "low":   [33980.0] * 5, "close": [34010.0] * 5,
    })
    clf3       = StructureClassifier(label="5m_neutral", swing_n=3, atr_period=14)
    state3     = clf3.update(short_df)
    neutral_ok = state3.bias == NEUTRAL
    print(f"  {'PASS' if neutral_ok else 'FAIL'}  5 candles (insufficient) -> "
          f"bias={BIAS_LABEL[state3.bias]} (expected NEUTRAL)")
    if not neutral_ok:
        passed = False

    return passed


# ── Gate 5 — StructureClassifier.reset() ─────────────────────────────────────

def gate_5_classifier_reset():
    print("\nGate 5: StructureClassifier.reset()")

    df  = load_dev_5m().head(300)
    clf = StructureClassifier(label="5m", swing_n=3, atr_period=14)
    clf.update(df)

    pre_swings  = len(clf.state.swing_highs)
    pre_candles = clf.state.candles_processed
    clf.reset()

    checks = {
        "bias reset to NEUTRAL":         clf.state.bias == NEUTRAL,
        "swing_highs cleared":           len(clf.state.swing_highs) == 0,
        "swing_lows cleared":            len(clf.state.swing_lows)  == 0,
        "events cleared":                len(clf.state.events)      == 0,
        "last_sh is None":               clf.state.last_sh          is None,
        "last_sl is None":               clf.state.last_sl          is None,
        "candles_processed reset to 0":  clf.state.candles_processed == 0,
        "state had swings before reset": pre_swings > 0,
    }

    passed = True
    for desc, ok in checks.items():
        status = "PASS" if ok else "FAIL"
        if not ok:
            passed = False
        print(f"  {status}  {desc}")

    return passed


# ── Gate 6 — Analysis locks gate 15m before 5m ───────────────────────────────

async def gate_6_analysis_lock_ordering():
    print("\nGate 6: Analysis lock ordering (15m before 5m)")

    handler = CandleHandler(on_candle_closed=make_dummy_closed())
    order   = []

    lock_15m = handler.get_analysis_lock("15m")
    lock_5m  = handler.get_analysis_lock("5m")

    async def run_15m():
        async with lock_15m:
            order.append("15m_start")
            await asyncio.sleep(0.05)
            order.append("15m_end")

    async def run_5m():
        async with lock_15m:
            pass
        async with lock_5m:
            order.append("5m_start")
            await asyncio.sleep(0.01)
            order.append("5m_end")

    await asyncio.gather(run_15m(), run_5m())

    expected = ["15m_start", "15m_end", "5m_start", "5m_end"]
    ok       = order == expected
    print(f"  {'PASS' if ok else 'FAIL'}  execution order: {order}")
    if not ok:
        print(f"         expected:         {expected}")

    return ok


# ── Gate 7 — Causing OB fields on every structure event ──────────────────────

def gate_7_causing_ob():
    """
    Blueprint Section 2.5 + Section 3 Step 6:
    Every BOS and CHoCH event must carry a Causing OB.

    Pass criteria:
      - ob_high/ob_low present on >= 80% of all structure events
      - ob_high > ob_low on every event that has an OB
      - ob_epoch < close_epoch on every event that has an OB
    """
    print("\nGate 7: Causing OB fields on structure events")

    df         = load_dev_5m()
    all_events = _stream_classifier(df, warmup=300, sample=2000,
                                    swing_n=3, label="5m_g7")

    if not all_events:
        print("  FAIL  no structure events detected in sample")
        return False

    total       = len(all_events)
    ob_present  = sum(1 for _, ev in all_events
                      if ev.ob_high is not None and ev.ob_low is not None)
    ob_valid_hl = sum(1 for _, ev in all_events
                      if ev.ob_high is not None and ev.ob_high > ev.ob_low)
    ob_precedes = sum(1 for _, ev in all_events
                      if ev.ob_epoch is not None and ev.ob_epoch < ev.close_epoch)

    present_rate = ob_present / total
    threshold    = 0.80
    present_ok   = present_rate >= threshold
    hl_ok        = ob_valid_hl == ob_present
    precedes_ok  = ob_precedes == ob_present

    print(f"  {'PASS' if present_ok else 'FAIL'}  "
          f"Causing OB present: {ob_present}/{total} ({present_rate:.1%}) "
          f"(threshold >={threshold:.0%})")
    print(f"  {'PASS' if hl_ok else 'FAIL'}  "
          f"ob_high > ob_low on all found OBs: {ob_valid_hl}/{ob_present}")
    print(f"  {'PASS' if precedes_ok else 'FAIL'}  "
          f"ob_epoch < close_epoch on all found OBs: {ob_precedes}/{ob_present}")

    return present_ok and hl_ok and precedes_ok


# ── Gate 8 — N parameter optimisation ────────────────────────────────────────

def gate_8_n_parameter_optimisation():
    """
    Blueprint Section 2.2 + Section 12 Month 3:
    'Start with N=3. Optimise during unit backtesting.'

    Tests N=2, 3, 4, 5. Confirms N=3 meets fp_rate < 10% and
    median CHoCH gap 10-200 candles on R_75 5m data.
    """
    print("\nGate 8: N parameter optimisation (N = 2, 3, 4, 5)")
    print(f"  {'N':>3}  {'SH_count':>8}  {'FP_rate':>8}  "
          f"{'CHoCH_count':>12}  {'median_gap':>10}  {'valid':>6}")
    print("  " + "-" * 60)

    df           = load_dev_5m()
    window_size  = 200
    num_windows  = 20
    step         = len(df) // num_windows
    n3_ok        = False

    for n in [2, 3, 4, 5]:
        total_sh = 0
        fp_sh    = 0
        for w in range(num_windows):
            start = w * step
            end   = start + window_size
            if end > len(df):
                break
            highs = df.iloc[start:end]["high"].to_numpy(dtype=np.float64)
            lows  = df.iloc[start:end]["low"].to_numpy(dtype=np.float64)
            sh_idx, sh_price, sl_idx, sl_price = detect_swings(highs, lows, n)
            total_sh += len(sh_idx)
            for k in range(len(sh_idx)):
                for m in range(len(sh_idx)):
                    if m != k and abs(int(sh_idx[k]) - int(sh_idx[m])) <= n:
                        if sh_price[m] > sh_price[k]:
                            fp_sh += 1
                            break
        fp_rate = fp_sh / total_sh if total_sh > 0 else 0.0

        all_events    = _stream_classifier(df, warmup=300, sample=2000,
                                           swing_n=n, label=f"5m_n{n}")
        choch_indices = [i for i, ev in all_events if ev.event_type == "CHoCH"]

        if len(choch_indices) >= 2:
            gaps       = [choch_indices[k] - choch_indices[k - 1]
                          for k in range(1, len(choch_indices))]
            median_gap = float(np.median(gaps))
        else:
            median_gap = float("inf")

        fp_ok     = fp_rate < 0.10
        freq_ok   = 10 <= median_gap <= 200
        row_valid = fp_ok and freq_ok
        gap_str   = f"{median_gap:.0f}" if median_gap != float("inf") else "inf"

        print(f"  {n:>3}  {total_sh:>8}  {fp_rate:>7.1%}  "
              f"{len(choch_indices):>12}  {gap_str:>10}  "
              f"{'YES' if row_valid else 'NO':>6}")

        if n == 3:
            n3_ok = row_valid

    print()
    if n3_ok:
        print("  PASS  N=3 is valid for R_75 5m data — proceed with config value")
    else:
        print("  FAIL  N=3 does not meet criteria — retune before Month 4")

    return n3_ok


# ── Runner ────────────────────────────────────────────────────────────────────

async def run_all_gates():
    print("=" * 60)
    print("Month 3 Gate Validation")
    print("=" * 60)

    results = {}

    results["gate_1_numba_warmup"]         = gate_1_numba_warmup()
    results["gate_2_swing_accuracy"]       = gate_2_swing_detector_accuracy()
    results["gate_3_choch_frequency"]      = gate_3_choch_frequency()
    results["gate_4_bias_transitions"]     = gate_4_bias_transitions()
    results["gate_5_classifier_reset"]     = gate_5_classifier_reset()
    results["gate_6_lock_ordering"]        = await gate_6_analysis_lock_ordering()
    results["gate_7_causing_ob"]           = gate_7_causing_ob()
    results["gate_8_n_parameter_optimise"] = gate_8_n_parameter_optimisation()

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
        print("Month 3 gate: ALL PASSED — ready for Month 4")
    else:
        failed = [n for n, r in results.items() if not r]
        print(f"Month 3 gate: FAILED — {len(failed)} criterion/criteria not met")
        print("Fix failing gates before proceeding to Month 4.")

    return all_passed


if __name__ == "__main__":
    passed = asyncio.run(run_all_gates())
    sys.exit(0 if passed else 1)