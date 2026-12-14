"""Authenticated product APIs for private file assets and memory records."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.api.product_routes import _database_factory, _ensure_user
from app.db.identity import AccountUnavailableError
from app.db.repositories import MemoryRepository, transaction
from app.memory.models import MemoryItem
from app.memory.store import _memory_point_id
from app.object_store import ObjectStoreUnavailableError
from app.product_assets import ProductAssetService, asset_payload
from app.security.principal import RequestPrincipal, get_request_principal

router = APIRouter(prefix="/api", tags=["assets-and-memories"])
logger = logging.getLogger(__name__)


class MemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemoryCreate(MemoryRequest):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=10000)
    text: str | None = Field(default=None, min_length=1, max_length=10000)

    @model_validator(mode="after")
    def normalize_text(self) -> MemoryCreate:
        self.title = self.title.strip() if self.title else None
        self.content = (self.content or self.text or "").strip()
        if not self.content:
            raise ValueError("Memory content must not be blank")
        self.title = self.title or self.content[:60]
        return self


class MemoryUpdate(MemoryRequest):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=10000)
    text: str | None = Field(default=None, min_length=1, max_length=10000)
    enabled: StrictBool | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> MemoryUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one memory field must be provided")
        for field in ("title", "content", "text"):
            if field in self.model_fields_set:
                value = getattr(self, field)
                if value is None or not value.strip():
                    raise ValueError(f"Memory {field} must not be blank")
                setattr(self, field, value.strip())
        if "enabled" in self.model_fields_set and self.enabled is None:
            raise ValueError("Memory enabled must not be null")
        return self


class MemoryEnabledUpdate(MemoryRequest):
    enabled: StrictBool


def _memory_response(record) -> dict:
    metadata = record.memory_metadata or {}
    return {
        "id": str(record.id),
        "kind": record.memory_type,
        "title": record.title or record.canonical_text[:60],
        "content": record.canonical_text,
        "text": record.canonical_text,
        "metadata": metadata.get("source_metadata", {}),
        "enabled": bool(metadata.get("enabled", True)),
        "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
    }


async def _sync_memory_projection(request: Request, record, external_user_id: str) -> None:
    projection = getattr(request.app.state, "memory_projection_store", None)
    if projection is None:
        return
    metadata = record.memory_metadata or {}
    item = MemoryItem(
        id=str(record.id),
        text=record.canonical_text,
        memory_type="semantic",
        user_id=external_user_id,
        enabled=bool(metadata.get("enabled", True)),
        metadata={**metadata.get("source_metadata", {}), "title": record.title},
        created_at=record.created_at or datetime.now(UTC),
    )
    try:
        upsert_exact = getattr(projection, "upsert_exact", None)
        if upsert_exact is not None:
            await upsert_exact(item)
        else:
            await projection.add(item)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Memory projection write deferred error=%s", type(exc).__name__)


def _asset_service(request: Request) -> ProductAssetService:
    service = getattr(request.app.state, "product_asset_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Product asset storage is unavailable")
    return service


def _encode_cursor(created_at: datetime, item_id: UUID) -> str:
    raw = json.dumps(
        {"created_at": created_at.isoformat(), "id": str(item_id)}, separators=(",", ":")
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(value: str | None) -> tuple[datetime, UUID] | None:
    if value is None:
        return None
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw)
        created_at = datetime.fromisoformat(payload["created_at"])
        item_id = UUID(payload["id"])
        if created_at.tzinfo is None:
            raise ValueError
        return created_at, item_id
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid cursor") from None


@router.post("/assets", status_code=201)
async def upload_asset(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    file: Annotated[UploadFile, File()],
    kind: Annotated[str, Form()] = "input",
):
    if kind not in {"input", "file"}:
        raise HTTPException(status_code=422, detail="kind must be input or file")
    service = _asset_service(request)
    chunks = bytearray()
    while True:
        chunk = await file.read(min(64 * 1024, service.max_bytes + 1 - len(chunks)))
        if not chunk:
            break
        chunks.extend(chunk)
        if len(chunks) > service.max_bytes:
            raise HTTPException(status_code=413, detail="Asset exceeds the configured size limit")
    if not chunks:
        raise HTTPException(status_code=422, detail="Asset must not be empty")
    try:
        asset = service.save(principal.user_id, bytes(chunks), kind=kind, filename=file.filename)
    except OverflowError:
        raise HTTPException(
            status_code=413, detail="Asset exceeds the configured size limit"
        ) from None
    except ObjectStoreUnavailableError:
        raise HTTPException(status_code=503, detail="Asset storage is unavailable") from None
    except AccountUnavailableError:
        raise HTTPException(status_code=403, detail="Account is unavailable") from None
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from None
    return {"asset": asset_payload(asset)}


@router.get("/assets")
def list_assets(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    response: Response,
    kind: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
):
    if kind is not None and kind not in {"input", "output", "file"}:
        raise HTTPException(status_code=422, detail="Invalid asset kind")
    try:
        assets = _asset_service(request).list_owned(
            principal.user_id,
            kind=kind,
            limit=limit + 1,
            cursor=_decode_cursor(cursor),
        )
    except AccountUnavailableError:
        raise HTTPException(status_code=403, detail="Account is unavailable") from None
    has_more = len(assets) > limit
    assets = assets[:limit]
    next_cursor = _encode_cursor(assets[-1].created_at, assets[-1].id) if has_more else None
    if next_cursor:
        response.headers["X-Next-Cursor"] = next_cursor
    return {"assets": [asset_payload(item) for item in assets], "next_cursor": next_cursor}


@router.get("/assets/{asset_id}")
def get_asset(
    asset_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    try:
        asset, stream = _asset_service(request).open_owned(principal.user_id, asset_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Asset was not found") from None
    except ObjectStoreUnavailableError:
        raise HTTPException(status_code=503, detail="Asset storage is unavailable") from None
    except AccountUnavailableError:
        raise HTTPException(status_code=403, detail="Account is unavailable") from None

    def body():
        try:
            while chunk := stream.read(64 * 1024):
                yield chunk
        finally:
            stream.close()

    filename = asset.filename or str(asset.id)
    disposition = "attachment" if asset.kind == "file" else "inline"
    return StreamingResponse(
        body(),
        media_type=asset.content_type,
        headers={
            "Content-Length": str(asset.size_bytes),
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/assets/{asset_id}", status_code=204)
def delete_asset(
    asset_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    try:
        deleted = _asset_service(request).delete_owned(principal.user_id, asset_id)
    except AccountUnavailableError:
        raise HTTPException(status_code=403, detail="Account is unavailable") from None
    if not deleted:
        raise HTTPException(status_code=404, detail="Asset was not found")
    return Response(status_code=204)


@router.get("/memories")
def list_memories(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    response: Response,
    query: str | None = Query(default=None, max_length=500),
    kind: str | None = Query(default=None),
    cursor: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
):
    if kind is not None and kind not in {"preference", "episodic", "perceptual"}:
        raise HTTPException(status_code=422, detail="Invalid memory kind")
    factory = _database_factory(request)
    decoded = _decode_cursor(cursor)
    with factory() as db:
        user_id = _ensure_user(db, principal)
        items = MemoryRepository(db).search_owned(
            user_id,
            query=query,
            memory_type=kind,
            limit=limit + 1,
            cursor=decoded,
        )
        has_more = len(items) > limit
        items = items[:limit]
        next_cursor = _encode_cursor(items[-1].updated_at, items[-1].id) if has_more else None
        if next_cursor:
            response.headers["X-Next-Cursor"] = next_cursor
        return {
            "memories": [_memory_response(item) for item in items],
            "next_cursor": next_cursor,
        }


@router.post("/memories", status_code=201)
async def create_memory(
    body: MemoryCreate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    memory_id = uuid4()
    point_id = UUID(_memory_point_id(principal.user_id, str(memory_id)))
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        record = MemoryRepository(db).create(
            user_id,
            memory_id=memory_id,
            memory_type="preference",
            title=body.title,
            canonical_text=body.content,
            metadata={"enabled": True, "source_metadata": {"source": "user", "title": body.title}},
            qdrant_point_id=point_id,
        )
    await _sync_memory_projection(request, record, principal.user_id)
    return {"memory": _memory_response(record)}


@router.patch("/memories/enabled")
async def set_all_memories_enabled(
    body: MemoryEnabledUpdate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = MemoryRepository(db)
        records = repository.list_owned(user_id, memory_type="preference", limit=100000)
        for record in records:
            metadata = dict(record.memory_metadata or {})
            metadata["enabled"] = body.enabled
            record.memory_metadata = metadata
            record.updated_at = datetime.now(UTC)
        memory_ids = [str(record.id) for record in records]
    projection = getattr(request.app.state, "memory_projection_store", None)
    if projection is not None and records:
        try:
            set_enabled = getattr(projection, "set_enabled", None)
            if set_enabled is not None:
                await set_enabled(
                    memory_ids=memory_ids,
                    user_id=principal.user_id,
                    enabled=body.enabled,
                )
            else:
                for record in records:
                    await _sync_memory_projection(request, record, principal.user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Memory projection status update deferred error=%s", type(exc).__name__)
    return {"updated": len(memory_ids), "enabled": body.enabled}


@router.patch("/memories/{memory_id}")
async def update_memory(
    memory_id: UUID,
    body: MemoryUpdate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        record = MemoryRepository(db).get_owned(user_id, memory_id)
        if record is None or record.memory_type != "preference":
            raise HTTPException(status_code=404, detail="Memory was not found")
        if "title" in body.model_fields_set:
            record.title = body.title
        if "content" in body.model_fields_set or "text" in body.model_fields_set:
            record.canonical_text = body.content or body.text
        if "enabled" in body.model_fields_set:
            metadata = dict(record.memory_metadata or {})
            metadata["enabled"] = body.enabled
            record.memory_metadata = metadata
        record.updated_at = datetime.now(UTC)
    await _sync_memory_projection(request, record, principal.user_id)
    return {"memory": _memory_response(record)}


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_memory(
    memory_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        if not MemoryRepository(db).delete_owned(user_id, memory_id):
            raise HTTPException(status_code=404, detail="Memory was not found")
    projection = getattr(request.app.state, "memory_projection_store", None)
    if projection is not None:
        try:
            await projection.delete(memory_id=str(memory_id), user_id=principal.user_id)
        except Exception:  # noqa: BLE001
            logger.warning("Memory projection delete failed; a rebuild will remove stale points")
    return Response(status_code=204)
