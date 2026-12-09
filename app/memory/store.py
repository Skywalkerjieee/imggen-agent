import math
import re
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from app.memory.embeddings import EmbeddingProvider
from app.memory.models import MemoryItem, MemoryType, normalize_memory_type

_ONLINE_SEMANTIC_DUPLICATE_THRESHOLD = 0.97


def _require_user_id(user_id: str | None) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A non-empty user_id is required for memory operations")
    return user_id


def _memory_point_id(user_id: str, memory_id: str) -> str:
    """Return a Qdrant point ID that cannot collide across user namespaces."""
    user_namespace = uuid5(NAMESPACE_URL, f"imggen-agent:memory-user:{user_id}")
    return str(uuid5(user_namespace, memory_id))


def _canonical_memory_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _cosine_similarity(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def _source_texts(item: MemoryItem) -> list[str]:
    organization = (item.metadata or {}).get("memory_organization", {})
    previous = organization.get("source_texts", []) if isinstance(organization, dict) else []
    return [str(text) for text in previous if str(text).strip()] + [item.text.strip()]


def _merge_semantic_items(
    items: list[MemoryItem], *, similarity_threshold: float, method: str
) -> MemoryItem:
    keeper = max(items, key=lambda item: (item.importance, item.created_at))
    source_texts: list[str] = []
    seen_texts: set[str] = set()
    source_ids: list[str] = []
    seen_ids: set[str] = set()
    for item in items:
        for text in _source_texts(item):
            canonical = _canonical_memory_text(text)
            if canonical and canonical not in seen_texts:
                source_texts.append(text)
                seen_texts.add(canonical)
        organization = (item.metadata or {}).get("memory_organization", {})
        prior_ids = organization.get("source_ids", []) if isinstance(organization, dict) else []
        for source_id in [item.id, *prior_ids]:
            if source_id is not None and str(source_id) not in seen_ids:
                source_ids.append(str(source_id))
                seen_ids.add(str(source_id))

    metadata = dict(keeper.metadata or {})
    metadata["memory_organization"] = {
        "method": method,
        "similarity_threshold": similarity_threshold,
        "merged_at": datetime.now(UTC).isoformat(),
        "source_count": len(source_texts),
        "source_ids": source_ids[:100],
        "source_texts": source_texts[:20],
    }
    return MemoryItem(
        text=keeper.text,
        memory_type="semantic",
        importance=max(item.importance for item in items),
        id=keeper.id,
        session_id=None,
        request_id=None,
        user_id=keeper.user_id,
        kind="preference",
        metadata=metadata,
        created_at=max(item.created_at for item in items),
    )


def _semantic_duplicate_groups(
    entries: list[dict[str, Any]], similarity_threshold: float
) -> list[dict[str, Any]]:
    ordered = sorted(
        entries,
        key=lambda entry: (
            entry["item"].importance,
            entry["item"].created_at,
            str(entry["point_id"]),
        ),
        reverse=True,
    )
    clusters: list[list[dict[str, Any]]] = []
    for entry in ordered:
        item = entry["item"]
        if not _canonical_memory_text(item.text):
            continue
        for cluster in clusters:
            if cluster[0]["item"].user_id != item.user_id:
                continue
            pair_scores = []
            for member in cluster:
                member_item = member["item"]
                if _canonical_memory_text(member_item.text) == _canonical_memory_text(item.text):
                    pair_scores.append(1.0)
                else:
                    pair_scores.append(
                        _cosine_similarity(entry.get("vector"), member.get("vector"))
                    )
            if pair_scores and min(pair_scores) >= similarity_threshold:
                cluster.append(entry)
                break
        else:
            clusters.append([entry])

    groups = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        keeper = cluster[0]
        similarity = min(
            1.0
            if _canonical_memory_text(left["item"].text)
            == _canonical_memory_text(right["item"].text)
            else _cosine_similarity(left.get("vector"), right.get("vector"))
            for index, left in enumerate(cluster)
            for right in cluster[index + 1 :]
        )
        groups.append(
            {
                "keeper": keeper,
                "items": cluster,
                "similarity": similarity,
            }
        )
    return groups


def _public_duplicate_group(group: dict[str, Any]) -> dict[str, Any]:
    keeper = group["keeper"]
    duplicate_entries = [entry for entry in group["items"] if entry is not keeper]
    return {
        "keeper_id": str(keeper["item"].id or keeper["point_id"]),
        "duplicate_ids": [
            str(entry["item"].id or entry["point_id"]) for entry in duplicate_entries
        ],
        "similarity": round(float(group["similarity"]), 4),
        "items": [
            {
                "id": str(entry["item"].id or entry["point_id"]),
                "text": entry["item"].text,
                "importance": entry["item"].importance,
            }
            for entry in group["items"]
        ],
    }


class MemoryStore(Protocol):
    async def add(self, item: MemoryItem) -> None: ...

    async def search(
        self,
        query: str,
        limit: int = 5,
        memory_types: list[MemoryType] | None = None,
        session_id: str | None = None,
        kind: str | None = None,
        *,
        user_id: str,
    ) -> list[MemoryItem]: ...

    async def delete(
        self,
        *,
        memory_id: str | None = None,
        session_id: str | None = None,
        memory_type: MemoryType | None = None,
        kind: str | None = None,
        user_id: str,
    ) -> int: ...

    async def organize_semantic_memories(
        self,
        *,
        confirmed: bool = False,
        similarity_threshold: float = 0.94,
        user_id: str,
    ) -> dict[str, Any]: ...


class InMemoryMemoryStore:
    def __init__(self) -> None:
        self._items: list[MemoryItem] = []

    async def add(self, item: MemoryItem) -> None:
        _require_user_id(item.user_id)
        # Keep repeated checkpoint retries and repeated preferences idempotent.
        for index, existing in enumerate(self._items):
            same_id = (
                item.id is not None and item.id == existing.id and item.user_id == existing.user_id
            )
            same_record = (
                item.memory_type == "semantic"
                and existing.memory_type == "semantic"
                and item.user_id == existing.user_id
                and _canonical_memory_text(item.text)
                and _canonical_memory_text(item.text) == _canonical_memory_text(existing.text)
            )
            if same_id or same_record:
                if same_record and item.id != existing.id:
                    item.id = existing.id
                self._items[index] = item
                return
        self._items.append(item)

    async def upsert_exact(self, item: MemoryItem) -> None:
        """Upsert a user-managed record without semantic deduplication."""
        _require_user_id(item.user_id)
        if not item.id:
            raise ValueError("An ID is required for an exact memory upsert")
        for index, existing in enumerate(self._items):
            if existing.id == item.id and existing.user_id == item.user_id:
                self._items[index] = item
                return
        self._items.append(item)

    async def organize_semantic_memories(
        self,
        *,
        confirmed: bool = False,
        similarity_threshold: float = 0.94,
        user_id: str,
    ) -> dict[str, Any]:
        user_id = _require_user_id(user_id)
        entries = [
            {"point_id": item.id or str(index), "item": item, "vector": None}
            for index, item in enumerate(self._items)
            if item.memory_type == "semantic"
            if item.user_id == user_id
        ]
        groups = _semantic_duplicate_groups(entries, similarity_threshold)
        removed = sum(len(group["items"]) - 1 for group in groups) if confirmed else 0
        if confirmed and groups:
            merged_objects: set[int] = set()
            merged_items = []
            for group in groups:
                for entry in group["items"]:
                    merged_objects.add(id(entry["item"]))
                merged_items.append(
                    _merge_semantic_items(
                        [entry["item"] for entry in group["items"]],
                        similarity_threshold=similarity_threshold,
                        method="batch_similarity",
                    )
                )
            self._items = [item for item in self._items if id(item) not in merged_objects]
            self._items.extend(merged_items)
        return {
            "mode": "applied" if confirmed else "preview",
            "memory_type": "semantic",
            "similarity_threshold": similarity_threshold,
            "scanned": len(entries),
            "groups": [_public_duplicate_group(group) for group in groups],
            "merged_groups": len(groups) if confirmed else 0,
            "removed_records": removed,
        }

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
        user_id = _require_user_id(user_id)
        if limit <= 0 or memory_types == []:
            return []
        terms = _query_terms(query)
        eligible = [
            item
            for item in self._items
            if memory_types is None or item.memory_type in memory_types
            if session_id is None or item.session_id == session_id
            if kind is None or item.kind == kind
            if item.user_id == user_id
            if item.memory_type != "semantic" or item.enabled
        ]
        if not terms:
            return eligible[-limit:]

        scored = []
        now = datetime.now(UTC)
        for item in eligible:
            haystack_terms = _query_terms(item.text)
            lexical = len(terms & haystack_terms) / len(terms)
            if lexical <= 0:
                continue
            age_days = max((now - item.created_at).total_seconds() / 86400, 0)
            recency = 0.5 ** (age_days / 90)
            decayed_importance = item.importance * (0.5 ** (age_days / 180))
            score = lexical * 0.7 + decayed_importance * 0.2 + recency * 0.1
            scored.append((score, item.created_at, item))
        scored.sort(key=lambda value: (value[0], value[1]), reverse=True)
        return [replace(item, relevance_score=score) for score, _, item in scored[:limit]]

    async def delete(
        self,
        *,
        memory_id: str | None = None,
        session_id: str | None = None,
        memory_type: MemoryType | None = None,
        kind: str | None = None,
        user_id: str,
    ) -> int:
        user_id = _require_user_id(user_id)
        if all(value is None for value in (memory_id, session_id, memory_type, kind)):
            raise ValueError("At least one memory deletion filter is required")
        before = len(self._items)
        self._items = [
            item
            for item in self._items
            if not (
                (memory_id is None or item.id == memory_id)
                and (session_id is None or item.session_id == session_id)
                and (memory_type is None or item.memory_type == memory_type)
                and (kind is None or item.kind == kind)
                and item.user_id == user_id
            )
        ]
        return before - len(self._items)


def _query_terms(value: str) -> set[str]:
    terms: set[str] = set()
    for part in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", value.casefold()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            terms.update(part[index : index + 2] for index in range(len(part) - 1))
            if len(part) == 1:
                terms.add(part)
        else:
            terms.add(part)
    return terms


class QdrantMemoryStore:
    """Persist and retrieve long-term memories in a Qdrant collection."""

    def __init__(
        self,
        url: str,
        collection: str,
        dimension: int,
        embeddings: EmbeddingProvider,
    ) -> None:
        from qdrant_client import AsyncQdrantClient

        self._client = AsyncQdrantClient(url=url)
        self.collection = collection
        self.dimension = dimension
        self.embeddings = embeddings

    async def _ensure_collection(self) -> None:
        from qdrant_client.http import models

        if await self._client.collection_exists(self.collection):
            return
        await self._client.create_collection(
            collection_name=self.collection,
            vectors_config=models.VectorParams(
                size=self.dimension,
                distance=models.Distance.COSINE,
            ),
        )

    @staticmethod
    def _semantic_filter(models: Any, user_id: str) -> Any:
        user_id = _require_user_id(user_id)
        must_filters = [
            models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))
        ]
        return models.Filter(
            must=must_filters or None,
            must_not=[
                models.FieldCondition(key="enabled", match=models.MatchValue(value=False))
            ],
            should=[
                models.FieldCondition(key="memory_type", match=models.MatchValue(value="semantic")),
                models.FieldCondition(key="kind", match=models.MatchValue(value="preference")),
            ],
        )

    @staticmethod
    def _payload_for_item(item: MemoryItem, point_id: Any) -> dict[str, Any]:
        return {
            "id": str(item.id or point_id),
            "text": item.text,
            "memory_type": item.memory_type,
            "importance": item.importance,
            "session_id": item.session_id,
            "request_id": item.request_id,
            "user_id": item.user_id,
            "enabled": item.enabled,
            "kind": item.kind,
            "metadata": item.metadata,
            "created_at": item.created_at.isoformat(),
        }

    @staticmethod
    def _item_from_payload(payload: dict[str, Any], point_id: Any) -> MemoryItem:
        created_at = payload.get("created_at")
        try:
            timestamp = datetime.fromisoformat(created_at) if created_at else datetime.now(UTC)
        except (TypeError, ValueError):
            timestamp = datetime.now(UTC)
        return MemoryItem(
            text=str(payload.get("text", "")),
            memory_type=normalize_memory_type(payload.get("memory_type"), payload.get("kind")),
            importance=float(payload.get("importance", 0.5)),
            id=str(payload.get("id") or point_id),
            session_id=payload.get("session_id"),
            request_id=payload.get("request_id"),
            user_id=payload.get("user_id"),
            enabled=bool(payload.get("enabled", True)),
            kind=str(payload["kind"]) if payload.get("kind") else None,
            metadata=payload.get("metadata", {}),
            created_at=timestamp,
        )

    async def add(self, item: MemoryItem) -> None:
        from qdrant_client.http import models

        user_id = _require_user_id(item.user_id)
        vectors = await self.embeddings.embed([item.text])
        if len(vectors) != 1 or len(vectors[0]) != self.dimension:
            raise ValueError(
                f"Embedding dimension mismatch: expected {self.dimension}, "
                f"got {len(vectors[0]) if vectors else 0}"
            )
        await self._ensure_collection()
        logical_id = item.id
        if logical_id is None:
            if item.memory_type == "semantic" and _canonical_memory_text(item.text):
                logical_id = str(
                    uuid5(
                        NAMESPACE_URL,
                        f"imggen-agent:semantic:{user_id}:{_canonical_memory_text(item.text)}",
                    )
                )
            else:
                logical_id = str(uuid4())
        point_id: Any = _memory_point_id(user_id, logical_id)
        stored_item = replace(item, id=logical_id)
        vector = vectors[0]

        if item.memory_type != "semantic" and item.id is not None:
            existing_points, _ = await self._client.scroll(
                collection_name=self.collection,
                scroll_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="user_id", match=models.MatchValue(value=user_id)
                        ),
                        models.FieldCondition(key="id", match=models.MatchValue(value=logical_id)),
                    ]
                ),
                limit=1,
                with_payload=True,
                with_vectors=False,
            )
            if existing_points:
                point_id = existing_points[0].id

        if item.memory_type == "semantic" and _canonical_memory_text(item.text):
            response = await self._client.query_points(
                collection_name=self.collection,
                query=vector,
                limit=32,
                with_payload=True,
                query_filter=self._semantic_filter(models, user_id),
            )
            candidates = [
                point
                for point in response.points
                if float(getattr(point, "score", 0.0) or 0.0)
                >= _ONLINE_SEMANTIC_DUPLICATE_THRESHOLD
                and normalize_memory_type(
                    (point.payload or {}).get("memory_type"),
                    (point.payload or {}).get("kind"),
                )
                == "semantic"
                and (point.payload or {}).get("user_id") == user_id
            ]
            if candidates:
                match = max(candidates, key=lambda point: float(point.score or 0.0))
                point_id = getattr(match, "id", None) or (match.payload or {}).get("id") or point_id
                existing = self._item_from_payload(match.payload or {}, point_id)
                stored_item.id = existing.id
                if _canonical_memory_text(existing.text) != _canonical_memory_text(item.text):
                    stored_item = _merge_semantic_items(
                        [existing, item],
                        similarity_threshold=_ONLINE_SEMANTIC_DUPLICATE_THRESHOLD,
                        method="write_similarity",
                    )
                    stored_item.id = existing.id
                    merged_vectors = await self.embeddings.embed([stored_item.text])
                    if len(merged_vectors) != 1 or len(merged_vectors[0]) != self.dimension:
                        raise ValueError(
                            "Embedding dimension mismatch while merging semantic memory"
                        )
                    vector = merged_vectors[0]
            else:
                point_id = _memory_point_id(user_id, logical_id)

        await self._client.upsert(
            collection_name=self.collection,
            points=[
                models.PointStruct(
                    id=point_id,
                    vector=vector,
                    payload=self._payload_for_item(stored_item, point_id),
                )
            ],
        )
        item.id = str(stored_item.id)
        item.text = stored_item.text
        item.metadata = dict(stored_item.metadata or {})
        item.importance = stored_item.importance
        item.created_at = stored_item.created_at
        item.kind = stored_item.kind
        item.session_id = stored_item.session_id
        item.request_id = stored_item.request_id

    async def upsert_exact(self, item: MemoryItem) -> None:
        """Write one owner-scoped record without semantic duplicate merging."""
        from qdrant_client.http import models

        user_id = _require_user_id(item.user_id)
        if not item.id:
            raise ValueError("An ID is required for an exact memory upsert")
        vectors = await self.embeddings.embed([item.text])
        if len(vectors) != 1 or len(vectors[0]) != self.dimension:
            raise ValueError(
                f"Embedding dimension mismatch: expected {self.dimension}, "
                f"got {len(vectors[0]) if vectors else 0}"
            )
        await self._ensure_collection()
        point_id = _memory_point_id(user_id, item.id)
        await self._client.upsert(
            collection_name=self.collection,
            points=[
                models.PointStruct(
                    id=point_id,
                    vector=vectors[0],
                    payload=self._payload_for_item(item, point_id),
                )
            ],
        )

    async def set_enabled(
        self, *, memory_ids: list[str], user_id: str, enabled: bool
    ) -> None:
        user_id = _require_user_id(user_id)
        if not memory_ids:
            return
        await self._ensure_collection()
        point_ids = [_memory_point_id(user_id, memory_id) for memory_id in memory_ids]
        await self._client.set_payload(
            collection_name=self.collection,
            payload={"enabled": enabled},
            points=point_ids,
        )

    async def organize_semantic_memories(
        self,
        *,
        confirmed: bool = False,
        similarity_threshold: float = 0.94,
        user_id: str,
    ) -> dict[str, Any]:
        from qdrant_client.http import models

        user_id = _require_user_id(user_id)
        await self._ensure_collection()
        entries = []
        offset = None
        while True:
            scroll_filter = models.Filter(
                must=[models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))],
                should=[
                    models.FieldCondition(
                        key="memory_type", match=models.MatchValue(value="semantic")
                    ),
                    models.FieldCondition(key="kind", match=models.MatchValue(value="preference")),
                ],
            )
            records, offset = await self._client.scroll(
                collection_name=self.collection,
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=True,
                scroll_filter=scroll_filter,
            )
            for point in records:
                payload = point.payload or {}
                item = self._item_from_payload(payload, point.id)
                if item.memory_type != "semantic":
                    continue
                vector = point.vector
                if isinstance(vector, dict):
                    vector = next(iter(vector.values()), None)
                entries.append(
                    {
                        "point_id": point.id,
                        "item": item,
                        "vector": vector if isinstance(vector, list) else None,
                    }
                )
            if offset is None:
                break

        groups = _semantic_duplicate_groups(entries, similarity_threshold)
        removed_point_ids = []
        if confirmed and groups:
            merged_items = []
            keeper_point_ids = []
            for group in groups:
                merged = _merge_semantic_items(
                    [entry["item"] for entry in group["items"]],
                    similarity_threshold=similarity_threshold,
                    method="batch_similarity",
                )
                keeper_point_id = group["keeper"]["point_id"]
                keeper_point_ids.append(keeper_point_id)
                merged_items.append(merged)
                removed_point_ids.extend(
                    entry["point_id"] for entry in group["items"] if entry is not group["keeper"]
                )

            merged_vectors = await self.embeddings.embed([item.text for item in merged_items])
            if len(merged_vectors) != len(merged_items) or any(
                len(vector) != self.dimension for vector in merged_vectors
            ):
                raise ValueError("Embedding dimension mismatch while organizing semantic memories")
            await self._client.upsert(
                collection_name=self.collection,
                points=[
                    models.PointStruct(
                        id=point_id,
                        vector=vector,
                        payload=self._payload_for_item(item, point_id),
                    )
                    for item, point_id, vector in zip(
                        merged_items, keeper_point_ids, merged_vectors, strict=True
                    )
                ],
            )
            if removed_point_ids:
                await self._client.delete(
                    collection_name=self.collection,
                    points_selector=models.PointIdsList(points=removed_point_ids),
                    wait=True,
                )

        return {
            "mode": "applied" if confirmed else "preview",
            "memory_type": "semantic",
            "similarity_threshold": similarity_threshold,
            "scanned": len(entries),
            "groups": [_public_duplicate_group(group) for group in groups],
            "merged_groups": len(groups) if confirmed else 0,
            "removed_records": len(removed_point_ids),
        }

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
        user_id = _require_user_id(user_id)
        if limit <= 0 or memory_types == []:
            return []
        from qdrant_client.http import models

        vectors = await self.embeddings.embed([query])
        if len(vectors) != 1 or len(vectors[0]) != self.dimension:
            raise ValueError(
                f"Embedding dimension mismatch: expected {self.dimension}, "
                f"got {len(vectors[0]) if vectors else 0}"
            )
        await self._ensure_collection()
        must_filters = []
        if session_id is not None:
            must_filters.append(
                models.FieldCondition(key="session_id", match=models.MatchValue(value=session_id))
            )
        if kind is not None:
            must_filters.append(
                models.FieldCondition(key="kind", match=models.MatchValue(value=kind))
            )
        must_filters.append(
            models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))
        )
        should_filters = []
        if memory_types is not None:
            legacy_kinds = {
                "working": ["conversation"],
                "episodic": ["image_task"],
                "semantic": ["preference"],
                "perceptual": ["visual", "visual_observation"],
            }
            should_filters = [
                models.FieldCondition(
                    key="memory_type",
                    match=models.MatchAny(any=memory_types),
                ),
                models.FieldCondition(
                    key="kind",
                    match=models.MatchAny(
                        any=[
                            kind
                            for memory_type in memory_types
                            for kind in legacy_kinds[memory_type]
                        ]
                    ),
                ),
            ]
        query_filter = (
            models.Filter(
                must=must_filters,
                must_not=[
                    models.FieldCondition(
                        key="enabled", match=models.MatchValue(value=False)
                    )
                ],
                should=should_filters or None,
            )
            if must_filters or should_filters
            else None
        )
        response = await self._client.query_points(
            collection_name=self.collection,
            query=vectors[0],
            limit=limit,
            with_payload=True,
            query_filter=query_filter,
        )
        items = []
        for point in response.points:
            payload = point.payload or {}
            created_at = payload.get("created_at")
            try:
                timestamp = datetime.fromisoformat(created_at) if created_at else datetime.now(UTC)
            except (TypeError, ValueError):
                timestamp = datetime.now(UTC)
            items.append(
                MemoryItem(
                    text=str(payload.get("text", "")),
                    memory_type=normalize_memory_type(
                        payload.get("memory_type"), payload.get("kind")
                    ),
                    importance=float(payload.get("importance", 0.5)),
                    id=str(payload["id"]) if payload.get("id") else None,
                    session_id=payload.get("session_id"),
                    request_id=payload.get("request_id"),
                    user_id=payload.get("user_id"),
                    enabled=bool(payload.get("enabled", True)),
                    kind=str(payload["kind"]) if payload.get("kind") else None,
                    metadata=payload.get("metadata", {}),
                    created_at=timestamp,
                    relevance_score=getattr(point, "score", None),
                )
            )
        return items

    async def delete(
        self,
        *,
        memory_id: str | None = None,
        session_id: str | None = None,
        memory_type: MemoryType | None = None,
        kind: str | None = None,
        user_id: str,
    ) -> int:
        from qdrant_client.http import models

        user_id = _require_user_id(user_id)
        if all(value is None for value in (memory_id, session_id, memory_type, kind)):
            raise ValueError("At least one memory deletion filter is required")
        await self._ensure_collection()
        must_filters = [
            models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))
        ]
        if session_id is not None:
            must_filters.append(
                models.FieldCondition(key="session_id", match=models.MatchValue(value=session_id))
            )
        if kind is not None:
            must_filters.append(
                models.FieldCondition(key="kind", match=models.MatchValue(value=kind))
            )
        if memory_id is not None:
            must_filters.append(
                models.FieldCondition(key="id", match=models.MatchValue(value=memory_id))
            )
        if memory_type is not None:
            legacy_kinds = {
                "working": ["conversation"],
                "episodic": ["image_task"],
                "semantic": ["preference"],
                "perceptual": ["visual", "visual_observation"],
            }
            query_filter = models.Filter(
                must=must_filters,
                should=[
                    models.FieldCondition(
                        key="memory_type", match=models.MatchValue(value=memory_type)
                    ),
                    models.FieldCondition(
                        key="kind", match=models.MatchAny(any=legacy_kinds[memory_type])
                    ),
                ],
            )
        else:
            query_filter = models.Filter(must=must_filters)
        deleted = await self._client.count(
            collection_name=self.collection,
            count_filter=query_filter,
            exact=True,
        )
        await self._client.delete(
            collection_name=self.collection,
            points_selector=models.FilterSelector(filter=query_filter),
            wait=True,
        )
        return int(deleted.count)

    async def close(self) -> None:
        await self._client.close()
