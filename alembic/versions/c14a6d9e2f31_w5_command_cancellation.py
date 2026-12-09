"""Add durable worker command claims and cancellation state."""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c14a6d9e2f31"
down_revision: str | None = "8f1a2e7c4b90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("approval_decision", sa.Boolean(), nullable=True))
    op.add_column("tasks", sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("tasks", sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outbox_events", sa.Column("worker_status", sa.String(length=24), server_default="pending", nullable=False))
    op.add_column("outbox_events", sa.Column("worker_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outbox_events", sa.Column("worker_finished_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_outbox_events_worker_status", "outbox_events",
        "worker_status IN ('pending', 'running', 'done', 'failed')",
    )
    op.alter_column("tasks", "cancel_requested", server_default=None)
    op.alter_column("outbox_events", "worker_status", server_default=None)


def downgrade() -> None:
    op.drop_constraint("ck_outbox_events_worker_status", "outbox_events", type_="check")
    op.drop_column("outbox_events", "worker_finished_at")
    op.drop_column("outbox_events", "worker_started_at")
    op.drop_column("outbox_events", "worker_status")
    op.drop_column("tasks", "cancel_requested_at")
    op.drop_column("tasks", "cancel_requested")
    op.drop_column("tasks", "approval_decision")
