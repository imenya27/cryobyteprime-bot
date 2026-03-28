"""CSV ingestion and epoch normalization into Candle objects."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from config import CSV_TIMEFRAME_MAP, TIMEFRAME_SECONDS
from core.candle import Candle
from utils.logger import get_logger


logger = get_logger(__name__)

COLUMN_MAP = {
    "epoch": "timestamp",
    "time": "timestamp",
    "open_time": "timestamp",
    "date": "timestamp",
    "timestamp": "timestamp",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "volume": "volume",
    "vol": "volume",
    "tick_volume": "volume",
}


def detect_epoch_format(epoch_value: int | float) -> str:
    """Detect whether an epoch value is in seconds or milliseconds."""
    if epoch_value > 1e12:
        return "milliseconds"
    return "seconds"


def epoch_to_datetime(epoch_value: int | float, fmt: str) -> datetime:
    """Convert epoch value to UTC datetime."""
    if fmt == "milliseconds":
        return datetime.fromtimestamp(float(epoch_value) / 1000.0, tz=timezone.utc)
    return datetime.fromtimestamp(float(epoch_value), tz=timezone.utc)


def epoch_to_ms(epoch_value: int | float) -> int:
    """Normalize epoch timestamps to integer milliseconds."""
    if epoch_value > 1e12:
        return int(epoch_value)
    return int(float(epoch_value) * 1000)


def normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize CSV column naming to expected canonical labels."""
    mapped = df.copy()
    mapped.columns = [str(c).strip().lower() for c in mapped.columns]
    mapped = mapped.rename(columns={c: COLUMN_MAP.get(c, c) for c in mapped.columns})

    required = {"timestamp", "open", "high", "low", "close"}
    missing = sorted(required - set(mapped.columns))
    if missing:
        raise ValueError(f"Missing required columns after normalization: {missing}")

    if "volume" not in mapped.columns:
        mapped["volume"] = 1.0

    return mapped


class CSVDataLoader:
    """Load multi-timeframe candles from local CSV files."""

    def detect_epoch_format(self, epoch_value: int | float) -> str:
        return detect_epoch_format(epoch_value)

    def epoch_to_datetime(self, epoch_value: int | float, fmt: str) -> datetime:
        return epoch_to_datetime(epoch_value, fmt)

    def epoch_to_ms(self, epoch_value: int | float) -> int:
        return epoch_to_ms(epoch_value)

    def normalise_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        return normalise_columns(df)

    def _detect_timeframe_from_name(self, filename: str) -> str | None:
        lower = filename.lower()
        for timeframe, aliases in CSV_TIMEFRAME_MAP.items():
            if any(alias.lower() in lower for alias in aliases):
                return timeframe
        return None

    def load_csv(self, filepath: str, timeframe: str) -> list[Candle]:
        """Load one CSV file into validated Candle objects."""
        path = Path(filepath)
        df = pd.read_csv(path)
        df = normalise_columns(df)

        ts_series = df["timestamp"].dropna()
        if ts_series.empty:
            logger.warning("csv_without_timestamps", file=str(path))
            return []

        first_ts = float(ts_series.iloc[0])
        epoch_fmt = detect_epoch_format(first_ts)
        df["timestamp"] = df["timestamp"].map(epoch_to_ms)
        df["datetime_utc"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)

        for col in ("open", "high", "low", "close", "volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")

        before_drop = len(df)
        df = df.dropna(subset=["open", "high", "low", "close", "volume", "timestamp"])
        df = df[
            (df["open"] > 0)
            & (df["high"] > 0)
            & (df["low"] > 0)
            & (df["close"] > 0)
            & (df["volume"] > 0)
        ]

        logical_mask = (df["high"] >= df[["open", "close"]].max(axis=1)) & (
            df["low"] <= df[["open", "close"]].min(axis=1)
        )
        dropped_invalid = int((~logical_mask).sum())
        if dropped_invalid:
            logger.warning(
                "dropped_invalid_price_rows",
                file=str(path),
                dropped=dropped_invalid,
            )
        df = df[logical_mask]
        df = df.sort_values("timestamp", ascending=True)
        df = df.drop_duplicates(subset=["timestamp"], keep="last")
        df = df.reset_index(drop=True)

        candles = [
            Candle(
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                timestamp=int(row.timestamp),
                timeframe=timeframe,
            )
            for row in df.itertuples(index=False)
        ]

        if candles:
            logger.info(
                "csv_loaded",
                file=str(path),
                timeframe=timeframe,
                rows_before=before_drop,
                rows_after=len(candles),
                epoch_format=epoch_fmt,
                start_ms=candles[0].timestamp,
                end_ms=candles[-1].timestamp,
            )
        else:
            logger.warning("csv_loaded_empty", file=str(path), timeframe=timeframe)
        return candles

    def load_all(self, data_dir: str) -> dict[str, list[Candle]]:
        """Load all timeframe CSV files from one directory."""
        base = Path(data_dir)
        candles_by_tf: dict[str, list[Candle]] = {
            "H4": [],
            "H1": [],
            "M15": [],
            "M5": [],
            "M1": [],
        }

        if not base.exists():
            raise FileNotFoundError(f"Data directory not found: {base}")

        for csv_file in sorted(base.glob("*.csv")):
            timeframe = self._detect_timeframe_from_name(csv_file.name)
            if not timeframe:
                logger.warning("csv_timeframe_unresolved", file=str(csv_file))
                continue
            candles_by_tf[timeframe] = self.load_csv(str(csv_file), timeframe)

        # Attempt nested fallback if top-level did not provide all 5 timeframes.
        if any(len(v) == 0 for v in candles_by_tf.values()):
            for nested in sorted([p for p in base.iterdir() if p.is_dir()]):
                nested_loaded = {k: v[:] for k, v in candles_by_tf.items()}
                for csv_file in sorted(nested.glob("*.csv")):
                    timeframe = self._detect_timeframe_from_name(csv_file.name)
                    if timeframe and not nested_loaded[timeframe]:
                        nested_loaded[timeframe] = self.load_csv(str(csv_file), timeframe)
                if all(len(v) > 0 for v in nested_loaded.values()):
                    candles_by_tf = nested_loaded
                    break

        self.print_data_report(candles_by_tf)
        return candles_by_tf

    def print_data_report(self, candles_by_tf: dict[str, list[Candle]]) -> None:
        """Log a compact table-like summary of loaded datasets."""
        logger.info("data_report_start")
        for timeframe in ("H4", "H1", "M15", "M5", "M1"):
            candles = candles_by_tf.get(timeframe, [])
            if not candles:
                logger.warning("data_report_tf_empty", timeframe=timeframe)
                continue
            start = datetime.fromtimestamp(candles[0].timestamp / 1000, tz=timezone.utc)
            end = datetime.fromtimestamp(candles[-1].timestamp / 1000, tz=timezone.utc)
            logger.info(
                "data_report_tf",
                timeframe=timeframe,
                rows=len(candles),
                start_utc=start.isoformat(),
                end_utc=end.isoformat(),
            )

            expected = TIMEFRAME_SECONDS[timeframe] * 1000
            for i in range(1, len(candles)):
                gap = candles[i].timestamp - candles[i - 1].timestamp
                if gap > expected * 2:
                    logger.warning(
                        "data_gap_detected",
                        timeframe=timeframe,
                        index=i,
                        gap_ms=gap,
                        expected_ms=expected,
                    )
                    break
        logger.info("data_report_end")

