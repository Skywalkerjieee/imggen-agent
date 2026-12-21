"""端到端验收矩阵：校验 Agent 路由、外部副作用、记忆与知识上下文。"""

import asyncio
import json
from types import SimpleNamespace

from conftest import fake_app
from langgraph.checkpoint.memory import InMemorySaver

from app.api.routes import confirm_agent, stream_agent
from app.knowledge.models import KnowledgeChunk
from app.knowledge.store import InMemoryKnowledgeStore
from app.memory.store import InMemoryMemoryStore, MemoryItem
from app.schemas import (
    AgentConfirmationRequest,
    AgentRequest,
    PreferenceExtraction,
    RequestClassification,
)
from app.security.principal import RequestPrincipal
from app.services.agent_graph import build_graph, run_agent
from app.tools.builtin import build_tool_registry

LOCAL_PRINCIPAL = RequestPrincipal("local-user")

# 参考图只作为“本地文件引用”这个字符串参与测试：AcceptanceComfyUI 直接返回
# 固定字节，不会读盘。所以用仓库相对路径即可，clone 后不需要准备任何素材。
REFERENCE_IMAGE = "input/test/landscape.png"


class AcceptanceLLM:
    """可观察分类与规划输入的确定性模型替身。"""

    def __init__(
        self,
        intent: str,
        *,
        explicit_memory_write: bool = False,
        apply_saved_preferences: bool = True,
        preference_text: str = "",
    ):
        self.intent = intent
        self.explicit_memory_write = explicit_memory_write
        self.apply_saved_preferences = apply_saved_preferences
        self.preference_text = preference_text
        self.plan_calls: list[dict] = []

    async def classify_request(self, **_kwargs):
        return RequestClassification(
            intent=self.intent,
            explicit_memory_write=self.explicit_memory_write,
            apply_saved_preferences=self.apply_saved_preferences,
        )

    async def extract_preference(self, _message, *, context):
        return PreferenceExtraction(
            should_save=bool(self.preference_text),
            preference_text=self.preference_text,
            evidence=self.preference_text,
            confidence=0.99 if self.preference_text else 0,
        )

    async def plan(self, **kwargs):
        self.plan_calls.append(kwargs)
        intent = kwargs["intent"]
        prompt = {
            "text_to_image": "a mountain cabin after rain, clear composition, soft natural light",
            "image_edit": (
                "change only the reference background to a greenhouse garden after rain, "
                "preserve the visible subject and composition"
            ),
            "image_prompt": "a desert train under violet moonlight with golden reflections in its windows",
        }.get(intent, "")
        return {
            "intent": intent,
            "workflow": kwargs["workflow"],
            "prompt": prompt,
            "negative_prompt": "text, watermark, blur",
            "response": "规划已完成。"
            if intent not in {"text_to_image", "image_edit"}
            else "图像已生成。",
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
            "tool_calls": [],
        }


class AcceptanceComfyUI:
    def __init__(self, *, fail_submit: bool = False):
        self.fail_submit = fail_submit
        self.workflow_loader = SimpleNamespace(
            names=lambda: ["text_to_image_z_image_turbo", "image_edit_qwen_2509"]
        )
        self.preflight_calls: list[tuple[str, int]] = []
        self.submissions: list[dict] = []
        self.read_paths: list[str] = []

    async def check_workflow(self, workflow, *, input_image_count=1):
        self.preflight_calls.append((workflow, input_image_count))
        return {"status": "passed", "workflow": workflow}

    async def submit(self, **kwargs):
        if self.fail_submit:
            raise RuntimeError("simulated ComfyUI submit failure")
        self.submissions.append(kwargs)
        return {
            "prompt_id": f"job-{len(self.submissions)}",
            "status": "queued",
            "workflow": kwargs["workflow_name"],
        }

    async def wait_for_result(self, prompt_id):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, _history):
        return ["http://comfyui.test/result.png"]

    def read_input_image(self, path):
        self.read_paths.append(path)
        return b"reference-image-bytes"

    async def download_output_image(self, _url):
        return b"output-image-bytes"


class AcceptanceVision:
    def __init__(self):
        self.reference_calls: list[bytes] = []
        self.output_calls = 0

    async def analyze_reference(self, *, image):
        self.reference_calls.append(image)
        return {
            "summary": "山间湖泊与针叶林风景",
            "foreground": "平静湖面",
            "background": "雪山与针叶林",
            "composition": "中央山体与湖面倒影",
            "elements": [],
        }

    async def analyze(self, **_kwargs):
        self.output_calls += 1
        return SimpleNamespace(
            model_dump=lambda: {
                "prompt_match_score": 5,
                "reference_preservation_score": 5,
                "composition_deviation": False,
                "anatomical_anomaly_detected": False,
                "anatomical_issues": [],
                "anatomy_review_complete": True,
                "issues": [],
            }
        )


def _build_graph(
    llm,
    *,
    memory=None,
    comfyui=None,
    knowledge=None,
    vision=None,
    checkpointer=None,
):
    memory = memory or InMemoryMemoryStore()
    comfyui = comfyui or AcceptanceComfyUI()
    registry = build_tool_registry(comfyui, memory, knowledge)
    graph = build_graph(
        comfyui,
        memory,
        llm=llm,
        default_dry_run=False,
        allowed_workflows=["text_to_image_z_image_turbo", "image_edit_qwen_2509"],
        knowledge_store=knowledge,
        image_analyzer=vision,
        tool_registry=registry,
        checkpointer=checkpointer,
    )
    return graph, memory, comfyui


def _http_request(graph):
    return fake_app(graph)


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


def test_text_to_image_only_submits_after_approval_and_returns_output():
    async def run():
        llm = AcceptanceLLM("text_to_image")
        comfyui = AcceptanceComfyUI()
        graph, _, _ = _build_graph(
            llm,
            comfyui=comfyui,
            checkpointer=InMemorySaver(),
        )
        request = _http_request(graph)
        plan_events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="生成一张雨后山间小屋图片",
                    workflow="text_to_image_z_image_turbo",
                    session_id="acceptance-t2i",
                    dry_run=False,
                    require_confirmation=True,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        assert comfyui.submissions == []
        waiting = next(item for item in plan_events if item["event"] == "awaiting_confirmation")
        assert waiting["plan"]["workflow"] == "text_to_image_z_image_turbo"

        results = await _read_events(
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="acceptance-t2i",
                    request_id=waiting["request_id"],
                    approved=True,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        return results[-1], comfyui

    result, comfyui = asyncio.run(run())
    assert result["status"] == "completed"
    assert result["output_images"] == ["http://comfyui.test/result.png"]
    assert [(name, count) for name, count in comfyui.preflight_calls] == [
        ("text_to_image_z_image_turbo", 0)
    ]
    assert len(comfyui.submissions) == 1
    assert comfyui.submissions[0]["workflow_name"] == "text_to_image_z_image_turbo"
    assert [call["tool"] for call in result["tool_calls"]] == [
        "comfyui.check_workflow",
        "comfyui.submit",
        "comfyui.result",
    ]


def test_reference_edit_analyzes_source_then_submits_edit_workflow():
    llm = AcceptanceLLM("image_edit")
    vision = AcceptanceVision()
    comfyui = AcceptanceComfyUI()
    graph, _, _ = _build_graph(llm, comfyui=comfyui, vision=vision)
    source = REFERENCE_IMAGE

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="只把背景改成雨后温室，保留原图其他内容",
                workflow="image_edit_qwen_2509",
                input_images=[source],
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["intent"] == "image_edit"
    assert state["reference_image_analysis"]["status"] == "completed"
    assert vision.reference_calls == [b"reference-image-bytes"]
    assert comfyui.read_paths.count(source) == 2
    assert llm.plan_calls[0]["reference_image_analysis"]["images"][0]["analysis"]["summary"] == (
        "山间湖泊与针叶林风景"
    )
    assert len(comfyui.submissions) == 1
    submission = comfyui.submissions[0]
    assert submission["workflow_name"] == "image_edit_qwen_2509"
    assert submission["input_images"] == [source]
    assert state["output_images"] == ["http://comfyui.test/result.png"]
    assert [call["tool"] for call in state["tool_call_results"] if call["status"] == "success"] == [
        "comfyui.check_workflow",
        "comfyui.submit",
        "comfyui.result",
    ]


def test_prompt_only_and_general_chat_do_not_call_comfyui():
    async def run_case(intent, message):
        llm = AcceptanceLLM(intent)
        graph, _, comfyui = _build_graph(llm)
        state = await run_agent(graph, AgentRequest(message=message, dry_run=False))
        return state, comfyui

    prompt_state, prompt_comfyui = asyncio.run(
        run_case("image_prompt", "只写一段沙漠列车图像提示词，不生成图片")
    )
    chat_state, chat_comfyui = asyncio.run(
        run_case("general_chat", "请简单解释什么是图像生成工作流")
    )

    assert prompt_state["status"] == "completed"
    assert prompt_state["intent"] == "image_prompt"
    assert prompt_state["tool_call_results"] == []
    assert prompt_comfyui.submissions == []
    assert prompt_comfyui.preflight_calls == []
    assert chat_state["status"] == "completed"
    assert chat_state["intent"] == "general_chat"
    assert chat_state["tool_call_results"] == []
    assert chat_comfyui.submissions == []
    assert chat_comfyui.preflight_calls == []


def test_explicit_knowledge_question_uses_registered_rag_tool():
    async def run():
        knowledge = InMemoryKnowledgeStore()
        await knowledge.replace_all(
            [
                KnowledgeChunk(
                    "z-image-loader",
                    "Z-Image-Turbo 文生图工作流使用 text_to_image_z_image_turbo 模板。",
                    "workflows.md",
                    0,
                )
            ]
        )
        llm = AcceptanceLLM("knowledge_search")
        graph, _, comfyui = _build_graph(llm, knowledge=knowledge)
        state = await run_agent(
            graph,
            AgentRequest(message="请查询知识库：Z-Image-Turbo 文生图工作流使用什么模板？"),
        )
        return state, comfyui

    state, comfyui = asyncio.run(run())
    knowledge_call = next(
        item for item in state["tool_call_results"] if item["tool"] == "knowledge.search"
    )
    assert state["intent"] == "knowledge_search"
    assert state["status"] == "completed"
    assert knowledge_call["status"] == "success"
    assert knowledge_call["data"]["items"][0]["source"] == "workflows.md"
    assert "text_to_image_z_image_turbo" in state["response_message"]
    assert comfyui.submissions == []


def test_saved_preference_is_retrieved_in_a_new_session():
    async def run():
        memory = InMemoryMemoryStore()
        preference = "OpalRain style: teal palette, low saturation, soft copper rim lighting"
        writer, _, _ = _build_graph(
            AcceptanceLLM(
                "general_chat",
                explicit_memory_write=True,
                preference_text=preference,
            ),
            memory=memory,
        )
        written = await run_agent(
            writer,
            AgentRequest(
                message=f"请记住我的长期图像风格偏好：{preference}。",
                session_id="acceptance-memory-write",
            ),
        )
        reader_llm = AcceptanceLLM("image_prompt")
        reader, _, _ = _build_graph(reader_llm, memory=memory)
        retrieved = await run_agent(
            reader,
            AgentRequest(
                message="为温室城市写一段图像提示词，并应用我的 OpalRain 长期风格。",
                session_id="acceptance-memory-read-new-session",
            ),
        )
        stored = await memory.search(
            "OpalRain", memory_types=["semantic"], user_id="local-user"
        )
        return written, retrieved, reader_llm, stored

    written, retrieved, reader_llm, stored = asyncio.run(run())
    assert written["status"] == "completed"
    assert len(stored) == 1
    assert stored[0].memory_type == "semantic"
    assert stored[0].metadata["memory_scope"] == "user_preference"
    assert stored[0].session_id == "acceptance-memory-write"
    assert retrieved["session_id"] == "acceptance-memory-read-new-session"
    assert retrieved["semantic_memories"]
    assert "OpalRain" in retrieved["plan"]["prompt"]
    assert reader_llm.plan_calls[0]["semantic_memories"][0]["text"] == stored[0].text


def test_temporary_style_override_skips_saved_preference_retrieval():
    class TrackingMemoryStore(InMemoryMemoryStore):
        def __init__(self):
            super().__init__()
            self.search_calls = []

        async def search(self, query, **kwargs):
            self.search_calls.append((query, kwargs))
            return await super().search(query, **kwargs)

    async def run():
        memory = TrackingMemoryStore()
        await memory.add(
            MemoryItem(
                text="OpalRain style: teal palette, low saturation, soft copper rim lighting",
                memory_type="semantic",
                metadata={"memory_scope": "user_preference"},
                user_id="local-user",
            )
        )
        memory.search_calls.clear()
        llm = AcceptanceLLM("image_prompt", apply_saved_preferences=False)
        graph, _, comfyui = _build_graph(llm, memory=memory)
        state = await run_agent(
            graph,
            AgentRequest(
                message="本次临时改用紫色月光和金色车窗反光，不应用 OpalRain 风格。",
                dry_run=False,
            ),
        )
        return state, llm, memory, comfyui

    state, llm, memory, comfyui = asyncio.run(run())
    assert state["intent"] == "image_prompt"
    assert state["semantic_memories"] == []
    assert llm.plan_calls[0]["semantic_memories"] == []
    assert memory.search_calls == []
    assert "violet moonlight" in state["plan"]["prompt"]
    assert "OpalRain style" not in state["plan"]["prompt"]
    assert comfyui.submissions == []


def test_cancelled_generation_has_no_comfyui_or_memory_side_effects():
    async def run():
        memory = InMemoryMemoryStore()
        llm = AcceptanceLLM(
            "text_to_image",
            explicit_memory_write=True,
            preference_text="紫罗兰风格：紫色调与金色边缘光",
        )
        comfyui = AcceptanceComfyUI()
        graph, _, _ = _build_graph(
            llm,
            memory=memory,
            comfyui=comfyui,
            checkpointer=InMemorySaver(),
        )
        request = _http_request(graph)
        events = await _read_events(
            await stream_agent(
                AgentRequest(
                    message="请记住紫罗兰风格并生成一张月夜列车图",
                    workflow="text_to_image_z_image_turbo",
                    session_id="acceptance-cancel",
                    dry_run=False,
                    require_confirmation=True,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        waiting = next(item for item in events if item["event"] == "awaiting_confirmation")
        cancelled = await _read_events(
            await confirm_agent(
                AgentConfirmationRequest(
                    session_id="acceptance-cancel",
                    request_id=waiting["request_id"],
                    approved=False,
                ),
                request,
                LOCAL_PRINCIPAL,
            )
        )
        return cancelled[-1], memory, comfyui

    result, memory, comfyui = asyncio.run(run())
    saved = asyncio.run(
        memory.search("紫罗兰", memory_types=["semantic"], user_id="local-user")
    )
    assert result["status"] == "cancelled"
    assert comfyui.submissions == []
    assert comfyui.preflight_calls == []
    assert saved == []


def test_comfyui_failure_is_not_reported_as_success():
    llm = AcceptanceLLM("text_to_image")
    comfyui = AcceptanceComfyUI(fail_submit=True)
    graph, _, _ = _build_graph(llm, comfyui=comfyui)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="生成一张雨后山间小屋图片",
                workflow="text_to_image_z_image_turbo",
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "failed"
    assert state["output_images"] == []
    assert state["tool_result"]["tool_calls"] == state["tool_call_results"]
    assert any(
        call["tool"] == "comfyui.submit" and call["status"] == "error"
        for call in state["tool_call_results"]
    )
    assert "图像已生成" not in state["response_message"]
