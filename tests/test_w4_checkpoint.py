import asyncio

import pytest

from app.config import Settings
from app.security.checkpoints import (
    checkpoint_config,
    checkpoint_thread_id,
    postgres_checkpoint_connection_string,
)
from app.uvicorn_loop import selector_event_loop


def test_postgres_uvicorn_loop_factory_returns_selector_loop() -> None:
    loop = selector_event_loop()
    try:
        assert isinstance(loop, asyncio.SelectorEventLoop)
    finally:
        loop.close()


def test_postgres_checkpoint_url_uses_libpq_scheme() -> None:
    assert (
        postgres_checkpoint_connection_string(
            "postgresql+psycopg://user:pass@127.0.0.1:5433/imggen"
        )
        == "postgresql://user:pass@127.0.0.1:5433/imggen"
    )
    with pytest.raises(ValueError):
        postgres_checkpoint_connection_string("postgresql://user:pass@localhost/db")


def test_same_external_session_is_separated_by_user() -> None:
    assert checkpoint_thread_id("alice", "same-session") != checkpoint_thread_id(
        "bob", "same-session"
    )
    assert checkpoint_config("alice", "same-session")["configurable"]["thread_id"]


def test_postgres_checkpoint_and_s3_require_explicit_connection_settings() -> None:
    with pytest.raises(ValueError, match="CHECKPOINT_BACKEND"):
        Settings(_env_file=None, checkpoint_backend="postgres")
    with pytest.raises(ValueError, match="OBJECT_STORE_ENDPOINT_URL"):
        Settings(_env_file=None, object_store_backend="s3")

