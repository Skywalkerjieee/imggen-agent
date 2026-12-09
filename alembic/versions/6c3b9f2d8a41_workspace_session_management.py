"""Add owner-scoped workspaces and session management fields."""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa

from alembic import op

revision: str = "6c3b9f2d8a41"
down_revision: str | None = "42f19a8c6d31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "user_id", name="uq_workspaces_id_user_id"),
        sa.UniqueConstraint("user_id", "name", name="uq_workspaces_user_name"),
    )
    op.create_index("ix_workspaces_user_default", "workspaces", ["user_id", "is_default"])
    op.add_column("sessions", sa.Column("workspace_id", sa.Uuid(), nullable=True))
    op.add_column(
        "sessions",
        sa.Column("title_is_manual", sa.Boolean(), server_default=sa.false(), nullable=False),
    )

    bind = op.get_bind()
    for (user_id,) in bind.execute(sa.text("SELECT id FROM users")):
        workspace_id = uuid4()
        bind.execute(
            sa.text(
                "INSERT INTO workspaces (id, user_id, name, is_default) "
                "VALUES (:id, :user_id, :name, TRUE)"
            ),
            {"id": workspace_id, "user_id": user_id, "name": "默认工作区"},
        )
        bind.execute(
            sa.text("UPDATE sessions SET workspace_id = :workspace_id WHERE user_id = :user_id"),
            {"workspace_id": workspace_id, "user_id": user_id},
        )

    op.alter_column("sessions", "workspace_id", nullable=False)
    op.alter_column("sessions", "title_is_manual", server_default=None)
    op.create_foreign_key(
        "fk_sessions_workspace_owner",
        "sessions",
        "workspaces",
        ["workspace_id", "user_id"],
        ["id", "user_id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_sessions_workspace_updated", "sessions", ["workspace_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_sessions_workspace_updated", table_name="sessions")
    op.drop_constraint("fk_sessions_workspace_owner", "sessions", type_="foreignkey")
    op.drop_column("sessions", "title_is_manual")
    op.drop_column("sessions", "workspace_id")
    op.drop_index("ix_workspaces_user_default", table_name="workspaces")
    op.drop_table("workspaces")
