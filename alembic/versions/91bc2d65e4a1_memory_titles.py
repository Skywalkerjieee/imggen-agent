"""Add display titles to long-term memory records."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "91bc2d65e4a1"
down_revision: str | None = "7ac2d3e91f40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "memories",
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
    )
    op.execute("UPDATE memories SET title = LEFT(canonical_text, 200) WHERE title = ''")
    op.alter_column("memories", "title", server_default=None)


def downgrade() -> None:
    op.drop_column("memories", "title")
