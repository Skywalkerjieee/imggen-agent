from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import delete

from app.api.product_routes import (
    SessionCreate,
    SessionUpdate,
    WorkspaceCreate,
    WorkspaceMerge,
    WorkspaceRename,
    WorkspaceSplit,
    create_session,
    create_workspace,
    delete_workspace,
    list_sessions,
    list_workspaces,
    merge_workspace,
    rename_workspace,
    split_workspace,
    update_session,
)
from app.db.models import ConversationSession, User, Workspace
from app.db.session import create_database_engine, create_session_factory
from app.security.principal import RequestPrincipal

POSTGRES_REQUIRED = pytest.mark.skipif(
    os.getenv("UI3_POSTGRES_INTEGRATION") != "1" or not os.getenv("P0_DATABASE_URL"),
    reason="Set UI3_POSTGRES_INTEGRATION=1 and P0_DATABASE_URL to run UI-3 PostgreSQL checks",
)


@POSTGRES_REQUIRED
def test_workspace_and_session_management_is_owner_scoped_and_transactional() -> None:
    engine = create_database_engine(os.environ["P0_DATABASE_URL"])
    factory = create_session_factory(engine)
    owner_id, other_id = uuid4(), uuid4()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_session_factory=factory)))
    owner = RequestPrincipal(user_id=str(owner_id), auth_mode="api_key")
    other = RequestPrincipal(user_id=str(other_id), auth_mode="api_key")
    try:
        default = list_workspaces(request, owner)[0]
        assert default["is_default"] is True
        source = create_workspace(WorkspaceCreate(name="  Concepts  "), request, owner)
        target = create_workspace(WorkspaceCreate(name="Archive"), request, owner)
        source_id, target_id, default_id = map(UUID, (source["id"], target["id"], default["id"]))

        first = create_session(SessionCreate(title="Initial title", workspace_id=source_id), request, owner)
        second = create_session(SessionCreate(title="Second draft", workspace_id=source_id), request, owner)
        first_id, second_id = UUID(first["id"]), UUID(second["id"])

        renamed = update_session(first_id, SessionUpdate(title="Manual title"), request, owner)
        assert renamed["title"] == "Manual title"
        with factory() as db:
            assert db.get(ConversationSession, first_id).title_is_manual

        archived = update_session(first_id, SessionUpdate(archived=True), request, owner)
        assert archived["archived"] is True
        assert first_id not in {
            UUID(item["id"]) for item in list_sessions(request, owner, Response(), status="active")
        }
        assert first_id in {
            UUID(item["id"]) for item in list_sessions(request, owner, Response(), status="archived")
        }
        update_session(first_id, SessionUpdate(archived=False), request, owner)

        split = split_workspace(
            source_id,
            WorkspaceSplit(name="Selected", session_ids=[first_id]),
            request,
            owner,
        )
        split_id = UUID(split["id"])
        assert split["moved_session_count"] == 1
        assert merge_workspace(
            source_id,
            WorkspaceMerge(target_workspace_id=target_id),
            request,
            owner,
        )["moved_session_count"] == 1
        assert delete_workspace(target_id, request, owner)["moved_session_count"] == 1
        assert delete_workspace(split_id, request, owner)["moved_session_count"] == 1

        with factory() as db:
            assert db.get(ConversationSession, first_id).workspace_id == default_id
            assert db.get(ConversationSession, second_id).workspace_id == default_id

        with pytest.raises(HTTPException) as forbidden_owner:
            rename_workspace(source_id, WorkspaceRename(name="Other"), request, other)
        assert forbidden_owner.value.status_code == 404
        with pytest.raises(HTTPException) as hidden_workspace:
            list_sessions(request, other, Response(), workspace_id=source_id)
        assert hidden_workspace.value.status_code == 404
        with pytest.raises(HTTPException) as hidden_session:
            update_session(first_id, SessionUpdate(archived=True), request, other)
        assert hidden_session.value.status_code == 404

        before_failed_split = len(list_workspaces(request, owner))
        with pytest.raises(HTTPException) as invalid_split:
            split_workspace(
                source_id,
                WorkspaceSplit(name="Must roll back", session_ids=[uuid4()]),
                request,
                owner,
            )
        assert invalid_split.value.status_code == 404
        assert len(list_workspaces(request, owner)) == before_failed_split
        with pytest.raises(HTTPException) as protected_default:
            delete_workspace(default_id, request, owner)
        assert protected_default.value.status_code == 409
    finally:
        with factory() as db:
            db.execute(delete(ConversationSession).where(ConversationSession.user_id.in_([owner_id, other_id])))
            db.execute(delete(Workspace).where(Workspace.user_id.in_([owner_id, other_id])))
            db.execute(delete(User).where(User.id.in_([owner_id, other_id])))
            db.commit()
        engine.dispose()
