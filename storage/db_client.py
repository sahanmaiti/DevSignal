# storage/db_client.py
#
# PURPOSE:
#   The single database interface for all of DevSignal.
#   Every read and write to PostgreSQL goes through this class.
#   No other file in the project imports psycopg2 directly.
#
# TABLE NAME NOTE (ARCH-5):
#   The canonical table is `jobs`.  All code should use FROM jobs.
#
# PLACEMENT: storage/db_client.py

import psycopg2
import psycopg2.extras
from psycopg2 import pool
from contextlib import contextmanager
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import (
    DATABASE_URL,
    DB_CONNECT_TIMEOUT,
    DB_LOCK_TIMEOUT_MS,
    DB_POOL_MAX,
    DB_POOL_MIN,
    DB_POOL_TIMEOUT,
    DB_STATEMENT_TIMEOUT_MS,
)


class PoolTimeout(Exception):
    """Raised when every pooled connection stays busy past the checkout limit."""


class DBClient:
    """
    Thread-safe PostgreSQL client for DevSignal.
    Uses a connection pool to avoid the overhead of opening
    a new connection for every query.
    """

    def __init__(
        self,
        min_connections: int | None = None,
        max_connections: int | None = None,
        dsn: str | None = None,
        *,
        connect: bool | None = None,
        connect_timeout: int | None = None,
        pool_timeout: float | None = None,
        statement_timeout_ms: int | None = None,
        lock_timeout_ms: int | None = None,
    ):
        self._connect_lock = threading.Lock()
        self._pool = None
        self._checkout: threading.Semaphore | None = None
        self._min_connections = DB_POOL_MIN if min_connections is None else min_connections
        self._max_connections = DB_POOL_MAX if max_connections is None else max_connections
        if self._max_connections > 10:
            self._max_connections = 10
        if self._min_connections < 1:
            self._min_connections = 1
        if self._min_connections > self._max_connections:
            self._min_connections = self._max_connections
        self._dsn = dsn or DATABASE_URL
        self._connect_timeout = DB_CONNECT_TIMEOUT if connect_timeout is None else connect_timeout
        self._pool_timeout = float(DB_POOL_TIMEOUT if pool_timeout is None else pool_timeout)
        self._statement_timeout_ms = (
            DB_STATEMENT_TIMEOUT_MS if statement_timeout_ms is None else statement_timeout_ms
        )
        self._lock_timeout_ms = DB_LOCK_TIMEOUT_MS if lock_timeout_ms is None else lock_timeout_ms
        # Scripts and the API still fail at first use when PostgreSQL is down.
        # Pytest has already imported this module before collection, including
        # unit tests that never open a connection.
        if connect is None:
            connect = "pytest" not in sys.modules
        if connect:
            self._connect()

    def _connect(self) -> None:
        if self._pool is not None:
            return
        with self._connect_lock:
            if self._pool is not None:
                return
            print("[DB] Connecting to PostgreSQL...")
            options = (
                f"-c statement_timeout={int(self._statement_timeout_ms)}"
                f" -c lock_timeout={int(self._lock_timeout_ms)}"
            )
            try:
                new_pool = pool.ThreadedConnectionPool(
                    minconn=self._min_connections,
                    maxconn=self._max_connections,
                    dsn=self._dsn,
                    connect_timeout=int(self._connect_timeout),
                    options=options,
                )
            except psycopg2.OperationalError:
                print("\n[DB] FATAL: Could not connect to PostgreSQL.")
                print("[DB] Error: connection failed")
                print("\n[DB] Checklist:")
                print("  1. Is Docker running?  →  open Docker Desktop")
                print("  2. Are containers up?  →  docker compose ps")
                print("  3. Is Postgres healthy? →  docker compose logs postgres")
                print("  4. Is port 5433 free?  →  lsof -i :5433")
                raise
            self._checkout = threading.Semaphore(self._max_connections)
            self._pool = new_pool
            print(
                f"[DB] Connection pool ready ({self._min_connections}-{self._max_connections} connections)"
            )

    # ─────────────────────────────────────────────────────────────────────
    # CONNECTION CONTEXT MANAGER
    # ─────────────────────────────────────────────────────────────────────

    @contextmanager
    def get_conn(self):
        self._connect()
        checkout = self._checkout
        if checkout is None or not checkout.acquire(timeout=self._pool_timeout):
            raise PoolTimeout("Timed out waiting for a database connection.")
        conn = None
        try:
            conn = self._pool.getconn()
            try:
                yield conn
                conn.commit()
            except Exception:
                if conn is not None:
                    conn.rollback()
                raise
            finally:
                if conn is not None:
                    self._pool.putconn(conn)
        finally:
            checkout.release()

    def ping(self) -> None:
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")

    # ─────────────────────────────────────────────────────────────────────
    # DEDUPLICATION METHODS
    # ─────────────────────────────────────────────────────────────────────

    def hash_exists(self, job_hash: str) -> bool:
        sql = "SELECT 1 FROM jobs WHERE job_hash = %s LIMIT 1"
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (job_hash,))
                return cur.fetchone() is not None

    def get_all_hashes(self) -> set:
        """
        Returns ALL existing job hashes as a Python set.
        NOTE: this is O(n) in DB size.  Prefer letting ON CONFLICT handle
        deduplication instead (see ARCH audit BUG-7 notes).
        """
        sql = "SELECT job_hash FROM jobs"
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return {row[0] for row in cur.fetchall()}

    # ─────────────────────────────────────────────────────────────────────
    # WRITE METHODS
    # ─────────────────────────────────────────────────────────────────────

    def insert_jobs(self, jobs: list) -> int:
        """
        Inserts a list of job dicts into the jobs table.
        ON CONFLICT (job_hash) DO NOTHING handles cross-run deduplication.
        Source identity and expiry go through upsert_source_batch and expire_absent.
        """
        if not jobs:
            return 0

        rows = []
        for j in jobs:
            rows.append((
                j.get("job_source", "")[:50],
                j.get("apply_link", ""),
                j.get("job_hash", "")[:32],
                j.get("company", "")[:200],
                j.get("role", "")[:300],
                j.get("location", "")[:200],
                j.get("remote", "Unknown")[:10],
                j.get("visa_sponsorship", "Unknown")[:10],
                j.get("experience_req", "")[:100],
                j.get("tech_stack", ""),
                j.get("description_raw", ""),
            ))

        sql = """
            INSERT INTO jobs (
                job_source, apply_link, job_hash,
                company, role, location,
                remote, visa_sponsorship, experience_req,
                tech_stack, description_raw
            )
            VALUES %s
            ON CONFLICT (job_hash) DO NOTHING
        """

        with self.get_conn() as conn:
            with conn.cursor() as cur:
                psycopg2.extras.execute_values(cur, sql, rows)
                inserted = cur.rowcount
                return inserted if inserted > 0 else len(rows)

    def update_score(self, job_id: int, score: int,
                    breakdown: dict, outreach_message: str) -> None:
        sql = """
            UPDATE jobs
            SET opportunity_score = %s,
                score_breakdown   = %s,
                outreach_message  = %s
            WHERE id = %s
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    score,
                    json.dumps(breakdown),
                    outreach_message,
                    job_id,
                ))

    def update_recruiter(self, job_id: int, recruiter_name: str,
                        recruiter_role: str, linkedin_profile: str,
                        email: str) -> None:
        sql = """
            UPDATE jobs
            SET recruiter_name   = %s,
                recruiter_role   = %s,
                linkedin_profile = %s,
                email            = %s
            WHERE id = %s
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (
                    recruiter_name or "",
                    recruiter_role or "",
                    linkedin_profile or "",
                    email or "",
                    job_id,
                ))

    def update_application_status(self, job_id: int, status: str) -> None:
        """Maps iOS tracker stage values to the legacy column schema on jobs."""
        STAGE_TO_INTERVIEW: dict = {
            "interview": "Technical",
            "offer":     "Offer",
            "rejected":  "Rejected",
        }
        interview_stage = STAGE_TO_INTERVIEW.get(status, "")

        if interview_stage:
            sql = """
                UPDATE jobs
                SET applied         = TRUE,
                    interview_stage = %s
                WHERE id = %s
            """
            params = (interview_stage, job_id)
        else:
            sql = "UPDATE jobs SET applied = TRUE WHERE id = %s"
            params = (job_id,)

        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)

    def update_application_legacy(self, job_id: int, applied: bool,
                                response_status: str = "",
                                interview_stage: str = "") -> None:
        """
        Updates application tracking columns on the jobs table directly.
        Used by the Streamlit dashboard.

        NOTE: For the iOS API layer, prefer the applications table via
        upsert_application() — the sync trigger keeps jobs in sync automatically.
        """
        sql = """
            UPDATE jobs
            SET applied          = %s,
                response_status  = %s,
                interview_stage  = %s
            WHERE id = %s
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (applied, response_status, interview_stage, job_id))

    # ─────────────────────────────────────────────────────────────────────
    # READ METHODS — scraper pipeline + Streamlit
    # ─────────────────────────────────────────────────────────────────────

    def get_unscored_jobs(self) -> list:
        sql = """
            SELECT
                id, company, role, location, remote,
                visa_sponsorship, experience_req, tech_stack,
                description_raw, apply_link, date_found, job_source
            FROM jobs
            WHERE opportunity_score IS NULL
            ORDER BY date_found DESC
        """
        with self.get_conn() as conn:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql)
                return [dict(row) for row in cur.fetchall()]

    def get_top_opportunities(self, min_score: int = 45,
                            limit: int = 5) -> list:
        """Returns top N scoring jobs from the last 12 hours for the Telegram digest."""
        sql = """
            SELECT
                id, company, role, location, remote, visa_sponsorship,
                opportunity_score, recruiter_name, linkedin_profile,
                apply_link, outreach_message, date_found, job_source
            FROM jobs
            WHERE opportunity_score >= %s
            AND date_found >= NOW() - INTERVAL '12 hours'
            ORDER BY opportunity_score DESC
            LIMIT %s
        """
        with self.get_conn() as conn:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql, (min_score, limit))
                return [dict(row) for row in cur.fetchall()]

    def get_all_opportunities(self, min_score: int = 0,
                            remote_only: bool = False,
                            unapplied_only: bool = False) -> list:
        """Returns jobs with optional filters. Used by run_watchlist.py and the API."""
        conditions = []
        params = []

        if min_score > 0:
            conditions.append("opportunity_score >= %s")
            params.append(min_score)

        if remote_only:
            conditions.append("remote = 'Yes'")

        if unapplied_only:
            conditions.append("applied = FALSE")

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

        sql = f"""
            SELECT *
            FROM jobs
            {where}
            ORDER BY date_found DESC
        """
        with self.get_conn() as conn:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql, params)
                return [dict(row) for row in cur.fetchall()]

    def get_stats(self) -> dict:
        """Returns aggregate statistics for dashboard summary cards."""
        sql = """
            SELECT
                COUNT(*)                                             AS total_jobs,
                COUNT(*) FILTER (WHERE applied = TRUE)              AS total_applied,
                COUNT(*) FILTER (WHERE response_status = 'Replied') AS total_responses,
                COUNT(*) FILTER (WHERE interview_stage != '')        AS total_interviews,
                ROUND(AVG(opportunity_score)::numeric, 1)           AS avg_score,
                COUNT(*) FILTER (WHERE remote = 'Yes')              AS remote_count,
                COUNT(*) FILTER (WHERE opportunity_score IS NULL)   AS unscored_count
            FROM jobs
        """
        with self.get_conn() as conn:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql)
                row = cur.fetchone()
                return dict(row) if row else {}

    # ─────────────────────────────────────────────────────────────────────
    # SCRAPE RUN LOGGING
    # ─────────────────────────────────────────────────────────────────────

    def start_scrape_run(self, triggered_by: str = "manual") -> int:
        sql = """
            INSERT INTO scrape_runs (triggered_by)
            VALUES (%s)
            RETURNING id
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (triggered_by,))
                run_id = cur.fetchone()[0]
                print(f"[DB] Scrape run #{run_id} started")
                return run_id

    def finish_scrape_run(self, run_id: int, jobs_found: int,
                        jobs_new: int, jobs_scored: int = 0,
                        errors: str = "") -> None:
        sql = """
            UPDATE scrape_runs
            SET finished_at = NOW(),
                jobs_found  = %s,
                jobs_new    = %s,
                jobs_scored = %s,
                errors      = %s
            WHERE id = %s
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (jobs_found, jobs_new, jobs_scored, errors, run_id))
                print(f"[DB] Scrape run #{run_id} finished — "
                    f"{jobs_found} found, {jobs_new} new")

    # ─────────────────────────────────────────────────────────────────────
    # WATCHLIST
    # ─────────────────────────────────────────────────────────────────────

    def add_to_watchlist(self, company: str, ios_product_desc: str = "",
                        company_url: str = "", linkedin_url: str = "",
                        funding_stage: str = "", notes: str = "") -> None:
        sql = """
            INSERT INTO companies_watchlist
                (company, ios_product_desc, company_url,
                linkedin_url, funding_stage, notes)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (company) DO NOTHING
        """
        with self.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (company, ios_product_desc, company_url,
                                linkedin_url, funding_stage, notes))

    def get_watchlist(self) -> list:
        sql = "SELECT * FROM companies_watchlist ORDER BY added_at DESC"
        with self.get_conn() as conn:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql)
                return [dict(row) for row in cur.fetchall()]

    # ─────────────────────────────────────────────────────────────────────
    # iOS API LAYER METHODS  (serve api/main.py endpoints)
    # ─────────────────────────────────────────────────────────────────────

    def _listing_clause(self, filters: dict) -> tuple[str, list]:
        """Shared predicate for the catalog page and its count.

        `applied` is the caller's own tracker, not the shared jobs.applied flag.
        An operator has no owner id, so applied=true matches nothing.
        """
        conditions = ["opportunity_score IS NOT NULL"]
        params: list = []

        if filters.get("min_score") is not None:
            conditions.append("opportunity_score >= %s")
            params.append(filters["min_score"])

        if filters.get("days_fresh") is not None:
            conditions.append("date_found >= NOW() - (%s * INTERVAL '1 day')")
            params.append(filters["days_fresh"])

        if filters.get("is_remote") is not None:
            conditions.append("remote = %s")
            params.append(filters["is_remote"])

        if filters.get("visa_sponsorship") is not None:
            visa = filters["visa_sponsorship"]
            if isinstance(visa, bool):
                visa = "Yes" if visa else "No"
            conditions.append("visa_sponsorship = %s")
            params.append(visa)

        if filters.get("source") is not None:
            conditions.append("job_source = %s")
            params.append(filters["source"])

        applied = filters.get("applied")
        owner_id = filters.get("owner_id")
        if applied is True and not owner_id:
            conditions.append("FALSE")
        elif applied is True:
            conditions.append(
                """EXISTS (
                    SELECT 1 FROM applications a
                    WHERE a.job_id = jobs.id AND a.user_id = %s::uuid
                )"""
            )
            params.append(owner_id)
        elif applied is False and owner_id:
            conditions.append(
                """NOT EXISTS (
                    SELECT 1 FROM applications a
                    WHERE a.job_id = jobs.id AND a.user_id = %s::uuid
                )"""
            )
            params.append(owner_id)

        return " AND ".join(conditions), params

    def get_jobs_filtered(self, filters: dict,
                    limit: int = 26, offset: int = 0) -> list:
        where_clause, params = self._listing_clause(filters)
        params = [*params, limit, offset]
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(
                f"""
                SELECT *
                FROM jobs
                WHERE {where_clause}
                ORDER BY date_found DESC, opportunity_score DESC, id DESC
                LIMIT %s OFFSET %s
                """,
                params,
            )
            rows = cursor.fetchall()

        return [dict(row) for row in rows]

    def count_jobs_filtered(self, filters: dict) -> int:
        where_clause, params = self._listing_clause(filters)
        with self.get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT COUNT(*) FROM jobs WHERE {where_clause}",
                params,
            )
            return cursor.fetchone()[0]

    def get_job_by_id(self, job_id: int) -> dict | None:
        """Returns a job by its integer primary key."""
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def upsert_application(self, job_id: int, stage: str,
                           user_id: str | None = None) -> dict:
        """Create or update one application.

        A user id uses the owned unique index and does not mirror jobs.applied.
        A missing user id keeps the personal NULL-owner conflict target for the
        existing database regression. HTTP routes always pass a user id.
        """
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            if user_id is None:
                cursor.execute("""
                    INSERT INTO applications (job_id, stage)
                    VALUES (%s, %s)
                    ON CONFLICT (job_id) WHERE user_id IS NULL
                    DO UPDATE SET stage = EXCLUDED.stage, updated_at = NOW()
                    RETURNING *
                """, (job_id, stage))
            else:
                cursor.execute("""
                    INSERT INTO applications (job_id, stage, user_id)
                    VALUES (%s, %s, %s::uuid)
                    ON CONFLICT (user_id, job_id) WHERE user_id IS NOT NULL
                    DO UPDATE SET stage = EXCLUDED.stage, updated_at = NOW()
                    RETURNING *
                """, (job_id, stage, user_id))
            return dict(cursor.fetchone())

    def _application_select(self) -> str:
        return """
            SELECT
                a.id,
                a.job_id,
                a.stage,
                a.applied_at,
                a.notes,
                a.updated_at,
                j.role                AS title,
                j.company,
                j.opportunity_score,
                j.job_source,
                j.apply_link
            FROM applications a
            JOIN jobs j ON a.job_id = j.id
        """

    def get_all_applications(self) -> list:
        """Returns every application. Internal checks only; the API does not call this."""
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(
                self._application_select() + " ORDER BY a.updated_at DESC"
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_applications(self, user_id: str) -> list:
        """Returns one client's applications. NULL-owner rows stay hidden."""
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(
                self._application_select()
                + " WHERE a.user_id = %s::uuid ORDER BY a.updated_at DESC, a.id",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def update_application(self, application_id: str,
                        stage: str | None,
                        notes: str | None,
                        user_id: str) -> dict | None:
        """Partial-update an application the caller owns."""
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            set_parts = ["updated_at = NOW()"]
            params: list = []

            if stage is not None:
                set_parts.append("stage = %s")
                params.append(stage)

            if notes is not None:
                set_parts.append("notes = %s")
                params.append(notes)

            params.extend([application_id, user_id])

            cursor.execute(f"""
                UPDATE applications
                SET {', '.join(set_parts)}
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
            """, params)

            row = cursor.fetchone()
            return dict(row) if row else None

    def get_jobs_by_ids(self, job_ids: list[int]) -> list:
        if not job_ids:
            return []
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(
                "SELECT * FROM jobs WHERE id = ANY(%s)",
                (job_ids,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def upsert_device_token(self, token: str, platform: str = "ios") -> None:
        """Registers an APNs device token. Idempotent."""
        with self.get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO device_tokens (token, platform)
                VALUES (%s, %s)
                ON CONFLICT (token)
                DO UPDATE SET updated_at = NOW()
            """, (token, platform))

    def get_dashboard_stats(self, user_id: str) -> dict:
        """
        Catalog aggregates stay global. The funnel counts one client's rows.
        """
        with self.get_conn() as conn:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            # ── Job-level aggregates ──────────────────────────────────────
            cursor.execute("""
                SELECT
                    COUNT(*)                                            AS total_jobs,
                    AVG(opportunity_score)                              AS avg_score,
                    COUNT(CASE WHEN opportunity_score >= 70 THEN 1 END) AS jobs_above_70
                FROM jobs
                WHERE opportunity_score IS NOT NULL
            """)
            agg = dict(cursor.fetchone())

            # ── Application funnel for this client ────────────────────────
            cursor.execute("""
                SELECT
                    COUNT(*)                                          AS applied_count,
                    COUNT(CASE WHEN stage = 'replied'   THEN 1 END)  AS replied_count,
                    COUNT(CASE WHEN stage = 'interview' THEN 1 END)  AS interview_count
                FROM applications
                WHERE user_id = %s::uuid
            """, (user_id,))
            app_stats = dict(cursor.fetchone())

            applied_count = app_stats.get("applied_count") or 1
            reply_rate = (app_stats.get("replied_count") or 0) / applied_count

            # ── Score distribution (buckets of 10) ────────────────────────
            cursor.execute("""
                SELECT
                    CONCAT(FLOOR(opportunity_score/10)*10, '-',
                        FLOOR(opportunity_score/10)*10+9) AS range,
                    COUNT(*) AS count
                FROM jobs
                WHERE opportunity_score IS NOT NULL
                GROUP BY FLOOR(opportunity_score/10)
                ORDER BY FLOOR(opportunity_score/10)
            """)
            score_distribution = [dict(r) for r in cursor.fetchall()]

            # ── Top sources by average score ──────────────────────────────
            cursor.execute("""
                SELECT
                    job_source                          AS source,
                    ROUND(AVG(opportunity_score), 1)    AS avg_score,
                    COUNT(*)                            AS count
                FROM jobs
                WHERE opportunity_score IS NOT NULL
                GROUP BY job_source
                ORDER BY avg_score DESC
                LIMIT 10
            """)
            top_sources = [
                {
                    "source":    r["source"],
                    "avg_score": float(r["avg_score"]) if r["avg_score"] is not None else 0.0,
                    "count":     int(r["count"]),
                }
                for r in cursor.fetchall()
            ]

            # ── Last pipeline run ─────────────────────────────────────────
            cursor.execute("""
                SELECT started_at
                FROM scrape_runs
                ORDER BY started_at DESC
                LIMIT 1
            """)
            last_run_row = cursor.fetchone()
            last_run = last_run_row["started_at"] if last_run_row else None

            return {
                "total_jobs":         agg.get("total_jobs", 0),
                "avg_score":          float(agg.get("avg_score") or 0),
                "jobs_above_70":      agg.get("jobs_above_70", 0),
                "applied_count":      app_stats.get("applied_count", 0),
                "reply_rate":         reply_rate,
                "interview_count":    app_stats.get("interview_count", 0),
                "pipeline_last_run":  last_run,
                "score_distribution": score_distribution,
                "top_sources":        top_sources,
            }

    # ─────────────────────────────────────────────────────────────────────
    # CLEANUP
    # ─────────────────────────────────────────────────────────────────────

    def upsert_source_batch(self, jobs: list) -> dict:
        """Match provider id, then job_hash. Keep the existing job id.

        A provider id and a hash that point at different rows are a conflict:
        neither row is changed. Score, description, and application columns
        are left alone.
        """
        if not jobs:
            return {"inserted": [], "updated": [], "conflicts": []}
        with self.get_conn() as conn:
            with conn.cursor() as cursor:
                return self.upsert_source_batch_on(cursor, jobs)

    def upsert_source_batch_on(self, cursor, jobs: list) -> dict:
        """Upsert on an open cursor so a caller can fence the same transaction."""
        inserted: list[int] = []
        updated: list[int] = []
        conflicts: list[dict] = []
        if not jobs:
            return {"inserted": inserted, "updated": updated, "conflicts": conflicts}
        for job in jobs:
            outcome, job_id = self._upsert_source_row(cursor, job)
            if outcome == "inserted":
                inserted.append(job_id)
            elif outcome == "updated":
                updated.append(job_id)
            else:
                conflicts.append(
                    {
                        "source_job_id": job.get("source_job_id"),
                        "job_hash": job.get("job_hash"),
                    }
                )
        return {"inserted": inserted, "updated": updated, "conflicts": conflicts}

    def _upsert_source_row(self, cursor, job: dict) -> tuple[str, int | None]:
        source = (job.get("job_source") or "")[:50]
        source_job_id = job.get("source_job_id") or None
        job_hash = (job.get("job_hash") or "")[:32]
        source_url = job.get("source_url")

        by_source = None
        if source_job_id:
            cursor.execute(
                """
                SELECT id
                FROM jobs
                WHERE job_source = %s AND source_job_id = %s
                """,
                (source, source_job_id),
            )
            found = cursor.fetchone()
            by_source = found[0] if found else None

        cursor.execute("SELECT id FROM jobs WHERE job_hash = %s", (job_hash,))
        found = cursor.fetchone()
        by_hash = found[0] if found else None

        if by_source is not None and by_hash is not None and by_source != by_hash:
            return "conflict", None

        target = by_source if by_source is not None else by_hash
        if target is not None:
            cursor.execute(
                """
                UPDATE jobs
                SET last_seen_at = NOW(),
                    listing_status = 'active',
                    expired_at = NULL,
                    job_hash = %s,
                    source_job_id = COALESCE(%s, source_job_id),
                    source_url = COALESCE(%s, source_url)
                WHERE id = %s
                RETURNING id
                """,
                (job_hash, source_job_id, source_url, target),
            )
            return "updated", cursor.fetchone()[0]

        cursor.execute(
            """
            INSERT INTO jobs (
                job_source, apply_link, job_hash,
                company, role, location,
                remote, visa_sponsorship, experience_req,
                tech_stack, description_raw,
                source_job_id, source_url, last_seen_at, listing_status
            )
            VALUES (
                %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, NOW(), 'active'
            )
            RETURNING id
            """,
            (
                source,
                job.get("apply_link", ""),
                job_hash,
                (job.get("company") or "")[:200],
                (job.get("role") or "")[:300],
                (job.get("location") or "")[:200],
                (job.get("remote") or "Unknown")[:10],
                (job.get("visa_sponsorship") or "Unknown")[:10],
                (job.get("experience_req") or "")[:100],
                job.get("tech_stack") or "",
                job.get("description_raw") or "",
                source_job_id,
                source_url,
            ),
        )
        return "inserted", cursor.fetchone()[0]

    def expire_absent(self, source: str, seen_keys, refresh_ok: bool) -> int:
        """Mark this source's unseen active rows expired.

        A failed refresh updates nothing, including rows from other sources.
        Rows are never deleted.
        """
        if not refresh_ok:
            return 0
        with self.get_conn() as conn:
            with conn.cursor() as cursor:
                return self.expire_absent_on(cursor, source, seen_keys, True)

    def expire_absent_on(self, cursor, source: str, seen_keys, refresh_ok: bool) -> int:
        """Expire on an open cursor. A failed refresh updates nothing."""
        if not refresh_ok:
            return 0
        keys = list(seen_keys)
        cursor.execute(
            """
            UPDATE jobs
            SET listing_status = 'expired',
                expired_at = NOW()
            WHERE job_source = %s
              AND listing_status = 'active'
              AND NOT (job_hash = ANY(%s))
              AND (
                  source_job_id IS NULL
                  OR NOT (source_job_id = ANY(%s))
              )
            """,
            (source, keys, keys),
        )
        return cursor.rowcount

    def close(self):
        """Closes all connections in the pool. A later query opens a new pool."""
        if self._pool is None:
            return
        self._pool.closeall()
        self._pool = None
        self._checkout = None
        print("[DB] Connection pool closed.")


# ─────────────────────────────────────────────────────────────────────────────
# SINGLETON INSTANCES
#
# db_client  — used by api/main.py (iOS API layer)
# db         — legacy alias — keeps all existing scraper imports working
# ─────────────────────────────────────────────────────────────────────────────
db_client = DBClient(connect=False)
db = db_client
