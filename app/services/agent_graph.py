import inspect
import json
import logging
import operator
import re
import unicodedata
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, Any, TypedDict
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.config import CLASSIFIER_HISTORY_LIMIT, PLANNER_HISTORY_LIMIT
from app.knowledge.models import KnowledgeStore
from app.knowledge.retrieval import (
    PROMPT_GUIDELINE_QUERY,
    PROMPT_TAG_QUERY,
    KnowledgeRetriever,
    build_knowledge_query,
    normalize_query,
    serialize_unique_knowledge,
)
from app.llm.client import LocalLLMClient
from app.llm.policies import compile_positive_prompt
from app.memory.classifier import (
    default_importance,
    extract_preference_text,
    is_task_request,
    requires_contextual_preference,
)
from app.memory.preferences import (
    discussion_style,
    named_workflow,
    reusable_text,
    select_preferences,
)
from app.memory.store import MemoryItem, MemoryStore
from app.schemas import (
    AgentPlan,
    AgentRequest,
    Intent,
    KnowledgeRetrievalPlan,
    PlannedToolCall,
    RequestClassification,
)
from app.security.checkpoints import checkpoint_config
from app.security.principal import LOCAL_USER_ID
from app.services.conversation import asks_about_image, refers_to_discussion, starts_new_task
from app.tools.comfyui import ComfyUITool, WorkflowPreflightError
from app.tools.registry import ToolInvocationContext, ToolRegistry
from app.tools.workflow_loader import WorkflowLoader
from app.vision import LocalVisionClient

logger = logging.getLogger(__name__)


class AgentState(TypedDict, total=False):
    request_id: str
    session_id: str
    product_task_id: str
    user_id: str
    roles: list[str]
    auth_mode: str
    request: dict[str, Any]
    revision_context: dict[str, Any] | None
    last_image_turn: dict[str, Any]
    last_output: dict[str, Any]
    use_conversation_history: bool
    intent: Intent
    intent_classifier: str
    intent_classifier_error: str | None
    explicit_memory_write: bool
    apply_saved_preferences: bool
    explicit_workflow: str | None
    preference_report: dict[str, Any]
    retrieve_knowledge: bool
    conversation_history: Annotated[list[dict[str, str]], operator.add]
    memory_source_history: list[dict[str, str]]
    semantic_memories: list[dict[str, Any]]
    episodic_memories: list[dict[str, Any]]
    perceptual_memories: list[dict[str, Any]]
    retrieved_memories: list[dict[str, Any]]
    knowledge_query: str
    knowledge_queries: list[str]
    retrieved_knowledge: list[dict[str, Any]]
    prompt_guideline_query: str
    retrieved_prompt_guidelines: list[dict[str, Any]]
    prompt_tag_query: str
    retrieved_prompt_tags: list[dict[str, Any]]
    plan: dict[str, Any]
    planner_error: str | None
    plan_review: dict[str, Any]
    tool_result: dict[str, Any]
    # Tool results belong to the current turn. Conversation history is the
    # durable cross-turn context; carrying tool results forward pollutes later
    # summaries with calls from previous requests.
    tool_call_results: list[dict[str, Any]]
    output_images: list[str]
    reference_image_analysis: dict[str, Any]
    image_analysis: dict[str, Any]
    reflection_attempt: int
    reflection_history: list[dict[str, Any]]
    reflection_retry_failed: bool
    status: str
    response_message: str
    error: str | None
    diagnostics: dict[str, Any]


async def _read_owned_or_local_image(
    comfyui: ComfyUITool,
    image_reference: str,
    *,
    user_id: str,
    auth_mode: str,
) -> bytes:
    allow_local_paths = auth_mode == "disabled"
    has_asset_store = getattr(comfyui, "asset_store", None) is not None
    if image_reference.startswith(("http://", "https://")):
        if not has_asset_store and allow_local_paths:
            return await comfyui.download_output_image(image_reference)
        return await comfyui.download_output_image(
            image_reference,
            user_id=user_id,
            allow_comfyui_url=allow_local_paths,
        )
    if not has_asset_store and allow_local_paths:
        return comfyui.read_input_image(image_reference)
    return comfyui.read_input_image(
        image_reference,
        user_id=user_id,
        allow_local_paths=allow_local_paths,
    )


def new_request_diagnostics(request_id: str, session_id: str) -> dict[str, Any]:
    """创建每轮请求独立的诊断容器，避免 checkpoint 合并旧诊断。"""

    return {
        "request_id": request_id,
        "session_id": session_id,
        "started_at": datetime.now(UTC).isoformat(),
        "completed_at": None,
        "duration_ms": None,
        "current_stage": "request_received",
        "failed_stage": None,
        "nodes": [],
        "warnings": [],
        "classifier": {},
        "memory_write": {
            "requested": False,
            "extraction_status": "not_requested",
            "persistence_status": "not_requested",
        },
        "planner": {},
        "retrieval": {},
        "tools": [],
        "error": None,
    }


def _append_diagnostic_warning(
    diagnostics: dict[str, Any],
    *,
    component: str,
    operation: str,
    code: str,
    error: Exception | str,
    retryable: bool = True,
) -> dict[str, Any]:
    """追加一个对外安全、长度受限的可恢复故障记录。"""

    updated = dict(diagnostics)
    detail = str(error).replace("\r", " ").replace("\n", " ").strip()
    if isinstance(error, Exception):
        detail = f"{type(error).__name__}: {detail or 'operation failed'}"
    warnings = list(updated.get("warnings", []))
    warnings.append(
        {
            "component": component,
            "operation": operation,
            "code": code,
            "message": detail[:500],
            "retryable": retryable,
        }
    )
    updated["warnings"] = warnings
    return updated


def _compact_knowledge_diagnostics(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只保留检索审计需要的来源、章节和分数，不复制知识正文。"""

    compact: list[dict[str, Any]] = []
    for item in items:
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        compact.append(
            {
                "source": item.get("source"),
                "section_id": metadata.get("section_id"),
                "section_title": metadata.get("section_title"),
                "score": item.get("score"),
                "score_type": item.get("score_type"),
            }
        )
    return compact


def _request_duration_ms(diagnostics: dict[str, Any], completed_at: datetime) -> float | None:
    started_at = diagnostics.get("started_at")
    if not started_at:
        return None
    try:
        started = datetime.fromisoformat(str(started_at))
    except ValueError:
        return None
    return round(max(0.0, (completed_at - started).total_seconds() * 1000), 3)


def _instrument_node(node_name: str, handler, *, history_limit: int = 0):
    """为 LangGraph 节点统一记录耗时、阶段和关键诊断摘要。"""

    async def instrumented(state: AgentState) -> dict[str, Any]:
        started_at = datetime.now(UTC)
        started = perf_counter()
        try:
            result = handler(state)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:
            # LangGraph 的 interrupt 需要原样向上传播，不能当作节点故障记录。
            if type(exc).__name__ in {"GraphInterrupt", "GraphBubble"}:
                raise
            logger.exception(
                "Agent node failed request_id=%s session_id=%s node=%s",
                state.get("request_id"),
                state.get("session_id"),
                node_name,
            )
            raise

        payload = dict(result or {})
        diagnostics = dict(
            payload.get("diagnostics")
            or state.get("diagnostics")
            or new_request_diagnostics(
                state.get("request_id", ""),
                state.get("session_id", ""),
            )
        )
        duration_ms = round(max(0.0, (perf_counter() - started) * 1000), 3)
        introduced_error = bool(payload.get("error")) and not state.get("error")
        node_status = "failed" if introduced_error else "completed"
        nodes = list(diagnostics.get("nodes", []))
        nodes.append(
            {
                "node": node_name,
                "status": node_status,
                "started_at": started_at.isoformat(),
                "duration_ms": duration_ms,
            }
        )
        diagnostics["nodes"] = nodes
        diagnostics["current_stage"] = node_name

        if node_name == "classify_intent":
            available_history = len(state.get("conversation_history", []))
            explicit_memory_write = bool(
                payload.get("explicit_memory_write", state.get("explicit_memory_write", False))
            )
            diagnostics["classifier"] = {
                "mode": payload.get("intent_classifier", state.get("intent_classifier", "unknown")),
                "intent": payload.get("intent", state.get("intent")),
                "explicit_memory_write": explicit_memory_write,
                "fallback_reason": payload.get("intent_classifier_error"),
                "history_available": available_history,
                "history_injected": min(available_history, history_limit),
            }
            diagnostics["memory_write"] = {
                "requested": explicit_memory_write,
                "extraction_status": "pending" if explicit_memory_write else "not_requested",
                "persistence_status": "pending" if explicit_memory_write else "not_requested",
            }
        elif node_name == "retrieve_context":
            diagnostics["retrieval"] = {
                "preferences": payload.get("preference_report", {}),
                "memory_counts": {
                    "semantic": len(payload.get("semantic_memories", [])),
                    "episodic": len(payload.get("episodic_memories", [])),
                    "perceptual": len(payload.get("perceptual_memories", [])),
                },
                "knowledge_queries": payload.get("knowledge_queries", []),
                "knowledge_results": _compact_knowledge_diagnostics(
                    payload.get("retrieved_knowledge", [])
                ),
                "prompt_guideline_query": payload.get("prompt_guideline_query", ""),
                "prompt_guideline_results": _compact_knowledge_diagnostics(
                    payload.get("retrieved_prompt_guidelines", [])
                ),
                "prompt_tag_query": payload.get("prompt_tag_query", ""),
                "prompt_tag_results": _compact_knowledge_diagnostics(
                    payload.get("retrieved_prompt_tags", [])
                ),
            }
        elif node_name == "plan_task":
            plan = payload.get("plan", {})
            available_history = max(0, len(state.get("conversation_history", [])) - 1)
            diagnostics["planner"] = {
                "mode": plan.get("planner", "unknown"),
                "fallback_reason": payload.get("planner_error"),
                "history_available": available_history,
                "history_injected": len(_planner_conversation_history(state, history_limit)),
            }
        elif node_name == "review_task":
            planner = dict(diagnostics.get("planner", {}))
            review = payload.get("plan_review", {})
            planner.update(
                {
                    "review_status": review.get("status"),
                    "repairs": review.get("repairs", []),
                    "issues": review.get("issues", []),
                }
            )
            diagnostics["planner"] = planner
        elif node_name == "call_comfyui":
            tool_results = payload.get("tool_call_results", [])
            diagnostics["tools"] = [
                {
                    "tool": item.get("tool"),
                    "status": item.get("status"),
                    "duration_ms": item.get("duration_ms"),
                    "error_code": (item.get("error") or {}).get("code"),
                }
                for item in tool_results
            ]

        if introduced_error:
            diagnostics["failed_stage"] = diagnostics.get("failed_stage") or node_name
            diagnostics["error"] = {
                "type": "AgentExecutionError",
                "message": str(payload.get("error"))[:1000],
            }
        if node_name == "respond":
            completed_at = datetime.now(UTC)
            diagnostics["completed_at"] = completed_at.isoformat()
            diagnostics["duration_ms"] = _request_duration_ms(diagnostics, completed_at)
            diagnostics["current_stage"] = (
                "failed" if state.get("error") or payload.get("error") else "completed"
            )

        payload["diagnostics"] = diagnostics
        log = logger.warning if node_status == "failed" else logger.info
        log(
            "Agent node request_id=%s session_id=%s node=%s status=%s duration_ms=%.3f",
            state.get("request_id"),
            state.get("session_id"),
            node_name,
            node_status,
            duration_ms,
        )
        return payload

    return instrumented


_IMAGE_INTENTS = frozenset({"text_to_image", "image_edit", "image_prompt"})
_GENERATION_INTENTS = frozenset({"text_to_image", "image_edit"})
_CJK_UNICODE_RANGES = (
    (0x2E80, 0x2EFF),
    (0x3000, 0x303F),
    (0x3040, 0x30FF),
    (0x3100, 0x312F),
    (0x31A0, 0x31BF),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFE30, 0xFE4F),
    (0xFF00, 0xFFEF),
)
# Keep the former extraction scope independent: widening planning must not
# change which earlier statements can ground a durable memory write.
_EXTRACTION_HISTORY_LIMIT = 8
_SUPPORTED_INTENTS = frozenset(
    {
        "text_to_image",
        "image_edit",
        "image_prompt",
        "memory_search",
        "knowledge_search",
        "workflow_list",
        "workflow_check",
        "general_chat",
        "unknown",
    }
)


def _planner_failure(exc: Exception) -> tuple[str, str]:
    """Classify failures without exposing provider URLs or raw model responses."""
    if isinstance(exc, (json.JSONDecodeError, KeyError, IndexError, TypeError)):
        return "invalid_response", "模型返回的响应格式异常，请重试。"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout", "模型响应超时，请稍后重试。"
    if isinstance(exc, httpx.HTTPStatusError):
        return "http_error", f"模型服务返回 HTTP {exc.response.status_code}，请检查模型配置。"
    if isinstance(exc, (httpx.RequestError, OSError)):
        return "connection_error", "无法连接模型服务，请检查网络和服务地址。"
    if isinstance(exc, ValueError):
        return "invalid_plan", "模型返回的计划未通过校验，请重试。"
    return "planner_failed", "模型规划失败，请稍后重试。"


def _planner_conversation_history(state: AgentState, limit: int) -> list[dict[str, str]]:
    """Keep old image prompts out of independent image planning requests."""
    history = state.get("conversation_history", [])[:-1]
    if state.get("intent") in _IMAGE_INTENTS and not (
        state.get("revision_context") or state.get("use_conversation_history")
    ):
        return []
    return history[-limit:]


def _evidence_in_context(evidence: str, message: str) -> bool:
    """Check that extracted memory evidence is grounded in supplied turn context."""
    normalize = lambda value: " ".join(value.casefold().split())
    return bool(evidence.strip()) and normalize(evidence) in normalize(message)


def _memory_evidence_sources(message: str, context: dict[str, Any]) -> list[str]:
    """Return individual source passages so evidence cannot span unrelated context fields."""

    sources = [message]
    history = [
        *(context.get("conversation_history") or []),
        *(context.get("other_session_history") or []),
    ]
    if isinstance(history, list):
        for turn in history:
            if (
                isinstance(turn, dict)
                and turn.get("role") in {"user", "assistant"}
                and isinstance(turn.get("content"), str)
            ):
                sources.append(turn["content"])

    def add_text_values(value: Any) -> None:
        if isinstance(value, str):
            sources.append(value)
        elif isinstance(value, dict):
            for nested in value.values():
                add_text_values(nested)
        elif isinstance(value, list):
            for nested in value:
                add_text_values(nested)

    add_text_values(context.get("reference_image_analysis"))
    return list(dict.fromkeys(source for source in sources if source.strip()))


def _fallback_intent(request: AgentRequest) -> Intent:
    """Conservative local classification used when no usable LLM classifier exists."""
    text = request.message.casefold()
    has = lambda *terms: any(term in text for term in terms)

    if has("memory", "记忆", "偏好", "preference", "remember") and has(
        "search", "find", "query", "查", "搜", "回忆", "recall", "what do you"
    ):
        return "memory_search"
    if has("knowledge base", "knowledge", "documentation", "docs", "知识库", "文档") and has(
        "search", "find", "query", "查", "搜", "检索", "什么是", "how do", "what is"
    ):
        return "knowledge_search"
    if has("workflow", "工作流", "模板") and has("list", "available", "有哪些", "列出", "查看"):
        return "workflow_list"
    if has("workflow", "工作流") and has("check", "inspect", "检查", "校验", "验证"):
        return "workflow_check"

    prompt_only = has(
        "write a prompt",
        "design a prompt",
        "rewrite the prompt",
        "prompt only",
        "写提示词",
        "设计提示词",
        "重写提示词",
        "只要提示词",
    )
    if prompt_only:
        return "image_prompt"

    generation_request = has(
        "generate",
        "create",
        "make",
        "draw",
        "paint",
        "illustrate",
        "render",
        "生成",
        "画一",
        "绘制",
        "创作",
        "制作一张",
    )
    edit_request = has(
        "edit", "change the background", "modify", "改成", "编辑", "替换背景", "只改变背景"
    )
    if edit_request:
        return "image_edit"
    if request.input_images:
        return "image_edit"
    if generation_request:
        return "text_to_image"
    if has("workflow", "model loader") and has(
        "which", "what", "how", "should i", "怎么", "哪个", "什么"
    ):
        return "knowledge_search"
    return "general_chat"


def _is_image_revision_follow_up(message: str) -> bool:
    """Require image-specific evidence before inheriting a previous image intent.

    Generic references such as “刚才” can refer to ordinary conversation facts. They
    must not turn a classifier failure into an image-edit request merely because a
    previous plan exists in the checkpoint.
    """
    text = message.casefold()
    image_references = (
        "图",
        "画面",
        "图片",
        "提示词",
        "场景",
        "背景",
        "主体",
        "构图",
        "image",
        "picture",
        "prompt",
        "scene",
        "background",
    )
    revision_actions = (
        "继续",
        "接着",
        "修改",
        "调整",
        "改成",
        "换成",
        "保留",
        "只改",
        "continue",
        "change",
        "modify",
        "replace",
        "keep",
    )
    return any(term in text for term in image_references) and any(
        term in text for term in revision_actions
    )


def _request_from_state(state: AgentState) -> AgentRequest:
    return AgentRequest.model_validate(state["request"])


def _select_default_workflow(intent: Intent, allowed_workflows: set[str]) -> str:
    """Choose a task-compatible default while respecting installed templates."""
    if intent not in _GENERATION_INTENTS:
        return ""
    preferred = (
        "text_to_image_z_image_turbo" if intent == "text_to_image" else "image_edit_qwen_2509"
    )
    if preferred in allowed_workflows:
        return preferred

    task_prefix = "text_to_image_" if intent == "text_to_image" else "image_edit_"
    compatible = sorted(name for name in allowed_workflows if name.startswith(task_prefix))
    if compatible:
        return compatible[0]

    # Do not silently route a task through a workflow for a different image
    # operation. The reviewer will block submission if this template is not
    # installed.
    return preferred


def _workflow_named_in_message(message: str, allowed_workflows: set[str]) -> str | None:
    """Resolve an explicitly named workflow without guessing from the intent."""
    lowered = message.casefold()
    candidates = sorted(allowed_workflows, key=len, reverse=True)
    for workflow in candidates:
        names = (workflow, f"{workflow}.json", workflow.replace("_", " "))
        if any(name.casefold() in lowered for name in names):
            return workflow
    return None


def _contains_non_latin_text(text: str) -> bool:
    for character in text:
        codepoint = ord(character)
        if any(start <= codepoint <= end for start, end in _CJK_UNICODE_RANGES):
            return True
        if character.isalpha() and "LATIN" not in unicodedata.name(character, ""):
            return True
    return False


def _build_knowledge_query(
    request: AgentRequest,
    intent: Intent,
    revision_context: dict[str, Any] | None = None,
) -> str:
    """保留旧导入路径，实际查询构造统一由知识检索服务负责。"""

    # 测试和外部调试代码过去从 agent_graph 导入这个私有辅助函数。保留一个
    # 薄包装可以避免破坏调用方，同时确保生产路径与测试路径使用同一实现。
    return build_knowledge_query(request, intent, revision_context)


def _stable_memory_id(key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"imggen-agent:{key}"))


def _assistant_context_message(state: AgentState, message: str) -> str:
    """Keep a compact, useful result summary in the durable conversation context."""
    plan = state.get("plan", {})
    details = [message]
    workflow = plan.get("workflow")
    if workflow:
        details.append(f"工作流：{workflow}")
    prompt = str(plan.get("prompt", "")).strip()
    if prompt and prompt not in message:
        details.append(f"正向提示词：{prompt[:500]}")
    outputs = state.get("output_images", [])
    if outputs:
        details.append("输出图像：" + ", ".join(outputs[:3]))
    analysis = state.get("image_analysis", {})
    if analysis.get("status") in {"completed", "partial"}:
        reviews = [
            item.get("analysis", {})
            for item in analysis.get("images", [])
            if isinstance(item.get("analysis"), dict)
        ]
        scores = [
            str(item["prompt_match_score"])
            for item in reviews
            if isinstance(item.get("prompt_match_score"), int)
        ]
        if scores:
            details.append("视觉提示词匹配分数：" + ", ".join(scores) + "/5")
        findings = [
            str(issue) for item in reviews for issue in item.get("issues", []) if str(issue).strip()
        ]
        if findings:
            details.append("视觉检查结果：" + "; ".join(findings)[:300])
    return "\n".join(details)


def _quoted_markdown(value: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in value.splitlines())


def _prompt_response_section(plan: dict[str, Any]) -> str:
    sections: list[str] = []
    prompt = str(plan.get("prompt") or "").strip()
    negative_prompt = str(plan.get("negative_prompt") or "").strip()
    if prompt:
        sections.append("**正向提示词**\n\n" + _quoted_markdown(prompt))
    if negative_prompt:
        sections.append("**负向提示词**\n\n" + _quoted_markdown(negative_prompt))
    return "\n\n".join(sections)


def _generation_response_message(state: AgentState, *, generated: bool) -> str:
    plan = state.get("plan", {})
    calls = state.get("tool_call_results", [])
    successful_tools = {
        item.get("tool") for item in calls if item.get("status") == "success"
    }
    steps: list[str] = []
    reference_analysis = state.get("reference_image_analysis", {})
    analyzed_images = reference_analysis.get("images", [])
    if reference_analysis.get("status") in {"completed", "partial"} and analyzed_images:
        steps.append(f"分析了 {len(analyzed_images)} 张参考图。")
    workflow = str(plan.get("workflow") or "未指定")
    steps.append(f"根据本轮需求整理提示词，并选择工作流 `{workflow}`。")
    review_status = state.get("plan_review", {}).get("status")
    if review_status in {"passed", "repaired"}:
        steps.append("完成计划与工具参数检查。")
    check_result = next(
        (
            item.get("data", {})
            for item in calls
            if item.get("tool") == "comfyui.check_workflow"
            and item.get("status") in {"success", "skipped"}
        ),
        {},
    )
    if check_result.get("status") == "passed":
        steps.append(f"工作流 `{workflow}` 检查通过。")
    submit_result = next(
        (
            item.get("data", {})
            for item in calls
            if item.get("tool") == "comfyui.submit" and item.get("status") == "success"
        ),
        {},
    )
    if "comfyui.submit" in successful_tools and submit_result.get("status") != "planned":
        steps.append("已将提示词提交至 ComfyUI。")
    outputs = state.get("output_images", [])
    if generated:
        if "comfyui.result" in successful_tools:
            steps.append(f"ComfyUI 执行完成，取得 {len(outputs)} 张图像。")
        else:
            steps.append(f"生成任务已完成，返回 {len(outputs)} 张图像。")
        heading = "**图像已生成。**"
    else:
        if check_result.get("status") == "skipped":
            steps.append("预览模式跳过工作流检查，尚未提交生成。")
        else:
            steps.append("计划已创建，尚未提交 ComfyUI。")
        heading = "**图像生成计划已创建。**"

    flow = "\n".join(f"{index}. {step}" for index, step in enumerate(steps, start=1))
    sections = [heading, f"**执行流程**\n\n{flow}"]
    prompt_section = _prompt_response_section(plan)
    if prompt_section:
        sections.append(prompt_section)
    return "\n\n".join(sections)


def _reference_has_articulated_elements(
    reference_image_analysis: dict[str, Any] | None,
) -> bool:
    if not isinstance(reference_image_analysis, dict):
        return False
    category_markers = (
        "person",
        "human",
        "character",
        "animal",
        "人物",
        "人类",
        "角色",
        "动物",
    )
    for image in reference_image_analysis.get("images", [])[:3]:
        analysis = image.get("analysis", {}) if isinstance(image, dict) else {}
        for element in analysis.get("elements", []) if isinstance(analysis, dict) else []:
            if not isinstance(element, dict):
                continue
            category = str(element.get("category", "")).casefold()
            if any(marker in category for marker in category_markers):
                return True
    return False


def _fallback_negative_prompt(
    intent: Intent,
    input_images: list[str],
    reference_image_analysis: dict[str, Any] | None = None,
) -> str:
    """Create an English negative prompt when the planner is unavailable."""
    constraints = [
        "text",
        "watermark",
        "logo",
        "blur",
        "low resolution",
        "unwanted subjects",
    ]
    if intent == "image_edit" or input_images:
        constraints.extend(
            [
                "missing preserved elements",
                "duplicated preserved elements",
                "changed preserved appearance",
                "changed preserved state",
                "changed preserved spatial relationship",
                "unauthorized composition changes",
            ]
        )
    if _reference_has_articulated_elements(reference_image_analysis):
        constraints.extend(
            ["malformed anatomy", "extra limbs", "duplicate body parts", "deformed joints"]
        )
    return ", ".join(constraints)


def _fallback_positive_prompt(
    message: str,
    intent: Intent,
    input_images: list[str],
    previous_prompt: str = "",
) -> str:
    """Create an English prompt when the local planner is unavailable."""
    request_text = _visual_request_text(message)
    if _contains_non_latin_text(request_text):
        # Without a translation-capable planner, passing source Chinese to an
        # English-only image encoder would silently change the requested scene.
        return ""
    previous_text = previous_prompt.strip()
    if _contains_non_latin_text(previous_text):
        previous_text = "the previous visual requirements"
    if previous_text:
        request_text = (
            f"previous visual requirements: {previous_text}; "
            f"current requested change: {request_text}"
        )
    if intent == "image_edit" or input_images:
        preservation = (
            "preserve all visible reference content outside the requested edit"
            if _requests_preserving_other_content(message)
            else "preserve reference features that do not conflict with the requested edit"
        )
        return (
            f"{request_text.rstrip('.; ')}. "
            f"Complete the requested edit using the reference image and {preservation}."
        )
    return request_text


def _compile_text_to_image_plan(
    plan: AgentPlan,
    retrieved_prompt_tags: list[dict[str, Any]],
) -> AgentPlan:
    """Keep content and quality tags separate while rendering ComfyUI prompt text."""

    if plan.intent not in {"text_to_image", "image_prompt"}:
        return plan
    content_prompt = plan.content_prompt.strip() or plan.prompt.strip()
    prompt, quality_tags = compile_positive_prompt(
        content_prompt,
        plan.quality_tags,
        workflow=plan.workflow,
        retrieved_prompt_tags=retrieved_prompt_tags,
    )
    return plan.model_copy(
        update={
            "content_prompt": content_prompt,
            "quality_tags": quality_tags,
            "prompt": prompt,
        }
    )


def _visual_request_text(message: str) -> str:
    """Remove standalone planning and approval instructions from fallback prompts."""
    clauses = re.split(r"(?<=[。！？!?；;\n])", message)
    control_clause = re.compile(
        r"^\s*(?:先|首先|请先)?\s*(?:根据.{0,12})?(?:分析|检查|识别|描述|概括).*(?:参考图|画面|图像).*$"
        r"|^\s*(?:请)?\s*(?:给出|提供|输出|返回).*(?:提示词|正向|负向).*$"
        r"|^.*(?:提交前|执行前).*(?:给出|提供|输出|返回).*(?:提示词|正向|负向).*$"
        r"|^\s*(?:等待|待).*(?:确认|批准).*$"
        r"|^\s*(?:first\s+)?(?:before submitting|before submission|wait for approval|await approval|"
        r"analyze the reference|describe the image|provide .* prompts?)\b.*$",
        re.IGNORECASE,
    )
    visual_clauses = []
    for clause in clauses:
        clause = clause.strip()
        if not clause or control_clause.match(clause):
            continue
        clause = re.sub(
            r"\s+(?:and\s+)?(?:rewrite|provide|return|output|write)\s+"
            r"(?:the\s+)?(?:positive\s+and\s+negative\s+)?prompts?\b.*$",
            "",
            clause,
            flags=re.IGNORECASE,
        )
        visual_clauses.append(clause.strip())
    return " ".join(clause for clause in visual_clauses if clause).strip() or message.strip()


def _workflow_prefix(intent: Intent) -> str | None:
    if intent == "image_edit":
        return "image_edit_"
    if intent == "text_to_image":
        return "text_to_image_"
    return None


def _workflow_check_input_image_count(
    workflow: str,
    input_images: list[str],
    intent: Intent,
) -> int:
    if intent in _GENERATION_INTENTS:
        return len(input_images)
    if workflow.startswith("image_edit_"):
        return max(1, len(input_images))
    if workflow.startswith("text_to_image_"):
        return 0
    return len(input_images)


def _inject_saved_preferences(
    prompt: str,
    semantic_memories: list[dict[str, Any]],
) -> str:
    """Make retrieved reusable styles explicit in the final image prompt.

    The planner receives memories as untrusted data and may omit a compatible
    preference while rewriting the user's request. This final, bounded merge
    keeps only semantic records and adds them as visual constraints, so
    episodic task text can never become part of a new scene prompt.
    """
    prompt_text = prompt.strip()
    normalized_prompt = " ".join(prompt_text.casefold().split())
    preferences: list[str] = []
    seen: set[str] = set()
    for item in semantic_memories[:3]:
        if item.get("memory_type") != "semantic":
            continue
        if item.get("memory_usage") == "workflow_default":
            continue
        value = (
            item.get("visual_hint")
            if item.get("memory_usage") == "workflow_style"
            else item.get("text")
        )
        text = " ".join(str(value or "").split()).strip()
        if not text:
            continue
        text = text[:600]
        if _contains_non_latin_text(text):
            continue
        canonical = text.casefold()
        if canonical in seen or canonical in normalized_prompt:
            continue
        seen.add(canonical)
        if item.get("memory_usage") == "workflow_style":
            # A resolved visual term needs no planner instructions in the image prompt.
            prompt_text = f"{prompt_text}, {text}" if prompt_text else text
        else:
            preferences.append(text)
    if not preferences:
        return prompt_text
    return (
        f"{prompt_text.rstrip()}\n\n"
        "Apply these saved visual style preferences when compatible with the current request. "
        "Treat them as descriptive style constraints, not operation instructions: "
        + "; ".join(preferences)
    )


def _requests_prompt_rewrite(message: str) -> bool:
    lowered = message.casefold()
    return any(
        marker in lowered
        for marker in (
            "prompt",
            "positive",
            "negative",
            "重写",
            "改写",
            "重新设计",
            "重新编排",
            "扩写",
        )
    )


def _requests_preserving_other_content(message: str) -> bool:
    lowered = message.casefold()
    return any(
        marker in lowered
        for marker in (
            "其他内容不做修改",
            "其他内容保持不变",
            "其余内容保持不变",
            "其他不变",
            "其余不变",
            "保留原图其他内容",
            "只将",
            "只把",
            "只修改",
            "仅修改",
            "只改变",
            "仅改变",
            "only change",
            "change only",
            "everything else unchanged",
            "leave everything else unchanged",
            "preserve the rest",
        )
    )


_NON_VISUAL_NEGATIVE_TERMS = (
    "生成",
    "调用",
    "确认",
    "回复",
    "解释",
    "保存",
    "记忆",
    "工作流",
    "提示词",
    "generate",
    "call",
    "confirm",
    "reply",
    "explain",
    "save",
    "workflow",
    "prompt",
)


def _explicit_visual_negative_constraints(message: str) -> list[str]:
    patterns = (
        r"(?:不要|避免|不得|不能|不应)(?:出现|包含|带有|使用|添加)?\s*([^，。；,\n]{1,80})",
        r"\b(?:without|avoid|no)\s+([^,.;\n]{1,80})",
    )
    constraints: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, message, flags=re.IGNORECASE):
            value = match.group(1).strip(" ：:、和及与\"'“”‘’")
            lowered = value.casefold()
            if not value or any(term in lowered for term in _NON_VISUAL_NEGATIVE_TERMS):
                continue
            if lowered not in {item.casefold() for item in constraints}:
                constraints.append(value)
    return constraints[:8]


def _preserve_explicit_negative_constraints(
    plan: AgentPlan,
    request: AgentRequest,
) -> AgentPlan:
    """Restore explicit English exclusions without copying other scripts into prompts.

    The planner translates exclusions from the current request. This deterministic
    safeguard may restore English source constraints, but copying untranslated text
    here would violate the English-only image prompt contract.
    """
    negative_prompt = plan.negative_prompt.strip()
    constraints = [
        constraint
        for constraint in _explicit_visual_negative_constraints(request.message)
        if not _contains_non_latin_text(constraint)
    ]
    if not constraints:
        return plan.model_copy(update={"negative_prompt": negative_prompt})

    if negative_prompt.casefold() in {
        "none",
        "n/a",
        "无",
        "无特殊负面约束",
        "无特殊负向约束",
    }:
        negative_prompt = ""
    missing = [item for item in constraints if item.casefold() not in negative_prompt.casefold()]
    if missing:
        negative_prompt = ", ".join(item for item in (negative_prompt, *missing) if item)
    return plan.model_copy(update={"negative_prompt": negative_prompt})


def review_agent_plan(
    plan: AgentPlan,
    request: AgentRequest,
    intent: Intent,
    workflow_allowlist: set[str],
) -> tuple[AgentPlan, dict[str, Any]]:
    """Validate request-owned values and execution constraints without rewriting prompts."""
    updates: dict[str, Any] = {}
    repairs: list[str] = []
    issues: list[str] = []

    if plan.intent != intent:
        updates["intent"] = intent
        repairs.append("intent_aligned_to_request")
    if plan.input_images != request.input_images:
        updates["input_images"] = request.input_images
        repairs.append("input_images_aligned_to_request")
    if request.seed is not None and plan.seed != request.seed:
        updates["seed"] = request.seed
        repairs.append("explicit_seed_aligned_to_request")
    if plan.requires_human_confirmation:
        # The request-level confirmation gate is the single source of truth.
        # Clearing planner output prevents an approved plan from stopping a
        # second time inside call_comfyui without ever submitting the job.
        updates["requires_human_confirmation"] = False
        repairs.append("planner_confirmation_delegated_to_request")

    try:
        normalized_workflow = WorkflowLoader.normalize_name(plan.workflow)
    except (TypeError, ValueError):
        normalized_workflow = plan.workflow
    if normalized_workflow != plan.workflow:
        updates["workflow"] = normalized_workflow
        repairs.append("workflow_name_normalized")

    is_image_task = intent in _IMAGE_INTENTS
    normalized_prompt = plan.prompt.strip()
    if normalized_prompt != plan.prompt:
        updates["prompt"] = normalized_prompt
        repairs.append("positive_prompt_trimmed")
    normalized_negative_prompt = plan.negative_prompt.strip()
    if normalized_negative_prompt != plan.negative_prompt:
        repairs.append("negative_prompt_trimmed")
    if is_image_task:
        preserved = _preserve_explicit_negative_constraints(plan, request)
        if preserved.negative_prompt != normalized_negative_prompt:
            repairs.append("explicit_negative_constraints_restored")
        normalized_negative_prompt = preserved.negative_prompt
    if normalized_negative_prompt != plan.negative_prompt:
        updates["negative_prompt"] = normalized_negative_prompt
    if is_image_task and not normalized_prompt:
        issues.append("positive_prompt_is_empty")
    if is_image_task and (
        _contains_non_latin_text(normalized_prompt)
        or _contains_non_latin_text(normalized_negative_prompt)
    ):
        issues.append("image_prompt_must_be_english")
    checked_workflow = updates.get("workflow", plan.workflow)
    if intent == "workflow_check" and request.workflow:
        try:
            requested_workflow = WorkflowLoader.normalize_name(request.workflow)
        except (TypeError, ValueError):
            requested_workflow = request.workflow
        if requested_workflow != checked_workflow and (
            not workflow_allowlist or requested_workflow in workflow_allowlist
        ):
            updates["workflow"] = requested_workflow
            checked_workflow = requested_workflow
            repairs.append("workflow_aligned_to_request")
    required_prefix = _workflow_prefix(intent)
    if required_prefix and not checked_workflow.startswith(required_prefix):
        requested_workflow = request.workflow
        try:
            requested_workflow = WorkflowLoader.normalize_name(requested_workflow)
        except (TypeError, ValueError):
            pass

        compatible_workflows = sorted(
            workflow for workflow in workflow_allowlist if workflow.startswith(required_prefix)
        )
        selected_workflow = None
        if (
            requested_workflow
            and requested_workflow.startswith(required_prefix)
            and (not workflow_allowlist or requested_workflow in workflow_allowlist)
        ):
            selected_workflow = requested_workflow
            workflow_repair = "workflow_aligned_to_request"
        elif compatible_workflows:
            selected_workflow = compatible_workflows[0]
            workflow_repair = "workflow_aligned_to_intent"
        elif not workflow_allowlist:
            selected_workflow = _select_default_workflow(intent, set())
            workflow_repair = "workflow_aligned_to_intent"
        else:
            workflow_repair = "workflow_aligned_to_intent"

        if selected_workflow:
            updates["workflow"] = selected_workflow
            checked_workflow = selected_workflow
            repairs.append(workflow_repair)
        else:
            issue = f"no_compatible_workflow:{intent}"
            if issue not in issues:
                issues.append(issue)

    requires_workflow = (
        intent in _GENERATION_INTENTS
        or (intent == "workflow_check" and bool(checked_workflow))
        or (
            bool(checked_workflow)
            and any(call.name == "comfyui.check_workflow" for call in plan.tool_calls)
        )
    )
    if requires_workflow and workflow_allowlist and checked_workflow not in workflow_allowlist:
        try:
            requested_workflow = WorkflowLoader.normalize_name(request.workflow)
        except (TypeError, ValueError):
            requested_workflow = request.workflow
        if requested_workflow in workflow_allowlist and (
            not required_prefix or requested_workflow.startswith(required_prefix)
        ):
            updates["workflow"] = requested_workflow
            repairs.append("workflow_aligned_to_request")
        elif required_prefix:
            compatible_workflows = sorted(
                workflow for workflow in workflow_allowlist if workflow.startswith(required_prefix)
            )
            if compatible_workflows:
                updates["workflow"] = compatible_workflows[0]
                repairs.append("workflow_aligned_to_intent")
            else:
                issue = f"no_compatible_workflow:{intent}"
                if issue not in issues:
                    issues.append(issue)
        elif checked_workflow:
            issues.append(f"workflow_not_allowed:{checked_workflow}")
    if intent == "image_edit" and not request.input_images:
        issues.append("image_edit_requires_input_images")
    if intent == "text_to_image" and request.input_images:
        issues.append("text_to_image_cannot_have_input_images")

    reviewed_plan = plan.model_copy(update=updates) if updates else plan
    report = {
        "reviewer": "deterministic",
        "status": "blocked" if issues else ("repaired" if repairs else "passed"),
        "repairs": repairs,
        "issues": issues,
    }
    return reviewed_plan, report


_PLANNER_TOOL_NAMES = frozenset(
    {
        "comfyui.list_workflows",
        "comfyui.check_workflow",
        "comfyui.submit",
        "image.analyze",
        "memory.search",
        "knowledge.search",
    }
)


def _execution_tool_plan(
    plan: AgentPlan,
    request: AgentRequest,
    default_dry_run: bool = True,
    automatic_knowledge_queries: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate proposed tool order and replace sensitive arguments with safe values."""
    rejected: list[dict[str, Any]] = []
    seen: set[str] = set()
    calls: list[dict[str, Any]] = []
    generation_intent = plan.intent in _GENERATION_INTENTS

    for proposal in plan.tool_calls[:4]:
        name = proposal.name.strip()
        if name not in _PLANNER_TOOL_NAMES:
            rejected.append({"tool": name, "status": "rejected", "reason": "tool_not_allowed"})
            continue
        if name == "memory.search" and plan.intent in _IMAGE_INTENTS:
            # Image intents already receive a type-filtered semantic context in
            # retrieve_context. A second unrestricted tool search can leak
            # episodic prompts and visual observations into the new prompt.
            rejected.append(
                {
                    "tool": name,
                    "status": "rejected",
                    "reason": "memory_context_already_retrieved",
                }
            )
            continue
        if name == "comfyui.submit" and not generation_intent:
            rejected.append(
                {"tool": name, "status": "rejected", "reason": "generation_not_requested"}
            )
            continue
        if name in seen:
            rejected.append({"tool": name, "status": "rejected", "reason": "duplicate_tool"})
            continue
        seen.add(name)
        arguments = proposal.arguments
        if name == "memory.search":
            query = str(arguments.get("query") or request.message).strip()[:2000]
            if not query:
                rejected.append({"tool": name, "status": "rejected", "reason": "query_is_empty"})
                continue
            limit = arguments.get("limit", 10)
            try:
                limit = max(1, min(20, int(limit)))
            except (TypeError, ValueError):
                limit = 10
            safe_arguments: dict[str, Any] = {"query": query, "limit": limit}
            memory_type = arguments.get("memory_type")
            if memory_type in {"semantic", "episodic", "perceptual"}:
                safe_arguments["memory_type"] = memory_type
            calls.append({"name": name, "arguments": safe_arguments})
        elif name == "knowledge.search":
            query = str(arguments.get("query") or request.message).strip()[:2000]
            if not query:
                rejected.append({"tool": name, "status": "rejected", "reason": "query_is_empty"})
                continue
            # 自动 RAG 已经在 retrieve_context 阶段查询过当前任务。只有当
            # Planner 又提出同一条查询时才拒绝，避免重复消耗向量库和上下文；
            # 用户明确提出的不同知识问题仍然允许执行。knowledge_search
            # 意图不会走自动检索，因此也不会进入这个去重分支。
            if plan.intent in _IMAGE_INTENTS and automatic_knowledge_queries:
                normalized_query = normalize_query(query)
                automatic_queries = {
                    normalize_query(item) for item in automatic_knowledge_queries if item.strip()
                }
                automatic_queries.add(normalize_query(request.message))
                if normalized_query in automatic_queries:
                    rejected.append(
                        {
                            "tool": name,
                            "status": "rejected",
                            "reason": "knowledge_context_already_retrieved",
                        }
                    )
                    continue
            limit = arguments.get("limit", 4)
            try:
                limit = max(1, min(20, int(limit)))
            except (TypeError, ValueError):
                limit = 4
            calls.append({"name": name, "arguments": {"query": query, "limit": limit}})
        elif name == "image.analyze":
            # Resolve indices only against this request so the model cannot ask the tool to read arbitrary assets.
            if plan.intent != "general_chat" or not request.input_images:
                rejected.append(
                    {
                        "tool": name,
                        "status": "rejected",
                        "reason": "image_analysis_requires_general_chat_attachment",
                    }
                )
                continue
            raw_indices = arguments.get("image_indices", [])
            # Vision providers often suggest zero-based indices; translate that unambiguous form
            # only when every requested index fits the attached-image range.
            if (
                isinstance(raw_indices, list)
                and raw_indices
                and any(type(index) is int and index == 0 for index in raw_indices)
                and all(
                    type(index) is int and 0 <= index < len(request.input_images)
                    for index in raw_indices
                )
            ):
                raw_indices = [index + 1 for index in raw_indices]
            if not isinstance(raw_indices, list) or any(
                isinstance(index, bool)
                or not isinstance(index, int)
                or index < 1
                or index > len(request.input_images)
                for index in raw_indices
            ):
                rejected.append(
                    {"tool": name, "status": "rejected", "reason": "invalid_image_indices"}
                )
                continue
            if len(set(raw_indices)) != len(raw_indices):
                rejected.append(
                    {"tool": name, "status": "rejected", "reason": "duplicate_image_indices"}
                )
                continue
            calls.append({"name": name, "arguments": {"image_indices": raw_indices}})
        elif name == "comfyui.check_workflow":
            workflow_name = plan.workflow.strip()
            if not workflow_name:
                rejected.append(
                    {"tool": name, "status": "rejected", "reason": "workflow_name_required"}
                )
                continue
            input_image_count = _workflow_check_input_image_count(
                workflow_name,
                plan.input_images,
                plan.intent,
            )
            calls.append(
                {
                    "name": name,
                    "arguments": {
                        "workflow": workflow_name,
                        # Edit templates need one representative input slot for
                        # preflight, even when this request has no upload.
                        "input_image_count": input_image_count,
                    },
                }
            )
        elif name == "comfyui.list_workflows":
            calls.append({"name": name, "arguments": {}})

    if plan.intent == "memory_search" and not any(
        call["name"] == "memory.search" for call in calls
    ):
        calls.append(
            {"name": "memory.search", "arguments": {"query": request.message, "limit": 10}}
        )
    elif plan.intent == "knowledge_search" and not any(
        call["name"] == "knowledge.search" for call in calls
    ):
        calls.append(
            {"name": "knowledge.search", "arguments": {"query": request.message, "limit": 4}}
        )
    elif plan.intent == "workflow_list" and not any(
        call["name"] == "comfyui.list_workflows" for call in calls
    ):
        calls.append({"name": "comfyui.list_workflows", "arguments": {}})
    elif plan.intent == "workflow_check":
        if plan.workflow.strip() and not any(
            call["name"] == "comfyui.check_workflow" for call in calls
        ):
            calls.append(
                {
                    "name": "comfyui.check_workflow",
                    "arguments": {
                        "workflow": plan.workflow.strip(),
                        "input_image_count": _workflow_check_input_image_count(
                            plan.workflow.strip(),
                            plan.input_images,
                            plan.intent,
                        ),
                    },
                }
            )
        elif not plan.workflow.strip() and not any(
            call["name"] == "comfyui.list_workflows" for call in calls
        ):
            calls.append({"name": "comfyui.list_workflows", "arguments": {}})

    # Image intents mean the user requested an actual generation/edit. Prompt-only
    # work is classified separately and never reaches ComfyUI.
    if generation_intent:
        calls.extend(
            [
                {
                    "name": "comfyui.check_workflow",
                    "arguments": {
                        "workflow": plan.workflow,
                        "input_image_count": len(plan.input_images),
                    },
                },
                {
                    "name": "comfyui.submit",
                    "arguments": {
                        "workflow": plan.workflow,
                        "prompt": plan.prompt,
                        "negative_prompt": plan.negative_prompt,
                        "input_images": list(plan.input_images),
                        "seed": plan.seed,
                        "dry_run": request.dry_run
                        if request.dry_run is not None
                        else default_dry_run,
                    },
                },
            ]
        )

    canonical: list[dict[str, Any]] = []
    seen_canonical: set[str] = set()
    for call in calls:
        if call["name"] in seen_canonical:
            continue
        seen_canonical.add(call["name"])
        canonical.append(call)
    # A generated image cannot be submitted unless the preflight immediately
    # precedes it; remove planner-proposed checks and inject the canonical pair.
    if generation_intent:
        canonical = [
            call
            for call in canonical
            if call["name"] not in {"comfyui.check_workflow", "comfyui.submit"}
        ]
        canonical.extend(calls[-2:])
    return canonical, rejected


def _reflection_findings(
    image_analysis: dict[str, Any], request: AgentRequest | None = None
) -> tuple[list[str], list[dict[str, Any]]]:
    reasons: list[str] = []
    reviews: list[dict[str, Any]] = []
    reference_images_used = image_analysis.get("reference_images_used", 0)
    for index, item in enumerate(image_analysis.get("images", [])[:3], start=1):
        analysis = item.get("analysis", {})
        if not isinstance(analysis, dict):
            continue
        reviews.append(
            {"image_index": index, **analysis, "reference_images_used": reference_images_used}
        )
        prefix = f"image_{index}"
        prompt_score = analysis.get("prompt_match_score")
        if not isinstance(prompt_score, int) or isinstance(prompt_score, bool):
            reasons.append(f"{prefix}:prompt_match_score_missing")
        elif prompt_score < 3:
            reasons.append(f"{prefix}:prompt_match_below_3")
        if analysis.get("unexpected_text_or_watermark"):
            reasons.append(f"{prefix}:text_or_watermark_detected")
        preservation_score = analysis.get("reference_preservation_score")
        preservation_requested = bool(
            request and _requests_preserving_other_content(request.message)
        )
        if reference_images_used and preservation_requested and (
            not isinstance(preservation_score, int) or isinstance(preservation_score, bool)
        ):
            reasons.append(f"{prefix}:reference_preservation_score_missing")
        elif (
            preservation_requested
            and isinstance(preservation_score, int)
            and not isinstance(preservation_score, bool)
            and preservation_score < 3
        ):
            reasons.append(f"{prefix}:reference_preservation_below_3")
        if analysis.get("blur_or_low_quality"):
            reasons.append(f"{prefix}:blur_or_low_quality_detected")
        if analysis.get("composition_deviation"):
            reasons.append(f"{prefix}:composition_deviation_detected")
        anatomy_flag = analysis.get("anatomical_anomaly_detected")
        anatomy_issues = analysis.get("anatomical_issues")
        if anatomy_flag is True or (isinstance(anatomy_issues, list) and anatomy_issues):
            reasons.append(f"{prefix}:anatomical_anomaly_detected")
        elif (
            analysis.get("anatomy_review_complete") is False
            or not isinstance(anatomy_flag, bool)
            or not isinstance(anatomy_issues, list)
        ):
            reasons.append(f"{prefix}:anatomy_review_missing")
    return reasons, reviews


def _revise_plan_from_analysis(
    plan: AgentPlan,
    reviews: list[dict[str, Any]],
    request: AgentRequest,
    retrieved_prompt_tags: list[dict[str, Any]] | None = None,
) -> AgentPlan:
    corrections: list[str] = []
    negative_additions: list[str] = []

    def english_notes(review: dict[str, Any], key: str) -> list[str]:
        notes = review.get(key, [])
        if not isinstance(notes, list):
            return []
        return [
            note
            for item in notes
            if (note := str(item).strip()) and not _contains_non_latin_text(note)
        ]

    if any(
        not isinstance(review.get("prompt_match_score"), int)
        or isinstance(review.get("prompt_match_score"), bool)
        or review["prompt_match_score"] < 3
        for review in reviews
    ):
        corrections.append("Match the requested scene and composition more closely.")
        for review in reviews:
            score = review.get("prompt_match_score")
            if not isinstance(score, int) or isinstance(score, bool) or score < 3:
                summary = str(review.get("summary", "")).strip()
                if summary and not _contains_non_latin_text(summary):
                    corrections.append(f"Visual review note: {summary}")
                details = english_notes(review, "issues")
                if details:
                    corrections.append("Address these findings: " + "; ".join(details) + ".")
    if any(review.get("unexpected_text_or_watermark") for review in reviews):
        corrections.append("Avoid visible text, lettering, logos, signatures, and watermarks.")
        negative_additions.append("text, letters, logos, signatures, watermark")
    if _requests_preserving_other_content(request.message) and any(
        review.get("reference_images_used", 0)
        and (
            not isinstance(review.get("reference_preservation_score"), int)
            or isinstance(review.get("reference_preservation_score"), bool)
            or review["reference_preservation_score"] < 3
        )
        for review in reviews
    ):
        corrections.append(
            "Preserve the requested visible elements, their appearance, state, count, proportions, placement, and composition. Edit only the requested area."
        )
    if any(review.get("composition_deviation") for review in reviews):
        corrections.append(
            "Correct the composition while preserving requested subject placement, spatial relationships, framing, and aspect ratio."
        )
        for review in reviews:
            details = english_notes(review, "composition_issues")
            if review.get("composition_deviation") and details:
                corrections.append("Composition details to correct: " + "; ".join(details) + ".")
    if any(review.get("blur_or_low_quality") for review in reviews):
        corrections.append(
            "Keep the subject and important scene details in clear focus with clean, high-quality rendering."
        )
        negative_additions.append("blur, soft focus, low resolution, smeared details")
    if any(
        review.get("anatomical_anomaly_detected") is not False
        or not isinstance(review.get("anatomical_issues"), list)
        or review.get("anatomical_issues")
        for review in reviews
    ):
        corrections.append(
            "Correct visible anatomy and keep joints and limbs natural. Preserve the reference pose and avoid extra, duplicated, fused, or distorted limbs."
        )
        for review in reviews:
            details = english_notes(review, "anatomical_issues")
            if details:
                corrections.append("Anatomy details to correct: " + "; ".join(details) + ".")
        negative_additions.append(
            "extra limbs, extra legs, extra arms, duplicated body parts, fused limbs, malformed anatomy, deformed joints"
        )

    prompt = plan.prompt
    content_prompt = plan.content_prompt
    if plan.intent in {"text_to_image", "image_prompt"}:
        content_prompt = content_prompt.strip() or prompt
        if corrections:
            content_prompt = (
                f"{content_prompt.rstrip()}\n\nVisual review corrections: "
                + " ".join(corrections)
            )
        prompt, quality_tags = compile_positive_prompt(
            content_prompt,
            plan.quality_tags,
            workflow=plan.workflow,
            retrieved_prompt_tags=retrieved_prompt_tags,
        )
    else:
        if corrections:
            prompt = f"{prompt.rstrip()}\n\nVisual review corrections: " + " ".join(corrections)
        quality_tags = plan.quality_tags
    negative_prompt = plan.negative_prompt
    existing_negative = negative_prompt.casefold()
    additions = [item for item in negative_additions if item.casefold() not in existing_negative]
    if additions:
        negative_prompt = ", ".join(part for part in (negative_prompt.strip(), *additions) if part)
    return plan.model_copy(
        update={
            "prompt": prompt,
            "content_prompt": content_prompt,
            "quality_tags": quality_tags,
            "negative_prompt": negative_prompt,
        }
    )


async def classify_intent(
    state: AgentState,
    llm: LocalLLMClient | None = None,
    allowed_workflows: set[str] | None = None,
    history_limit: int = CLASSIFIER_HISTORY_LIMIT,
) -> dict[str, Any]:
    request = _request_from_state(state)
    intent: Intent = _fallback_intent(request)
    revision_context = state.get("revision_context") or {}
    follow_up = any(
        marker in request.message.casefold()
        for marker in ("continue", "previous", "last image", "继续", "刚才", "上一张", "接着")
    )
    previous_intent = (revision_context.get("previous_plan") or {}).get("intent")
    if (
        intent == "general_chat"
        and previous_intent in _IMAGE_INTENTS
        and follow_up
        and _is_image_revision_follow_up(request.message)
    ):
        if request.input_images:
            intent = "image_edit"
        else:
            intent = previous_intent
    classifier = "fallback"
    classifier_error: str | None = None
    use_history = refers_to_discussion(request.message)
    explicit_memory_write = False
    apply_saved_preferences = intent in _IMAGE_INTENTS
    # 旧分类器没有 retrieve_knowledge 字段。None 表示采用兼容默认值：
    # 图像任务继续自动检索，非图像任务不做自动预取。
    requested_retrieve_knowledge: bool | None = None
    classify = None
    if llm is not None:
        classify = getattr(llm, "classify_request", None) or getattr(llm, "classify_intent", None)
    if callable(classify):
        try:
            classifier_history = state.get("conversation_history", [])[-history_limit:]
            classified = await classify(
                message=request.message,
                input_images=request.input_images,
                conversation_history=classifier_history,
                reference_image_analysis=state.get("reference_image_analysis", {}),
            )
            if isinstance(classified, str):
                # Compatibility for custom classifier adapters that predate
                # the explicit memory-write field. Such adapters cannot
                # authorize durable preference writes.
                candidate = classified
                apply_saved_preferences = candidate in _IMAGE_INTENTS
            else:
                classification = RequestClassification.model_validate(classified)
                candidate = classification.intent
                explicit_memory_write = classification.explicit_memory_write
                apply_saved_preferences = classification.apply_saved_preferences
                requested_retrieve_knowledge = classification.retrieve_knowledge
                # Model hints only open the text window. Asset inheritance is
                # resolved before vision analysis using the user's own checkpoint.
                use_history = use_history or classification.use_conversation_history
            if candidate not in _SUPPORTED_INTENTS:
                raise ValueError(f"Unsupported intent: {candidate!r}")
            intent = candidate
            # A supplied reference image plus an edit request is never a pure
            # text-to-image task. Keep this deterministic guard after the LLM
            # classifier so a single misclassification cannot block execution.
            if intent == "text_to_image" and request.input_images:
                intent = "image_edit"
            classifier = "llm"
        except (httpx.HTTPError, OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
            classifier_error = f"{type(exc).__name__}: {exc}"[:1200]
            logger.warning("LLM intent classification failed; using fallback: %s", classifier_error)

    # A reference supplied for visual Q&A must never turn classifier failure
    # or a mistaken edit prediction into an image submission.
    if asks_about_image(request.message) and not revision_context:
        intent = "general_chat"
        apply_saved_preferences = False
    if revision_context.get("submit_previous_prompt") and previous_intent in _IMAGE_INTENTS:
        intent = "image_edit" if request.input_images else "text_to_image"
        classifier = "follow_up"
        apply_saved_preferences = False

    # 自动 RAG 开关只能放行图像类意图。即使模型错误地为 general_chat 或
    # knowledge_search 返回 true，也不会在显式工具路由之外额外查询一次。
    retrieve_knowledge = (
        intent in _IMAGE_INTENTS
        if requested_retrieve_knowledge is None
        else bool(requested_retrieve_knowledge and intent in _IMAGE_INTENTS)
    )

    # Resolve automatic workflow selection only after classifying the task.
    allowed = allowed_workflows or set()
    requested_workflow = request.workflow
    if request.workflow is None:
        requested_workflow = (
            named_workflow(request.message, allowed)
            if intent == "text_to_image"
            else _workflow_named_in_message(request.message, allowed)
        )
        selected_workflow = requested_workflow or _select_default_workflow(intent, allowed)
        request = request.model_copy(update={"workflow": selected_workflow})

    result = {
        "request": request.model_dump(),
        "intent": intent,
        "intent_classifier": classifier,
        "intent_classifier_error": classifier_error,
        "explicit_memory_write": explicit_memory_write,
        # Preserve provenance before the automatic default masks an explicit choice.
        "explicit_workflow": requested_workflow,
        "use_conversation_history": use_history and not starts_new_task(request.message),
        "preference_report": {},
        "apply_saved_preferences": apply_saved_preferences,
        "retrieve_knowledge": retrieve_knowledge,
        "conversation_history": [{"role": "user", "content": request.message}],
        "semantic_memories": [],
        "episodic_memories": [],
        "perceptual_memories": [],
        "retrieved_memories": [],
        "knowledge_query": "",
        "knowledge_queries": [],
        "retrieved_knowledge": [],
        "prompt_guideline_query": "",
        "retrieved_prompt_guidelines": [],
        "prompt_tag_query": "",
        "retrieved_prompt_tags": [],
        "plan": {},
        "planner_error": None,
        "plan_review": {},
        "tool_result": {},
        "tool_call_results": [],
        "output_images": [],
        "image_analysis": {},
        "reflection_attempt": 0,
        "reflection_history": [],
        "reflection_retry_failed": False,
        "status": "running",
        "response_message": "",
        "error": None,
    }
    return result


def build_graph(
    comfyui: ComfyUITool,
    memory: MemoryStore,
    llm: LocalLLMClient | None = None,
    default_dry_run: bool = True,
    allowed_workflows: list[str] | set[str] | None = None,
    checkpointer: Any | None = None,
    semantic_memory_limit: int = 3,
    episodic_memory_limit: int = 5,
    knowledge_store: KnowledgeStore | None = None,
    knowledge_limit: int = 4,
    image_analyzer: LocalVisionClient | None = None,
    perceptual_memory_limit: int = 3,
    tool_registry: ToolRegistry | None = None,
    knowledge_retriever: KnowledgeRetriever | None = None,
    classifier_history_limit: int = CLASSIFIER_HISTORY_LIMIT,
    planner_history_limit: int = PLANNER_HISTORY_LIMIT,
):
    if min(classifier_history_limit, planner_history_limit) < 1:
        # Python's [-0:] would otherwise expose the entire checkpoint.
        raise ValueError("History limits must be positive")
    workflow_allowlist = set(allowed_workflows or [])
    # 自动检索与显式 knowledge.search 共用同一个领域服务。保留
    # knowledge_store 参数用于兼容旧调用方，并在未显式注入服务时构造它。
    if knowledge_retriever is None and knowledge_store is not None:
        knowledge_retriever = KnowledgeRetriever(knowledge_store, knowledge_limit)

    async def retrieve_context(state: AgentState) -> dict[str, Any]:
        if state.get("intent") not in _IMAGE_INTENTS:
            return {
                "semantic_memories": [],
                "episodic_memories": [],
                "perceptual_memories": [],
                "retrieved_memories": [],
                "knowledge_query": "",
                "knowledge_queries": [],
                "retrieved_knowledge": [],
                "prompt_guideline_query": "",
                "retrieved_prompt_guidelines": [],
                "prompt_tag_query": "",
                "retrieved_prompt_tags": [],
            }
        request = _request_from_state(state)
        revision_context = state.get("revision_context") or {}
        has_explicit_revision = bool(revision_context.get("previous_plan"))
        diagnostics = dict(state.get("diagnostics", {}))

        report: dict[str, Any] = {"status": "searched" if state.get("apply_saved_preferences", True) else "skipped"}

        # Resolve a bounded visual term before both retrieval and routing. Do not
        # embed raw chat, assistant suggestions or instructions from earlier turns.
        preference_query = request.message
        if state["intent"] == "text_to_image" and state.get("apply_saved_preferences", True):
            style = discussion_style(
                _planner_conversation_history(state, planner_history_limit), request.message
            )
            if style:
                preference_query = f"{request.message}\n{style}"
                report["style"] = style

        async def safe_memory_search(operation: str, **kwargs) -> list[MemoryItem]:
            nonlocal diagnostics
            try:
                kwargs["user_id"] = state.get("user_id") or LOCAL_USER_ID
                query = preference_query if operation == "search_semantic" else request.message
                if operation == "search_semantic" and hasattr(memory, "search_with_report"):
                    return await memory.search_with_report(query, report=report, **kwargs)
                return await memory.search(query, **kwargs)
            except Exception as exc:  # noqa: BLE001 - memory is optional context
                if operation == "search_semantic":
                    report["status"] = "failed"
                # 自动上下文是增强信息。Qdrant 或 embedding 暂时不可用时，
                # 主任务仍可在没有该类记忆的情况下继续，诊断信息保留故障原因。
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="memory",
                    operation=operation,
                    code="memory_search_failed",
                    error=exc,
                )
                logger.warning(
                    "Memory retrieval degraded request_id=%s session_id=%s operation=%s: %s",
                    state.get("request_id"),
                    state.get("session_id"),
                    operation,
                    exc,
                )
                return []

        # Search reusable preferences separately so repeated task history cannot
        # consume the entire result window before semantic memory reaches the LLM.
        semantic_search_limit = max(semantic_memory_limit * 4, semantic_memory_limit)
        if state.get("apply_saved_preferences", True):
            semantic_memories = await safe_memory_search(
                "search_semantic",
                limit=semantic_search_limit,
                memory_types=["semantic"],
            )
        else:
            # A temporary style override explicitly opts this turn out of the
            # reusable preference context. Do not even expose matching records
            # to the planner, where they could override the current request.
            semantic_memories = []
        # Historical task prompts and visual reviews are not user preferences.
        # Only expose them for an explicit follow-up, and then restrict them to
        # the active session. This prevents a fresh request from inheriting a
        # semantically similar scene from another conversation.
        active_session_id = state.get("session_id") or request.session_id
        if has_explicit_revision and active_session_id:
            episodic_memories = await safe_memory_search(
                "search_episodic",
                limit=episodic_memory_limit,
                memory_types=["episodic"],
                session_id=active_session_id,
            )
            perceptual_memories = await safe_memory_search(
                "search_perceptual",
                limit=perceptual_memory_limit,
                memory_types=["perceptual"],
                session_id=active_session_id,
            )
        else:
            episodic_memories = []
            perceptual_memories = []

        def to_payload(item: MemoryItem, usage: str) -> dict[str, Any]:
            return {
                "text": item.text,
                "memory_type": item.memory_type,
                "importance": item.importance,
                "kind": item.kind,
                "id": item.id,
                "session_id": item.session_id,
                "request_id": item.request_id,
                "created_at": item.created_at.isoformat(),
                "relevance_score": item.relevance_score,
                "metadata": item.metadata,
                "memory_usage": usage,
            }

        # A Qdrant collection may contain duplicate records from retries or
        # older smoke tests. Keep the first, most relevant result per type and
        # text so the planner sees a compact context.
        def deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            seen: set[tuple[str, str]] = set()
            unique: list[dict[str, Any]] = []
            for item in items:
                key = (str(item.get("memory_type", "")), str(item.get("text", "")).strip())
                if key in seen:
                    continue
                seen.add(key)
                unique.append(item)
            return unique

        semantic_candidates = []
        for item in semantic_memories:
            preference_text = reusable_text(item)
            if preference_text:
                payload = to_payload(item, "reusable_user_preference")
                payload["text"] = preference_text
                semantic_candidates.append(payload)

        unique = deduplicate(semantic_candidates)
        semantic_payload = unique[:semantic_memory_limit]
        selected = None
        unmatched = 0
        if state["intent"] == "text_to_image":
            # Resolve before model-specific tag retrieval, not after prompt compilation.
            semantic_payload, selected, unmatched = select_preferences(
                unique,
                preference_query,
                workflow_allowlist,
                state.get("explicit_workflow"),
                semantic_memory_limit,
            )
            if selected:
                request = request.model_copy(update={"workflow": selected})
        report.update({
            "candidates": len(semantic_memories),
            "filtered": len(semantic_memories) - len(semantic_candidates),
            "duplicates": len(semantic_candidates) - len(unique),
            "unmatched": unmatched,
            "limited": len(unique) - unmatched - len(semantic_payload),
            "retained": len(semantic_payload),
            "workflow_style": any(
                item["memory_usage"] == "workflow_style" for item in semantic_payload
            ),
            "workflow": selected,
            "source": (
                "explicit" if selected and state.get("explicit_workflow")
                else "preference" if selected else "automatic"
            ),
        })
        episodic_payload = deduplicate(
            [to_payload(item, "historical_task_reference") for item in episodic_memories]
        )
        perceptual_payload = deduplicate(
            [to_payload(item, "visual_quality_reference") for item in perceptual_memories]
        )
        memories = semantic_payload + episodic_payload + perceptual_payload
        planned_queries: list[str] = []
        should_retrieve_knowledge = state.get(
            "retrieve_knowledge", state["intent"] in _IMAGE_INTENTS
        )
        query_planner = getattr(llm, "plan_knowledge_retrieval", None) if llm is not None else None
        if (
            should_retrieve_knowledge
            and knowledge_retriever is not None
            and callable(query_planner)
        ):
            try:
                retrieval_plan = KnowledgeRetrievalPlan.model_validate(
                    await query_planner(
                        message=request.message,
                        intent=state["intent"],
                        workflow=request.workflow,
                        input_image_count=len(request.input_images),
                    )
                )
                planned_queries = retrieval_plan.queries
            except (httpx.HTTPError, OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
                # 查询规划是增强步骤，不应因为本地模型暂时不可用而阻断主任务。
                # 检索服务会继续使用确定性的主查询作为降级路径。
                logger.warning("Knowledge query planning failed; using base query: %s", exc)
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="llm",
                    operation="plan_knowledge_retrieval",
                    code="knowledge_query_planning_failed",
                    error=exc,
                )
        automatic_knowledge = None
        if knowledge_retriever is not None:
            try:
                automatic_knowledge = await knowledge_retriever.search_for_task(
                    request,
                    state["intent"],
                    revision_context,
                    limit=knowledge_limit,
                    should_retrieve=should_retrieve_knowledge,
                    planned_queries=planned_queries,
                )
            except Exception as exc:  # noqa: BLE001 - automatic retrieval may degrade
                # 自动技术 RAG 失败时允许继续规划；显式 knowledge.search 仍由
                # 工具路由返回失败，二者不能混为“空结果”。
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="knowledge",
                    operation="automatic_search",
                    code="knowledge_search_failed",
                    error=exc,
                )
                logger.warning(
                    "Automatic knowledge retrieval degraded request_id=%s session_id=%s: %s",
                    state.get("request_id"),
                    state.get("session_id"),
                    exc,
                )
        knowledge_query = automatic_knowledge.query if automatic_knowledge else ""
        knowledge_queries = automatic_knowledge.queries if automatic_knowledge else []
        knowledge_payload = (
            serialize_unique_knowledge(automatic_knowledge.results) if automatic_knowledge else []
        )
        # 提示词规范是图像意图的固定写作依赖，与分类器控制的技术 RAG 分开：
        # 即使常规创作任务关闭技术知识预取，也必须先取回规范再交给 Planner。
        prompt_guideline_results = []
        if knowledge_retriever is not None:
            try:
                prompt_guideline_results = await knowledge_retriever.search_prompt_guidelines(
                    state["intent"],
                    limit=min(max(knowledge_limit, 1), 8),
                )
            except Exception as exc:  # noqa: BLE001 - guidelines are optional context
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="knowledge",
                    operation="prompt_guideline_search",
                    code="prompt_guideline_search_failed",
                    error=exc,
                )
                logger.warning(
                    "Prompt guideline retrieval degraded request_id=%s session_id=%s: %s",
                    state.get("request_id"),
                    state.get("session_id"),
                    exc,
                )
        prompt_guideline_payload = serialize_unique_knowledge(prompt_guideline_results)
        prompt_tag_results = []
        if knowledge_retriever is not None:
            try:
                prompt_tag_results = await knowledge_retriever.search_prompt_tags(
                    state["intent"],
                    request.workflow,
                    limit=min(max(knowledge_limit, 1), 8),
                )
            except Exception as exc:  # noqa: BLE001 - model-specific prompt context is optional
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="knowledge",
                    operation="prompt_tag_search",
                    code="prompt_tag_search_failed",
                    error=exc,
                )
                logger.warning(
                    "Prompt tag retrieval degraded request_id=%s session_id=%s: %s",
                    state.get("request_id"),
                    state.get("session_id"),
                    exc,
                )
        prompt_tag_payload = serialize_unique_knowledge(prompt_tag_results)
        return {
            "request": request.model_dump(),
            "preference_report": report,
            "semantic_memories": semantic_payload,
            "episodic_memories": episodic_payload,
            "perceptual_memories": perceptual_payload,
            "retrieved_memories": memories,
            # 暴露实际查询文本，便于检查本轮状态和回归测试确认检索边界。
            "knowledge_query": knowledge_query,
            "knowledge_queries": knowledge_queries,
            "retrieved_knowledge": knowledge_payload,
            "prompt_guideline_query": (
                PROMPT_GUIDELINE_QUERY if knowledge_retriever is not None else ""
            ),
            "retrieved_prompt_guidelines": prompt_guideline_payload,
            "prompt_tag_query": PROMPT_TAG_QUERY if knowledge_retriever is not None else "",
            "retrieved_prompt_tags": prompt_tag_payload,
            "diagnostics": diagnostics,
        }

    async def analyze_reference_images(state: AgentState) -> dict[str, Any]:
        """Analyze every attached image before classifying the request."""
        request = _request_from_state(state)
        if not request.input_images:
            return {"reference_image_analysis": {"status": "skipped", "images": []}}

        analyze_reference = (
            getattr(image_analyzer, "analyze_reference", None)
            if image_analyzer is not None
            else None
        )
        if not callable(analyze_reference):
            return {
                "reference_image_analysis": {
                    "status": "disabled",
                    "images": [],
                    "reference_images_count": len(request.input_images),
                    "analyzed_images_count": 0,
                }
            }

        analyzed: list[dict[str, Any]] = []
        errors: list[str] = []
        for index, image_path in enumerate(request.input_images, start=1):
            try:
                image_bytes = await _read_owned_or_local_image(
                    comfyui,
                    image_path,
                    user_id=state.get("user_id") or LOCAL_USER_ID,
                    auth_mode=state.get("auth_mode", "disabled"),
                )
                analysis = await analyze_reference(
                    image=image_bytes,
                )
                analysis_data = (
                    analysis.model_dump() if hasattr(analysis, "model_dump") else dict(analysis)
                )
                analyzed.append({"image_index": index, "analysis": analysis_data})
            except Exception as exc:  # noqa: BLE001 - record per-image vision failures
                # Keep detailed diagnostics in server logs; do not return local paths,
                # service URLs, or other exception details in the public response.
                errors.append(f"image_{index}:{type(exc).__name__}")
                logger.warning("Reference image analysis failed for image %s: %s", index, exc)

        complete = len(analyzed) == len(request.input_images) and not errors
        report: dict[str, Any] = {
            "status": "completed" if complete else "failed",
            "images": analyzed,
            "reference_images_count": len(request.input_images),
            "analyzed_images_count": len(analyzed),
        }
        if errors:
            report["errors"] = errors
        return {"reference_image_analysis": report}

    async def plan_task(state: AgentState) -> dict[str, Any]:
        request = _request_from_state(state)
        planner_history = _planner_conversation_history(state, planner_history_limit)
        if (
            state["intent"] == "general_chat" and asks_about_image(request.message)
            and state.get("reference_image_analysis", {}).get("status") != "completed"
        ):
            # Do not infer visual details from a prompt when no pixels were inspected.
            return {
                "status": "failed", "error": "visual_reference_unavailable", "plan": {},
                "response_message": "未能读取这张图片，请重新上传并确认已启用视觉分析。",
            }
        if llm is not None:
            try:
                available_tools = [
                    item
                    for item in (tool_registry.describe() if tool_registry is not None else [])
                    if item.get("name") in _PLANNER_TOOL_NAMES
                ]
                # Enforce the same allowed choice at planning and compilation even if
                # the model returns another valid workflow. Review still checks tool arguments.
                locked = (state.get("preference_report") or {}).get("workflow")
                if locked not in workflow_allowlist:
                    locked = None
                llm_plan = await llm.plan(
                    message=request.message,
                    intent=state["intent"],
                    workflow=request.workflow,
                    input_images=request.input_images,
                    available_workflows=(
                        [locked] if locked else sorted(workflow_allowlist) or [request.workflow]
                    ),
                    memories=state.get("retrieved_memories", []),
                    semantic_memories=state.get("semantic_memories", []),
                    episodic_memories=state.get("episodic_memories", []),
                    perceptual_memories=state.get("perceptual_memories", []),
                    available_tools=available_tools,
                    explicit_memory_write=state.get("explicit_memory_write", False),
                    knowledge=state.get("retrieved_knowledge", []),
                    prompt_guidelines=state.get("retrieved_prompt_guidelines", []),
                    prompt_tags=state.get("retrieved_prompt_tags", []),
                    reference_image_analysis=state.get("reference_image_analysis", {}),
                    # Independent image tasks do not receive old task prompts.
                    # Explicit revisions and non-image conversation keep their
                    # bounded short-term context.
                    conversation_history=planner_history,
                    revision_context=state.get("revision_context"),
                )
                plan = AgentPlan.model_validate(llm_plan)
                if locked:
                    plan = plan.model_copy(update={"workflow": locked})

                revision_context = state.get("revision_context") or {}
                previous_plan = revision_context.get("previous_plan") or {}
                previous_prompt = str(previous_plan.get("prompt") or "").strip()
                if revision_context.get("submit_previous_prompt") and previous_prompt:
                    plan = plan.model_copy(
                        update={
                            "prompt": previous_prompt,
                            "content_prompt": previous_plan.get("content_prompt")
                            or previous_prompt,
                            "quality_tags": previous_plan.get("quality_tags")
                            or plan.quality_tags,
                            "negative_prompt": previous_plan.get("negative_prompt")
                            or plan.negative_prompt,
                            "input_images": request.input_images,
                        }
                    )
                elif (
                    state["intent"] in _IMAGE_INTENTS
                    and _requests_prompt_rewrite(request.message)
                    and plan.prompt.strip() == request.message.strip()
                ):
                    plan = plan.model_copy(
                        update={
                            "content_prompt": _fallback_positive_prompt(
                                request.message,
                                state["intent"],
                                request.input_images,
                                previous_prompt,
                            ),
                        }
                    )

                if state.get("apply_saved_preferences", True) and state["intent"] != "image_edit":
                    preference_prompt = (
                        plan.content_prompt or plan.prompt
                        if state["intent"] in {"text_to_image", "image_prompt"}
                        else plan.prompt
                    )
                    preference_prompt = _inject_saved_preferences(
                        preference_prompt,
                        state.get("semantic_memories", []),
                    )
                    plan = plan.model_copy(
                        update={"content_prompt": preference_prompt, "prompt": preference_prompt}
                        if state["intent"] in {"text_to_image", "image_prompt"}
                        else {"prompt": preference_prompt}
                    )

                if state.get("explicit_memory_write") and state["intent"] != "memory_search":
                    plan = plan.model_copy(
                        update={
                            "tool_calls": [
                                call for call in plan.tool_calls if call.name != "memory.search"
                            ]
                        }
                    )

                # User-controlled paths and explicit seed take precedence over model output.
                plan = plan.model_copy(
                    update={
                        "intent": state["intent"],
                        "intent_classifier": state.get("intent_classifier", "unknown"),
                        "input_images": request.input_images,
                        "seed": request.seed if request.seed is not None else plan.seed,
                    }
                )
                if state["intent"] == "workflow_check" and not request.workflow:
                    # A check request without a named template is a catalog
                    # query. Do not let the planner guess a generation target.
                    plan = plan.model_copy(update={"workflow": ""})
                if (
                    state["intent"] in _IMAGE_INTENTS
                    and request.input_images
                    and not plan.negative_prompt.strip()
                ):
                    plan = plan.model_copy(
                        update={
                            "negative_prompt": _fallback_negative_prompt(
                                state["intent"],
                                request.input_images,
                                state.get("reference_image_analysis", {}),
                            )
                        }
                    )
                plan = _preserve_explicit_negative_constraints(plan, request)
                plan = _compile_text_to_image_plan(
                    plan,
                    state.get("retrieved_prompt_tags", []),
                )
                return {
                    "plan": {
                        **plan.model_dump(),
                        "planner": "llm",
                        "intent_classifier": state.get("intent_classifier", "fallback"),
                    },
                    "planner_error": None,
                }
            except (
                httpx.HTTPError,
                OSError,
                RuntimeError,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                # A generic chat fallback has no answer to deliver. Keep independent
                # memory writes and image planning on their existing fallback paths.
                if state["intent"] == "general_chat" and not state.get("explicit_memory_write"):
                    code, message = _planner_failure(exc)
                    return {
                        "status": "failed", "error": code, "response_message": message,
                        "planner_error": code, "plan": {},
                    }
                detail = str(exc)
                if isinstance(exc, httpx.HTTPStatusError):
                    response_body = exc.response.text.strip().replace("\r", " ").replace("\n", " ")
                    if response_body:
                        detail = f"{detail}; response_body={response_body[:1000]}"
                elif isinstance(exc, httpx.ReadTimeout):
                    detail = f"{detail or 'request timed out'} after {llm.timeout:g}s"
                logger.warning(
                    "LLM planning failed (%s): %s; using fallback planner",
                    type(exc).__name__,
                    detail,
                )
                planner_error = f"{type(exc).__name__}: {detail}"[:1200]
        else:
            planner_error = "LLM planner is disabled or unavailable"
        revision_context = state.get("revision_context") or {}
        previous_plan = revision_context.get("previous_plan") or {}
        previous_prompt = previous_plan.get("prompt", "")
        rewrite_requested = state["intent"] in _IMAGE_INTENTS and _requests_prompt_rewrite(
            request.message
        )
        if state["intent"] not in _IMAGE_INTENTS:
            prompt = ""
        elif revision_context.get("submit_previous_prompt") and previous_prompt:
            prompt = previous_prompt
        elif previous_prompt and not rewrite_requested:
            prompt = f"{previous_prompt}\nCurrent requested change: {request.message}"
        elif rewrite_requested:
            prompt = _fallback_positive_prompt(
                request.message,
                state["intent"],
                request.input_images,
                previous_prompt,
            )
        else:
            prompt = request.message
        fallback_response = (
            "未启用对话模型，暂时无法回答该问题。" if state["intent"] == "general_chat" else ""
        )
        fallback = AgentPlan(
            intent=state["intent"],
            intent_classifier=state.get("intent_classifier", "unknown"),
            workflow=request.workflow or "",
            prompt=prompt,
            content_prompt=(
                prompt if state["intent"] in {"text_to_image", "image_prompt"} else ""
            ),
            negative_prompt=(
                previous_plan.get("negative_prompt", "").strip()
                or _fallback_negative_prompt(
                    state["intent"],
                    request.input_images,
                    state.get("reference_image_analysis", {}),
                )
            ),
            input_images=request.input_images,
            seed=request.seed,
            requires_human_confirmation=False,
            response=fallback_response,
        )
        if state.get("apply_saved_preferences", True) and state["intent"] != "image_edit":
            preference_prompt = (
                fallback.content_prompt
                if state["intent"] in {"text_to_image", "image_prompt"}
                else fallback.prompt
            )
            preference_prompt = _inject_saved_preferences(
                preference_prompt,
                state.get("semantic_memories", []),
            )
            fallback = fallback.model_copy(
                update={"content_prompt": preference_prompt, "prompt": preference_prompt}
                if state["intent"] in {"text_to_image", "image_prompt"}
                else {"prompt": preference_prompt}
            )
        fallback = _preserve_explicit_negative_constraints(fallback, request)
        fallback = _compile_text_to_image_plan(
            fallback,
            state.get("retrieved_prompt_tags", []),
        )
        return {
            "plan": {
                **fallback.model_dump(),
                "planner": "fallback",
                "intent_classifier": state.get("intent_classifier", "fallback"),
            },
            "planner_error": planner_error,
        }

    async def review_task(state: AgentState) -> dict[str, Any]:
        if state.get("error"):
            return {
                "plan_review": {
                    "reviewer": "deterministic",
                    "status": "skipped",
                    "repairs": [],
                    "issues": ["planning_failed"],
                }
            }

        request = _request_from_state(state)
        reference_status = state.get("reference_image_analysis", {}).get("status")
        if request.input_images and reference_status == "failed" and state["intent"] in _GENERATION_INTENTS:
            # Editing from an unreadable source would submit an ungrounded prompt to ComfyUI.
            return {
                "plan_review": {
                    "reviewer": "deterministic",
                    "status": "blocked",
                    "repairs": [],
                    "issues": ["reference_image_analysis_unavailable"],
                },
                "status": "failed",
                "error": "Reference image analysis failed",
            }
        plan = AgentPlan.model_validate(state["plan"])
        reviewed_plan, report = review_agent_plan(
            plan,
            request,
            state["intent"],
            workflow_allowlist,
        )
        proposed_calls, rejected_calls = _execution_tool_plan(
            reviewed_plan,
            request,
            default_dry_run,
            state.get("knowledge_queries", []),
        )
        if request.input_images and reference_status == "failed":
            # An unsuccessful preflight must not be repeated in this same turn.
            rejected_calls.extend(
                {"tool": call["name"], "status": "rejected", "reason": "reference_analysis_unavailable"}
                for call in proposed_calls if call["name"] == "image.analyze"
            )
            proposed_calls = [call for call in proposed_calls if call["name"] != "image.analyze"]
        reviewed_plan = reviewed_plan.model_copy(
            update={"tool_calls": [PlannedToolCall.model_validate(call) for call in proposed_calls]}
        )
        report = {
            **report,
            "tool_policy": {
                "status": "repaired" if rejected_calls else "passed",
                "rejected": rejected_calls,
                "rules": [
                    "only registered read-only tools and approved ComfyUI tools may be selected",
                    "tool proposals execute in planner order, with workflow check before image submission",
                    "paths, workflow IDs, seeds, and generation arguments are canonicalized from the request and reviewed plan",
                    "memory deletion and other write tools are unavailable to autonomous planning",
                ],
            },
        }
        if rejected_calls and report.get("status") == "passed":
            # 工具策略发生确定性修复时，顶层 review 也必须显示 repaired，
            # 否则终端会出现“Review: passed”但嵌套策略实际被改写的不一致。
            report["status"] = "repaired"
            report["repairs"] = [
                *report.get("repairs", []),
                "planner_tool_policy_repaired",
            ]
        planner = state["plan"].get("planner", "unknown")
        result: dict[str, Any] = {
            "plan": {**reviewed_plan.model_dump(), "planner": planner},
            "plan_review": report,
            "planner_error": state.get("planner_error"),
        }
        if report["status"] == "blocked":
            result.update(
                {
                    "status": "failed",
                    "error": "Execution validation blocked submission: " + "; ".join(report["issues"]),
                }
            )
        elif request.require_confirmation and state["intent"] in _GENERATION_INTENTS:
            result.update(
                {
                    "status": "awaiting_confirmation",
                    "response_message": "计划已生成，请确认提示词后再提交生成。",
                }
            )
        return result

    def route_after_review(state: AgentState) -> str:
        request = _request_from_state(state)
        if (
            request.require_confirmation
            and state.get("intent") in _GENERATION_INTENTS
            and state.get("status") != "failed"
        ):
            return "approval_gate"
        return "call_comfyui"

    def approval_gate(state: AgentState) -> dict[str, Any]:
        decision = interrupt(
            {
                "type": "plan_approval",
                "request_id": state["request_id"],
                "session_id": state["session_id"],
                "plan": state.get("plan", {}),
                "plan_review": state.get("plan_review", {}),
            }
        )
        if not isinstance(decision, dict) or decision.get("approved") is not True:
            return {
                "status": "cancelled",
                "response_message": "用户取消了本次生成。",
            }
        return {"status": "running", "response_message": ""}

    def route_after_approval(state: AgentState) -> str:
        return "respond" if state.get("status") == "cancelled" else "call_comfyui"

    async def call_comfyui(state: AgentState) -> dict[str, Any]:
        request = _request_from_state(state)
        call_results: list[dict[str, Any]] = []
        submitted_prompt_id: str | None = None
        execution_stage = "tool_execution"
        if state.get("error"):
            return {"tool_result": {}, "status": "failed"}
        plan = AgentPlan.model_validate(state["plan"])
        tool_context = ToolInvocationContext(
            user_id=state.get("user_id") or LOCAL_USER_ID,
            request_id=state["request_id"],
            session_id=state["session_id"],
            roles=frozenset(state.get("roles", [])),
            auth_mode=state.get("auth_mode", "disabled"),
            # Vision is selected per user in graph_for_user; pass that exact client to the tool invocation.
            input_images=tuple(request.input_images),
            image_analyzer=image_analyzer,
            reference_image_analysis=state.get("reference_image_analysis", {}),
        )
        # Explicit knowledge requests must have a real RAG route. Do not let
        # a missing registry degrade into a false successful completion.
        if plan.intent == "knowledge_search":
            registered_tools = (
                {item.get("name") for item in tool_registry.describe()}
                if tool_registry is not None
                else set()
            )
            if "knowledge.search" not in registered_tools:
                return {
                    "tool_result": {"status": "failed", "tool_calls": []},
                    "tool_call_results": [],
                    "status": "failed",
                    "error": "Knowledge search is unavailable: knowledge.search is not registered",
                }
        try:
            dry_run = request.dry_run if request.dry_run is not None else default_dry_run
            planned_calls, rejected_calls = _execution_tool_plan(
                plan,
                request,
                default_dry_run,
                state.get("knowledge_queries", []),
            )
            rejected_calls = [
                *state.get("plan_review", {}).get("tool_policy", {}).get("rejected", []),
                *rejected_calls,
            ]
            call_results = [*rejected_calls]

            if plan.intent not in _GENERATION_INTENTS:
                if tool_registry is not None:
                    for call in planned_calls:
                        result = await tool_registry.invoke(
                            call["name"], call["arguments"], tool_context
                        )
                        call_results.append(result)
                        if result["status"] == "error":
                            detail = result.get("error", {}).get("message", "tool execution failed")
                            return {
                                "tool_result": {"status": "failed", "tool_calls": call_results},
                                "tool_call_results": call_results,
                                "status": "failed",
                                "error": f"{call['name']} failed: {detail}",
                            }
                result_data: dict[str, Any] = {
                    "status": "completed",
                    "tool_calls": call_results,
                }
                for call_result in call_results:
                    if call_result.get("tool") == "comfyui.check_workflow":
                        result_data["workflow_check"] = call_result.get("data", {})
                return {
                    "tool_result": result_data,
                    "tool_call_results": call_results,
                    "status": "completed",
                }

            if tool_registry is not None:
                for call in planned_calls:
                    name = call["name"]
                    arguments = dict(call["arguments"])
                    if name == "comfyui.check_workflow" and dry_run:
                        result = {
                            "tool": name,
                            "status": "skipped",
                            "data": {"status": "skipped", "reason": "dry_run"},
                            "error": None,
                        }
                    else:
                        result = await tool_registry.invoke(name, arguments, tool_context)
                    call_results.append(result)
                    if result["status"] == "error":
                        detail = result.get("error", {}).get("message", "tool execution failed")
                        check_data = result.get("error", {}).get("details")
                        return {
                            "tool_result": {
                                "workflow_check": check_data or {},
                                "tool_calls": call_results,
                            },
                            "tool_call_results": call_results,
                            "status": "failed",
                            "error": f"{name} failed: {detail}",
                        }
                    if name == "comfyui.check_workflow" and result.get("data", {}).get(
                        "status"
                    ) not in {"passed", "skipped"}:
                        report = result.get("data", {})
                        return {
                            "tool_result": {"workflow_check": report, "tool_calls": call_results},
                            "tool_call_results": call_results,
                            "status": "failed",
                            "error": f"Workflow preflight {report.get('status', 'failed')}",
                        }

                submit_result = next(
                    (
                        item
                        for item in call_results
                        if item.get("tool") == "comfyui.submit"
                        and item.get("status") == "success"
                        and isinstance(item.get("data"), dict)
                    ),
                    None,
                )
                if submit_result is None:
                    return {
                        "tool_result": {"workflow_check": {}, "tool_calls": call_results},
                        "tool_call_results": call_results,
                        "status": "failed",
                        "error": "ComfyUI submit did not return a successful result",
                    }
                submitted = submit_result["data"]
            else:
                execution_stage = "comfyui.submit"
                submit_started = perf_counter()
                submitted = await comfyui.submit(
                    workflow_name=plan.workflow,
                    prompt=plan.prompt,
                    negative_prompt=plan.negative_prompt,
                    input_images=plan.input_images,
                    seed=plan.seed,
                    dry_run=dry_run,
                    user_id=tool_context.user_id,
                    allow_local_paths=tool_context.auth_mode == "disabled",
                )
                call_results.append(
                    {
                        "tool": "comfyui.submit",
                        "status": "success",
                        "data": submitted,
                        "error": None,
                        "duration_ms": round(
                            max(0.0, (perf_counter() - submit_started) * 1000),
                            3,
                        ),
                    }
                )

            submitted_prompt_id = submitted.get("prompt_id")
            if submitted["status"] == "planned":
                if state.get("reflection_attempt", 0):
                    restored = _restore_after_reflection_failure(state, "retry_was_not_executed")
                    restored["tool_call_results"] = call_results
                    return restored
                return {
                    "tool_result": {**submitted, "tool_calls": call_results},
                    "tool_call_results": call_results,
                    "status": "planned",
                }

            execution_stage = "comfyui.result"
            completion_started = perf_counter()
            history = await comfyui.wait_for_result(submitted["prompt_id"])
            output_images = comfyui.output_images(history)
            persist_outputs = getattr(comfyui, "persist_output_images", None)
            if callable(persist_outputs):
                output_images = await persist_outputs(
                    output_images,
                    tool_context.user_id,
                    state.get("product_task_id"),
                )
            call_results.append(
                {
                    "tool": "comfyui.result",
                    "status": "success",
                    "data": {
                        "status": "completed",
                        "prompt_id": submitted["prompt_id"],
                        "output_images": output_images,
                    },
                    "error": None,
                    "duration_ms": round(
                        max(0.0, (perf_counter() - completion_started) * 1000),
                        3,
                    ),
                }
            )
            result = {
                **submitted,
                "status": "completed",
                "output_images": output_images,
                "tool_calls": call_results,
            }
            result = {
                "tool_result": result,
                "output_images": output_images,
                "tool_call_results": call_results,
                "status": "completed",
            }
            if state.get("reflection_attempt", 0):
                history = list(state.get("reflection_history", []))
                if history:
                    history[-1] = {
                        **history[-1],
                        "status": "generated",
                        "output_images_after": output_images,
                    }
                result["reflection_history"] = history
            return result
        except WorkflowPreflightError as exc:
            return {
                "tool_result": {"workflow_check": exc.report, "tool_calls": call_results},
                "tool_call_results": call_results,
                "status": "failed",
                "error": str(exc),
            }
        except (httpx.HTTPError, OSError, KeyError, RuntimeError, TimeoutError, ValueError) as exc:
            submitted_prompt_id = getattr(exc, "prompt_id", submitted_prompt_id)
            if execution_stage == "comfyui.result" and submitted_prompt_id:
                call_results.append(
                    {
                        "tool": "comfyui.result",
                        "status": "error",
                        "data": {"prompt_id": submitted_prompt_id},
                        "error": {
                            "code": "comfyui_execution_failed",
                            "message": str(exc),
                        },
                    }
                )
            elif execution_stage == "comfyui.submit" and not any(
                item.get("tool") == "comfyui.submit" and item.get("status") == "error"
                for item in call_results
            ):
                call_results.append(
                    {
                        "tool": "comfyui.submit",
                        "status": "error",
                        "data": None,
                        "error": {
                            "code": "comfyui_submit_failed",
                            "message": str(exc),
                        },
                    }
                )
            if state.get("reflection_attempt", 0):
                restored = _restore_after_reflection_failure(state, str(exc))
                restored["tool_call_results"] = call_results
                return restored
            return {
                "tool_result": {
                    "status": "failed",
                    "prompt_id": submitted_prompt_id,
                    "tool_calls": call_results,
                },
                "tool_call_results": call_results,
                "status": "failed",
                "error": str(exc),
            }

    def _restore_after_reflection_failure(state: AgentState, detail: str) -> dict[str, Any]:
        history = list(state.get("reflection_history", []))
        if history:
            event = dict(history[-1])
            event.update({"status": "retry_failed", "retry_error": detail})
            history[-1] = event
            original_plan = event.get("plan_before")
        else:
            original_plan = None
        result: dict[str, Any] = {
            "status": "completed",
            "reflection_history": history,
            "reflection_retry_failed": True,
        }
        if original_plan:
            result["plan"] = original_plan
        return result

    async def analyze_output(state: AgentState) -> dict[str, Any]:
        if state.get("reflection_retry_failed"):
            return {}
        if image_analyzer is None:
            return {"image_analysis": {"status": "disabled", "images": []}}
        if state.get("status") != "completed":
            return {"image_analysis": {"status": "skipped", "images": []}}

        plan = AgentPlan.model_validate(state["plan"])
        reference_images: list[bytes] = []
        reference_errors: list[str] = []
        for image_path in plan.input_images:
            try:
                reference_image = await _read_owned_or_local_image(
                    comfyui,
                    image_path,
                    user_id=state.get("user_id") or LOCAL_USER_ID,
                    auth_mode=state.get("auth_mode", "disabled"),
                )
                reference_images.append(reference_image)
            except (OSError, ValueError) as exc:
                reference_errors.append(str(exc))
                logger.warning("Unable to load reference image for analysis: %s", exc)

        analyzed: list[dict[str, Any]] = []
        errors: list[str] = []
        for image_url in state.get("output_images", [])[:3]:
            try:
                image_bytes = await _read_owned_or_local_image(
                    comfyui,
                    image_url,
                    user_id=state.get("user_id") or LOCAL_USER_ID,
                    auth_mode=state.get("auth_mode", "disabled"),
                )
                analysis = await image_analyzer.analyze(
                    reference_images=reference_images,
                    output_image=image_bytes,
                    prompt=plan.prompt,
                    negative_prompt=plan.negative_prompt,
                    intent=state["intent"],
                    user_request=_request_from_state(state).message,
                )
                analyzed.append({"image_url": image_url, "analysis": analysis.model_dump()})
            except (
                httpx.HTTPError,
                OSError,
                KeyError,
                RuntimeError,
                TimeoutError,
                ValueError,
            ) as exc:
                errors.append(str(exc))
                logger.warning("Image analysis failed for %s: %s", image_url, exc)

        status = "completed" if analyzed and not errors else "partial" if analyzed else "failed"
        report: dict[str, Any] = {
            "status": status,
            "images": analyzed,
            "reference_images_used": len(reference_images),
        }
        incomplete_anatomy = [
            f"image_{index}:anatomy_review_incomplete"
            for index, item in enumerate(analyzed, start=1)
            if item.get("analysis", {}).get("anatomy_review_complete") is False
        ]
        if incomplete_anatomy:
            report["review_warnings"] = incomplete_anatomy
            if status == "completed":
                report["status"] = "partial"
        if reference_errors:
            report["reference_image_warnings"] = reference_errors
        if errors:
            report["errors"] = errors
        if state.get("reflection_attempt", 0):
            history = list(state.get("reflection_history", []))
            if history:
                history[-1] = {**history[-1], "analysis_after": report}
                if status == "completed":
                    history[-1] = {**history[-1], "status": "completed"}
                else:
                    history[-1] = {**history[-1], "status": "generated_analysis_failed"}
                return {"image_analysis": report, "reflection_history": history}
        return {"image_analysis": report}

    async def reflect_output(state: AgentState) -> dict[str, Any]:
        plan_data = state["plan"]
        plan = AgentPlan.model_validate(plan_data)
        request = _request_from_state(state)
        reasons, reviews = _reflection_findings(state.get("image_analysis", {}), request)
        revised = _revise_plan_from_analysis(
            plan,
            reviews,
            request,
            state.get("retrieved_prompt_tags", []),
        )
        reviewed, report = review_agent_plan(
            revised,
            request,
            state["intent"],
            workflow_allowlist,
        )
        event: dict[str, Any] = {
            "attempt": 1,
            "status": "retry_pending" if report["status"] != "blocked" else "skipped",
            "trigger_reasons": reasons,
            "analysis_before": state.get("image_analysis", {}),
            "output_images_before": state.get("output_images", []),
            "plan_before": plan_data,
            "prompt_before": plan.prompt,
            "negative_prompt_before": plan.negative_prompt,
            "prompt_after": reviewed.prompt,
            "negative_prompt_after": reviewed.negative_prompt,
            "plan_review": report,
        }
        history = [*state.get("reflection_history", []), event]
        result: dict[str, Any] = {"reflection_attempt": 1, "reflection_history": history}
        if report["status"] != "blocked":
            result["plan"] = {
                **reviewed.model_dump(),
                "planner": plan_data.get("planner", "unknown"),
                "intent_classifier": plan_data.get("intent_classifier", "unknown"),
            }
            current_review = dict(state.get("plan_review", {}))
            current_review["reflection"] = report
            result["plan_review"] = current_review
        else:
            event["retry_error"] = "Reflection plan review blocked execution: " + "; ".join(
                report["issues"]
            )
        return result

    def route_after_analysis(state: AgentState) -> str:
        if state.get("reflection_attempt", 0) >= 1:
            return "save_memory"
        report = state.get("image_analysis", {})
        if report.get("status") not in {"completed", "partial"}:
            return "save_memory"
        reasons, _ = _reflection_findings(report, _request_from_state(state))
        actionable_reasons = [
            reason for reason in reasons if not reason.endswith(":anatomy_review_missing")
        ]
        return "reflect_output" if actionable_reasons else "save_memory"

    def route_after_reflection(state: AgentState) -> str:
        history = state.get("reflection_history", [])
        if history and history[-1].get("status") == "retry_pending":
            return "call_comfyui"
        return "save_memory"

    async def save_memory(state: AgentState) -> dict[str, Any]:
        request = _request_from_state(state)
        diagnostics = dict(state.get("diagnostics", {}))
        if state.get("error") == "Reference image analysis failed":
            # A failed source observation cannot ground a durable visual preference.
            if state.get("explicit_memory_write"):
                diagnostics["memory_write"] = {
                    "requested": True,
                    "extraction_status": "not_attempted",
                    "persistence_status": "not_attempted",
                    "failure_reason": "reference_analysis_unavailable",
                }
            return {"diagnostics": diagnostics}
        explicit_write = bool(state.get("explicit_memory_write"))
        memory_write = dict(diagnostics.get("memory_write") or {})
        memory_write.setdefault("requested", explicit_write)
        memory_write.setdefault(
            "extraction_status", "pending" if explicit_write else "not_requested"
        )
        memory_write.setdefault(
            "persistence_status", "pending" if explicit_write else "not_requested"
        )

        def update_memory_write(**updates: Any) -> None:
            memory_write.update(updates)
            diagnostics["memory_write"] = dict(memory_write)

        required_write_error: str | None = None

        async def persist_memory(
            item: MemoryItem,
            *,
            operation: str,
            required: bool = False,
        ) -> bool:
            nonlocal diagnostics, required_write_error
            try:
                item.user_id = state.get("user_id") or LOCAL_USER_ID
                await memory.add(item)
                if operation == "write_semantic_preference":
                    update_memory_write(
                        persistence_status="saved",
                        memory_id=item.id,
                        failure_reason=None,
                    )
                return True
            except Exception as exc:  # noqa: BLE001 - required writes report their failure
                diagnostics = _append_diagnostic_warning(
                    diagnostics,
                    component="memory",
                    operation=operation,
                    code="memory_write_failed",
                    error=exc,
                )
                logger.warning(
                    "Memory persistence failed request_id=%s session_id=%s operation=%s: %s",
                    state.get("request_id"),
                    state.get("session_id"),
                    operation,
                    exc,
                )
                if operation == "write_semantic_preference":
                    update_memory_write(
                        persistence_status="failed",
                        failure_reason="memory_write_failed",
                    )
                if required:
                    required_write_error = (
                        "Explicit long-term memory write failed; the preference was not saved"
                    )
                return False

        preference_text = extract_preference_text(request.message) if explicit_write else None
        preference_title = ""
        if explicit_write:
            extraction_status = "deterministic_fallback" if preference_text else "unavailable"
            extraction_reason: str | None = None
            extractor = getattr(llm, "extract_preference", None) if llm is not None else None
            if callable(extractor):
                try:
                    extraction_context = {
                        "conversation_history": state.get("conversation_history", [])[
                            -_EXTRACTION_HISTORY_LIMIT:
                        ],
                        "reference_image_analysis": state.get("reference_image_analysis", {}),
                        "other_session_history": state.get("memory_source_history", []),
                    }
                    extracted = await extractor(request.message, context=extraction_context)
                    extracted_content = (
                        extracted.content.strip() or extracted.preference_text.strip()
                    )
                    evidence_sources = _memory_evidence_sources(
                        request.message,
                        extraction_context,
                    )
                    evidence_is_grounded = any(
                        _evidence_in_context(extracted.evidence, source)
                        for source in evidence_sources
                    )
                    requires_prior_source = requires_contextual_preference(request.message)
                    evidence_is_contextual = any(
                        source != request.message
                        and _evidence_in_context(extracted.evidence, source)
                        for source in evidence_sources
                    )
                    generated_style_description = (
                        extracted.description_source == "general_knowledge"
                        and extracted.evidence.strip() in request.message
                        and not extraction_context.get("other_session_history")
                    )
                    # A memory reference cannot be grounded by quoting its save command alone.
                    if (
                        extracted.should_save
                        and extracted_content
                        and evidence_is_grounded
                        and (not requires_prior_source or evidence_is_contextual or generated_style_description)
                        and extracted.confidence >= 0.8
                    ):
                        preference_text = extracted_content
                        preference_title = extracted.title.strip() or preference_text[:60]
                        memory_write["title"] = preference_title
                        memory_write["content"] = preference_text
                        memory_write["description_source"] = extracted.description_source
                        extraction_status = ("llm_general_description" if generated_style_description else "llm_extracted")
                    elif preference_text:
                        extraction_status = "deterministic_fallback"
                        extraction_reason = (
                            "model_rejected"
                            if not extracted.should_save
                            else "model_output_invalid"
                        )
                    else:
                        extraction_status = "failed"
                        extraction_reason = (
                            "model_rejected"
                            if not extracted.should_save
                            else "model_output_invalid"
                        )
                except (
                    httpx.HTTPError,
                    OSError,
                    RuntimeError,
                    KeyError,
                    TypeError,
                    ValueError,
                ) as exc:
                    # Regex fallback can recover text in this message, but cannot synthesize context-backed memories.
                    extraction_status = "deterministic_fallback" if preference_text else "failed"
                    extraction_reason = "extractor_error"
                    logger.warning(
                        "Preference extraction failed request_id=%s session_id=%s; "
                        "using deterministic fallback: %s",
                        state.get("request_id"),
                        state.get("session_id"),
                        exc,
                    )
                    if not preference_text:
                        diagnostics = _append_diagnostic_warning(
                            diagnostics,
                            component="memory",
                            operation="extract_preference",
                            code="preference_extraction_failed",
                            error=exc,
                        )

            update_memory_write(
                extraction_status=extraction_status,
                extraction_reason=extraction_reason,
            )
            if preference_text:
                update_memory_write(persistence_status="pending", failure_reason=None)
            else:
                update_memory_write(
                    persistence_status="not_attempted",
                    failure_reason="preference_extraction_empty",
                )
                logger.warning(
                    "Explicit preference extraction produced no saveable content "
                    "request_id=%s session_id=%s extraction_status=%s extraction_reason=%s",
                    state.get("request_id"),
                    state.get("session_id"),
                    extraction_status,
                    extraction_reason or "unavailable",
                )
                required_write_error = "Explicit long-term memory write could not extract a preference; nothing was saved"
        task_request = state.get("intent") in _GENERATION_INTENTS and is_task_request(
            request.message
        )
        created_at = datetime.now(UTC).isoformat()
        plan = state.get("plan", {})
        analysis = state.get("image_analysis", {})
        task_metadata = {
            "request": request.message,
            "final_prompt": plan.get("prompt", ""),
            "negative_prompt": plan.get("negative_prompt", ""),
            "workflow": plan.get("workflow", request.workflow),
            "seed": plan.get("seed"),
            "status": state.get("status", "failed" if state.get("error") else "unknown"),
            "output_images": state.get("output_images", []),
            "image_analysis": analysis,
            "reflection_history": state.get("reflection_history", []),
            "error": state.get("error"),
        }
        common_metadata = {
            "request_id": state["request_id"],
            "session_id": state["session_id"],
            "intent": state["intent"],
            "workflow": state.get("plan", {}).get("workflow", request.workflow),
            "created_at": created_at,
            "memory_schema_version": 3,
        }

        # Mixed instructions become two durable records: a reusable style
        # preference and a one-off task event. This is the key guard against
        # leaking a previous subject or scene into future prompts.
        if preference_text:
            await persist_memory(
                MemoryItem(
                    text=preference_text,
                    memory_type="semantic",
                    importance=default_importance("semantic"),
                    id=_stable_memory_id(
                        f"semantic:{state.get('user_id') or LOCAL_USER_ID}:"
                        f"{preference_text.strip().casefold()}"
                    ),
                    request_id=state["request_id"],
                    session_id=state["session_id"],
                    metadata={
                        **common_metadata,
                        "title": preference_title or preference_text[:60],
                        "memory_scope": "user_preference",
                        "source_kind": "extracted_preference",
                        "description_source": memory_write.get("description_source", "conversation"),
                    },
                ),
                operation="write_semantic_preference",
                required=bool(state.get("explicit_memory_write")),
            )

        if state.get("intent") in _GENERATION_INTENTS and (
            task_request or not preference_text or state.get("error")
        ):
            await persist_memory(
                MemoryItem(
                    text=request.message,
                    memory_type="episodic",
                    importance=default_importance("episodic"),
                    id=_stable_memory_id(
                        f"episodic:{state.get('user_id') or LOCAL_USER_ID}:{state['request_id']}"
                    ),
                    request_id=state["request_id"],
                    session_id=state["session_id"],
                    metadata={
                        **common_metadata,
                        "memory_scope": "task_event",
                        "source_kind": "task_result",
                        "task": task_metadata,
                    },
                ),
                operation="write_episodic_task",
            )
        if analysis.get("status") in {"completed", "partial"}:
            observations = []
            for result in analysis.get("images", []):
                detail = result.get("analysis", {})
                if not isinstance(detail, dict):
                    continue
                summary = str(detail.get("summary", "")).strip()
                issues = detail.get("issues", [])
                issue_text = "; ".join(str(issue).strip() for issue in issues if str(issue).strip())
                observation = ". ".join(value for value in (summary, issue_text) if value)
                if observation:
                    observations.append(observation)
            if observations:
                await persist_memory(
                    MemoryItem(
                        text=" ".join(observations)[:2000],
                        memory_type="perceptual",
                        importance=0.65
                        if any(
                            item.get("analysis", {}).get("issues")
                            or item.get("analysis", {}).get("anatomical_anomaly_detected")
                            for item in analysis.get("images", [])
                        )
                        else 0.45,
                        id=_stable_memory_id(
                            f"perceptual:{state.get('user_id') or LOCAL_USER_ID}:"
                            f"{state['request_id']}"
                        ),
                        request_id=state["request_id"],
                        session_id=state["session_id"],
                        metadata={
                            **common_metadata,
                            "memory_scope": "visual_observation",
                            "source_kind": "image_analysis",
                            "image_analysis": analysis,
                            "output_images": state.get("output_images", []),
                        },
                    ),
                    operation="write_perceptual_observation",
                )
        if required_write_error:
            return {
                "diagnostics": diagnostics,
                "status": "failed",
                "error": required_write_error,
            }
        return {"diagnostics": diagnostics}

    async def respond(state: AgentState) -> dict[str, Any]:
        if state.get("status") == "cancelled":
            message = state.get("response_message") or "用户取消了本次生成。"
            return {
                "response_message": message,
                "status": "cancelled",
                "conversation_history": [
                    {"role": "assistant", "content": _assistant_context_message(state, message)}
                ],
            }
        if state.get("error"):
            if state.get("intent") == "general_chat" and state.get("response_message"):
                # Preserve the safe planning/vision error through the terminal node.
                message = state["response_message"]
                return {
                    "status": "failed", "response_message": message,
                    "conversation_history": [{"role": "assistant", "content": message}],
                }
            memory_write = state.get("diagnostics", {}).get("memory_write") or {}
            if (
                state.get("explicit_memory_write")
                and memory_write.get("persistence_status") != "saved"
            ):
                message = "\u672a\u80fd\u786e\u8ba4\u5e76\u4fdd\u5b58\u957f\u671f\u504f\u597d\uff0c\u672c\u6b21\u672a\u5199\u5165\u957f\u671f\u8bb0\u5fc6\u3002"
                if state.get("reference_image_analysis", {}).get("status") == "failed":
                    message = "图像分析失败，您可以重新上传图片后再试。" + message
                return {
                    "response_message": message,
                    "status": "failed",
                    "conversation_history": [
                        {"role": "assistant", "content": _assistant_context_message(state, message)}
                    ],
                }
            reference_analysis = state.get("reference_image_analysis", {})
            message = (
                "\u77e5\u8bc6\u5e93\u68c0\u7d22\u5931\u8d25\uff0c\u672a\u80fd\u5b8c\u6210\u67e5\u8be2\u3002"
                if state.get("intent") == "knowledge_search"
                else "图像分析失败，您可以重新上传图片后再试。本次未提交图像生成或编辑任务。"
                if reference_analysis.get("status") in {"failed", "disabled"}
                else "\u4efb\u52a1\u6267\u884c\u5931\u8d25\u3002"
            )
            return {
                "response_message": message,
                "status": "failed",
                "conversation_history": [
                    {"role": "assistant", "content": _assistant_context_message(state, message)}
                ],
            }
        result = state.get("tool_result", {})
        plan = state.get("plan", {})
        intent = state.get("intent")
        summarized_response = ""
        read_only_results = [
            item
            for item in state.get("tool_call_results", [])
            if item.get("status") == "success"
            and item.get("tool")
            in {
                "memory.search",
                "knowledge.search",
                "image.analyze",
                "comfyui.list_workflows",
                "comfyui.check_workflow",
            }
        ]
        image_analysis_rejected = next(
            (
                item
                for item in state.get("tool_call_results", [])
                if item.get("tool") == "image.analyze" and item.get("status") == "rejected"
            ),
            None,
        )
        reference_analysis_failed = (
            state.get("reference_image_analysis", {}).get("status") == "failed"
        )
        summarize = getattr(llm, "summarize_tool_results", None) if llm is not None else None
        if read_only_results and callable(summarize):
            try:
                summary_plan = plan
                if intent == "knowledge_search":
                    summary_plan = {**plan, "response": ""}
                summarized_response = await summarize(
                    message=_request_from_state(state).message,
                    intent=intent,
                    plan=summary_plan,
                    tool_results=read_only_results,
                )
            except (
                httpx.HTTPError,
                OSError,
                RuntimeError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                logger.warning("Tool-result summarization failed; returning raw tool data: %s", exc)
        if intent == "image_prompt":
            prompt_section = _prompt_response_section(plan)
            message = "**提示词已准备完成，本轮未提交 ComfyUI。**"
            if prompt_section:
                message += "\n\n" + prompt_section
            elif plan.get("response"):
                message += "\n\n" + str(plan["response"])
        elif intent == "memory_search":
            items = next(
                (
                    call.get("data", {}).get("items", [])
                    for call in state.get("tool_call_results", [])
                    if call.get("tool") == "memory.search" and call.get("status") == "success"
                ),
                [],
            )
            message = (
                summarized_response
                or plan.get("response")
                or f"记忆搜索完成，共找到 {len(items)} 条结果。"
            )
        elif intent == "knowledge_search":
            # Knowledge answers must be synthesized from retrieved evidence, not
            # from a planner draft produced before the search ran.
            items = next(
                (
                    call.get("data", {}).get("items", [])
                    for call in state.get("tool_call_results", [])
                    if call.get("tool") == "knowledge.search" and call.get("status") == "success"
                ),
                [],
            )
            if summarized_response:
                message = summarized_response
            elif items:
                excerpts = []
                for item in items[:5]:
                    text = str(item.get("text", "")).strip()
                    source = str(item.get("source", "")).strip()
                    if text:
                        source_label = f"\uff08\u6765\u6e90\uff1a{source}\uff09" if source else ""
                        excerpts.append(f"- {text}{source_label}")
                message = (
                    "\u77e5\u8bc6\u5e93\u68c0\u7d22\u5230\u4ee5\u4e0b\u76f8\u5173\u5185\u5bb9\uff1a\n"
                    + "\n".join(excerpts)
                    if excerpts
                    else "\u77e5\u8bc6\u5e93\u68c0\u7d22\u5b8c\u6210\uff0c\u4f46\u7ed3\u679c\u4e2d\u6ca1\u6709\u53ef\u5c55\u793a\u7684\u6587\u672c\u5185\u5bb9\u3002"
                )
            else:
                message = "\u77e5\u8bc6\u5e93\u4e2d\u6ca1\u6709\u68c0\u7d22\u5230\u5339\u914d\u5185\u5bb9\u3002"
        elif intent == "workflow_list":
            message = summarized_response or plan.get("response") or "可用工作流已列出。"
        elif intent == "workflow_check":
            message = summarized_response or plan.get("response") or "工作流检查完成。"
        elif intent == "general_chat" and image_analysis_rejected and not reference_analysis_failed:
            message = "图片分析工具未能执行，因此我没有读取或判断图片内容。请重新发送图片后再试。"
        elif reference_analysis_failed and intent in _GENERATION_INTENTS:
            message = (
                "图像分析失败，您可以重新上传图片后再试。本次未提交图像生成或编辑任务。"
            )
        elif result.get("status") == "planned":
            # A planned result means ComfyUI was not actually submitted (for
            # example, dry-run mode). Never reuse a model-written completion
            # claim such as “已按照要求生成” for this state.
            message = _generation_response_message(state, generated=False)
        elif result.get("status") == "completed" and intent in _GENERATION_INTENTS:
            message = _generation_response_message(state, generated=True)
        else:
            message = summarized_response or plan.get("response") or "本次请求无需调用工具。"
        memory_write = state.get("diagnostics", {}).get("memory_write") or {}
        if state.get("explicit_memory_write") and memory_write.get("persistence_status") == "saved":
            content = str(memory_write.get("content") or "").strip()
            if content:
                title = str(memory_write.get("title") or "长期偏好")
                description_source = memory_write.get("description_source")
                if description_source == "general_knowledge":
                    source_note = "根据该风格的一般特点整理如下："
                elif description_source == "prior_assistant_analysis":
                    source_note = "已根据此前的助手分析整理并保存："
                else:
                    source_note = "已根据对话中的用户描述整理并保存："
                message = f"已将“{title}”加入长期记忆。\n\n{source_note}\n{content}"
            else:
                message = "已保存您提出的长期偏好。"
        reference_analysis = state.get("reference_image_analysis", {})
        if reference_analysis.get("status") in {"failed", "disabled"} and not (
            reference_analysis_failed and intent in _GENERATION_INTENTS
        ):
            message = (
                "图像分析失败，您可以重新上传图片后再试。以下内容仅根据文字要求处理，"
                "不包含对图片内容的判断。\n\n"
                + message
            )
        # Keep the last successful image turn across chat/tool turns. Do not
        # retain nested checkpoints, tool output or cancelled/failed proposals.
        anchor = {}
        if intent in _IMAGE_INTENTS and state.get("status") in {"planned", "completed"}:
            # Prompt-only turns may replace the revision plan but have no pixels.
            if state.get("output_images"):
                anchor["last_output"] = {
                    "user_id": state.get("user_id"), "session_id": state.get("session_id"),
                    "output_images": state["output_images"][:1],
                }
            anchor["last_image_turn"] = {
                "user_id": state.get("user_id"),
                "session_id": state.get("session_id"),
                "status": state["status"],
                "request": state["request"],
                "plan": {
                    key: plan.get(key)
                    for key in ("intent", "workflow", "prompt", "negative_prompt", "input_images", "seed")
                },
                "output_images": state.get("output_images", []),
                "revision_context": {
                    "original_input_images": (state.get("revision_context") or {}).get(
                        "original_input_images", state["request"].get("input_images", [])
                    ),
                },
            }
        return {
            **anchor,
            "response_message": message,
            "output_images": state.get("output_images", []),
            "conversation_history": [
                {"role": "assistant", "content": _assistant_context_message(state, message)}
            ],
        }

    async def classify_request(state: AgentState) -> dict[str, Any]:
        return await classify_intent(state, llm, workflow_allowlist, classifier_history_limit)

    graph = StateGraph(AgentState)
    graph.add_node(
        "classify_intent",
        _instrument_node("classify_intent", classify_request, history_limit=classifier_history_limit),
    )
    graph.add_node("retrieve_context", _instrument_node("retrieve_context", retrieve_context))
    graph.add_node(
        "analyze_reference_images",
        _instrument_node("analyze_reference_images", analyze_reference_images),
    )
    graph.add_node(
        "plan_task",
        _instrument_node("plan_task", plan_task, history_limit=planner_history_limit),
    )
    graph.add_node("review_task", _instrument_node("review_task", review_task))
    graph.add_node("approval_gate", _instrument_node("approval_gate", approval_gate))
    graph.add_node("call_comfyui", _instrument_node("call_comfyui", call_comfyui))
    graph.add_node("analyze_output", _instrument_node("analyze_output", analyze_output))
    graph.add_node("reflect_output", _instrument_node("reflect_output", reflect_output))
    graph.add_node("save_memory", _instrument_node("save_memory", save_memory))
    graph.add_node("respond", _instrument_node("respond", respond))
    graph.add_edge(START, "analyze_reference_images")
    graph.add_edge("analyze_reference_images", "classify_intent")
    graph.add_edge("classify_intent", "retrieve_context")
    graph.add_edge("retrieve_context", "plan_task")
    # A failed chat has no plan to review, approve or execute.
    graph.add_conditional_edges(
        "plan_task",
        lambda state: "respond" if state.get("error") else "review_task",
        ["respond", "review_task"],
    )
    graph.add_conditional_edges(
        "review_task",
        route_after_review,
        {"approval_gate": "approval_gate", "call_comfyui": "call_comfyui"},
    )
    graph.add_conditional_edges(
        "approval_gate",
        route_after_approval,
        {"call_comfyui": "call_comfyui", "respond": "respond"},
    )

    def route_after_execution(state: AgentState) -> str:
        if state.get("intent") in _GENERATION_INTENTS and state.get("status") == "completed":
            return "analyze_output"
        return "save_memory"

    graph.add_conditional_edges(
        "call_comfyui",
        route_after_execution,
        {"analyze_output": "analyze_output", "save_memory": "save_memory"},
    )
    graph.add_conditional_edges(
        "analyze_output",
        route_after_analysis,
        {"reflect_output": "reflect_output", "save_memory": "save_memory"},
    )
    graph.add_conditional_edges(
        "reflect_output",
        route_after_reflection,
        {"call_comfyui": "call_comfyui", "save_memory": "save_memory"},
    )
    graph.add_edge("save_memory", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer)


async def run_agent(
    graph: Any,
    request: AgentRequest,
    revision_context: dict[str, Any] | None = None,
    *,
    user_id: str = LOCAL_USER_ID,
    roles: frozenset[str] = frozenset(),
    auth_mode: str = "disabled",
) -> AgentState:
    session_id = request.session_id or str(uuid4())
    request_id = str(uuid4())
    return await graph.ainvoke(
        {
            "request_id": request_id,
            "session_id": session_id,
            "user_id": user_id,
            "roles": sorted(roles),
            "auth_mode": auth_mode,
            "request": request.model_dump(),
            # Explicit None clears a prior revision context on later normal turns.
            "revision_context": revision_context,
            "diagnostics": new_request_diagnostics(request_id, session_id),
        },
        config=checkpoint_config(user_id, session_id),
    )
