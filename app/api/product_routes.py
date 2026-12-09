"""PostgreSQL-backed session and task APIs used by the web product."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import func, select

from app.db.identity import database_user_id, ensure_database_user
from app.db.models import Asset, ConversationSession, Task, TaskEvent, Workspace
from app.db.repositories import (
    AssetRepository,
    MessageRepository,
    OutboxRepository,
    SessionRepository,
    TaskRepository,
    WorkspaceRepository,
    transaction,
)
from app.security.principal import RequestPrincipal, get_request_principal
from app.task_activity import append_activity, make_activity

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["product-api"])


class ProductRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionCreate(ProductRequest):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    workspace_id: UUID | None = None

    @model_validator(mode="after")
    def normalize_title(self) -> SessionCreate:
        if self.title is not None:
            self.title = self.title.strip()
            if not self.title:
                raise ValueError("title must not be blank")
        return self


class WorkspaceCreate(ProductRequest):
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def normalize_name(self) -> WorkspaceCreate:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        return self


class WorkspaceRename(WorkspaceCreate):
    pass


class WorkspaceMerge(ProductRequest):
    target_workspace_id: UUID


class WorkspaceSplit(WorkspaceCreate):
    session_ids: list[UUID] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_sessions(self) -> WorkspaceSplit:
        if len(set(self.session_ids)) != len(self.session_ids):
            raise ValueError("session_ids must be unique")
        return self


class SessionUpdate(ProductRequest):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    archived: StrictBool | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> SessionUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one session field must be provided")
        if "title" in self.model_fields_set:
            if self.title is None:
                raise ValueError("title must not be null")
            self.title = self.title.strip()
            if not self.title:
                raise ValueError("title must not be blank")
        if "archived" in self.model_fields_set and self.archived is None:
            raise ValueError("archived must not be null")
        return self


class TurnOptions(ProductRequest):
    require_confirmation: StrictBool = True


class TurnCreate(ProductRequest):
    message: str = Field(min_length=1, max_length=20_000)
    workflow: str | None = Field(default=None, max_length=160)
    input_asset_ids: list[str] = Field(default_factory=list, max_length=3)
    options: TurnOptions = Field(default_factory=TurnOptions)

    @model_validator(mode="after")
    def normalize_message(self) -> TurnCreate:
        self.message = self.message.strip()
        if not self.message:
            raise ValueError("message must not be blank")
        return self


class TaskDecision(ProductRequest):
    approved: StrictBool


def _database_factory(request: Request):
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail="Product APIs require P0_DATABASE_URL and an upgraded database",
        )
    return factory


def _database_user_id(principal: RequestPrincipal) -> UUID:
    return database_user_id(principal.user_id)


def _ensure_user(db, principal: RequestPrincipal) -> UUID:
    try:
        return ensure_database_user(db, principal.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


def _is_available_image_reference(asset: Asset | None, *, now: datetime) -> bool:
    return (
        asset is not None
        and asset.kind in {"input", "output"}
        and (asset.expires_at is None or asset.expires_at > now)
    )


def _session_payload(item: ConversationSession, latest_task: Task | None = None) -> dict[str, Any]:
    status = latest_task.status if latest_task else "succeeded"
    state = "running" if status in {"accepted", "planning", "queued", "running"} else status
    return {
        "id": str(item.id),
        "title": item.title or "新任务",
        "workspace_id": str(item.workspace_id),
        "archived": item.status == "archived",
        "status": state,
        "updated_at": item.updated_at.isoformat(),
        "image_count": 0,
        "recent_task": _task_payload(latest_task) if latest_task else None,
    }


def _workspace_payload(item: Workspace) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "name": item.name,
        "is_default": item.is_default,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def _set_initial_session_title(session: ConversationSession, message: str) -> None:
    if not session.title and not session.title_is_manual:
        session.title = message[:100]


def _task_plan_lines(result: dict[str, Any]) -> list[str]:
    plan = result.get("plan") if isinstance(result.get("plan"), dict) else {}
    lines = []
    for label, key in (("意图", "intent"), ("工作流", "workflow"), ("提示词", "prompt")):
        value = plan.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}：{value.strip()[:1200]}")
    negative = plan.get("negative_prompt")
    if isinstance(negative, str) and negative.strip():
        lines.append(f"负向提示词：{negative.strip()[:600]}")
    return lines


def _task_payload(item: Task) -> dict[str, Any]:
    request_data = item.request_data or {}
    result_data = item.result_data or {}
    state = item.status
    stage = result_data.get("stage") or {
        "accepted": "已接收",
        "planning": "正在制定计划",
        "awaiting_confirmation": "等待确认",
        "queued": "等待执行",
        "running": "正在执行",
        "succeeded": "已完成",
        "failed": "执行失败",
        "cancelled": "已取消",
    }.get(state, state)
    progress = {
        "accepted": 5,
        "planning": 20,
        "awaiting_confirmation": 35,
        "queued": 40,
        "running": 65,
        "succeeded": 100,
        "failed": 100,
        "cancelled": 100,
    }.get(state, 0)
    plan = result_data.get("plan")
    error = result_data.get("error")
    return {
        "id": str(item.id),
        "session_id": str(item.session_id) if item.session_id else "",
        "state": state,
        "stage": stage,
        "progress": progress,
        "prompt": request_data.get("message", ""),
        "workflow": (plan or {}).get("workflow") if isinstance(plan, dict) else item.workflow,
        "created_at": item.created_at.isoformat(),
        "plan": _task_plan_lines(result_data),
        "intent": result_data.get("intent") or item.intent,
        "activity": result_data.get("activity", []),
        "plan_review": result_data.get("plan_review", {}),
        "image_generation": (
            result_data.get("image_generation")
            if isinstance(result_data.get("image_generation"), dict)
            else None
        ),
        "result": {
            "message": result_data.get("message"),
            "output_images": result_data.get("output_images", []),
            "job_id": result_data.get("job_id"),
        },
        "error": error,
        "cancel_requested": item.cancel_requested,
        "cancel_status": (
            "pending"
            if item.cancel_requested and state in {"accepted", "planning", "queued", "running"}
            else "reconciliation_required"
            if item.cancel_requested and result_data.get("recovery_required")
            else "completed"
            if item.cancel_requested and state == "cancelled"
            else "too_late"
            if item.cancel_requested and state in {"succeeded", "failed"}
            else None
        ),
    }


def _event_payload(event) -> dict[str, Any]:
    return {
        "event_id": str(event.id),
        "task_id": str(event.task_id),
        "event_type": event.event_type,
        "state": event.to_status,
        "occurred_at": event.created_at.isoformat(),
        "data": event.event_data,
    }


def _encode_session_cursor(item: ConversationSession) -> str:
    raw = json.dumps(
        {"updated_at": item.updated_at.isoformat(), "id": str(item.id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_session_cursor(value: str | None) -> tuple[datetime, UUID] | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 512:
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        decoded = json.loads(raw)
        updated_at = datetime.fromisoformat(decoded["updated_at"])
        session_id = UUID(decoded["id"])
        if updated_at.tzinfo is None:
            raise ValueError
        return updated_at, session_id
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid session cursor") from None


def _set_task_status(repo: TaskRepository, item: Task, status: str, event_type: str, data=None):
    previous = item.status
    item.status = status
    item.updated_at = datetime.now(UTC)
    repo.add_event(
        item.user_id,
        item.id,
        event_type=event_type,
        from_status=previous,
        to_status=status,
        data=data or {},
    )


def _enqueue_command(db, task: Task, operation: str, *, approved: bool | None = None) -> None:
    payload: dict[str, Any] = {"task_id": str(task.id), "operation": operation}
    if approved is not None:
        payload["approved"] = approved
    OutboxRepository(db).enqueue(
        event_type=f"agent.task.{operation}",
        aggregate_type="task",
        aggregate_id=task.id,
        payload=payload,
        deduplication_key=f"task:{task.id}:{operation}",
    )


def _ensure_workspace_name_available(
    db, user_id: UUID, name: str, *, except_id: UUID | None = None
) -> None:
    query = select(Workspace.id).where(Workspace.user_id == user_id, Workspace.name == name)
    if except_id is not None:
        query = query.where(Workspace.id != except_id)
    if db.scalar(query) is not None:
        raise HTTPException(status_code=409, detail="A workspace with this name already exists")


@router.get("/workspaces")
def list_workspaces(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = WorkspaceRepository(db)
        repository.ensure_default(user_id)
        return [_workspace_payload(item) for item in repository.list_owned(user_id)]


@router.post("/workspaces", status_code=201)
def create_workspace(
    body: WorkspaceCreate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        _ensure_workspace_name_available(db, user_id, body.name)
        item = WorkspaceRepository(db).create(user_id, body.name)
        payload = _workspace_payload(item)
    return payload


@router.patch("/workspaces/{workspace_id}")
def rename_workspace(
    workspace_id: UUID,
    body: WorkspaceRename,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = WorkspaceRepository(db)
        item = repository.get_owned(user_id, workspace_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        _ensure_workspace_name_available(db, user_id, body.name, except_id=workspace_id)
        repository.rename(user_id, workspace_id, body.name)
        payload = _workspace_payload(item)
    return payload


@router.delete("/workspaces/{workspace_id}")
def delete_workspace(
    workspace_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = WorkspaceRepository(db)
        source = repository.get_owned(user_id, workspace_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        if source.is_default:
            raise HTTPException(status_code=409, detail="The default workspace cannot be deleted")
        target = repository.ensure_default(user_id)
        moved_count = repository.move_sessions(user_id, source.id, target.id)
        db.delete(source)
    return {"deleted_workspace_id": str(workspace_id), "moved_session_count": moved_count}


@router.post("/workspaces/{workspace_id}/merge")
def merge_workspace(
    workspace_id: UUID,
    body: WorkspaceMerge,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    if workspace_id == body.target_workspace_id:
        raise HTTPException(status_code=422, detail="A workspace cannot be merged into itself")
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = WorkspaceRepository(db)
        source = repository.get_owned(user_id, workspace_id)
        target = repository.get_owned(user_id, body.target_workspace_id)
        if source is None or target is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        if source.is_default:
            raise HTTPException(status_code=409, detail="The default workspace cannot be merged away")
        moved_count = repository.move_sessions(user_id, source.id, target.id)
        db.delete(source)
    return {
        "source_workspace_id": str(workspace_id),
        "target_workspace_id": str(body.target_workspace_id),
        "moved_session_count": moved_count,
    }


@router.post("/workspaces/{workspace_id}/split", status_code=201)
def split_workspace(
    workspace_id: UUID,
    body: WorkspaceSplit,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = WorkspaceRepository(db)
        source = repository.get_owned(user_id, workspace_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        _ensure_workspace_name_available(db, user_id, body.name)
        target = repository.create(user_id, body.name)
        moved_count = repository.move_sessions(user_id, source.id, target.id, body.session_ids)
        if moved_count != len(body.session_ids):
            raise HTTPException(
                status_code=404,
                detail="One or more conversations were not found in this workspace",
            )
        payload = _workspace_payload(target)
        payload["moved_session_count"] = moved_count
    return payload


@router.get("/sessions")
def list_sessions(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    response: Response,
    limit: int = 20,
    cursor: str | None = None,
    status: Literal["active", "archived", "all"] = "all",
    workspace_id: UUID | None = None,
):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        workspaces = WorkspaceRepository(db)
        workspaces.ensure_default(user_id)
        if workspace_id is not None and workspaces.get_owned(user_id, workspace_id) is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        sessions = SessionRepository(db).list_owned(
            user_id,
            limit=limit + 1,
            cursor=_decode_session_cursor(cursor),
            status=None if status == "all" else status,
            workspace_id=workspace_id,
        )
        has_more = len(sessions) > limit
        sessions = sessions[:limit]
        result = []
        for item in sessions:
            latest = db.execute(
                select(Task)
                .where(Task.user_id == user_id, Task.session_id == item.id)
                .order_by(Task.created_at.desc(), Task.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            result.append(_session_payload(item, latest))
        if has_more and sessions:
            response.headers["X-Next-Cursor"] = _encode_session_cursor(sessions[-1])
        return result


@router.post("/sessions", status_code=201)
def create_session(
    body: SessionCreate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        workspaces = WorkspaceRepository(db)
        workspace = (
            workspaces.get_owned(user_id, body.workspace_id)
            if body.workspace_id is not None
            else workspaces.ensure_default(user_id)
        )
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace was not found")
        item = SessionRepository(db).create(
            user_id, title=body.title, workspace_id=workspace.id
        )
        payload = _session_payload(item)
    return payload


@router.patch("/sessions/{session_id}")
def update_session(
    session_id: UUID,
    body: SessionUpdate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        repository = SessionRepository(db)
        item = repository.get_owned(user_id, session_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Session was not found")
        if "title" in body.model_fields_set:
            repository.update_title(user_id, session_id, body.title or "")
        if "archived" in body.model_fields_set:
            repository.set_archived(user_id, session_id, body.archived is True)
        payload = _session_payload(item)
    return payload


@router.get("/sessions/{session_id}")
def get_session(
    session_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with factory() as db:
        user_id = _ensure_user(db, principal)
        item = SessionRepository(db).get_owned(user_id, session_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Session was not found")
        messages = MessageRepository(db).list_owned(user_id, item.id)
        tasks = list(
            db.scalars(
                select(Task)
                .where(Task.user_id == user_id, Task.session_id == item.id)
                .order_by(Task.created_at, Task.id)
            )
        )
        latest = tasks[-1] if tasks else None
        payload = _session_payload(item, latest)
        payload["messages"] = [
            {
                "id": str(message.id),
                "role": message.role,
                "content": message.content,
                "metadata": message.message_metadata,
                "created_at": message.created_at.isoformat(),
            }
            for message in messages
        ]
        payload["tasks"] = [_task_payload(task) for task in tasks]
        return payload


@router.post("/sessions/{session_id}/turns", status_code=202)
def submit_turn(
    session_id: UUID,
    body: TurnCreate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    settings = request.app.state.settings
    if settings.checkpoint_backend != "postgres":
        raise HTTPException(
            status_code=503,
            detail="Task submission requires CHECKPOINT_BACKEND=postgres",
        )
    if not settings.p0_redis_url:
        raise HTTPException(
            status_code=503,
            detail="Task submission requires P0_REDIS_URL and a running worker",
        )
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 160:
            raise HTTPException(status_code=422, detail="Invalid Idempotency-Key")
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        session = SessionRepository(db).get_owned(user_id, session_id)
        if session is None or session.status != "active":
            raise HTTPException(status_code=404, detail="Session was not found")
        input_assets: list[dict[str, str]] = []
        for raw_asset_id in body.input_asset_ids:
            try:
                asset_id = UUID(raw_asset_id)
            except ValueError:
                raise HTTPException(status_code=422, detail="Invalid input asset ID") from None
            asset = AssetRepository(db).get_owned(user_id, asset_id)
            if not _is_available_image_reference(asset, now=datetime.now(UTC)):
                raise HTTPException(status_code=404, detail="Input asset was not found")
            input_assets.append(
                {
                    "id": str(asset.id),
                    "name": asset.filename or str(asset.id),
                    "download_path": f"/api/assets/{asset.id}",
                }
            )
        if idempotency_key:
            db.execute(
                select(
                    func.pg_advisory_xact_lock(
                        func.hashtextextended(f"{user_id}:{idempotency_key}", 0)
                    )
                )
            )
            existing = TaskRepository(db).get_by_idempotency(user_id, idempotency_key)
            if existing is not None:
                comparable = {
                    "message": body.message,
                    "workflow": body.workflow,
                    "input_asset_ids": body.input_asset_ids,
                    "require_confirmation": body.options.require_confirmation,
                }
                saved = existing.request_data.get("input")
                if saved != comparable or existing.session_id != session.id:
                    raise HTTPException(status_code=409, detail="Idempotency-Key payload conflict")
                return {"task": _task_payload(existing)}

        available = set(request.app.state.comfyui.workflow_loader.names())
        if body.workflow and body.workflow not in available:
            raise HTTPException(status_code=422, detail="Workflow is not available")
        request_id = str(uuid4())
        input_data = {
            "message": body.message,
            "workflow": body.workflow,
            "input_asset_ids": body.input_asset_ids,
            "require_confirmation": body.options.require_confirmation,
        }
        task = TaskRepository(db).create(
            user_id,
            session_id=session.id,
            request_data={
                "input": input_data,
                "message": body.message,
                "workflow": body.workflow,
                "input_asset_ids": body.input_asset_ids,
                "require_confirmation": body.options.require_confirmation,
                "agent_request_id": request_id,
                "agent_user_id": principal.user_id,
                "auth_mode": principal.auth_mode,
                "roles": sorted(principal.roles),
            },
            idempotency_key=idempotency_key,
            workflow=body.workflow,
            status="accepted",
        )
        accepted_activity = make_activity("request_received", "completed")
        task.result_data = {
            "stage": "request_received",
            "activity": [accepted_activity],
        }
        MessageRepository(db).add(
            user_id,
            session.id,
            role="user",
            content=body.message,
            metadata={"task_id": str(task.id), "input_assets": input_assets},
        )
        _set_initial_session_title(session, body.message)
        session.updated_at = datetime.now(UTC)
        tasks = TaskRepository(db)
        tasks.add_event(user_id, task.id, event_type="accepted", to_status="accepted")
        _enqueue_command(db, task, "plan")
        payload = _task_payload(task)
    return {"task": payload}


@router.get("/tasks/{task_id}")
def get_task(
    task_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with factory() as db:
        user_id = _ensure_user(db, principal)
        item = TaskRepository(db).get_owned(user_id, task_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Task was not found")
        return {"task": _task_payload(item)}


@router.post("/tasks/{task_id}/confirm", status_code=202)
def confirm_task(
    task_id: UUID,
    body: TaskDecision,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        tasks = TaskRepository(db)
        item = tasks.get_owned_for_update(user_id, task_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Task was not found")
        if item.cancel_requested:
            raise HTTPException(
                status_code=409, detail="Task cancellation has already been requested"
            )
        if item.approval_decision is body.approved and item.status in {
            "queued",
            "running",
            "succeeded",
            "failed",
            "cancelled",
        }:
            return {"task": _task_payload(item)}
        if item.approval_decision is not None and item.approval_decision is not body.approved:
            raise HTTPException(
                status_code=409, detail="A different plan decision was already recorded"
            )
        if item.status != "awaiting_confirmation":
            raise HTTPException(status_code=409, detail="Task is not awaiting confirmation")
        item.approval_decision = body.approved
        result_data = dict(item.result_data or {})
        append_activity(
            result_data,
            make_activity(
                "confirmation_received",
                "completed",
                output={"approved": body.approved},
                intent=str(result_data.get("intent") or item.intent or "") or None,
            ),
        )
        result_data["stage"] = "confirmation_received"
        item.result_data = result_data
        _set_task_status(
            tasks,
            item,
            "queued",
            "confirmation_received",
            {"approved": body.approved},
        )
        _enqueue_command(db, item, "resume", approved=body.approved)
        payload = _task_payload(item)
    return {"task": payload}


@router.post("/tasks/{task_id}/cancel", status_code=202)
def cancel_task(
    task_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
):
    factory = _database_factory(request)
    with transaction(factory) as db:
        user_id = _ensure_user(db, principal)
        tasks = TaskRepository(db)
        item = tasks.get_owned_for_update(user_id, task_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Task was not found")
        if item.cancel_requested:
            payload = _task_payload(item)
            return {"task": payload}
        item.cancel_requested = True
        item.cancel_requested_at = datetime.now(UTC)
        if item.status == "accepted":
            _set_task_status(tasks, item, "cancelled", "cancelled")
        elif item.status == "awaiting_confirmation":
            item.approval_decision = False
            _set_task_status(tasks, item, "queued", "cancellation_requested")
            _enqueue_command(db, item, "resume", approved=False)
        elif item.status == "queued":
            item.approval_decision = False
            _set_task_status(
                tasks, item, "queued", "cancellation_requested", {"phase": "before_worker_start"}
            )
        elif item.status == "planning":
            _set_task_status(
                tasks, item, "planning", "cancellation_requested", {"phase": "planning"}
            )
        elif item.status == "running":
            _set_task_status(
                tasks, item, "running", "cancellation_requested", {"phase": "execution"}
            )
        else:
            raise HTTPException(status_code=409, detail="Task is already in a terminal state")
        payload = _task_payload(item)
    return {"task": payload}


@router.get("/tasks/{task_id}/events")
async def task_events(
    task_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
):
    factory = _database_factory(request)
    user_id = _database_user_id(principal)
    cursor_id: UUID | None = None
    if last_event_id:
        try:
            cursor_id = UUID(last_event_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Last-Event-ID") from None
    with factory() as db:
        task = TaskRepository(db).get_owned(user_id, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task was not found")
        if cursor_id is not None:
            event_anchor = db.execute(
                select(TaskEvent.id).where(
                    TaskEvent.id == cursor_id,
                    TaskEvent.task_id == task_id,
                    TaskEvent.user_id == user_id,
                )
            ).scalar_one_or_none()
            if event_anchor is None:
                raise HTTPException(status_code=404, detail="Event was not found")
            events = TaskRepository(db).list_events(user_id, task_id, after_id=cursor_id)
        else:
            events = TaskRepository(db).list_events(user_id, task_id)
        initial = [_event_payload(event) for event in events]

    async def stream():
        last_seen = cursor_id
        for item in initial:
            last_seen = UUID(item["event_id"])
            yield f"id: {item['event_id']}\nevent: {item['event_type']}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
        last_heartbeat = asyncio.get_running_loop().time()
        while not await request.is_disconnected():
            with factory() as db:
                current = TaskRepository(db).get_owned(user_id, task_id)
                if current is None:
                    return
                new_events = (
                    TaskRepository(db).list_events(user_id, task_id, after_id=last_seen, limit=100)
                    if last_seen
                    else []
                )
                terminal = current.status in {"succeeded", "failed", "cancelled"}
                for event in new_events:
                    data = _event_payload(event)
                    last_seen = event.id
                    yield f"id: {event.id}\nevent: {event.event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if terminal and not new_events:
                    return
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= 15:
                yield ": keep-alive\n\n"
                last_heartbeat = now
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
