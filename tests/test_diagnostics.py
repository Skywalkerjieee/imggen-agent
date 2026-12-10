import asyncio
from types import SimpleNamespace

from app.api.routes import _response_from_state, health
from app.knowledge.models import KnowledgeChunk
from app.knowledge.store import InMemoryKnowledgeStore
from app.memory.store import InMemoryMemoryStore
from app.schemas import (
    AgentRequest,
    KnowledgeRetrievalPlan,
    PreferenceExtraction,
    RequestClassification,
)
from app.services.agent_graph import build_graph, run_agent


class PlannedComfyUI:
    async def submit(self, **_kwargs):
        return {
            "prompt_id": "dry-run",
            "status": "planned",
            "workflow": "text_to_image_z_image_turbo",
        }


class CompletedComfyUI:
    async def submit(self, **_kwargs):
        return {
            "prompt_id": "completed-job",
            "status": "queued",
            "workflow": "text_to_image_z_image_turbo",
        }

    async def wait_for_result(self, _prompt_id):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, _history):
        return ["http://comfyui.test/completed.png"]


class FailingSearchMemoryStore(InMemoryMemoryStore):
    async def search(self, *_args, **_kwargs):
        raise RuntimeError("qdrant temporarily unavailable")


class FailingWriteMemoryStore(InMemoryMemoryStore):
    async def add(self, _item):
        raise RuntimeError("qdrant write unavailable")


class FailingKnowledgeStore:
    async def replace_all(self, _chunks):
        return None

    async def search(self, _query, limit=4):
        raise RuntimeError("knowledge qdrant unavailable")


def test_request_diagnostics_record_ids_node_timings_and_recoverable_memory_failure() -> None:
    state = asyncio.run(
        run_agent(
            build_graph(
                PlannedComfyUI(),
                FailingSearchMemoryStore(),
                default_dry_run=True,
                allowed_workflows=["text_to_image_z_image_turbo"],
            ),
            AgentRequest(
                message="生成一张雨后山谷图片",
                workflow="text_to_image_z_image_turbo",
                session_id="diagnostics-memory-search",
                dry_run=True,
            ),
        )
    )

    diagnostics = state["diagnostics"]
    assert state["status"] == "planned"
    assert diagnostics["request_id"] == state["request_id"]
    assert diagnostics["session_id"] == "diagnostics-memory-search"
    assert diagnostics["current_stage"] == "completed"
    assert diagnostics["duration_ms"] >= 0
    assert {item["node"] for item in diagnostics["nodes"]} >= {
        "classify_intent",
        "retrieve_context",
        "plan_task",
        "review_task",
        "call_comfyui",
        "save_memory",
        "respond",
    }
    assert all(item["duration_ms"] >= 0 for item in diagnostics["nodes"])
    assert any(
        warning["code"] == "memory_search_failed" and warning["operation"] == "search_semantic"
        for warning in diagnostics["warnings"]
    )

    response = _response_from_state(state)
    assert response.diagnostics.request_id == state["request_id"]
    assert response.diagnostics.warnings[0].component == "memory"


def test_automatic_knowledge_failure_degrades_without_blocking_image_plan() -> None:
    state = asyncio.run(
        run_agent(
            build_graph(
                PlannedComfyUI(),
                InMemoryMemoryStore(),
                default_dry_run=True,
                allowed_workflows=["text_to_image_z_image_turbo"],
                knowledge_store=FailingKnowledgeStore(),
            ),
            AgentRequest(
                message="生成一张雨后山谷图片",
                workflow="text_to_image_z_image_turbo",
                dry_run=True,
            ),
        )
    )

    assert state["status"] == "planned"
    warning_codes = {item["code"] for item in state["diagnostics"]["warnings"]}
    assert "knowledge_search_failed" in warning_codes
    assert "prompt_guideline_search_failed" in warning_codes


def test_runtime_llm_failure_uses_fallback_and_records_reason() -> None:
    class RuntimeFailingLLM:
        async def plan(self, **_kwargs):
            raise RuntimeError("local LLM disconnected")

    state = asyncio.run(
        run_agent(
            build_graph(
                PlannedComfyUI(),
                InMemoryMemoryStore(),
                llm=RuntimeFailingLLM(),
                default_dry_run=True,
                allowed_workflows=["text_to_image_z_image_turbo"],
            ),
            AgentRequest(
                message="生成一张雨后山谷图片",
                workflow="text_to_image_z_image_turbo",
                dry_run=True,
            ),
        )
    )

    assert state["status"] == "planned"
    assert state["plan"]["planner"] == "fallback"
    assert state["planner_error"] == "RuntimeError: local LLM disconnected"
    assert state["diagnostics"]["planner"] == {
        "mode": "fallback",
        "fallback_reason": "RuntimeError: local LLM disconnected",
        "history_available": 0,
        "history_injected": 0,
        "review_status": "passed",
        "repairs": [],
        "issues": [],
    }


def test_retrieval_diagnostics_expose_queries_sources_and_scores_without_chunk_text() -> None:
    class RetrievalLLM:
        async def classify_request(self, **_kwargs):
            return RequestClassification(
                intent="text_to_image",
                retrieve_knowledge=True,
            )

        async def plan_knowledge_retrieval(self, **_kwargs):
            return KnowledgeRetrievalPlan(queries=["Qwen workflow input images"])

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "雨后的山谷",
                "negative_prompt": "文字，水印",
                "input_images": kwargs["input_images"],
            }

    async def run():
        knowledge = InMemoryKnowledgeStore(score_threshold=0.1)
        await knowledge.replace_all(
            [
                KnowledgeChunk(
                    id="workflow-inputs",
                    text="Qwen workflow input images use numbered image placeholders.",
                    source="workflow_inputs.md",
                    chunk_index=0,
                    metadata={
                        "section_id": "workflow-inputs",
                        "section_title": "Image Workflow Inputs",
                    },
                )
            ]
        )
        graph = build_graph(
            PlannedComfyUI(),
            InMemoryMemoryStore(),
            llm=RetrievalLLM(),
            default_dry_run=True,
            allowed_workflows=["text_to_image_z_image_turbo"],
            knowledge_store=knowledge,
        )
        return await run_agent(
            graph,
            AgentRequest(
                message="生成一张图片，并参考 Qwen workflow input images 的规则",
                workflow="text_to_image_z_image_turbo",
                dry_run=True,
            ),
        )

    state = asyncio.run(run())
    retrieval = state["diagnostics"]["retrieval"]

    assert "Qwen workflow input images" in retrieval["knowledge_queries"]
    assert retrieval["knowledge_results"][0]["source"] == "workflow_inputs.md"
    assert retrieval["knowledge_results"][0]["score"] > 0
    assert "text" not in retrieval["knowledge_results"][0]


def test_auxiliary_memory_write_failure_preserves_completed_generation() -> None:
    state = asyncio.run(
        run_agent(
            build_graph(
                CompletedComfyUI(),
                FailingWriteMemoryStore(),
                default_dry_run=False,
                allowed_workflows=["text_to_image_z_image_turbo"],
            ),
            AgentRequest(
                message="生成一张雨后森林图片",
                workflow="text_to_image_z_image_turbo",
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["output_images"] == ["http://comfyui.test/completed.png"]
    assert state.get("error") is None
    assert any(
        warning["operation"] == "write_episodic_task"
        for warning in state["diagnostics"]["warnings"]
    )


def test_explicit_preference_write_failure_is_reported_as_failed() -> None:
    class PreferenceLLM:
        async def classify_request(self, **_kwargs):
            return RequestClassification(
                intent="general_chat",
                explicit_memory_write=True,
                apply_saved_preferences=False,
                retrieve_knowledge=False,
            )

        async def extract_preference(self, _message, *, context):
            return PreferenceExtraction(
                should_save=True,
                preference_text="青绿色调",
                evidence="青绿色调",
                confidence=0.99,
            )

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "response": "已记录长期偏好。",
            }

    state = asyncio.run(
        run_agent(
            build_graph(
                PlannedComfyUI(),
                FailingWriteMemoryStore(),
                llm=PreferenceLLM(),
            ),
            AgentRequest(message="请记住我的长期偏好：青绿色调"),
        )
    )

    assert state["status"] == "failed"
    assert "was not saved" in state["error"]
    assert "已记录" not in state["response_message"]
    assert state["diagnostics"]["failed_stage"] == "save_memory"
    assert state["diagnostics"]["classifier"]["explicit_memory_write"] is True
    assert state["diagnostics"]["memory_write"]["extraction_status"] == "llm_extracted"
    assert state["diagnostics"]["memory_write"]["persistence_status"] == "failed"


def test_explicit_preference_write_uses_deterministic_text_if_llm_rejects_it() -> None:
    memory = InMemoryMemoryStore()
    message = (
        "\u8bf7\u8bb0\u4f4f\u6211\u7684\u957f\u671f\u56fe\u50cf\u98ce\u683c\u504f\u597d\uff1a"
        "\u6d4b\u8bd5\u98ce\u683c MU-A-7F31C9\uff0c\u4f7f\u7528\u4f4e\u9971\u548c\u7eff\u8272"
        "\u548c\u67d4\u548c\u94dc\u8272\u8fb9\u7f18\u5149\u3002"
    )

    class PreferenceLLM:
        async def classify_request(self, **_kwargs):
            return RequestClassification(intent="general_chat", explicit_memory_write=True)

        async def extract_preference(self, _message, *, context):
            return PreferenceExtraction(should_save=False)

        async def plan(self, **kwargs):
            return {"intent": kwargs["intent"], "response": "Preference recorded."}

    state = asyncio.run(
        run_agent(
            build_graph(PlannedComfyUI(), memory, llm=PreferenceLLM()),
            AgentRequest(message=message, session_id="explicit-memory-fallback"),
        )
    )
    saved = asyncio.run(
        memory.search("MU-A-7F31C9", memory_types=["semantic"], user_id="local-user")
    )

    assert state["status"] == "completed"
    assert len(saved) == 1
    assert saved[0].text == (
        "\u6d4b\u8bd5\u98ce\u683c MU-A-7F31C9\uff0c\u4f7f\u7528\u4f4e\u9971\u548c\u7eff\u8272"
        "\u548c\u67d4\u548c\u94dc\u8272\u8fb9\u7f18\u5149"
    )
    assert state["diagnostics"]["classifier"]["explicit_memory_write"] is True
    assert state["diagnostics"]["memory_write"]["extraction_status"] == "deterministic_fallback"
    assert state["diagnostics"]["memory_write"]["extraction_reason"] == "model_rejected"
    assert state["diagnostics"]["memory_write"]["persistence_status"] == "saved"
    assert state["diagnostics"]["memory_write"]["memory_id"] == saved[0].id
    response = _response_from_state(state)
    assert response.diagnostics.memory_write["persistence_status"] == "saved"
    assert state["response_message"] == (
        "\u5df2\u4fdd\u5b58\u60a8\u63d0\u51fa\u7684\u957f\u671f\u504f\u597d\u3002"
    )


def test_explicit_preference_write_fails_when_no_text_can_be_extracted() -> None:
    memory = InMemoryMemoryStore()

    class PreferenceLLM:
        async def classify_request(self, **_kwargs):
            return RequestClassification(intent="general_chat", explicit_memory_write=True)

        async def extract_preference(self, _message, *, context):
            return PreferenceExtraction(should_save=False)

        async def plan(self, **kwargs):
            return {"intent": kwargs["intent"], "response": "Preference recorded."}

    state = asyncio.run(
        run_agent(
            build_graph(PlannedComfyUI(), memory, llm=PreferenceLLM()),
            AgentRequest(
                message="\u8bf7\u5c06\u8fd9\u4e00\u70b9\u957f\u671f\u4fdd\u5b58\u5728\u4e2a\u4eba\u8bb0\u5fc6\u4e2d\u3002",
                session_id="explicit-memory-empty-extraction",
            ),
        )
    )

    assert state["status"] == "failed"
    assert state["diagnostics"]["failed_stage"] == "save_memory"
    assert state["diagnostics"]["memory_write"]["extraction_status"] == "failed"
    assert state["diagnostics"]["memory_write"]["persistence_status"] == "not_attempted"
    assert state["diagnostics"]["memory_write"]["failure_reason"] == "preference_extraction_empty"
    assert state["response_message"] == (
        "\u672a\u80fd\u786e\u8ba4\u5e76\u4fdd\u5b58\u957f\u671f\u504f\u597d\uff0c"
        "\u672c\u6b21\u672a\u5199\u5165\u957f\u671f\u8bb0\u5fc6\u3002"
    )
    assert memory._items == []


def test_comfyui_completion_failure_is_separate_from_successful_submit() -> None:
    class WaitFailingComfyUI(CompletedComfyUI):
        async def wait_for_result(self, _prompt_id):
            raise RuntimeError("ComfyUI execution failed after queueing")

    state = asyncio.run(
        run_agent(
            build_graph(
                WaitFailingComfyUI(),
                InMemoryMemoryStore(),
                default_dry_run=False,
                allowed_workflows=["text_to_image_z_image_turbo"],
            ),
            AgentRequest(
                message="生成一张夜间列车图片",
                workflow="text_to_image_z_image_turbo",
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "failed"
    assert state["output_images"] == []
    assert [item["tool"] for item in state["tool_call_results"]] == [
        "comfyui.submit",
        "comfyui.result",
    ]
    assert state["tool_call_results"][0]["status"] == "success"
    assert state["tool_call_results"][1]["status"] == "error"
    assert state["tool_call_results"][1]["error"]["code"] == "comfyui_execution_failed"
    assert state["diagnostics"]["failed_stage"] == "call_comfyui"


def test_health_reports_knowledge_index_degradation() -> None:
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(app_name="ImgGen Agent"),
                knowledge_chunks_indexed=0,
                knowledge_index_error="ConnectionError: qdrant unavailable",
            )
        )
    )

    result = asyncio.run(health(request))

    assert result["status"] == "degraded"
    assert result["knowledge"]["status"] == "degraded"
    assert "qdrant unavailable" in result["knowledge"]["error"]
