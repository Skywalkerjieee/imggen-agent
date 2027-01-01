"""PostgreSQL-authoritative memory storage with a rebuildable search projection."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from app.db.identity import ensure_database_user
from app.db.repositories import MemoryRepository, transaction
from app.memory.models import MemoryItem, MemoryType
from app.memory.store import _memory_point_id

logger = logging.getLogger(__name__)


def _record_type(item: MemoryItem) -> str | None:
    return {
        "semantic": "preference",
        "episodic": "episodic",
        "perceptual": "perceptual",
    }.get(item.memory_type)


def _uuid_for_item(item: MemoryItem) -> UUID:
    try:
        return UUID(str(item.id))
    except (ValueError, TypeError, AttributeError):
        owner_namespace = uuid5(NAMESPACE_URL, f"imggen-agent:memory-owner:{item.user_id}")
        return uuid5(owner_namespace, str(item.id or item.text))


def _metadata(item: MemoryItem) -> dict[str, Any]:
    return {
        "importance": item.importance,
        "session_id": item.session_id,
        "request_id": item.request_id,
        "kind": item.kind,
        "enabled": item.enabled,
        "source_metadata": dict(item.metadata or {}),
        "external_user_id": item.user_id,
    }


def _as_item(record, external_user_id: str) -> MemoryItem:
    metadata = record.memory_metadata or {}
    memory_type = {
        "preference": "semantic",
        "episodic": "episodic",
        "perceptual": "perceptual",
    }[record.memory_type]
    return MemoryItem(
        id=str(record.id),
        text=record.canonical_text,
        memory_type=memory_type,
        importance=float(metadata.get("importance", 0.5)),
        session_id=metadata.get("session_id"),
        request_id=metadata.get("request_id"),
        user_id=external_user_id,
        enabled=bool(metadata.get("enabled", True)),
        kind=metadata.get("kind"),
        metadata=metadata.get("source_metadata", {}),
        created_at=record.created_at or datetime.now(UTC),
    )


class PostgresMemoryStore:
    def __init__(self, projection, factory_getter) -> None:
        self.projection = projection
        self._factory_getter = factory_getter

    def _persist(self, item: MemoryItem) -> None:
        memory_type = _record_type(item)
        if memory_type is None:
            return
        external_user_id = item.user_id
        memory_id = _uuid_for_item(item)
        item.id = str(memory_id)
        point_id = UUID(_memory_point_id(external_user_id, str(memory_id)))
        with transaction(self._factory_getter()) as db:
            user_id = ensure_database_user(db, external_user_id)
            MemoryRepository(db).upsert(
                user_id,
                memory_id,
                memory_type=memory_type,
                title=str((item.metadata or {}).get("title", ""))[:200],
                canonical_text=item.text,
                metadata=_metadata(item),
                qdrant_point_id=point_id,
            )

    async def add(self, item: MemoryItem) -> None:
        if item.memory_type == "working":
            await self.projection.add(item)
            return
        self._persist(item)
        original_id = UUID(item.id)
        try:
            await self.projection.add(item)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Memory projection write deferred error=%s", type(exc).__name__)
        if item.id != str(original_id):
            with transaction(self._factory_getter()) as db:
                owner_id = ensure_database_user(db, item.user_id)
                MemoryRepository(db).delete_owned(owner_id, original_id)
        self._persist(item)

    async def search(
        self,
        query: str,
        limit: int = 5,
        memory_types: list[MemoryType] | None = None,
        session_id: str | None = None,
        kind: str | None = None,
        *,
        user_id: str,
    ) -> list[MemoryItem]:
        return await self.search_with_report(
            query, limit=limit, memory_types=memory_types, session_id=session_id,
            kind=kind, user_id=user_id, report={},
        )

    async def search_with_report(
        self, query: str, *, limit: int, memory_types: list[MemoryType] | None,
        user_id: str, report: dict, session_id: str | None = None, kind: str | None = None,
    ) -> list[MemoryItem]:
        """查询当前用户的记忆，诊断只写入本次调用的字典，避免并发请求串用。"""
        try:
            projected = await self.projection.search(
                query,
                limit=limit,
                memory_types=memory_types,
                session_id=session_id,
                kind=kind,
                user_id=user_id,
            )
            report["projected"] = len(projected)
        except Exception as exc:  # noqa: BLE001
            # Outages lose similarity ranking; distinguish them from zero matches.
            report["status"] = "degraded"
            logger.warning("Memory projection search unavailable error=%s", type(exc).__name__)
            projected = []
        result = []
        with self._factory_getter()() as db:
            owner_id = ensure_database_user(db, user_id)
            repository = MemoryRepository(db)
            for candidate in projected:
                if candidate.user_id != user_id or not candidate.id:
                    continue
                try:
                    record = repository.get_owned(owner_id, UUID(candidate.id))
                except ValueError:
                    record = None
                if record is None:
                    continue
                if record.memory_type == "preference" and not bool(
                    (record.memory_metadata or {}).get("enabled", True)
                ):
                    continue
                item = _as_item(record, user_id)
                item.relevance_score = candidate.relevance_score
                result.append(item)
        if result or not query:
            return result[:limit]

        # Keep retrieval available during projection outages using authoritative text.
        report["text_fallback"] = True
        type_names = None
        if memory_types is not None:
            type_names = [
                {"semantic": "preference"}.get(value, value)
                for value in memory_types
                if value != "working"
            ]
        with self._factory_getter()() as db:
            owner_id = ensure_database_user(db, user_id)
            records = MemoryRepository(db).search_owned(owner_id, query=query, limit=limit)
            if type_names is not None:
                records = [record for record in records if record.memory_type in type_names]
            records = [
                record
                for record in records
                if record.memory_type != "preference"
                or bool((record.memory_metadata or {}).get("enabled", True))
            ]
            if session_id is not None:
                records = [
                    record
                    for record in records
                    if (record.memory_metadata or {}).get("session_id") == session_id
                ]
            if kind is not None:
                records = [
                    record
                    for record in records
                    if (record.memory_metadata or {}).get("kind") == kind
                ]
            return [_as_item(record, user_id) for record in records]

    async def delete(
        self,
        *,
        memory_id: str | None = None,
        session_id: str | None = None,
        memory_type: MemoryType | None = None,
        kind: str | None = None,
        user_id: str,
    ) -> int:
        if all(value is None for value in (memory_id, session_id, memory_type, kind)):
            raise ValueError("At least one memory deletion filter is required")
        type_name = {"semantic": "preference"}.get(memory_type, memory_type)
        deleted_ids: list[UUID] = []
        with transaction(self._factory_getter()) as db:
            owner_id = ensure_database_user(db, user_id)
            repository = MemoryRepository(db)
            candidates = repository.search_owned(owner_id, limit=1000)
            for record in candidates:
                metadata = record.memory_metadata or {}
                if memory_id is not None and str(record.id) != memory_id:
                    continue
                if session_id is not None and metadata.get("session_id") != session_id:
                    continue
                if type_name is not None and record.memory_type != type_name:
                    continue
                if kind is not None and metadata.get("kind") != kind:
                    continue
                if repository.delete_owned(owner_id, record.id):
                    deleted_ids.append(record.id)
        for deleted_id in deleted_ids:
            try:
                await self.projection.delete(memory_id=str(deleted_id), user_id=user_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Memory projection delete deferred error=%s", type(exc).__name__)
        return len(deleted_ids)

    async def organize_semantic_memories(
        self,
        *,
        confirmed: bool = False,
        similarity_threshold: float = 0.94,
        user_id: str,
    ) -> dict[str, Any]:
        result = await self.projection.organize_semantic_memories(
            confirmed=confirmed,
            similarity_threshold=similarity_threshold,
            user_id=user_id,
        )
        if not confirmed:
            return result
        with transaction(self._factory_getter()) as db:
            owner_id = ensure_database_user(db, user_id)
            repository = MemoryRepository(db)
            for group in result.get("groups", []):
                try:
                    keeper_id = UUID(group["keeper_id"])
                except (KeyError, ValueError, TypeError):
                    continue
                keeper = repository.get_owned(owner_id, keeper_id)
                if keeper is None:
                    continue
                keeper_entry = next(
                    (item for item in group.get("items", []) if item.get("id") == str(keeper_id)),
                    None,
                )
                if keeper_entry and isinstance(keeper_entry.get("text"), str):
                    keeper.canonical_text = keeper_entry["text"]
                metadata = dict(keeper.memory_metadata or {})
                metadata["source_metadata"] = {
                    **dict(metadata.get("source_metadata", {})),
                    "memory_organization": {
                        "method": "batch_similarity",
                        "source_ids": [keeper_id.hex, *group.get("duplicate_ids", [])],
                        "merged_at": datetime.now(UTC).isoformat(),
                    },
                }
                keeper.memory_metadata = metadata
                for duplicate in group.get("duplicate_ids", []):
                    try:
                        duplicate_id = UUID(duplicate)
                    except (ValueError, TypeError):
                        continue
                    repository.delete_owned(owner_id, duplicate_id)
        return result

    async def close(self) -> None:
        close = getattr(self.projection, "close", None)
        if close is not None:
            await close()
