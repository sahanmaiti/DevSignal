-- Run on both databases after a copy. Every line must match.
-- psql -X "$URL" -qtAf deploy/sql/reconcile.sql
SET timezone = 'UTC';
SELECT 'jobs', count(*), md5(string_agg(j::text, ',' ORDER BY id)) FROM jobs j
UNION ALL SELECT 'applications', count(*), md5(string_agg(a::text, ',' ORDER BY id)) FROM applications a
UNION ALL SELECT 'users', count(*), md5(string_agg(u::text, ',' ORDER BY id)) FROM users u
UNION ALL SELECT 'api_keys', count(*), md5(string_agg(k::text, ',' ORDER BY id)) FROM api_keys k
UNION ALL SELECT 'pipeline_runs', count(*), md5(string_agg(r::text, ',' ORDER BY id)) FROM pipeline_runs r
UNION ALL SELECT 'jobs_id_seq', last_value, NULL FROM jobs_id_seq
UNION ALL SELECT 'revision', NULL, version_num FROM alembic_version;
