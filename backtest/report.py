"""Backtest reporting utilities."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

from backtest.engine import BacktestResult
from backtest.vectorbt_analytics import build_vectorbt_summary
from config import LOG_DIR


class BacktestReport:
    """Render and persist backtest summary output."""

    @staticmethod
    def _fmt_ts(ts: int) -> str:
        if ts <= 0:
            return "-"
        return datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")

    @staticmethod
    def generate(result: BacktestResult) -> str:
        """Print and save a compact report."""
        trades = result.trades
        wins = [t for t in trades if t.pnl > 0]
        losses = [t for t in trades if t.pnl <= 0]
        win_rate = (len(wins) / len(trades) * 100.0) if trades else 0.0

        model_a = [t for t in trades if t.model == "A"]
        model_b = [t for t in trades if t.model == "B"]
        model_a_wr = (sum(1 for t in model_a if t.pnl > 0) / len(model_a) * 100.0) if model_a else 0.0
        model_b_wr = (sum(1 for t in model_b if t.pnl > 0) / len(model_b) * 100.0) if model_b else 0.0

        best = max(trades, key=lambda t: t.pnl, default=None)
        worst = min(trades, key=lambda t: t.pnl, default=None)
        rr_values = [t.signal.rr_ratio for t in trades]
        avg_rr = (sum(rr_values) / len(rr_values)) if rr_values else 0.0
        max_rr = max(rr_values) if rr_values else 0.0
        min_rr = min(rr_values) if rr_values else 0.0

        report = "\n".join(
            [
                "╔══════════════════════════════════════════════════════╗",
                "║         R_75 ICT/SMC BACKTEST REPORT                 ║",
                "╠══════════════════════════════════════════════════════╣",
                f"║ Period         : {BacktestReport._fmt_ts(result.start_ts)} -> {BacktestReport._fmt_ts(result.end_ts):<19}║",
                f"║ Total Signals  : {len(trades):<37}║",
                f"║ Model A        : {len(model_a):<3} signals  Win Rate: {model_a_wr:>5.1f}%      ║",
                f"║ Model B        : {len(model_b):<3} signals  Win Rate: {model_b_wr:>5.1f}%      ║",
                "╠══════════════════════════════════════════════════════╣",
                f"║ Overall Win    : {win_rate:>5.1f}%                              ║",
                f"║ Total PnL      : ${result.total_pnl:>10.2f} ({result.total_pnl_pct:>6.2f}%)            ║",
                f"║ Best Trade     : ${best.pnl:>10.2f}                          ║" if best else "║ Best Trade     : $0.00                                 ║",
                f"║ Worst Trade    : ${worst.pnl:>10.2f}                          ║" if worst else "║ Worst Trade    : $0.00                                 ║",
                f"║ Avg RR         : {avg_rr:>6.2f}:1                            ║",
                f"║ Max RR         : {max_rr:>6.2f}:1                            ║",
                f"║ Min RR         : {min_rr:>6.2f}:1                            ║",
                "╠══════════════════════════════════════════════════════╣",
                f"║ Iterations     : {result.diagnostics.get('iterations_total', 0):<37}║",
                f"║ Windows Ready  : {result.diagnostics.get('iterations_with_windows', 0):<37}║",
                f"║ Pool Windows   : {result.diagnostics.get('iterations_with_pools', 0):<37}║",
                f"║ A Candidates   : {result.diagnostics.get('model_a_candidates', 0):<37}║",
                f"║ A Conf Pass    : {result.diagnostics.get('model_a_confluence_pass', 0):<37}║",
                f"║ A Signals      : {result.diagnostics.get('model_a_signals', 0):<37}║",
                f"║ Sweeps         : {result.diagnostics.get('sweeps_detected', 0):<37}║",
                f"║ Sweeps Added   : {result.diagnostics.get('sweeps_pending_added', 0):<37}║",
                f"║ Sweeps Max Q   : {result.diagnostics.get('sweeps_pending_max_active', 0):<37}║",
                f"║ Sweeps Expired : {result.diagnostics.get('sweeps_pending_expired', 0):<37}║",
                f"║ B Candidates   : {result.diagnostics.get('model_b_candidates', 0):<37}║",
                f"║ B Evaluations  : {result.diagnostics.get('model_b_evaluations', 0):<37}║",
                f"║ B Signals      : {result.diagnostics.get('model_b_signals', 0):<37}║",
                f"║ B Reject CHoCH : {result.diagnostics.get('model_b_reject_no_choch', 0):<37}║",
                f"║ B Reject Zone  : {result.diagnostics.get('model_b_reject_no_fvg_or_ob', 0):<37}║",
                f"║ B Reject Other : {result.diagnostics.get('model_b_reject_other', 0):<37}║",
                "╚══════════════════════════════════════════════════════╝",
            ]
        )

        vbt_summary = build_vectorbt_summary(result)
        full_report = report if not vbt_summary else f"{report}\n{vbt_summary}"

        try:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8")
            print(full_report)
        except UnicodeEncodeError:
            fallback = (
                full_report.replace("╔", "+")
                .replace("╗", "+")
                .replace("╚", "+")
                .replace("╝", "+")
                .replace("╠", "+")
                .replace("╣", "+")
                .replace("═", "-")
                .replace("║", "|")
            )
            print(fallback)
        os.makedirs(LOG_DIR, exist_ok=True)
        report_path = os.path.join(LOG_DIR, "backtest_report.txt")
        with open(report_path, "w", encoding="utf-8") as handle:
            handle.write(full_report + "\n")
        return full_report
