from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.product_routes import (
    _decode_session_cursor,
    _encode_session_cursor,
    _is_available_image_reference,
)
from app.config import Settings
from app.db.models import ConversationSession
from app.main import create_app


def _client() -> TestClient:
    return TestClient(
        create_app(
            Settings(
                _env_file=None,
                auth_mode="disabled",
                checkpoint_backend="memory",
            )
        )
    )


def test_api_errors_use_contract_envelope_and_request_id() -> None:
    with _client() as client:
        response = client.get("/api/sessions")

    assert response.status_code == 503
    payload = response.json()
    assert payload["error"]["code"] == "service_unavailable"
    assert payload["error"]["message"]
    assert payload["error"]["request_id"] == response.headers["x-request-id"]
    assert payload["error"]["details"] == {}


def test_turn_submission_fails_fast_when_durable_queue_is_unconfigured() -> None:
    settings = Settings(
        _env_file=None,
        auth_mode="disabled",
        checkpoint_backend="postgres",
        p0_database_url="postgresql+psycopg://test:test@127.0.0.1/test",
        p0_redis_url=None,
    )
    client = TestClient(create_app(settings))
    response = client.post(
        f"/api/sessions/{uuid4()}/turns",
        json={"message": "A queue readiness probe"},
    )
    client.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert "P0_REDIS_URL" in response.json()["error"]["message"]


def test_session_cursor_round_trips_and_rejects_invalid_values() -> None:
    updated_at = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
    item = ConversationSession(id=uuid4(), updated_at=updated_at)

    assert _decode_session_cursor(_encode_session_cursor(item)) == (updated_at, item.id)
    with pytest.raises(HTTPException) as error:
        _decode_session_cursor("not-a-cursor")
    assert error.value.status_code == 400


def test_generated_images_can_be_reused_as_references_but_expired_assets_cannot() -> None:
    now = datetime.now(UTC)

    assert _is_available_image_reference(
        SimpleNamespace(kind="input", expires_at=now + timedelta(minutes=1)), now=now
    )
    assert _is_available_image_reference(
        SimpleNamespace(kind="output", expires_at=None), now=now
    )
    assert not _is_available_image_reference(
        SimpleNamespace(kind="file", expires_at=None), now=now
    )
    assert not _is_available_image_reference(
        SimpleNamespace(kind="output", expires_at=now), now=now
    )
    assert not _is_available_image_reference(None, now=now)


def test_client_cannot_select_a_session_owner() -> None:
    requested_owner = str(uuid4())
    with _client() as client:
        response = client.post(
            "/api/sessions",
            json={"title": "W5 probe", "user_id": requested_owner},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert requested_owner not in str(response.json()["error"]["details"])
