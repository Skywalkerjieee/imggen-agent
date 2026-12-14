from __future__ import annotations

from uuid import uuid4

from app.db.repositories import (
    DatabaseUnitOfWork,
    MessageRepository,
    SessionRepository,
    TaskRepository,
)


class FakeResult:
    def scalar_one_or_none(self):
        return None


class CapturingSession:
    def __init__(self) -> None:
        self.statements = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def execute(self, statement):
        self.statements.append(statement)
        return FakeResult()

    def scalars(self, statement):
        self.statements.append(statement)
        return []

    def add(self, item) -> None:
        return None

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, session: CapturingSession) -> None:
        self.session = session

    def __call__(self):
        return self.session


def test_uow_commits_once_and_closes_session() -> None:
    session = CapturingSession()
    with DatabaseUnitOfWork(FakeFactory(session)) as current:
        assert current is session
    assert session.committed
    assert not session.rolled_back
    assert session.closed


def test_uow_rolls_back_on_error_and_closes_session() -> None:
    session = CapturingSession()
    try:
        with DatabaseUnitOfWork(FakeFactory(session)):
            raise RuntimeError("request failed")
    except RuntimeError:
        pass
    assert not session.committed
    assert session.rolled_back
    assert session.closed


def test_session_and_task_queries_always_bind_owner() -> None:
    session = CapturingSession()
    owner = uuid4()
    session_id = uuid4()
    task_id = uuid4()

    SessionRepository(session).get_owned(owner, session_id)
    TaskRepository(session).get_owned(owner, task_id)
    TaskRepository(session).get_by_idempotency(owner, "same-request")

    rendered = "\n".join(str(statement) for statement in session.statements)
    assert "sessions.user_id" in rendered
    assert "tasks.user_id" in rendered
    assert rendered.count("tasks.user_id") >= 2



def test_recent_user_history_is_owner_scoped_and_excludes_current_session() -> None:
    session = CapturingSession()
    owner = uuid4()
    current_session = uuid4()

    MessageRepository(session).list_recent_user_history(
        owner,
        exclude_session_id=current_session,
    )

    rendered = str(session.statements[-1])
    assert "messages.user_id" in rendered
    assert "messages.session_id" in rendered
    assert "messages.role" in rendered