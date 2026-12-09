from types import SimpleNamespace

import pytest
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.db.base import Base
from app.db.models import (
    Asset,
    AuthSession,
    Message,
    OIDCLoginFlow,
    Task,
    TaskEvent,
    UserLLMSettings,
    Workspace,
)
from app.db.session import create_database_engine, create_session_factory


def test_database_url_is_required_when_creating_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.db.session.get_settings", lambda: SimpleNamespace(p0_database_url=None)
    )

    with pytest.raises(RuntimeError, match="P0_DATABASE_URL"):
        create_database_engine()


def test_database_url_requires_psycopg_driver() -> None:
    with pytest.raises(ValueError, match=r"postgresql\+psycopg"):
        create_database_engine("postgresql://user:pass@localhost/db")


def test_postgres_engine_and_session_factory_are_lazy() -> None:
    engine = create_database_engine("postgresql+psycopg://user:pass@localhost/db")
    try:
        factory = create_session_factory(engine)
        assert factory.kw["bind"] is engine
        assert factory.kw["autoflush"] is False
    finally:
        engine.dispose()


def test_p0_metadata_contains_expected_business_tables() -> None:
    assert UserLLMSettings.__tablename__ == 'user_llm_settings'
    assert set(Base.metadata.tables) == {
        Base.metadata.tables['user_llm_settings'].name,
        "users",
        "identities",
        "auth_sessions",
        "oidc_login_flows",
        "workspaces",
        "sessions",
        "messages",
        "tasks",
        "task_events",
        "assets",
        "memories",
        "outbox_events",
    }


@pytest.mark.parametrize(
    ("table", "constraint_name", "expected_columns"),
    [
        (Message.__table__, "fk_messages_session_owner", ("session_id", "user_id")),
        (Task.__table__, "fk_tasks_session_owner", ("session_id", "user_id")),
        (TaskEvent.__table__, "fk_task_events_task_owner", ("task_id", "user_id")),
        (Asset.__table__, "fk_assets_task_owner", ("task_id", "user_id")),
    ],
)
def test_child_rows_have_composite_owner_foreign_keys(
    table, constraint_name: str, expected_columns: tuple[str, str]
) -> None:
    constraint = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, ForeignKeyConstraint)
        and constraint.name == constraint_name
    )

    assert tuple(constraint.column_keys) == expected_columns


def test_tasks_are_idempotent_per_user() -> None:
    constraints = [
        constraint
        for constraint in Task.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]

    assert any(
        constraint.name == "uq_tasks_user_idempotency"
        and tuple(column.name for column in constraint.columns)
        == ("user_id", "idempotency_key")
        for constraint in constraints
    )


def test_oidc_session_and_login_flow_store_only_one_way_browser_tokens() -> None:
    assert AuthSession.__table__.c.token_hash.type.length == 64
    assert OIDCLoginFlow.__table__.c.state_hash.type.length == 64
    assert OIDCLoginFlow.__table__.c.browser_binding_hash.type.length == 64


def test_sessions_reference_owner_scoped_workspaces() -> None:
    workspace_key = next(
        constraint
        for constraint in Workspace.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
        and constraint.name == "uq_workspaces_id_user_id"
    )
    session_workspace_owner = next(
        constraint
        for constraint in Base.metadata.tables["sessions"].constraints
        if isinstance(constraint, ForeignKeyConstraint)
        and constraint.name == "fk_sessions_workspace_owner"
    )

    assert tuple(column.name for column in workspace_key.columns) == ("id", "user_id")
    assert tuple(session_workspace_owner.column_keys) == ("workspace_id", "user_id")
