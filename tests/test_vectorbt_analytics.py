"""Vectorbt analytics adapter tests."""

from __future__ import annotations

from types import SimpleNamespace

from backtest.vectorbt_analytics import _build_trade_returns, build_vectorbt_summary


def _sample_result():
    trades = [
        SimpleNamespace(exit_ts=1_000, pnl=100.0),
        SimpleNamespace(exit_ts=2_000, pnl=-25.0),
        SimpleNamespace(exit_ts=3_000, pnl=50.0),
    ]
    return SimpleNamespace(initial_balance=10_000.0, trades=trades)


def test_build_trade_returns_shape():
    result = _sample_result()
    returns = _build_trade_returns(result)
    assert len(returns) == 3
    assert returns.index.is_monotonic_increasing


def test_build_vectorbt_summary_without_trades_returns_none():
    result = SimpleNamespace(initial_balance=10_000.0, trades=[])
    assert build_vectorbt_summary(result) is None


def test_build_vectorbt_summary_optional():
    result = _sample_result()
    summary = build_vectorbt_summary(result)
    assert summary is None or "[Vectorbt Analytics]" in summary

