#!/usr/bin/env python3
"""Run the AGENT.md backtest pipeline."""

from __future__ import annotations

from backtest.engine import BacktestEngine
from backtest.report import BacktestReport
from config import DATA_DIR
from core.data_loader import CSVDataLoader


if __name__ == "__main__":
    loader = CSVDataLoader()
    candles = loader.load_all(DATA_DIR)
    engine = BacktestEngine(candles, initial_balance=10000.0)
    result = engine.run()
    BacktestReport.generate(result)

