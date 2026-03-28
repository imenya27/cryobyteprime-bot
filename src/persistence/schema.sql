-- Project path: src/persistence/schema.sql
-- PostgreSQL durability schema for events, runtime state, trades, and candles.

CREATE TABLE IF NOT EXISTS event_log (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    event_ts_ms BIGINT NOT NULL,
    stream_name TEXT,
    source TEXT NOT NULL DEFAULT 'unknown',
    redis_msg_id TEXT,
    inserted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_event_log_event_ts_ms
    ON event_log (event_ts_ms DESC);

CREATE INDEX IF NOT EXISTS idx_event_log_event_type
    ON event_log (event_type);

CREATE TABLE IF NOT EXISTS runtime_state (
    strategy_id TEXT PRIMARY KEY,
    payload JSONB NOT NULL,
    updated_ms BIGINT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_runtime_state_updated_ms
    ON runtime_state (updated_ms DESC);

CREATE TABLE IF NOT EXISTS trade_journal (
    signal_id TEXT PRIMARY KEY,
    model TEXT,
    direction TEXT,
    status TEXT NOT NULL,
    entry_ts_ms BIGINT,
    exit_ts_ms BIGINT,
    entry_price DOUBLE PRECISION,
    exit_price DOUBLE PRECISION,
    pnl_cash DOUBLE PRECISION,
    contract_id TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trade_journal_status
    ON trade_journal (status);

CREATE INDEX IF NOT EXISTS idx_trade_journal_updated_at
    ON trade_journal (updated_at DESC);

CREATE TABLE IF NOT EXISTS candles (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, timeframe, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_tf_open_time
    ON candles (symbol, timeframe, open_time_ms DESC);

-- Timeframe-separated candle tables (production path).
-- Existing `candles` table is kept for backward compatibility.

CREATE TABLE IF NOT EXISTS candles_d1 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_d1_open_time
    ON candles_d1 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS candles_h4 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_h4_open_time
    ON candles_h4 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS candles_h1 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_h1_open_time
    ON candles_h1 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS candles_m15 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_m15_open_time
    ON candles_m15 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS candles_m5 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_m5_open_time
    ON candles_m5 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS candles_m1 (
    symbol TEXT NOT NULL,
    open_time_ms BIGINT NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'unknown',
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, open_time_ms)
);

CREATE INDEX IF NOT EXISTS idx_candles_m1_open_time
    ON candles_m1 (symbol, open_time_ms DESC);

CREATE TABLE IF NOT EXISTS consumer_offsets (
    consumer_name TEXT NOT NULL,
    stream_name TEXT NOT NULL,
    last_stream_id TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (consumer_name, stream_name)
);
