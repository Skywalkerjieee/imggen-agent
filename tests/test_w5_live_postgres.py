from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.api.product_routes import (
    TaskDecision,
    _task_payload,
    cancel_task,
    confirm_task,
    list_sessions,
)
from app.config import Settings
from app.db.models import Asset, ConversationSession, OutboxEvent, Task, User, Workspace
from app.db.repositories import TaskRepository, WorkspaceRepository, transaction
from app.db.session import create_database_engine, create_session_factory
from app.main import create_app
from app.security.principal import RequestPrincipal
from app.task_queue import dispatch_outbox_batch
from app.worker import _claim, _reconcile_execution

POSTGRES_REQUIRED = pytest.mark.skipif(
    os.getenv("W5_POSTGRES_INTEGRATION") != "1" or not os.getenv("P0_DATABASE_URL"),
    reason="Set W5_POSTGRES_INTEGRATION=1 and P0_DATABASE_URL to run W5 PostgreSQL checks",
)


def _factory():
    engine = create_database_engine(os.environ["P0_DATABASE_URL"])
    return engine, create_session_factory(engine)


def _cleanup_user(factory, user_id):
    with factory() as db:
        task_ids = select(Task.id).where(Task.user_id == user_id)
        db.execute(delete(OutboxEvent).where(OutboxEvent.aggregate_id.in_(task_ids)))
        db.execute(delete(Asset).where(Asset.user_id == user_id))
        db.execute(delete(Task).where(Task.user_id == user_id))
        db.execute(delete(ConversationSession).where(ConversationSession.user_id == user_id))
        db.execute(delete(Workspace).where(Workspace.user_id == user_id))
        db.execute(delete(User).where(User.id == user_id))
        db.commit()


def _seed(factory, *, status="awaiting_confirmation", approval=None, enqueue_resume=False):
    user_id, session_id, task_id = uuid4(), uuid4(), uuid4()
    with transaction(factory) as db:
        db.add(User(id=user_id, display_name="W5 integration"))
        db.flush()
        workspace = WorkspaceRepository(db).ensure_default(user_id)
        db.add(
            ConversationSession(
                id=session_id,
                user_id=user_id,
                workspace_id=workspace.id,
                title="W5 integration",
            )
        )
        task = Task(
            id=task_id,
            user_id=user_id,
            session_id=session_id,
            status=status,
            approval_decision=approval,
            request_data={
                "message": "integration probe",
                "input": {"message": "integration probe"},
            },
            result_data={},
        )
        db.add(task)
        db.flush()
        if enqueue_resume:
            db.add(
                OutboxEvent(
                    event_type="agent.task.resume",
                    aggregate_type="task",
                    aggregate_id=task_id,
                    deduplication_key=f"task:{task_id}:resume",
                    payload={
                        "task_id": str(task_id),
                        "operation": "resume",
                        "approved": approval is True,
                    },
                )
            )
    principal = RequestPrincipal(user_id=str(user_id), auth_mode="api_key")
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(db_session_factory=factory))
    )
    return user_id, session_id, task_id, principal, request


def test_worker_imports_without_redis_configuration() -> None:
    environment = dict(os.environ)
    environment["P0_REDIS_URL"] = ""
    environment["P0_DATABASE_URL"] = ""
    environment["CHECKPOINT_BACKEND"] = "sqlite"
    environment["AUTH_MODE"] = "disabled"
    completed = subprocess.run(
        [sys.executable, "-c", "import app.worker"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


@POSTGRES_REQUIRED
def test_duplicate_confirm_and_cancel_race_create_one_resume_command() -> None:
    engine, factory = _factory()
    user_id = None
    try:
        user_id, _, task_id, principal, request = _seed(factory)

        def approve():
            return confirm_task(task_id, TaskDecision(approved=True), request, principal)

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: approve(), range(2)))
        assert replies[0]["task"]["id"] == replies[1]["task"]["id"]
        with factory() as db:
            commands = list(
                db.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_id == task_id,
                        OutboxEvent.deduplication_key == f"task:{task_id}:resume",
                    )
                )
            )
        assert len(commands) == 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            repeat = pool.submit(approve)
            cancellation = pool.submit(cancel_task, task_id, request, principal)
            assert cancellation.result()["task"]["id"] == str(task_id)
            try:
                assert repeat.result()["task"]["id"] == str(task_id)
            except HTTPException as exc:
                # 取消先拿到行锁时，重复确认必须被明确拒绝。
                assert exc.status_code == 409
                assert exc.detail == "Task cancellation has already been requested"
        with pytest.raises(HTTPException) as conflict:
            approve()
        assert conflict.value.status_code == 409
        with factory() as db:
            task = db.get(Task, task_id)
            count = db.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(
                    OutboxEvent.aggregate_id == task_id,
                    OutboxEvent.deduplication_key == f"task:{task_id}:resume",
                )
            )
            assert task.cancel_requested is True
            assert task.status in {"queued", "running"}
            assert count == 1
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_cancel_records_each_phase_without_claiming_running_work_stopped() -> None:
    engine, factory = _factory()
    user_ids = []
    try:
        cases = [
            ("accepted", None, False),
            ("planning", None, False),
            ("awaiting_confirmation", None, False),
            ("queued", True, True),
            ("running", True, True),
        ]
        results = []
        for status, approval, with_command in cases:
            user_id, _, task_id, principal, request = _seed(
                factory, status=status, approval=approval, enqueue_resume=with_command
            )
            user_ids.append(user_id)
            response = cancel_task(task_id, request, principal)["task"]
            results.append(response)
            assert response["cancel_requested"] is True
        assert results[0]["state"] == "cancelled"
        assert results[1]["state"] == "planning"
        assert results[1]["cancel_status"] == "pending"
        assert results[2]["state"] == "queued"
        assert results[3]["state"] == "queued"
        assert results[4]["state"] == "running"
        assert results[4]["cancel_status"] == "pending"
    finally:
        for user_id in user_ids:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_terminal_task_replays_same_decision_and_rejects_conflicting_decision() -> None:
    engine, factory = _factory()
    user_id = None
    try:
        user_id, _, task_id, principal, request = _seed(factory, status="succeeded", approval=True)
        same = confirm_task(task_id, TaskDecision(approved=True), request, principal)
        assert same["task"]["state"] == "succeeded"
        with pytest.raises(HTTPException) as error:
            confirm_task(task_id, TaskDecision(approved=False), request, principal)
        assert error.value.status_code == 409
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_session_cursor_paginates_in_stable_owner_scoped_order() -> None:
    engine, factory = _factory()
    user_id = None
    try:
        user_id, session_id, _, principal, request = _seed(factory)
        now = datetime.now(UTC)
        extra_ids = [uuid4(), uuid4()]
        with transaction(factory) as db:
            base = db.get(ConversationSession, session_id)
            base.updated_at = now
            db.add_all(
                [
                    ConversationSession(
                        id=extra_ids[0],
                        user_id=user_id,
                        workspace_id=base.workspace_id,
                        title="older 1",
                        updated_at=now.replace(microsecond=0),
                    ),
                    ConversationSession(
                        id=extra_ids[1],
                        user_id=user_id,
                        workspace_id=base.workspace_id,
                        title="older 2",
                        updated_at=now.replace(microsecond=0),
                    ),
                ]
            )
        first_response = Response()
        first = list_sessions(request, principal, first_response, limit=2)
        assert len(first) == 2
        cursor = first_response.headers["X-Next-Cursor"]
        next_response = Response()
        second = list_sessions(request, principal, next_response, limit=2, cursor=cursor)
        assert len(second) == 1
        assert not next_response.headers.get("X-Next-Cursor")
        assert len({item["id"] for item in first + second}) == 3
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_duplicate_worker_delivery_claims_the_persisted_command_once() -> None:
    engine, factory = _factory()
    user_id = None
    try:
        user_id, _, task_id, _, _ = _seed(factory, status="accepted")
        command_id = uuid4()
        command_payload = {"task_id": str(task_id), "operation": "plan"}
        with transaction(factory) as db:
            db.add(
                OutboxEvent(
                    id=command_id,
                    event_type="agent.task.plan",
                    aggregate_type="task",
                    aggregate_id=task_id,
                    deduplication_key=f"task:{task_id}:plan",
                    payload=command_payload,
                    status="published",
                )
            )
        first, command = _claim(factory, command_id, task_id, command_payload)
        second, _ = _claim(factory, command_id, task_id, command_payload)
        assert first == "claimed"
        assert second == "busy"
        assert command["operation"] == "plan"
        with transaction(factory) as db:
            event = db.get(OutboxEvent, command_id)
            event.worker_status = "done"
            event.worker_finished_at = datetime.now(UTC)
        duplicate, _ = _claim(factory, command_id, task_id, command_payload)
        assert duplicate == "done"
        invalid, _ = _claim(
            factory, command_id, task_id, {**command_payload, "operation": "resume"}
        )
        assert invalid == "invalid"
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_cancel_during_execution_reconciles_comfyui_history_without_resubmitting() -> None:
    import asyncio

    engine, factory = _factory()
    user_id = None

    class ComfyUIHistory:
        def __init__(self, history):
            self.history = history
            self.lookups = []
            self.submissions = 0

        async def get_history(self, prompt_id):
            self.lookups.append(prompt_id)
            return self.history

        def output_images(self, _history):
            return ["asset://w5-recovered-result"]

        async def persist_output_images(self, image_urls, owner, task):
            assert (owner, task) == (str(user_id), str(task_id))
            return image_urls

        async def submit(self, *_args, **_kwargs):
            self.submissions += 1
            raise AssertionError("reconciliation must never resubmit generation")

    try:
        user_id, _, task_id, principal, request = _seed(
            factory, status="running", approval=True, enqueue_resume=True
        )
        prompt_id = f"prompt-{uuid4()}"
        with transaction(factory) as db:
            task = db.get(Task, task_id)
            task.request_data = {**task.request_data, "agent_user_id": str(user_id)}
            task.result_data = {"comfy_prompt_id": prompt_id}
            command = db.execute(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == task_id)
            ).scalar_one()
            command.worker_status = "running"
        pending = cancel_task(task_id, request, principal)["task"]
        assert pending["state"] == "running"
        assert pending["cancel_status"] == "pending"

        comfyui = ComfyUIHistory({"status": {"completed": True, "status_str": "success"}})
        app = SimpleNamespace(state=SimpleNamespace(comfyui=comfyui))
        snapshot = {
            "request_data": {"agent_user_id": str(user_id)},
            "result_data": {"comfy_prompt_id": prompt_id},
        }
        asyncio.run(_reconcile_execution(app, factory, command.id, task_id, snapshot))

        with factory() as db:
            task = db.get(Task, task_id)
            command = db.get(OutboxEvent, command.id)
            final = _task_payload(task)
            assert final["state"] == "succeeded"
            assert final["cancel_requested"] is True
            assert final["cancel_status"] == "too_late"
            assert final["result"]["output_images"] == ["asset://w5-recovered-result"]
            assert command.worker_status == "done"
        assert comfyui.lookups == [prompt_id]
        assert comfyui.submissions == 0
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_missing_comfyui_history_requires_reconciliation_and_never_resubmits() -> None:
    import asyncio

    engine, factory = _factory()
    user_id = None

    class MissingHistory:
        submissions = 0

        async def get_history(self, _prompt_id):
            return None

        async def submit(self, *_args, **_kwargs):
            self.submissions += 1
            raise AssertionError("unknown ComfyUI outcome must not be resubmitted")

    try:
        user_id, _, task_id, _, _ = _seed(
            factory, status="running", approval=True, enqueue_resume=True
        )
        prompt_id = f"prompt-{uuid4()}"
        with transaction(factory) as db:
            task = db.get(Task, task_id)
            task.request_data = {**task.request_data, "agent_user_id": str(user_id)}
            task.result_data = {"comfy_prompt_id": prompt_id}
            command = db.execute(
                select(OutboxEvent).where(OutboxEvent.aggregate_id == task_id)
            ).scalar_one()
            command.worker_status = "running"
        comfyui = MissingHistory()
        app = SimpleNamespace(state=SimpleNamespace(comfyui=comfyui))
        snapshot = {
            "request_data": {"agent_user_id": str(user_id)},
            "result_data": {"comfy_prompt_id": prompt_id},
        }
        asyncio.run(_reconcile_execution(app, factory, command.id, task_id, snapshot))

        with factory() as db:
            task = db.get(Task, task_id)
            command = db.get(OutboxEvent, command.id)
            final = _task_payload(task)
            assert final["state"] == "failed"
            assert final["error"]["code"] == "comfyui_reconciliation_required"
            assert final["result"]["job_id"] is None
            assert task.result_data["recovery_required"] is True
            assert command.worker_status == "failed"
        assert comfyui.submissions == 0
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_outbox_dispatch_forwards_stable_command_id_and_explicit_operation() -> None:
    engine, factory = _factory()
    user_id = None

    class Broker:
        def __init__(self):
            self.calls = []

        def send_task(self, name, *, args, task_id):
            self.calls.append((name, args, task_id))

    broker = Broker()
    try:
        user_id, _, task_id, _, _ = _seed(factory, status="queued", approval=True)
        command_id = uuid4()
        payload = {"task_id": str(task_id), "operation": "resume", "approved": True}
        with transaction(factory) as db:
            db.add(
                OutboxEvent(
                    id=command_id,
                    event_type="agent.task.resume",
                    aggregate_type="task",
                    aggregate_id=task_id,
                    deduplication_key=f"task:{task_id}:resume",
                    payload=payload,
                )
            )
        assert dispatch_outbox_batch(factory, broker, event_ids={command_id}) == 1
        name, args, stable_id = broker.calls[0]
        assert name == "app.worker.execute_task"
        assert args == [str(command_id), str(task_id), payload]
        assert stable_id == str(command_id)
    finally:
        if user_id:
            _cleanup_user(factory, user_id)
        engine.dispose()


@POSTGRES_REQUIRED
def test_postgres_checkpoint_survives_reopen_and_resumes_approval() -> None:
    from typing import TypedDict

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    from app.security.checkpoints import checkpoint_config, postgres_checkpoint_connection_string
    from app.uvicorn_loop import selector_event_loop

    class ApprovalState(TypedDict, total=False):
        marker: str
        approved: bool

    def approval_gate(state: ApprovalState):
        decision = interrupt({"marker": state["marker"]})
        return {"approved": decision["approved"]}

    builder = StateGraph(ApprovalState)
    builder.add_node("approval_gate", approval_gate)
    builder.add_edge(START, "approval_gate")
    builder.add_edge("approval_gate", END)
    marker = f"w5-checkpoint-{uuid4()}"
    config = checkpoint_config(f"w5-user-{uuid4()}", f"w5-session-{uuid4()}")
    connection_string = postgres_checkpoint_connection_string(os.environ["P0_DATABASE_URL"])

    async def run_checkpoint_cycle():
        async with AsyncPostgresSaver.from_conn_string(connection_string) as saver:
            await saver.setup()
            graph = builder.compile(checkpointer=saver)
            first = await graph.ainvoke({"marker": marker}, config=config)
            assert first["marker"] == marker
            interrupted = await graph.aget_state(config)
            assert interrupted.next == ("approval_gate",)
            assert interrupted.values["marker"] == marker

        async with AsyncPostgresSaver.from_conn_string(connection_string) as saver:
            await saver.setup()
            graph = builder.compile(checkpointer=saver)
            reopened = await graph.aget_state(config)
            assert reopened.values["marker"] == marker
            assert reopened.next == ("approval_gate",)
            resumed = await graph.ainvoke(Command(resume={"approved": True}), config=config)
            assert resumed["approved"] is True
            await saver.adelete_thread(config["configurable"]["thread_id"])

    loop = selector_event_loop()
    try:
        loop.run_until_complete(run_checkpoint_cycle())
    finally:
        loop.close()


@POSTGRES_REQUIRED
def test_session_and_event_replay_are_scoped_to_the_signed_in_user(tmp_path) -> None:
    """两位用户分别恢复终态任务，事件游标只能用于所属任务。"""
    engine, factory = _factory()
    users = {}
    try:
        for _ in range(2):
            owner, session, task, _, _ = _seed(factory, status="succeeded")
            key = uuid4().hex
            users[key] = (owner, session, task)
        events = {}
        for owner, _, task in users.values():
            # 分开提交，事件按数据库时间排序，不依赖随机 UUID 的大小。
            for status in ("running", "succeeded"):
                with transaction(factory) as db:
                    event = TaskRepository(db).add_event(
                        owner, task, event_type=status, to_status=status
                    )
                    events[task, status] = str(event.id)

        app = create_app(Settings(
            _env_file=None,
            auth_mode="api_key",
            api_key_users={key: str(row[0]) for key, row in users.items()},
            checkpoint_backend="memory",
            memory_backend="in_memory",
            p0_database_url=os.environ["P0_DATABASE_URL"],
            asset_root_dir=tmp_path,
        ))
        with TestClient(app) as client:
            for key, (_, session, task) in users.items():
                _, other_session, other = next(row for row in users.values() if row[2] != task)
                headers = {"Authorization": f"Bearer {key}"}
                own = client.get(f"/api/sessions/{session}", headers=headers)
                assert own.status_code == 200
                assert own.json()["id"] == str(session)
                for path in (f"sessions/{other_session}", f"tasks/{other}", f"tasks/{other}/events"):
                    assert client.get(f"/api/{path}", headers=headers).status_code == 404
                path = f"/api/tasks/{task}/events"
                stream = client.get(path, headers=headers)
                assert stream.headers["content-type"].startswith("text/event-stream")
                first, last = (events[task, state] for state in ("running", "succeeded"))
                assert [line for line in stream.text.splitlines() if line.startswith("id:")] == [
                    f"id: {first}", f"id: {last}"
                ]
                replay = client.get(path, headers={**headers, "Last-Event-ID": first})
                assert replay.status_code == 200
                assert first not in replay.text and replay.text.count(f"id: {last}") == 1
                foreign = {**headers, "Last-Event-ID": events[other, "running"]}
                assert client.get(path, headers=foreign).status_code == 404
    finally:
        for owner, _, _ in users.values():
            _cleanup_user(factory, owner)
        engine.dispose()


@POSTGRES_REQUIRED
def test_w5_migration_columns_are_present_after_alembic_upgrade() -> None:
    from sqlalchemy import inspect

    engine, _ = _factory()
    try:
        with engine.connect() as connection:
            inspector = inspect(connection)
            task_columns = {column["name"] for column in inspector.get_columns("tasks")}
            outbox_columns = {column["name"] for column in inspector.get_columns("outbox_events")}
            assert {"approval_decision", "cancel_requested", "cancel_requested_at"} <= task_columns
            assert {"worker_status", "worker_started_at", "worker_finished_at"} <= outbox_columns
            assert (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                == ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
            )
    finally:
        engine.dispose()
