"""
Project path: src/persistence/candle_history.py

Helpers for candle warehouse normalization, retention windows, and gap checks.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Iterable

import pandas as pd

from core.candle import Candle
from src.data.integrity import validate_candle_data


SUPPORTED_STORAGE_TIMEFRAMES = ("D", "H4", "H1", "M15", "M5", "M1")
DEFAULT_STORAGE_TIMEFRAMES = SUPPORTED_STORAGE_TIMEFRAMES
DEFAULT_REQUIRED_TIMEFRAMES = ("H1", "M15", "M1")
# Backward-compatible default for call sites that do not pass timeframes explicitly.
STORAGE_TIMEFRAMES = DEFAULT_STORAGE_TIMEFRAMES
TF_SECONDS = {"D": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300, "M1": 60}
LABEL_TO_TF = {
    "1d": "D",
    "d": "D",
    "4h": "H4",
    "1h": "H1",
    "15m": "M15",
    "5m": "M5",
    "1m": "M1",
}
TF_TO_LABEL = {"D": "1d", "H4": "4h", "H1": "1h", "M15": "15m", "M5": "5m", "M1": "1m"}
TOLERANCE_NEIGHBORS = {
    "M1": ("M15", "H1"),
    "M5": ("M15", "M1", "H1"),
    "M15": ("H1", "M5", "M1"),
    "H1": ("H4", "M15", "M5", "M1"),
    "H4": ("D", "H1", "M15"),
    "D": ("H4", "H1"),
}


@dataclass(frozen=True)
class GapInfo:
    timeframe: str
    prev_epoch_s: int
    next_epoch_s: int
    gap_seconds: int


@dataclass(frozen=True)
class MissingSegment:
    timeframe: str
    start_epoch_s: int
    end_epoch_s: int
    kind: str
    gap_seconds: int


def normalize_timeframe(value: str) -> str:
    key = str(value).strip()
    if key in SUPPORTED_STORAGE_TIMEFRAMES:
        return key
    if key in LABEL_TO_TF:
        return LABEL_TO_TF[key]
    key_upper = key.upper()
    if key_upper in SUPPORTED_STORAGE_TIMEFRAMES:
        return key_upper
    raise ValueError(f"Unsupported timeframe: {value!r}")


def parse_timeframes(
    raw: str | None,
    *,
    default: tuple[str, ...] = DEFAULT_REQUIRED_TIMEFRAMES,
) -> tuple[str, ...]:
    source = str(raw or "").strip()
    if not source:
        return tuple(default)
    seen: set[str] = set()
    parsed: list[str] = []
    for token in source.split(","):
        key = token.strip()
        if not key:
            continue
        tf = normalize_timeframe(key)
        if tf in seen:
            continue
        seen.add(tf)
        parsed.append(tf)
    if not parsed:
        return tuple(default)
    return tuple(parsed)


def timeframe_seconds(timeframe: str) -> int:
    return TF_SECONDS[normalize_timeframe(timeframe)]


def expand_timeframes_with_neighbors(
    timeframes: Iterable[str],
    *,
    neighbors: dict[str, tuple[str, ...]] | None = None,
) -> tuple[str, ...]:
    candidate_map = neighbors or TOLERANCE_NEIGHBORS
    expanded: list[str] = []
    seen: set[str] = set()
    for raw_tf in timeframes:
        tf = normalize_timeframe(raw_tf)
        if tf not in seen:
            seen.add(tf)
            expanded.append(tf)
        for neighbor_tf in candidate_map.get(tf, ()):
            tf_neighbor = normalize_timeframe(neighbor_tf)
            if tf_neighbor in seen:
                continue
            seen.add(tf_neighbor)
            expanded.append(tf_neighbor)
    return tuple(expanded)


def runtime_window_days(timeframe: str, history_days: int, m1_window_days: int) -> int:
    tf = normalize_timeframe(timeframe)
    if tf == "M1":
        return max(1, int(m1_window_days))
    return max(1, int(history_days))


def window_start_ms(
    now_ms: int,
    timeframe: str,
    history_days: int,
    m1_window_days: int,
) -> int:
    days = runtime_window_days(timeframe, history_days=history_days, m1_window_days=m1_window_days)
    return int(now_ms - days * 24 * 3600 * 1000)


def candle_row_from_stream(
    *,
    symbol: str,
    label: str,
    candle: dict,
    source: str,
) -> dict:
    tf = normalize_timeframe(label)
    epoch_s = int(candle["epoch"])
    return {
        "symbol": symbol,
        "timeframe": tf,
        "open_time_ms": int(epoch_s * 1000),
        "open": float(candle["open"]),
        "high": float(candle["high"]),
        "low": float(candle["low"]),
        "close": float(candle["close"]),
        "volume": float(candle.get("volume", 1.0)),
        "source": source,
    }


def candle_row_from_model(
    *,
    symbol: str,
    candle: Candle,
    source: str,
) -> dict:
    tf = normalize_timeframe(candle.timeframe)
    return {
        "symbol": symbol,
        "timeframe": tf,
        "open_time_ms": int(candle.timestamp),
        "open": float(candle.open),
        "high": float(candle.high),
        "low": float(candle.low),
        "close": float(candle.close),
        "volume": float(candle.volume),
        "source": source,
    }


def rows_to_dataframe(rows: Iterable[dict]) -> pd.DataFrame:
    df = pd.DataFrame(list(rows))
    if df.empty:
        return pd.DataFrame(columns=["epoch", "open", "high", "low", "close"])
    if "open_time_ms" in df.columns:
        df["epoch"] = (df["open_time_ms"].astype("int64") // 1000).astype("int64")
    elif "epoch" in df.columns:
        df["epoch"] = df["epoch"].astype("int64")
    else:
        raise ValueError("rows_to_dataframe expects open_time_ms or epoch column")
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = (
        df[["epoch", "open", "high", "low", "close"]]
        .dropna()
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
        .reset_index(drop=True)
    )
    return df


def validate_timeframe_rows(rows: Iterable[dict], timeframe: str) -> list[dict]:
    tf = normalize_timeframe(timeframe)
    df = rows_to_dataframe(rows)
    return validate_candle_data(df, granularity_seconds=TF_SECONDS[tf])


def detect_gaps(df: pd.DataFrame, timeframe: str) -> list[GapInfo]:
    tf = normalize_timeframe(timeframe)
    if df is None or df.empty or len(df) < 2:
        return []
    frame = (
        df[["epoch"]]
        .dropna()
        .astype({"epoch": "int64"})
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
        .reset_index(drop=True)
    )
    step = TF_SECONDS[tf]
    threshold = int(step * 1.5)
    diffs = frame["epoch"].diff().fillna(step).astype("int64")
    gaps: list[GapInfo] = []
    for idx, gap in enumerate(diffs.iloc[1:], start=1):
        if int(gap) <= threshold:
            continue
        prev_epoch = int(frame.iloc[idx - 1]["epoch"])
        next_epoch = int(frame.iloc[idx]["epoch"])
        gaps.append(
            GapInfo(
                timeframe=tf,
                prev_epoch_s=prev_epoch,
                next_epoch_s=next_epoch,
                gap_seconds=int(gap),
            )
        )
    return gaps


def summarize_frame_coverage(df: pd.DataFrame | None, timeframe: str) -> dict[str, int | None]:
    tf = normalize_timeframe(timeframe)
    if df is None or df.empty:
        return {
            "row_count": 0,
            "min_ms": None,
            "max_ms": None,
            "gap_count": 0,
            "first_gap_prev_ms": None,
            "first_gap_next_ms": None,
        }

    frame = (
        df[["epoch"]]
        .dropna()
        .astype({"epoch": "int64"})
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
        .reset_index(drop=True)
    )
    gaps = detect_gaps(frame, tf)
    first_gap = gaps[0] if gaps else None
    return {
        "row_count": int(len(frame)),
        "min_ms": int(frame.iloc[0]["epoch"]) * 1000 if len(frame) else None,
        "max_ms": int(frame.iloc[-1]["epoch"]) * 1000 if len(frame) else None,
        "gap_count": int(len(gaps)),
        "first_gap_prev_ms": int(first_gap.prev_epoch_s) * 1000 if first_gap else None,
        "first_gap_next_ms": int(first_gap.next_epoch_s) * 1000 if first_gap else None,
    }


def history_missing_segments(
    df: pd.DataFrame,
    timeframe: str,
    *,
    start_epoch_s: int,
    end_epoch_s: int,
) -> list[MissingSegment]:
    tf = normalize_timeframe(timeframe)
    step = TF_SECONDS[tf]
    if end_epoch_s < start_epoch_s:
        return []

    if df is None or df.empty:
        return [
            MissingSegment(
                timeframe=tf,
                start_epoch_s=int(start_epoch_s),
                end_epoch_s=int(end_epoch_s),
                kind="empty",
                gap_seconds=int(end_epoch_s - start_epoch_s),
            )
        ]

    frame = (
        df[["epoch"]]
        .dropna()
        .astype({"epoch": "int64"})
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
        .reset_index(drop=True)
    )
    if frame.empty:
        return [
            MissingSegment(
                timeframe=tf,
                start_epoch_s=int(start_epoch_s),
                end_epoch_s=int(end_epoch_s),
                kind="empty",
                gap_seconds=int(end_epoch_s - start_epoch_s),
            )
        ]

    epochs = frame["epoch"].astype("int64").tolist()
    segments: list[MissingSegment] = []
    first_epoch = int(epochs[0])
    last_epoch = int(epochs[-1])

    if first_epoch > int(start_epoch_s):
        segments.append(
            MissingSegment(
                timeframe=tf,
                start_epoch_s=int(start_epoch_s),
                end_epoch_s=first_epoch,
                kind="leading",
                gap_seconds=max(0, first_epoch - int(start_epoch_s)),
            )
        )

    for gap in detect_gaps(frame, tf):
        segments.append(
            MissingSegment(
                timeframe=tf,
                start_epoch_s=int(gap.prev_epoch_s),
                end_epoch_s=int(gap.next_epoch_s),
                kind="internal",
                gap_seconds=int(gap.gap_seconds),
            )
        )

    if last_epoch < int(end_epoch_s):
        segments.append(
            MissingSegment(
                timeframe=tf,
                start_epoch_s=last_epoch,
                end_epoch_s=int(end_epoch_s),
                kind="trailing",
                gap_seconds=max(0, int(end_epoch_s) - last_epoch),
            )
        )

    return segments


def frame_is_contiguous_across_interval(
    df: pd.DataFrame,
    timeframe: str,
    *,
    start_epoch_s: int,
    end_epoch_s: int,
) -> bool:
    tf = normalize_timeframe(timeframe)
    if df is None or df.empty:
        return False
    frame = (
        df[["epoch"]]
        .dropna()
        .astype({"epoch": "int64"})
        .drop_duplicates(subset="epoch", keep="last")
        .sort_values("epoch")
        .reset_index(drop=True)
    )
    if frame.empty:
        return False

    epochs = frame["epoch"].astype("int64").tolist()
    left_idx = bisect_right(epochs, int(start_epoch_s)) - 1
    right_idx = bisect_left(epochs, int(end_epoch_s))
    if left_idx < 0 or right_idx >= len(epochs) or left_idx > right_idx:
        return False

    step = TF_SECONDS[tf]
    window = epochs[left_idx : right_idx + 1]
    if not window:
        return False

    previous = int(window[0])
    for current in window[1:]:
        current_int = int(current)
        if current_int - previous > step:
            return False
        previous = current_int
    return True


def classify_tolerated_segments(
    segments: Iterable[MissingSegment],
    *,
    frames_by_timeframe: dict[str, pd.DataFrame],
    neighbors: dict[str, tuple[str, ...]] | None = None,
    latest_epoch_s_by_timeframe: dict[str, int | None] | None = None,
    window_end_epoch_s_by_timeframe: dict[str, int] | None = None,
    row_count_by_timeframe: dict[str, int] | None = None,
    expected_rows_by_timeframe: dict[str, int] | None = None,
    allow_boundary_rollover_timeframes: set[str] | None = None,
) -> tuple[list[dict], list[MissingSegment]]:
    candidate_map = neighbors or TOLERANCE_NEIGHBORS
    tolerated: list[dict] = []
    blocking: list[MissingSegment] = []

    for segment in segments:
        supported_by = None
        for neighbor_tf in candidate_map.get(segment.timeframe, ()):
            neighbor_frame = frames_by_timeframe.get(neighbor_tf)
            if neighbor_frame is None or neighbor_frame.empty:
                continue
            if frame_is_contiguous_across_interval(
                neighbor_frame,
                neighbor_tf,
                start_epoch_s=segment.start_epoch_s,
                end_epoch_s=segment.end_epoch_s,
            ):
                supported_by = neighbor_tf
                break
        tolerance_reason = None
        if (
            supported_by is None
            and allow_boundary_rollover_timeframes
            and segment.timeframe in allow_boundary_rollover_timeframes
        ):
            latest_epoch_s = (latest_epoch_s_by_timeframe or {}).get(segment.timeframe)
            window_end_epoch_s = (window_end_epoch_s_by_timeframe or {}).get(segment.timeframe)
            row_count = (row_count_by_timeframe or {}).get(segment.timeframe)
            expected_rows = (expected_rows_by_timeframe or {}).get(segment.timeframe)
            step = TF_SECONDS[segment.timeframe]
            if (
                segment.kind == "leading"
                and int(segment.gap_seconds) <= int(step)
                and latest_epoch_s is not None
                and window_end_epoch_s is not None
                and row_count is not None
                and expected_rows is not None
                and int(latest_epoch_s) > int(window_end_epoch_s)
                and int(latest_epoch_s) <= int(window_end_epoch_s) + int(step)
                and int(row_count) >= max(0, int(expected_rows) - 1)
            ):
                tolerance_reason = "rolling_window_forward_shift"

        if supported_by is None and tolerance_reason is None:
            blocking.append(segment)
            continue
        tolerated.append(
            {
                "timeframe": segment.timeframe,
                "kind": segment.kind,
                "start_epoch_s": int(segment.start_epoch_s),
                "end_epoch_s": int(segment.end_epoch_s),
                "gap_seconds": int(segment.gap_seconds),
                "supported_by": supported_by,
                "tolerance_reason": tolerance_reason,
            }
        )

    return tolerated, blocking
