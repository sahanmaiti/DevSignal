-- Merge newer.csv from tracker_export.sql. Matches jobs by hash, because ids can differ.
-- psql -X "$OLD_URL" -v ON_ERROR_STOP=1 -f deploy/sql/tracker_import.sql < newer.csv

-- The database stays read-only for everyone else until this has finished.
SET default_transaction_read_only = off;
BEGIN;

CREATE TEMP TABLE newer (
    job_hash text, role text, company text, apply_link text, job_source text,
    opportunity_score int, date_found timestamptz, account text,
    stage text, notes text, applied_at timestamptz
);
\copy newer FROM pstdin CSV HEADER

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM newer n WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.email = n.account)
    ) THEN
        RAISE EXCEPTION 'newer.csv has tracker rows for an account that is not in this database';
    END IF;
END
$$;

INSERT INTO jobs (job_hash, role, company, apply_link, job_source, opportunity_score, date_found)
SELECT DISTINCT job_hash, role, company, apply_link, job_source, opportunity_score, date_found
FROM newer
ON CONFLICT (job_hash) DO NOTHING;

INSERT INTO applications (job_id, user_id, stage, notes, applied_at)
SELECT j.id, u.id, n.stage, n.notes, n.applied_at
FROM newer n
JOIN jobs j ON j.job_hash = n.job_hash
JOIN users u ON u.email = n.account
ON CONFLICT (user_id, job_id) WHERE user_id IS NOT NULL
DO UPDATE SET stage = EXCLUDED.stage, notes = EXCLUDED.notes;

COMMIT;
