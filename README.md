# R75 Automated Trading System

## Month 1 Setup — WSL Ubuntu 24 / Python 3.13

### 1. Create Virtual Environment

```bash
cd r75_bot
python3 -m venv venv
source venv/bin/activate
```

### 2. Install Dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

This will take several minutes — Numba and vectorbt are large packages.
Confirm installation completed without errors before proceeding.

### 3. Verify Critical Libraries

```bash
python3 -c "import numba; print('Numba:', numba.__version__)"
python3 -c "import vectorbt; print('vectorbt:', vectorbt.__version__)"
python3 -c "import websockets; print('websockets:', websockets.__version__)"
python3 -c "import redis; print('redis:', redis.__version__)"
```

All four must print a version number with no errors.

### 4. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` and add your values:
- `DERIV_API_TOKEN` — your demo API token from https://app.deriv.com/account/api-token
- `DERIV_APP_ID` — use `1089` for testing (Deriv's public test app ID)
- `REDIS_URL` — `redis://localhost:6379` if Redis is running locally
- `POSTGRES_URL` — your local PostgreSQL connection string

### 5. Verify Redis and PostgreSQL Are Running

```bash
redis-cli ping
# Expected output: PONG

psql -U postgres -c "SELECT version();"
# Expected: PostgreSQL version line
```

### 6. Run Data Acquisition (Month 1 Week 1 — Do This First)

```bash
python3 -m src.data_acquisition.fetch_historical
```

This pulls both datasets from Deriv. Expect:
- Runtime: 20-60 minutes depending on connection speed
- The 1-minute datasets are large — the 12-month 1m file alone is ~525,000 rows
- All 6 integrity checks run automatically on every file

After completion:
- `data/dev/` — 3-month development dataset (your working dataset)
- `data/final/` — 12-month final dataset — **lock this folder, do not open until Month 9**

### 7. Verify Data Files

```bash
# Check row counts match expected values
python3 -c "
import pandas as pd
from pathlib import Path

for folder, label in [('data/dev', '3-month'), ('data/final', '12-month')]:
    print(f'\n{label} dataset:')
    for tf in ['4h', '1h', '5m', '1m']:
        f = Path(folder) / f'{tf}.csv'
        if f.exists():
            df = pd.read_csv(f)
            print(f'  {tf}: {len(df):,} rows')
        else:
            print(f'  {tf}: FILE NOT FOUND')
"
```

---

## Project Structure

```
r75_bot/
├── config/
│   └── config.yaml          # All strategy parameters
├── data/
│   ├── dev/                 # 3-month development dataset
│   │   ├── 4h.csv
│   │   ├── 1h.csv
│   │   ├── 5m.csv
│   │   ├── 1m.csv
│   │   └── ticks.csv
│   └── final/               # 12-month final dataset — LOCKED until Month 9
│       ├── 4h.csv
│       ├── 1h.csv
│       ├── 5m.csv
│       ├── 1m.csv
│       └── ticks.csv
├── src/
│   ├── data_acquisition/    # Month 1 — this script
│   ├── detection/           # Month 3 — Numba detection functions
│   ├── strategy/            # Month 5 — state machine
│   ├── execution/           # Month 7 — order execution
│   ├── risk/                # Month 6 — risk management
│   ├── state/               # Month 5 — Redis state
│   ├── persistence/         # Month 8 — PostgreSQL + PG Writer
│   └── monitoring/          # Month 10 — Prometheus + Telegram
├── tests/
│   ├── unit/                # Month 3+ — unit tests per component
│   └── integration/         # Month 5+ — integration tests
├── backtesting/             # Month 3+ — vectorbt backtest scripts
├── logs/
├── .env                     # Your environment variables (never commit)
├── .env.example             # Template
├── config/config.yaml       # Strategy parameters
├── requirements.txt
└── README.md
```

---

## Build Timeline Reference

| Month | Focus | Gate |
|-------|-------|------|
| 1 | Connection & Data Flow | Candle close detection, data integrity |
| 2 | Data Engineering | Bootstrap, MTF sync, reconnection |
| 3 | Strategy Engine v1 | Swing detection, BOS/CHoCH, Causing OB |
| 4 | Strategy Engine v2 | FVG, IFVG, OB, OTE, PO3 |
| 5 | State Machine + Redis | 6-state machine, Redis Streams |
| 6 | Full Entry Logic | 10-step sequence, integration tests |
| 7 | Order Execution | MULTUP/MULTDOWN, breakeven, rejection |
| 8 | Operational Engineering | Kill switch, journal, pruning |
| 9 | Infrastructure + Final Validation | Railway deploy, 12-month walk-forward |
| 10 | Monitoring & Alerting | Prometheus, Grafana, Telegram |
| 11 | Demo Trading | 8 weeks, 50+ completed trades |
| 12 | Pre-Live Preparation | Checklist, cost model validation |
| 13 | Live — Minimum Stakes | 4-week validation |
| 14+ | Scale + Optimise | AI preparation |
