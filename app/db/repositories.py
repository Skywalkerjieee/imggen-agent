"""Owner-scoped PostgreSQL repositories used by the product API layers.

Repositories deliberately do not commit.  A request or worker owns the transaction and
can combine several repository writes with an outbox event atomically.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Asset,
    ConversationSession,
    MemoryRecord,
    Message,
    OutboxEvent,
    Task,
    TaskEvent,
    Workspace,
)


class DatabaseUnitOfWork:
    """Own one session and commit or roll back exactly once."""

    def __init__(self, factory: sessionmaker[Session]):
        self.factory = factory
        self.session: Session | None = None

    def __enter__(self) -> Session:
        self.session = self.factory()
        return self.session

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        assert self.session is not None
        try:
            if exc_type is None:
                self.session.commit()
            else:
                self.session.rollback()
        finally:
            self.session.close()
            self.session = None


@contextmanager
def transaction(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Convenience context manager for one request/worker transaction."""

    with DatabaseUnitOfWork(factory) as session:
        yield session


class SessionRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        user_id: UUID,
        *,
        title: str | None = None,
        workspace_id: UUID,
        status: str = "active",
        session_id: UUID | None = None,
    ) -> ConversationSession:
        item = ConversationSession(
            id=session_id or uuid4(),
            user_id=user_id,
            workspace_id=workspace_id,
            title=title,
            status=status,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def get_owned(self, user_id: UUID, session_id: UUID) -> ConversationSession | None:
        return self.session.execute(
            select(ConversationSession).where(
                ConversationSession.id == session_id,
                ConversationSession.user_id == user_id,
            )
        ).scalar_one_or_none()

    def list_owned(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        cursor: tuple[datetime, UUID] | None = None,
        status: str | None = None,
        workspace_id: UUID | None = None,
    ) -> list[ConversationSession]:
        query = select(ConversationSession).where(ConversationSession.user_id == user_id)
        if status is not None:
            query = query.where(ConversationSession.status == status)
        if workspace_id is not None:
            query = query.where(ConversationSession.workspace_id == workspace_id)
        if cursor is not None:
            updated_at, session_id = cursor
            query = query.where(
                or_(
                    ConversationSession.updated_at < updated_at,
                    and_(
                        ConversationSession.updated_at == updated_at,
                        ConversationSession.id < session_id,
                    ),
                )
            )
        if offset:
            query = query.offset(offset)
        return list(
            self.session.scalars(
                query.order_by(
                    ConversationSession.updated_at.desc(), ConversationSession.id.desc()
                ).limit(limit)
            )
        )

    def archive(self, user_id: UUID, session_id: UUID) -> bool:
        item = self.get_owned(user_id, session_id)
        if item is None:
            return False
        item.status = "archived"
        self.session.flush()
        return True

    def update_title(self, user_id: UUID, session_id: UUID, title: str) -> bool:
        item = self.get_owned(user_id, session_id)
        if item is None:
            return False
        item.title = title
        item.title_is_manual = True
        item.updated_at = datetime.now(UTC)
        self.session.flush()
        return True

    def set_archived(self, user_id: UUID, session_id: UUID, archived: bool) -> bool:
        item = self.get_owned(user_id, session_id)
        if item is None:
            return False
        item.status = "archived" if archived else "active"
        item.updated_at = datetime.now(UTC)
        self.session.flush()
        return True


class WorkspaceRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self, user_id: UUID, name: str, *, is_default: bool = False
    ) -> Workspace:
        item = Workspace(user_id=user_id, name=name, is_default=is_default)
        self.session.add(item)
        self.session.flush()
        return item

    def get_owned(self, user_id: UUID, workspace_id: UUID) -> Workspace | None:
        return self.session.execute(
            select(Workspace).where(
                Workspace.id == workspace_id,
                Workspace.user_id == user_id,
            )
        ).scalar_one_or_none()

    def list_owned(self, user_id: UUID) -> list[Workspace]:
        return list(
            self.session.scalars(
                select(Workspace)
                .where(Workspace.user_id == user_id)
                .order_by(Workspace.is_default.desc(), Workspace.created_at, Workspace.id)
            )
        )

    def get_default_owned(self, user_id: UUID) -> Workspace | None:
        return self.session.execute(
            select(Workspace).where(
                Workspace.user_id == user_id,
                Workspace.is_default.is_(True),
            )
        ).scalar_one_or_none()

    def ensure_default(self, user_id: UUID) -> Workspace:
        item = self.get_default_owned(user_id)
        return item or self.create(user_id, "默认工作区", is_default=True)

    def rename(self, user_id: UUID, workspace_id: UUID, name: str) -> bool:
        item = self.get_owned(user_id, workspace_id)
        if item is None:
            return False
        item.name = name
        item.updated_at = datetime.now(UTC)
        self.session.flush()
        return True

    def move_sessions(
        self,
        user_id: UUID,
        source_id: UUID,
        target_id: UUID,
        session_ids: list[UUID] | None = None,
    ) -> int:
        query = select(ConversationSession).where(
            ConversationSession.user_id == user_id,
            ConversationSession.workspace_id == source_id,
        )
        if session_ids is not None:
            query = query.where(ConversationSession.id.in_(session_ids))
        sessions = list(self.session.scalars(query))
        for item in sessions:
            item.workspace_id = target_id
            item.updated_at = datetime.now(UTC)
        self.session.flush()
        return len(sessions)


class MessageRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(
        self,
        user_id: UUID,
        session_id: UUID,
        *,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> Message:
        item = Message(
            user_id=user_id,
            session_id=session_id,
            role=role,
            content=content,
            message_metadata=metadata or {},
        )
        self.session.add(item)
        self.session.flush()
        return item

    def list_owned(
        self,
        user_id: UUID,
        session_id: UUID,
        *,
        limit: int = 100,
        before: datetime | None = None,
    ) -> list[Message]:
        query = select(Message).where(
            Message.user_id == user_id,
            Message.session_id == session_id,
        )
        if before is not None:
            query = query.where(Message.created_at < before)
        return list(
            self.session.scalars(query.order_by(Message.created_at, Message.id).limit(limit))
        )

    def list_recent_user_history(
        self,
        user_id: UUID,
        *,
        exclude_session_id: UUID,
        limit: int = 40,
    ) -> list[Message]:
        """Return recent owned conversation turns outside the current session."""
        query = (
            select(Message)
            .where(
                Message.user_id == user_id,
                Message.session_id != exclude_session_id,
                Message.role.in_(("user", "assistant")),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        return list(reversed(list(self.session.scalars(query))))


class TaskRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        user_id: UUID,
        *,
        session_id: UUID | None,
        request_data: dict[str, Any],
        idempotency_key: str | None = None,
        intent: str | None = None,
        workflow: str | None = None,
        status: str = "accepted",
    ) -> Task:
        item = Task(
            user_id=user_id,
            session_id=session_id,
            request_data=request_data,
            idempotency_key=idempotency_key,
            intent=intent,
            workflow=workflow,
            status=status,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def get_owned(self, user_id: UUID, task_id: UUID) -> Task | None:
        return self.session.execute(
            select(Task).where(Task.id == task_id, Task.user_id == user_id)
        ).scalar_one_or_none()

    def get_owned_for_update(self, user_id: UUID, task_id: UUID) -> Task | None:
        return self.session.execute(
            select(Task).where(Task.id == task_id, Task.user_id == user_id).with_for_update()
        ).scalar_one_or_none()

    def get_by_idempotency(self, user_id: UUID, idempotency_key: str) -> Task | None:
        return self.session.execute(
            select(Task).where(
                Task.user_id == user_id,
                Task.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()

    def update_status(
        self,
        user_id: UUID,
        task_id: UUID,
        status: str,
        *,
        result_data: dict[str, Any] | None = None,
    ) -> Task | None:
        item = self.get_owned(user_id, task_id)
        if item is None:
            return None
        item.status = status
        if result_data is not None:
            item.result_data = result_data
        self.session.flush()
        return item

    def add_event(
        self,
        user_id: UUID,
        task_id: UUID,
        *,
        event_type: str,
        from_status: str | None = None,
        to_status: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> TaskEvent:
        event = TaskEvent(
            user_id=user_id,
            task_id=task_id,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            event_data=data or {},
        )
        self.session.add(event)
        self.session.flush()
        return event

    def list_events(
        self,
        user_id: UUID,
        task_id: UUID,
        *,
        limit: int = 100,
        after_id: UUID | None = None,
    ) -> list[TaskEvent]:
        query = select(TaskEvent).where(
            TaskEvent.user_id == user_id,
            TaskEvent.task_id == task_id,
        )
        if after_id is not None:
            anchor = self.session.execute(
                select(TaskEvent.created_at, TaskEvent.id).where(
                    TaskEvent.user_id == user_id,
                    TaskEvent.task_id == task_id,
                    TaskEvent.id == after_id,
                )
            ).one_or_none()
            if anchor is None:
                return []
            query = query.where(
                or_(
                    TaskEvent.created_at > anchor.created_at,
                    and_(TaskEvent.created_at == anchor.created_at, TaskEvent.id > anchor.id),
                )
            )
        query = query.order_by(TaskEvent.created_at, TaskEvent.id).limit(limit)
        return list(self.session.scalars(query))


class AssetRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        user_id: UUID,
        *,
        object_key: str,
        kind: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        filename: str | None = None,
        task_id: UUID | None = None,
        expires_at: datetime | None = None,
    ) -> Asset:
        item = Asset(
            user_id=user_id,
            task_id=task_id,
            object_key=object_key,
            kind=kind,
            filename=filename,
            content_type=content_type,
            size_bytes=size_bytes,
            sha256=sha256,
            expires_at=expires_at,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def get_owned(
        self, user_id: UUID, asset_id: UUID, *, include_deleted: bool = False
    ) -> Asset | None:
        query = select(Asset).where(Asset.id == asset_id, Asset.user_id == user_id)
        if not include_deleted:
            query = query.where(Asset.deleted_at.is_(None))
        return self.session.execute(query).scalar_one_or_none()

    def list_owned(
        self,
        user_id: UUID,
        *,
        kind: str | None = None,
        limit: int = 20,
        cursor: tuple[datetime, UUID] | None = None,
    ) -> list[Asset]:
        query = select(Asset).where(
            Asset.user_id == user_id,
            Asset.deleted_at.is_(None),
            or_(Asset.expires_at.is_(None), Asset.expires_at > datetime.now(UTC)),
        )
        if kind is not None:
            query = query.where(Asset.kind == kind)
        if cursor is not None:
            created_at, asset_id = cursor
            query = query.where(
                or_(
                    Asset.created_at < created_at,
                    and_(Asset.created_at == created_at, Asset.id < asset_id),
                )
            )
        return list(
            self.session.scalars(
                query.order_by(Asset.created_at.desc(), Asset.id.desc()).limit(limit)
            )
        )

    def mark_deleted(self, user_id: UUID, asset_id: UUID) -> Asset | None:
        item = self.get_owned(user_id, asset_id)
        if item is None:
            return None
        item.deleted_at = datetime.now(UTC)
        self.session.flush()
        return item

    def find_output_by_task_hash(self, user_id: UUID, task_id: UUID, sha256: str) -> Asset | None:
        return self.session.execute(
            select(Asset).where(
                Asset.user_id == user_id,
                Asset.task_id == task_id,
                Asset.kind == "output",
                Asset.sha256 == sha256,
                Asset.deleted_at.is_(None),
            )
        ).scalar_one_or_none()

    def list_expired(self, *, now: datetime, limit: int = 500) -> list[Asset]:
        return list(
            self.session.scalars(
                select(Asset)
                .where(
                    Asset.deleted_at.is_(None),
                    Asset.expires_at.is_not(None),
                    Asset.expires_at <= now,
                )
                .order_by(Asset.expires_at, Asset.id)
                .limit(limit)
            )
        )

    def list_active_object_keys(self) -> set[str]:
        return set(self.session.scalars(select(Asset.object_key).where(Asset.deleted_at.is_(None))))

    def list_all_object_keys(self) -> set[str]:
        return set(self.session.scalars(select(Asset.object_key)))


class MemoryRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        user_id: UUID,
        *,
        memory_type: str,
        canonical_text: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
        qdrant_point_id: UUID | None = None,
        memory_id: UUID | None = None,
    ) -> MemoryRecord:
        item = MemoryRecord(
            id=memory_id or uuid4(),
            user_id=user_id,
            memory_type=memory_type,
            title=title,
            canonical_text=canonical_text,
            memory_metadata=metadata or {},
            qdrant_point_id=qdrant_point_id,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def upsert(
        self,
        user_id: UUID,
        memory_id: UUID,
        *,
        memory_type: str,
        canonical_text: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
        qdrant_point_id: UUID | None = None,
    ) -> MemoryRecord:
        item = self.session.get(MemoryRecord, memory_id)
        if item is not None and item.user_id != user_id:
            raise ValueError("Memory ID is already owned by another user")
        if item is None:
            item = MemoryRecord(id=memory_id, user_id=user_id)
            self.session.add(item)
        item.memory_type = memory_type
        item.title = title
        item.canonical_text = canonical_text
        item.memory_metadata = metadata or {}
        item.qdrant_point_id = qdrant_point_id
        self.session.flush()
        return item

    def get_owned(self, user_id: UUID, memory_id: UUID) -> MemoryRecord | None:
        return self.session.execute(
            select(MemoryRecord).where(
                MemoryRecord.id == memory_id,
                MemoryRecord.user_id == user_id,
            )
        ).scalar_one_or_none()

    def list_owned(
        self, user_id: UUID, *, memory_type: str | None = None, limit: int = 100
    ) -> list[MemoryRecord]:
        query = select(MemoryRecord).where(MemoryRecord.user_id == user_id)
        if memory_type is not None:
            query = query.where(MemoryRecord.memory_type == memory_type)
        return list(
            self.session.scalars(
                query.order_by(MemoryRecord.updated_at.desc(), MemoryRecord.id.desc()).limit(limit)
            )
        )

    def search_owned(
        self,
        user_id: UUID,
        *,
        query: str | None = None,
        memory_type: str | None = None,
        limit: int = 100,
        cursor: tuple[datetime, UUID] | None = None,
    ) -> list[MemoryRecord]:
        statement = select(MemoryRecord).where(MemoryRecord.user_id == user_id)
        if memory_type is not None:
            statement = statement.where(MemoryRecord.memory_type == memory_type)
        if query:
            pattern = f"%{query}%"
            statement = statement.where(
                or_(MemoryRecord.title.ilike(pattern), MemoryRecord.canonical_text.ilike(pattern))
            )
        if cursor is not None:
            updated_at, memory_id = cursor
            statement = statement.where(
                or_(
                    MemoryRecord.updated_at < updated_at,
                    and_(MemoryRecord.updated_at == updated_at, MemoryRecord.id < memory_id),
                )
            )
        return list(
            self.session.scalars(
                statement.order_by(MemoryRecord.updated_at.desc(), MemoryRecord.id.desc()).limit(
                    limit
                )
            )
        )

    def list_all(self, *, limit: int = 500, after_id: UUID | None = None) -> list[MemoryRecord]:
        statement = select(MemoryRecord)
        if after_id is not None:
            statement = statement.where(MemoryRecord.id > after_id)
        return list(self.session.scalars(statement.order_by(MemoryRecord.id).limit(limit)))

    def delete_owned(self, user_id: UUID, memory_id: UUID) -> bool:
        result = self.session.execute(
            delete(MemoryRecord).where(
                MemoryRecord.id == memory_id,
                MemoryRecord.user_id == user_id,
            )
        )
        return bool(result.rowcount)


class OutboxRepository:
    def __init__(self, session: Session):
        self.session = session

    def enqueue(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: UUID,
        payload: dict[str, Any],
        deduplication_key: str | None = None,
    ) -> OutboxEvent:
        item = OutboxEvent(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=payload,
            deduplication_key=deduplication_key,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def get(self, event_id: UUID) -> OutboxEvent | None:
        return self.session.get(OutboxEvent, event_id)

    def list_pending(self, *, limit: int = 100) -> list[OutboxEvent]:
        return list(
            self.session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.status == "pending")
                .order_by(OutboxEvent.available_at, OutboxEvent.created_at, OutboxEvent.id)
                .limit(limit)
            )
        )
