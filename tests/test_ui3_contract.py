import pytest
from pydantic import ValidationError

from app.api.product_routes import (
    SessionUpdate,
    WorkspaceCreate,
    WorkspaceSplit,
    _set_initial_session_title,
)
from app.db.models import ConversationSession


def test_workspace_names_are_trimmed_and_not_blank() -> None:
    assert WorkspaceCreate(name="  Visual Lab  ").name == "Visual Lab"
    with pytest.raises(ValidationError):
        WorkspaceCreate(name="   ")


def test_split_requires_unique_session_ids() -> None:
    session_id = "7d781466-173a-4055-8f4d-02c0dd632ab4"
    with pytest.raises(ValidationError, match="session_ids must be unique"):
        WorkspaceSplit(name="Selection", session_ids=[session_id, session_id])

    with pytest.raises(ValidationError):
        WorkspaceSplit(name="Selection", session_ids=[])


def test_session_update_requires_a_nonblank_explicit_change() -> None:
    assert SessionUpdate(title="  product draft  ").title == "product draft"
    assert SessionUpdate(archived=True).archived is True
    with pytest.raises(ValidationError):
        SessionUpdate()
    with pytest.raises(ValidationError):
        SessionUpdate(title="   ")


def test_first_message_sets_title_once_and_never_overwrites_manual_title() -> None:
    automatic = ConversationSession(title=None, title_is_manual=False)
    _set_initial_session_title(automatic, "A" * 120)
    _set_initial_session_title(automatic, "A later message")
    assert automatic.title == "A" * 100

    manual = ConversationSession(title="User title", title_is_manual=True)
    _set_initial_session_title(manual, "Initial message")
    assert manual.title == "User title"
