from __future__ import annotations

import sys
import types

import pandas as pd

if "structlog" not in sys.modules:
    class _DummyLogger:
        def info(self, *args, **kwargs):
            return None

        def warning(self, *args, **kwargs):
            return None

        def error(self, *args, **kwargs):
            return None

    sys.modules["structlog"] = types.SimpleNamespace(
        get_logger=lambda *args, **kwargs: _DummyLogger()
    )

from main_strategy_live import _partition_runtime_gaps, _critical_lookback_bars_by_label
from src.persistence.candle_history import GapInfo


def test_partition_runtime_gaps_marks_recent_as_critical():
    frames = {
        "1m": pd.DataFrame({"epoch": [1_000, 1_060, 1_120, 1_180, 1_240]}),
        "15m": pd.DataFrame({"epoch": [900, 1800, 2700]}),
    }
    lookbacks = _critical_lookback_bars_by_label()
    gaps = [
        GapInfo(timeframe="M1", prev_epoch_s=1_120, next_epoch_s=1_300, gap_seconds=180),
        GapInfo(timeframe="M15", prev_epoch_s=900, next_epoch_s=1800, gap_seconds=900),
    ]
    critical, historical = _partition_runtime_gaps(
        gaps=gaps,
        frames=frames,
        lookback_bars_by_label=lookbacks,
        tail_buffer_bars=2,
    )
    assert critical
    assert all(gap in critical for gap in gaps)
    assert historical == []
