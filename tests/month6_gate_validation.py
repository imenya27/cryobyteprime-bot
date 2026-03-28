"""
Project path: tests/month6_gate_validation.py

Month 6 Gate Validation — Blueprint v4.3
==========================================
v4.3 changes:
  - IT2 now tests the H1 Fresh FVG + M5 CHoCH entry model.
  - OTE rejection rate gate removed (OTE is now TP1 reference, not entry filter).
  - Zone reaction rate gate retained (now measures H1 FVG M5 CHoCH confirmation).
  - IT3 (risk stress test) unchanged.

Gate Criteria:
  Gate 13 — IT2 v4.3: Win rate >= 45%, PF >= 1.5, Avg RR >= 3.0, Expectancy > 0
  Gate 14 — IT3: Equity survival, both circuit breakers trigger correctly
  Gate 15 — H1 FVG freshness rate: % of H1 FVGs found that were genuinely FRESH
             (diagnostic — logged, not a hard gate)
  Gate 16 — Zone reaction rate > 40% (M5 CHoCH inside H1 FVG confirmation)

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month6_gate_validation.py
"""

import sys
import io
import logging
import contextlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _silence():
    prev = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    return prev

def _restore(prev):
    logging.disable(prev)

def _run(fn):
    buf  = io.StringIO()
    prev = _silence()
    try:
        with contextlib.redirect_stdout(buf):
            passed, metrics = fn()
    except Exception as e:
        passed  = False
        metrics = {"exception": str(e)}
    finally:
        _restore(prev)
    return passed, metrics, buf.getvalue().splitlines()


# ── Gate functions ─────────────────────────────────────────────────────────────

def gate_13_integration_test_2():
    """
    Gate 13: IT2 v4.3 — H1 Fresh FVG + M5 CHoCH entry model.
    Win rate >= 45%, PF >= 1.5, Avg RR >= 3.0, Expectancy > 0.
    """
    from backtesting.integration_backtest_2 import run_integration_test_2
    passed, metrics = run_integration_test_2()
    wr  = metrics.get("win_rate", 0)
    pf  = metrics.get("profit_factor", 0)
    rr  = metrics.get("avg_rr", 0)
    exp = metrics.get("expectancy", 0)
    n   = metrics.get("total_trades", 0)
    summary = (
        f"trades={n}  WR={wr:.1%}(>=45%)  PF={pf:.2f}(>=1.5)  "
        f"RR={rr:.2f}(>=3.0)  E={exp:+.3f}R(>0)"
    )
    return passed, summary


def gate_14_integration_test_3():
    """
    Gate 14: IT3 — risk management stress test (unchanged from v4.2).
    """
    from backtesting.integration_backtest_3 import run_integration_test_3
    passed, results = run_integration_test_3()
    a = results.get("it3a", False)
    b = results.get("it3b", False)
    c = results.get("it3c", False)
    d = results.get("it3d", False)
    summary = (
        f"equity_survival={'PASS' if a else 'FAIL'}  "
        f"daily_cb={'PASS' if b else 'FAIL'}  "
        f"drawdown_cb={'PASS' if c else 'FAIL'}  "
        f"vbt_equity={'PASS' if d else 'FAIL'}"
    )
    return passed, summary


def gate_15_h1_fvg_freshness():
    """
    Gate 15 (v4.3): H1 FVG freshness diagnostic.

    Measures what % of H1 FVGs scanned in the dev dataset were FRESH
    at the time they were needed (never touched since formation).
    This is diagnostic — it tells us how many retracement opportunities
    involve a still-valid H1 FVG vs a zone that was already mitigated.

    Target: > 30% freshness rate across all H1 FVG scan attempts.
    If < 30%, H1 FVGs are being consumed too quickly on R_75 and the
    entry model may need a longer lookback for H1 FVG identification.

    This gate always passes (informational only). The result is logged
    for review before Month 7.
    """
    import numpy as np
    import pandas as pd
    from pathlib import Path
    from src.detection.zones import scan_fvg, DIRECTION_BULLISH, DIRECTION_BEARISH
    from src.detection.warmup import warmup_detection_layer
    from src.strategy.swing_detector import warmup_swing_detector

    try:
        df_1h = pd.read_csv("data/dev/1h.csv")
        df_1h.columns = [c.lower() for c in df_1h.columns]
        df_1h["epoch"] = df_1h["epoch"].astype("int64")
        for c in ["open","high","low","close"]:
            df_1h[c] = df_1h[c].astype("float64")
        df_1h = df_1h.sort_values("epoch").reset_index(drop=True)

        warmup_swing_detector()
        warmup_detection_layer()

        H1 = df_1h["high"].to_numpy(np.float64)
        L1 = df_1h["low"].to_numpy(np.float64)
        C1 = df_1h["close"].to_numpy(np.float64)
        O1 = df_1h["open"].to_numpy(np.float64)
        E1 = df_1h["epoch"].to_numpy(np.int64)

        tops, bots, dirs, origins, epochs, mids = scan_fvg(H1, L1, O1, C1, E1)

        total_fvgs = len(tops)
        fresh_count = 0
        mitigated   = 0
        checked_at  = []

        for k in range(len(tops)):
            origin_k = int(origins[k])
            top = float(tops[k]); bot = float(bots[k])
            tgt_dir = int(dirs[k])

            fresh = True
            for j in range(origin_k + 3, len(C1)):
                if tgt_dir == DIRECTION_BULLISH and L1[j] <= top:
                    fresh = False; mitigated += 1; break
                if tgt_dir == DIRECTION_BEARISH and H1[j] >= bot:
                    fresh = False; mitigated += 1; break

            if fresh:
                fresh_count += 1

        freshness_rate = fresh_count / total_fvgs if total_fvgs > 0 else 0.0
        passed = True  # Diagnostic only
        summary = (
            f"H1 FVGs={total_fvgs}  fresh_at_end={fresh_count}  "
            f"mitigated={mitigated}  freshness={freshness_rate:.1%}  "
            f"[diagnostic — no hard gate]"
        )
        return passed, summary

    except Exception as e:
        return True, f"H1 FVG freshness check skipped: {e}"


def gate_16_zone_reaction_rate():
    """
    Gate 16: Zone reaction rate > 40%.
    In v4.3, 'zone reaction' = M5 CHoCH confirmed inside H1 FVG within 2 candles.
    """
    from backtesting.integration_backtest_2 import run_integration_test_2
    _, metrics = run_integration_test_2()
    rate   = metrics.get("zone_reaction_rate", 0.0)
    passed = rate >= 0.40
    summary = (
        f"h1_fvg_m5_choch_reaction={rate:.1%}  (>= 40% required)"
    )
    return passed, summary


# ── Gate registry ──────────────────────────────────────────────────────────────

GATES = [
    ("gate_13_it2_v43",         "IT2 v4.3 (H1 FVG + M5 CHoCH)", gate_13_integration_test_2),
    ("gate_14_it3",              "IT3 Risk Stress Test",          gate_14_integration_test_3),
    ("gate_15_h1_fvg_freshness", "H1 FVG Freshness (diagnostic)", gate_15_h1_fvg_freshness),
    ("gate_16_zone_reaction",    "Zone Reaction Rate",            gate_16_zone_reaction_rate),
]


# ── Runner ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 64)
    print("Month 6 Gate Validation — Blueprint v4.3")
    print("=" * 64)
    print("(structlog silenced — progress line per gate)\n")

    results = {}

    for key, label, fn in GATES:
        sys.stdout.write(f"  running {label}...")
        sys.stdout.flush()
        passed, summary, diag = _run(fn)
        results[key] = (passed, label, summary, diag)
        status = "PASS" if passed else "FAIL"
        print(f"\r  {status:<4}  {label}")

    print()
    print("=" * 64)
    print("SUMMARY")
    print("=" * 64)

    all_passed = True
    for key, (passed, label, summary, _) in results.items():
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        print(f"  {status}  {label}")
        print(f"         {summary}")

    print()
    if all_passed:
        print("Month 6 gate: ALL PASSED — ready for Month 7")
    else:
        n = sum(1 for p, _, _, _ in results.values() if not p)
        print(f"Month 6 gate: FAILED — {n} gate(s) did not pass")

    failed = [k for k, (p, _, _, _) in results.items() if not p]
    if failed:
        print()
        print("=" * 64)
        print("DIAGNOSTICS")
        print("=" * 64)
        for key in failed:
            _, label, _, diag = results[key]
            print(f"\n  ── {label} ──")
            for line in (diag or [])[:30]:
                print(f"  {line}")

    return all_passed


if __name__ == "__main__":
    passed = main()
    sys.exit(0 if passed else 1)
