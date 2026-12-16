"""Bring a synthetic pre-rename catalog up to the frozen Day 1 schema without rewriting ids."""

from __future__ import annotations

from pathlib import Path

from psycopg2 import sql

from storage.sql_script import apply_sql

ROOT = Path(__file__).resolve().parents[1]
DAY1_PATH = ROOT / "tests" / "fixtures" / "schema_day1.sql"

_INDEX_RENAMES = {
    "idx_opp_score": "idx_jobs_score",
    "idx_opp_applied": "idx_jobs_applied",
    "idx_opp_date": "idx_jobs_date",
    "idx_opp_source": "idx_jobs_source",
    "idx_opp_hash": "idx_jobs_hash",
    "idx_opp_unscored": "idx_jobs_unscored",
}


def _execute(connection, statement, params=None) -> list[tuple]:
    with connection.cursor() as cursor:
        if params is None:
            cursor.execute(statement)
        else:
            cursor.execute(statement, params)
        if cursor.description:
            return cursor.fetchall()
        return []


def _slice(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def apply_legacy_bridge(connection) -> None:
    day1 = DAY1_PATH.read_text()
    _execute(connection, "ALTER TABLE opportunities RENAME TO jobs")
    _execute(connection, "ALTER SEQUENCE opportunities_id_seq RENAME TO jobs_id_seq")

    constraints = _execute(
        connection,
        """
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'jobs'::regclass
          AND starts_with(conname, 'opportunities_')
        """,
    )
    for (name,) in constraints:
        renamed = "jobs_" + name[len("opportunities_") :]
        _execute(
            connection,
            sql.SQL("ALTER TABLE jobs RENAME CONSTRAINT {} TO {}").format(
                sql.Identifier(name),
                sql.Identifier(renamed),
            ),
        )

    indexes = _execute(
        connection,
        """
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename = 'jobs'
          AND starts_with(indexname, 'opportunities_')
        """,
    )
    for (name,) in indexes:
        renamed = "jobs_" + name[len("opportunities_") :]
        _execute(
            connection,
            sql.SQL("ALTER INDEX {} RENAME TO {}").format(
                sql.Identifier(name),
                sql.Identifier(renamed),
            ),
        )

    for old, new in _INDEX_RENAMES.items():
        _execute(
            connection,
            sql.SQL("ALTER INDEX IF EXISTS {} RENAME TO {}").format(
                sql.Identifier(old),
                sql.Identifier(new),
            ),
        )

    _execute(
        connection,
        "DROP TRIGGER IF EXISTS trg_sync_application_to_opportunity ON applications",
    )
    _execute(connection, "DROP FUNCTION IF EXISTS sync_application_to_opportunity()")
    _execute(
        connection,
        """
        ALTER TABLE applications
            ADD COLUMN user_id UUID REFERENCES users(id) ON DELETE CASCADE
        """,
    )
    _execute(
        connection,
        "ALTER TABLE applications DROP CONSTRAINT IF EXISTS applications_job_id_key",
    )

    partial_indexes = _slice(
        day1,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_job_id_personal",
        "-- ═══════════════════════════════════════════════════════════════════════\n-- TABLE: api_keys",
    )
    user_stage_index = _slice(
        day1,
        "CREATE INDEX IF NOT EXISTS idx_applications_user_stage",
        "CREATE INDEX IF NOT EXISTS idx_device_tokens_token",
    )
    sync_sql = _slice(
        day1,
        "CREATE OR REPLACE FUNCTION sync_application_to_jobs()",
        "-- ═══════════════════════════════════════════════════════════════════════\n-- VERIFICATION",
    )
    apply_sql(connection, partial_indexes)
    apply_sql(connection, user_stage_index)
    apply_sql(connection, sync_sql)
