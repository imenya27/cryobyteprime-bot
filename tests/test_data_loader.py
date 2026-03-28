"""CSV loading, normalization, and epoch conversion tests."""

from __future__ import annotations

import pandas as pd

from core.data_loader import CSVDataLoader, detect_epoch_format, epoch_to_ms, normalise_columns


def test_load_all_timeframes(real_candles):
    for tf in ("H4", "H1", "M15", "M5", "M1"):
        assert tf in real_candles
        assert len(real_candles[tf]) > 0


def test_epoch_detection_seconds():
    assert detect_epoch_format(1704067200) == "seconds"


def test_epoch_detection_milliseconds():
    assert detect_epoch_format(1704067200000) == "milliseconds"


def test_epoch_to_ms_seconds():
    assert epoch_to_ms(1704067200) == 1704067200000


def test_epoch_to_ms_milliseconds():
    assert epoch_to_ms(1704067200000) == 1704067200000


def test_all_timestamps_are_ms(real_candles):
    assert all(c.timestamp > 1e12 for candles in real_candles.values() for c in candles)


def test_candles_sorted_ascending(real_candles):
    for candles in real_candles.values():
        timestamps = [c.timestamp for c in candles]
        assert timestamps == sorted(timestamps)


def test_no_negative_prices(real_candles):
    for candles in real_candles.values():
        for candle in candles:
            assert candle.open > 0
            assert candle.high > 0
            assert candle.low > 0
            assert candle.close > 0


def test_high_gte_low(real_candles):
    for candles in real_candles.values():
        for candle in candles:
            assert candle.high >= candle.low


def test_candle_count_reasonable(real_candles):
    assert len(real_candles["H4"]) >= 400
    assert len(real_candles["H1"]) >= 1500
    assert len(real_candles["M15"]) >= 6000
    assert len(real_candles["M5"]) >= 18000
    assert len(real_candles["M1"]) >= 90000


def test_column_normalisation():
    df = pd.DataFrame(
        {
            "epoch": [1704067200],
            "open": [100.0],
            "high": [101.0],
            "low": [99.0],
            "close": [100.5],
        }
    )
    normalized = normalise_columns(df)
    assert "timestamp" in normalized.columns


def test_invalid_rows_dropped(tmp_path):
    path = tmp_path / "15m.csv"
    path.write_text(
        "epoch,open,high,low,close\n"
        "1704067200,100,99,101,100\n"  # invalid high < low
        "1704068100,100,101,99,100\n",
        encoding="utf-8",
    )
    loader = CSVDataLoader()
    candles = loader.load_csv(str(path), "M15")
    assert len(candles) == 1


def test_duplicate_timestamps_handled(tmp_path):
    path = tmp_path / "15m.csv"
    path.write_text(
        "epoch,open,high,low,close\n"
        "1704067200,100,101,99,100\n"
        "1704067200,101,102,100,101\n",
        encoding="utf-8",
    )
    loader = CSVDataLoader()
    candles = loader.load_csv(str(path), "M15")
    assert len(candles) == 1
    assert candles[0].open == 101.0

