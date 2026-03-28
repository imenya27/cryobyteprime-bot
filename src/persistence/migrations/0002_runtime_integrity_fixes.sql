-- Project path: src/persistence/migrations/0002_runtime_integrity_fixes.sql
-- Runtime integrity fixes for broker-account lineage, handoff readiness semantics,
-- and explicit tolerated/unresolved candle gap dashboarding.

CREATE TABLE IF NOT EXISTS candle_gap_audits (
    gap_audit_id BIGSERIAL PRIMARY KEY,
    instrument_id BIGINT NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    timeframe_id BIGINT NOT NULL REFERENCES timeframes(timeframe_id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    gap_kind TEXT NOT NULL,
    gap_status TEXT NOT NULL CHECK (gap_status IN ('tolerated_broker_gap', 'unresolved_data_gap')),
    start_open_time TIMESTAMPTZ NOT NULL,
    end_open_time TIMESTAMPTZ NOT NULL,
    gap_seconds BIGINT NOT NULL CHECK (gap_seconds >= 0),
    supported_by_timeframe_id BIGINT REFERENCES timeframes(timeframe_id) ON DELETE SET NULL,
    detected_by TEXT NOT NULL DEFAULT 'system',
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (instrument_id, timeframe_id, mode, gap_kind, start_open_time, end_open_time, detected_by)
);

CREATE INDEX IF NOT EXISTS idx_candle_gap_audits_lookup
    ON candle_gap_audits (instrument_id, timeframe_id, mode, updated_at DESC);

CREATE OR REPLACE VIEW v_candle_gap_status AS
SELECT
    i.symbol,
    tf.code AS timeframe,
    cga.mode,
    cga.detected_by,
    cga.gap_kind,
    cga.gap_status,
    cga.start_open_time,
    cga.end_open_time,
    cga.gap_seconds,
    stf.code AS supported_by,
    cga.updated_at,
    cga.details
FROM candle_gap_audits cga
JOIN instruments i ON i.instrument_id = cga.instrument_id
JOIN timeframes tf ON tf.timeframe_id = cga.timeframe_id
LEFT JOIN timeframes stf ON stf.timeframe_id = cga.supported_by_timeframe_id;

DROP VIEW IF EXISTS v_handoff_completeness;

CREATE VIEW v_handoff_completeness AS
WITH timeframe_scope AS (
    SELECT
        tf.timeframe_id,
        tf.code,
        CASE
            WHEN tf.code IN ('H1', 'M15', 'M1') THEN 'strategy_required'
            ELSE 'storage_only'
        END AS timeframe_role,
        CASE
            WHEN tf.code IN ('H1', 'M15', 'M1') THEN TRUE
            ELSE FALSE
        END AS replay_required
    FROM timeframes tf
    WHERE tf.code IN ('D', 'H4', 'H1', 'M15', 'M5', 'M1')
)
SELECT
    s.strategy_code,
    i.symbol,
    ts.code AS timeframe,
    ts.timeframe_role,
    ts.replay_required,
    cw.earliest_open_time,
    cw.latest_open_time,
    cw.row_count,
    rw.last_replayed_open_time,
    rw.status AS replay_status,
    CASE
        WHEN ts.replay_required THEN 'historical_replay_watermark'
        ELSE 'storage_coverage_only'
    END AS readiness_basis,
    CASE
        WHEN ts.replay_required THEN
            COALESCE(rw.status = 'READY' AND rw.last_replayed_open_time IS NOT NULL, FALSE)
        ELSE
            cw.latest_open_time IS NOT NULL
    END AS handoff_ready,
    CASE
        WHEN rw.last_replayed_open_time IS NULL OR cw.latest_open_time IS NULL THEN NULL
        ELSE GREATEST(
            0,
            EXTRACT(EPOCH FROM (cw.latest_open_time - rw.last_replayed_open_time))::BIGINT
        )
    END AS live_lag_seconds
FROM strategies s
CROSS JOIN instruments i
JOIN timeframe_scope ts ON TRUE
LEFT JOIN candle_coverage_watermarks cw
    ON cw.instrument_id = i.instrument_id
   AND cw.timeframe_id = ts.timeframe_id
LEFT JOIN replay_watermarks rw
    ON rw.strategy_id = s.strategy_id
   AND rw.instrument_id = i.instrument_id
   AND rw.timeframe_id = ts.timeframe_id
   AND rw.mode = 'historical_replay';
