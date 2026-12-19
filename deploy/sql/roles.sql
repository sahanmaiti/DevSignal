-- Staging database roles. Apply only on an isolated database.
-- Both roles are NOLOGIN until an operator sets a password out of band.
-- The local pilot smoke enables LOGIN on the disposable database and uses
-- the container's local trust line. It does not set a password.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'api_runtime') THEN
    CREATE ROLE api_runtime NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'job_runtime') THEN
    CREATE ROLE job_runtime NOLOGIN;
  END IF;
END
$$;

DO $$
DECLARE
  dbname text := current_database();
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO api_runtime, job_runtime', dbname);
END
$$;

GRANT USAGE ON SCHEMA public TO api_runtime, job_runtime;

-- API reads the feed and run status. It writes tracker rows and credentials.
GRANT SELECT ON jobs, pipeline_runs, scrape_runs TO api_runtime;
GRANT SELECT, INSERT, UPDATE ON applications, users, api_keys TO api_runtime;

-- Job writes discovery, scores, drafts, and the outbox. It does not write credentials.
GRANT SELECT, INSERT, UPDATE ON jobs TO job_runtime;
GRANT USAGE, SELECT ON SEQUENCE jobs_id_seq TO job_runtime;
GRANT SELECT, INSERT, UPDATE ON pipeline_runs, pipeline_source_status, notification_outbox TO job_runtime;
