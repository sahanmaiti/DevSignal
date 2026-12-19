"""Versioned score, explanation, and reviewable draft columns.

The outbox payload records delivery. This revision does not add outbox columns.

Revision ID: d2b5_score_draft
Revises: d2b4_pipeline_runs
Create Date: 2026-12-19
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op

from storage.sql_script import apply_sql_file

revision: str = "d2b5_score_draft"
down_revision: Union[str, None] = "d2b4_pipeline_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE_SQL = Path(__file__).resolve().parents[2] / "storage" / "sql" / "d2b5_score_draft.sql"


def upgrade() -> None:
    apply_sql_file(op.get_bind(), SOURCE_SQL)


def downgrade() -> None:
    op.execute("ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_draft_status_check")
    op.execute("ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_score_method_check")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS draft_status")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS draft_text")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS score_explanation")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS score_input_hash")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS score_rules_version")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS score_model")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS score_method")
