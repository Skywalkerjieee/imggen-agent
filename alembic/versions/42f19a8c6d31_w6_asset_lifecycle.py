"""Add product asset filename and soft deletion lifecycle."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "42f19a8c6d31"
down_revision: str | None = "c14a6d9e2f31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assets", sa.Column("filename", sa.String(length=255), nullable=True))
    op.add_column("assets", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_assets_deleted_expires", "assets", ["deleted_at", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_assets_deleted_expires", table_name="assets")
    op.drop_column("assets", "deleted_at")
    op.drop_column("assets", "filename")
