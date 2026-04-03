from __future__ import annotations

import pandas as pd

from src.data.integrity import has_critical_issues
from src.persistence.candle_history import (
    classify_tolerated_segments,
    detect_gaps,
    expand_timeframes_with_neighbors,
    history_missing_segments,
    rows_to_dataframe,
    runtime_window_days,
    summarize_frame_coverage,
    validate_timeframe_rows,
    window_start_ms,
)


def test_runtime_window_days_uses_shorter_m1_window() -> None:
    assert runtime_window_days("H1", history_days=365, m1_window_days=30) == 365
    assert runtime_window_days("M15", history_days=365, m1_window_days=30) == 365
    assert runtime_window_days("M1", history_days=365, m1_window_days=30) == 30


def test_window_start_ms_uses_m1_runtime_window() -> None:
    now_ms = 1_800_000_000_000
    m1_start = window_start_ms(
        now_ms=now_ms,
        timeframe="M1",
        history_days=365,
        m1_window_days=30,
    )
    h1_start = window_start_ms(
        now_ms=now_ms,
        timeframe="H1",
        history_days=365,
        m1_window_days=30,
    )
    assert now_ms - m1_start == 30 * 24 * 3600 * 1000
    assert now_ms - h1_start == 365 * 24 * 3600 * 1000


def test_detect_gaps_flags_missing_segments() -> None:
    df = pd.DataFrame(
        {
            "epoch": [1000, 1060, 1120, 1300, 1360],
            "open": [1, 1, 1, 1, 1],
            "high": [2, 2, 2, 2, 2],
            "low": [0.5, 0.5, 0.5, 0.5, 0.5],
            "close": [1.5, 1.5, 1.5, 1.5, 1.5],
        }
    )
    gaps = detect_gaps(df, "M1")
    assert len(gaps) == 1
    assert gaps[0].prev_epoch_s == 1120
    assert gaps[0].next_epoch_s == 1300
    assert gaps[0].gap_seconds == 180


def test_summarize_frame_coverage_reports_first_gap() -> None:
    df = pd.DataFrame(
        {
            "epoch": [1000, 1060, 1120, 1300, 1360],
            "open": [1, 1, 1, 1, 1],
            "high": [2, 2, 2, 2, 2],
            "low": [0.5, 0.5, 0.5, 0.5, 0.5],
            "close": [1.5, 1.5, 1.5, 1.5, 1.5],
        }
    )
    summary = summarize_frame_coverage(df, "M1")
    assert summary["row_count"] == 5
    assert summary["min_ms"] == 1_000_000
    assert summary["max_ms"] == 1_360_000
    assert summary["gap_count"] == 1
    assert summary["first_gap_prev_ms"] == 1_120_000
    assert summary["first_gap_next_ms"] == 1_300_000


def test_validate_timeframe_rows_accepts_clean_rows() -> None:
    rows = [
        {
            "symbol": "R_75",
            "timeframe": "M15",
            "open_time_ms": 1_700_000_000_000,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 1.0,
            "source": "unit_test",
        },
        {
            "symbol": "R_75",
            "timeframe": "M15",
            "open_time_ms": 1_700_000_900_000,
            "open": 101.0,
            "high": 103.0,
            "low": 100.0,
            "close": 102.0,
            "volume": 1.0,
            "source": "unit_test",
        },
    ]
    issues = validate_timeframe_rows(rows, "M15")
    assert not has_critical_issues(issues)


def test_rows_to_dataframe_dedupes_and_sorts_by_epoch() -> None:
    rows = [
        {
            "open_time_ms": 1_700_000_120_000,
            "open": 101.0,
            "high": 103.0,
            "low": 100.0,
            "close": 102.0,
        },
        {
            "open_time_ms": 1_700_000_060_000,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
        },
        {
            "open_time_ms": 1_700_000_120_000,
            "open": 101.5,
            "high": 104.0,
            "low": 100.5,
            "close": 103.0,
        },
    ]
    df = rows_to_dataframe(rows)
    assert list(df["epoch"]) == [1_700_000_060, 1_700_000_120]
    assert float(df.iloc[-1]["close"]) == 103.0


def test_expand_timeframes_with_neighbors_includes_support_frames() -> None:
    expanded = expand_timeframes_with_neighbors(("D", "M5"))
    assert expanded == ("D", "H4", "H1", "M5", "M15", "M1")


def test_classify_tolerated_segments_accepts_storage_boundary_rollover() -> None:
    day = 86_400
    start_s = 1_000_000
    end_s = start_s + (364 * day)
    rows = []
    for idx in range(364):
        epoch_s = start_s + ((idx + 1) * day)
        rows.append(
            {
                "open_time_ms": epoch_s * 1000,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
            }
        )
    df = rows_to_dataframe(rows)
    segments = history_missing_segments(
        df,
        "D",
        start_epoch_s=start_s,
        end_epoch_s=end_s,
    )
    tolerated, blocking = classify_tolerated_segments(
        segments,
        frames_by_timeframe={"D": df},
        latest_epoch_s_by_timeframe={"D": end_s + day},
        window_end_epoch_s_by_timeframe={"D": end_s},
        row_count_by_timeframe={"D": 364},
        expected_rows_by_timeframe={"D": 365},
        allow_boundary_rollover_timeframes={"D"},
    )
    assert len(tolerated) == 1
    assert tolerated[0]["timeframe"] == "D"
    assert tolerated[0]["tolerance_reason"] == "rolling_window_forward_shift"
    assert blocking == []


def test_history_missing_segments_flags_edge_gaps() -> None:
    df = pd.DataFrame(
        {
            "epoch": [1200, 1260, 1320],
            "open": [1, 1, 1],
            "high": [2, 2, 2],
            "low": [0.5, 0.5, 0.5],
            "close": [1.5, 1.5, 1.5],
        }
    )
    segments = history_missing_segments(
        df,
        "M1",
        start_epoch_s=1000,
        end_epoch_s=1500,
    )
    assert any(seg.kind == "leading" for seg in segments)
    assert any(seg.kind == "trailing" for seg in segments)
