-- Tracker rows changed since the move, with enough of each job to recreate it.
-- psql -X "$HOSTED_URL" -v ON_ERROR_STOP=1 -v since="$MOVED_AT" -f deploy/sql/tracker_export.sql > newer.csv
COPY (
    SELECT j.job_hash, j.role, j.company, j.apply_link, j.job_source, j.opportunity_score,
           j.date_found, u.email AS account, a.stage, a.notes, a.applied_at
    FROM applications a
    JOIN jobs j ON j.id = a.job_id
    JOIN users u ON u.id = a.user_id
    WHERE a.updated_at >= :'since'
) TO STDOUT CSV HEADER;
