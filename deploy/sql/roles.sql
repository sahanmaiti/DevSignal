-- Staging database roles. Apply only on an isolated database.
-- Both roles are NOLOGIN until an operator sets a password out of band.
-- The local pilot smoke does that on its disposable database with random passwords.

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
GRANT SELECT ON jobs, pipeline_runs, pipeline_source_status, scrape_runs TO api_runtime;
GRANT SELECT, INSERT, UPDATE ON applications, users, api_keys TO api_runtime;

-- Job writes discovery, scores, and drafts. It does not write credentials.
GRANT SELECT, INSERT, UPDATE ON jobs TO job_runtime;
GRANT USAGE, SELECT ON SEQUENCE jobs_id_seq TO job_runtime;
GRANT SELECT, INSERT, UPDATE ON pipeline_runs, pipeline_source_status TO job_runtime;

-- Supabase's pooler drops the timeouts the client asks for when it connects, so
-- the roles carry them. Keep these equal to the defaults in config/settings.py.
ALTER ROLE api_runtime SET statement_timeout = '5s';
ALTER ROLE api_runtime SET lock_timeout = '2s';
ALTER ROLE job_runtime SET statement_timeout = '5s';
ALTER ROLE job_runtime SET lock_timeout = '2s';
