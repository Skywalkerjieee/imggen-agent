"""Allow users to store multiple encrypted LLM provider profiles."""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa

from alembic import op

revision: str = "7ac2d3e91f40"
down_revision: str | None = "58d4b7e1a903"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.rename_table("user_llm_settings", "user_llm_settings_legacy")
    op.create_table(
        "user_llm_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_url", sa.String(length=2048), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_user_llm_settings_profiles"),
    )
    connection = op.get_bind()
    legacy = sa.table(
        "user_llm_settings_legacy",
        sa.column("user_id", sa.Uuid()),
        sa.column("enabled", sa.Boolean()),
        sa.column("base_url", sa.String()),
        sa.column("model", sa.String()),
        sa.column("encrypted_api_key", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    profiles = sa.table(
        "user_llm_settings",
        sa.column("id", sa.Uuid()),
        sa.column("user_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("enabled", sa.Boolean()),
        sa.column("base_url", sa.String()),
        sa.column("model", sa.String()),
        sa.column("encrypted_api_key", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    rows = connection.execute(sa.select(legacy)).mappings().all()
    if rows:
        op.bulk_insert(
            profiles,
            [
                {
                    "id": uuid4(),
                    "user_id": row["user_id"],
                    "name": row["model"],
                    "enabled": row["enabled"],
                    "base_url": row["base_url"],
                    "model": row["model"],
                    "encrypted_api_key": row["encrypted_api_key"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ],
        )
    op.drop_table("user_llm_settings_legacy")
    op.create_index("ix_user_llm_settings_user_id", "user_llm_settings", ["user_id"])
    op.create_index(
        "uq_user_llm_settings_enabled_user",
        "user_llm_settings",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("enabled = true"),
        sqlite_where=sa.text("enabled = 1"),
    )


def downgrade() -> None:
    connection = op.get_bind()
    op.drop_index("uq_user_llm_settings_enabled_user", table_name="user_llm_settings")
    op.drop_index("ix_user_llm_settings_user_id", table_name="user_llm_settings")
    op.rename_table("user_llm_settings", "user_llm_settings_multiple")
    op.create_table(
        "user_llm_settings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_url", sa.String(length=2048), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    profiles = sa.table(
        "user_llm_settings_multiple",
        sa.column("user_id", sa.Uuid()),
        sa.column("enabled", sa.Boolean()),
        sa.column("base_url", sa.String()),
        sa.column("model", sa.String()),
        sa.column("encrypted_api_key", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    legacy = sa.table(
        "user_llm_settings",
        sa.column("user_id", sa.Uuid()),
        sa.column("enabled", sa.Boolean()),
        sa.column("base_url", sa.String()),
        sa.column("model", sa.String()),
        sa.column("encrypted_api_key", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    rows = connection.execute(
        sa.select(profiles).order_by(
            profiles.c.user_id,
            profiles.c.enabled.desc(),
            profiles.c.created_at,
        )
    ).mappings().all()
    selected_users = set()
    for row in rows:
        if row["user_id"] in selected_users:
            continue
        selected_users.add(row["user_id"])
        connection.execute(
            legacy.insert().values(
                user_id=row["user_id"],
                enabled=row["enabled"],
                base_url=row["base_url"],
                model=row["model"],
                encrypted_api_key=row["encrypted_api_key"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
        )
    op.drop_table("user_llm_settings_multiple")
