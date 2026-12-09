import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.routes import confirm_agent, feedback, router
from app.config import Settings
from app.schemas import AgentConfirmationRequest, AgentFeedbackRequest, AgentRequest
from app.security.checkpoints import checkpoint_config, checkpoint_thread_id
from app.security.principal import RequestPrincipal
from app.services.agent_graph import run_agent


class CapturingRegistry:
    def __init__(self):
        self.contexts = []

    async def invoke(self, name, arguments, context):
        self.contexts.append(context)
        return {"tool": name, "status": "success", "data": {}, "error": None}


def test_api_key_authenticates_tool_calls_as_server_derived_principal() -> None:
    settings = Settings(
        auth_mode="api_key",
        api_key_users={"alice-secret": "alice"},
    )
    app = FastAPI()
    app.state.settings = settings
    registry = CapturingRegistry()
    app.state.tool_registry = registry
    app.include_router(router)

    with TestClient(app) as client:
        assert client.post("/tools/invoke", json={"name": "memory.search"}).status_code == 401
        assert client.post("/agent/run", json={"message": "hello"}).status_code == 401
        assert client.post("/agent/stream", json={"message": "hello"}).status_code == 401
        assert (
            client.post(
                "/agent/confirm",
                json={"session_id": "s", "request_id": "r", "approved": True},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/agent/feedback",
                json={"session_id": "s", "request_id": "r", "feedback": "revise"},
            ).status_code
            == 401
        )
        assert client.get("/memory", params={"query": "style"}).status_code == 401
        assert client.request("DELETE", "/memory", json={"memory_id": "m"}).status_code == 401
        assert client.post("/memory/organize", json={}).status_code == 401
        assert (
            client.post(
                "/tools/invoke",
                headers={"Authorization": "Bearer wrong-key"},
                json={"name": "memory.search"},
            ).status_code
            == 401
        )
        response = client.post(
            "/tools/invoke",
            headers={"Authorization": "Bearer alice-secret"},
            json={"name": "memory.search", "arguments": {"user_id": "mallory"}},
        )

    assert response.status_code == 200
    assert registry.contexts[0].user_id == "alice"
    assert registry.contexts[0].request_id
    assert "alice-secret" not in response.text
    assert "alice-secret" not in repr(settings)


def test_api_key_mode_requires_a_server_key_mapping() -> None:
    with pytest.raises(ValueError, match="API_KEY_USERS"):
        Settings(_env_file=None, auth_mode="api_key", api_key_users={})


def test_disabled_auth_uses_configured_local_principal() -> None:
    app = FastAPI()
    app.state.settings = Settings(auth_mode="disabled", local_user_id="workstation-owner")
    registry = CapturingRegistry()
    app.state.tool_registry = registry
    app.include_router(router)

    with TestClient(app) as client:
        response = client.post("/tools/invoke", json={"name": "comfyui.list_workflows"})

    assert response.status_code == 200
    assert registry.contexts[0].user_id == "workstation-owner"


def test_checkpoint_threads_are_stable_but_separated_by_user() -> None:
    session_id = "shared-public-session"

    assert checkpoint_thread_id("alice", session_id) == checkpoint_thread_id("alice", session_id)
    assert checkpoint_thread_id("alice", session_id) != checkpoint_thread_id("bob", session_id)
    assert checkpoint_config("alice", session_id)["configurable"]["thread_id"] != session_id

    class CapturingGraph:
        def __init__(self):
            self.calls = []

        async def ainvoke(self, state, config):
            self.calls.append((state, config))
            return state

    graph = CapturingGraph()

    async def run():
        for user_id in ("alice", "bob"):
            await run_agent(
                graph,
                AgentRequest(message="hello", session_id=session_id),
                user_id=user_id,
                auth_mode="api_key",
            )

    asyncio.run(run())
    alice_state, alice_config = graph.calls[0]
    bob_state, bob_config = graph.calls[1]
    assert alice_state["session_id"] == bob_state["session_id"] == session_id
    assert alice_state["user_id"] == "alice"
    assert bob_state["user_id"] == "bob"
    assert alice_state["auth_mode"] == bob_state["auth_mode"] == "api_key"
    assert alice_config["configurable"]["thread_id"] != bob_config["configurable"]["thread_id"]


def test_confirm_and_feedback_cannot_resolve_another_users_checkpoint() -> None:
    alice_thread_id = checkpoint_thread_id("alice", "shared-session")

    class GraphStub:
        async def aget_state(self, config):
            thread_id = config["configurable"]["thread_id"]
            if thread_id == alice_thread_id:
                return SimpleNamespace(values={"user_id": "alice"}, next=())
            return None

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_graph=GraphStub())))

    async def run():
        with pytest.raises(HTTPException) as confirm_error:
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="shared-session", request_id="alice-request", approved=True
                ),
                request,
                RequestPrincipal("bob"),
            )
        with pytest.raises(HTTPException) as feedback_error:
            await feedback(
                AgentFeedbackRequest(
                    session_id="shared-session",
                    request_id="alice-request",
                    feedback="change the lighting",
                ),
                request,
                RequestPrincipal("bob"),
            )
        return confirm_error.value, feedback_error.value

    confirm_error, feedback_error = asyncio.run(run())
    assert confirm_error.status_code == 404
    assert feedback_error.status_code == 404
