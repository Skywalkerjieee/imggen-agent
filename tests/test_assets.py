import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import fake_app
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.routes import confirm_agent, router
from app.assets import AssetStore, FileAssetStore
from app.config import Settings
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentConfirmationRequest
from app.security.principal import RequestPrincipal
from app.tools.builtin import build_tool_registry
from app.tools.comfyui import ComfyUITool
from app.tools.registry import ToolInvocationContext
from app.tools.workflow_loader import WorkflowLoader

PNG_BYTES = b"\x89PNG\r\n\x1a\nsmall-test-image"


def test_asset_store_uses_private_owner_namespaces_and_validates_references(tmp_path: Path) -> None:
    store = AssetStore(tmp_path, max_bytes=128)
    alice = store.save("alice-private-name", PNG_BYTES)
    assert store.read("alice-private-name", alice.reference) == (PNG_BYTES, "image/png")
    assert "alice-private-name" not in str(alice.path)
    with pytest.raises(FileNotFoundError):
        store.resolve("bob", alice.reference)
    with pytest.raises(ValueError, match="Only PNG"):
        store.save("alice-private-name", b"not-an-image")
    with pytest.raises(ValueError, match="exceeds"):
        store.save("alice-private-name", PNG_BYTES * 20)
    with pytest.raises(FileNotFoundError):
        store.resolve("alice-private-name", "/assets/inputs/../../outside")


def test_asset_http_routes_require_auth_and_enforce_owner(tmp_path: Path) -> None:
    app = FastAPI()
    app.state.settings = Settings(
        auth_mode="api_key",
        api_key_users={"alice-key": "alice", "bob-key": "bob"},
    )
    app.state.asset_store = AssetStore(tmp_path, max_bytes=128)
    app.state.file_asset_store = FileAssetStore(tmp_path, max_bytes=128)
    app.state.agent_graph = object()
    app.state.graph_for_user = lambda _user_id: app.state.agent_graph
    app.include_router(router)
    alice_headers = {"Authorization": "Bearer alice-key"}
    bob_headers = {"Authorization": "Bearer bob-key"}

    with TestClient(app) as client:
        assert client.post("/assets", content=PNG_BYTES).status_code == 401
        assert client.post("/files", content=b"unauthenticated").status_code == 401
        upload = client.post("/assets", headers=alice_headers, content=PNG_BYTES)
        assert upload.status_code == 200
        reference = upload.json()["reference"]
        assert upload.json()["content_type"] == "image/png"
        oversized = client.post("/assets", headers=alice_headers, content=PNG_BYTES * 20)
        file_upload = client.post(
            "/files?filename=private%5Cnotes.txt",
            headers=alice_headers,
            content=b"user-private document",
        )
        file_reference = file_upload.json()["reference"]
        alice_file = client.get(file_reference, headers=alice_headers)
        bob_file = client.get(file_reference, headers=bob_headers)
        unauthenticated_file = client.get(file_reference)
        oversized_file = client.post(
            "/files?filename=large.bin",
            headers=alice_headers,
            content=b"x" * 129,
        )

        alice_image = client.get(reference, headers=alice_headers)
        bob_image = client.get(reference, headers=bob_headers)
        cross_user_run = client.post(
            "/agent/run",
            headers=bob_headers,
            json={"message": "edit this image", "input_images": [reference]},
        )
        local_path_run = client.post(
            "/agent/run",
            headers=alice_headers,
            json={"message": "edit this image", "input_images": ["D:/private/input.png"]},
        )

    assert alice_image.status_code == 200
    assert alice_image.content == PNG_BYTES
    assert alice_image.headers["cache-control"] == "private, no-store"
    assert bob_image.status_code == 404
    assert cross_user_run.status_code == 404
    assert local_path_run.status_code == 422
    assert oversized.status_code == 413
    assert file_upload.status_code == 200
    assert file_upload.json()["filename"] == "notes.txt"
    assert file_upload.json()["content_type"] == "application/octet-stream"
    assert alice_file.status_code == 200
    assert alice_file.content == b"user-private document"
    assert alice_file.headers["content-disposition"].startswith("attachment;")
    assert alice_file.headers["cache-control"] == "private, no-store"
    assert alice_file.headers["x-content-type-options"] == "nosniff"
    assert bob_file.status_code == 404
    assert unauthenticated_file.status_code == 401
    assert oversized_file.status_code == 413


def test_file_asset_store_uses_owner_namespace_and_opaque_references(tmp_path: Path) -> None:
    store = FileAssetStore(tmp_path, max_bytes=128)
    asset = store.save("alice-private-name", b"private document", "D:\\work\\report.txt")

    assert asset.filename == "report.txt"
    assert asset.reference.startswith("/files/")
    assert "alice-private-name" not in str(asset.path)
    assert store.read("alice-private-name", asset.reference) == (
        b"private document",
        "application/octet-stream",
    )
    with pytest.raises(FileNotFoundError):
        store.resolve("bob", asset.reference)
    with pytest.raises(FileNotFoundError):
        store.resolve("alice-private-name", "/files/../../outside")


def test_comfyui_upload_reads_owned_asset_and_blocks_non_asset_paths(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    asset = store.save("alice", PNG_BYTES)
    tool = ComfyUITool(
        "http://comfyui.test",
        WorkflowLoader(Path(__file__).parents[1] / "workflows"),
        asset_store=store,
    )
    uploaded_requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        uploaded_requests.append(request)
        assert request.url.path == "/upload/image"
        assert PNG_BYTES in request.content
        return httpx.Response(200, json={"name": "input.png", "subfolder": "uploads"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            result = await tool._upload_image(
                client,
                asset.reference,
                user_id="alice",
                allow_local_paths=False,
            )
            assert result == "uploads/input.png"
            with pytest.raises(FileNotFoundError):
                await tool._upload_image(
                    client,
                    asset.reference,
                    user_id="bob",
                    allow_local_paths=False,
                )
            with pytest.raises(ValueError, match="owned image asset"):
                await tool._upload_image(
                    client,
                    "D:/private/input.png",
                    user_id="alice",
                    allow_local_paths=False,
                )

    asyncio.run(run())
    assert len(uploaded_requests) == 1


def test_comfyui_persists_output_images_under_the_authenticated_owner(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    tool = ComfyUITool(
        "http://comfyui.test",
        WorkflowLoader(Path(__file__).parents[1] / "workflows"),
        asset_store=store,
    )

    async def download(_url: str) -> bytes:
        return PNG_BYTES

    tool.download_output_image = download
    references = asyncio.run(
        tool.persist_output_images(
            ["http://comfyui.test/view?filename=output.png&type=output"], "alice"
        )
    )

    assert len(references) == 1
    assert references[0].startswith("/assets/outputs/")
    assert store.read("alice", references[0]) == (PNG_BYTES, "image/png")
    with pytest.raises(FileNotFoundError):
        store.read("bob", references[0])


def test_comfyui_tool_receives_server_identity_and_auth_mode() -> None:
    class CapturingComfyUI:
        async def submit(self, **kwargs):
            self.kwargs = kwargs
            return {"status": "planned"}

    comfyui = CapturingComfyUI()
    registry = build_tool_registry(comfyui, InMemoryMemoryStore())
    context = ToolInvocationContext(
        user_id="alice",
        request_id="request-1",
        session_id="session-1",
        auth_mode="api_key",
    )
    result = asyncio.run(
        registry.invoke(
            "comfyui.submit",
            {
                "workflow": "text_to_image_z_image_turbo",
                "prompt": "a greenhouse",
                "input_images": [],
                "dry_run": False,
            },
            context,
        )
    )

    assert result["status"] == "success"
    assert comfyui.kwargs["user_id"] == "alice"
    assert comfyui.kwargs["allow_local_paths"] is False


def test_confirmation_revalidates_legacy_checkpoint_assets_and_identity(tmp_path: Path) -> None:
    class GraphStub:
        def __init__(self) -> None:
            self.values = {
                "user_id": "alice",
                "status": "awaiting_confirmation",
                "request_id": "request-1",
                "request": {
                    "message": "edit this image",
                    "input_images": ["D:/private/legacy.png"],
                },
            }
            self.next = ("approval_gate",)
            self.updated_state = None

        async def aget_state(self, _config):
            return SimpleNamespace(values=self.values, next=self.next)

        async def aupdate_state(self, _config, values):
            self.updated_state = values

    store = AssetStore(tmp_path)
    graph = GraphStub()
    request = fake_app(graph, asset_store=store)
    principal = RequestPrincipal(user_id="alice", auth_mode="api_key")
    body = AgentConfirmationRequest(session_id="session-1", request_id="request-1")

    async def run() -> None:
        with pytest.raises(HTTPException) as exc_info:
            await confirm_agent(body, request, principal)
        assert exc_info.value.status_code == 422
        assert graph.updated_state is None

        asset = store.save("alice", PNG_BYTES)
        graph.values["request"]["input_images"] = [asset.reference]
        await confirm_agent(body, request, principal)

    asyncio.run(run())
    assert graph.updated_state == {
        "user_id": "alice",
        "roles": [],
        "auth_mode": "api_key",
    }
