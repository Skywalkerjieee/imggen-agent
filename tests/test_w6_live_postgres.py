from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.config import Settings
from app.db.models import Asset, ConversationSession, OutboxEvent, Task, User, Workspace
from app.db.repositories import WorkspaceRepository, transaction
from app.db.session import create_database_engine, create_session_factory
from app.main import create_app
from app.memory.models import MemoryItem
from app.object_store import InMemoryObjectStore, ObjectStoreUnavailableError
from app.product_assets import ProductAssetService
from app.task_queue import dispatch_outbox_batch
from app.worker import cleanup_asset

POSTGRES_REQUIRED = pytest.mark.skipif(
    os.getenv("W6_POSTGRES_INTEGRATION") != "1" or not os.getenv("P0_DATABASE_URL"),
    reason="Set W6_POSTGRES_INTEGRATION=1 and P0_DATABASE_URL for W6 PostgreSQL checks",
)
PNG_BYTES = b"\x89PNG\r\n\x1a\nsmall-test-image"


@POSTGRES_REQUIRED
def test_w6_asset_and_memory_api_are_owner_scoped_and_delete_consistently(
    tmp_path, monkeypatch
) -> None:
    engine = create_database_engine(os.environ["P0_DATABASE_URL"])
    factory = create_session_factory(engine)
    alice_id, bob_id = uuid4(), uuid4()
    alice_key, bob_key = "w6-alice-" + uuid4().hex, "w6-bob-" + uuid4().hex
    app = create_app(
        Settings(
            _env_file=None,
            auth_mode="api_key",
            api_key_users={alice_key: str(alice_id), bob_key: str(bob_id)},
            checkpoint_backend="memory",
            memory_backend="in_memory",
            p0_database_url=os.environ["P0_DATABASE_URL"],
            asset_root_dir=tmp_path,
        )
    )
    memory_id = uuid4()
    asset_ids: list[UUID] = []
    try:
        with TestClient(app) as client:
            store = InMemoryObjectStore()
            app.state.product_asset_service = ProductAssetService(
                lambda: factory, store, max_bytes=1024
            )
            app.state.comfyui.product_asset_service = app.state.product_asset_service
            alice_headers = {"Authorization": f"Bearer {alice_key}"}
            bob_headers = {"Authorization": f"Bearer {bob_key}"}

            upload = client.post(
                "/api/assets",
                headers=alice_headers,
                files={"file": ("reference.png", PNG_BYTES, "image/png")},
            )
            assert upload.status_code == 201
            asset_id = upload.json()["asset"]["id"]
            asset_uuid = UUID(asset_id)
            asset_ids.append(asset_uuid)
            assert upload.json()["asset"]["content_type"] == "image/png"
            assert upload.json()["asset"]["size_bytes"] == len(PNG_BYTES)
            assert client.get(f"/api/assets/{asset_id}", headers=alice_headers).content == PNG_BYTES
            assert client.get(f"/api/assets/{asset_id}", headers=bob_headers).status_code == 404
            assert (
                client.get("/api/assets", headers=alice_headers).json()["assets"][0]["id"]
                == asset_id
            )
            assert (
                client.post(
                    "/api/assets",
                    headers=alice_headers,
                    files={"file": ("bad.png", b"not an image", "image/png")},
                ).status_code
                == 415
            )
            assert (
                client.post(
                    "/api/assets",
                    headers=alice_headers,
                    data={"kind": "output"},
                    files={"file": ("generated.png", PNG_BYTES, "image/png")},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/assets",
                    headers=alice_headers,
                    files={"file": ("large.bin", b"x" * 2048, "application/octet-stream")},
                ).status_code
                == 413
            )
            file_upload = client.post(
                "/api/assets",
                headers=alice_headers,
                data={"kind": "file"},
                files={"file": ("notes.txt", b"private text", "text/plain")},
            )
            assert file_upload.status_code == 201
            file_asset_id = UUID(file_upload.json()["asset"]["id"])
            asset_ids.append(file_asset_id)
            file_download = client.get(f"/api/assets/{file_asset_id}", headers=alice_headers)
            assert file_download.content == b"private text"
            assert file_download.headers["content-disposition"].startswith("attachment;")

            session_id, task_id = uuid4(), uuid4()
            with transaction(factory) as db:
                workspace = WorkspaceRepository(db).ensure_default(alice_id)
                db.add(
                    ConversationSession(
                        id=session_id,
                        user_id=alice_id,
                        workspace_id=workspace.id,
                        title="W6 outputs",
                    )
                )
                db.add(
                    Task(
                        id=task_id,
                        user_id=alice_id,
                        session_id=session_id,
                        status="succeeded",
                        request_data={},
                        result_data={},
                    )
                )
            output_asset = app.state.product_asset_service.save(
                str(alice_id), PNG_BYTES, kind="output", task_id=task_id
            )
            retried_output = app.state.product_asset_service.save(
                str(alice_id), PNG_BYTES, kind="output", task_id=task_id
            )
            asset_ids.append(output_asset.id)
            assert output_asset.id == retried_output.id
            assert output_asset.task_id == task_id
            assert (
                client.get(f"/api/assets/{output_asset.id}", headers=bob_headers).status_code == 404
            )

            with pytest.raises(FileNotFoundError):
                app.state.product_asset_service.read_owned(str(bob_id), asset_uuid)

            asyncio.run(
                app.state.memory_store.add(
                    MemoryItem(
                        id=str(memory_id),
                        text="W6 durable preference",
                        memory_type="semantic",
                        user_id=str(alice_id),
                        metadata={"probe": "w6"},
                    )
                )
            )
            assert client.get("/api/memories?query=W6", headers=alice_headers).json()["memories"][
                0
            ]["id"] == str(memory_id)
            assert client.get("/api/memories", headers=bob_headers).json()["memories"] == []
            assert (
                client.delete(f"/api/memories/{memory_id}", headers=bob_headers).status_code == 404
            )
            assert (
                client.delete(f"/api/memories/{memory_id}", headers=alice_headers).status_code
                == 204
            )
            assert (
                client.get("/api/memories?query=W6", headers=alice_headers).json()["memories"] == []
            )
            assert asyncio.run(app.state.memory_store.search("W6", user_id=str(alice_id))) == []

            assert (
                client.delete(f"/api/assets/{asset_id}", headers=alice_headers).status_code == 204
            )
            assert (
                client.delete(f"/api/assets/{asset_id}", headers=alice_headers).status_code == 204
            )
            assert client.get(f"/api/assets/{asset_id}", headers=alice_headers).status_code == 404
            with factory() as db:
                item = db.get(Asset, asset_uuid)
                assert item is not None and item.deleted_at is not None
                object_key = item.object_key
                cleanup = db.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_type == "asset",
                        OutboxEvent.aggregate_id == item.id,
                        OutboxEvent.event_type == "asset.cleanup",
                    )
                ).scalar_one()
                assert cleanup.status == "pending"

            class Broker:
                def send_task(self, *_args, **_kwargs):
                    return None

            assert store.exists(object_key)
            assert dispatch_outbox_batch(factory, Broker(), event_ids={cleanup.id}) == 1

            class TemporarilyUnavailableStore:
                def delete(self, _key):
                    raise ObjectStoreUnavailableError("temporary failure")

            monkeypatch.setattr("app.config.get_settings", lambda: app.state.settings)
            monkeypatch.setattr(
                "app.object_store.build_object_store",
                lambda _settings: TemporarilyUnavailableStore(),
            )
            assert cleanup_asset.run(str(cleanup.id), str(asset_uuid)) == "retry"
            with transaction(factory) as db:
                event = db.get(OutboxEvent, cleanup.id)
                assert event.status == "pending"
                assert event.worker_status == "failed"
                event.available_at = datetime.now(UTC)

            assert dispatch_outbox_batch(factory, Broker(), event_ids={cleanup.id}) == 1
            monkeypatch.setattr("app.object_store.build_object_store", lambda _settings: store)
            assert cleanup_asset.run(str(cleanup.id), str(asset_uuid)) == "done"
            assert not store.exists(object_key)
            with factory() as db:
                tombstone = db.get(Asset, asset_uuid)
                assert tombstone.object_key == f"deleted/{asset_uuid}"
                assert tombstone.filename is None
                assert tombstone.sha256 == "0" * 64
    finally:
        with transaction(factory) as db:
            task_ids = select(Task.id).where(Task.user_id.in_([alice_id, bob_id]))
            db.execute(
                delete(OutboxEvent).where(
                    OutboxEvent.aggregate_id.in_(asset_ids),
                )
            )
            db.execute(
                delete(OutboxEvent).where(
                    OutboxEvent.aggregate_id.in_(task_ids),
                )
            )
            db.execute(delete(Asset).where(Asset.user_id.in_([alice_id, bob_id])))
            db.execute(delete(Task).where(Task.user_id.in_([alice_id, bob_id])))
            db.execute(delete(ConversationSession).where(ConversationSession.user_id.in_([alice_id, bob_id])))
            db.execute(delete(Workspace).where(Workspace.user_id.in_([alice_id, bob_id])))
            db.execute(delete(User).where(User.id.in_([alice_id, bob_id])))
        engine.dispose()
