from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.memory.models import MemoryType

Intent = Literal[
    "text_to_image",
    "image_edit",
    "image_prompt",
    "memory_search",
    "knowledge_search",
    "workflow_list",
    "workflow_check",
    "general_chat",
    "unknown",
]


class AgentRequest(BaseModel):
    message: str = Field(min_length=1)
    # 为空时由意图分类阶段按任务类型选择工作流：文生图优先选择
    # Z-Image-Turbo，图像编辑优先选择 Qwen Image Edit 2509。
    # 保留显式 workflow 参数，方便调用方强制指定模板。
    workflow: str | None = None
    input_images: list[str] = Field(default_factory=list, max_length=3)
    seed: int | None = Field(default=None, ge=0)
    dry_run: bool | None = None
    session_id: str | None = None
    # Terminal/API clients can ask the graph to stop after plan review. The
    # confirmation endpoint then resumes the reviewed plan without replanning.
    require_confirmation: bool = False


class AgentConfirmationRequest(BaseModel):
    session_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    approved: bool = True


class AgentFeedbackRequest(BaseModel):
    session_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    feedback: str = Field(min_length=1, max_length=2000)
    dry_run: bool | None = None


class MemoryDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str | None = None
    session_id: str | None = None
    memory_type: MemoryType | None = None
    kind: str | None = None

    @model_validator(mode="after")
    def require_filter(self) -> "MemoryDeleteRequest":
        if not any(
            value is not None
            for value in (
                self.memory_id,
                self.session_id,
                self.memory_type,
                self.kind,
            )
        ):
            raise ValueError("At least one deletion filter is required")
        return self


class MemoryDeleteToolRequest(MemoryDeleteRequest):
    """Tool-level deletion requires a separate explicit confirmation flag."""

    confirmed: bool = False

    @model_validator(mode="after")
    def require_confirmation(self) -> "MemoryDeleteToolRequest":
        if not self.confirmed:
            raise ValueError("Memory deletion requires confirmed=true")
        return self


class MemoryOrganizeRequest(BaseModel):
    confirmed: bool = False
    similarity_threshold: float = Field(default=0.94, ge=0.90, le=0.999)


class MemorySearchToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=10, ge=1, le=100)
    memory_type: MemoryType | None = None
    session_id: str | None = None
    kind: str | None = None

    @model_validator(mode="after")
    def require_query_text(self) -> "MemorySearchToolRequest":
        if not self.query.strip():
            raise ValueError("query must not be blank")
        return self


class KnowledgeSearchToolRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=4, ge=1, le=20)

    @model_validator(mode="after")
    def require_query_text(self) -> "KnowledgeSearchToolRequest":
        if not self.query.strip():
            raise ValueError("query must not be blank")
        return self


class ImageAnalyzeToolRequest(BaseModel):
    """Select attached request images for read-only visual analysis."""

    model_config = ConfigDict(extra="forbid")

    image_indices: list[int] = Field(
        default_factory=list,
        max_length=3,
        description="Optional one-based indices of attached images; leave empty to analyze all attached images.",
    )

    @model_validator(mode="after")
    def validate_indices(self) -> "ImageAnalyzeToolRequest":
        if any(index < 1 for index in self.image_indices):
            raise ValueError("image indices are one-based positive integers")
        if len(set(self.image_indices)) != len(self.image_indices):
            raise ValueError("image indices must be unique")
        return self


class ToolInvocationRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class WorkflowCheckToolRequest(BaseModel):
    workflow: str = Field(min_length=1, max_length=200)
    # 文生图不需要参考图；图像编辑仍由工作流自身声明至少一张参考图。
    input_image_count: int = Field(default=1, ge=0, le=3)


class WorkflowSubmitToolRequest(BaseModel):
    workflow: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1)
    negative_prompt: str = ""
    # 文生图提交时为空，图像编辑提交时由工作流预检强制要求至少一张。
    input_images: list[str] = Field(default_factory=list, max_length=3)
    seed: int | None = Field(default=None, ge=0)
    dry_run: bool = True


class PlannedToolCall(BaseModel):
    """An untrusted tool proposal emitted by the planner."""

    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class AgentPlan(BaseModel):
    """Validated, tool-facing plan produced by the local LLM or fallback logic."""

    intent: Intent
    intent_classifier: str = "unknown"
    # Non-image tasks and workflow listing requests do not need a target workflow.
    workflow: str = ""
    # Non-image tasks need not contain generation prompts.
    prompt: str = ""
    # Text-to-image compilation keeps content sentences and quality tags separate
    # while retaining `prompt` as the flattened ComfyUI-compatible value.
    content_prompt: str = ""
    quality_tags: list[str] = Field(default_factory=list)
    negative_prompt: str = ""
    response: str = ""
    input_images: list[str] = Field(default_factory=list, max_length=3)
    seed: int | None = Field(default=None, ge=0)
    # Kept for backward-compatible plan payloads. Execution approval is owned
    # exclusively by AgentRequest.require_confirmation and the graph gate.
    requires_human_confirmation: bool = False
    # The deterministic reviewer replaces these arguments before execution.
    tool_calls: list[PlannedToolCall] = Field(default_factory=list, max_length=8)


class PreferenceExtraction(BaseModel):
    """Structured extraction of an explicitly requested durable memory."""

    should_save: bool = False
    title: str = ""
    content: str = ""
    # Compatibility with older provider responses and test adapters.
    preference_text: str = ""
    evidence: str = ""
    description_source: Literal[
        "conversation",
        "prior_assistant_analysis",
        "general_knowledge",
    ] = "conversation"
    confidence: float = Field(default=0, ge=0, le=1)


class RequestClassification(BaseModel):
    """Primary request intent plus memory and RAG routing decisions."""

    intent: Intent
    explicit_memory_write: StrictBool = False
    apply_saved_preferences: StrictBool = True
    # Only authorizes reading recent discussion. It cannot attach a file or submit a task.
    use_conversation_history: StrictBool = False
    # 该字段只控制“图像任务前的自动知识检索”。它不是知识库工具的
    # 总开关：用户明确要求 knowledge.search 时，仍必须执行显式查询。
    # 使用可空类型是为了兼容旧版分类器；缺省时由 AgentGraph 根据意图
    # 对图像任务采用历史兼容默认值，对其他意图关闭自动预取。
    retrieve_knowledge: StrictBool | None = None


class KnowledgeRetrievalPlan(BaseModel):
    """LLM 为一次自动 RAG 检索生成的受限查询计划。"""

    queries: list[str] = Field(min_length=1, max_length=3)
    rationale: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def normalize_queries(self) -> "KnowledgeRetrievalPlan":
        unique: list[str] = []
        seen: set[str] = set()
        for raw_query in self.queries:
            query = " ".join(raw_query.strip().split())[:2000]
            key = query.casefold()
            if query and key not in seen:
                seen.add(key)
                unique.append(query)
        if not unique:
            raise ValueError("knowledge retrieval plan requires a non-blank query")
        self.queries = unique
        self.rationale = self.rationale.strip()
        return self


class DiagnosticWarning(BaseModel):
    """一次可恢复依赖故障或降级事件。"""

    component: str
    operation: str
    code: str
    message: str
    retryable: bool = True


class NodeDiagnostic(BaseModel):
    """单个 Agent 图节点的执行耗时与结果。"""

    node: str
    status: Literal["completed", "failed"]
    started_at: str
    duration_ms: float = Field(ge=0)


class AgentDiagnostics(BaseModel):
    """请求级统一诊断信息，不包含完整提示词或知识正文。"""

    request_id: str = ""
    session_id: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    duration_ms: float | None = Field(default=None, ge=0)
    current_stage: str | None = None
    failed_stage: str | None = None
    nodes: list[NodeDiagnostic] = Field(default_factory=list)
    warnings: list[DiagnosticWarning] = Field(default_factory=list)
    classifier: dict[str, Any] = Field(default_factory=dict)
    memory_write: dict[str, Any] = Field(default_factory=dict)
    planner: dict[str, Any] = Field(default_factory=dict)
    retrieval: dict[str, Any] = Field(default_factory=dict)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    error: dict[str, Any] | None = None


class AgentResponse(BaseModel):
    request_id: str
    session_id: str
    intent: Intent
    intent_classifier: str = "unknown"
    intent_classifier_error: str | None = None
    status: Literal[
        "planned",
        "awaiting_confirmation",
        "queued",
        "completed",
        "cancelled",
        "failed",
    ]
    message: str
    output_images: list[str] = Field(default_factory=list)
    job_id: str | None = None
    plan: dict[str, Any] = Field(default_factory=dict)
    planner_error: str | None = None
    workflow_check: dict[str, Any] = Field(default_factory=dict)
    plan_review: dict[str, Any] = Field(default_factory=dict)
    retrieved_memories: list[dict[str, Any]] = Field(default_factory=list)
    retrieved_semantic_memories: list[dict[str, Any]] = Field(default_factory=list)
    retrieved_episodic_memories: list[dict[str, Any]] = Field(default_factory=list)
    retrieved_perceptual_memories: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_queries: list[str] = Field(default_factory=list)
    retrieved_knowledge: list[dict[str, Any]] = Field(default_factory=list)
    prompt_guideline_query: str = ""
    retrieved_prompt_guidelines: list[dict[str, Any]] = Field(default_factory=list)
    prompt_tag_query: str = ""
    retrieved_prompt_tags: list[dict[str, Any]] = Field(default_factory=list)
    reference_image_analysis: dict[str, Any] = Field(default_factory=dict)
    image_analysis: dict[str, Any] = Field(default_factory=dict)
    reflection_history: list[dict[str, Any]] = Field(default_factory=list)
    reflection_retry_failed: bool = False
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: AgentDiagnostics = Field(default_factory=AgentDiagnostics)
    error: str | None = None
