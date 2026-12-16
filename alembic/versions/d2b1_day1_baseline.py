"""Day 1 schema baseline.

Empty public schemas receive tests/fixtures/schema_day1.sql.
A catalog that already matches that snapshot is a no-op so a fingerprint-checked
stamp is valid. Any other shape aborts without leaving a version stamp.

Revision ID: d2b1_day1_baseline
Revises:
Create Date: 2026-12-12
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from storage.schema_fingerprint import UnsafeSchemaError, fingerprint, load_fingerprints
from storage.sql_script import apply_sql_file

revision: str = "d2b1_day1_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROOT = Path(__file__).resolve().parents[2]
DAY1_SQL = ROOT / "tests" / "fixtures" / "schema_day1.sql"
APPLICATION_TABLES = (
    "jobs",
    "applications",
    "users",
    "device_tokens",
    "api_keys",
    "companies_watchlist",
    "scrape_runs",
)


def upgrade() -> None:
    connection = op.get_bind()
    known = load_fingerprints()
    current = fingerprint(connection)
    if current == known["day1"]:
        return
    if current != known["empty"]:
        raise UnsafeSchemaError(
            "Refusing to bootstrap an unrecognized schema. "
            f"digest={current}"
        )
    apply_sql_file(connection, DAY1_SQL)


def downgrade() -> None:
    connection = op.get_bind()
    for table in APPLICATION_TABLES:
        exists = connection.execute(
            text("SELECT to_regclass(:name)"),
            {"name": f"public.{table}"},
        ).scalar()
        if exists is None:
            continue
        count = connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
        if count:
            raise UnsafeSchemaError(
                f"Refusing to downgrade d2b1_day1_baseline while {table} has rows. "
                "Restore a reviewed dump instead."
            )
    for statement in (
        "DROP TABLE IF EXISTS api_keys CASCADE",
        "DROP TABLE IF EXISTS device_tokens CASCADE",
        "DROP TABLE IF EXISTS applications CASCADE",
        "DROP TABLE IF EXISTS scrape_runs CASCADE",
        "DROP TABLE IF EXISTS companies_watchlist CASCADE",
        "DROP TABLE IF EXISTS jobs CASCADE",
        "DROP TABLE IF EXISTS users CASCADE",
        "DROP FUNCTION IF EXISTS sync_application_to_jobs()",
        "DROP FUNCTION IF EXISTS set_updated_at()",
        "DROP FUNCTION IF EXISTS update_updated_at_column()",
    ):
        op.execute(statement)
