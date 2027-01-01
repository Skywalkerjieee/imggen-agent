import logging
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.assets_routes import router as assets_router
from app.api.auth import router as auth_router
from app.api.product_routes import router as product_router
from app.api.routes import router
from app.api.settings_routes import router as settings_router
from app.assets import AssetStore, FileAssetStore
from app.config import Settings, get_settings
from app.db.session import create_database_engine, create_session_factory
from app.knowledge.factory import build_knowledge_store
from app.knowledge.indexer import index_knowledge_directory
from app.knowledge.retrieval import KnowledgeRetriever
from app.llm.client import LocalLLMClient
from app.llm.user_settings import resolve_user_llm_client
from app.memory.factory import build_memory_store
from app.memory.postgres import PostgresMemoryStore
from app.object_store import build_object_store
from app.product_assets import ProductAssetService
from app.security.checkpoints import postgres_checkpoint_connection_string
from app.services.agent_graph import build_graph
from app.tools.builtin import build_tool_registry
from app.tools.comfyui import ComfyUITool
from app.tools.workflow_loader import WorkflowLoader
from app.vision import LocalVisionClient, OpenAICompatibleVisionClient

logger = logging.getLogger(__name__)


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict | None = None,
    headers: dict | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", str(uuid4()))
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                "details": details or {},
            }
        },
        headers={**(headers or {}), "X-Request-ID": request_id},
    )


class UTF8JSONResponse(JSONResponse):
    """Declare the response charset for clients with legacy JSON decoding."""

    media_type = "application/json; charset=utf-8"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asset_root = settings.asset_root_dir
    if not asset_root.is_absolute():
        asset_root = Path(__file__).resolve().parent.parent / asset_root
    asset_store = AssetStore(asset_root, max_bytes=settings.asset_max_bytes)
    file_asset_store = FileAssetStore(asset_root, max_bytes=settings.asset_max_bytes)
    memory_projection = build_memory_store(settings)
    memory = (
        PostgresMemoryStore(memory_projection, lambda: app.state.db_session_factory)
        if settings.p0_database_url
        else memory_projection
    )
    knowledge = build_knowledge_store(settings)
    knowledge_retriever = KnowledgeRetriever(
        knowledge,
        default_limit=settings.knowledge_retrieval_limit,
    )
    workflow_loader = WorkflowLoader(settings.comfyui_workflow_dir)
    comfyui = ComfyUITool(
        base_url=settings.comfyui_base_url,
        workflow_loader=workflow_loader,
        timeout=settings.comfyui_client_timeout_seconds,
        asset_store=asset_store,
    )
    llm = (
        LocalLLMClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout=settings.llm_timeout_seconds,
        )
        if settings.llm_enabled
        else None
    )
    image_analyzer = (
        LocalVisionClient(
            base_url=settings.image_analysis_base_url,
            model=settings.image_analysis_model,
            timeout=settings.image_analysis_timeout_seconds,
            num_ctx=settings.image_analysis_num_ctx,
        )
        if settings.image_analysis_enabled
        else None
    )
    tool_registry = build_tool_registry(
        comfyui,
        memory,
        knowledge,
        knowledge_retriever=knowledge_retriever,
        image_analysis_enabled=settings.image_analysis_enabled,
    )
    object_store = build_object_store(settings)

    def compile_graph(checkpointer, llm_client=None, image_analyzer_client=None):
        if llm_client is None:
            llm_client = llm
        if image_analyzer_client is None:
            image_analyzer_client = image_analyzer
        return build_graph(
            comfyui,
            memory,
            llm=llm_client,
            default_dry_run=settings.dry_run,
            classifier_history_limit=settings.classifier_history_limit,
            planner_history_limit=settings.planner_history_limit,
            allowed_workflows=workflow_loader.names(),
            checkpointer=checkpointer,
            knowledge_store=knowledge,
            knowledge_limit=settings.knowledge_retrieval_limit,
            knowledge_retriever=knowledge_retriever,
            image_analyzer=image_analyzer_client,
            tool_registry=tool_registry,
        )

    async def prepare_knowledge_base() -> None:
        directory = settings.knowledge_base_dir
        if not directory.is_absolute():
            directory = Path(__file__).resolve().parent.parent / directory
        try:
            app.state.knowledge_chunks_indexed = await index_knowledge_directory(
                directory,
                knowledge,
                chunk_size=settings.knowledge_chunk_size,
                chunk_overlap=settings.knowledge_chunk_overlap,
            )
            app.state.knowledge_index_error = None
        except Exception as exc:  # noqa: BLE001
            # RAG indexing depends on Ollama embeddings and Qdrant. Those are
            # optional for image generation and must not block API startup.
            app.state.knowledge_chunks_indexed = 0
            app.state.knowledge_index_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "Knowledge base indexing skipped; starting without indexed RAG data: %s",
                app.state.knowledge_index_error,
            )

    async def close_stores() -> None:
        for store in (memory, knowledge):
            close = getattr(store, "close", None)
            if close is not None:
                await close()
        oidc_http = getattr(app.state, "oidc_http", None)
        if oidc_http is not None:
            await oidc_http.aclose()
        database_engine = getattr(app.state, "database_engine", None)
        if database_engine is not None:
            database_engine.dispose()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.p0_database_url:
            engine = create_database_engine(settings.p0_database_url)
            app.state.database_engine = engine
            app.state.db_session_factory = create_session_factory(engine)
            if object_store is not None:
                app.state.product_asset_service = ProductAssetService(
                    lambda: app.state.db_session_factory,
                    object_store,
                    max_bytes=settings.asset_max_bytes,
                    retention_days=settings.asset_retention_days,
                )
                comfyui.product_asset_service = app.state.product_asset_service
            if settings.auth_mode == "oidc":
                import httpx

                app.state.oidc_http = httpx.AsyncClient(timeout=10, follow_redirects=False)
        try:
            await prepare_knowledge_base()
            if settings.checkpoint_backend == "memory":
                checkpointer = InMemorySaver()
                app.state.agent_checkpointer = checkpointer
                app.state.agent_graph = compile_graph(checkpointer)
                yield
                return

            if settings.checkpoint_backend == "postgres":
                if not settings.p0_database_url:
                    raise RuntimeError("P0_DATABASE_URL is required for PostgreSQL checkpoints")
                try:
                    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
                except ImportError as exc:  # pragma: no cover - deployment-only dependency
                    raise RuntimeError(
                        "Install the p0 optional dependencies for PostgreSQL checkpoints"
                    ) from exc
                connection_string = postgres_checkpoint_connection_string(settings.p0_database_url)
                async with AsyncPostgresSaver.from_conn_string(connection_string) as checkpointer:
                    await checkpointer.setup()
                    app.state.agent_checkpointer = checkpointer
                    app.state.agent_graph = compile_graph(checkpointer)
                    yield
                return

            checkpoint_path = settings.checkpoint_db_path
            if not checkpoint_path.is_absolute():
                checkpoint_path = Path(__file__).resolve().parent.parent / checkpoint_path
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

            async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
                await checkpointer.setup()
                app.state.agent_checkpointer = checkpointer
                app.state.agent_graph = compile_graph(checkpointer)
                yield
        finally:
            await close_stores()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        default_response_class=UTF8JSONResponse,
    )
    app.state.settings = settings
    app.state.knowledge_chunks_indexed = 0
    app.state.knowledge_index_error = None
    app.state.memory_store = memory
    app.state.memory_projection_store = memory_projection
    app.state.asset_store = asset_store
    app.state.file_asset_store = file_asset_store
    app.state.object_store = object_store
    app.state.product_asset_service = None
    app.state.comfyui = comfyui
    app.state.tool_registry = tool_registry
    app.state.compile_agent_graph = compile_graph

    def graph_for_user(user_id: str):
        factory = getattr(app.state, "db_session_factory", None)
        user_llm = resolve_user_llm_client(factory, user_id, settings, llm) if factory else llm
        user_image_analyzer = image_analyzer
        if (
            settings.image_analysis_enabled
            and user_llm is not None
            and user_llm is not llm
        ):
            user_image_analyzer = OpenAICompatibleVisionClient(
                base_url=user_llm.base_url,
                api_key=user_llm.api_key,
                model=user_llm.model,
                timeout=settings.image_analysis_timeout_seconds,
            )
        checkpointer = getattr(app.state, "agent_checkpointer", None)
        if checkpointer is None and user_llm is llm and user_image_analyzer is image_analyzer:
            return app.state.agent_graph
        return compile_graph(checkpointer, user_llm, user_image_analyzer)

    app.state.graph_for_user = graph_for_user

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        code_by_status = {
            400: "bad_request",
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            413: "payload_too_large",
            415: "unsupported_media_type",
            422: "invalid_request",
            429: "rate_limited",
            503: "service_unavailable",
        }
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        details = exc.detail if isinstance(exc.detail, dict) else {}
        return _error_response(
            request,
            exc.status_code,
            code_by_status.get(exc.status_code, "http_error"),
            message,
            details,
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        errors = [
            {
                "location": list(error.get("loc", ())),
                "message": error.get("msg", "Invalid value"),
                "type": error.get("type", "value_error"),
            }
            for error in exc.errors()
        ]
        return _error_response(
            request, 422, "invalid_request", "Request validation failed", {"errors": errors}
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        logger.error(
            "Unhandled API error request_id=%s type=%s",
            request.state.request_id,
            type(exc).__name__,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return _error_response(request, 500, "internal_error", "Internal server error")

    app.include_router(router)
    app.include_router(product_router)
    app.include_router(settings_router)
    app.include_router(assets_router)
    if settings.auth_mode == "oidc":
        app.include_router(auth_router)
    return app


app = create_app()
