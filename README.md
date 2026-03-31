# r75_automation_trading

Deriv Volatility 75 (`R_75`) ICT/SMC trading system with:

- offline historical backtesting
- normalized PostgreSQL durability
- replay-to-live startup handoff
- backtest-aligned live detection
- controlled demo-gated execution policy
- production-style startup validation and integrity auditing

Last updated: 2026-03-28 UTC

## What This Project Is

This repository implements a multi-timeframe trading workflow for `R_75` built around:

- `Model A`: pre-sweep / liquidity-entry logic
- `Model B`: post-sweep / CHoCH-confirmed logic
- realistic intrabar stop-loss and take-profit handling
- durable candle history and replay state in PostgreSQL
- Redis as a low-latency runtime/event layer

The project is now designed around a production-style lifecycle:

1. ensure database schema exists
2. ensure required candle history exists
3. fill missing history from Deriv
4. replay strategy state up to the latest closed candle
5. restore runtime state
6. connect websocket streams
7. continue in live detection or controlled execution mode

## Current Status

Implemented and verified:

- normalized PostgreSQL schema with foreign keys
- `TIMESTAMPTZ` canonical datetime storage
- separate warehouse tables for `D`, `H4`, `H1`, `M15`, `M5`, `M1`
- storage-only vs strategy-required timeframe split
- Deriv-only live startup history extraction
- historical replay pipeline into PostgreSQL
- replay watermark and handoff readiness tracking
- broker-account lineage binding after authorization
- tolerated vs unresolved candle-gap auditing
- read-only dashboard service with HTML pages and JSON API endpoints
- startup and integrity validation scripts

Recently validated successfully:

- startup history gate passed
- historical replay completed
- runtime state restored
- websocket bootstrap completed
- background storage backfill completed
- database integrity status returned `ok`

## Strategy Summary

### Timeframes

Supported storage timeframes:

- `D`
- `H4`
- `H1`
- `M15`
- `M5`
- `M1`

Current strategy-required timeframes:

- `H1`
- `M15`
- `M1`

This split is intentional:

- all supported timeframes can be warehoused for analytics, monitoring, and future AI
- only strategy-required timeframes block startup readiness and live decisioning

### Liquidity Pools

Liquidity pools are derived from clustered highs/lows on multi-timeframe candles:

- `BSL`: buy-side liquidity above price
- `SSL`: sell-side liquidity below price

Implementation behavior:

- clustered equal highs/lows are grouped using adaptive tolerance
- already swept pools are filtered out
- pools feed sweep detection, confluence, and target mapping

### IRL and ERL

- `ERL`: major external liquidity target in the bias direction
- `IRL`: intermediate liquidity between current price and ERL

Current usage:

- confluence confirmation
- take-profit ladder construction

### Sweep Logic

A sweep is valid when price wicks through liquidity and closes back through the level:

- `BSL` sweep: wick above, close back below
- `SSL` sweep: wick below, close back above

### Model A

- scans mapped unswept pools
- requires confluence threshold
- computes stop, TP ladder, and size
- validates RR and signal integrity before activation

### Model B

- starts after a sweep event
- waits for CHoCH inside a bounded confirmation window
- seeks entry from FVG midpoint first, then OB midpoint
- rejects when confirmation structure is absent

### Stop-Loss / TP Behavior

The active engine is intrabar-safe:

- stop-loss is triggered by wick touch
- TP hit is triggered by wick touch
- if SL and TP are touched in the same candle, the engine resolves conservatively in favor of SL

## Runtime Architecture

### PostgreSQL

PostgreSQL is the durable source of truth for:

- candle warehouse
- detector state history
- strategy signal history
- replay watermarks
- runtime snapshots
- positions and lifecycle events
- gap audits
- consumer offsets

### Redis

Redis is the low-latency runtime layer for:

- event streaming
- fast runtime coordination
- kill switch/control keys

### Separation of Concerns

The live system remains architecturally separated:

- `main_strategy_live.py`: trading/runtime process
- `run_pg_writer.py`: Redis stream to PostgreSQL persistence worker

This separation is kept intentionally for resilience and operational clarity.

## Normalized PostgreSQL Schema

Schema is created by versioned migrations at startup.

Migration files:

- [0001_normalized_foundation.sql](c:\Users\Edet Nya\Documents\project\r75_automation_trading\src\persistence\migrations\0001_normalized_foundation.sql)
- [0002_runtime_integrity_fixes.sql](c:\Users\Edet Nya\Documents\project\r75_automation_trading\src\persistence\migrations\0002_runtime_integrity_fixes.sql)

### Core Dimension Tables

- `instruments`
- `timeframes`
- `strategies`
- `strategy_models`
- `detectors`
- `data_sources`
- `broker_accounts`
- `deployments`

### Candle Warehouse Tables

- `warehouse_candles_d1`
- `warehouse_candles_h4`
- `warehouse_candles_h1`
- `warehouse_candles_m15`
- `warehouse_candles_m5`
- `warehouse_candles_m1`

All candle rows use:

- `open_time TIMESTAMPTZ`
- `open_time_ms BIGINT`
- source metadata
- uniqueness on `(instrument_id, open_time)`
- OHLC integrity constraints

### Strategy / Replay / Runtime Tables

- `persisted_events`
- `strategy_runtime_snapshots`
- `strategy_positions`
- `trade_lifecycle_events`
- `strategy_signal_events`
- `detector_state_events`
- `candle_coverage_watermarks`
- `replay_watermarks`
- `consumer_offsets`
- `candle_gap_audits`

### Monitoring Views

- `v_candle_readiness`
- `v_replay_readiness`
- `v_signal_state`
- `v_detector_state`
- `v_handoff_completeness`
- `v_candle_gap_status`

## Candle History Policy

### Storage Policy

Supported warehouse scope:

- `D,H4,H1,M15,M5,M1`

Configured by:

- `CANDLE_STORAGE_TIMEFRAMES`

### Strategy Policy

Required strategy scope:

- `H1,M15,M1`

Configured by:

- `CANDLE_REQUIRED_TIMEFRAMES`

### Retention Policy

- rolling `365` days in PostgreSQL for historical warehouse storage
- `M1` runtime memory window defaults to `30` days

Configured by:

- `CANDLE_HISTORY_DAYS`
- `M1_RUNTIME_WINDOW_DAYS`

### Startup Source Policy

Live startup now mimics production:

- `main_strategy_live.py` does not use CSV seed history
- required history is fetched from Deriv websocket/API path
- PostgreSQL is checked first for existing coverage
- if coverage is missing, Deriv fills the gap

Configured by:

- `CANDLE_STARTUP_SOURCE=websocket_first` recommended for production-style validation

### Gap Policy

Current gap handling is broker-aware:

- unresolved true gaps are blocked when policy is `block`
- tolerated broker-side or rolling-window boundary gaps are recorded but do not stop readiness

Examples of tolerated cases:

- lower-timeframe gap supported by higher-timeframe continuity
- rolling-window leading boundary for daily storage

Gap audit statuses:

- `tolerated_broker_gap`
- `unresolved_data_gap`

## Historical Replay and Handoff

Historical replay is now part of startup, not an optional afterthought.

### Startup Order

The live runner follows this order:

1. load runtime config
2. connect Redis
3. connect PostgreSQL
4. run migrations/bootstrap
5. verify required candle history coverage
6. backfill missing required candles from Deriv if necessary
7. replay strategy state to latest closed required candle
8. restore detector/runtime snapshot state
9. configure candle streams
10. connect and subscribe to Deriv websocket
11. complete websocket bootstrap
12. continue background storage backfill for storage-only timeframes

### Replay Output

Historical replay persists:

- detector outputs
- signal states
- positions
- lifecycle events
- runtime snapshots
- replay watermarks

This is what closes the gap between backtest and live startup.

## Execution Safety Policy

Execution policy remains conservative.

Key modes:

- `LIVE_EXECUTION_MODE=detect_only`
- `LIVE_EXECUTION_MODE=execute_live`
- `AUTO_EXECUTE_ON_DEMO=true|false`

Expected safe workflow:

1. validate in `detect_only`
2. confirm startup/readiness/integrity
3. allow demo execution only when satisfied
4. keep real-account execution locked down until explicitly approved

## Repository Entry Points

### Core Runners

- [main_strategy_live.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\main_strategy_live.py)
  - main live runner
  - handles startup history, replay, websocket handoff, runtime detection

- [run_backtest.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\run_backtest.py)
  - offline backtest entrypoint using CSV data

- [run_pg_writer.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\run_pg_writer.py)
  - Redis stream persistence worker

- [run_candle_backfill.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\run_candle_backfill.py)
  - one-shot candle warehouse backfill worker
  - can optionally include CSV seed phase when configured

- [run_dashboard.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\run_dashboard.py)
  - dashboard service entrypoint
  - serves HTML monitoring pages and JSON API endpoints

### Validation / Maintenance Scripts

- [verify_pg_bootstrap.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\verify_pg_bootstrap.py)
- [collect_pg_metrics.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\collect_pg_metrics.py)
- [check_db_integrity.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\check_db_integrity.py)
- [verify_dashboard_data_flow.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\verify_dashboard_data_flow.py)
- [refresh_gap_audits.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\refresh_gap_audits.py)
- [wipe_pg_storage.py](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\wipe_pg_storage.py)
- [run_no_timeout_startup_validation.sh](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\run_no_timeout_startup_validation.sh)
- [run_startup_and_integrity_validation.sh](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\run_startup_and_integrity_validation.sh)
- [run_local_dashboard_verification.sh](c:\Users\Edet Nya\Documents\project\r75_automation_trading\scripts\run_local_dashboard_verification.sh)

## Repository Layout

```text
r75_automation_trading/
|- analysis/
|- backtest/
|- backup/
|- config/
|- core/
|- data/
|- entry/
|- execution/
|- logs/
|- risk/
|- scripts/
|- services/
|- src/
|- tests/
|- utils/
|- check_env.py
|- config.py
|- config_base.yaml
|- main_strategy_live.py
|- run_dashboard.py
|- requirements.txt
|- run_backtest.py
|- run_candle_backfill.py
`- run_pg_writer.py
```

## Environment Configuration

### Required `.env` Values

At minimum for live validation:

- `DERIV_APP_ID`
- `DERIV_API_TOKEN`
- `REDIS_URL`
- `POSTGRES_URL`

### Important Live Runtime Variables

- `PERSISTENCE_MODE=off|shadow|active`
- `LIVE_EXECUTION_MODE=detect_only|execute_live`
- `AUTO_EXECUTE_ON_DEMO=true|false`
- `CANDLE_GAP_POLICY=block`
- `CANDLE_BACKFILL_ON_STARTUP=true|false`
- `CANDLE_STARTUP_SOURCE=pg_first|websocket_first`
- `CANDLE_STORAGE_TIMEFRAMES=D,H4,H1,M15,M5,M1`
- `CANDLE_REQUIRED_TIMEFRAMES=H1,M15,M1`
- `CANDLE_HISTORY_DAYS=365`
- `M1_RUNTIME_WINDOW_DAYS=30`

### Notes

- `POSTGRES_URL` database bootstrap is supported if the target database does not exist.
- WSL/local PostgreSQL commonly runs on port `5433` in this project setup.

### Runtime Profiles

To switch between full local validation and a slim Railway footprint without
rewriting secrets, apply a profile to `.env`:

```bash
python3 scripts/apply_env_profile.py --profile local_full
python3 scripts/apply_env_profile.py --profile railway_slim
```

Available profile files:

- `config/profiles/local_full.env`
- `config/profiles/railway_slim.env`

## Backtest Data Requirements

Backtest uses CSV data from `data/`.

Expected supported timeframes in research/backtest mode:

- `H4`
- `H1`
- `M15`
- `M5`
- `M1`

Live startup is different:

- live startup does not depend on CSV history
- production-style history is extracted from Deriv

## Run Commands

### Environment check

```bash
python3 check_env.py
```

### Tests

```bash
python3 -m pytest tests/ -v
```

### Backtest

```bash
python3 run_backtest.py
```

### Live runner

```bash
export PERSISTENCE_MODE=active
export LIVE_EXECUTION_MODE=detect_only
export AUTO_EXECUTE_ON_DEMO=false
export CANDLE_GAP_POLICY=block
export CANDLE_BACKFILL_ON_STARTUP=true
export CANDLE_STARTUP_SOURCE=websocket_first
python3 main_strategy_live.py
```

### PostgreSQL event writer

```bash
python3 run_pg_writer.py
```

### One-shot startup + integrity validation

```bash
bash scripts/run_startup_and_integrity_validation.sh
```

### PostgreSQL metrics snapshot

```bash
python3 scripts/collect_pg_metrics.py
```

### PostgreSQL integrity audit

```bash
python3 scripts/check_db_integrity.py
```

### Dashboard service

```bash
python3 run_dashboard.py
```

Default local URL:

- `http://127.0.0.1:8000/overview`
- `http://127.0.0.1:8000/activity`

### Local Dashboard Verification

Use the local PostgreSQL database as the source of truth before moving to Railway. The dashboard logic should stay the same on Railway; what changes there is the infrastructure target and service wiring.

Recommended local flow:

1. start `run_pg_writer.py`
2. start `run_dashboard.py`
3. optionally start `main_strategy_live.py` in `detect_only`
4. verify the dashboard API against PostgreSQL truth

Automated verifier:

```bash
bash scripts/run_local_dashboard_verification.sh
```

Optional custom dashboard port:

```bash
bash scripts/run_local_dashboard_verification.sh http://127.0.0.1:8010
```

Artifacts written:

- `/tmp/dashboard_local_metrics.json`
- `/tmp/dashboard_local_integrity.json`
- `/tmp/dashboard_data_flow.json`

Pass condition:

- `dashboard_data_flow.json` ends with `"status": "ok"`

## Validation and Operations

### What Successful Startup Looks Like

The important marker sequence is:

1. `startup_history_gate_passed_after_backfill`
2. `startup_historical_replay_status`
3. `detector_persisted_state_restored`
4. `candle_streams_configured`
5. `strategy_live_ready`
6. `connected_and_subscribed`
7. `startup_websocket_bootstrap_complete`
8. `storage_history_backfill_complete`

### What Healthy Integrity Looks Like

`scripts/check_db_integrity.py` should end with:

```json
{"status":"ok"}
```

And should show:

- no duplicate candle keys
- no off-grid timestamps
- no invalid OHLC rows
- no unresolved handoff gaps
- no missing live broker lineage

## Monitoring Views Already Available

These views are the main foundation for dashboard work:

### `v_candle_readiness`

Use for:

- earliest/latest open time per timeframe
- row counts
- warehouse readiness view

### `v_replay_readiness`

Use for:

- replay watermark status
- last replayed candle per strategy/timeframe
- whether required replay is ready

### `v_signal_state`

Use for:

- latest signal candidates
- latest confirmed or rejected signals
- signal state history

### `v_detector_state`

Use for:

- latest detector outputs
- market structure/sweep/liquidity state monitor

### `v_handoff_completeness`

Use for:

- startup readiness per timeframe
- strategy-required vs storage-only split
- handoff readiness for live operation
- live lag after replay

### `v_candle_gap_status`

Use for:

- tolerated vs unresolved gaps
- supported-by timeframe evidence
- startup-history and backfill-worker gap audits

## Dashboard Monitoring

The dashboard service is now implemented as a separate read-only service.

Current stack:

- `FastAPI`
- `asyncpg`
- `Jinja2`
- `Chart.js`
- Railway-compatible `uvicorn` entrypoint

### Current Goal

Provide a read-only dashboard outside the bot process that shows:

- whether the bot is healthy
- whether startup/handoff is complete
- whether candle/replay state is trustworthy
- what the detectors and strategy currently see
- what trades are open or recently closed
- whether the persistence layer is healthy

### Current Architecture

#### Backend

Use a FastAPI service with read-only PostgreSQL access.

Responsibilities:

- query monitoring views
- expose JSON endpoints
- optionally expose Redis health summary
- never place trades
- never mutate strategy state

#### Frontend

Use a simple web UI that polls the backend:

- every `5-15s` for live runtime pages
- every `30-60s` for warehouse/integrity pages

#### Security

- dashboard uses a read-only PostgreSQL user
- dashboard must not share execution secrets unnecessarily
- dashboard stays outside `main_strategy_live.py`

### Implemented Pages

#### 1. Overview

Purpose:

- one-screen operational truth

Widgets:

- bot online/offline
- deployment key
- broker login/environment
- execution mode
- latest runtime snapshot time
- strategy live ready yes/no
- unresolved gaps count
- open trades count
- last signal time/type

Primary data sources:

- `strategy_runtime_snapshots`
- `deployments`
- `broker_accounts`
- `v_handoff_completeness`
- `v_candle_gap_status`
- `v_signal_state`

#### 2. Startup and Handoff

Purpose:

- validate restart safety

Widgets:

- candle history readiness by required timeframe
- replay readiness by required timeframe
- handoff readiness by all tracked timeframes
- live lag seconds
- latest replay snapshot

Primary data sources:

- `v_candle_readiness`
- `v_replay_readiness`
- `v_handoff_completeness`

#### 3. Candle Warehouse

Purpose:

- verify market-data continuity

Widgets:

- row counts by timeframe
- earliest/latest candle per timeframe
- latest stored candle lag
- tolerated gap list
- unresolved gap list

Primary data sources:

- `v_candle_readiness`
- `v_candle_gap_status`

#### 4. Detector and Signal Monitor

Purpose:

- show what the bot currently sees

Widgets:

- latest detector states
- latest signal candidates
- latest confirmed signals
- latest rejected signals
- invalidation reasons

Primary data sources:

- `v_detector_state`
- `v_signal_state`
- `detector_state_events`
- `strategy_signal_events`

#### 5. Trade Monitor

Purpose:

- track replay/live trade lifecycle

Widgets:

- open positions
- latest closed trades
- lifecycle event timeline
- entry price / SL / TP state
- replay vs live trade mode split

Primary data sources:

- `strategy_positions`
- `trade_lifecycle_events`

#### 6. Recent Activity

Purpose:

- show the last 48 hours of signals and trade events as one operator feed

Widgets:

- 48-hour summary cards
- hourly activity chart
- daily net PnL chart
- event mix and mode mix
- recent daily summary table
- merged signal/trade timeline

Primary data sources:

- `strategy_signal_events`
- `trade_lifecycle_events`
- `strategy_positions`

#### 7. Persistence and Infra

Purpose:

- support operations and debugging

Widgets:

- PG writer health
- latest consumer offset
- persisted event count
- Redis health
- database integrity result
- last validation timestamp

Primary data sources:

- `consumer_offsets`
- `persisted_events`
- `scripts/collect_pg_metrics.py`
- `scripts/check_db_integrity.py`

### Implemented API Endpoints

V1 endpoint set:

- `GET /health`
- `GET /api/overview`
- `GET /api/startup`
- `GET /api/candles`
- `GET /api/gaps`
- `GET /api/detectors`
- `GET /api/signals`
- `GET /api/trades`
- `GET /api/activity`
- `GET /api/persistence`
- `GET /api/integrity`
- `GET /api/docs`

### Endpoint-to-View Mapping

- `/api/overview`
  - `strategy_runtime_snapshots`
  - `deployments`
  - `broker_accounts`
  - `v_handoff_completeness`

- `/api/startup`
  - `v_replay_readiness`
  - `v_handoff_completeness`

- `/api/candles`
  - `v_candle_readiness`

- `/api/gaps`
  - `v_candle_gap_status`

- `/api/detectors`
  - `v_detector_state`

- `/api/signals`
  - `v_signal_state`

- `/api/trades`
  - `strategy_positions`
  - `trade_lifecycle_events`

- `/api/activity`
  - `strategy_signal_events`
  - `trade_lifecycle_events`
  - `strategy_positions`

- `/api/persistence`
  - `consumer_offsets`
  - `persisted_events`

- `/api/integrity`
  - latest result of `scripts/check_db_integrity.py`

### Verified HTML Routes

- `/overview`
- `/startup`
- `/warehouse`
- `/signals`
- `/trades`
- `/infra`

### V1 Acceptance Criteria

Dashboard V1 is successful when it can show:

- whether live startup is ready
- whether replay is ready
- current candle freshness by timeframe
- tolerated vs unresolved gaps
- latest detector and signal states
- open and closed trade lifecycle
- persistence/infra health

### Next Dashboard Iteration

Recommended next steps for the dashboard itself:

1. add authentication for non-local deployment
2. add partial live polling instead of full-page auto refresh
3. add chart drilldowns for detector and trade timelines
4. add deployment/version metadata cards
5. add a dedicated integrity history table for trending audit health over time

## Railway Deployment

Recommended Railway process model:

1. bot service
   - `python3 main_strategy_live.py`
2. PG writer service
   - `python3 run_pg_writer.py`
3. optional one-shot or scheduled backfill/maintenance service
   - `python3 run_candle_backfill.py`
4. future dashboard service
   - `python3 run_dashboard.py`

Recommended first Railway execution mode:

- `LIVE_EXECUTION_MODE=detect_only`
- `AUTO_EXECUTE_ON_DEMO=false`
- `PERSISTENCE_MODE=active`
- `CANDLE_STARTUP_SOURCE=websocket_first`

## Troubleshooting

### PostgreSQL / pgAdmin issues

- verify service is running
- verify host/port match your setup
- this project commonly uses `127.0.0.1:5433`

### Redis issues

- ensure Redis is running
- `redis-cli ping` should return `PONG`

### Slow first startup

This is expected when:

- a 1-year history check is required
- missing candles must be fetched from Deriv
- historical replay must run before websocket handoff

Subsequent startups should be much faster because warehouse and replay state already exist.

### Startup blocked by gaps

Check:

- `v_candle_gap_status`
- `scripts/check_db_integrity.py`

Remember:

- tolerated broker/window gaps do not block readiness
- unresolved data gaps do

## Important Notes

- `backup/` contains archived legacy files and prior cleanup artifacts.
- `.env` must stay out of version control.
- the live runner is production-style but should still be validated thoroughly on demo before any stronger execution mode.

## Disclaimer

This software is for research, engineering, and controlled trading-system development. Synthetic or leveraged trading can cause significant losses. You are responsible for deployment, risk controls, credentials, and live execution decisions.
