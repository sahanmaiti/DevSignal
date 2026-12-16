ALTER TABLE jobs
    ADD COLUMN source_job_id TEXT,
    ADD COLUMN source_url TEXT,
    ADD COLUMN last_seen_at TIMESTAMPTZ,
    ADD COLUMN listing_status TEXT NOT NULL DEFAULT 'active',
    ADD COLUMN expired_at TIMESTAMPTZ;

ALTER TABLE jobs
    ADD CONSTRAINT jobs_listing_status_check
    CHECK (listing_status IN ('active', 'expired'));

CREATE UNIQUE INDEX idx_jobs_source_job_id
    ON jobs (job_source, source_job_id)
    WHERE source_job_id IS NOT NULL;

CREATE INDEX idx_jobs_source_url
    ON jobs (job_source, source_url);
