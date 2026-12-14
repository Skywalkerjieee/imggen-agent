import asyncio
from pathlib import Path

from app.memory.store import InMemoryMemoryStore, MemoryItem
from app.tools.builtin import build_tool_registry
from app.tools.comfyui import ComfyUITool
from app.tools.registry import ToolInvocationContext, ToolRegistry
from app.tools.workflow_loader import WorkflowLoader

WORKFLOW_DIR = Path(__file__).parents[1] / "workflows"
LOCAL_CONTEXT = ToolInvocationContext("local-user", "test-request", "test-session")


def test_registry_returns_uniform_success_and_validation_envelopes() -> None:
    registry = ToolRegistry()

    async def add(arguments, _context):
        return {"value": arguments.value}

    from pydantic import BaseModel, Field

    class Arguments(BaseModel):
        value: int = Field(ge=1)

    registry.register("test.add", "Add", Arguments, add)

    success = asyncio.run(registry.invoke("test.add", {"value": 2}, LOCAL_CONTEXT))
    invalid = asyncio.run(registry.invoke("test.add", {"value": 0}, LOCAL_CONTEXT))
    unknown = asyncio.run(registry.invoke("missing", {}, LOCAL_CONTEXT))

    assert success["tool"] == "test.add"
    assert success["status"] == "success"
    assert success["data"] == {"value": 2}
    assert success["error"] is None
    assert success["duration_ms"] >= 0
    assert invalid["status"] == "error"
    assert invalid["error"]["code"] == "invalid_arguments"
    assert unknown["error"]["code"] == "unknown_tool"


def test_builtin_memory_tools_search_and_delete() -> None:
    async def run():
        memory = InMemoryMemoryStore()
        await memory.add(
            MemoryItem(
                text="blue low saturation",
                memory_type="semantic",
                id="m1",
                user_id="local-user",
            )
        )
        await memory.add(
            MemoryItem(
                text="blue low saturation private to another user",
                memory_type="semantic",
                id="m2",
                user_id="alice",
            )
        )
        registry = build_tool_registry(
            ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR)), memory
        )
        searched = await registry.invoke(
            "memory.search",
            {"query": "blue saturation", "memory_type": "semantic"},
            LOCAL_CONTEXT,
        )
        denied = await registry.invoke("memory.delete", {"memory_id": "m1"}, LOCAL_CONTEXT)
        forged = await registry.invoke(
            "memory.search",
            {"query": "blue", "user_id": "alice"},
            LOCAL_CONTEXT,
        )
        deleted = await registry.invoke(
            "memory.delete", {"memory_id": "m2", "confirmed": True}, LOCAL_CONTEXT
        )
        return searched, denied, forged, deleted, memory

    searched, denied, forged, deleted, memory = asyncio.run(run())
    assert searched["status"] == "success"
    assert searched["data"]["items"][0]["id"] == "m1"
    assert denied["status"] == "error"
    assert denied["error"]["code"] == "invalid_arguments"
    assert forged["status"] == "error"
    assert forged["error"]["code"] == "invalid_arguments"
    assert deleted["tool"] == "memory.delete"
    assert deleted["status"] == "success"
    assert deleted["data"] == {"deleted": 0}
    assert asyncio.run(memory.search("blue", user_id="alice"))[0].id == "m2"
    assert deleted["error"] is None
    assert deleted["duration_ms"] >= 0


def test_image_analysis_tool_is_conditional_and_reads_only_attached_assets() -> None:
    async def run():
        comfyui = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))
        reads = []

        def read_input_image(image_path, *, user_id, allow_local_paths):
            reads.append((image_path, user_id, allow_local_paths))
            return b"pixels"

        class Vision:
            async def analyze_reference(self, *, image):
                assert image == b"pixels"
                return {"summary": "A red umbrella in the rain", "visual_style": "ink illustration"}

        comfyui.read_input_image = read_input_image
        disabled = build_tool_registry(comfyui, InMemoryMemoryStore())
        enabled = build_tool_registry(
            comfyui,
            InMemoryMemoryStore(),
            image_analysis_enabled=True,
        )
        context = ToolInvocationContext(
            "alice",
            "request-image-analysis",
            "session-image-analysis",
            auth_mode="oidc",
            input_images=("/api/assets/owned-image",),
            image_analyzer=Vision(),
        )
        result = await enabled.invoke("image.analyze", {}, context)
        invalid = await enabled.invoke(
            "image.analyze",
            {"image_indices": [2]},
            context,
        )
        return disabled, enabled, result, invalid, reads

    disabled, enabled, result, invalid, reads = asyncio.run(run())
    assert "image.analyze" not in {tool["name"] for tool in disabled.describe()}
    assert "image.analyze" in {tool["name"] for tool in enabled.describe()}
    assert result["status"] == "success"
    assert result["data"]["images"][0]["image_index"] == 1
    assert result["data"]["images"][0]["analysis"]["visual_style"] == "ink illustration"
    assert reads == [("/api/assets/owned-image", "alice", False)]
    assert invalid["status"] == "error"
    assert invalid["error"]["code"] == "tool_execution_failed"
