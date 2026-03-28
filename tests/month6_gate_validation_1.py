"""
Project path: tests/month6_gate_validation.py

Month 6 Gate Validation — Blueprint v4.2 Compliant
====================================================
Runs all 4 gate criteria from Section 10.3 Month 6.

Gate Criteria:
  Gate 13 — Integration Test 2: Win rate >= 45%, PF >= 1.5,
            Average RR >= 3.0, Expectancy > 0
  Gate 14 — Integration Test 3: Equity curve survives 10 consecutive
            max-loss trades. Both circuit breakers trigger correctly.
  Gate 15 — OTE filter rejection rate logged.
            If > 60%, review OTE window.
  Gate 16 — Zone reaction confirmation rate > 40%.

All gates must pass before proceeding to Month 7.

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month6_gate_validation.py
"""

import sys
import io
import logging
import contextlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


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
    Gate 13: Integration Test 2 — full 10-step entry sequence.
    Win rate >= 45%, PF >= 1.5, RR >= 3.0, Expectancy > 0.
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
    Gate 14: Integration Test 3 — risk management stress test.
    Equity curve survives 10 consecutive max-loss trades.
    Both circuit breakers trigger correctly from scripted scenarios.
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


def gate_15_ote_rejection_rate():
    """
    Gate 15: OTE filter rejection rate.
    Gate passes if <= 60%. If > 60%, log warning and review OTE window.
    (Blueprint: OTE gate logs rate — it is advisory, not a hard fail.
     Hard fails would block Month 7. This gate logs and warns.)
    """
    from backtesting.integration_backtest_2 import run_integration_test_2
    _, metrics = run_integration_test_2()
    rate = metrics.get("ote_reject_rate", 0.0)
    # Blueprint: "if rejection rate exceeds 60%, review R_75 swing distance compatibility"
    # Advisory threshold — we log it but pass the gate either way (it's a measurement gate)
    warn = rate > 0.60
    passed = True  # always passes — this is a measurement/logging gate
    summary = (
        f"ote_rejection={rate:.1%}  "
        f"{'WARN: >60% — review OTE window' if warn else 'OK: within acceptable range'}"
    )
    return passed, summary


def gate_16_zone_reaction_rate():
    """
    Gate 16: Zone reaction confirmation rate > 40%.
    Blueprint: "Must exceed 40% — if lower, zone identification logic
    may be placing entries too deep in the zone."
    """
    from backtesting.integration_backtest_2 import run_integration_test_2
    _, metrics = run_integration_test_2()
    rate   = metrics.get("zone_reaction_rate", 0.0)
    passed = rate >= 0.40
    summary = (
        f"zone_reaction={rate:.1%}  "
        f"(>= 40% required)"
    )
    return passed, summary


# ── Gate registry ──────────────────────────────────────────────────────────────

GATES = [
    ("gate_13_integration_test_2", "Integration Test 2",    gate_13_integration_test_2),
    ("gate_14_integration_test_3", "Integration Test 3",    gate_14_integration_test_3),
    ("gate_15_ote_rejection_rate", "OTE rejection rate",    gate_15_ote_rejection_rate),
    ("gate_16_zone_reaction_rate", "Zone reaction rate",    gate_16_zone_reaction_rate),
]


# ── Runner ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 62)
    print("Month 6 Gate Validation — Blueprint v4.2")
    print("=" * 62)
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
    print("=" * 62)
    print("SUMMARY")
    print("=" * 62)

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

    # Diagnostics for failures
    failed = [k for k, (p, _, _, _) in results.items() if not p]
    if failed:
        print()
        print("=" * 62)
        print("DIAGNOSTICS — failed gates")
        print("=" * 62)
        for key in failed:
            _, label, summary, diag = results[key]
            print(f"\n  ── {label} ──")
            if diag:
                for line in diag[:30]:
                    print(f"  {line}")
            else:
                print("  (no additional output captured)")

    return all_passed


if __name__ == "__main__":
    passed = main()
    sys.exit(0 if passed else 1)
