import asyncio
from types import SimpleNamespace

import pytest

from app.assets import AssetStore, FileAssetStore
from app.migrations.assign_legacy_owner import assign_legacy_owner
from app.migrations.ensure_memory_indexes import (
    MEMORY_FILTER_INDEXES,
    ensure_memory_payload_indexes,
)
from app.migrations.import_legacy_assets import import_legacy_assets
from app.migrations.import_legacy_files import import_legacy_files


class FakeQdrantClient:
    def __init__(self):
        self.points = [
            SimpleNamespace(id="legacy-1", payload={"text": "old memory"}),
            SimpleNamespace(id="legacy-2", payload={"text": "old preference", "user_id": ""}),
            SimpleNamespace(id="alice-1", payload={"text": "owned memory", "user_id": "alice"}),
        ]
        self.assignments = []

    async def scroll(self, **_kwargs):
        return self.points, None

    async def set_payload(self, **kwargs):
        self.assignments.append(kwargs)


class FakeIndexClient:
    def __init__(self, payload_schema=None):
        self.payload_schema = payload_schema or {}
        self.created = []

    async def get_collection(self, **_kwargs):
        return SimpleNamespace(payload_schema=self.payload_schema)

    async def create_payload_index(self, **kwargs):
        self.created.append(kwargs)
        self.payload_schema[kwargs["field_name"]] = SimpleNamespace(
            data_type=kwargs["field_schema"]
        )


def test_legacy_owner_migration_previews_then_assigns_only_ownerless_points() -> None:
    client = FakeQdrantClient()

    preview = asyncio.run(assign_legacy_owner(client, "memories", "local-user"))
    assert preview == {"scanned": 3, "ownerless": 2, "assigned": 0, "applied": False}
    assert client.assignments == []

    applied = asyncio.run(
        assign_legacy_owner(client, "memories", "local-user", apply=True, batch_size=1)
    )
    assert applied == {"scanned": 3, "ownerless": 2, "assigned": 2, "applied": True}
    assert [call["points"] for call in client.assignments] == [["legacy-1"], ["legacy-2"]]
    assert all(call["payload"] == {"user_id": "local-user"} for call in client.assignments)


@pytest.mark.parametrize("user_id", ["", "   "])
def test_legacy_owner_migration_requires_explicit_nonblank_owner(user_id: str) -> None:
    with pytest.raises(ValueError, match="user_id"):
        asyncio.run(assign_legacy_owner(FakeQdrantClient(), "memories", user_id))


def test_memory_index_migration_previews_without_changing_schema() -> None:
    client = FakeIndexClient()

    result = asyncio.run(ensure_memory_payload_indexes(client, "memories"))

    assert result == {
        "existing": [],
        "missing": list(MEMORY_FILTER_INDEXES),
        "created": [],
        "applied": False,
    }
    assert client.created == []


def test_memory_index_migration_applies_missing_indexes_idempotently() -> None:
    client = FakeIndexClient()

    applied = asyncio.run(ensure_memory_payload_indexes(client, "memories", apply=True))
    repeated = asyncio.run(ensure_memory_payload_indexes(client, "memories", apply=True))

    assert applied["created"] == list(MEMORY_FILTER_INDEXES)
    assert repeated["created"] == []
    assert repeated["existing"] == list(MEMORY_FILTER_INDEXES)
    assert all(call["wait"] for call in client.created)


def test_memory_index_migration_rejects_incompatible_existing_schema() -> None:
    client = FakeIndexClient({"user_id": SimpleNamespace(data_type="integer")})

    with pytest.raises(ValueError, match="user_id.*keyword"):
        asyncio.run(ensure_memory_payload_indexes(client, "memories"))


def test_legacy_asset_import_is_explicit_non_destructive_and_owner_scoped(tmp_path) -> None:
    original = tmp_path / "legacy.png"
    contents = b"\x89PNG\r\n\x1a\nlegacy-image"
    original.write_bytes(contents)
    store = AssetStore(tmp_path / "owned-assets")

    preview = import_legacy_assets(store, "local-user", [original])
    assert preview == [(original.resolve(), len(contents), "image/png")]
    assert list((tmp_path / "owned-assets").rglob("*")) == []

    imported = import_legacy_assets(
        store,
        "local-user",
        [original],
        bucket="outputs",
        apply=True,
    )
    asset = imported[0]
    assert asset.reference.startswith("/assets/outputs/")
    assert store.read("local-user", asset.reference) == (contents, "image/png")
    with pytest.raises(FileNotFoundError):
        store.read("alice", asset.reference)
    assert original.read_bytes() == contents


def test_legacy_file_import_is_explicit_non_destructive_and_owner_scoped(tmp_path) -> None:
    original = tmp_path / "legacy-notes.txt"
    contents = b"private notes from a previous setup"
    original.write_bytes(contents)
    store = FileAssetStore(tmp_path / "owned-files")

    preview = import_legacy_files(store, "local-user", [original])
    assert preview == [(original.resolve(), len(contents))]
    assert list((tmp_path / "owned-files").rglob("*")) == []

    imported = import_legacy_files(store, "local-user", [original], apply=True)[0]
    assert imported.reference.startswith("/files/")
    assert imported.filename == "legacy-notes.txt"
    assert store.read("local-user", imported.reference) == (
        contents,
        "application/octet-stream",
    )
    with pytest.raises(FileNotFoundError):
        store.read("alice", imported.reference)
    assert original.read_bytes() == contents
