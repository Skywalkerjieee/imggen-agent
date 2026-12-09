import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.api.routes import feedback
from app.api.routes import run as run_api
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentFeedbackRequest, AgentRequest
from app.security.principal import RequestPrincipal
from app.services.agent_graph import build_graph, run_agent

LOCAL_PRINCIPAL = RequestPrincipal("local-user")


class CompletedComfyUITool:
    async def submit(self, **kwargs):
        return {"prompt_id": "prompt-1", "status": "queued", "workflow": kwargs["workflow_name"]}

    async def wait_for_result(self, prompt_id: str):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        return ["http://comfyui.test/view?filename=result.png&type=output"]


def test_feedback_revises_latest_completed_plan_and_rejects_stale_request(tmp_path) -> None:
    checkpoint_path = tmp_path / "feedback.sqlite"

    async def run_feedback():
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            await saver.setup()
            graph = build_graph(
                CompletedComfyUITool(),
                InMemoryMemoryStore(),
                default_dry_run=False,
                allowed_workflows=["image_edit_qwen_2509"],
                checkpointer=saver,
            )
            app_request = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(agent_graph=graph),
                )
            )
            first = await run_agent(
                graph,
                AgentRequest(
                    message="Create a blue-hour mountain poster",
                    workflow="image_edit_qwen_2509",
                    input_images=["source.png"],
                    seed=42,
                    dry_run=False,
                    session_id="feedback-loop",
                ),
            )
            revised = await feedback(
                AgentFeedbackRequest(
                    session_id="feedback-loop",
                    request_id=first["request_id"],
                    feedback="Make the sunset warmer",
                ),
                app_request,
                LOCAL_PRINCIPAL,
            )

            with pytest.raises(HTTPException) as exc_info:
                await feedback(
                    AgentFeedbackRequest(
                        session_id="feedback-loop",
                        request_id=first["request_id"],
                        feedback="Make it brighter",
                    ),
                    app_request,
                    LOCAL_PRINCIPAL,
                )
            return first, revised, exc_info.value

    first, revised, stale_error = asyncio.run(run_feedback())

    assert first["status"] == "completed"
    assert revised.status == "completed"
    assert revised.session_id == "feedback-loop"
    assert revised.plan["workflow"] == "image_edit_qwen_2509"
    assert revised.plan["input_images"] == [
        "http://comfyui.test/view?filename=result.png&type=output"
    ]
    assert revised.plan["seed"] == 42
    assert revised.plan["prompt"] == (
        "Create a blue-hour mountain poster\n本轮用户修改要求：Make the sunset warmer"
    )
    assert stale_error.status_code == 409


class FollowUpPlanningLLM:
    def __init__(self):
        self.calls = []

    async def plan(self, **kwargs):
        self.calls.append(kwargs)
        previous_prompt = (kwargs.get("revision_context") or {}).get(
            "previous_plan", {}
        ).get("prompt", "")
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": f"{previous_prompt}\n{kwargs['message']}",
            "negative_prompt": "text, watermark",
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


def test_normal_run_reuses_previous_plan_and_latest_output_for_follow_up(tmp_path) -> None:
    checkpoint_path = tmp_path / "run-follow-up.sqlite"
    output_url = "http://comfyui.test/view?filename=result.png&type=output"
    planner = FollowUpPlanningLLM()

    async def run_turns():
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            await saver.setup()
            graph = build_graph(
                CompletedComfyUITool(),
                InMemoryMemoryStore(),
                llm=planner,
                default_dry_run=False,
                allowed_workflows=["image_edit_qwen_2509"],
                checkpointer=saver,
            )
            app_request = SimpleNamespace(
                app=SimpleNamespace(state=SimpleNamespace(agent_graph=graph))
            )
            first = await run_agent(
                graph,
                AgentRequest(
                    message="Make a rainy Tokyo alley",
                    workflow="image_edit_qwen_2509",
                    input_images=["reference.png"],
                    dry_run=False,
                    session_id="normal-follow-up",
                ),
            )
            second = await run_api(
                AgentRequest(
                    message="继续处理刚才那张图，只把霓虹换成纸灯笼",
                    workflow="image_edit_qwen_2509",
                    # The terminal still has the original reference selected.
                    input_images=["reference.png"],
                    dry_run=False,
                    session_id="normal-follow-up",
                ),
                app_request,
                LOCAL_PRINCIPAL,
            )
        return first, second

    first, second = asyncio.run(run_turns())
    follow_up_call = planner.calls[1]

    assert first["status"] == "completed"
    assert second.status == "completed"
    assert follow_up_call["revision_context"]["previous_plan"]["prompt"] == first["plan"]["prompt"]
    assert follow_up_call["revision_context"]["previous_output_images"] == [output_url]
    assert follow_up_call["input_images"] == [output_url]
    assert second.plan["input_images"] == [output_url]
    assert first["plan"]["prompt"] in second.plan["prompt"]
