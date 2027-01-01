"""多轮设计、偏好选型、历史图像问答与模型异常的联合回归。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.api.routes import _prepare_turn
from app.llm.client import LocalLLMClient
from app.memory.models import MemoryItem
from app.schemas import AgentRequest
from app.services.agent_graph import build_graph, run_agent

ANIMA = "text_to_image_anima_base_v1"
TURBO = "text_to_image_z_image_turbo"
QUESTION = "你觉得这张图的构图怎么样？"
DRAW = "现在把构图内容啥的描述一下，然后根据上面的讨论生成一张插画。"
DISCUSSION = [
    "我们来设计一个二次元角色，暂时不要生成图片。",
    "她有白色长发，穿着黑色冲锋衣。",
    "她背着绿色登山包，背景是雪山。",
    "登山包还是换成蓝色吧。",
]


def reply(value):
    return {"choices": [{"message": {"content": value}}]}


def scenario():
    memory = SimpleNamespace(search=AsyncMock(), add=AsyncMock())
    memory.search.return_value = [
        MemoryItem(text=text, metadata={"source": "user"}, memory_type="semantic")
        for text in [
            f"当用户要求二次元画风生成图像时，默认使用 {ANIMA} 工作流。",
            "在使用 anima 工作流创建图像时，默认采用二次元插画风格。",
        ]
    ]
    tool = SimpleNamespace(
        submit=AsyncMock(return_value={"status": "queued", "prompt_id": "test"}),
        wait_for_result=AsyncMock(return_value={"status": {"completed": True}}),
        output_images=lambda _: ["/api/assets/last"],
        read_input_image=Mock(return_value=b"owned-pixels"),
    )
    review = SimpleNamespace(model_dump=lambda: {"prompt_match_score": 5, "issues": []})
    vision = SimpleNamespace(
        analyze=AsyncMock(return_value=review),
        analyze_reference=AsyncMock(return_value={"composition": "diagonal"}),
    )
    client = LocalLLMClient("unused", "", "test")
    client.chat = AsyncMock()
    graph = build_graph(
        tool,
        memory,
        llm=client,
        checkpointer=InMemorySaver(),
        image_analyzer=vision,
        allowed_workflows={ANIMA, TURBO},
    )

    async def turn(message, intent="general_chat", responses=None, **kwargs):
        request, revision = await _prepare_turn(
            graph, AgentRequest(session_id="demo", message=message, **kwargs)
        )
        plan = {
            "intent": intent,
            "workflow": TURBO if intent == "text_to_image" else "",
            "prompt": "a hiker" if intent == "text_to_image" else "",
            "response": "ok",
        }
        client.chat.reset_mock()
        client.chat.side_effect = [reply({"intent": intent}), *(responses or [reply(plan)])]
        return await run_agent(graph, request, revision_context=revision)

    return turn, tool, memory, vision, client


def test_discussion_selects_workflow_then_question_inspects_output_and_recovers_json():
    async def exercise():
        turn, tool, memory, vision, client = scenario()
        for msg in DISCUSSION:
            await turn(msg)
        state = await turn(DRAW, "text_to_image")
        assert state["status"] == "completed"
        assert state["preference_report"]["source"] == "preference"
        assert state["preference_report"]["style"] == "anime illustration"
        assert state["plan"]["workflow"] == tool.submit.await_args.kwargs["workflow_name"] == ANIMA
        assert "anime" in memory.search.await_args.args[0]
        assert "登山包" not in memory.search.await_args.args[0]
        tool.read_input_image.reset_mock()  # 区分生成后的自动检查与本轮主动问答。
        bad = '{"tool_calls":[{"name":"comfyui.submit"}]}{}'
        answer = await turn(
            QUESTION,
            "image_edit",
            [reply(bad), reply({"intent": "general_chat", "response": "diagonal"})],
        )
        assert answer["intent"] == "general_chat" and answer["status"] == "completed"
        assert not answer["revision_context"] and not answer["request"]["workflow"]
        assert answer["response_message"] == "diagonal"
        tool.read_input_image.assert_called_once_with("/api/assets/last")
        vision.analyze_reference.assert_awaited_once_with(image=b"owned-pixels")
        assert client.chat.await_count == 3
        messages = client.chat.await_args.args[0]
        assert all(m["content"] != bad for m in messages)
        obs = json.loads(messages[1]["content"])["context_partitions"][
            "reference_image_observations"
        ]
        assert obs["images"][0]["analysis"]["composition"] == "diagonal"
        tool.submit.assert_awaited_once()

    asyncio.run(exercise())


@pytest.mark.parametrize("correction", ["改为写实摄影。", "这次不要二次元。", "改成水彩风格。"])
def test_recent_user_correction_blocks_older_style(correction):
    async def exercise():
        turn, tool, _, _, _ = scenario()
        await turn(DISCUSSION[0])
        await turn(correction, responses=[reply({"intent": "general_chat", "response": "二次元"})])
        state = await turn(DRAW, "text_to_image")
        assert state["preference_report"]["source"] == "automatic"
        assert tool.submit.await_args.kwargs["workflow_name"] == TURBO

    asyncio.run(exercise())


def test_new_request_and_explicit_workflow_override_discussion():
    async def exercise():
        turn, _, _, _, _ = scenario()
        await turn(DISCUSSION[0])
        state = await turn("生成一张全新的海报", "text_to_image")
        assert state["preference_report"]["source"] == "automatic"
        state = await turn(DRAW, "text_to_image", workflow=TURBO)
        assert state["plan"]["workflow"] == TURBO
        assert state["preference_report"]["source"] == "explicit"
        assert "style" not in state["preference_report"]

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "responses,code",
    [
        ([reply("{}{}"), reply("{}{}")], "invalid_response"),
        ([json.JSONDecodeError("Extra data", "{}{}", 2), {"choices": []}], "invalid_response"),
        ([httpx.ReadTimeout("private")], "timeout"),
        ([httpx.ConnectError("private")], "connection_error"),
        ([reply({"intent": "general_chat", "seed": "invalid"})], "invalid_plan"),
    ],
)
def test_unanswered_chat_cannot_succeed(responses, code):
    async def exercise():
        turn, tool, _, _, client = scenario()
        state = await turn("你好", responses=responses)
        assert client.chat.await_count == 1 + len(responses)
        assert state["status"] == "failed" and state["planner_error"] == code
        assert state["response_message"] and "private" not in state["response_message"]
        assert not {"review_task", "call_comfyui"} & {
            n["node"] for n in state["diagnostics"]["nodes"]
        }
        tool.submit.assert_not_awaited()

    asyncio.run(exercise())


def test_visual_question_requires_pixels_and_prioritizes_upload():
    async def exercise():
        turn, tool, _, vision, _ = scenario()
        missing = await turn(QUESTION)
        assert missing["status"] == "failed"
        await turn("生成一幅画", "text_to_image")
        tool.read_input_image.reset_mock()
        vision.analyze_reference.side_effect = RuntimeError("offline")
        failed = await turn(QUESTION, input_images=["/api/assets/new"])
        tool.read_input_image.assert_called_once_with("/api/assets/new")
        assert failed["error"] == "visual_reference_unavailable"
        assert failed["status"] == "failed"
        tool.submit.assert_awaited_once()

    asyncio.run(exercise())
