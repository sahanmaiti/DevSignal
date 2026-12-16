"""Source identity, last-seen, and expiry columns. Rows are not deleted.

Revision ID: d2b3_source_identity
Revises: d2b2_ownership
Create Date: 2026-12-12
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op

from storage.sql_script import apply_sql_file

revision: str = "d2b3_source_identity"
down_revision: Union[str, None] = "d2b2_ownership"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE_SQL = Path(__file__).resolve().parents[2] / "storage" / "sql" / "d2b3_source_identity.sql"


def upgrade() -> None:
    apply_sql_file(op.get_bind(), SOURCE_SQL)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_jobs_source_url")
    op.execute("DROP INDEX IF EXISTS idx_jobs_source_job_id")
    op.execute(
        "ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_listing_status_check"
    )
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS expired_at")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS listing_status")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS last_seen_at")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS source_url")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS source_job_id")
