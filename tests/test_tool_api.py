import asyncio
from types import SimpleNamespace

from app.api.routes import (
    _response_from_state,
    check_workflow,
    invoke_tool,
    list_tools,
    list_workflows,
)
from app.security.principal import RequestPrincipal

LOCAL_PRINCIPAL = RequestPrincipal("local-user")


class WorkflowToolStub:
    class WorkflowLoaderStub:
        def names(self):
            return [
                "image_edit_qwen_2509",
                "image_edit_qwen_2511",
                "text_to_image_z_image_turbo",
            ]

    workflow_loader = WorkflowLoaderStub()

    async def check_workflow(self, name, input_image_count=1):
        return {
            "status": "passed",
            "workflow": name,
            "input_image_count": input_image_count,
            "issues": [],
        }


class RegistryStub:
    def describe(self):
        return [{"name": "memory.search", "description": "Search", "input_schema": {}}]

    async def invoke(self, name, arguments, context):
        return {
            "tool": name,
            "status": "success",
            "data": {"arguments": arguments, "user_id": context.user_id},
            "error": None,
        }


def test_workflow_tool_routes_list_and_check_workflows() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(comfyui=WorkflowToolStub())))

    workflows = asyncio.run(list_workflows(request))
    report = asyncio.run(check_workflow("image_edit_qwen_2509", request, input_image_count=2))
    text_to_image_report = asyncio.run(
        check_workflow("text_to_image_z_image_turbo", request, input_image_count=0)
    )

    assert workflows["workflows"] == [
        "image_edit_qwen_2509",
        "image_edit_qwen_2511",
        "text_to_image_z_image_turbo",
    ]
    assert report["status"] == "passed"
    assert report["input_image_count"] == 2
    assert text_to_image_report["input_image_count"] == 0


def test_tool_registry_routes_list_and_invoke() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(tool_registry=RegistryStub())))

    tools = asyncio.run(list_tools(request))
    result = asyncio.run(
        invoke_tool(
            type("Request", (), {"name": "memory.search", "arguments": {"query": "blue"}})(),
            request,
            LOCAL_PRINCIPAL,
        )
    )

    assert tools["tools"][0]["name"] == "memory.search"
    assert result["status"] == "success"
    assert result["data"]["arguments"]["query"] == "blue"
    assert result["data"]["user_id"] == "local-user"


def test_agent_response_includes_failed_workflow_check() -> None:
    issue = {"code": "missing_model", "message": "model is not installed"}
    response = _response_from_state(
        {
            "request_id": "request-1",
            "session_id": "session-1",
            "intent": "image_edit",
            "status": "failed",
            "reference_image_analysis": {
                "status": "completed",
                "images": [{"image_index": 1, "analysis": {"summary": "visible subject"}}],
            },
            "response_message": "任务执行失败",
            "tool_result": {
                "workflow_check": {
                    "status": "blocked",
                    "workflow": "image_edit_qwen_2509",
                    "issues": [issue],
                }
            },
        }
    )

    assert response.status == "failed"
    assert response.workflow_check["issues"] == [issue]
    assert response.reference_image_analysis["images"][0]["analysis"]["summary"] == "visible subject"
