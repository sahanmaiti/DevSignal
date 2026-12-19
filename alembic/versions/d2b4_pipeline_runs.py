"""Run lease, per-source status, and a notification outbox key.

Rows coordinate one pilot run. The outbox records a suppressed digest key.
This revision does not send.

Revision ID: d2b4_pipeline_runs
Revises: d2b3_source_identity
Create Date: 2026-12-19
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op

from storage.sql_script import apply_sql_file

revision: str = "d2b4_pipeline_runs"
down_revision: Union[str, None] = "d2b3_source_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE_SQL = Path(__file__).resolve().parents[2] / "storage" / "sql" / "d2b4_pipeline_runs.sql"


def upgrade() -> None:
    apply_sql_file(op.get_bind(), SOURCE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pipeline_source_status")
    op.execute("DROP TABLE IF EXISTS notification_outbox")
    op.execute("DROP TABLE IF EXISTS pipeline_runs")
