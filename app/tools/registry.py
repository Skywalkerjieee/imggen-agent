import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ToolInvocationContext:
    user_id: str
    request_id: str
    session_id: str
    roles: frozenset[str] = frozenset()
    auth_mode: str = "disabled"
    input_images: tuple[str, ...] = ()
    image_analyzer: Any | None = None
    reference_image_analysis: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ToolRegistration:
    name: str
    description: str
    arguments_model: type[BaseModel]
    handler: Callable[[BaseModel, ToolInvocationContext], Awaitable[Any]]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolRegistration] = {}

    def register(
        self,
        name: str,
        description: str,
        arguments_model: type[BaseModel],
        handler: Callable[[BaseModel, ToolInvocationContext], Awaitable[Any]],
    ) -> None:
        if name in self._tools:
            raise ValueError(f"Tool '{name}' is already registered")
        self._tools[name] = ToolRegistration(name, description, arguments_model, handler)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.arguments_model.model_json_schema(),
            }
            for tool in self._tools.values()
        ]

    async def invoke(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ToolInvocationContext,
    ) -> dict[str, Any]:
        started = perf_counter()

        def result_with_duration(result: dict[str, Any]) -> dict[str, Any]:
            return {
                **result,
                "duration_ms": round(max(0.0, (perf_counter() - started) * 1000), 3),
            }

        tool = self._tools.get(name)
        if tool is None:
            return result_with_duration(
                {
                    "tool": name,
                    "status": "error",
                    "data": None,
                    "error": {
                        "code": "unknown_tool",
                        "message": f"Tool '{name}' is not registered",
                    },
                }
            )

        try:
            parsed_arguments = tool.arguments_model.model_validate(arguments)
        except ValidationError as exc:
            return result_with_duration(
                {
                    "tool": name,
                    "status": "error",
                    "data": None,
                    "error": {
                        "code": "invalid_arguments",
                        "message": "Tool arguments failed validation",
                        "details": exc.errors(include_input=False),
                    },
                }
            )

        try:
            data = await tool.handler(parsed_arguments, context)
        except Exception as exc:
            logger.exception(
                "Tool '%s' failed request_id=%s user_id=%s",
                name,
                context.request_id,
                context.user_id,
            )
            details = getattr(exc, "report", None)
            return result_with_duration(
                {
                    "tool": name,
                    "status": "error",
                    "data": None,
                    "error": {
                        "code": "tool_execution_failed",
                        "message": str(exc),
                        **({"details": details} if details is not None else {}),
                    },
                }
            )

        return result_with_duration(
            {"tool": name, "status": "success", "data": data, "error": None}
        )
