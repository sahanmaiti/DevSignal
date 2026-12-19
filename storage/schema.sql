-- storage/schema.sql
--
-- PURPOSE:
--   Fresh-install schema at the current Alembic head.
--   Safe to re-run — every statement uses IF NOT EXISTS / OR REPLACE.
--   Databases created from tests/fixtures/schema_day1.sql, or from the
--   synthetic legacy fixture, upgrade through Alembic. See docs/MIGRATIONS.md.
--   Do not run `alembic upgrade head` against a database this file already built.
--
-- TABLE NAMING (ARCH-5):
-- Main schema for DevSignal.
-- The primary table is `jobs`.
-- All application code should reference `jobs` directly.
--
-- PLACEMENT: storage/schema.sql


-- ═══════════════════════════════════════════════════════════════════════
-- EXTENSIONS
-- ═══════════════════════════════════════════════════════════════════════

CREATE EXTENSION IF NOT EXISTS "pgcrypto";


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: jobs
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jobs (

    id                  SERIAL          PRIMARY KEY,

    date_found          TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    job_source          VARCHAR(50)     NOT NULL DEFAULT '',
    apply_link          TEXT            NOT NULL DEFAULT '',
    job_hash            VARCHAR(32)     NOT NULL UNIQUE,

    company             TEXT            NOT NULL DEFAULT '',
    role                TEXT            NOT NULL DEFAULT '',
    location            TEXT            NOT NULL DEFAULT '',

    remote              VARCHAR(10)     NOT NULL DEFAULT 'Unknown'
                            CHECK (remote IN ('Yes', 'No', 'Hybrid', 'Unknown')),

    visa_sponsorship    VARCHAR(10)     NOT NULL DEFAULT 'Unknown'
                            CHECK (visa_sponsorship IN ('Yes', 'No', 'Unknown')),

    experience_req      VARCHAR(100)    NOT NULL DEFAULT '',
    tech_stack          TEXT            NOT NULL DEFAULT '',
    description_raw     TEXT            NOT NULL DEFAULT '',

    recruiter_name      VARCHAR(200)    NOT NULL DEFAULT '',
    recruiter_role      VARCHAR(200)    NOT NULL DEFAULT '',
    linkedin_profile    TEXT            NOT NULL DEFAULT '',
    email               VARCHAR(200)    NOT NULL DEFAULT '',

    opportunity_score   SMALLINT
                            CHECK (
                                opportunity_score IS NULL
                                OR (
                                    opportunity_score >= 0
                                    AND opportunity_score <= 100
                                )
                            ),

    score_breakdown     JSONB,
    score_method        TEXT
                            CHECK (
                                score_method IS NULL
                                OR score_method IN (
                                    'heuristic',
                                    'model',
                                    'invalid_output',
                                    'provider_error'
                                )
                            ),
    score_model         TEXT,
    score_rules_version TEXT,
    score_input_hash    TEXT,
    score_explanation   TEXT,
    draft_text          TEXT,
    draft_status        TEXT
                            CHECK (
                                draft_status IS NULL
                                OR draft_status IN ('absent', 'reviewable')
                            ),
    outreach_message    TEXT            NOT NULL DEFAULT '',

    applied             BOOLEAN         NOT NULL DEFAULT FALSE,

    response_status     VARCHAR(20)     NOT NULL DEFAULT ''
                            CHECK (
                                response_status IN (
                                    '',
                                    'No response',
                                    'Viewed',
                                    'Replied',
                                    'Rejected'
                                )
                            ),

    interview_stage     VARCHAR(20)     NOT NULL DEFAULT ''
                            CHECK (
                                interview_stage IN (
                                    '',
                                    'Phone screen',
                                    'Technical',
                                    'Final round',
                                    'Offer',
                                    'Rejected'
                                )
                            ),

    source_job_id       TEXT,
    source_url          TEXT,
    last_seen_at        TIMESTAMPTZ,
    listing_status      TEXT            NOT NULL DEFAULT 'active'
                            CHECK (listing_status IN ('active', 'expired')),
    expired_at          TIMESTAMPTZ,

    updated_at          TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: companies_watchlist
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS companies_watchlist (
    id                  SERIAL          PRIMARY KEY,
    company             VARCHAR(200)    NOT NULL UNIQUE,
    ios_product_desc    TEXT            NOT NULL DEFAULT '',
    company_url         TEXT            NOT NULL DEFAULT '',
    linkedin_url        TEXT            NOT NULL DEFAULT '',
    funding_stage       VARCHAR(50)     NOT NULL DEFAULT '',
    notes               TEXT            NOT NULL DEFAULT '',
    added_at            TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: scrape_runs
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS scrape_runs (
    id                  SERIAL          PRIMARY KEY,
    started_at          TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    finished_at         TIMESTAMPTZ,
    jobs_found          INTEGER         NOT NULL DEFAULT 0,
    jobs_new            INTEGER         NOT NULL DEFAULT 0,
    jobs_scored         INTEGER         NOT NULL DEFAULT 0,
    errors              TEXT            NOT NULL DEFAULT '',

    triggered_by        VARCHAR(20)     NOT NULL DEFAULT 'manual'
                            CHECK (
                                triggered_by IN (
                                    'manual',
                                    'n8n',
                                    'cron'
                                )
                            )
);


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: users
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS users (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    email           TEXT        UNIQUE NOT NULL,
    hashed_password TEXT        NOT NULL,
    plan            TEXT        NOT NULL DEFAULT 'free'
                                    CHECK (
                                        plan IN (
                                            'free',
                                            'pro',
                                            'enterprise'
                                        )
                                    ),

    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: device_tokens
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS device_tokens (
    id          SERIAL      PRIMARY KEY,
    token       TEXT        UNIQUE NOT NULL,
    platform    TEXT        NOT NULL DEFAULT 'ios',

    user_id     UUID REFERENCES users(id) ON DELETE CASCADE,

    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: applications
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS applications (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),

    job_id      INTEGER     NOT NULL
                                REFERENCES jobs(id)
                                ON DELETE CASCADE,

    user_id     UUID
                    REFERENCES users(id)
                    ON DELETE CASCADE,

    stage       TEXT        NOT NULL DEFAULT 'applied',
    applied_at  TIMESTAMPTZ DEFAULT NOW(),
    notes       TEXT,
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);


CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_job_id_personal
    ON applications (job_id)
    WHERE user_id IS NULL;


CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_user_job_multiuser
    ON applications (user_id, job_id)
    WHERE user_id IS NOT NULL;


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: api_keys
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS api_keys (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),

    user_id     UUID NOT NULL
                    REFERENCES users(id)
                    ON DELETE CASCADE,

    key_hash    TEXT        UNIQUE NOT NULL,
    name        TEXT        NOT NULL DEFAULT 'default',
    last_used   TIMESTAMPTZ,
    revoked     BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- ═══════════════════════════════════════════════════════════════════════
-- INDEXES
-- ═══════════════════════════════════════════════════════════════════════

CREATE INDEX IF NOT EXISTS idx_jobs_score
    ON jobs (opportunity_score DESC NULLS LAST);

CREATE INDEX IF NOT EXISTS idx_jobs_applied
    ON jobs (applied);

CREATE INDEX IF NOT EXISTS idx_jobs_date
    ON jobs (date_found DESC);

CREATE INDEX IF NOT EXISTS idx_jobs_source
    ON jobs (job_source);

CREATE INDEX IF NOT EXISTS idx_jobs_hash
    ON jobs (job_hash);

CREATE INDEX IF NOT EXISTS idx_jobs_unscored
    ON jobs (id)
    WHERE opportunity_score IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_source_job_id
    ON jobs (job_source, source_job_id)
    WHERE source_job_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_jobs_source_url
    ON jobs (job_source, source_url);

CREATE INDEX IF NOT EXISTS idx_applications_stage
    ON applications (stage);

CREATE INDEX IF NOT EXISTS idx_applications_user_stage
    ON applications (user_id, stage)
    WHERE user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_device_tokens_token
    ON device_tokens (token);

CREATE INDEX IF NOT EXISTS idx_device_tokens_user_id
    ON device_tokens (user_id)
    WHERE user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_users_plan
    ON users (plan);

CREATE INDEX IF NOT EXISTS idx_api_keys_user_id
    ON api_keys (user_id);

CREATE INDEX IF NOT EXISTS idx_api_keys_key_hash
    ON api_keys (key_hash);


-- ═══════════════════════════════════════════════════════════════════════
-- TRIGGER FUNCTIONS
-- ═══════════════════════════════════════════════════════════════════════

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


-- ═══════════════════════════════════════════════════════════════════════
-- TRIGGERS
-- ═══════════════════════════════════════════════════════════════════════

DROP TRIGGER IF EXISTS trg_jobs_updated_at ON jobs;

CREATE TRIGGER trg_jobs_updated_at
    BEFORE UPDATE ON jobs
    FOR EACH ROW
    EXECUTE FUNCTION set_updated_at();


DROP TRIGGER IF EXISTS trg_users_updated_at ON users;

CREATE TRIGGER trg_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();


DROP TRIGGER IF EXISTS update_applications_updated_at ON applications;

CREATE TRIGGER update_applications_updated_at
    BEFORE UPDATE ON applications
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();


DROP TRIGGER IF EXISTS update_device_tokens_updated_at ON device_tokens;

CREATE TRIGGER update_device_tokens_updated_at
    BEFORE UPDATE ON device_tokens
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();


-- ═══════════════════════════════════════════════════════════════════════
-- TRIGGER: sync applications.stage → jobs
-- ═══════════════════════════════════════════════════════════════════════

CREATE OR REPLACE FUNCTION sync_application_to_jobs()
RETURNS TRIGGER AS $$
DECLARE
    v_response_status  TEXT;
    v_interview_stage  TEXT;
BEGIN
    IF NEW.user_id IS NOT NULL THEN
        RETURN NEW;
    END IF;

    CASE NEW.stage

        WHEN 'replied' THEN
            v_response_status := 'Replied';
            v_interview_stage := '';

        WHEN 'interview' THEN
            v_response_status := 'Replied';
            v_interview_stage := 'Technical';

        WHEN 'offer' THEN
            v_response_status := 'Replied';
            v_interview_stage := 'Offer';

        WHEN 'rejected' THEN
            v_response_status := 'Rejected';
            v_interview_stage := 'Rejected';

        ELSE
            v_response_status := 'No response';
            v_interview_stage := '';

    END CASE;

    UPDATE jobs
    SET
        applied = TRUE,
        response_status = v_response_status,
        interview_stage = v_interview_stage
    WHERE id = NEW.job_id;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


DROP TRIGGER IF EXISTS trg_sync_application_to_jobs
ON applications;


CREATE TRIGGER trg_sync_application_to_jobs
    AFTER INSERT OR UPDATE OF stage
    ON applications
    FOR EACH ROW
    EXECUTE FUNCTION sync_application_to_jobs();


CREATE OR REPLACE VIEW application_ownership_quarantine AS
SELECT id, job_id, stage, notes
FROM applications
WHERE user_id IS NULL;


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: pipeline_runs
-- One row per pipeline and UTC slot. The fencing token orders lease owners.
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS pipeline_runs (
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


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: pipeline_source_status
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS pipeline_source_status (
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


-- ═══════════════════════════════════════════════════════════════════════
-- TABLE: notification_outbox
-- A suppressed row is not a delivery. Day 5 never moves it to a sendable state.
-- ═══════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS notification_outbox (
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


-- ═══════════════════════════════════════════════════════════════════════
-- VERIFICATION
-- ═══════════════════════════════════════════════════════════════════════

DO $$
BEGIN
    RAISE NOTICE 'DevSignal schema applied successfully.';
END $$;