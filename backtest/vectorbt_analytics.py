"""Optional vectorbt analytics for backtest result post-processing."""

from __future__ import annotations

from math import isnan

import pandas as pd

from backtest.engine import BacktestResult
from config import ENABLE_VECTORBT_ANALYTICS


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        out = float(value)
    except Exception:
        return default
    if isnan(out):
        return default
    return out


def _build_trade_returns(result: BacktestResult) -> pd.Series:
    if not result.trades:
        return pd.Series(dtype=float)

    balance = float(result.initial_balance)
    stamps: list[pd.Timestamp] = []
    returns: list[float] = []
    for trade in sorted(result.trades, key=lambda t: t.exit_ts):
        denom = balance if abs(balance) > 1e-12 else 1.0
        trade_return = float(trade.pnl) / denom
        balance += float(trade.pnl)
        stamps.append(pd.to_datetime(trade.exit_ts, unit="ms", utc=True))
        returns.append(trade_return)
    return pd.Series(returns, index=pd.DatetimeIndex(stamps), dtype=float)


def build_vectorbt_summary(result: BacktestResult) -> str | None:
    """Return a compact vectorbt-based metrics block when available."""
    if not ENABLE_VECTORBT_ANALYTICS:
        return None
    if not result.trades:
        return None

    try:
        import vectorbt  # noqa: F401  # Registers pandas accessor.
    except Exception:
        return None

    returns = _build_trade_returns(result)
    if returns.empty:
        return None

    try:
        returns_accessor = returns.vbt.returns(freq="15min")
        total_return_pct = _safe_float(returns_accessor.total()) * 100.0
        max_drawdown_pct = _safe_float(returns_accessor.max_drawdown()) * 100.0
        sharpe = _safe_float(returns_accessor.sharpe_ratio())
        sortino = _safe_float(returns_accessor.sortino_ratio())
    except Exception:
        return None

    lines = [
        "",
        "[Vectorbt Analytics]",
        f"  Total Return : {total_return_pct:>7.2f}%",
        f"  Max Drawdown : {max_drawdown_pct:>7.2f}%",
        f"  Sharpe Ratio : {sharpe:>7.2f}",
        f"  Sortino      : {sortino:>7.2f}",
    ]
    return "\n".join(lines)
