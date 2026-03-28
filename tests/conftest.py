"""Shared fixtures for AGENT.md test suite."""

from __future__ import annotations

import pytest

from config import DATA_DIR
from core.data_loader import CSVDataLoader


pytest_plugins = ["pytest_asyncio"]


@pytest.fixture(scope="session")
def real_candles():
    loader = CSVDataLoader()
    return loader.load_all(DATA_DIR)


@pytest.fixture(scope="session")
def h4_candles(real_candles):
    return real_candles["H4"]


@pytest.fixture(scope="session")
def h1_candles(real_candles):
    return real_candles["H1"]


@pytest.fixture(scope="session")
def m15_candles(real_candles):
    return real_candles["M15"]


@pytest.fixture(scope="session")
def m5_candles(real_candles):
    return real_candles["M5"]


@pytest.fixture(scope="session")
def m1_candles(real_candles):
    return real_candles["M1"]

