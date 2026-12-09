from pathlib import Path
from uuid import uuid4

import pytest

from app.object_store import (
    FilesystemObjectStore,
    ObjectNotFoundError,
    asset_object_key,
)
from app.product_assets import parse_product_asset_reference

PNG_BYTES = b"\x89PNG\r\n\x1a\nsmall-test-image"


def test_filesystem_object_store_round_trips_private_object_and_metadata(tmp_path: Path) -> None:
    store = FilesystemObjectStore(tmp_path)
    key = asset_object_key(uuid4())

    stored = store.put(key, PNG_BYTES, "image/png", {"sha256": "abc123"})
    stat = store.head(key)
    with store.get(key) as stream:
        data = stream.read()

    assert stored.size_bytes == len(PNG_BYTES)
    assert stat.content_type == "image/png"
    assert stat.metadata == {"sha256": "abc123"}
    assert stat.modified_at is not None
    assert data == PNG_BYTES
    assert store.list_keys("assets/") == [key]

    store.delete(key)
    store.delete(key)
    assert not store.exists(key)
    with pytest.raises(ObjectNotFoundError):
        store.head(key)


@pytest.mark.parametrize("key", ["../escape", "/absolute", r"assets\escape", "assets//empty"])
def test_filesystem_object_store_rejects_unsafe_keys(tmp_path: Path, key: str) -> None:
    store = FilesystemObjectStore(tmp_path)
    with pytest.raises(ValueError):
        store.put(key, b"x", "application/octet-stream")


def test_product_asset_reference_parser_accepts_only_uuid_route() -> None:
    asset_id = uuid4()
    assert parse_product_asset_reference(f"/api/assets/{asset_id}") == asset_id
    assert parse_product_asset_reference("/api/assets/../../secret") is None
    assert parse_product_asset_reference("/assets/inputs/0123456789abcdef0123456789abcdef") is None
