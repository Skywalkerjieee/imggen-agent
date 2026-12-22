"""知识库检索编排。

本模块只处理 RAG 的“检索阶段”，不负责记忆检索，也不负责让模型决定最终
回复。这样自动检索和显式的 ``knowledge.search`` 工具可以共享完全相同的
查询构造、结果排序约束和序列化格式，避免两条路径长期分叉。
"""

import re
from dataclasses import dataclass
from typing import Any

from app.knowledge.models import KnowledgeSearchResult, KnowledgeStore
from app.schemas import AgentRequest, Intent

_IMAGE_INTENTS = frozenset({"text_to_image", "image_edit", "image_prompt"})

# 提示词规范独立于技术知识检索：规范有专用查询，并通过文档元数据筛选，
# 避免普通工作流资料或任务历史混进 Planner 的写作规则上下文。
PROMPT_GUIDELINE_QUERY = (
    "图像提示词编写规范 文生图 图像编辑 正向提示词 负向提示词 "
    "主体 场景 构图 光线 色彩"
)
PROMPT_TAG_QUERY = (
    "image prompt quality tags masterpiece best quality aesthetic detailed illustration "
    "image editing preserve requested changes"
)

_PROMPT_MODEL_FAMILIES = {
    "text_to_image_anima_base_v1": "anima",
    "image_edit_qwen_2511": "qwen_image_edit_2511",
    "image_edit_qwen_2511_lightning": "qwen_image_edit_2511",
}


@dataclass(frozen=True, slots=True)
class AutomaticKnowledgeRetrieval:
    """一次自动检索的可观测结果。

    ``query`` 保留兼容的主查询；``queries`` 记录 Agentic RAG 实际执行的
    查询集合；``results`` 是合并去重后的带分数结果。
    """

    query: str
    queries: list[str]
    results: list[KnowledgeSearchResult]


def build_knowledge_query(
    request: AgentRequest,
    intent: Intent,
    revision_context: dict[str, Any] | None = None,
) -> str:
    """仅用当前任务信号构造自动 RAG 查询。

    长期偏好、情景记忆、视觉观察和上一轮完整 prompt 都属于其他上下文分区，
    不能混进知识库查询。否则相似的旧任务会挤占知识结果，Planner 还可能把
    历史场景误当成通用知识。修订任务只追加“这是已有图像任务的延续”这一
    结构提示，不复制旧 prompt 的具体场景。
    """

    task_labels = {
        "image_edit": "图像编辑 image editing",
        "text_to_image": "文生图 image generation",
        "image_prompt": "图像提示词设计 image prompt design",
    }
    parts = [request.message.strip()]
    task_label = task_labels.get(intent)
    if task_label:
        parts.append(task_label)
    if request.workflow.strip():
        # 将工作流下划线转换为空格，便于词法后端和向量模型匹配文档中的
        # 自然语言描述，而不是把整个工作流标识当成一个孤立 token。
        parts.append("工作流 " + request.workflow.replace("_", " "))
    if request.input_images:
        # 参考图数量是工作流约束信号，不是用户偏好或图像内容本身。
        parts.append(f"参考图 {len(request.input_images)} 张")
    if revision_context and revision_context.get("previous_plan"):
        parts.append("当前请求是已有图像任务的修订")
    return "\n".join(part for part in parts if part)


def normalize_query(query: str) -> str:
    """归一化查询，用于判断同一轮是否重复调用知识库。"""

    return " ".join(query.casefold().split())


def _comparison_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for match in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text.casefold()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match):
            terms.update(match[index : index + 2] for index in range(len(match) - 1))
            if len(match) == 1:
                terms.add(match)
        else:
            terms.add(match)
    return terms


def _same_section(left: KnowledgeSearchResult, right: KnowledgeSearchResult) -> bool:
    if left.chunk.source != right.chunk.source:
        return False
    left_metadata = left.chunk.metadata or {}
    right_metadata = right.chunk.metadata or {}
    left_section = left_metadata.get("section_id")
    right_section = right_metadata.get("section_id")
    return bool(left_section and right_section and left_section == right_section)


def _near_duplicate(left: KnowledgeSearchResult, right: KnowledgeSearchResult) -> bool:
    if (
        left.chunk.source == right.chunk.source
        and left.chunk.text.strip().casefold() == right.chunk.text.strip().casefold()
    ):
        return True
    if not _same_section(left, right):
        return False
    left_terms = _comparison_terms(left.chunk.text)
    right_terms = _comparison_terms(right.chunk.text)
    if not left_terms or not right_terms:
        return False
    containment = len(left_terms & right_terms) / min(len(left_terms), len(right_terms))
    return containment >= 0.8


def _deduplicate_ranked_results(
    results: list[KnowledgeSearchResult],
    limit: int | None = None,
) -> list[KnowledgeSearchResult]:
    unique: list[KnowledgeSearchResult] = []
    for result in results:
        if any(_near_duplicate(result, existing) for existing in unique):
            continue
        unique.append(result)
        if limit is not None and len(unique) >= limit:
            break
    return unique


def build_query_set(primary_query: str, planned_queries: list[str] | None = None) -> list[str]:
    """构造最多三条查询，并保证兼容主查询始终排在第一位。"""

    queries: list[str] = []
    seen: set[str] = set()
    for raw_query in [primary_query, *(planned_queries or [])]:
        query = raw_query.strip()[:2000]
        key = normalize_query(query)
        if query and key not in seen:
            seen.add(key)
            queries.append(query)
        if len(queries) >= 3:
            break
    return queries


def serialize_unique_knowledge(results: list[KnowledgeSearchResult]) -> list[dict[str, Any]]:
    """将带分数结果转换为工具和 Planner 共用的稳定 JSON 结构。

    知识库分块可能因为重叠切分或重复索引返回相同文本。这里保留后端已经
    排好序的第一个结果，因此不会破坏分数排序，同时减少上下文冗余。
    """

    items: list[dict[str, Any]] = []
    for result in _deduplicate_ranked_results(results):
        chunk = result.chunk
        items.append(
            {
                "id": chunk.id,
                "text": chunk.text,
                "source": chunk.source,
                "chunk_index": chunk.chunk_index,
                "metadata": chunk.metadata,
                "score": result.score,
                "score_type": result.score_type,
            }
        )
    return items


class KnowledgeRetriever:
    """统一自动检索与显式知识检索的领域服务。"""

    def __init__(self, store: KnowledgeStore, default_limit: int = 4) -> None:
        self.store = store
        self.default_limit = max(1, min(20, int(default_limit)))

    async def search(self, query: str, limit: int | None = None) -> list[KnowledgeSearchResult]:
        """执行显式查询。

        工具参数已经由 Pydantic 校验过，但服务层仍做一次边界保护，因为自动
        检索和未来的 API 入口也可能直接调用该方法。
        """

        safe_query = query.strip()[:2000]
        if not safe_query:
            return []
        safe_limit = self.default_limit if limit is None else max(1, min(20, int(limit)))
        # 底层向量或词法后端可能把同一章节的重叠块连续排在前面。先适度过采样，
        # 再做章节感知去重，避免去重后只剩一两条上下文，也让显式工具与自动 RAG
        # 使用完全一致的候选质量边界。
        candidates = await self.store.search(
            safe_query,
            limit=min(20, max(safe_limit * 3, safe_limit)),
        )
        return _deduplicate_ranked_results(candidates, safe_limit)

    async def search_many(
        self,
        queries: list[str],
        limit: int | None = None,
    ) -> list[KnowledgeSearchResult]:
        """执行受限多查询并合并结果。

        每条查询最多读取 ``limit`` 条结果，总查询数最多三条。排序以原始
        相关分数为主，对多查询共同命中和靠前名次提供有限加成；同一章节内
        高度重叠的结果会被压制。结果仍保留后端原始分数与分数类型，避免把
        融合分数伪装成余弦相似度。
        """

        safe_limit = self.default_limit if limit is None else max(1, min(20, int(limit)))
        unique_queries = build_query_set(queries[0] if queries else "", queries[1:])
        if not unique_queries:
            return []

        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for query_index, query in enumerate(unique_queries):
            for rank, result in enumerate(await self.search(query, safe_limit), start=1):
                key = (result.chunk.source, result.chunk.text.strip().casefold())
                existing = merged.get(key)
                if existing is None:
                    merged[key] = {
                        "result": result,
                        "query_hits": 1,
                        "best_rank": rank,
                        "first_query_index": query_index,
                        "rank_score": 1 / rank,
                    }
                    continue
                existing["query_hits"] += 1
                existing["best_rank"] = min(existing["best_rank"], rank)
                existing["rank_score"] += 1 / rank
                if result.score > existing["result"].score:
                    existing["result"] = result

        for item in merged.values():
            # 原始相关分数仍是主信号；多查询共同命中只提供有上限的共识加成。
            # 因此三个 0.21 的弱命中不会压过一个 0.95 的强命中，而两个强查询
            # 共同确认的块仍可以稳定提升到单查询候选之前。
            item["fusion_score"] = (
                item["result"].score
                + 0.2 * max(0, item["query_hits"] - 1)
                + 0.02 * item["rank_score"]
            )
        ranked = sorted(
            merged.values(),
            key=lambda item: (
                -item["fusion_score"],
                item["first_query_index"],
                item["best_rank"],
                item["result"].chunk.source,
                item["result"].chunk.chunk_index,
            ),
        )
        return _deduplicate_ranked_results(
            [item["result"] for item in ranked],
            safe_limit,
        )

    async def search_prompt_guidelines(
        self,
        intent: Intent,
        limit: int | None = None,
    ) -> list[KnowledgeSearchResult]:
        """只检索适用于当前图像意图的提示词编写规范。

        规范是 Planner 的写作约束，不是普通技术知识。先用固定的领域查询
        召回候选，再依照文档 ``knowledge_type`` 与 ``applies_to`` 元数据严格
        过滤，避免技术文档或不适用的规范泄漏到提示词上下文。非图像意图不
        发起底层检索，因此不会给普通聊天增加 RAG 调用。
        """

        if intent not in _IMAGE_INTENTS:
            return []
        safe_limit = self.default_limit if limit is None else max(1, min(20, int(limit)))
        candidates = await self.search(PROMPT_GUIDELINE_QUERY, limit=max(20, safe_limit * 4))
        matching: list[tuple[int, KnowledgeSearchResult]] = []
        for position, result in enumerate(candidates):
            metadata = result.chunk.metadata or {}
            if metadata.get("knowledge_type") != "prompt_guideline":
                continue
            applies_to = metadata.get("applies_to", [])
            if isinstance(applies_to, str):
                applies_to = [applies_to]
            if intent not in applies_to:
                continue
            matching.append((position, result))

        intent_sections = {
            "image_edit": {"图像编辑提示词": 0},
        }
        common_sections = {
            "正向提示词": 1,
            "负向提示词": 2,
            "通用原则": 3,
            "输出与提交": 4,
            "图像提示词编写规范": 5,
        }

        def priority(item: tuple[int, KnowledgeSearchResult]) -> tuple[int, int]:
            position, result = item
            title = str((result.chunk.metadata or {}).get("section_title", ""))
            intent_priority = intent_sections.get(intent, {}).get(title)
            if intent_priority is not None:
                return intent_priority, position
            return common_sections.get(title, 6), position

        ordered = [result for _position, result in sorted(matching, key=priority)]
        return _deduplicate_ranked_results(ordered, safe_limit)

    async def search_prompt_tags(
        self,
        intent: Intent,
        workflow: str,
        limit: int | None = None,
    ) -> list[KnowledgeSearchResult]:
        """只返回适用于当前意图与工作流模型族的提示词 tags。"""

        if intent not in _IMAGE_INTENTS:
            return []
        safe_limit = self.default_limit if limit is None else max(1, min(20, int(limit)))
        model_family = _PROMPT_MODEL_FAMILIES.get(workflow, "generic")
        candidates = await self.search(PROMPT_TAG_QUERY, limit=max(20, safe_limit * 4))
        matching: list[tuple[int, int, KnowledgeSearchResult]] = []
        for position, result in enumerate(candidates):
            metadata = result.chunk.metadata or {}
            if metadata.get("knowledge_type") != "prompt_tags":
                continue
            applies_to = metadata.get("applies_to", [])
            if isinstance(applies_to, str):
                applies_to = [applies_to]
            if intent not in applies_to:
                continue
            named_workflows = metadata.get("workflow_names", [])
            if isinstance(named_workflows, str):
                named_workflows = [named_workflows]
            if named_workflows and workflow not in named_workflows:
                continue
            entry_family = str(metadata.get("model_family", "generic"))
            if entry_family not in {"generic", model_family}:
                continue
            family_priority = 0 if entry_family == model_family and model_family != "generic" else 1
            matching.append((family_priority, position, result))

        ordered = [result for _priority, _position, result in sorted(matching)]
        return _deduplicate_ranked_results(ordered, safe_limit)

    async def search_for_task(
        self,
        request: AgentRequest,
        intent: Intent,
        revision_context: dict[str, Any] | None = None,
        limit: int | None = None,
        should_retrieve: bool = True,
        planned_queries: list[str] | None = None,
    ) -> AutomaticKnowledgeRetrieval:
        """按分类器决策为图像任务执行自动检索。

        显式 ``knowledge.search`` 由 Planner/用户路由到 ``search`` 方法，不会
        经过这里的图像任务限制，从而保证“自动检索”和“用户明确要求查询”
        的职责边界清晰。``should_retrieve`` 来自意图识别结果，而不是固定
        的词语匹配；关闭时连查询构造和底层存储调用都不执行。
        """

        if not should_retrieve or intent not in _IMAGE_INTENTS:
            return AutomaticKnowledgeRetrieval(query="", queries=[], results=[])
        query = build_knowledge_query(request, intent, revision_context)
        queries = build_query_set(query, planned_queries)
        return AutomaticKnowledgeRetrieval(
            query=query,
            queries=queries,
            results=await self.search_many(queries, limit),
        )
