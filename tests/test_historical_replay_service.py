from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

if "structlog" not in sys.modules:
    class _DummyLogger:
        def info(self, *args, **kwargs):
            return None

    sys.modules["structlog"] = types.SimpleNamespace(
        get_logger=lambda *args, **kwargs: _DummyLogger()
    )

import services.historical_replay_service as replay_service


class _FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeConnection:
    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction()


class _FakeAcquire:
    def __init__(self, conn: _FakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConnection:
        return self._conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self) -> None:
        self._conn = _FakeConnection()

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self._conn)


class _FakePg:
    def __init__(self) -> None:
        self.pool = _FakePool()
        self.detector_calls: list[dict] = []
        self.signal_calls: list[dict] = []
        self.watermark_calls: list[dict] = []
        self.runtime_calls: list[dict] = []
        self.clear_calls: list[dict] = []

    def _require_pool(self) -> _FakePool:
        return self.pool

    async def get_earliest_candle_ts(self, symbol: str, timeframe: str) -> int:
        return 1_000

    async def get_latest_candle_ts(self, symbol: str, timeframe: str) -> int:
        return 5_000

    async def get_replay_watermark(self, **kwargs):
        return None

    async def fetch_candles(self, **kwargs):
        return [
            {
                "open_time_ms": 1_000,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 1.0,
            },
            {
                "open_time_ms": 2_000,
                "open": 100.5,
                "high": 101.5,
                "low": 100.0,
                "close": 101.0,
                "volume": 1.0,
            },
        ]

    async def clear_mode_records(self, **kwargs) -> None:
        self.clear_calls.append(kwargs)

    async def record_detector_observation(self, **kwargs) -> None:
        self.detector_calls.append(kwargs)

    async def record_signal_event(self, **kwargs) -> None:
        self.signal_calls.append(kwargs)

    async def upsert_trade_open(self, **kwargs) -> None:
        raise AssertionError("trade persistence not expected in this test")

    async def close_trade(self, **kwargs) -> None:
        raise AssertionError("trade persistence not expected in this test")

    async def set_replay_watermark(self, **kwargs) -> None:
        self.watermark_calls.append(kwargs)

    async def upsert_runtime_state(self, **kwargs) -> None:
        self.runtime_calls.append(kwargs)


class _FakeEngine:
    def __init__(self, candles_by_tf, initial_balance: float = 10000.0) -> None:
        self.initial_balance = float(initial_balance)
        self.detector_records = [
            {
                "detector_code": "structure",
                "timeframe": "H1",
                "observation_type": "bias_snapshot",
                "observation_key": "h1_bias:1000",
                "observed_time_ms": 1_000,
                "payload": {"bias": "bullish"},
            },
            {
                "detector_code": "liquidity",
                "timeframe": "M15",
                "observation_type": "pool_snapshot",
                "observation_key": "m15_pools:1000",
                "observed_time_ms": 1_000,
                "payload": {"pool_count": 2},
            },
        ]
        self.signal_records = [
            {
                "signal_ref": "sig-1",
                "signal_id": "sig-1",
                "event_type": "candidate",
                "event_time_ms": 1_500,
                "model_code": "A",
                "timeframe": "M15",
                "reason": "pre_sweep_confluence",
                "payload": {"score": 3},
            },
            {
                "signal_ref": "sig-1",
                "signal_id": "sig-1",
                "event_type": "confirmed",
                "event_time_ms": 2_000,
                "model_code": "A",
                "timeframe": "M15",
                "reason": "pre_sweep_confluence",
                "payload": {"score": 4},
            },
        ]
        self.trade_records: list[dict] = []

    def run(self):
        return SimpleNamespace(
            final_balance=10_123.45,
            initial_balance=self.initial_balance,
            trades=[],
            diagnostics={"iterations_total": 1},
        )


@pytest.mark.asyncio
async def test_historical_replay_skips_detector_persistence_by_default(monkeypatch) -> None:
    monkeypatch.setattr(replay_service, "BacktestEngine", _FakeEngine)
    pg = _FakePg()

    summary = await replay_service.run_historical_replay_once(
        pg,
        symbol="R_75",
        strategy_code="main_strategy_live",
        required_timeframes=("H1", "M15", "M1"),
        initial_balance=10_000.0,
    )

    assert summary["status"] == "ready"
    assert summary["detector_records"] == 2
    assert summary["persisted_detector_records"] == 0
    assert pg.detector_calls == []
    assert len(pg.signal_calls) == 2
    assert len(pg.watermark_calls) == 3
    assert pg.watermark_calls[0]["details"]["persisted_detector_records"] == 0
    assert len(pg.runtime_calls) == 1
    assert len(pg.clear_calls) == 1


@pytest.mark.asyncio
async def test_historical_replay_can_persist_detector_records_when_enabled(monkeypatch) -> None:
    monkeypatch.setattr(replay_service, "BacktestEngine", _FakeEngine)
    pg = _FakePg()

    summary = await replay_service.run_historical_replay_once(
        pg,
        symbol="R_75",
        strategy_code="main_strategy_live",
        required_timeframes=("H1", "M15", "M1"),
        initial_balance=10_000.0,
        persist_detector_records=True,
    )

    assert summary["persisted_detector_records"] == 2
    assert len(pg.detector_calls) == 2
    assert pg.watermark_calls[0]["details"]["persisted_detector_records"] == 2


@pytest.mark.asyncio
async def test_historical_replay_skips_when_watermark_current(monkeypatch) -> None:
    class _WatermarkPg(_FakePg):
        async def get_replay_watermark(self, **kwargs):
            return {"last_replayed_ms": 5_000}

    monkeypatch.setattr(replay_service, "BacktestEngine", _FakeEngine)
    pg = _WatermarkPg()

    summary = await replay_service.run_historical_replay_once(
        pg,
        symbol="R_75",
        strategy_code="main_strategy_live",
        required_timeframes=("H1", "M15", "M1"),
        initial_balance=10_000.0,
    )

    assert summary["status"] == "ready"
    assert summary["reason"] == "watermark_current"
