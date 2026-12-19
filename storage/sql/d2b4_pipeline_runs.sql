CREATE TABLE pipeline_runs (
    id                UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline          TEXT            NOT NULL DEFAULT 'pilot',
    slot              TIMESTAMPTZ     NOT NULL,
    mode              TEXT            NOT NULL,
    status            TEXT            NOT NULL,
    fencing_token     BIGINT          NOT NULL,
    lease_expires_at  TIMESTAMPTZ     NOT NULL,
    owner             TEXT            NOT NULL,
    heartbeat_at      TIMESTAMPTZ,
    attempt           INTEGER         NOT NULL,
    stage             TEXT            NOT NULL DEFAULT '',
    checkpoint        JSONB           NOT NULL DEFAULT '{"sources": {}}'::jsonb,
    summary           JSONB,
    error_code        TEXT            NOT NULL DEFAULT '',
    started_at        TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    finished_at       TIMESTAMPTZ,
    CONSTRAINT pipeline_runs_slot_key UNIQUE (pipeline, slot),
    CONSTRAINT pipeline_runs_mode_check CHECK (
        mode IN ('fixture', 'manual', 'scheduled')
    ),
    CONSTRAINT pipeline_runs_status_check CHECK (
        status IN (
            'running',
            'interrupted',
            'succeeded',
            'partial',
            'failed',
            'empty',
            'skipped'
        )
    ),
    CONSTRAINT pipeline_runs_attempt_check CHECK (attempt >= 1)
);

CREATE TABLE pipeline_source_status (
    run_id            UUID            NOT NULL REFERENCES pipeline_runs (id) ON DELETE CASCADE,
    source            TEXT            NOT NULL,
    status            TEXT            NOT NULL,
    kept              INTEGER         NOT NULL DEFAULT 0,
    inserted          INTEGER         NOT NULL DEFAULT 0,
    updated           INTEGER         NOT NULL DEFAULT 0,
    conflicts         INTEGER         NOT NULL DEFAULT 0,
    expired           INTEGER         NOT NULL DEFAULT 0,
    aliased           INTEGER         NOT NULL DEFAULT 0,
    requests          INTEGER         NOT NULL DEFAULT 0,
    bytes_read        INTEGER         NOT NULL DEFAULT 0,
    error_code        TEXT            NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, source)
);

-- A suppressed row is not a delivery. Day 5 never moves it to a sendable state.
CREATE TABLE notification_outbox (
    id                UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline          TEXT            NOT NULL,
    slot              TIMESTAMPTZ     NOT NULL,
    channel           TEXT            NOT NULL,
    destination       TEXT            NOT NULL,
    kind              TEXT            NOT NULL,
    state             TEXT            NOT NULL,
    payload           JSONB           NOT NULL DEFAULT '{}'::jsonb,
    attempt           INTEGER         NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    CONSTRAINT notification_outbox_key UNIQUE (
        pipeline, slot, channel, destination, kind
    ),
    CONSTRAINT notification_outbox_state_check CHECK (
        state IN (
            'suppressed',
            'held',
            'sending',
            'sent',
            'ambiguous',
            'failed'
        )
    )
);
