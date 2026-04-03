"""Shared configuration constants for the AGENT.md architecture.

This module is additive to the existing repository configuration files.
It does not replace ``config/config.yaml`` used by the current live bot.
"""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(PROJECT_ROOT, "logs")
os.makedirs(LOG_DIR, exist_ok=True)


def _discover_data_dir() -> str:
    """Pick the best local data directory for the 5-timeframe pipeline."""
    override = os.getenv("DATA_DIR_OVERRIDE", "").strip()
    if override:
        override_path = Path(PROJECT_ROOT) / override
        if override_path.is_dir():
            return str(override_path)

    root = Path(PROJECT_ROOT)
    candidates = [
        root / "data" / "dev",
        root / "data" / "final",
        root / "data",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return str(candidate)
    return str(root / "data")


DATA_DIR = _discover_data_dir()

CSV_TIMEFRAME_MAP = {
    "H4": ["4h", "4H", "240", "h4"],
    "H1": ["1h", "1H", "60", "h1"],
    "M15": ["15m", "15", "m15"],
    "M5": ["5m", "5", "m5"],
    "M1": ["1m", "1", "m1"],
}

TIMEFRAME_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "H1": 3600,
    "H4": 14400,
}


HTF = "H1"
MTF = "M15"
LTF = "M1"
CANDLE_HISTORY = 500


EQH_EQL_TOLERANCE = 0.0003
SWEEP_WICK_BUFFER = 4
OB_LOOKBACK = 50


FVG_MIN_SIZE_PIPS = 2.0


CONFLUENCE_MIN = 3


CHOCH_WINDOW_MIN = 3
CHOCH_WINDOW_MAX = 20


MODEL_A_MAX_RISK = 0.01
MODEL_B_MAX_RISK = 0.02
SL_BUFFER_PIPS_A = 3
SL_BUFFER_PIPS_B = 5
TP1_CLOSE_PCT = 0.50
TP2_CLOSE_PCT = 0.25
TP3_CLOSE_PCT = 0.15
TP4_CLOSE_PCT = 0.10


BACKTEST_STRIDE_M15 = 2
BACKTEST_MAX_POOLS = 3
BACKTEST_LOOKBACKS = {
    "H4": 120,
    "H1": 180,
    "M15": 180,
    "M5": 120,
    "M1": 120,
}

ENABLE_NUMBA_ACCELERATION = os.getenv("ENABLE_NUMBA_ACCELERATION", "1").strip() not in {
    "0",
    "false",
    "False",
}
ENABLE_VECTORBT_ANALYTICS = os.getenv("ENABLE_VECTORBT_ANALYTICS", "1").strip() not in {
    "0",
    "false",
    "False",
}


SYMBOL = os.getenv("SYMBOL", "R_75").strip().upper() or "R_75"
PIP_VALUE = 0.01
PIP_VALUE_PER_LOT = 1.0
ACCOUNT_CURRENCY = "USD"

# Optional model filters
VWAP_FILTER_ENABLED = os.getenv("VWAP_FILTER_ENABLED", "0").strip() in {"1", "true", "True"}
VWAP_LOOKBACK = max(5, int(os.getenv("VWAP_LOOKBACK", "20")))
VOLUME_DELTA_FILTER_ENABLED = os.getenv("VOLUME_DELTA_FILTER_ENABLED", "0").strip() in {"1", "true", "True"}
VOLUME_DELTA_LOOKBACK = max(5, int(os.getenv("VOLUME_DELTA_LOOKBACK", "20")))
VOLUME_DELTA_MIN_RATIO = float(os.getenv("VOLUME_DELTA_MIN_RATIO", "0.15"))

# Adaptive trailing TP/SL
TRAILING_TP_ENABLED = os.getenv("TRAILING_TP_ENABLED", "1").strip() not in {"0", "false", "False"}
TRAILING_TP_ATR_PERIOD = max(5, int(os.getenv("TRAILING_TP_ATR_PERIOD", "14")))
TRAILING_TP_ATR_MULT = float(os.getenv("TRAILING_TP_ATR_MULT", "1.25"))
TRAILING_TP_MAX_MULT = float(os.getenv("TRAILING_TP_MAX_MULT", "2.5"))
