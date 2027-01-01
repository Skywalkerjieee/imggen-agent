"""验证实际客户端收到的会话窗口、讨论引用和跨聊天的图像续改。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.api.routes import _prepare_turn
from app.config import Settings
from app.llm.client import LocalLLMClient
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentRequest
from app.security.checkpoints import checkpoint_config
from app.services.agent_graph import build_graph, run_agent
from app.task_activity import activity_details


class CaptureClient(LocalLLMClient):
    """只替换网络，使分类和规划的真实序列化也参与测试。"""

    intent = "general_chat"
    use_history = False

    async def chat(self, messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        if "current_request" in payload:
            self.context = payload["context_partitions"]["session_context"]
            request = payload["current_request"]
            result = {
                "intent": request["intent"],
                "workflow": request["workflow"],
                "prompt": "a hiker" if self.intent != "general_chat" else "",
                "response": "收到",
                "input_images": request["input_images"],
            }
        else:
            self.classifier_history = messages[1:-1]
            result = {"intent": self.intent, "use_conversation_history": self.use_history}
        return {"choices": [{"message": {"content": json.dumps(result)}}]}


def setup_graph():
    llm = CaptureClient("unused", "", "stub")
    tool = SimpleNamespace(
        submit=AsyncMock(return_value={"status": "queued", "prompt_id": "demo"}),
        wait_for_result=AsyncMock(return_value={"status": {"completed": True}}),
        output_images=lambda _: ["/api/assets/demo"],
    )
    graph = build_graph(
        tool,
        InMemoryMemoryStore(),
        llm=llm,
        checkpointer=InMemorySaver(),
        allowed_workflows={"text_to_image_z_image_turbo", "image_edit_qwen_2509"},
    )

    async def turn(message, intent="general_chat", **kwargs):
        llm.intent = intent
        req, revision = await _prepare_turn(
            graph, AgentRequest(message=message, session_id="s", **kwargs)
        )
        state = await run_agent(graph, req, revision_context=revision)
        assert not state["intent_classifier_error"] and not state["planner_error"]
        assert not state["error"]
        return state

    return graph, llm, turn


def test_window_reaches_serialized_model_requests():
    async def exercise():
        _, llm, turn = setup_graph()
        for i in range(14):
            state = await turn(f"fact-{i}")
            history = llm.context["conversation_history"]
            assert len(llm.classifier_history) == min(i * 2, 12)
            assert len(history) == min(i * 2, 24)
            assert state["diagnostics"]["planner"]["history_injected"] == len(history)
            assert state["diagnostics"]["classifier"]["history_injected"] == len(
                llm.classifier_history
            )
        assert history[0]["content"] == "fact-1"
        assert llm.classifier_history[0]["content"] == "fact-7"
        assert len(state["conversation_history"]) == 28
        details = activity_details("plan_task", "completed", output=state)
        assert any("24" in line and "26" in line for line in details)
        assert all("fact-" not in line for line in details)

    asyncio.run(exercise())


def test_discussion_does_not_inherit_assets_and_new_scene_is_isolated():
    async def exercise():
        _, llm, turn = setup_graph()
        await turn("生成一张山景", "text_to_image")
        await turn("主角背蓝色背包")
        for message, hint in [("根据上面讨论生成一张插画", False), ("照咱俩商量的画吧", True)]:
            llm.use_history = hint
            state = await turn(message, "text_to_image")
            assert any(
                m["content"] == "主角背蓝色背包" for m in llm.context["conversation_history"]
            )
            assert not llm.context["revision_context"]
            assert not state["request"]["input_images"]
        # 明确重开应压过模型的错误判断。
        await turn("忽略上一张，生成全新的海报", "text_to_image")
        assert not llm.context["conversation_history"] and not llm.context["revision_context"]
        llm.use_history = False
        await turn("生成一张城市夜景", "text_to_image")
        assert not llm.context["conversation_history"]

    asyncio.run(exercise())


def test_image_anchor_survives_chat_and_cancel_but_not_cross_session():
    async def exercise():
        graph, llm, turn = setup_graph()
        first = await turn("画一张插画", "text_to_image", seed=43)
        assert first["status"] == "completed"
        for message in ("刚才的临时校验词是什么？", "上一轮我说了什么？", "继续讨论方案"):
            await turn(message)
            assert not llm.context["revision_context"]
        await turn("画一张星空", "text_to_image", seed=99, require_confirmation=True)
        await graph.ainvoke(
            Command(resume={"approved": False}), checkpoint_config("local-user", "s")
        )
        await turn("你觉得这个构图怎样")
        for text in (
            "再把背包改成红色",
            "继续修改上一张，换成夜景",
            "人物头发改成白色",
            "按刚才讨论的要求修改上一张",
        ):
            req = AgentRequest(message=text, session_id="s")
            prepared, rev = await _prepare_turn(graph, req)
            assert prepared.input_images == first["output_images"]
            assert prepared.seed == rev["previous_plan"]["seed"] == 43
            assert rev["original_request"] == "画一张插画"
            for uid, sid in [("someone-else", "s"), ("local-user", "other")]:
                new = req.model_copy(update={"session_id": sid})
                assert await _prepare_turn(graph, new, uid) == (new, None)
            upload = req.model_copy(update={"input_images": ["/api/assets/other"]})
            assert await _prepare_turn(graph, upload) == (upload, None)
        result = await turn("再把背包改成红色", "text_to_image")
        assert result["intent"] == "image_edit"
        assert result["request"]["workflow"] == "image_edit_qwen_2509"
        assert result["plan"]["input_images"] == first["output_images"]
        assert result["plan"]["workflow"] == "image_edit_qwen_2509"
        assert llm.context["revision_context"]["previous_plan"]["seed"] == 43

    asyncio.run(exercise())


def test_limits_from_environment(monkeypatch):
    monkeypatch.setenv("PLANNER_HISTORY_LIMIT", "18")
    assert Settings(_env_file=None).planner_history_limit == 18
    monkeypatch.setenv("CLASSIFIER_HISTORY_LIMIT", "0")
    with pytest.raises(ValueError, match="classifier_history_limit"):
        Settings(_env_file=None)
