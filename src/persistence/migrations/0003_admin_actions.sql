CREATE TABLE IF NOT EXISTS admin_actions (
    admin_action_id BIGSERIAL PRIMARY KEY,
    action_code TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'started',
    result JSONB,
    error TEXT,
    completed_at TIMESTAMPTZ,
    meta JSONB
);

CREATE INDEX IF NOT EXISTS idx_admin_actions_requested_at
    ON admin_actions (requested_at DESC);
