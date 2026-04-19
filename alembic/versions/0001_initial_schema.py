"""initial schema

Revision ID: 0001
Revises:
Create Date: 2024-01-01 00:00:00.000000

Educational note: We write this migration in raw SQL via op.execute().
This sidesteps SQLAlchemy's automatic enum-creation behaviour (which can
fire twice and conflict) and is how real-world migration files look when you
want full control over DDL.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email       VARCHAR(255) NOT NULL,
            username    VARCHAR(50)  NOT NULL,
            full_name   VARCHAR(255),
            hashed_password VARCHAR(255) NOT NULL,
            is_active   BOOLEAN NOT NULL DEFAULT TRUE,
            is_superuser BOOLEAN NOT NULL DEFAULT FALSE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE UNIQUE INDEX ix_users_email    ON users(email)")
    op.execute("CREATE UNIQUE INDEX ix_users_username ON users(username)")

    op.execute("""
        CREATE TABLE projects (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name        VARCHAR(200) NOT NULL,
            description VARCHAR(2000),
            owner_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    op.execute("CREATE TYPE project_role AS ENUM ('owner', 'admin', 'member')")
    op.execute("""
        CREATE TABLE project_members (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id     UUID NOT NULL REFERENCES users(id)    ON DELETE CASCADE,
            role        project_role NOT NULL DEFAULT 'member',
            joined_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(project_id, user_id)
        )
    """)

    op.execute("""
        CREATE TABLE tags (
            id      SERIAL PRIMARY KEY,
            name    VARCHAR(50) NOT NULL,
            color   VARCHAR(7)  NOT NULL DEFAULT '#6366f1'
        )
    """)
    op.execute("CREATE UNIQUE INDEX ix_tags_name ON tags(name)")

    op.execute("CREATE TYPE task_status   AS ENUM ('todo','in_progress','in_review','done','cancelled')")
    op.execute("CREATE TYPE task_priority AS ENUM ('low','medium','high','urgent')")
    op.execute("""
        CREATE TABLE tasks (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title       VARCHAR(500) NOT NULL,
            description TEXT,
            status      task_status   NOT NULL DEFAULT 'todo',
            priority    task_priority NOT NULL DEFAULT 'medium',
            due_date    DATE,
            project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            creator_id  UUID NOT NULL REFERENCES users(id),
            assignee_id UUID          REFERENCES users(id),
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    op.execute("""
        CREATE TABLE task_tags (
            task_id UUID    NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            tag_id  INTEGER NOT NULL REFERENCES tags(id)  ON DELETE CASCADE,
            PRIMARY KEY (task_id, tag_id)
        )
    """)

    op.execute("""
        CREATE TABLE comments (
            id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            content   TEXT NOT NULL,
            task_id   UUID NOT NULL REFERENCES tasks(id)  ON DELETE CASCADE,
            author_id UUID NOT NULL REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS comments")
    op.execute("DROP TABLE IF EXISTS task_tags")
    op.execute("DROP TABLE IF EXISTS tasks")
    op.execute("DROP TYPE IF EXISTS task_priority")
    op.execute("DROP TYPE IF EXISTS task_status")
    op.execute("DROP TABLE IF EXISTS tags")
    op.execute("DROP TABLE IF EXISTS project_members")
    op.execute("DROP TYPE IF EXISTS project_role")
    op.execute("DROP TABLE IF EXISTS projects")
    op.execute("DROP TABLE IF EXISTS users")
