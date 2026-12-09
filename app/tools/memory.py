from typing import Any

from app.memory.store import MemoryStore
from app.schemas import MemoryDeleteRequest, MemorySearchToolRequest
from app.tools.registry import ToolInvocationContext


def serialize_memory(item: Any) -> dict[str, Any]:
    return {
        "id": item.id,
        "text": item.text,
        "memory_type": item.memory_type,
        "kind": item.kind,
        "importance": item.importance,
        "relevance_score": item.relevance_score,
        "session_id": item.session_id,
        "request_id": item.request_id,
        "user_id": item.user_id,
        "created_at": item.created_at.isoformat(),
        "metadata": item.metadata,
    }


class MemoryTool:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    async def search(
        self, request: MemorySearchToolRequest, context: ToolInvocationContext
    ) -> dict[str, Any]:
        items = await self.store.search(
            request.query,
            limit=request.limit,
            memory_types=[request.memory_type] if request.memory_type else None,
            session_id=request.session_id,
            kind=request.kind,
            user_id=context.user_id,
        )
        serialized = []
        seen_text: set[tuple[str, str]] = set()
        for item in items:
            payload = serialize_memory(item)
            key = (payload["memory_type"], payload["text"].strip().casefold())
            if key in seen_text:
                continue
            seen_text.add(key)
            serialized.append(payload)
        return {"items": serialized, "count": len(serialized)}

    async def delete(
        self, request: MemoryDeleteRequest, context: ToolInvocationContext
    ) -> dict[str, int]:
        deleted = await self.store.delete(**request.model_dump(), user_id=context.user_id)
        return {"deleted": deleted}
