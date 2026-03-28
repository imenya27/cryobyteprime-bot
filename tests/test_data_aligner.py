"""Multi-timeframe alignment tests."""

from __future__ import annotations

from core.data_aligner import DataAligner
from tests.fixtures.sample_candles import make_bullish_sequence


def test_get_htf_candles_at():
    candles = make_bullish_sequence(n=20, start_price=100.0)
    ts = candles[10].timestamp
    sliced = DataAligner.get_htf_candles_at(ts, candles, lookback=5)
    assert len(sliced) == 5
    assert sliced[-1].timestamp <= ts


def test_get_candles_window():
    candles = make_bullish_sequence(n=15, start_price=100.0)
    ts = candles[9].timestamp
    sliced = DataAligner.get_candles_window(candles, ts, lookback=4)
    assert len(sliced) == 4
    assert sliced[-1].timestamp == ts


def test_align_all_timeframes():
    data = {
        "H1": make_bullish_sequence(n=12, start_price=100.0),
        "M15": make_bullish_sequence(n=30, start_price=100.0),
        "M1": make_bullish_sequence(n=80, start_price=100.0),
    }
    ts = data["M15"][15].timestamp
    aligned = DataAligner.align_all_timeframes(
        timestamp_ms=ts,
        candles_by_tf=data,
        lookbacks={"H1": 3, "M15": 10, "M1": 20},
    )
    assert len(aligned["H1"]) <= 3
    assert len(aligned["M15"]) <= 10
    assert len(aligned["M1"]) <= 20
    assert all(c.timestamp <= ts for candles in aligned.values() for c in candles)


def test_align_all_timeframes_with_prebuilt_timestamp_index():
    data = {
        "H1": make_bullish_sequence(n=12, start_price=100.0),
        "M15": make_bullish_sequence(n=30, start_price=100.0),
        "M1": make_bullish_sequence(n=80, start_price=100.0),
    }
    ts = data["M15"][15].timestamp
    index = DataAligner.build_timestamp_index(data)
    aligned = DataAligner.align_all_timeframes(
        timestamp_ms=ts,
        candles_by_tf=data,
        lookbacks={"H1": 3, "M15": 10, "M1": 20},
        timestamp_index=index,
    )
    assert len(aligned["H1"]) <= 3
    assert len(aligned["M15"]) <= 10
    assert len(aligned["M1"]) <= 20
    assert all(c.timestamp <= ts for candles in aligned.values() for c in candles)
