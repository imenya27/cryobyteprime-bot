from __future__ import annotations

import sys
import time
import types

import pandas as pd
import pytest

# Lightweight structlog shim for environments without full deps.
if "structlog" not in sys.modules:
    class _DummyLogger:
        def bind(self, **kwargs):
            return self

        def info(self, *args, **kwargs):
            return None

        def warning(self, *args, **kwargs):
            return None

        def error(self, *args, **kwargs):
            return None

    sys.modules["structlog"] = types.SimpleNamespace(
        get_logger=lambda *args, **kwargs: _DummyLogger()
    )

from services import candle_backfill_service as svc


class _FakePg:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    async def prune_old_candles(self, *, symbol: str, timeframe: str, cutoff_ms: int) -> int:
        self.calls.append((symbol, timeframe, cutoff_ms))
        return {"H1": 2, "M15": 3, "M1": 5}[timeframe]


@pytest.mark.asyncio
async def test_apply_retention_prunes_all_timeframes() -> None:
    pg = _FakePg()
    before = int(time.time() * 1000)
    pruned = await svc.apply_retention(pg, symbol="R_75", history_days=365)
    after = int(time.time() * 1000)

    assert pruned == 10
    assert [tf for _, tf, _ in pg.calls] == ["H1", "M15", "M1"]
    assert all(sym == "R_75" for sym, _, _ in pg.calls)

    expected_floor = before - 365 * 24 * 3600 * 1000
    expected_ceiling = after - 365 * 24 * 3600 * 1000
    for _, _, cutoff_ms in pg.calls:
        assert expected_floor <= cutoff_ms <= expected_ceiling


@pytest.mark.asyncio
async def test_run_backfill_once_orchestrates_pipeline(monkeypatch) -> None:
    async def _fake_seed(pg, *, symbol):
        assert symbol == "R_75"
        return 11

    async def _fake_delta(
        pg,
        *,
        symbol,
        history_days,
        batch_size,
        deriv_app_id,
        deriv_api_token,
    ):
        assert symbol == "R_75"
        assert history_days == 365
        assert batch_size == 5000
        assert deriv_app_id == "1089"
        assert deriv_api_token == "token"
        return 22

    async def _fake_retention(pg, *, symbol, history_days):
        assert symbol == "R_75"
        assert history_days == 365
        return 33

    monkeypatch.setattr(svc, "seed_from_csv", _fake_seed)
    monkeypatch.setattr(svc, "backfill_deriv_delta", _fake_delta)
    monkeypatch.setattr(svc, "apply_retention", _fake_retention)

    summary = await svc.run_backfill_once(
        pg=object(),  # type: ignore[arg-type]
        symbol="R_75",
        history_days=365,
        batch_size=5000,
        deriv_app_id="1089",
        deriv_api_token="token",
        seed_csv=True,
    )
    assert summary == {"seeded": 11, "delta": 22, "pruned": 33}


def test_find_runtime_gaps_aggregates_labels() -> None:
    frames = {
        "1h": pd.DataFrame(
            {
                "epoch": [3600, 7200, 10800],
                "open": [1.0, 1.0, 1.0],
                "high": [2.0, 2.0, 2.0],
                "low": [0.5, 0.5, 0.5],
                "close": [1.5, 1.5, 1.5],
            }
        ),
        "15m": pd.DataFrame(
            {
                "epoch": [900, 1800, 2700, 3600],
                "open": [1.0, 1.0, 1.0, 1.0],
                "high": [2.0, 2.0, 2.0, 2.0],
                "low": [0.5, 0.5, 0.5, 0.5],
                "close": [1.5, 1.5, 1.5, 1.5],
            }
        ),
        "1m": pd.DataFrame(
            {
                "epoch": [60, 120, 180, 420],
                "open": [1.0, 1.0, 1.0, 1.0],
                "high": [2.0, 2.0, 2.0, 2.0],
                "low": [0.5, 0.5, 0.5, 0.5],
                "close": [1.5, 1.5, 1.5, 1.5],
            }
        ),
    }
    gaps = svc.find_runtime_gaps(frames)
    assert len(gaps) == 1
    assert gaps[0].timeframe == "M1"
    assert gaps[0].prev_epoch_s == 180
    assert gaps[0].next_epoch_s == 420
