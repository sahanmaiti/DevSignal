"""Drop the Telegram delivery table.

Upgrade deletes recorded delivery history. Downgrade restores an empty table.

Revision ID: d2b6_drop_outbox
Revises: d2b5_score_draft
Create Date: 2026-12-25
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op

from storage.sql_script import apply_sql_file

revision: str = "d2b6_drop_outbox"
down_revision: Union[str, None] = "d2b5_score_draft"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE_SQL = Path(__file__).resolve().parents[2] / "storage" / "sql" / "d2b6_drop_outbox.sql"


def upgrade() -> None:
    apply_sql_file(op.get_bind(), SOURCE_SQL)


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE notification_outbox (
            id                UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
            pipeline          TEXT            NOT NULL,
            slot              TIMESTAMPTZ     NOT NULL,
            channel           TEXT            NOT NULL,
            destination       TEXT            NOT NULL,
            kind              TEXT            NOT NULL,
            state             TEXT            NOT NULL,
            payload           JSONB           NOT NULL DEFAULT '{}'::jsonb,
            attempt           INTEGER         NOT NULL DEFAULT 0,
            created_at        TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
            CONSTRAINT notification_outbox_key UNIQUE (
                pipeline, slot, channel, destination, kind
            ),
            CONSTRAINT notification_outbox_state_check CHECK (
                state IN (
                    'suppressed',
                    'held',
                    'sending',
                    'sent',
                    'ambiguous',
                    'failed'
                )
            )
        )
        """
    )
