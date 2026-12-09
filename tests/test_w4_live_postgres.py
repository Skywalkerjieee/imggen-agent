"""Opt-in PostgreSQL integration checks for W4 acceptance."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from app.db.models import Asset, ConversationSession, OutboxEvent, Task, User, Workspace
from app.db.repositories import (
    AssetRepository,
    MemoryRepository,
    MessageRepository,
    OutboxRepository,
    SessionRepository,
    TaskRepository,
    WorkspaceRepository,
    transaction,
)
from app.db.session import create_database_engine, create_session_factory

pytestmark = pytest.mark.skipif(
    os.getenv("W4_POSTGRES_INTEGRATION") != "1" or not os.getenv("P0_DATABASE_URL"),
    reason="Set W4_POSTGRES_INTEGRATION=1 and P0_DATABASE_URL to run live PostgreSQL checks",
)


def test_postgres_repositories_enforce_owners_and_rollback() -> None:
    engine = create_database_engine(os.environ["P0_DATABASE_URL"])
    factory = create_session_factory(engine)
    alice_id, bob_id = uuid4(), uuid4()
    session_id, outbox_id = uuid4(), None
    rollback_user_id = uuid4()

    try:
        with transaction(factory) as db:
            db.add_all([User(id=alice_id), User(id=bob_id)])
            db.flush()
            workspace = WorkspaceRepository(db).ensure_default(alice_id)
            session = SessionRepository(db).create(
                alice_id,
                session_id=session_id,
                title="W4 integration probe",
                workspace_id=workspace.id,
            )
            MessageRepository(db).add(
                alice_id, session.id, role="user", content="probe"
            )
            task = TaskRepository(db).create(
                alice_id, session_id=session.id, request_data={"probe": True}
            )
            TaskRepository(db).add_event(
                alice_id, task.id, event_type="accepted", to_status="accepted"
            )
            asset = AssetRepository(db).create(
                alice_id,
                object_key=f"assets/{uuid4()}/content",
                kind="input",
                content_type="image/png",
                size_bytes=4,
                sha256="0" * 64,
                task_id=task.id,
            )
            memory = MemoryRepository(db).create(
                alice_id, memory_type="preference", canonical_text="probe"
            )
            outbox = OutboxRepository(db).enqueue(
                event_type="w4.probe",
                aggregate_type="task",
                aggregate_id=task.id,
                payload={"probe": True},
                deduplication_key=f"w4-probe-{uuid4()}",
            )
            outbox_id = outbox.id

        with factory() as db:
            assert SessionRepository(db).get_owned(bob_id, session_id) is None
            assert MessageRepository(db).list_owned(bob_id, session_id) == []
            assert TaskRepository(db).get_owned(bob_id, task.id) is None
            assert TaskRepository(db).list_events(bob_id, task.id) == []
            assert AssetRepository(db).get_owned(bob_id, asset.id) is None
            assert MemoryRepository(db).get_owned(bob_id, memory.id) is None
            assert OutboxRepository(db).get(outbox.id) is not None

        with pytest.raises(IntegrityError), transaction(factory) as db:
            MessageRepository(db).add(
                bob_id, session_id, role="user", content="owner mismatch"
            )

        with pytest.raises(RuntimeError, match="rollback probe"), transaction(
            factory
        ) as db:
            db.add(User(id=rollback_user_id))
            raise RuntimeError("rollback probe")

        with factory() as db:
            assert db.get(User, rollback_user_id) is None
    finally:
        with factory() as db:
            if outbox_id is not None:
                db.execute(delete(OutboxEvent).where(OutboxEvent.id == outbox_id))
            user_ids = [alice_id, bob_id]
            db.execute(delete(Asset).where(Asset.user_id.in_(user_ids)))
            db.execute(delete(Task).where(Task.user_id.in_(user_ids)))
            db.execute(delete(ConversationSession).where(ConversationSession.user_id.in_(user_ids)))
            db.execute(delete(Workspace).where(Workspace.user_id.in_(user_ids)))
            db.execute(delete(User).where(User.id.in_(user_ids)))
            db.commit()
        engine.dispose()

