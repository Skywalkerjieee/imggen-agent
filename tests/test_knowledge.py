import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.knowledge.chunking import chunk_text, read_knowledge_directory
from app.knowledge.evaluation import (
    RetrievalEvaluationCase,
    evaluate_retrieval,
    load_evaluation_cases,
)
from app.knowledge.indexer import index_knowledge_directory
from app.knowledge.models import KnowledgeChunk, KnowledgeSearchResult
from app.knowledge.retrieval import KnowledgeRetriever, serialize_unique_knowledge
from app.knowledge.store import InMemoryKnowledgeStore, QdrantKnowledgeStore
from app.llm.client import LocalLLMClient
from app.llm.policies import compile_positive_prompt
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentRequest
from app.services.agent_graph import _build_knowledge_query, build_graph, run_agent
from app.tools.builtin import build_tool_registry


def test_chunking_is_deterministic_and_keeps_overlap() -> None:
    text = "abcdefghijklmnopqrstuvwxyz0123456789"
    first = chunk_text(text, "guide.md", chunk_size=20, chunk_overlap=5)
    second = chunk_text(text, "guide.md", chunk_size=20, chunk_overlap=5)

    assert len(first) >= 2
    assert [chunk.id for chunk in first] == [chunk.id for chunk in second]
    assert first[0].text[-5:] == first[1].text[:5]
    assert first[0].source == "guide.md"


def test_chunking_rejects_invalid_overlap() -> None:
    try:
        chunk_text("content", "guide.md", chunk_size=10, chunk_overlap=10)
    except ValueError as exc:
        assert "chunk_overlap" in str(exc)
    else:
        raise AssertionError("expected invalid overlap to fail")


def test_markdown_chunking_preserves_heading_path_and_code_block() -> None:
    text = """# Workflow Guide

General workflow notes.

## Loader Configuration

- Verify the UNET name.
- Verify the VAE name.

```json
{"class_type": "UNETLoader", "model": "qwen.safetensors"}
```
"""

    chunks = chunk_text(text, "guide.md", chunk_size=90, chunk_overlap=15)
    loader_chunks = [
        chunk
        for chunk in chunks
        if chunk.metadata["heading_path"] == ["Workflow Guide", "Loader Configuration"]
    ]

    assert loader_chunks
    assert all(chunk.metadata["section_title"] == "Loader Configuration" for chunk in loader_chunks)
    assert all(chunk.metadata["chunking_strategy"] == "markdown_sections_v1" for chunk in chunks)
    assert all(chunk.metadata["estimated_tokens"] > 0 for chunk in chunks)
    assert any(
        '```json\n{"class_type": "UNETLoader", "model": "qwen.safetensors"}\n```' in chunk.text
        for chunk in loader_chunks
    )


def test_markdown_section_ids_remain_stable_when_another_section_changes() -> None:
    original = chunk_text(
        "# Changing\nold text\n\n# Stable\nkeep this exact guidance",
        "guide.md",
        chunk_size=200,
        chunk_overlap=20,
    )
    revised = chunk_text(
        "# Changing\nnew and much longer text\n\n# Stable\nkeep this exact guidance",
        "guide.md",
        chunk_size=200,
        chunk_overlap=20,
    )

    original_stable = next(
        chunk for chunk in original if chunk.metadata["section_title"] == "Stable"
    )
    revised_stable = next(chunk for chunk in revised if chunk.metadata["section_title"] == "Stable")
    assert original_stable.id == revised_stable.id
    assert original_stable.metadata["section_id"] == revised_stable.metadata["section_id"]


def test_toml_front_matter_is_preserved_as_chunk_metadata_not_prompt_text() -> None:
    chunks = chunk_text(
        """+++
knowledge_type = "prompt_guideline"
applies_to = ["text_to_image"]
+++

# Prompt rules
Write a clear subject and composition.""",
        "prompt_rules.md",
    )

    assert len(chunks) == 1
    assert chunks[0].metadata["knowledge_type"] == "prompt_guideline"
    assert chunks[0].metadata["applies_to"] == ["text_to_image"]
    assert "knowledge_type" not in chunks[0].text
    assert "Write a clear subject" in chunks[0].text


def test_knowledge_directory_reads_supported_documents(tmp_path) -> None:
    knowledge_dir = tmp_path / "knowledge"
    knowledge_dir.mkdir()
    (knowledge_dir / "guide.md").write_text(
        "ComfyUI workflow API and model loader rules", encoding="utf-8"
    )
    (knowledge_dir / "notes.txt").write_text("Use an input image for edits", encoding="utf-8")
    (knowledge_dir / "ignored.json").write_text("should not be indexed", encoding="utf-8")

    chunks = read_knowledge_directory(knowledge_dir, chunk_size=900, chunk_overlap=0)

    assert [chunk.source for chunk in chunks] == ["guide.md", "notes.txt"]
    assert all("ignored" not in chunk.text for chunk in chunks)


def test_project_knowledge_corpus_exceeds_retrieval_limit_with_topic_chunks() -> None:
    knowledge_dir = Path(__file__).resolve().parents[1] / "knowledge_base"

    chunks = read_knowledge_directory(knowledge_dir, chunk_size=900, chunk_overlap=120)

    assert len(chunks) > 4
    assert {chunk.source for chunk in chunks} == {
        "image_generation_basics.md",
        "knowledge_and_memory.md",
        "model_compatibility.md",
        "prompt_tags_anima.md",
        "prompt_tags_common.md",
        "prompt_tags_qwen_2511.md",
        "prompt_writing_guidelines.md",
        "workflow_inputs.md",
        "workflow_troubleshooting.md",
    }


def test_prompt_guidelines_use_generic_reference_elements() -> None:
    path = Path(__file__).resolve().parents[1] / "knowledge_base" / "prompt_writing_guidelines.md"
    text = path.read_text(encoding="utf-8")

    assert "不预设参考图包含人物" in text
    assert "外观、状态、数量、比例、位置关系和构图" in text
    assert "不得把原背景植物、建筑、天气或装饰误写成保留对象" in text
    assert "只有参考图明确包含人物" in text
    assert "正向提示词字段只包含画面内容与视觉处理" in text
    assert "不限制句子数量或提示词总长度" in text


def test_in_memory_knowledge_store_returns_normalized_scores_for_english_and_chinese() -> None:
    store = InMemoryKnowledgeStore()

    async def run() -> list[KnowledgeChunk]:
        await store.replace_all(
            [
                KnowledgeChunk("workflow", "ComfyUI workflow API", "guide.md", 0),
                KnowledgeChunk("model", "模型标识必须匹配已安装的 UNET", "models.md", 0),
            ]
        )
        return await store.search("模型", limit=1)

    results = asyncio.run(run())
    assert [result.chunk.id for result in results] == ["model"]
    assert results[0].score == 1.0
    assert results[0].score_type == "query_term_coverage"


def test_in_memory_knowledge_store_filters_results_below_configured_threshold() -> None:
    store = InMemoryKnowledgeStore(score_threshold=0.6)

    async def run() -> list[KnowledgeSearchResult]:
        await store.replace_all(
            [
                KnowledgeChunk("strong", "workflow model loader", "workflow.md", 0),
                KnowledgeChunk("weak", "workflow image input", "inputs.md", 0),
                KnowledgeChunk("unrelated", "painting with watercolors", "art.md", 0),
            ]
        )
        return await store.search("workflow model", limit=5)

    results = asyncio.run(run())
    assert [result.chunk.id for result in results] == ["strong"]
    assert results[0].score == 1.0


def test_retrieval_evaluation_computes_rank_and_precision_metrics() -> None:
    class StaticKnowledgeStore:
        async def search(self, query: str, limit: int = 4):
            del query, limit
            return [
                KnowledgeSearchResult(
                    KnowledgeChunk("noise", "noise", "noise.md", 0),
                    0.9,
                    "query_term_coverage",
                ),
                KnowledgeSearchResult(
                    KnowledgeChunk("target", "target", "target.md", 0),
                    0.8,
                    "query_term_coverage",
                ),
            ]

    report = asyncio.run(
        evaluate_retrieval(
            StaticKnowledgeStore(),
            [
                RetrievalEvaluationCase(
                    name="rank-two",
                    query="target query",
                    relevant_sources=("target.md",),
                    limit=2,
                )
            ],
        )
    )

    assert report.hit_rate == 1.0
    assert report.mean_recall_at_k == 1.0
    assert report.mean_reciprocal_rank == 0.5
    assert report.mean_ndcg_at_k == pytest.approx(0.6309297535714575)
    assert report.mean_context_precision == 0.5
    assert report.cases[0].retrieved_sources == ("noise.md", "target.md")


def test_retrieval_evaluation_supports_negative_cases_and_group_metrics() -> None:
    class StaticKnowledgeStore:
        async def search(self, query: str, limit: int = 4):
            del limit
            if query == "unrelated":
                return []
            return [
                KnowledgeSearchResult(
                    KnowledgeChunk("target", "target", "target.md", 0),
                    0.9,
                    "query_term_coverage",
                )
            ]

    cases = [
        RetrievalEvaluationCase.from_mapping(
            {
                "name": "positive",
                "query": "target",
                "relevant_sources": ["target.md"],
                "topic": "technical",
                "language": "en",
            }
        ),
        RetrievalEvaluationCase.from_mapping(
            {
                "name": "negative",
                "query": "unrelated",
                "relevant_sources": [],
                "expect_retrieval": False,
                "topic": "out_of_domain",
                "language": "en",
            }
        ),
    ]

    report = asyncio.run(evaluate_retrieval(StaticKnowledgeStore(), cases))

    assert report.case_count == 2
    assert report.positive_case_count == 1
    assert report.negative_case_count == 1
    assert report.negative_abstention_accuracy == 1.0
    assert report.false_positive_rate == 0.0
    assert report.topic_metrics["technical"].hit_rate == 1.0
    assert report.topic_metrics["out_of_domain"].negative_abstention_accuracy == 1.0


def test_retrieval_evaluation_rejects_ambiguous_case_definitions() -> None:
    with pytest.raises(ValueError, match="non-blank query"):
        RetrievalEvaluationCase.from_mapping({"query": "", "relevant_sources": ["a.md"]})
    with pytest.raises(ValueError, match="positive evaluation case"):
        RetrievalEvaluationCase.from_mapping({"query": "missing targets", "expect_retrieval": True})
    with pytest.raises(ValueError, match="negative evaluation case"):
        RetrievalEvaluationCase.from_mapping(
            {
                "query": "contradictory",
                "relevant_sources": ["a.md"],
                "expect_retrieval": False,
            }
        )


def test_project_knowledge_retrieval_meets_baseline_metrics() -> None:
    project_root = Path(__file__).resolve().parents[1]
    chunks = read_knowledge_directory(
        project_root / "knowledge_base",
        chunk_size=900,
        chunk_overlap=120,
    )
    cases = load_evaluation_cases(project_root / "tests/fixtures/knowledge_eval.json")
    store = InMemoryKnowledgeStore(score_threshold=0.2)

    async def run():
        await store.replace_all(chunks)
        return await evaluate_retrieval(store, cases)

    report = asyncio.run(run())
    assert report.case_count == 22
    assert report.positive_case_count == 17
    assert report.negative_case_count == 5
    assert report.hit_rate == 1.0
    assert report.mean_recall_at_k == 1.0
    assert report.mean_reciprocal_rank == 1.0
    assert report.mean_ndcg_at_k == 1.0
    assert report.mean_context_precision >= 0.75
    assert report.negative_abstention_accuracy >= 0.8
    assert report.false_positive_rate <= 0.2
    assert report.mean_section_redundancy_rate == 0.0
    assert set(report.topic_metrics) >= {
        "workflow_inputs",
        "troubleshooting",
        "memory_boundaries",
        "model_compatibility",
        "prompt_guidelines",
        "out_of_domain",
    }
    assert set(report.language_metrics) == {"en", "mixed", "zh"}


def test_knowledge_score_thresholds_are_validated() -> None:
    with pytest.raises(ValueError, match="Lexical score threshold"):
        InMemoryKnowledgeStore(score_threshold=1.1)

    store = object.__new__(QdrantKnowledgeStore)
    with pytest.raises(ValueError, match="Cosine score threshold"):
        QdrantKnowledgeStore.__init__(
            store,
            url="http://localhost:6333",
            collection="knowledge",
            dimension=3,
            embeddings=None,
            score_threshold=1.1,
        )


def test_indexing_replaces_deleted_documents(tmp_path) -> None:
    knowledge_dir = tmp_path / "knowledge"
    knowledge_dir.mkdir()
    document = knowledge_dir / "guide.md"
    document.write_text("ComfyUI workflow API", encoding="utf-8")
    store = InMemoryKnowledgeStore()

    async def run() -> tuple[int, list[KnowledgeChunk]]:
        count = await index_knowledge_directory(knowledge_dir, store)
        document.unlink()
        empty_count = await index_knowledge_directory(knowledge_dir, store)
        return count + empty_count, await store.search("workflow")

    count, results = asyncio.run(run())
    assert count == 1
    assert results == []


def test_qdrant_replace_all_deletes_stale_points_with_current_sdk_argument() -> None:
    chunk = KnowledgeChunk("current", "Current content", "guide.md", 0)
    current_id = QdrantKnowledgeStore._point_id(chunk)

    class FakeQdrantClient:
        deleted = None

        async def scroll(self, **kwargs):
            return [SimpleNamespace(id=current_id), SimpleNamespace(id="stale")], None

        async def delete(self, *, collection_name, points_selector, wait=True):
            self.deleted = {
                "collection_name": collection_name,
                "points_selector": points_selector,
                "wait": wait,
            }

    store = object.__new__(QdrantKnowledgeStore)
    store.collection = "knowledge"
    store._client = FakeQdrantClient()

    async def skip_upsert(chunks):
        return None

    store.upsert = skip_upsert
    asyncio.run(store.replace_all([chunk]))

    assert store._client.deleted == {
        "collection_name": "knowledge",
        "points_selector": ["stale"],
        "wait": True,
    }


def test_qdrant_search_applies_threshold_and_returns_similarity_scores() -> None:
    class FakeEmbeddingProvider:
        async def embed(self, texts):
            return [[0.1, 0.2, 0.3] for _ in texts]

    class FakeQdrantClient:
        query = None

        async def collection_exists(self, collection_name):
            return True

        async def query_points(self, **kwargs):
            self.query = kwargs
            return SimpleNamespace(
                points=[
                    SimpleNamespace(
                        id="strong",
                        score=0.82,
                        payload={"text": "Relevant workflow guidance", "source": "workflow.md"},
                    ),
                    SimpleNamespace(
                        id="weak",
                        score=0.31,
                        payload={"text": "Weakly related note", "source": "notes.md"},
                    ),
                ]
            )

    store = object.__new__(QdrantKnowledgeStore)
    store.collection = "knowledge"
    store.dimension = 3
    store.embeddings = FakeEmbeddingProvider()
    store.score_threshold = 0.35
    store._client = FakeQdrantClient()

    results = asyncio.run(store.search("workflow guidance", limit=4))

    assert store._client.query["score_threshold"] == 0.35
    assert [result.chunk.id for result in results] == ["strong"]
    assert results[0].score == 0.82
    assert results[0].score_type == "cosine_similarity"


class CompletedComfyUITool:
    async def submit(self, **kwargs):
        if kwargs.get("dry_run"):
            return {
                "prompt_id": "prompt-1",
                "status": "planned",
                "workflow": kwargs["workflow_name"],
            }
        return {"prompt_id": "prompt-1", "status": "queued", "workflow": kwargs["workflow_name"]}

    async def wait_for_result(self, prompt_id: str):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        return ["result.png"]


class KnowledgeAwarePlanningLLM:
    def __init__(self):
        self.knowledge = []
        self.prompt_guidelines = []

    async def plan(self, **kwargs):
        self.knowledge = kwargs["knowledge"]
        self.prompt_guidelines = kwargs.get("prompt_guidelines", [])
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": kwargs["message"],
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


class ExplicitKnowledgeSearchLLM(KnowledgeAwarePlanningLLM):
    def __init__(self):
        super().__init__()
        self.available_tools = []
        self.summarized_tool_results = []
        self.summary_plan_response = None

    async def classify_request(self, **_kwargs):
        return {
            "intent": "knowledge_search",
            "explicit_memory_write": False,
            "apply_saved_preferences": False,
            "retrieve_knowledge": False,
        }

    async def plan(self, **kwargs):
        self.available_tools = kwargs["available_tools"]
        plan = await super().plan(**kwargs)
        plan["response"] = "Unverified pre-search planner draft."
        return plan

    async def summarize_tool_results(self, **kwargs):
        self.summarized_tool_results = kwargs["tool_results"]
        self.summary_plan_response = kwargs["plan"].get("response")
        item = kwargs["tool_results"][0]["data"]["items"][0]
        return f"Grounded from {item['source']}: {item['text']}"


class ExplicitKnowledgeSearchWithoutSummaryLLM(ExplicitKnowledgeSearchLLM):
    summarize_tool_results = None


class KnowledgeRoutingLLM:
    """测试分类器对自动 RAG 的开启、关闭以及显式工具查询。"""

    def __init__(self, retrieve_knowledge: bool, tool_query: str | None = None):
        self.retrieve_knowledge = retrieve_knowledge
        self.tool_query = tool_query

    async def classify_request(self, **_kwargs):
        return {
            "intent": "image_prompt",
            "explicit_memory_write": False,
            "apply_saved_preferences": False,
            "retrieve_knowledge": self.retrieve_knowledge,
        }

    async def plan(self, **kwargs):
        self.prompt_guidelines = kwargs.get("prompt_guidelines", [])
        self.prompt_tags = kwargs.get("prompt_tags", [])
        tool_calls = []
        if self.tool_query is not None:
            query = kwargs["message"] if self.tool_query == "__request__" else self.tool_query
            tool_calls.append(
                {
                    "name": "knowledge.search",
                    "arguments": {"query": query, "limit": 4},
                }
            )
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": kwargs["message"],
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
            "response": "Prompt prepared for routing test.",
            "tool_calls": tool_calls,
        }


class RoutingFixtureLLM:
    """按路由评估样例提供确定性分类，保留真实检索和图流程。"""

    def __init__(self, case):
        self.case = case
        self.knowledge = []
        self.prompt_guidelines = []

    async def classify_request(self, **_kwargs):
        return {
            "intent": self.case["intent"],
            "explicit_memory_write": False,
            "apply_saved_preferences": False,
            "retrieve_knowledge": self.case["route"] == "automatic",
        }

    async def plan_knowledge_retrieval(self, **kwargs):
        return {
            "queries": [kwargs["message"]],
            "rationale": "Use the current routing evaluation request.",
        }

    async def plan(self, **kwargs):
        self.knowledge = kwargs["knowledge"]
        self.prompt_guidelines = kwargs.get("prompt_guidelines", [])
        image_intent = kwargs["intent"] in {"image_prompt", "text_to_image", "image_edit"}
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": "a clear subject, scene, composition, and lighting" if image_intent else "",
            "negative_prompt": "text, watermark" if image_intent else "",
            "response": "已完成路由评估。",
            "input_images": kwargs["input_images"],
            "tool_calls": [],
        }


class AgenticKnowledgeRoutingLLM(KnowledgeRoutingLLM):
    async def plan_knowledge_retrieval(self, **_kwargs):
        return {
            "queries": [
                "Qwen model loader requirements",
                "Qwen model loader requirements",
                "image edit workflow input constraints",
            ],
            "rationale": "The task needs model and input documentation.",
        }


class RecordingKnowledgeStore:
    def __init__(self):
        self.queries: list[tuple[str, int]] = []

    async def search(self, query: str, limit: int = 4):
        self.queries.append((query, limit))
        return []


class FailingPlanningLLM:
    async def plan(self, **kwargs):
        raise ValueError("simulated invalid plan")


def test_invalid_llm_plan_logs_reason_and_uses_fallback(caplog) -> None:
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=FailingPlanningLLM(),
        default_dry_run=True,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.agent_graph"):
        state = asyncio.run(
            run_agent(
                graph,
                AgentRequest(message="Create an image edit plan", dry_run=True),
            )
        )

    assert state["plan"]["planner"] == "fallback"
    assert "LLM planning failed (ValueError): simulated invalid plan" in caplog.text


def test_retrieved_knowledge_reaches_planner_and_state() -> None:
    knowledge = InMemoryKnowledgeStore()
    llm = ExplicitKnowledgeSearchLLM()
    message = "Search the knowledge base: Qwen workflow model loader requirements."

    async def run():
        await knowledge.replace_all(
            [
                KnowledgeChunk(
                    "qwen",
                    "Qwen workflow model loader requirements: use the installed identifier.",
                    "image-generation.md",
                    0,
                )
            ]
        )
        memory = InMemoryMemoryStore()
        comfyui = CompletedComfyUITool()
        registry = build_tool_registry(comfyui, memory, knowledge)
        graph = build_graph(
            comfyui,
            memory,
            llm=llm,
            default_dry_run=True,
            knowledge_store=knowledge,
            tool_registry=registry,
        )
        return await run_agent(graph, AgentRequest(message=message, dry_run=True))

    state = asyncio.run(run())
    assert state["intent"] == "knowledge_search"
    assert state["intent_classifier"] == "llm"
    assert state["retrieve_knowledge"] is False
    assert state["status"] == "completed"
    assert "knowledge.search" in {tool["name"] for tool in llm.available_tools}
    knowledge_result = next(
        call for call in state["tool_call_results"] if call["tool"] == "knowledge.search"
    )
    assert knowledge_result["data"]["items"][0]["source"] == "image-generation.md"
    assert knowledge_result["data"]["items"][0]["score_type"] == "query_term_coverage"
    assert knowledge_result["data"]["items"][0]["score"] > 0
    assert state["retrieved_knowledge"] == []
    assert llm.knowledge == []
    assert llm.summarized_tool_results == [knowledge_result]
    assert llm.summary_plan_response == ""
    assert state["response_message"] == (
        "Grounded from image-generation.md: Qwen workflow model loader requirements: use the installed identifier."
    )


def test_explicit_knowledge_search_fails_when_search_tool_is_unavailable() -> None:
    llm = ExplicitKnowledgeSearchLLM()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=llm,
        default_dry_run=True,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="\u8bf7\u67e5\u8be2\u77e5\u8bc6\u5e93\uff1aQwen \u6a21\u578b\u52a0\u8f7d\u5668\u8981\u6c42\u662f\u4ec0\u4e48\uff1f",
                dry_run=True,
            ),
        )
    )

    assert state["status"] == "failed"
    assert "knowledge.search is not registered" in state["error"]
    assert state["tool_call_results"] == []
    assert (
        state["response_message"]
        == "\u77e5\u8bc6\u5e93\u68c0\u7d22\u5931\u8d25\uff0c\u672a\u80fd\u5b8c\u6210\u67e5\u8be2\u3002"
    )


def test_explicit_knowledge_search_without_summarizer_returns_retrieved_excerpt() -> None:
    knowledge = InMemoryKnowledgeStore()
    llm = ExplicitKnowledgeSearchWithoutSummaryLLM()

    async def run():
        await knowledge.replace_all(
            [
                KnowledgeChunk(
                    "qwen",
                    "Qwen workflow model loader requirements: use the installed identifier.",
                    "image-generation.md",
                    0,
                )
            ]
        )
        memory = InMemoryMemoryStore()
        comfyui = CompletedComfyUITool()
        registry = build_tool_registry(comfyui, memory, knowledge)
        graph = build_graph(
            comfyui,
            memory,
            llm=llm,
            default_dry_run=True,
            knowledge_store=knowledge,
            tool_registry=registry,
        )
        return await run_agent(
            graph,
            AgentRequest(
                message="Search the knowledge base for Qwen workflow model loader requirements.",
                dry_run=True,
            ),
        )

    state = asyncio.run(run())

    assert state["status"] == "completed"
    assert state["response_message"].startswith(
        "\u77e5\u8bc6\u5e93\u68c0\u7d22\u5230\u4ee5\u4e0b\u76f8\u5173\u5185\u5bb9"
    )
    assert (
        "Qwen workflow model loader requirements: use the installed identifier."
        in state["response_message"]
    )
    assert "image-generation.md" in state["response_message"]
    assert "Unverified pre-search planner draft." not in state["response_message"]


def test_automatic_rag_passes_scored_results_to_planner_and_state() -> None:
    knowledge = InMemoryKnowledgeStore()
    llm = KnowledgeAwarePlanningLLM()

    async def run():
        await knowledge.replace_all(
            [
                KnowledgeChunk(
                    "workflow-inputs",
                    "For image editing, provide a reference image and preserve the requested subject.",
                    "workflow-inputs.md",
                    0,
                ),
                KnowledgeChunk(
                    "unrelated",
                    "Watercolor painting techniques use wet-on-wet brush strokes.",
                    "painting.md",
                    0,
                ),
            ]
        )
        memory = InMemoryMemoryStore()
        comfyui = CompletedComfyUITool()
        graph = build_graph(
            comfyui,
            memory,
            llm=llm,
            default_dry_run=True,
            knowledge_store=knowledge,
            tool_registry=build_tool_registry(comfyui, memory, knowledge),
        )
        return await run_agent(
            graph,
            AgentRequest(
                message="Edit the reference image and preserve the subject using the image-edit workflow.",
                input_images=["reference.png"],
                dry_run=True,
            ),
        )

    state = asyncio.run(run())

    assert state["retrieved_knowledge"]
    assert state["retrieved_knowledge"][0]["source"] == "workflow-inputs.md"
    assert state["retrieved_knowledge"][0]["score_type"] == "query_term_coverage"
    assert state["retrieved_knowledge"][0]["score"] >= 0.2
    assert llm.knowledge == state["retrieved_knowledge"]
    assert "图像编辑" in state["knowledge_query"]
    assert "工作流 image edit qwen 2509" in state["knowledge_query"]
    assert "参考图 1 张" in state["knowledge_query"]


def test_classifier_can_disable_automatic_rag_for_routine_image_prompt() -> None:
    knowledge = RecordingKnowledgeStore()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=KnowledgeRoutingLLM(retrieve_knowledge=False),
        default_dry_run=True,
        knowledge_store=knowledge,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="Design a prompt for a quiet floating garden.", dry_run=True),
        )
    )

    assert state["intent"] == "image_prompt"
    assert state["retrieve_knowledge"] is False
    assert state["knowledge_query"] == ""
    assert state["retrieved_knowledge"] == []
    assert state["prompt_guideline_query"]
    assert knowledge.queries == [
        (state["prompt_guideline_query"], 20),
        (state["prompt_tag_query"], 20),
    ]


def test_prompt_guideline_rag_is_independent_of_classifier_disabled_technical_rag() -> None:
    knowledge = InMemoryKnowledgeStore()
    llm = KnowledgeRoutingLLM(retrieve_knowledge=False)
    guideline = KnowledgeChunk(
        "prompt-guideline",
        (
            "图像提示词编写规范：正向提示词和负向提示词使用英文。 "
            "描述主体、场景、构图、光线、色彩和媒介。 "
            "Image prompt guidelines: write positive and negative prompt fields in English. "
            "Describe the subject, scene, composition, lighting, color, and medium. The negative "
            "prompt lists unwanted visual qualities and must not conflict with the positive prompt."
        ),
        "prompt_writing_guidelines.md",
        0,
        {
            "knowledge_type": "prompt_guideline",
            "applies_to": ["image_prompt", "text_to_image", "image_edit"],
        },
    )
    technical = KnowledgeChunk(
        "technical",
        "Workflow model loader technical requirements and ComfyUI node configuration.",
        "workflow.md",
        0,
        {"knowledge_type": "technical"},
    )
    common_tags = KnowledgeChunk(
        "common-prompt-tags",
        "Image quality tags include high quality, detailed finish, and clean rendering.",
        "prompt_tags_common.md",
        0,
        {
            "knowledge_type": "prompt_tags",
            "prompt_role": "quality",
            "applies_to": ["image_prompt", "text_to_image"],
            "model_family": "generic",
            "required_tags": ["high quality"],
        },
    )

    async def run():
        await knowledge.replace_all([guideline, technical, common_tags])
        graph = build_graph(
            CompletedComfyUITool(),
            InMemoryMemoryStore(),
            llm=llm,
            default_dry_run=True,
            knowledge_store=knowledge,
        )
        return await run_agent(
            graph,
            AgentRequest(message="Design a prompt for a floating greenhouse city.", dry_run=True),
        )

    state = asyncio.run(run())

    assert state["intent"] == "image_prompt"
    assert state["retrieve_knowledge"] is False
    assert state["retrieved_knowledge"] == []
    assert [item["source"] for item in state["retrieved_prompt_guidelines"]] == [
        "prompt_writing_guidelines.md"
    ]
    assert llm.prompt_guidelines == state["retrieved_prompt_guidelines"]
    assert state["prompt_guideline_query"]
    assert [item["source"] for item in state["retrieved_prompt_tags"]] == [
        "prompt_tags_common.md"
    ]
    assert llm.prompt_tags == state["retrieved_prompt_tags"]
    assert "high quality" in state["plan"]["prompt"]


def test_project_prompt_guidelines_prioritize_image_edit_specific_section() -> None:
    project_root = Path(__file__).resolve().parents[1]
    store = InMemoryKnowledgeStore(score_threshold=0.2)

    async def run():
        await store.replace_all(
            read_knowledge_directory(
                project_root / "knowledge_base",
                chunk_size=900,
                chunk_overlap=120,
            )
        )
        return await KnowledgeRetriever(store).search_prompt_guidelines(
            "image_edit",
            limit=4,
        )

    results = asyncio.run(run())
    titles = [result.chunk.metadata.get("section_title") for result in results]

    assert titles[0] == "图像编辑提示词"
    assert "正向提示词" in titles
    assert "负向提示词" in titles
    assert all(result.chunk.source == "prompt_writing_guidelines.md" for result in results)


def test_prompt_tag_retrieval_includes_common_and_only_matching_model_tags() -> None:
    store = InMemoryKnowledgeStore(score_threshold=0.2)
    chunks = [
        KnowledgeChunk(
            "common-quality",
            "Image quality tags: high quality, detailed finish, clean rendering.",
            "prompt_tags_common.md",
            0,
            {
                "knowledge_type": "prompt_tags",
                "prompt_role": "quality",
                "applies_to": ["text_to_image"],
                "model_family": "generic",
                "required_tags": ["high quality"],
            },
        ),
        KnowledgeChunk(
            "anima-quality",
            "Anima image quality tags: masterpiece, best quality, very aesthetic.",
            "prompt_tags_anima.md",
            0,
            {
                "knowledge_type": "prompt_tags",
                "prompt_role": "quality",
                "applies_to": ["text_to_image"],
                "model_family": "anima",
                "workflow_names": ["text_to_image_anima_base_v1"],
                "required_tags": ["masterpiece", "best quality"],
            },
        ),
        KnowledgeChunk(
            "qwen-edit",
            "Qwen image editing should preserve the requested content and reference image.",
            "prompt_tags_qwen_2511.md",
            0,
            {
                "knowledge_type": "prompt_tags",
                "prompt_role": "editing",
                "applies_to": ["image_edit"],
                "model_family": "qwen_image_edit_2511",
                "workflow_names": ["image_edit_qwen_2511"],
            },
        ),
    ]

    async def run():
        await store.replace_all(chunks)
        retriever = KnowledgeRetriever(store)
        anima = await retriever.search_prompt_tags(
            "text_to_image", "text_to_image_anima_base_v1"
        )
        qwen = await retriever.search_prompt_tags("image_edit", "image_edit_qwen_2511")
        return anima, qwen

    anima, qwen = asyncio.run(run())

    assert {result.chunk.source for result in anima} == {
        "prompt_tags_common.md",
        "prompt_tags_anima.md",
    }
    assert next(result.chunk.source for result in anima) == "prompt_tags_anima.md"
    assert [result.chunk.source for result in qwen] == ["prompt_tags_qwen_2511.md"]

    anima_prompt, anima_tags = compile_positive_prompt(
        "A quiet garden under the moon.",
        ["very aesthetic"],
        workflow="text_to_image_anima_base_v1",
        retrieved_prompt_tags=serialize_unique_knowledge(anima),
    )
    assert anima_prompt == (
        "A quiet garden under the moon, masterpiece, best quality, very aesthetic"
    )
    assert anima_tags == ["masterpiece", "best quality", "very aesthetic"]

    generic_prompt, generic_tags = compile_positive_prompt(
        "A quiet garden under the moon.",
        [],
        workflow="text_to_image_z_image_turbo",
        retrieved_prompt_tags=serialize_unique_knowledge(
            [result for result in anima if result.chunk.metadata["model_family"] == "generic"]
        ),
    )
    assert generic_prompt == "A quiet garden under the moon, high quality"
    assert generic_tags == ["high quality"]


def test_non_image_intent_does_not_search_or_inject_prompt_guidelines() -> None:
    knowledge = RecordingKnowledgeStore()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        knowledge_store=knowledge,
    )

    state = asyncio.run(run_agent(graph, AgentRequest(message="Hello there.", dry_run=True)))

    assert state["intent"] == "general_chat"
    assert state["retrieved_prompt_guidelines"] == []
    assert state["prompt_guideline_query"] == ""
    assert knowledge.queries == []


def test_automatic_rag_rejects_duplicate_planner_knowledge_search() -> None:
    knowledge = RecordingKnowledgeStore()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=KnowledgeRoutingLLM(
            retrieve_knowledge=True,
            tool_query="__request__",
        ),
        default_dry_run=True,
        knowledge_store=knowledge,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Design a Qwen image-edit prompt that preserves the subject.",
                dry_run=True,
            ),
        )
    )

    # 第一次调用来自自动 RAG；Planner 的同请求查询应被工具策略拒绝。
    assert len(knowledge.queries) == 3
    assert knowledge.queries[0][0] == state["knowledge_query"]
    assert knowledge.queries[1][0] == state["prompt_guideline_query"]
    assert knowledge.queries[2][0] == state["prompt_tag_query"]
    assert any(
        item.get("reason") == "knowledge_context_already_retrieved"
        for item in state["tool_call_results"]
    )


def test_automatic_rag_allows_distinct_explicit_knowledge_search() -> None:
    knowledge = RecordingKnowledgeStore()
    memory = InMemoryMemoryStore()
    comfyui = CompletedComfyUITool()
    explicit_query = "Which model loader constraints apply to this workflow?"
    graph = build_graph(
        comfyui,
        memory,
        llm=KnowledgeRoutingLLM(
            retrieve_knowledge=True,
            tool_query=explicit_query,
        ),
        default_dry_run=True,
        knowledge_store=knowledge,
        tool_registry=build_tool_registry(comfyui, memory, knowledge),
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="Design a prompt for a glass greenhouse city.", dry_run=True),
        )
    )

    assert len(knowledge.queries) == 4
    assert knowledge.queries[0][0] == state["knowledge_query"]
    assert knowledge.queries[1][0] == state["prompt_guideline_query"]
    assert knowledge.queries[2][0] == state["prompt_tag_query"]
    assert knowledge.queries[3][0] == explicit_query
    assert any(
        item.get("tool") == "knowledge.search" and item.get("status") == "success"
        for item in state["tool_call_results"]
    )


def test_agentic_rag_executes_bounded_deduplicated_query_plan() -> None:
    knowledge = RecordingKnowledgeStore()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=AgenticKnowledgeRoutingLLM(retrieve_knowledge=True),
        default_dry_run=True,
        knowledge_store=knowledge,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Design a prompt for the installed Qwen image-edit workflow.",
                dry_run=True,
            ),
        )
    )

    assert state["knowledge_queries"][0] == state["knowledge_query"]
    assert state["knowledge_queries"][1:] == [
        "Qwen model loader requirements",
        "image edit workflow input constraints",
    ]
    assert [query for query, _limit in knowledge.queries[:3]] == state["knowledge_queries"]
    assert knowledge.queries[3][0] == state["prompt_guideline_query"]
    assert knowledge.queries[4][0] == state["prompt_tag_query"]
    assert len(knowledge.queries) == 5


def test_multi_query_retrieval_prioritizes_chunks_confirmed_by_multiple_queries() -> None:
    class MultiQueryStore:
        async def search(self, query: str, limit: int = 4):
            del limit
            chunks = {
                "a": KnowledgeChunk("a", "alpha", "a.md", 0),
                "b": KnowledgeChunk("b", "shared", "b.md", 0),
                "c": KnowledgeChunk("c", "gamma", "c.md", 0),
            }
            if query == "first":
                return [
                    KnowledgeSearchResult(chunks["a"], 0.9, "query_term_coverage"),
                    KnowledgeSearchResult(chunks["b"], 0.8, "query_term_coverage"),
                ]
            return [
                KnowledgeSearchResult(chunks["b"], 0.75, "query_term_coverage"),
                KnowledgeSearchResult(chunks["c"], 0.95, "query_term_coverage"),
            ]

    results = asyncio.run(
        KnowledgeRetriever(MultiQueryStore()).search_many(["first", "second"], limit=3)
    )

    assert [result.chunk.id for result in results] == ["b", "c", "a"]


def test_multi_query_weak_consensus_does_not_beat_single_strong_match() -> None:
    class WeakConsensusStore:
        async def search(self, query: str, limit: int = 4):
            del limit
            weak = KnowledgeChunk("weak", "generic workflow note", "generic.md", 0)
            strong = KnowledgeChunk("strong", "exact loader requirement", "models.md", 0)
            if query == "primary":
                return [
                    KnowledgeSearchResult(strong, 0.95, "query_term_coverage"),
                    KnowledgeSearchResult(weak, 0.21, "query_term_coverage"),
                ]
            return [KnowledgeSearchResult(weak, 0.21, "query_term_coverage")]

    results = asyncio.run(
        KnowledgeRetriever(WeakConsensusStore()).search_many(
            ["primary", "secondary", "tertiary"],
            limit=2,
        )
    )

    assert [result.chunk.id for result in results] == ["strong", "weak"]


def test_knowledge_serialization_suppresses_overlapping_chunks_from_same_section() -> None:
    shared_metadata = {"section_id": "same-section", "section_title": "Inputs"}
    results = [
        KnowledgeSearchResult(
            KnowledgeChunk(
                "first",
                "Image edit accepts one to three references and preserves input paths.",
                "workflow.md",
                0,
                shared_metadata,
            ),
            0.9,
            "query_term_coverage",
        ),
        KnowledgeSearchResult(
            KnowledgeChunk(
                "overlap",
                "Image edit accepts one to three references and preserves input paths exactly.",
                "workflow.md",
                1,
                shared_metadata,
            ),
            0.85,
            "query_term_coverage",
        ),
        KnowledgeSearchResult(
            KnowledgeChunk(
                "different-section",
                "Loader model names must match installed choices.",
                "workflow.md",
                2,
                {"section_id": "models", "section_title": "Models"},
            ),
            0.8,
            "query_term_coverage",
        ),
    ]

    serialized = serialize_unique_knowledge(results)

    assert [item["id"] for item in serialized] == ["first", "different-section"]


_ROUTING_EVALUATION_CASES = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "knowledge_routing_eval.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize(
    "case",
    _ROUTING_EVALUATION_CASES,
    ids=[case["name"] for case in _ROUTING_EVALUATION_CASES],
)
def test_knowledge_routing_evaluation_cases(case) -> None:
    project_root = Path(__file__).resolve().parents[1]
    knowledge = InMemoryKnowledgeStore(score_threshold=0.2)
    llm = RoutingFixtureLLM(case)

    async def run():
        await knowledge.replace_all(
            read_knowledge_directory(
                project_root / "knowledge_base",
                chunk_size=900,
                chunk_overlap=120,
            )
        )
        memory = InMemoryMemoryStore()
        comfyui = CompletedComfyUITool()
        graph = build_graph(
            comfyui,
            memory,
            llm=llm,
            default_dry_run=True,
            knowledge_store=knowledge,
            tool_registry=build_tool_registry(comfyui, memory, knowledge),
        )
        return await run_agent(
            graph,
            AgentRequest(message=case["message"], dry_run=True),
        )

    state = asyncio.run(run())
    expected_sources = set(case["expected_sources"])

    if case["route"] == "automatic":
        actual_sources = {item["source"] for item in state["retrieved_knowledge"]}
        assert state["retrieve_knowledge"] is True
        assert state["knowledge_queries"]
        assert expected_sources <= actual_sources
        assert not any(
            result.get("tool") == "knowledge.search" and result.get("status") == "success"
            for result in state["tool_call_results"]
        )
    elif case["route"] == "explicit":
        tool_result = next(
            result
            for result in state["tool_call_results"]
            if result.get("tool") == "knowledge.search" and result.get("status") == "success"
        )
        actual_sources = {item["source"] for item in tool_result["data"]["items"]}
        assert state["retrieve_knowledge"] is False
        assert state["retrieved_knowledge"] == []
        assert expected_sources <= actual_sources
    else:
        assert state["retrieve_knowledge"] is False
        assert state["knowledge_queries"] == []
        assert state["retrieved_knowledge"] == []
        assert not any(
            result.get("tool") == "knowledge.search" for result in state["tool_call_results"]
        )

    assert bool(state["retrieved_prompt_guidelines"]) is case["expect_prompt_guidelines"]


def test_knowledge_query_uses_task_signals_without_memory_or_previous_prompt() -> None:
    query = _build_knowledge_query(
        AgentRequest(
            message="把刚才的场景改成暴雨天气",
            workflow="image_edit_qwen_2509",
            input_images=["reference.png"],
        ),
        "image_edit",
        revision_context={
            "previous_plan": {
                "prompt": "A train crossing a desert under purple moonlight",
            },
        },
    )

    assert "把刚才的场景改成暴雨天气" in query
    assert "图像编辑 image editing" in query
    assert "image edit qwen 2509" in query
    assert "参考图 1 张" in query
    assert "已有图像任务的修订" in query
    assert "purple moonlight" not in query
    assert "AmberTide" not in query


def test_automatic_rag_search_receives_constructed_query_not_prior_prompt() -> None:
    class RecordingKnowledgeStore:
        def __init__(self):
            self.query = None
            self.prompt_guideline_query = None
            self.prompt_tag_query = None

        async def search(self, query: str, limit: int = 4):
            if self.query is None:
                self.query = query
            elif self.prompt_guideline_query is None:
                self.prompt_guideline_query = query
            else:
                self.prompt_tag_query = query
            return []

    knowledge = RecordingKnowledgeStore()
    comfyui = CompletedComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=KnowledgeAwarePlanningLLM(),
        default_dry_run=True,
        knowledge_store=knowledge,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="把刚才的列车场景改成暴雨天气",
                dry_run=True,
                session_id="query-partition-test",
            ),
            revision_context={
                "previous_plan": {
                    "prompt": "A night train crossing a desert under purple moonlight",
                },
            },
        )
    )

    assert knowledge.query == state["knowledge_query"]
    assert knowledge.prompt_guideline_query == state["prompt_guideline_query"]
    assert knowledge.prompt_tag_query == state["prompt_tag_query"]
    assert "暴雨天气" in knowledge.query
    assert "列车场景" in knowledge.query
    assert "purple moonlight" not in knowledge.query


class CapturingLLM(LocalLLMClient):
    def __init__(self):
        super().__init__("http://localhost:11434/v1", "local", "test")
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "intent": "text_to_image",
                                "workflow": "text_to_image_anima_base_v1",
                                "content_prompt": "A small house under soft daylight.",
                                "quality_tags": ["very aesthetic"],
                                "prompt": "A small house under soft daylight.",
                                "input_images": [],
                                "seed": None,
                                "requires_human_confirmation": False,
                            }
                        )
                    }
                }
            ]
        }


def test_local_llm_client_sends_retrieved_knowledge() -> None:
    client = CapturingLLM()

    plan = asyncio.run(
        client.plan(
            message="Generate a poster",
            intent="text_to_image",
            workflow="text_to_image_anima_base_v1",
            input_images=[],
            knowledge=[{"text": "Use the Qwen workflow", "source": "guide.md"}],
            prompt_guidelines=[
                {
                    "text": "Describe subject, composition, lighting and palette.",
                    "source": "prompt_rules.md",
                }
            ],
            prompt_tags=[
                {
                    "text": "Anima quality requirements.",
                    "source": "prompt_tags_anima.md",
                    "metadata": {
                        "knowledge_type": "prompt_tags",
                        "prompt_role": "quality",
                        "model_family": "anima",
                        "required_tags": ["masterpiece", "best quality"],
                    },
                }
            ],
        )
    )

    request_payload = json.loads(client.messages[-1]["content"])
    assert plan.content_prompt == "A small house under soft daylight."
    assert plan.quality_tags == ["masterpiece", "best quality", "very aesthetic"]
    assert plan.prompt == (
        "A small house under soft daylight, masterpiece, best quality, very aesthetic"
    )
    assert request_payload["context_partitions"]["retrieved_knowledge"][0]["source"] == "guide.md"
    assert (
        request_payload["context_partitions"]["prompt_writing_guidelines"][0]["source"]
        == "prompt_rules.md"
    )
    assert request_payload["context_partitions"]["retrieved_prompt_tags"][0]["source"] == (
        "prompt_tags_anima.md"
    )
    assert "factual reference" in client.messages[0]["content"]
    assert "editorial standards only" in client.messages[0]["content"]
    assert "prompt_writing_guidelines" in client.messages[0]["content"]
