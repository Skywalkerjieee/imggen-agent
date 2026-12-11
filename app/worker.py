"""Celery worker entry point for durable product Agent tasks."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from langgraph.types import Command
from sqlalchemy import select

from app.config import get_settings
from app.db.models import Asset, ConversationSession, Message, OutboxEvent, Task
from app.db.repositories import MessageRepository, TaskRepository, transaction
from app.security.checkpoints import checkpoint_config
from app.task_activity import (
    TRACEABLE_GRAPH_NODES,
    append_activity,
    make_activity,
)

logger = logging.getLogger(__name__)
settings = get_settings()
try:
    from celery import Celery
except ImportError as exc:
    raise RuntimeError("Install the p0 optional dependencies to run the task worker") from exc
celery_app = Celery("imggen-agent", broker=settings.p0_redis_url or None)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 3600},
)
STALE_AFTER = timedelta(minutes=2)


def _history_owner_uuid(user_id: str) -> UUID | None:
    """Return the database user ID when the principal uses UUID identifiers."""
    try:
        return UUID(user_id)
    except (TypeError, ValueError, AttributeError):
        return None


def _run_selector(coro):
    loop = asyncio.SelectorEventLoop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(None)


def _transition(repo, task, status, event_type, data=None):
    old = task.status
    task.status = status
    task.updated_at = datetime.now(UTC)
    repo.add_event(
        task.user_id,
        task.id,
        event_type=event_type,
        from_status=old,
        to_status=status,
        data=data or {},
    )


def _claim(factory, command_id: UUID, task_id: UUID, command_payload: dict):
    """Claim one persisted command; redeliveries cannot change its meaning."""
    with transaction(factory) as db:
        command = db.execute(
            select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
        ).scalar_one_or_none()
        if command is None or command.aggregate_id != task_id or command.payload != command_payload:
            return "invalid", None
        operation = command.payload.get("operation")
        if operation not in {"plan", "resume"} or command.payload.get("task_id") != str(task_id):
            return "invalid", None
        if command.worker_status in {"done", "failed"}:
            return "done", None
        task = db.execute(
            select(Task).where(Task.id == task_id).with_for_update()
        ).scalar_one_or_none()
        if task is None:
            command.worker_status = "done"
            command.worker_finished_at = datetime.now(UTC)
            return "done", None
        stale = (
            datetime.now(UTC)
            - (
                command.worker_started_at.replace(tzinfo=command.worker_started_at.tzinfo or UTC)
                if command.worker_started_at
                else datetime.min.replace(tzinfo=UTC)
            )
            > STALE_AFTER
        )
        repo = TaskRepository(db)
        if operation == "plan":
            if task.status == "accepted":
                _transition(repo, task, "planning", "planning_started")
            elif task.status == "planning" and command.worker_status == "running" and stale:
                task.updated_at = datetime.now(UTC)
                repo.add_event(
                    task.user_id,
                    task.id,
                    event_type="planning_recovered",
                    from_status="planning",
                    to_status="planning",
                )
            elif task.status == "planning":
                return "busy", None
            else:
                command.worker_status = "done"
                command.worker_finished_at = datetime.now(UTC)
                return "done", None
        elif operation == "resume" and task.status == "queued":
            _transition(repo, task, "running", "execution_started")
        elif (
            operation == "resume"
            and task.status == "running"
            and command.worker_status == "running"
            and stale
        ):
            command.worker_started_at = datetime.now(UTC)
            return "reconcile", {
                "session_id": task.session_id,
                "request_data": dict(task.request_data or {}),
                "result_data": dict(task.result_data or {}),
                "operation": operation,
                "approved": command.payload.get("approved") is True,
                "cancel_requested": task.cancel_requested,
            }
        elif operation == "resume" and task.status == "running":
            return "busy", None
        else:
            command.worker_status = "done"
            command.worker_finished_at = datetime.now(UTC)
            return "done", None
        if task.cancel_requested and operation == "plan":
            task.result_data = {
                **(task.result_data or {}),
                "message": "任务在计划阶段收到取消请求，未执行生成。",
                "cancelled_before_execution": True,
            }
            _transition(repo, task, "cancelled", "cancelled", {"phase": task.status})
            command.worker_status = "done"
            command.worker_finished_at = datetime.now(UTC)
            return "done", None
        command.worker_status = "running"
        command.worker_started_at = datetime.now(UTC)
        command.attempts += 1
        return "claimed", {
            "session_id": task.session_id,
            "request_data": dict(task.request_data or {}),
            "result_data": dict(task.result_data or {}),
            "operation": operation,
            "approved": command.payload.get("approved") is True,
            "cancel_requested": task.cancel_requested,
        }


def _heartbeat(factory, task_id: UUID, command_id: UUID):
    with factory() as db:
        db.execute(
            Task.__table__.update()
            .where(Task.id == task_id, Task.status.in_(("planning", "running")))
            .values(updated_at=datetime.now(UTC))
        )
        db.execute(
            OutboxEvent.__table__.update()
            .where(
                OutboxEvent.id == command_id,
                OutboxEvent.worker_status == "running",
            )
            .values(worker_started_at=datetime.now(UTC))
        )
        db.commit()


def _progress(
    factory,
    task_id: UUID,
    stage: str,
    *,
    phase: str,
    output: dict | None = None,
    intent: str | None = None,
):
    with transaction(factory) as db:
        task = db.execute(
            select(Task).where(Task.id == task_id).with_for_update()
        ).scalar_one_or_none()
        if task and task.status in {"planning", "running"}:
            result = dict(task.result_data or {})
            output = output if isinstance(output, dict) else {}
            resolved_intent = str(output.get("intent") or intent or result.get("intent") or "") or None
            activity = make_activity(stage, phase, output=output, intent=resolved_intent)
            append_activity(result, activity)
            result["stage"] = stage
            if stage == "classify_intent" and phase == "completed" and resolved_intent:
                result["intent"] = resolved_intent
                result["intent_classifier"] = output.get("intent_classifier")
                task.intent = resolved_intent[:64]
            if stage in {"plan_task", "review_task"} and phase == "completed":
                plan = output.get("plan")
                if isinstance(plan, dict):
                    result["plan"] = plan
                    task.workflow = str(plan.get("workflow") or task.workflow or "")[:160] or None
                if stage == "review_task":
                    result["plan_review"] = output.get("plan_review") or {}
                    result["planner_error"] = output.get("planner_error")
            generation = dict(result.get("image_generation") or {})
            if stage == "call_comfyui" and phase == "completed" and generation.get("status") == "running":
                generation["status"] = (
                    "failed" if output.get("status") == "failed" or output.get("error") else "completed"
                )
                generation["completed_at"] = activity["occurred_at"]
                result["image_generation"] = generation
            task.result_data = result
            task.updated_at = datetime.now(UTC)
            TaskRepository(db).add_event(
                task.user_id,
                task.id,
                event_type="progress",
                from_status=task.status,
                to_status=task.status,
                data={
                    "stage": stage,
                    "phase": phase,
                    "message": activity["message"],
                    **({"details": activity["details"]} if activity.get("details") else {}),
                    **({"intent": resolved_intent} if resolved_intent else {}),
                },
            )


def _finish(factory, command_id: UUID, task_id: UUID, state: dict, operation: str):
    status = {
        "awaiting_confirmation": "awaiting_confirmation",
        "cancelled": "cancelled",
        "completed": "succeeded",
        "failed": "failed",
    }.get(state.get("status"), "failed")
    plan = state.get("plan") if isinstance(state.get("plan"), dict) else {}
    result = {
        "agent_request_id": state.get("request_id"),
        "intent": state.get("intent"),
        "intent_classifier": state.get("intent_classifier"),
        "plan": plan,
        "plan_review": state.get("plan_review", {}),
        "planner_error": state.get("planner_error"),
        "message": state.get("response_message", ""),
        "output_images": state.get("output_images", []),
        "job_id": (state.get("tool_result") or {}).get("prompt_id"),
        "stage": "awaiting_confirmation" if status == "awaiting_confirmation" else status,
        "error": None,
    }
    if status == "failed":
        result["error"] = {
            "code": "agent_failed",
            "message": state.get("response_message") or "Agent task failed",
        }
    with transaction(factory) as db:
        command = db.execute(
            select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
        ).scalar_one_or_none()
        task = db.execute(
            select(Task).where(Task.id == task_id).with_for_update()
        ).scalar_one_or_none()
        if task is None or task.status != ("planning" if operation == "plan" else "running"):
            return
        if task.cancel_requested and operation == "plan" and status == "awaiting_confirmation":
            status = "cancelled"
            result["cancelled_before_execution"] = True
            result["message"] = "任务在计划阶段收到取消请求，未执行生成。"
        if task.cancel_requested:
            result["cancel_requested"] = True
        if status == "failed" and result.get("job_id"):
            result["recovery_required"] = True
            result["error"] = {
                "code": "comfyui_result_uncertain",
                "message": "ComfyUI accepted the prompt; its history is being reconciled.",
                "prompt_id": result["job_id"],
            }
        result["stage"] = status
        merged_result = {**(task.result_data or {}), **result}
        generation = dict(merged_result.get("image_generation") or {})
        if generation.get("status") == "running" and status in {
            "succeeded",
            "failed",
            "cancelled",
        }:
            generation["status"] = "completed" if status == "succeeded" else "failed"
            generation["completed_at"] = datetime.now(UTC).isoformat()
            merged_result["image_generation"] = generation
        task.result_data = merged_result
        task.intent = str(state.get("intent") or "")[:64] or None
        task.workflow = str(plan.get("workflow") or task.workflow or "")[:160] or None
        _transition(
            TaskRepository(db),
            task,
            status,
            "plan_ready" if status == "awaiting_confirmation" else status,
            {"intent": state.get("intent"), "workflow": plan.get("workflow")},
        )
        if command is not None:
            command.worker_status = "done"
            command.worker_finished_at = datetime.now(UTC)
        session = db.get(ConversationSession, task.session_id) if task.session_id else None
        if session is None:
            return
        session.updated_at = datetime.now(UTC)
        messages = list(
            db.scalars(
                select(Message).where(
                    Message.user_id == task.user_id,
                    Message.session_id == session.id,
                    Message.role == "assistant",
                )
            )
        )
        phase = "plan" if status == "awaiting_confirmation" else "result"
        if not any(
            m.message_metadata.get("task_id") == str(task.id)
            and m.message_metadata.get("phase") == phase
            for m in messages
        ):
            text = (
                "计划已生成，等待确认。"
                if phase == "plan"
                else str(result["message"] or "任务已完成")
            )
            MessageRepository(db).add(
                task.user_id,
                session.id,
                role="assistant",
                content=text,
                metadata={"task_id": str(task.id), "phase": phase},
            )


async def _invoke(app, graph, command_id: UUID, task_id: UUID, graph_input, config):
    async def heartbeat():
        while True:
            await asyncio.sleep(20)
            _heartbeat(app.state.db_session_factory, task_id, command_id)

    heartbeat_task = asyncio.create_task(heartbeat())
    observed_intent: str | None = None
    try:
        async for event in graph.astream_events(graph_input, config=config, version="v2"):
            stage = event.get("metadata", {}).get("langgraph_node")
            if stage not in TRACEABLE_GRAPH_NODES:
                continue
            event_name = event.get("name")
            if event_name and event_name != stage:
                continue
            if event.get("event") == "on_chain_start":
                _progress(
                    app.state.db_session_factory,
                    task_id,
                    stage,
                    phase="started",
                    intent=observed_intent,
                )
            elif event.get("event") == "on_chain_end":
                output = event.get("data", {}).get("output")
                output = output if isinstance(output, dict) else {}
                if stage == "classify_intent" and output.get("intent"):
                    observed_intent = str(output["intent"])
                _progress(
                    app.state.db_session_factory,
                    task_id,
                    stage,
                    phase="completed",
                    output=output,
                    intent=observed_intent,
                )
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass
    snapshot = await graph.aget_state(config)
    return dict(snapshot.values) if snapshot and snapshot.values else {}


async def _reconcile_execution(app, factory, command_id: UUID, task_id: UUID, snapshot: dict):
    prompt_id = (snapshot.get("result_data") or {}).get("comfy_prompt_id")
    history = None
    reconcile_error = None
    if prompt_id:
        try:
            history = await app.state.comfyui.get_history(prompt_id)
        except (httpx.HTTPError, OSError, TypeError, ValueError) as exc:
            reconcile_error = type(exc).__name__
    success = False
    output_images: list[str] = []
    known_failure = False
    if history is not None:
        status = history.get("status", {})
        completed = isinstance(status, dict) and status.get("completed") is True
        success = completed and status.get("status_str") == "success"
        known_failure = completed and not success
        if success:
            try:
                output_images = app.state.comfyui.output_images(history)
                output_images = await app.state.comfyui.persist_output_images(
                    output_images,
                    snapshot["request_data"]["agent_user_id"],
                    str(task_id),
                )
            except (httpx.HTTPError, OSError, RuntimeError, TypeError, ValueError) as exc:
                success = False
                known_failure = False
                reconcile_error = type(exc).__name__
    with transaction(factory) as db:
        command = db.execute(
            select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
        ).scalar_one_or_none()
        task = db.execute(
            select(Task).where(Task.id == task_id).with_for_update()
        ).scalar_one_or_none()
        if task is None or task.status != "running":
            if command is not None:
                command.worker_status = "done"
                command.worker_finished_at = datetime.now(UTC)
            return
        result = dict(task.result_data or {})
        if success:
            final_status = "succeeded"
            result.update(
                {
                    "job_id": prompt_id,
                    "output_images": output_images,
                    "recovery_required": False,
                    "message": "任务已从 ComfyUI 历史记录恢复。",
                    "stage": None,
                    "error": None,
                }
            )
            event_type = "reconciled_succeeded"
        elif known_failure:
            final_status = "failed"
            result.update(
                {
                    "job_id": prompt_id,
                    "recovery_required": False,
                    "message": "ComfyUI 历史记录显示任务执行失败。",
                    "error": {
                        "code": "comfyui_execution_failed",
                        "message": "ComfyUI reported a failed execution.",
                    },
                }
            )
            event_type = "reconciled_failed"
        else:
            final_status = "failed"
            result.update(
                {
                    "recovery_required": True,
                    "message": "执行结果尚不能从 ComfyUI 历史记录确认；系统没有重新提交生成。",
                    "error": {
                        "code": "comfyui_reconciliation_required",
                        "message": "Check ComfyUI history before starting a replacement task.",
                        "prompt_id": prompt_id,
                        "lookup_error": reconcile_error,
                    },
                }
            )
            event_type = "reconciliation_required"
        generation = dict(result.get("image_generation") or {})
        if prompt_id:
            generation.update(
                {
                    "status": "completed" if success else "failed",
                    "prompt_id": prompt_id,
                    "completed_at": datetime.now(UTC).isoformat(),
                }
            )
            result["image_generation"] = generation
            append_activity(
                result,
                make_activity(
                    "call_comfyui",
                    "completed",
                    output={"status": "completed" if success else "failed"},
                    intent=str(result.get("intent") or task.intent or "") or None,
                ),
            )
        task.result_data = result
        _transition(
            TaskRepository(db),
            task,
            final_status,
            event_type,
            {
                "prompt_id": prompt_id,
                "cancel_requested": task.cancel_requested,
            },
        )
        session = db.get(ConversationSession, task.session_id) if task.session_id else None
        if session is not None:
            session.updated_at = datetime.now(UTC)
            MessageRepository(db).add(
                task.user_id,
                session.id,
                role="assistant",
                content=result["message"],
                metadata={"task_id": str(task.id), "phase": "result"},
            )
        if command is not None:
            command.worker_status = "done" if success or known_failure else "failed"
            command.worker_finished_at = datetime.now(UTC)


async def process_task(command_id: UUID, task_id: UUID, command_payload: dict):
    from app.main import create_app
    from app.schemas import AgentRequest

    settings = get_settings()
    if settings.checkpoint_backend != "postgres":
        raise RuntimeError("CHECKPOINT_BACKEND=postgres is required by the task worker")
    app = create_app(settings)

    async def persist_prompt_id(prompt_id: str):
        with transaction(app.state.db_session_factory) as db:
            current = db.execute(
                select(Task).where(Task.id == task_id).with_for_update()
            ).scalar_one_or_none()
            if current is None:
                raise RuntimeError("Task disappeared after ComfyUI accepted the prompt")
            result = dict(current.result_data or {})
            prompt_ids = list(result.get("comfy_prompt_ids", []))
            if prompt_id not in prompt_ids:
                prompt_ids.append(prompt_id)
            result["comfy_prompt_ids"] = prompt_ids
            result["comfy_prompt_id"] = prompt_id
            result["stage"] = "call_comfyui"
            result["image_generation"] = {
                "status": "running",
                "prompt_id": prompt_id,
                "started_at": datetime.now(UTC).isoformat(),
            }
            activity = make_activity(
                "comfyui_submitted",
                "completed",
                intent=str(result.get("intent") or current.intent or "") or None,
            )
            append_activity(result, activity)
            current.result_data = result
            current.updated_at = datetime.now(UTC)
            TaskRepository(db).add_event(
                current.user_id,
                current.id,
                event_type="comfyui_submitted",
                from_status=current.status,
                to_status=current.status,
                data={"prompt_id": prompt_id, "message": activity["message"]},
            )

    app.state.comfyui.prompt_submitted_callback = persist_prompt_id
    async with app.router.lifespan_context(app):
        factory = app.state.db_session_factory
        disposition, task = _claim(factory, command_id, task_id, command_payload)
        if disposition == "reconcile" and task is not None:
            await _reconcile_execution(app, factory, command_id, task_id, task)
            return "done"
        if disposition != "claimed":
            return disposition
        operation = task["operation"]
        data = task["request_data"]
        agent_user_id, session_id = data["agent_user_id"], str(task["session_id"])
        config = checkpoint_config(agent_user_id, session_id)
        graph = app.state.graph_for_user(agent_user_id)
        recovered_state = None
        if operation == "plan":
            from app.api.routes import _prepare_turn
            from app.services.agent_graph import new_request_diagnostics

            request = AgentRequest(
                message=data["message"],
                workflow=data.get("workflow"),
                input_images=[
                    f"/api/assets/{asset_id}" for asset_id in data.get("input_asset_ids", [])
                ],
                session_id=session_id,
                require_confirmation=data.get("require_confirmation", True),
            )
            request, revision = await _prepare_turn(graph, request, agent_user_id)
            # Owner scoping keeps other users' history out of memory extraction.
            # Local development principals (for example, "local-user") have no
            # UUID-backed message owner, so continue without cross-session history.
            prior_messages = []
            history_owner_id = _history_owner_uuid(agent_user_id)
            if history_owner_id is not None:
                with factory() as db:
                    prior_messages = MessageRepository(db).list_recent_user_history(
                        history_owner_id,
                        exclude_session_id=UUID(session_id),
                    )
            request_id = data["agent_request_id"]
            graph_input = {
                "request_id": request_id,
                "session_id": session_id,
                "product_task_id": str(task_id),
                "user_id": agent_user_id,
                "auth_mode": data.get("auth_mode", "disabled"),
                "roles": data.get("roles", []),
                "request": request.model_dump(),
                "memory_source_history": [
                    {"role": item.role, "content": item.content}
                    for item in prior_messages
                ],
                "revision_context": revision,
                "diagnostics": new_request_diagnostics(request_id, session_id),
            }
            checkpoint = await graph.aget_state(config)
            checkpoint_values = checkpoint.values if checkpoint else {}
            if (
                checkpoint_values.get("request_id") == request_id
                and checkpoint_values.get("user_id") == agent_user_id
            ):
                if checkpoint_values.get("status") == "awaiting_confirmation":
                    recovered_state = dict(checkpoint_values)
                else:
                    graph_input = None
        else:
            request_id = (task["result_data"] or {}).get("agent_request_id")
            approved = task["approved"] and not task["cancel_requested"]
            with transaction(factory) as db:
                current_task = db.execute(
                    select(Task).where(Task.id == task_id).with_for_update()
                ).scalar_one_or_none()
                current_command = db.execute(
                    select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
                ).scalar_one_or_none()
                if (
                    current_task is None
                    or current_command is None
                    or current_command.worker_status != "running"
                    or current_task.status != "running"
                ):
                    return "done"
                approved = approved and not current_task.cancel_requested
            snapshot = await graph.aget_state(config)
            current = snapshot.values if snapshot else {}
            if (
                not current
                or current.get("request_id") != request_id
                or current.get("user_id") != agent_user_id
                or current.get("status") != "awaiting_confirmation"
                or "approval_gate" not in snapshot.next
            ):
                raise RuntimeError("The pending Agent checkpoint could not be verified")
            # Cancellation may arrive while the checkpoint is being read. Check again
            # at the handoff to LangGraph so a late approval cannot pass the gate.
            with transaction(factory) as db:
                current_task = db.execute(
                    select(Task).where(Task.id == task_id).with_for_update()
                ).scalar_one_or_none()
                current_command = db.execute(
                    select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
                ).scalar_one_or_none()
                if (
                    current_task is None
                    or current_command is None
                    or current_command.worker_status != "running"
                    or current_task.status != "running"
                ):
                    return "done"
                approved = approved and not current_task.cancel_requested
            graph_input = Command(resume={"approved": approved})
        if recovered_state is not None:
            state = recovered_state
        else:
            try:
                state = await _invoke(app, graph, command_id, task_id, graph_input, config)
            except Exception:
                if operation != "resume":
                    raise
                with factory() as db:
                    failed_task = db.get(Task, task_id)
                    if failed_task is None:
                        return "done"
                    recovery_snapshot = {
                        "request_data": dict(failed_task.request_data or {}),
                        "result_data": dict(failed_task.result_data or {}),
                    }
                await _reconcile_execution(app, factory, command_id, task_id, recovery_snapshot)
                return "done"
        if (
            operation == "resume"
            and state.get("status") == "failed"
            and ((state.get("tool_result") or {}).get("prompt_id"))
        ):
            with factory() as db:
                failed_task = db.get(Task, task_id)
                if failed_task is None:
                    return "done"
                recovery_snapshot = {
                    "request_data": dict(failed_task.request_data or {}),
                    "result_data": dict(failed_task.result_data or {}),
                }
            await _reconcile_execution(app, factory, command_id, task_id, recovery_snapshot)
        else:
            _finish(factory, command_id, task_id, state, operation)
    return "done"


@celery_app.task(bind=True, name="app.worker.execute_task", max_retries=None)
def execute_task(self, command_id: str, task_id: str, command_payload: dict):
    try:
        result = _run_selector(process_task(UUID(command_id), UUID(task_id), command_payload))
    except Exception as exc:
        logger.exception("Agent task worker failed task_id=%s", task_id)
        _mark_error(UUID(command_id), UUID(task_id), exc)
        return
    if result == "busy":
        raise self.retry(countdown=30)


@celery_app.task(name="app.worker.cleanup_asset", max_retries=None)
def cleanup_asset(event_id: str, asset_id: str):
    from app.config import get_settings
    from app.db.session import create_database_engine, create_session_factory
    from app.object_store import build_object_store

    settings = get_settings()
    if not settings.p0_database_url:
        raise RuntimeError("P0_DATABASE_URL is required for asset cleanup")
    engine = create_database_engine(settings.p0_database_url)
    try:
        factory = create_session_factory(engine)
        event_uuid, asset_uuid = UUID(event_id), UUID(asset_id)
        with transaction(factory) as db:
            event = db.execute(
                select(OutboxEvent).where(OutboxEvent.id == event_uuid).with_for_update()
            ).scalar_one_or_none()
            asset = db.execute(
                select(Asset).where(Asset.id == asset_uuid).with_for_update()
            ).scalar_one_or_none()
            if (
                event is None
                or event.event_type != "asset.cleanup"
                or event.aggregate_id != asset_uuid
            ):
                return "invalid"
            if event.worker_status == "done":
                return "done"
            if asset is None or asset.deleted_at is None:
                event.worker_status = "done"
                event.worker_finished_at = datetime.now(UTC)
                return "done"
            object_key = asset.object_key
            event.worker_status = "running"
            event.worker_started_at = datetime.now(UTC)

        try:
            store = build_object_store(settings)
            if store is None:
                raise RuntimeError("Object storage is unavailable")
            store.delete(object_key)
        except Exception as exc:  # noqa: BLE001
            with transaction(factory) as db:
                event = db.get(OutboxEvent, event_uuid)
                if event is not None:
                    event.status = "pending"
                    event.worker_status = "failed"
                    event.attempts += 1
                    event.available_at = datetime.now(UTC) + timedelta(
                        seconds=min(3600, 2 ** min(event.attempts, 10))
                    )
                    event.last_error = type(exc).__name__[:200]
            logger.warning(
                "Asset cleanup deferred event_id=%s error=%s", event_id, type(exc).__name__
            )
            return "retry"

        with transaction(factory) as db:
            event = db.get(OutboxEvent, event_uuid)
            asset = db.get(Asset, asset_uuid)
            if event is not None:
                event.worker_status = "done"
                event.worker_finished_at = datetime.now(UTC)
                event.last_error = None
            if asset is not None and asset.deleted_at is not None:
                asset.object_key = f"deleted/{asset.id}"
                asset.filename = None
                asset.content_type = "application/octet-stream"
                asset.size_bytes = 0
                asset.sha256 = "0" * 64
        return "done"
    finally:
        engine.dispose()


def _mark_error(command_id: UUID, task_id: UUID, error: Exception):
    from app.db.session import create_database_engine, create_session_factory

    settings = get_settings()
    if not settings.p0_database_url:
        return
    engine = create_database_engine(settings.p0_database_url)
    try:
        factory = create_session_factory(engine)
        with transaction(factory) as db:
            command = db.execute(
                select(OutboxEvent).where(OutboxEvent.id == command_id).with_for_update()
            ).scalar_one_or_none()
            task = db.execute(
                select(Task).where(Task.id == task_id).with_for_update()
            ).scalar_one_or_none()
            if task is None or task.status not in {"accepted", "planning", "queued", "running"}:
                return
            uncertain = task.status == "running"
            task.result_data = {
                **(task.result_data or {}),
                "recovery_required": uncertain,
                "error": {
                    "code": "worker_execution_uncertain" if uncertain else "worker_failed",
                    "message": "Check ComfyUI history before retrying."
                    if uncertain
                    else "Task planning failed.",
                    "type": type(error).__name__,
                },
            }
            _transition(
                TaskRepository(db),
                task,
                "failed",
                "recovery_required" if uncertain else "failed",
                {"error_type": type(error).__name__},
            )
            if command is not None:
                command.worker_status = "failed"
                command.worker_finished_at = datetime.now(UTC)
    finally:
        engine.dispose()
