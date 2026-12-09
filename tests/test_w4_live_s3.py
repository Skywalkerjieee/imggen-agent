"""Opt-in S3-compatible integration check for SeaweedFS acceptance."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from app.config import Settings
from app.object_store import (
    ObjectNotFoundError,
    S3ObjectStore,
    asset_object_key,
)

pytestmark = pytest.mark.skipif(
    os.getenv("W4_S3_INTEGRATION") != "1",
    reason="Set W4_S3_INTEGRATION=1 and OBJECT_STORE_* settings to run live S3 checks",
)


def test_s3_adapter_round_trips_and_deletes_private_object() -> None:
    settings = Settings(
        _env_file=None,
        object_store_backend="s3",
        object_store_endpoint_url=os.environ["OBJECT_STORE_ENDPOINT_URL"],
        object_store_bucket=os.getenv("OBJECT_STORE_BUCKET", "imggen-assets"),
        object_store_region=os.getenv("OBJECT_STORE_REGION", "us-east-1"),
        object_store_access_key_id=os.environ["OBJECT_STORE_ACCESS_KEY_ID"],
        object_store_secret_access_key=os.environ["OBJECT_STORE_SECRET_ACCESS_KEY"],
    )
    store = S3ObjectStore.from_settings(settings)
    key = asset_object_key(uuid4())
    payload = b"w4-s3-integration-probe"

    try:
        stat = store.put(
            key,
            payload,
            "application/octet-stream",
            {"test": "w4-integration"},
        )
        assert stat.size_bytes == len(payload)
        assert stat.content_type == "application/octet-stream"
        assert store.exists(key)
        assert store.head(key).metadata["test"] == "w4-integration"
        with store.get(key) as result:
            assert result.read() == payload
        store.delete(key)
        store.delete(key)
        assert not store.exists(key)
        with pytest.raises(ObjectNotFoundError):
            store.head(key)
    finally:
        store.delete(key)
