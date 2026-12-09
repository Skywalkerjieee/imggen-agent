from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest

from app.object_store import (
    InMemoryObjectStore,
    ObjectNotFoundError,
    ObjectStoreUnavailableError,
    S3ObjectStore,
    asset_object_key,
    write_object_then_commit,
)


class FakeS3Error(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str, dict[str, str]]] = {}
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.fail_head: BaseException | None = None

    def put_object(self, **kwargs):
        self.calls.append(("put_object", kwargs))
        body = kwargs["Body"]
        data = body if isinstance(body, bytes) else body.read()
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = (
            data,
            kwargs["ContentType"],
            kwargs["Metadata"],
        )

    def head_object(self, **kwargs):
        self.calls.append(("head_object", kwargs))
        if self.fail_head is not None:
            raise self.fail_head
        try:
            data, content_type, metadata = self.objects[(kwargs["Bucket"], kwargs["Key"])]
        except KeyError as exc:
            raise FakeS3Error("NoSuchKey") from exc
        return {
            "ContentLength": len(data),
            "ContentType": content_type,
            "ETag": '"test-etag"',
            "Metadata": metadata,
        }

    def get_object(self, **kwargs):
        self.calls.append(("get_object", kwargs))
        data, content_type, metadata = self.objects[(kwargs["Bucket"], kwargs["Key"])]
        return {
            "Body": BytesIO(data),
            "ContentLength": len(data),
            "ContentType": content_type,
            "Metadata": metadata,
        }

    def delete_object(self, **kwargs):
        self.calls.append(("delete_object", kwargs))
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)


def test_memory_object_store_contract_is_private_and_idempotent() -> None:
    store = InMemoryObjectStore()
    stat = store.put("assets/a/content", b"image-bytes", "image/png", {"owner": "alice"})

    assert stat.key == "assets/a/content"
    assert stat.size_bytes == 11
    assert store.exists(stat.key)
    assert store.head(stat.key).metadata == {"owner": "alice"}
    with store.get(stat.key) as stream:
        assert stream.read() == b"image-bytes"
        assert stream.content_type == "image/png"

    store.delete(stat.key)
    store.delete(stat.key)
    assert not store.exists(stat.key)
    with pytest.raises(ObjectNotFoundError):
        store.head(stat.key)
    with pytest.raises(ObjectNotFoundError):
        store.get(stat.key)


def test_s3_adapter_passes_private_object_arguments_only() -> None:
    client = FakeS3Client()
    store = S3ObjectStore(client, bucket="private-assets", endpoint_url="http://seaweedfs.test")

    stat = store.put("assets/a/content", BytesIO(b"abc"), "image/png", {"user": "alice"})

    assert stat.size_bytes == 3
    put_kwargs = next(kwargs for name, kwargs in client.calls if name == "put_object")
    assert put_kwargs["Bucket"] == "private-assets"
    assert put_kwargs["Key"] == "assets/a/content"
    assert "ACL" not in put_kwargs
    assert store.exists("assets/a/content")
    with store.get("assets/a/content") as stream:
        assert stream.read() == b"abc"
    store.delete("assets/a/content")
    store.delete("assets/a/content")
    assert not store.exists("assets/a/content")


def test_s3_adapter_translates_not_found_and_unavailable_errors() -> None:
    client = FakeS3Client()
    store = S3ObjectStore(client, bucket="private-assets")

    assert not store.exists("missing")
    with pytest.raises(ObjectNotFoundError):
        store.head("missing")

    client.fail_head = RuntimeError("connection refused")
    with pytest.raises(ObjectStoreUnavailableError):
        store.exists("anything")


def test_asset_key_is_service_generated_and_rejects_path_injection() -> None:
    assert asset_object_key("8b7a") == "assets/8b7a/content"
    with pytest.raises(ValueError):
        asset_object_key("../other-user/content")


def test_metadata_failure_cleans_orphan_without_logging_content(caplog) -> None:
    store = InMemoryObjectStore()
    asset = SimpleNamespace(object_key="assets/secret/content", content_type="", size_bytes=0)

    class FailingSession:
        def __init__(self) -> None:
            self.rolled_back = False

        def add(self, item) -> None:
            assert item is asset

        def commit(self) -> None:
            raise RuntimeError("database unavailable")

        def rollback(self) -> None:
            self.rolled_back = True

    session = FailingSession()
    with pytest.raises(RuntimeError, match="database unavailable"):
        write_object_then_commit(
            store,
            session,
            asset,
            b"private-image-bytes",
            content_type="image/png",
        )

    assert session.rolled_back
    assert not store.exists(asset.object_key)
    assert "private-image-bytes" not in caplog.text
    assert asset.object_key not in caplog.text

