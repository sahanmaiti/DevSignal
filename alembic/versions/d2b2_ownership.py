"""Stop owned applications from writing shared job status, and report NULL owners.

Personal rows (user_id IS NULL) still mirror into jobs. No owner is inferred.

Revision ID: d2b2_ownership
Revises: d2b1_day1_baseline
Create Date: 2026-12-12
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op

from storage.sql_script import apply_sql, apply_sql_file

revision: str = "d2b2_ownership"
down_revision: Union[str, None] = "d2b1_day1_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROOT = Path(__file__).resolve().parents[2]
OWNERSHIP_SQL = ROOT / "storage" / "sql" / "d2b2_ownership.sql"
DAY1_SQL = ROOT / "tests" / "fixtures" / "schema_day1.sql"


def upgrade() -> None:
    apply_sql_file(op.get_bind(), OWNERSHIP_SQL)


def downgrade() -> None:
    day1 = DAY1_SQL.read_text()
    start = day1.index("CREATE OR REPLACE FUNCTION sync_application_to_jobs()")
    end = day1.index(
        "-- ═══════════════════════════════════════════════════════════════════════\n-- VERIFICATION",
        start,
    )
    op.execute("DROP VIEW IF EXISTS application_ownership_quarantine")
    apply_sql(op.get_bind(), day1[start:end])
