import asyncio
import json
from types import SimpleNamespace

from langgraph.checkpoint.memory import InMemorySaver

from app.api.routes import confirm_agent, stream_agent
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentConfirmationRequest, AgentRequest
from app.security.principal import RequestPrincipal
from app.services.agent_graph import build_graph

LOCAL_PRINCIPAL = RequestPrincipal("local-user")

# 参考图路径不会被真实读取（CapturingComfyUITool 不实现读盘），只作为本地
# 文件引用参与流式确认流程，因此保持仓库相对路径，clone 后可直接运行。
REFERENCE_IMAGE = "input/test/reference.png"


class PlanningLLM:
    async def plan(self, **kwargs):
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": "A cinematic rainy Kyoto alley at dusk, reflected lights on wet stones",
            "negative_prompt": "text, watermark, blur, extra limbs",
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


class CapturingComfyUITool:
    def __init__(self):
        self.submissions = []

    async def submit(self, **kwargs):
        self.submissions.append(kwargs)
        return {
            "prompt_id": "approved-job",
            "status": "queued",
            "workflow": kwargs["workflow_name"],
        }

    async def wait_for_result(self, prompt_id):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        return ["http://comfyui.test/result.png"]


async def _read_events(response):
    events = []
    async for chunk in response.body_iterator:
        if isinstance(chunk, bytes):
            chunk = chunk.decode("utf-8")
        for block in chunk.strip().split("\n\n"):
            lines = block.splitlines()
            event_name = next(
                (line[7:] for line in lines if line.startswith("event: ")),
                "message",
            )
            data_line = next((line[6:] for line in lines if line.startswith("data: ")), None)
            if data_line:
                events.append({"event": event_name, **json.loads(data_line)})
    return events


def _http_request(graph):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_graph=graph)))


def test_streamed_plan_waits_for_explicit_approval_before_comfyui() -> None:
    async def run():
        comfyui = CapturingComfyUITool()
        reference_image = REFERENCE_IMAGE
        graph = build_graph(
            comfyui,
            InMemoryMemoryStore(),
            llm=PlanningLLM(),
            default_dry_run=False,
            allowed_workflows=["image_edit_qwen_2509"],
            checkpointer=InMemorySaver(),
        )
        request = _http_request(graph)
        plan_events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="Create a cinematic rainy Kyoto alley",
                    workflow="image_edit_qwen_2509",
                    session_id="approval-test",
                    input_images=[reference_image],
                    dry_run=False,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        assert comfyui.submissions == []
        progress_events = [item for item in plan_events if item["event"] == "progress"]
        assert progress_events
        assert all(item["session_id"] == "approval-test" for item in progress_events)
        assert all(item["request_id"] for item in progress_events)
        assert any(item["event"] == "plan" for item in plan_events)
        waiting = next(item for item in plan_events if item["event"] == "awaiting_confirmation")
        assert waiting["plan"]["prompt"].startswith("A cinematic rainy Kyoto")
        assert waiting["plan"]["input_images"] == [reference_image]
        assert plan_events[-1]["event"] == "result"
        assert plan_events[-1]["status"] == "awaiting_confirmation"

        result_events = await _read_events(
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="approval-test",
                    request_id=waiting["request_id"],
                    approved=True,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        assert len(comfyui.submissions) == 1
        assert comfyui.submissions[0]["prompt"] == waiting["plan"]["prompt"]
        assert comfyui.submissions[0]["input_images"] == [reference_image]
        assert result_events[-1]["event"] == "result"
        assert result_events[-1]["status"] == "completed"

    asyncio.run(run())


def test_planner_confirmation_flag_cannot_skip_submit_after_user_approval() -> None:
    class DuplicateConfirmationLLM:
        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "A quiet city after rain",
                "negative_prompt": "text, watermark",
                "response": "已按照用户要求完成生成。",
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": True,
            }

    async def run():
        comfyui = CapturingComfyUITool()
        graph = build_graph(
            comfyui,
            InMemoryMemoryStore(),
            llm=DuplicateConfirmationLLM(),
            default_dry_run=False,
            allowed_workflows=["text_to_image_z_image_turbo"],
            checkpointer=InMemorySaver(),
        )
        request = _http_request(graph)
        plan_events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="Generate a quiet city after rain",
                    workflow="text_to_image_z_image_turbo",
                    session_id="duplicate-confirmation-test",
                    dry_run=False,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        waiting = next(item for item in plan_events if item["event"] == "awaiting_confirmation")
        assert waiting["plan"]["requires_human_confirmation"] is False
        assert "planner_confirmation_delegated_to_request" in waiting["plan_review"]["repairs"]
        assert comfyui.submissions == []

        result_events = await _read_events(
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="duplicate-confirmation-test",
                    request_id=waiting["request_id"],
                    approved=True,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        result = result_events[-1]
        assert result["event"] == "result"
        assert result["status"] == "completed"
        assert len(comfyui.submissions) == 1
        assert result["output_images"] == ["http://comfyui.test/result.png"]
        assert [call["tool"] for call in result["tool_calls"]] == [
            "comfyui.submit",
            "comfyui.result",
        ]

    asyncio.run(run())


def test_rejecting_streamed_plan_cancels_without_submitting() -> None:
    async def run():
        comfyui = CapturingComfyUITool()
        graph = build_graph(
            comfyui,
            InMemoryMemoryStore(),
            llm=PlanningLLM(),
            default_dry_run=False,
            allowed_workflows=["text_to_image_z_image_turbo"],
            checkpointer=InMemorySaver(),
        )
        request = _http_request(graph)
        plan_events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="Create a cinematic rainy Kyoto alley",
                    workflow="text_to_image_z_image_turbo",
                    session_id="approval-cancel-test",
                    dry_run=False,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        result_events = await _read_events(
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="approval-cancel-test",
                    request_id=next(
                        item["request_id"]
                        for item in plan_events
                        if item["event"] == "awaiting_confirmation"
                    ),
                    approved=False,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        assert result_events[-1]["status"] == "cancelled"
        assert comfyui.submissions == []

    asyncio.run(run())


def test_streamed_fallback_plan_includes_planner_error() -> None:
    class FailingLLM:
        async def plan(self, **kwargs):
            raise ValueError("planner unavailable")

    async def run():
        graph = build_graph(
            CapturingComfyUITool(),
            InMemoryMemoryStore(),
            llm=FailingLLM(),
            default_dry_run=True,
            allowed_workflows=["image_edit_qwen_2509"],
            checkpointer=InMemorySaver(),
        )
        events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="Edit only the sky and rewrite the positive and negative prompts",
                    workflow="image_edit_qwen_2509",
                    session_id="fallback-diagnostic-test",
                    input_images=["reference.png"],
                    dry_run=True,
                ),
                _http_request(graph),
                LOCAL_PRINCIPAL,
            )
        )

        plan_event = next(item for item in events if item["event"] == "plan")
        assert plan_event["plan"]["planner"] == "fallback"
        assert plan_event["planner_error"] == "ValueError: planner unavailable"

    asyncio.run(run())
