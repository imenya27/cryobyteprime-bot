# R75 Automated Trading System — Project Structure

## Root Directory

```
r75_automation_trading/          <- project root (your WSL working directory)
```

All paths below are relative to this root.

---

## Complete Folder Map

```
r75_automation_trading/
│
├── fetch_historical.py          <- Month 1: one-time data pull script (run once, lives at root)
├── main.py                      <- Live bot entry point (run to start the bot)
├── requirements.txt             <- All pinned dependencies
├── README.md                    <- Setup and usage instructions
├── .env                         <- Your secrets — NEVER commit (copy from .env.example)
├── .env.example                 <- Template — commit this, not .env
│
├── config/
│   └── config.yaml              <- All strategy parameters (Section 8.3)
│
├── data/
│   ├── dev/                     <- 3-month development dataset (your working dataset)
│   │   ├── 4h.csv
│   │   ├── 1h.csv
│   │   ├── 15m.csv
│   │   └── 5m.csv
│   │   └── 1m.csv
│   └── final/                   <- 12-month final dataset — LOCKED until Month 9
│       ├── 4h.csv
│       ├── 1h.csv
│       ├── 15m.csv
│       ├── 5m.csv
│       └── (1m not needed)
│
├── src/                         <- All live bot source code
│   ├── __init__.py
│   │
│   ├── connection/              <- Month 1: WebSocket, candle handling, PO3 session
│   │   ├── __init__.py
│   │   ├── deriv_client.py      <- Persistent WebSocket, auth, subscriptions, reconnection
│   │   ├── candle_handler.py    <- Closed-candle detection (repainting guard)
│   │   └── po3_session.py       <- Asian session range calculator
│   │
│   ├── detection/               <- Month 3-4: Numba detection functions
│   │   ├── __init__.py
│   │   ├── swing_points.py      <- detect_swing_points() @njit
│   │   ├── structure.py         <- classify_bos_choch() @njit
│   │   ├── zones.py             <- scan_fvg(), scan_ifvg(), scan_ob() @njit
│   │   ├── liquidity.py         <- check_liquidity_sweep() @njit
│   │   ├── atr.py               <- calculate_atr() @njit
│   │   ├── ote.py               <- calculate_ote() @njit
│   │   └── warmup.py            <- Numba warm-up registry (Section 9.1 Step 10)
│   │
│   ├── strategy/                <- Month 5-6: state machine and entry logic
│   │   ├── __init__.py
│   │   ├── state_machine.py     <- 6-state asyncio state machine
│   │   ├── entry_logic.py       <- 10-step entry sequence
│   │   └── invalidation.py     <- AWAITING_CHOCH and order invalidation rules
│   │
│   ├── risk/                    <- Month 6: position sizing and circuit breakers
│   │   ├── __init__.py
│   │   ├── position_sizing.py   <- Fixed fractional sizing formula
│   │   └── circuit_breakers.py  <- Daily loss and max drawdown halts
│   │
│   ├── execution/               <- Month 7: order placement and management
│   │   ├── __init__.py
│   │   ├── order_manager.py     <- MULTUP/MULTDOWN placement, cancellation
│   │   └── trade_manager.py     <- Breakeven move, open trade monitoring
│   │
│   ├── state/                   <- Month 5: Redis state layer
│   │   ├── __init__.py
│   │   ├── redis_client.py      <- Redis connection and helpers
│   │   └── zone_library.py      <- Redis zone read/write/pruning
│   │
│   ├── persistence/             <- Month 8: PostgreSQL journal and PG Writer
│   │   ├── __init__.py
│   │   ├── schema.sql           <- All CREATE TABLE statements (Section 15.7)
│   │   ├── trade_journal.py     <- Trade record writes to PostgreSQL
│   │   └── emit_event.py        <- Dual-write: disk log + Redis Stream
│   │
│   └── monitoring/              <- Month 10: metrics, alerts, dashboard
│       ├── __init__.py
│       ├── prometheus_metrics.py <- All Prometheus counter/gauge definitions
│       ├── telegram_alerts.py   <- All Telegram alert types
│       └── grafana/
│           └── dashboard.json   <- Grafana dashboard export
│
├── services/                    <- Month 8: independent background services
│   └── pg_writer_service.py     <- PG Writer — drains Redis Stream to PostgreSQL
│
├── tests/                       <- All gate validation and unit tests
│   ├── month1_gate_validation.py <- Month 1 gate: candle detection, MTF, PO3
│   ├── month2_gate_validation.py <- Month 2 gate: bootstrap, reconnection, locks
│   ├── unit/                    <- Month 3+: one file per detection function
│   │   ├── test_swing_points.py
│   │   ├── test_bos_choch.py
│   │   ├── test_fvg.py
│   │   ├── test_ifvg.py
│   │   ├── test_liquidity.py
│   │   ├── test_ote.py
│   │   ├── test_po3.py
│   │   └── test_premium_discount.py
│   └── integration/             <- Month 5+: multi-component tests
│       ├── test_structure_liquidity.py
│       ├── test_full_entry_model.py
│       └── test_risk_stress.py
│
├── backtesting/                 <- Month 3+: vectorbt backtest scripts (never in live bot)
│   ├── unit_backtest_runner.py  <- Runs unit backtests for phase gates Month 3-4
│   ├── integration_backtest.py  <- Integration tests Month 5-6
│   └── walk_forward.py          <- 12-month walk-forward, Month 9 Stage B only
│
└── logs/                        <- Runtime logs (gitignored)
    ├── bot_events.log           <- Disk event log (Section 15.6 — written first, always)
    └── structured/              <- structlog JSON output files
```

---

## Files Built So Far — Month 1

| File | Project Path | Blueprint Section | Status |
|------|-------------|-------------------|--------|
| `fetch_historical.py` | `fetch_historical.py` | Section 10.2 | Done |
| `main.py` | `main.py` | Section 9.1 | Done |
| `requirements.txt` | `requirements.txt` | Section 5.1 | Done |
| `config.yaml` | `config/config.yaml` | Section 8.3 | Done |
| `.env.example` | `.env.example` | Section 8.3 | Done |
| `README.md` | `README.md` | — | Done |
| `deriv_client.py` | `src/connection/deriv_client.py` | Sections 6.1, 6.2, 9.2, 9.3 | Done |
| `candle_handler.py` | `src/connection/candle_handler.py` | Section 7.1 | Done |
| `po3_session.py` | `src/connection/po3_session.py` | Section 7.2 | Done |
| `month1_gate_validation.py` | `tests/month1_gate_validation.py` | Section 10.3 | Done |

---

## Copy Commands — Place All Month 1 Files

Run these from your WSL terminal to place every file correctly:

```bash
cd /mnt/c/Users/Edet\ Nya/Documents/project/r75_automation_trading

# Root files
cp <downloaded>/fetch_historical.py   ./fetch_historical.py
cp <downloaded>/main.py               ./main.py

# Config
mkdir -p config
cp <downloaded>/config.yaml           ./config/config.yaml

# Connection module
mkdir -p src/connection
cp <downloaded>/deriv_client.py       ./src/connection/deriv_client.py
cp <downloaded>/candle_handler.py     ./src/connection/candle_handler.py
cp <downloaded>/po3_session.py        ./src/connection/po3_session.py

# Init files for Python imports
touch src/__init__.py
touch src/connection/__init__.py

# Tests
mkdir -p tests
cp <downloaded>/month1_gate_validation.py  ./tests/month1_gate_validation.py

# Create empty placeholder directories for future months
mkdir -p src/detection src/strategy src/risk src/execution
mkdir -p src/state src/persistence src/monitoring
mkdir -p services tests/unit tests/integration backtesting logs
```

---

## Rule for All Future Files

Every file delivered in this project will include at the top of its docstring:

```
Project path: src/connection/deriv_client.py
```

And will be explicitly stated in the delivery message as:

```
File: src/connection/deriv_client.py
```

No file will be delivered without its exact project-relative path stated.
