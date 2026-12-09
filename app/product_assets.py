"""PostgreSQL-owned asset metadata with private object bytes behind ObjectStore."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.assets import AssetStore, FileAssetStore
from app.db.identity import ensure_database_user
from app.db.models import Asset
from app.db.repositories import AssetRepository, OutboxRepository, transaction
from app.object_store import ObjectNotFoundError, ObjectStore, asset_object_key, cleanup_orphan


class ProductAssetService:
    def __init__(
        self,
        factory: Callable[[], sessionmaker[Session]],
        store: ObjectStore,
        *,
        max_bytes: int,
        retention_days: int | None = None,
    ) -> None:
        self._factory = factory
        self.store = store
        self.max_bytes = max_bytes
        self.retention_days = retention_days

    @staticmethod
    def _safe_filename(filename: str | None, fallback: str) -> str:
        if filename:
            try:
                return FileAssetStore._safe_filename(filename)
            except ValueError:
                pass
        return fallback

    def save(
        self,
        external_user_id: str,
        data: bytes,
        *,
        kind: str,
        filename: str | None = None,
        task_id: UUID | None = None,
    ) -> Asset:
        if not data:
            raise ValueError("Asset must not be empty")
        if len(data) > self.max_bytes:
            raise OverflowError("Asset exceeds the configured size limit")
        if kind not in {"input", "file", "output"}:
            raise ValueError("Invalid asset kind")
        if kind in {"input", "output"}:
            content_type, suffix = AssetStore.detect_image(data)
            safe_name = self._safe_filename(filename, f"asset{suffix}")
        else:
            content_type = "application/octet-stream"
            safe_name = self._safe_filename(filename, "download.bin")

        digest = hashlib.sha256(data).hexdigest()
        object_written = False
        object_key = ""
        existing_asset: Asset | None = None
        try:
            with transaction(self._factory()) as db:
                user_id = ensure_database_user(db, external_user_id)
                assets = AssetRepository(db)
                if kind == "output" and task_id is not None:
                    existing_asset = assets.find_output_by_task_hash(user_id, task_id, digest)
                    if existing_asset is not None:
                        return existing_asset

                asset_id = uuid4()
                object_key = asset_object_key(asset_id)
                expires_at = (
                    datetime.now(UTC) + timedelta(days=self.retention_days)
                    if self.retention_days is not None
                    else None
                )
                self.store.put(
                    object_key,
                    data,
                    content_type,
                    {"sha256": digest, "asset-id": str(asset_id)},
                )
                object_written = True
                return assets.create(
                    user_id,
                    object_key=object_key,
                    kind=kind,
                    filename=safe_name,
                    content_type=content_type,
                    size_bytes=len(data),
                    sha256=digest,
                    task_id=task_id,
                    expires_at=expires_at,
                )
        except Exception:
            if object_written:
                cleanup_orphan(self.store, object_key)
            raise

    def get_owned(self, external_user_id: str, asset_id: UUID) -> Asset | None:
        with self._factory()() as db:
            user_id = ensure_database_user(db, external_user_id)
            asset = AssetRepository(db).get_owned(user_id, asset_id)
            if asset is None or (asset.expires_at and asset.expires_at <= datetime.now(UTC)):
                return None
            return asset

    def open_owned(self, external_user_id: str, asset_id: UUID):
        asset = self.get_owned(external_user_id, asset_id)
        if asset is None:
            raise FileNotFoundError("Asset not found")
        try:
            return asset, self.store.get(asset.object_key)
        except ObjectNotFoundError:
            raise FileNotFoundError("Asset not found") from None

    def read_owned(self, external_user_id: str, asset_id: UUID) -> tuple[Asset, bytes]:
        asset, stream = self.open_owned(external_user_id, asset_id)
        try:
            chunks = bytearray()
            while chunk := stream.read(64 * 1024):
                chunks.extend(chunk)
                if len(chunks) > self.max_bytes:
                    raise ValueError("Stored asset exceeds the configured size limit")
            return asset, bytes(chunks)
        finally:
            stream.close()

    def list_owned(
        self,
        external_user_id: str,
        *,
        kind: str | None,
        limit: int,
        cursor: tuple[datetime, UUID] | None,
    ) -> list[Asset]:
        with self._factory()() as db:
            user_id = ensure_database_user(db, external_user_id)
            return AssetRepository(db).list_owned(user_id, kind=kind, limit=limit, cursor=cursor)

    def delete_owned(self, external_user_id: str, asset_id: UUID) -> bool:
        with transaction(self._factory()) as db:
            user_id = ensure_database_user(db, external_user_id)
            repository = AssetRepository(db)
            item = repository.get_owned(user_id, asset_id, include_deleted=True)
            if item is None:
                return False
            if item.deleted_at is None:
                item.deleted_at = datetime.now(UTC)
                OutboxRepository(db).enqueue(
                    event_type="asset.cleanup",
                    aggregate_type="asset",
                    aggregate_id=item.id,
                    payload={"asset_id": str(item.id)},
                    deduplication_key=f"asset:{item.id}:cleanup",
                )
            return True


def asset_payload(asset: Asset) -> dict:
    return {
        "id": str(asset.id),
        "kind": asset.kind,
        "filename": asset.filename,
        "content_type": asset.content_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256,
        "created_at": asset.created_at.isoformat(),
        "expires_at": asset.expires_at.isoformat() if asset.expires_at else None,
        "download_path": f"/api/assets/{asset.id}",
        "task_id": str(asset.task_id) if asset.task_id else None,
    }


def product_asset_reference(asset_id: str | UUID) -> str:
    return f"/api/assets/{asset_id}"


def parse_product_asset_reference(reference: str) -> UUID | None:
    prefix = "/api/assets/"
    if not isinstance(reference, str) or not reference.startswith(prefix):
        return None
    try:
        return UUID(reference[len(prefix) :])
    except ValueError:
        return None
