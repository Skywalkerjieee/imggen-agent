import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from langgraph.types import Command

from app.assets import AssetStore, FileAssetStore
from app.memory.models import MemoryType
from app.schemas import (
    AgentConfirmationRequest,
    AgentFeedbackRequest,
    AgentRequest,
    AgentResponse,
    MemoryDeleteRequest,
    MemoryOrganizeRequest,
    ToolInvocationRequest,
)
from app.security.checkpoints import checkpoint_config
from app.security.principal import RequestPrincipal, get_request_principal
from app.services.agent_graph import new_request_diagnostics, run_agent
from app.services.conversation import (
    asks_about_image,
    refers_to_discussion,
    requests_image_change,
    starts_new_task,
)
from app.tools.registry import ToolInvocationContext

router = APIRouter()


def _validate_asset_references(
    references: list[str], asset_store: AssetStore | None, principal: RequestPrincipal
) -> None:
    for reference in references:
        if not AssetStore.is_reference(reference):
            if principal.auth_mode == "api_key":
                raise HTTPException(
                    status_code=422,
                    detail="Authenticated requests must upload images before using them",
                )
            continue
        if asset_store is None:
            raise HTTPException(status_code=404, detail="Image asset was not found")
        try:
            asset_store.resolve(principal.user_id, reference)
        except (FileNotFoundError, ValueError):
            raise HTTPException(status_code=404, detail="Image asset was not found") from None


@router.post("/assets")
async def upload_asset(
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict[str, str | int]:
    asset_store: AssetStore = http_request.app.state.asset_store
    max_bytes = asset_store.max_bytes
    content_length = http_request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header") from None
        if declared_size > max_bytes:
            raise HTTPException(status_code=413, detail="Image asset exceeds the upload limit")

    body = bytearray()
    async for chunk in http_request.stream():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise HTTPException(status_code=413, detail="Image asset exceeds the upload limit")
    try:
        asset = asset_store.save(principal.user_id, bytes(body))
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    return {
        "asset_id": asset.asset_id,
        "reference": asset.reference,
        "content_type": asset.content_type,
        "size": asset.size,
    }


@router.get("/assets/{bucket}/{asset_id}")
async def download_asset(
    bucket: str,
    asset_id: str,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> FileResponse:
    reference = f"/assets/{bucket}/{asset_id}"
    asset_store: AssetStore = http_request.app.state.asset_store
    try:
        asset = asset_store.resolve(principal.user_id, reference)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Image asset was not found") from None
    return FileResponse(
        asset.path,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/files")
async def upload_file_asset(
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    filename: str = Query(default="upload.bin", max_length=255),
) -> dict[str, str | int]:
    """Upload an opaque file; the owner-scoped ID, not the filename, is its identity."""
    asset_store: FileAssetStore = http_request.app.state.file_asset_store
    max_bytes = asset_store.max_bytes
    content_length = http_request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header") from None
        if declared_size > max_bytes:
            raise HTTPException(status_code=413, detail="File asset exceeds the upload limit")

    body = bytearray()
    async for chunk in http_request.stream():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise HTTPException(status_code=413, detail="File asset exceeds the upload limit")
    try:
        asset = asset_store.save(principal.user_id, bytes(body), filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "asset_id": asset.asset_id,
        "reference": asset.reference,
        "filename": asset.filename,
        "content_type": asset.content_type,
        "size": asset.size,
    }


@router.get("/files/{asset_id}")
async def download_file_asset(
    asset_id: str,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> FileResponse:
    asset_store: FileAssetStore = http_request.app.state.file_asset_store
    try:
        asset = asset_store.resolve(principal.user_id, f"/files/{asset_id}")
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="File asset was not found") from None
    return FileResponse(
        asset.path,
        media_type="application/octet-stream",
        filename=asset.filename,
        content_disposition_type="attachment",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/tools")
async def list_tools(request: Request) -> dict:
    return {"tools": request.app.state.tool_registry.describe()}


@router.post("/tools/invoke")
async def invoke_tool(
    body: ToolInvocationRequest,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    context = ToolInvocationContext(
        user_id=principal.user_id,
        request_id=str(uuid4()),
        session_id="",
        roles=principal.roles,
        auth_mode=principal.auth_mode,
    )
    return await request.app.state.tool_registry.invoke(body.name, body.arguments, context)


@router.get("/tools/workflows")
async def list_workflows(request: Request) -> dict[str, Any]:
    loader = request.app.state.comfyui.workflow_loader
    describe = getattr(loader, "describe", None)
    if callable(describe):
        return describe()
    return {"workflows": loader.names(), "defaults": {}}


@router.get("/tools/workflows/{workflow_name}/check")
async def check_workflow(
    workflow_name: str,
    request: Request,
    input_image_count: int = Query(default=1, ge=0, le=3),
) -> dict:
    return await request.app.state.comfyui.check_workflow(
        workflow_name,
        input_image_count=input_image_count,
    )


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    knowledge_error = getattr(request.app.state, "knowledge_index_error", None)
    return {
        "status": "degraded" if knowledge_error else "ok",
        "service": request.app.state.settings.app_name,
        "knowledge": {
            "status": "degraded" if knowledge_error else "ready",
            "chunks_indexed": getattr(request.app.state, "knowledge_chunks_indexed", 0),
            "error": knowledge_error,
        },
    }


@router.post("/agent/run", response_model=AgentResponse)
async def run(
    request: AgentRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> AgentResponse:
    graph = http_request.app.state.graph_for_user(principal.user_id)
    asset_store = getattr(http_request.app.state, "asset_store", None)
    _validate_asset_references(request.input_images, asset_store, principal)
    request, revision_context = await _prepare_turn(graph, request, principal.user_id)
    _validate_asset_references(request.input_images, asset_store, principal)

    state = await run_agent(
        graph,
        request,
        revision_context=revision_context,
        user_id=principal.user_id,
        roles=principal.roles,
        auth_mode=principal.auth_mode,
    )
    return _response_from_state(state)


@router.post("/agent/stream")
async def stream_agent(
    request: AgentRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> StreamingResponse:
    """Stream plan/review progress, then pause until the user approves the prompt."""
    graph = http_request.app.state.graph_for_user(principal.user_id)
    asset_store = getattr(http_request.app.state, "asset_store", None)
    _validate_asset_references(request.input_images, asset_store, principal)
    prepared, revision_context = await _prepare_turn(
        graph,
        request.model_copy(update={"require_confirmation": True}),
        principal.user_id,
    )
    session_id = prepared.session_id or str(uuid4())
    prepared = prepared.model_copy(update={"session_id": session_id})
    _validate_asset_references(prepared.input_images, asset_store, principal)
    initial = {
        "request_id": str(uuid4()),
        "session_id": session_id,
        "user_id": principal.user_id,
        "auth_mode": principal.auth_mode,
        "roles": sorted(principal.roles),
        "request": prepared.model_dump(),
        "revision_context": revision_context,
    }
    initial["diagnostics"] = new_request_diagnostics(
        initial["request_id"],
        session_id,
    )
    config = checkpoint_config(principal.user_id, session_id)
    return StreamingResponse(
        _stream_graph(graph, initial, config),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/agent/confirm")
async def confirm_agent(
    body: AgentConfirmationRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> StreamingResponse:
    graph = http_request.app.state.graph_for_user(principal.user_id)
    config = checkpoint_config(principal.user_id, body.session_id)
    snapshot = await graph.aget_state(config)
    if not snapshot or snapshot.values.get("user_id") != principal.user_id:
        raise HTTPException(status_code=404, detail="Session checkpoint was not found")
    if snapshot.values.get("status") != "awaiting_confirmation":
        raise HTTPException(status_code=409, detail="No prompt is waiting for confirmation")
    if snapshot.values.get("request_id") != body.request_id:
        raise HTTPException(status_code=409, detail="request_id does not match the pending plan")
    if "approval_gate" not in snapshot.next:
        raise HTTPException(
            status_code=409, detail="The plan approval checkpoint is no longer active"
        )
    pending_request = snapshot.values.get("request")
    if isinstance(pending_request, dict):
        request_data = AgentRequest.model_validate(pending_request)
        _validate_asset_references(
            request_data.input_images,
            getattr(http_request.app.state, "asset_store", None),
            principal,
        )
    update_state = getattr(graph, "aupdate_state", None)
    if callable(update_state):
        await update_state(
            config,
            {
                "user_id": principal.user_id,
                "roles": sorted(principal.roles),
                "auth_mode": principal.auth_mode,
            },
        )
    return StreamingResponse(
        _stream_graph(graph, Command(resume={"approved": body.approved}), config),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _prepare_turn(
    graph,
    request: AgentRequest,
    user_id: str = "local-user",
) -> tuple[AgentRequest, dict | None]:
    revision_context = None
    question = asks_about_image(request.message)
    if question and request.input_images:
        return request, None
    if request.session_id and (question or _is_follow_up_request(request.message)):
        snapshot = await graph.aget_state(checkpoint_config(user_id, request.session_id))
        previous = snapshot.values if snapshot else {}
        if previous.get("user_id") != user_id:
            return request, None
        if question:
            # Reading an owned output is not a revision. Never copy a seed, workflow
            # or submission decision into a question. Legacy anchors predate last_output.
            output = previous.get("last_output") or previous.get("last_image_turn") or previous
            if (
                output.get("user_id") == user_id
                and output.get("session_id") == request.session_id
                and output.get("output_images")
            ):
                request = request.model_copy(update={"input_images": output["output_images"][:1]})
            return request, None
        # Legacy checkpoints only have the immediate turn. New ones retain
        # a compact successful image turn even after intervening chat.
        anchor = previous.get("last_image_turn")
        if anchor and previous.get("status") != "awaiting_confirmation":
            if anchor.get("user_id") != user_id or anchor.get("session_id") != request.session_id:
                return request, None
            previous = anchor
        previous_outputs = previous.get("output_images", [])
        previous_plan = previous.get("plan") or {}
        if (
            previous.get("status") in {"completed", "planned", "awaiting_confirmation"}
            and previous_plan
            and previous_plan.get("intent")
            in {"text_to_image", "image_edit", "image_prompt"}
        ):
            previous_request = AgentRequest.model_validate(previous["request"])
            # A new upload takes precedence over an unrelated earlier scene.
            original_input_images = (previous.get("revision_context") or {}).get(
                "original_input_images", previous_request.input_images
            )
            if request.input_images and request.input_images not in (
                previous_request.input_images, original_input_images, previous_outputs[:1]
            ):
                return request, None
            revision_context = _build_revision_context(
                previous_request,
                previous_plan,
                previous_outputs,
                previous.get("revision_context"),
            )
            submit_previous_prompt = (
                previous_plan.get("intent")
                in {"text_to_image", "image_edit", "image_prompt"}
                and bool(str(previous_plan.get("prompt") or "").strip())
                and _requests_previous_prompt_submission(request.message)
            )
            if submit_previous_prompt:
                revision_context["submit_previous_prompt"] = True
                previous_inputs = previous_plan.get("input_images") or previous_request.input_images
                if not request.input_images and previous_inputs:
                    request = request.model_copy(
                        update={
                            "input_images": previous_inputs,
                            "workflow": request.workflow or previous_plan.get("workflow"),
                        }
                    )
            if not submit_previous_prompt and previous_outputs:
                request = request.model_copy(update={"input_images": previous_outputs[:1]})
            if request.workflow is None or request.workflow == previous_request.workflow:
                inherited = previous_plan.get("workflow", request.workflow)
                # When an output becomes a reference, let the classifier choose
                # an editing template before model-specific retrieval begins.
                if request.input_images and (inherited or "").startswith("text_to_image_"):
                    inherited = None
                request = request.model_copy(
                    update={
                        "workflow": inherited,
                        "seed": request.seed
                        if request.seed is not None
                        else previous_plan.get("seed"),
                    }
                )
    return request, revision_context


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def _stream_graph(graph, graph_input, config) -> AsyncIterator[str]:
    request_id = graph_input.get("request_id") if isinstance(graph_input, dict) else None
    session_id = graph_input.get("session_id") if isinstance(graph_input, dict) else None
    current_stage = "request_received"
    if not request_id or not session_id:
        snapshot = await graph.aget_state(config)
        state = snapshot.values if snapshot else {}
        request_id = request_id or state.get("request_id")
        session_id = session_id or state.get("session_id")
    try:
        yield _sse(
            "progress",
            {
                "request_id": request_id,
                "session_id": session_id,
                "stage": current_stage,
                "phase": "started",
            },
        )
        async for item in graph.astream_events(graph_input, config=config, version="v2"):
            node = item.get("metadata", {}).get("langgraph_node")
            if node not in {
                "classify_intent",
                "retrieve_context",
                "analyze_reference_images",
                "plan_task",
                "review_task",
                "approval_gate",
                "call_comfyui",
                "analyze_output",
                "reflect_output",
            }:
                continue
            if item.get("event") == "on_chain_start":
                current_stage = node
                yield _sse(
                    "progress",
                    {
                        "request_id": request_id,
                        "session_id": session_id,
                        "stage": node,
                        "phase": "started",
                    },
                )
            elif item.get("event") == "on_chain_end":
                output = item.get("data", {}).get("output")
                if node == "review_task" and isinstance(output, dict) and output.get("plan"):
                    yield _sse(
                        "plan",
                        {
                            "request_id": request_id,
                            "session_id": session_id,
                            "plan": output["plan"],
                            "plan_review": output.get("plan_review", {}),
                            "planner_error": output.get("planner_error"),
                        },
                    )
                yield _sse(
                    "progress",
                    {
                        "request_id": request_id,
                        "session_id": session_id,
                        "stage": node,
                        "phase": "completed",
                    },
                )
        snapshot = await graph.aget_state(config)
        if snapshot and snapshot.values:
            state = snapshot.values
            if state.get("status") == "awaiting_confirmation":
                yield _sse(
                    "awaiting_confirmation",
                    {
                        "session_id": state.get("session_id"),
                        "request_id": state.get("request_id"),
                        "plan": state.get("plan", {}),
                        "plan_review": state.get("plan_review", {}),
                    },
                )
            yield _sse("result", _response_from_state(state).model_dump())
        else:
            yield _sse(
                "error",
                {
                    "request_id": request_id,
                    "session_id": session_id,
                    "stage": current_stage,
                    "error_type": "EmptyAgentState",
                    "detail": "Agent produced no state",
                },
            )
    except Exception as exc:  # noqa: BLE001 - report unexpected stream failures to the client
        yield _sse(
            "error",
            {
                "request_id": request_id,
                "session_id": session_id,
                "stage": current_stage,
                "error_type": type(exc).__name__,
                "detail": str(exc),
            },
        )


def _requests_previous_prompt_submission(message: str) -> bool:
    normalized = message.casefold()
    submit_action = any(
        marker in normalized
        for marker in (
            "提交",
            "开始生成",
            "生成图像",
            "生成图片",
            "生成吧",
            "执行生成",
            "submit",
            "send",
            "run",
            "generate image",
        )
    )
    refers_to_prompt = any(
        marker in normalized
        for marker in ("comfyui", "提示词", "prompt", "这个", "刚才", "上一轮", "previous")
    )
    return submit_action and refers_to_prompt


def _is_follow_up_request(message: str) -> bool:
    normalized = message.casefold()
    # Discussed constraints need text only. Generic “刚才” and “继续”
    # must not attach an old image to unrelated questions.
    if starts_new_task(message):
        return False
    markers = (
        "上一张",
        "前一张",
        "刚生成的图",
        "previous image",
        "last image",
        "same image",
        "previous prompt",
        "上张图",
        "刚才那张",
        "刚刚那张",
    )
    if any(marker in normalized for marker in markers):
        return True
    if refers_to_discussion(message):
        return False
    if requests_image_change(message) or _requests_previous_prompt_submission(message):
        return True
    references = ("继续", "接着", "刚才", "刚刚", "上一轮", "上一次", "在此基础上", "continue")
    changes = (
        "画面", "图像", "图片", "这张", "改成", "改为", "修改", "换成", "构图",
        "背景", "提示词", "画下去", "调整", "editing", "change", "image", "prompt",
    )
    return any(word in normalized for word in references) and any(
        word in normalized for word in changes
    )


def _build_revision_context(
    previous_request: AgentRequest,
    previous_plan: dict,
    previous_outputs: list[str],
    prior_context: dict | None = None,
) -> dict:
    return {
        "original_request": previous_request.message,
        "original_input_images": (prior_context or {}).get(
            "original_input_images", previous_request.input_images
        ),
        "previous_plan": {
            key: previous_plan.get(key)
            for key in ("intent", "workflow", "prompt", "negative_prompt", "input_images", "seed")
        },
        "previous_output_images": previous_outputs[:3],
        "previous_output_count": len(previous_outputs),
    }


@router.get("/memory")
async def search_memory(
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    query: str = Query(min_length=1, max_length=2000),
    limit: int = Query(default=10, ge=1, le=100),
    memory_type: MemoryType | None = None,
    session_id: str | None = None,
    kind: str | None = None,
) -> dict:
    if not query.strip():
        raise HTTPException(status_code=422, detail="query must not be blank")
    items = await http_request.app.state.memory_store.search(
        query,
        limit=limit,
        memory_types=[memory_type] if memory_type else None,
        session_id=session_id,
        kind=kind,
        user_id=principal.user_id,
    )
    from app.tools.memory import serialize_memory

    return {"items": [serialize_memory(item) for item in items]}


@router.delete("/memory")
async def delete_memory(
    body: MemoryDeleteRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict[str, int]:
    deleted = await http_request.app.state.memory_store.delete(
        **body.model_dump(), user_id=principal.user_id
    )
    return {"deleted": deleted}


@router.post("/memory/organize")
async def organize_memory(
    body: MemoryOrganizeRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict[str, Any]:
    return await http_request.app.state.memory_store.organize_semantic_memories(
        confirmed=body.confirmed,
        similarity_threshold=body.similarity_threshold,
        user_id=principal.user_id,
    )


@router.post("/agent/feedback", response_model=AgentResponse)
async def feedback(
    request: AgentFeedbackRequest,
    http_request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> AgentResponse:
    graph = http_request.app.state.graph_for_user(principal.user_id)
    config = checkpoint_config(principal.user_id, request.session_id)
    snapshot = await graph.aget_state(config)
    previous = snapshot.values if snapshot else {}

    if not previous or previous.get("user_id") != principal.user_id:
        raise HTTPException(status_code=404, detail="Session checkpoint was not found")
    if previous.get("request_id") != request.request_id:
        raise HTTPException(
            status_code=409, detail="request_id is not the latest task in this session"
        )
    if previous.get("status") != "completed" or not previous.get("output_images"):
        raise HTTPException(
            status_code=409, detail="Feedback requires a completed task with output images"
        )

    previous_request = AgentRequest.model_validate(previous["request"])
    previous_plan = previous.get("plan", {})
    feedback_text = request.feedback.strip()
    if not feedback_text:
        raise HTTPException(status_code=422, detail="feedback must not be blank")

    revised_request = AgentRequest(
        message=feedback_text,
        workflow=previous_plan.get("workflow", previous_request.workflow),
        input_images=previous.get("output_images", [])[:1],
        seed=(
            previous_request.seed
            if previous_request.seed is not None
            else previous_plan.get("seed")
        ),
        dry_run=request.dry_run if request.dry_run is not None else previous_request.dry_run,
        session_id=request.session_id,
    )
    _validate_asset_references(
        revised_request.input_images,
        getattr(http_request.app.state, "asset_store", None),
        principal,
    )
    revision_context = _build_revision_context(
        previous_request,
        previous_plan,
        previous["output_images"],
    )
    state = await run_agent(
        graph,
        revised_request,
        revision_context=revision_context,
        user_id=principal.user_id,
        roles=principal.roles,
        auth_mode=principal.auth_mode,
    )
    return _response_from_state(state)


def _response_from_state(state: dict) -> AgentResponse:
    tool_result = state.get("tool_result", {})
    return AgentResponse(
        request_id=state["request_id"],
        session_id=state["session_id"],
        intent=state["intent"],
        intent_classifier=state.get("intent_classifier", "unknown"),
        intent_classifier_error=state.get("intent_classifier_error"),
        status=state.get("status", "failed"),
        message=state.get("response_message", ""),
        output_images=state.get("output_images", []),
        job_id=tool_result.get("prompt_id"),
        plan=state.get("plan", {}),
        planner_error=state.get("planner_error"),
        workflow_check=tool_result.get("workflow_check", {}),
        plan_review=state.get("plan_review", {}),
        retrieved_memories=state.get("retrieved_memories", []),
        retrieved_semantic_memories=state.get("semantic_memories", []),
        retrieved_episodic_memories=state.get("episodic_memories", []),
        retrieved_perceptual_memories=state.get("perceptual_memories", []),
        knowledge_queries=state.get("knowledge_queries", []),
        retrieved_knowledge=state.get("retrieved_knowledge", []),
        prompt_guideline_query=state.get("prompt_guideline_query", ""),
        retrieved_prompt_guidelines=state.get("retrieved_prompt_guidelines", []),
        prompt_tag_query=state.get("prompt_tag_query", ""),
        retrieved_prompt_tags=state.get("retrieved_prompt_tags", []),
        reference_image_analysis=state.get("reference_image_analysis", {}),
        image_analysis=state.get("image_analysis", {}),
        reflection_history=state.get("reflection_history", []),
        reflection_retry_failed=state.get("reflection_retry_failed", False),
        tool_calls=state.get("tool_call_results", []),
        diagnostics=state.get("diagnostics", {}),
        error=state.get("error"),
    )
