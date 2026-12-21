from pydantic import BaseModel

from app.knowledge.models import KnowledgeStore
from app.knowledge.retrieval import KnowledgeRetriever, serialize_unique_knowledge
from app.memory.store import MemoryStore
from app.schemas import (
    ImageAnalyzeToolRequest,
    KnowledgeSearchToolRequest,
    MemoryDeleteRequest,
    MemoryDeleteToolRequest,
    MemorySearchToolRequest,
    WorkflowCheckToolRequest,
    WorkflowSubmitToolRequest,
)
from app.tools.comfyui import ComfyUITool
from app.tools.memory import MemoryTool
from app.tools.registry import ToolInvocationContext, ToolRegistry


class NoArguments(BaseModel):
    pass


def build_tool_registry(
    comfyui: ComfyUITool,
    memory_store: MemoryStore,
    knowledge_store: KnowledgeStore | None = None,
    *,
    knowledge_retriever: KnowledgeRetriever | None = None,
    image_analysis_enabled: bool = False,
) -> ToolRegistry:
    registry = ToolRegistry()
    memory = MemoryTool(memory_store)
    # 显式 knowledge.search 与 AgentGraph 的自动 RAG 使用同一服务。这样
    # limit 边界、查询清洗和结果格式不会形成两套逐渐分叉的实现。
    retriever = knowledge_retriever or (
        KnowledgeRetriever(knowledge_store) if knowledge_store is not None else None
    )

    async def list_workflows(
        _arguments: BaseModel, _context: ToolInvocationContext
    ) -> dict[str, object]:
        describe = getattr(comfyui.workflow_loader, "describe", None)
        if callable(describe):
            return describe()
        return {"workflows": comfyui.workflow_loader.names(), "defaults": {}}

    async def check_workflow(arguments: BaseModel, _context: ToolInvocationContext) -> dict:
        request = WorkflowCheckToolRequest.model_validate(arguments)
        return await comfyui.check_workflow(
            request.workflow,
            input_image_count=request.input_image_count,
        )

    async def submit_workflow(arguments: BaseModel, context: ToolInvocationContext) -> dict:
        request = WorkflowSubmitToolRequest.model_validate(arguments)
        return await comfyui.submit(
            workflow_name=request.workflow,
            prompt=request.prompt,
            negative_prompt=request.negative_prompt,
            input_images=request.input_images,
            seed=request.seed,
            dry_run=request.dry_run,
            user_id=context.user_id,
            allow_local_paths=context.auth_mode == "disabled",
        )

    async def search_memory(arguments: BaseModel, context: ToolInvocationContext) -> dict:
        return await memory.search(MemorySearchToolRequest.model_validate(arguments), context)

    async def analyze_images(arguments: BaseModel, context: ToolInvocationContext) -> dict:
        request = ImageAnalyzeToolRequest.model_validate(arguments)
        analyzer = context.image_analyzer
        analyze_reference = getattr(analyzer, "analyze_reference", None)
        if not callable(analyze_reference):
            raise TypeError("Image analysis is unavailable for this request")
        if not context.input_images:
            raise ValueError("No image was attached to this request")

        selected = request.image_indices or list(range(1, len(context.input_images) + 1))
        invalid = [index for index in selected if index > len(context.input_images)]
        if invalid:
            raise ValueError("Selected image index is not attached to this request")

        observations: list[dict] = []
        errors: list[dict[str, int | str]] = []
        for index in selected:
            cached = next(
                (
                    item
                    for item in (context.reference_image_analysis or {}).get("images", [])
                    if item.get("image_index") == index
                ),
                None,
            )
            if cached:
                observations.append(cached)
                continue
            try:
                image = comfyui.read_input_image(
                    context.input_images[index - 1],
                    user_id=context.user_id,
                    allow_local_paths=context.auth_mode == "disabled",
                )
                result = await analyze_reference(image=image)
                analysis = result.model_dump() if hasattr(result, "model_dump") else dict(result)
                observations.append({"image_index": index, "analysis": analysis})
            except Exception as exc:  # noqa: BLE001 - report only the selected index and failure type
                errors.append({"image_index": index, "error": type(exc).__name__})

        if not observations:
            raise RuntimeError("Image analysis failed for all selected images")
        return {
            "status": "partial" if errors else "completed",
            "images": observations,
            "errors": errors,
        }

    async def search_knowledge(arguments: BaseModel, _context: ToolInvocationContext) -> dict:
        request = KnowledgeSearchToolRequest.model_validate(arguments)
        if retriever is None:
            raise RuntimeError("Knowledge search is unavailable")
        chunks = await retriever.search(request.query, limit=request.limit)
        items = serialize_unique_knowledge(chunks)
        return {
            "items": items,
            "count": len(items),
        }

    async def delete_memory(arguments: BaseModel, context: ToolInvocationContext) -> dict:
        request = MemoryDeleteToolRequest.model_validate(arguments)
        return await memory.delete(
            MemoryDeleteRequest.model_validate(request.model_dump(exclude={"confirmed"})),
            context,
        )

    registry.register(
        "comfyui.list_workflows",
        "List available ComfyUI workflow templates.",
        NoArguments,
        list_workflows,
    )
    registry.register(
        "comfyui.check_workflow",
        "Check workflow nodes and selected models before submission.",
        WorkflowCheckToolRequest,
        check_workflow,
    )
    registry.register(
        "comfyui.submit",
        "Submit an image generation or edit workflow to ComfyUI.",
        WorkflowSubmitToolRequest,
        submit_workflow,
    )
    registry.register(
        "memory.search",
        "Search the authenticated user's memories with optional type, session, and kind filters.",
        MemorySearchToolRequest,
        search_memory,
    )
    # The model must not see a callable image tool when no vision backend is configured.
    if image_analysis_enabled:
        registry.register(
            "image.analyze",
            "Analyze the visible content and style of images attached to the current request.",
            ImageAnalyzeToolRequest,
            analyze_images,
        )
    if retriever is not None:
        registry.register(
            "knowledge.search",
            "Search the indexed knowledge base for relevant reference material.",
            KnowledgeSearchToolRequest,
            search_knowledge,
        )
    registry.register(
        "memory.delete",
        "Delete memories matching an explicit filter; requires confirmed=true and must not be planner-selected.",
        MemoryDeleteToolRequest,
        delete_memory,
    )
    return registry
