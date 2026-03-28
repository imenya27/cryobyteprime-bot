-- Project path: src/persistence/migrations/0001_normalized_foundation.sql
-- Production-grade normalized persistence foundation.

CREATE TABLE IF NOT EXISTS instruments (
    instrument_id BIGSERIAL PRIMARY KEY,
    symbol TEXT NOT NULL UNIQUE,
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS timeframes (
    timeframe_id BIGSERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL UNIQUE,
    seconds INTEGER NOT NULL UNIQUE CHECK (seconds > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS strategies (
    strategy_id BIGSERIAL PRIMARY KEY,
    strategy_code TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS strategy_models (
    model_id BIGSERIAL PRIMARY KEY,
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    model_code TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (strategy_id, model_code)
);

CREATE TABLE IF NOT EXISTS detectors (
    detector_id BIGSERIAL PRIMARY KEY,
    detector_code TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS data_sources (
    source_id BIGSERIAL PRIMARY KEY,
    source_code TEXT NOT NULL UNIQUE,
    source_kind TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS broker_accounts (
    broker_account_id BIGSERIAL PRIMARY KEY,
    broker_name TEXT NOT NULL,
    login_id TEXT NOT NULL,
    environment TEXT,
    currency TEXT,
    account_group TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (broker_name, login_id)
);

CREATE TABLE IF NOT EXISTS deployments (
    deployment_id BIGSERIAL PRIMARY KEY,
    deployment_key TEXT NOT NULL UNIQUE,
    strategy_id BIGINT REFERENCES strategies(strategy_id) ON DELETE SET NULL,
    broker_account_id BIGINT REFERENCES broker_accounts(broker_account_id) ON DELETE SET NULL,
    environment TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'STARTING',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

INSERT INTO timeframes (code, label, seconds)
VALUES
    ('D', '1d', 86400),
    ('H4', '4h', 14400),
    ('H1', '1h', 3600),
    ('M15', '15m', 900),
    ('M5', '5m', 300),
    ('M1', '1m', 60)
ON CONFLICT (code) DO UPDATE
SET
    label = EXCLUDED.label,
    seconds = EXCLUDED.seconds;

CREATE TABLE IF NOT EXISTS warehouse_candles_d1 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_d1_lookup
    ON warehouse_candles_d1 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS warehouse_candles_h4 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_h4_lookup
    ON warehouse_candles_h4 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS warehouse_candles_h1 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_h1_lookup
    ON warehouse_candles_h1 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS warehouse_candles_m15 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_m15_lookup
    ON warehouse_candles_m15 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS warehouse_candles_m5 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_m5_lookup
    ON warehouse_candles_m5 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS warehouse_candles_m1 (
    candle_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    source_id BIGINT NOT NULL REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    open_time TIMESTAMPTZ NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source_open_epoch_ms BIGINT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, open_time),
    CHECK (high >= low),
    CHECK (high >= GREATEST(open, close)),
    CHECK (low <= LEAST(open, close))
);
CREATE INDEX IF NOT EXISTS idx_warehouse_candles_m1_lookup
    ON warehouse_candles_m1 (instrument_id, open_time DESC);

CREATE TABLE IF NOT EXISTS persisted_events (
    event_row_id BIGSERIAL PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    strategy_id BIGINT REFERENCES strategies(strategy_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    timeframe_id BIGINT REFERENCES timeframes(timeframe_id) ON DELETE SET NULL,
    detector_id BIGINT REFERENCES detectors(detector_id) ON DELETE SET NULL,
    source_id BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    event_time TIMESTAMPTZ NOT NULL,
    stream_name TEXT,
    redis_msg_id TEXT,
    payload JSONB NOT NULL,
    inserted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_persisted_events_time
    ON persisted_events (event_time DESC);
CREATE INDEX IF NOT EXISTS idx_persisted_events_type
    ON persisted_events (event_type);

CREATE TABLE IF NOT EXISTS strategy_runtime_snapshots (
    snapshot_id BIGSERIAL PRIMARY KEY,
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    deployment_id BIGINT REFERENCES deployments(deployment_id) ON DELETE SET NULL,
    broker_account_id BIGINT REFERENCES broker_accounts(broker_account_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    snapshot_time TIMESTAMPTZ NOT NULL,
    balance DOUBLE PRECISION,
    initial_balance DOUBLE PRECISION,
    open_trades_count INTEGER NOT NULL DEFAULT 0,
    pending_sweeps_count INTEGER NOT NULL DEFAULT 0,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (strategy_id, mode, snapshot_time)
);
CREATE INDEX IF NOT EXISTS idx_strategy_runtime_snapshots_lookup
    ON strategy_runtime_snapshots (strategy_id, mode, snapshot_time DESC);

CREATE TABLE IF NOT EXISTS strategy_positions (
    signal_id TEXT PRIMARY KEY,
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    model_id BIGINT REFERENCES strategy_models(model_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    broker_account_id BIGINT REFERENCES broker_accounts(broker_account_id) ON DELETE SET NULL,
    source_id BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    direction TEXT NOT NULL,
    status TEXT NOT NULL,
    entry_time TIMESTAMPTZ,
    exit_time TIMESTAMPTZ,
    entry_price DOUBLE PRECISION,
    exit_price DOUBLE PRECISION,
    pnl_cash DOUBLE PRECISION,
    contract_id TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_strategy_positions_status
    ON strategy_positions (strategy_id, mode, status, entry_time DESC);

CREATE TABLE IF NOT EXISTS trade_lifecycle_events (
    lifecycle_event_id BIGSERIAL PRIMARY KEY,
    signal_id TEXT NOT NULL REFERENCES strategy_positions(signal_id) ON DELETE CASCADE,
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    model_id BIGINT REFERENCES strategy_models(model_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    source_id BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    event_type TEXT NOT NULL,
    event_time TIMESTAMPTZ NOT NULL,
    status TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_trade_lifecycle_signal
    ON trade_lifecycle_events (signal_id, event_time DESC);

CREATE TABLE IF NOT EXISTS strategy_signal_events (
    signal_event_id BIGSERIAL PRIMARY KEY,
    signal_ref TEXT NOT NULL,
    signal_id TEXT,
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    model_id BIGINT REFERENCES strategy_models(model_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    timeframe_id BIGINT REFERENCES timeframes(timeframe_id) ON DELETE SET NULL,
    source_id BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    event_type TEXT NOT NULL,
    reason TEXT,
    event_time TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (signal_ref, event_type, event_time, mode)
);
CREATE INDEX IF NOT EXISTS idx_strategy_signal_events_lookup
    ON strategy_signal_events (strategy_id, mode, event_time DESC);

CREATE TABLE IF NOT EXISTS detector_state_events (
    detector_event_id BIGSERIAL PRIMARY KEY,
    detector_id BIGINT NOT NULL REFERENCES detectors(detector_id) ON DELETE CASCADE,
    strategy_id BIGINT REFERENCES strategies(strategy_id) ON DELETE SET NULL,
    instrument_id BIGINT REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    timeframe_id BIGINT REFERENCES timeframes(timeframe_id) ON DELETE SET NULL,
    source_id BIGINT REFERENCES data_sources(source_id) ON DELETE RESTRICT,
    mode TEXT NOT NULL DEFAULT 'live_detection',
    observation_type TEXT NOT NULL,
    observation_key TEXT NOT NULL,
    observed_time TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (detector_id, instrument_id, timeframe_id, mode, observation_type, observation_key)
);
CREATE INDEX IF NOT EXISTS idx_detector_state_events_lookup
    ON detector_state_events (detector_id, instrument_id, timeframe_id, observed_time DESC);

CREATE TABLE IF NOT EXISTS candle_coverage_watermarks (
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    timeframe_id BIGINT NOT NULL REFERENCES timeframes(timeframe_id) ON DELETE CASCADE,
    earliest_open_time TIMESTAMPTZ,
    latest_open_time TIMESTAMPTZ,
    row_count BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (instrument_id, timeframe_id)
);

CREATE TABLE IF NOT EXISTS replay_watermarks (
    strategy_id BIGINT NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    timeframe_id BIGINT NOT NULL REFERENCES timeframes(timeframe_id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    last_replayed_open_time TIMESTAMPTZ,
    last_signal_time TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'PENDING',
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (strategy_id, instrument_id, timeframe_id, mode)
);

CREATE TABLE IF NOT EXISTS consumer_offsets (
    consumer_name TEXT NOT NULL,
    stream_name TEXT NOT NULL,
    last_stream_id TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (consumer_name, stream_name)
);

CREATE OR REPLACE VIEW v_candle_readiness AS
SELECT
    i.symbol,
    tf.code AS timeframe,
    cw.earliest_open_time,
    cw.latest_open_time,
    cw.row_count,
    cw.updated_at
FROM candle_coverage_watermarks cw
JOIN instruments i ON i.instrument_id = cw.instrument_id
JOIN timeframes tf ON tf.timeframe_id = cw.timeframe_id;

CREATE OR REPLACE VIEW v_replay_readiness AS
SELECT
    s.strategy_code,
    i.symbol,
    tf.code AS timeframe,
    rw.mode,
    rw.last_replayed_open_time,
    rw.last_signal_time,
    rw.status,
    rw.updated_at,
    rw.details
FROM replay_watermarks rw
JOIN strategies s ON s.strategy_id = rw.strategy_id
JOIN instruments i ON i.instrument_id = rw.instrument_id
JOIN timeframes tf ON tf.timeframe_id = rw.timeframe_id;

CREATE OR REPLACE VIEW v_signal_state AS
SELECT DISTINCT ON (sse.signal_ref, sse.mode)
    sse.signal_ref,
    sse.signal_id,
    s.strategy_code,
    sm.model_code,
    i.symbol,
    tf.code AS timeframe,
    sse.mode,
    sse.event_type AS latest_event_type,
    sse.reason AS latest_reason,
    sse.event_time AS latest_event_time,
    sse.payload
FROM strategy_signal_events sse
JOIN strategies s ON s.strategy_id = sse.strategy_id
LEFT JOIN strategy_models sm ON sm.model_id = sse.model_id
LEFT JOIN instruments i ON i.instrument_id = sse.instrument_id
LEFT JOIN timeframes tf ON tf.timeframe_id = sse.timeframe_id
ORDER BY sse.signal_ref, sse.mode, sse.event_time DESC, sse.signal_event_id DESC;

CREATE OR REPLACE VIEW v_detector_state AS
SELECT DISTINCT ON (dse.detector_id, dse.instrument_id, dse.timeframe_id, dse.mode, dse.observation_key)
    d.detector_code,
    s.strategy_code,
    i.symbol,
    tf.code AS timeframe,
    dse.mode,
    dse.observation_type,
    dse.observation_key,
    dse.observed_time,
    dse.payload
FROM detector_state_events dse
JOIN detectors d ON d.detector_id = dse.detector_id
LEFT JOIN strategies s ON s.strategy_id = dse.strategy_id
LEFT JOIN instruments i ON i.instrument_id = dse.instrument_id
LEFT JOIN timeframes tf ON tf.timeframe_id = dse.timeframe_id
ORDER BY dse.detector_id, dse.instrument_id, dse.timeframe_id, dse.mode, dse.observation_key, dse.observed_time DESC, dse.detector_event_id DESC;

CREATE OR REPLACE VIEW v_handoff_completeness AS
SELECT
    s.strategy_code,
    i.symbol,
    tf.code AS timeframe,
    cw.earliest_open_time,
    cw.latest_open_time,
    cw.row_count,
    rw.last_replayed_open_time,
    rw.status AS replay_status,
    CASE
        WHEN cw.latest_open_time IS NULL THEN FALSE
        WHEN rw.last_replayed_open_time IS NULL THEN FALSE
        WHEN rw.last_replayed_open_time >= cw.latest_open_time THEN TRUE
        ELSE FALSE
    END AS handoff_ready
FROM strategies s
CROSS JOIN instruments i
JOIN timeframes tf ON tf.code IN ('D', 'H4', 'H1', 'M15', 'M5', 'M1')
LEFT JOIN candle_coverage_watermarks cw
    ON cw.instrument_id = i.instrument_id AND cw.timeframe_id = tf.timeframe_id
LEFT JOIN replay_watermarks rw
    ON rw.strategy_id = s.strategy_id
   AND rw.instrument_id = i.instrument_id
   AND rw.timeframe_id = tf.timeframe_id
   AND rw.mode = 'historical_replay';
