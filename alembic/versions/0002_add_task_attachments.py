"""add task attachments

Revision ID: 0002
Revises: 0001
Create Date: 2026-04-18 00:00:00.000000
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE task_attachments (
            id          UUID PRIMARY KEY,
            task_id     UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            uploader_id UUID NOT NULL REFERENCES users(id),
            s3_key      VARCHAR(1024) NOT NULL,
            filename    VARCHAR(255) NOT NULL,
            content_type VARCHAR(128) NOT NULL,
            size_bytes  INTEGER,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX ix_task_attachments_task_id ON task_attachments (task_id)")


def downgrade() -> None:
    op.execute("DROP TABLE task_attachments")
