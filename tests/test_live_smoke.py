"""可选真实依赖 smoke test。

默认运行 pytest 时，本模块全部跳过。只有显式设置对应环境变量后才会连接
Ollama、Qdrant 或 ComfyUI；真实 ComfyUI 提交还需要第二个独立开关。
"""

import asyncio
import os
from uuid import uuid4

import pytest
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from app.knowledge.models import KnowledgeChunk
from app.knowledge.store import QdrantKnowledgeStore
from app.llm.client import LocalLLMClient
from app.memory.embeddings import OllamaEmbeddingProvider
from app.memory.store import MemoryItem, QdrantMemoryStore
from app.tools.comfyui import ComfyUITool
from app.tools.workflow_loader import WorkflowLoader

pytestmark = pytest.mark.live_smoke


def _flag_enabled(name: str) -> bool:
    return os.getenv(name, "").strip().casefold() in {"1", "true", "yes", "on"}


def _require_service(service: str) -> None:
    service_flag = f"IMGGEN_LIVE_{service.upper()}"
    if not (_flag_enabled("IMGGEN_LIVE_SMOKE") or _flag_enabled(service_flag)):
        pytest.skip(f"设置 IMGGEN_LIVE_SMOKE=1 或 {service_flag}=1 后才运行真实依赖测试")


def _contains_chinese(text: str) -> bool:
    return any("\u4e00" <= character <= "\u9fff" for character in text)


def test_live_ollama_returns_structured_classification_and_plan() -> None:
    _require_service("ollama")
    settings = Settings()
    client = LocalLLMClient(
        settings.llm_base_url,
        settings.llm_api_key,
        settings.llm_model,
        settings.llm_timeout_seconds,
    )

    async def run():
        message = "请生成一段图像提示词，但不要提交图片：雨后清晨的山间图书馆。"
        classification = await client.classify_request(
            message=message,
            input_images=[],
            conversation_history=[],
        )
        plan = await client.plan(
            message=message,
            intent=classification.intent,
            workflow="text_to_image_z_image_turbo",
            input_images=[],
            available_workflows=["text_to_image_z_image_turbo"],
            memories=[],
            semantic_memories=[],
            episodic_memories=[],
            perceptual_memories=[],
            knowledge=[],
            prompt_guidelines=[],
            available_tools=[],
            conversation_history=[],
            reference_image_analysis={},
        )
        return classification, plan

    classification, plan = asyncio.run(run())
    assert classification.intent == "image_prompt"
    assert classification.explicit_memory_write is False
    assert plan.intent == "image_prompt"
    assert plan.workflow == "text_to_image_z_image_turbo"
    assert plan.prompt.strip()
    assert not _contains_chinese(plan.prompt)
    assert plan.input_images == []


def test_live_qdrant_keeps_memory_and_knowledge_in_separate_collections() -> None:
    _require_service("qdrant")
    settings = Settings()
    suffix = uuid4().hex
    memory_collection = f"imggen_smoke_memory_{suffix}"
    knowledge_collection = f"imggen_smoke_knowledge_{suffix}"
    embeddings = OllamaEmbeddingProvider(
        settings.embedding_base_url,
        settings.embedding_model,
        settings.embedding_timeout_seconds,
    )
    memory = QdrantMemoryStore(
        settings.qdrant_url,
        memory_collection,
        settings.embedding_dimension,
        embeddings,
    )
    knowledge = QdrantKnowledgeStore(
        settings.qdrant_url,
        knowledge_collection,
        settings.embedding_dimension,
        embeddings,
        score_threshold=-1,
    )

    async def run():
        cleanup = AsyncQdrantClient(url=settings.qdrant_url)
        memory_id = str(uuid4())
        try:
            probe = await embeddings.embed(["ImgGen smoke test embedding dimension"])
            assert len(probe) == 1
            assert len(probe[0]) == settings.embedding_dimension

            await memory.add(
                MemoryItem(
                    id=memory_id,
                    text="SmokeCopper 长期偏好：青绿色调与柔和铜色边缘光",
                    memory_type="semantic",
                    metadata={"memory_scope": "user_preference"},
                    user_id=f"smoke-{suffix}",
                )
            )
            await knowledge.upsert(
                [
                    KnowledgeChunk(
                        id=f"smoke-workflow-{suffix}",
                        text="SmokeWorkflow 文生图任务使用 text_to_image_z_image_turbo 模板。",
                        source="live-smoke.md",
                        chunk_index=0,
                    )
                ]
            )

            memories = await memory.search(
                "SmokeCopper 铜色边缘光",
                memory_types=["semantic"],
                user_id=f"smoke-{suffix}",
            )
            knowledge_results = await knowledge.search(
                "SmokeWorkflow 文生图模板",
                limit=2,
            )
            assert memories
            # 语义记忆会按规范改写为基于内容的稳定 UUID，以便重复写入保持幂等；
            # smoke test 只校验该记录可被真实向量检索，不要求保留调用方传入的临时 ID。
            assert memories[0].id
            assert "SmokeCopper" in memories[0].text
            assert memories[0].memory_type == "semantic"
            assert knowledge_results
            assert knowledge_results[0].chunk.source == "live-smoke.md"
            assert "text_to_image_z_image_turbo" in knowledge_results[0].chunk.text
            assert memory.collection != knowledge.collection
        finally:
            for collection in (memory_collection, knowledge_collection):
                if await cleanup.collection_exists(collection):
                    await cleanup.delete_collection(collection)
            await memory.close()
            await knowledge.close()
            await cleanup.close()

    asyncio.run(run())


def test_live_comfyui_workflow_preflight() -> None:
    _require_service("comfyui")
    settings = Settings()
    tool = ComfyUITool(
        settings.comfyui_base_url,
        WorkflowLoader(settings.comfyui_workflow_dir),
        settings.comfyui_client_timeout_seconds,
    )

    async def run():
        text_to_image = await tool.check_workflow(
            "text_to_image_z_image_turbo",
            input_image_count=0,
        )
        image_edit = await tool.check_workflow(
            "image_edit_qwen_2509",
            input_image_count=1,
        )
        return text_to_image, image_edit

    text_to_image, image_edit = asyncio.run(run())
    assert text_to_image["status"] == "passed", text_to_image
    assert text_to_image["nodes_checked"] > 0
    assert image_edit["status"] == "passed", image_edit
    assert image_edit["nodes_checked"] > 0


def test_live_comfyui_real_submission_produces_an_output_image() -> None:
    _require_service("comfyui")
    if not _flag_enabled("IMGGEN_LIVE_COMFYUI_SUBMIT"):
        pytest.skip("该测试会产生真实图像任务；设置 IMGGEN_LIVE_COMFYUI_SUBMIT=1 后才运行")

    settings = Settings()
    tool = ComfyUITool(
        settings.comfyui_base_url,
        WorkflowLoader(settings.comfyui_workflow_dir),
        settings.comfyui_client_timeout_seconds,
    )
    generation_timeout = float(
        os.getenv(
            "IMGGEN_LIVE_GENERATION_TIMEOUT_SECONDS",
            str(settings.comfyui_client_timeout_seconds),
        )
    )

    async def run():
        submitted = await tool.submit(
            workflow_name="text_to_image_z_image_turbo",
            prompt="a simple blue glass sphere on a clean background, soft studio lighting",
            negative_prompt="text, watermark, blur, low resolution",
            input_images=[],
            seed=20261117,
            dry_run=False,
        )
        history = await tool.wait_for_result(
            submitted["prompt_id"],
            timeout_seconds=generation_timeout,
        )
        return submitted, tool.output_images(history)

    submitted, output_images = asyncio.run(run())
    assert submitted["status"] == "queued"
    assert submitted["workflow_check"]["status"] == "passed"
    assert output_images
    assert all(
        url.startswith(f"{settings.comfyui_base_url.rstrip('/')}/view?") for url in output_images
    )
