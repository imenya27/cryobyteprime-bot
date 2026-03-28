"""Windowed alignment helpers for multi-timeframe backtesting."""

from __future__ import annotations

from bisect import bisect_right

from core.candle import Candle


class DataAligner:
    """Align candles by timestamp so each timeframe sees only past data."""

    @staticmethod
    def build_timestamp_index(candles_by_tf: dict[str, list[Candle]]) -> dict[str, list[int]]:
        """Precompute timestamp arrays so repeated alignment can use binary search."""
        return {
            timeframe: [c.timestamp for c in candles]
            for timeframe, candles in candles_by_tf.items()
        }

    @staticmethod
    def get_candles_window_with_timestamps(
        candles: list[Candle],
        timestamps: list[int],
        end_ts_ms: int,
        lookback: int,
    ) -> list[Candle]:
        """Return window using a precomputed timestamp list."""
        if not candles:
            return []
        end_idx = bisect_right(timestamps, end_ts_ms)
        if end_idx <= 0:
            return []
        if lookback <= 0:
            return candles[:end_idx]
        start_idx = max(0, end_idx - lookback)
        return candles[start_idx:end_idx]

    @staticmethod
    def get_htf_candles_at(
        timestamp_ms: int, htf_candles: list[Candle], lookback: int = 500
    ) -> list[Candle]:
        """Return the HTF candles visible at ``timestamp_ms``."""
        timestamps = [c.timestamp for c in htf_candles]
        return DataAligner.get_candles_window_with_timestamps(
            candles=htf_candles,
            timestamps=timestamps,
            end_ts_ms=timestamp_ms,
            lookback=lookback,
        )

    @staticmethod
    def get_candles_window(
        candles: list[Candle], end_ts_ms: int, lookback: int
    ) -> list[Candle]:
        """Return up-to-``lookback`` candles ending at ``end_ts_ms``."""
        timestamps = [c.timestamp for c in candles]
        return DataAligner.get_candles_window_with_timestamps(
            candles=candles,
            timestamps=timestamps,
            end_ts_ms=end_ts_ms,
            lookback=lookback,
        )

    @staticmethod
    def align_all_timeframes(
        timestamp_ms: int,
        candles_by_tf: dict[str, list[Candle]],
        lookbacks: dict[str, int],
        timestamp_index: dict[str, list[int]] | None = None,
    ) -> dict[str, list[Candle]]:
        """Return window-aligned candle sets for each timeframe."""
        aligned: dict[str, list[Candle]] = {}
        for timeframe, candles in candles_by_tf.items():
            lookback = int(lookbacks.get(timeframe, 0))
            timestamps = (
                timestamp_index.get(timeframe, [])
                if timestamp_index is not None
                else [c.timestamp for c in candles]
            )
            aligned[timeframe] = DataAligner.get_candles_window_with_timestamps(
                candles=candles,
                timestamps=timestamps,
                end_ts_ms=timestamp_ms,
                lookback=lookback,
            )
        return aligned
