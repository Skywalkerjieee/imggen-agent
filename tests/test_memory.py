import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import ClassVar

import httpx

from app.memory.classifier import classify_memory_type, extract_preference_text
from app.memory.embeddings import OllamaEmbeddingProvider
from app.memory.store import InMemoryMemoryStore, MemoryItem, QdrantMemoryStore


def test_mixed_request_extracts_preference_without_task_clause() -> None:
    message = (
        "\u8bf7\u6309\u7167\u6211\u559c\u6b22\u7684\u84dd\u8c03\u3001"
        "\u4f4e\u9971\u548c\u3001\u7535\u5f71\u611f\u98ce\u683c\uff0c"
        "\u5e76\u751f\u6210\u4e00\u5f20\u9ec4\u660f\u5c71\u666f\u6d77\u62a5\u3002"
    )

    assert extract_preference_text(message) == (
        "\u84dd\u8c03\u3001\u4f4e\u9971\u548c\u3001\u7535\u5f71\u611f\u98ce\u683c"
    )
    assert classify_memory_type(message) == "episodic"


def test_ollama_embedding_provider_supports_current_api() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    async def run() -> list[list[float]]:
        provider = OllamaEmbeddingProvider("http://ollama.test", "nomic-embed-text")
        original = httpx.AsyncClient
        httpx.AsyncClient = lambda **kwargs: original(  # type: ignore[assignment]
            transport=httpx.MockTransport(handler), **kwargs
        )
        try:
            return await provider.embed(["one", "two"])
        finally:
            httpx.AsyncClient = original  # type: ignore[assignment]

    assert asyncio.run(run()) == [[0.1, 0.2], [0.3, 0.4]]
    assert requests[0].url.path == "/api/embed"


def test_ollama_embedding_provider_falls_back_to_legacy_api() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/embed":
            return httpx.Response(404)
        return httpx.Response(200, json={"embedding": [0.1, 0.2]})

    async def run() -> list[list[float]]:
        provider = OllamaEmbeddingProvider("http://ollama.test", "nomic-embed-text")
        original = httpx.AsyncClient
        httpx.AsyncClient = lambda **kwargs: original(  # type: ignore[assignment]
            transport=httpx.MockTransport(handler), **kwargs
        )
        try:
            return await provider.embed(["one"])
        finally:
            httpx.AsyncClient = original  # type: ignore[assignment]

    assert asyncio.run(run()) == [[0.1, 0.2]]
    assert [request.url.path for request in requests] == ["/api/embed", "/api/embeddings"]


class FakeEmbeddingProvider:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text)), 1.0] for text in texts]


class FakeQdrantClient:
    collections: ClassVar[set[str]] = set()
    points: ClassVar[list[object]] = []
    query_filters: ClassVar[list[object]] = []

    @staticmethod
    def _matches(point, query_filter) -> bool:
        if query_filter is None:
            return True
        payload = getattr(point, "payload", None) or {}

        def matches(condition) -> bool:
            value = payload.get(condition.key)
            matcher = condition.match
            if hasattr(matcher, "value"):
                return value == matcher.value
            if hasattr(matcher, "any"):
                return value in matcher.any
            return False

        must = getattr(query_filter, "must", None) or []
        should = getattr(query_filter, "should", None) or []
        return all(matches(condition) for condition in must) and (
            not should or any(matches(condition) for condition in should)
        )

    def __init__(self, **kwargs):
        self.url = kwargs["url"]

    async def collection_exists(self, collection: str) -> bool:
        return collection in self.collections

    async def create_collection(self, collection_name: str, vectors_config) -> bool:
        self.collections.add(collection_name)
        return True

    async def upsert(self, collection_name: str, points: list[object], **kwargs):
        for point in points:
            self.points[:] = [
                existing
                for existing in self.points
                if getattr(existing, "id", None) != point.id
            ]
            self.points.append(point)
        return SimpleNamespace()

    async def query_points(
        self,
        collection_name: str,
        query,
        limit: int,
        with_payload: bool,
        query_filter=None,
    ):
        self.query_filters.append(query_filter)
        results = []
        for point in self.points:
            if not self._matches(point, query_filter):
                continue
            point_vector = getattr(point, "vector", None)
            score = 0.83
            if point_vector and len(point_vector) == len(query):
                dot = sum(left * right for left, right in zip(query, point_vector, strict=True))
                left_norm = sum(value * value for value in query) ** 0.5
                right_norm = sum(value * value for value in point_vector) ** 0.5
                if left_norm and right_norm:
                    score = dot / (left_norm * right_norm)
            results.append(
                SimpleNamespace(
                    id=getattr(point, "id", None), payload=point.payload, score=score
                )
            )
        results.sort(key=lambda point: point.score, reverse=True)
        return SimpleNamespace(points=results[:limit])

    async def scroll(
        self,
        collection_name: str,
        limit: int,
        offset=None,
        with_payload: bool = True,
        with_vectors: bool = False,
        **kwargs,
    ):
        query_filter = kwargs.get("scroll_filter")
        matching = [point for point in self.points if self._matches(point, query_filter)]
        return matching[:limit], None

    async def retrieve(self, collection_name: str, ids: list[str], with_payload: bool):
        return [point for point in self.points if point.id in ids]

    async def count(self, collection_name: str, count_filter=None, exact: bool = False):
        return SimpleNamespace(
            count=sum(self._matches(point, count_filter) for point in self.points)
        )

    async def delete(self, collection_name: str, points_selector, wait: bool = True):
        self.deleted_selector = points_selector
        ids = getattr(points_selector, "points", None)
        if ids is not None:
            self.points[:] = [
                point for point in self.points if getattr(point, "id", None) not in ids
            ]
        else:
            query_filter = getattr(points_selector, "filter", None)
            self.points[:] = [
                point for point in self.points if not self._matches(point, query_filter)
            ]
        return SimpleNamespace()

    async def close(self):
        return None


def test_qdrant_memory_store_writes_and_reads_payload(monkeypatch) -> None:
    import qdrant_client

    FakeQdrantClient.collections = set()
    FakeQdrantClient.points = []
    FakeQdrantClient.query_filters = []
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=FakeEmbeddingProvider(),
        )
        await store.add(
            MemoryItem(
                text="mountain poster",
                kind="image_task",
                importance=0.7,
                id="memory-1",
                session_id="session-1",
                request_id="request-1",
                user_id="local-user",
                metadata={"workflow": "image_edit_qwen_2511"},
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        results = await store.search(
            "mountain",
            limit=1,
            memory_types=["episodic"],
            session_id="session-1",
            user_id="local-user",
        )
        deleted = await store.delete(memory_id="memory-1", user_id="local-user")
        return results, deleted

    results, deleted = asyncio.run(run())
    assert len(results) == 1
    assert results[0].text == "mountain poster"
    assert results[0].kind == "image_task"
    assert results[0].memory_type == "episodic"
    assert results[0].importance == 0.7
    assert results[0].id == "memory-1"
    assert results[0].session_id == "session-1"
    assert results[0].request_id == "request-1"
    assert results[0].metadata["workflow"] == "image_edit_qwen_2511"
    assert results[0].relevance_score > 0.99
    query_filter = FakeQdrantClient.query_filters[-1]
    assert query_filter is not None
    assert len(query_filter.should) == 2
    assert query_filter.must[0].key == "session_id"
    assert query_filter.must[1].key == "user_id"
    assert deleted == 1


def test_qdrant_memory_store_namespaces_duplicate_logical_ids_by_user(monkeypatch) -> None:
    import qdrant_client

    FakeQdrantClient.collections = set()
    FakeQdrantClient.points = [
        SimpleNamespace(
            id="legacy-alice-task-point",
            vector=[17.0, 1.0],
            payload={
                "id": "shared-task-id",
                "text": "alice secret task",
                "memory_type": "episodic",
                "kind": "image_task",
                "user_id": "alice",
            },
        )
    ]
    FakeQdrantClient.query_filters = []
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=FakeEmbeddingProvider(),
        )
        await store.add(
            MemoryItem(
                text="alice secret task",
                memory_type="episodic",
                id="shared-task-id",
                user_id="alice",
            )
        )
        await store.add(
            MemoryItem(
                text="bob private task",
                memory_type="episodic",
                id="shared-task-id",
                user_id="bob",
            )
        )
        alice = await store.search(
            "task", memory_types=["episodic"], user_id="alice"
        )
        bob = await store.search("task", memory_types=["episodic"], user_id="bob")
        deleted = await store.delete(memory_id="shared-task-id", user_id="alice")
        bob_after_delete = await store.search(
            "task", memory_types=["episodic"], user_id="bob"
        )
        return alice, bob, deleted, bob_after_delete

    alice, bob, deleted, bob_after_delete = asyncio.run(run())
    assert len(FakeQdrantClient.points) == 1
    assert alice[0].text == "alice secret task"
    assert bob[0].text == "bob private task"
    assert alice[0].id == bob[0].id == "shared-task-id"
    assert deleted == 1
    assert [item.text for item in bob_after_delete] == ["bob private task"]
    bob_point = FakeQdrantClient.points[0]
    assert bob_point.id != "legacy-alice-task-point"
    assert bob_point.payload["user_id"] == "bob"


def test_qdrant_memory_store_reads_legacy_preference_payload(monkeypatch) -> None:
    import qdrant_client

    FakeQdrantClient.collections = set()
    FakeQdrantClient.points = [
        SimpleNamespace(
            id="legacy-local-preference",
            payload={
                "text": "preferred blue hour style",
                "kind": "preference",
                "created_at": "2026-01-01T00:00:00+00:00",
                "user_id": "local-user",
            }
        ),
        SimpleNamespace(
            id="legacy-alice-preference",
            payload={
                "text": "another user's blue-hour style",
                "kind": "preference",
                "created_at": "2026-01-01T00:00:00+00:00",
                "user_id": "alice",
            },
        ),
        SimpleNamespace(
            id="ownerless-preference",
            payload={
                "text": "legacy ownerless blue-hour style",
                "kind": "preference",
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )
    ]
    FakeQdrantClient.query_filters = []
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=FakeEmbeddingProvider(),
        )
        return await store.search("blue hour", memory_types=["semantic"], user_id="local-user")

    results = asyncio.run(run())
    assert len(results) == 1
    assert results[0].memory_type == "semantic"
    assert results[0].kind == "preference"
    assert results[0].importance == 0.5
    assert results[0].user_id == "local-user"
    assert FakeQdrantClient.query_filters[-1].should[1].key == "kind"


def test_qdrant_memory_store_merges_high_similarity_semantic_writes(monkeypatch) -> None:
    import qdrant_client

    class SimilarityEmbeddingProvider:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            vectors = {
                "blue anime style": [1.0, 0.0],
                "cinematic blue anime style": [0.999, 0.02],
                "blue anime style; cinematic blue anime style": [1.0, 0.0],
            }
            return [vectors.get(text, [0.0, 1.0]) for text in texts]

    FakeQdrantClient.collections = set()
    FakeQdrantClient.points = []
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=SimilarityEmbeddingProvider(),
        )
        await store.add(MemoryItem(text="blue anime style", memory_type="semantic", user_id="local-user"))
        await store.add(
            MemoryItem(text="cinematic blue anime style", memory_type="semantic", id="pref-new", user_id="local-user")
        )

    asyncio.run(run())
    assert len(FakeQdrantClient.points) == 1
    payload = FakeQdrantClient.points[0].payload
    assert payload["text"] in {"blue anime style", "cinematic blue anime style"}
    source_texts = payload["metadata"]["memory_organization"]["source_texts"]
    assert "blue anime style" in source_texts
    assert "cinematic blue anime style" in source_texts
    assert payload["metadata"]["memory_organization"]["method"] == "write_similarity"


def test_qdrant_memory_store_previews_then_merges_semantic_duplicates(monkeypatch) -> None:
    import qdrant_client

    FakeQdrantClient.collections = {"memories"}
    FakeQdrantClient.points = [
        SimpleNamespace(
            id="pref-keep",
            vector=[1.0, 0.0],
            payload={
                "id": "pref-keep",
                "text": "blue cinematic anime style",
                "memory_type": "semantic",
                "importance": 0.9,
                "kind": "preference",
                "metadata": {},
                "created_at": "2026-01-01T00:00:00+00:00",
                "user_id": "local-user",
            },
        ),
        SimpleNamespace(
            id="alice-pref-keep",
            vector=[1.0, 0.0],
            payload={
                "id": "alice-pref-keep",
                "text": "blue cinematic anime style",
                "memory_type": "semantic",
                "importance": 0.9,
                "kind": "preference",
                "metadata": {},
                "created_at": "2026-01-01T00:00:00+00:00",
                "user_id": "alice",
            },
        ),
        SimpleNamespace(
            id="alice-pref-remove",
            vector=[1.0, 0.0],
            payload={
                "id": "alice-pref-remove",
                "text": "blue film-like anime style",
                "memory_type": "semantic",
                "importance": 0.8,
                "kind": "preference",
                "metadata": {},
                "created_at": "2026-02-01T00:00:00+00:00",
                "user_id": "alice",
            },
        ),
        SimpleNamespace(
            id="pref-remove",
            vector=[0.999, 0.02],
            payload={
                "id": "pref-remove",
                "text": "blue film-like anime style",
                "memory_type": "semantic",
                "importance": 0.8,
                "kind": "preference",
                "metadata": {},
                "created_at": "2026-02-01T00:00:00+00:00",
                "user_id": "local-user",
            },
        ),
        SimpleNamespace(
            id="task-keep",
            vector=[1.0, 0.0],
            payload={
                "id": "task-keep",
                "text": "blue cinematic anime style",
                "memory_type": "episodic",
                "importance": 0.5,
                "kind": "image_task",
                "metadata": {},
                "created_at": "2026-02-01T00:00:00+00:00",
                "user_id": "local-user",
            },
        ),
    ]
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=FakeEmbeddingProvider(),
        )
        preview = await store.organize_semantic_memories(user_id="local-user")
        preview_point_count = len(FakeQdrantClient.points)
        applied = await store.organize_semantic_memories(
            confirmed=True, user_id="local-user"
        )
        return preview, preview_point_count, applied

    preview, preview_point_count, applied = asyncio.run(run())
    assert preview["mode"] == "preview"
    assert len(preview["groups"]) == 1
    assert preview_point_count == 5
    assert applied["removed_records"] == 1
    assert len(FakeQdrantClient.points) == 4
    assert {point.id for point in FakeQdrantClient.points} == {
        "pref-keep",
        "task-keep",
        "alice-pref-keep",
        "alice-pref-remove",
    }
    keeper = next(point for point in FakeQdrantClient.points if point.id == "pref-keep")
    assert keeper.payload["text"] == "blue cinematic anime style"
    assert "blue film-like anime style" in keeper.payload["metadata"]["memory_organization"]["source_texts"]


def test_memory_item_keeps_legacy_positional_arguments() -> None:
    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    item = MemoryItem("preferred blue hour", "preference", {"source": "test"}, created_at)

    assert item.memory_type == "semantic"
    assert item.metadata == {"source": "test"}
    assert item.created_at == created_at


def test_memory_store_requires_owner_for_reads_writes_deletes_and_organizing(monkeypatch) -> None:
    import pytest
    import qdrant_client

    FakeQdrantClient.collections = set()
    FakeQdrantClient.points = []
    monkeypatch.setattr(qdrant_client, "AsyncQdrantClient", FakeQdrantClient)

    async def run():
        store = InMemoryMemoryStore()
        with pytest.raises(ValueError, match="user_id is required"):
            await store.add(MemoryItem(text="unowned preference", memory_type="semantic"))
        with pytest.raises(TypeError, match="user_id"):
            await store.search("preference")
        with pytest.raises(TypeError, match="user_id"):
            await store.delete(memory_id="any-id")
        with pytest.raises(TypeError, match="user_id"):
            await store.organize_semantic_memories()
        qdrant_store = QdrantMemoryStore(
            url="http://qdrant.test",
            collection="memories",
            dimension=2,
            embeddings=FakeEmbeddingProvider(),
        )
        with pytest.raises(ValueError, match="user_id is required"):
            await qdrant_store.add(
                MemoryItem(text="unowned task", memory_type="episodic")
            )

    asyncio.run(run())
    assert FakeQdrantClient.points == []


def test_in_memory_same_id_and_preference_deduplication_are_user_scoped() -> None:
    async def run():
        store = InMemoryMemoryStore()
        await store.add(
            MemoryItem(
                text="Alice teal style",
                memory_type="semantic",
                id="shared-id",
                user_id="alice",
            )
        )
        await store.add(
            MemoryItem(
                text="Bob copper style",
                memory_type="semantic",
                id="shared-id",
                user_id="bob",
            )
        )
        alice = await store.search("style", memory_types=["semantic"], user_id="alice")
        bob = await store.search("style", memory_types=["semantic"], user_id="bob")
        deleted = await store.delete(memory_id="shared-id", user_id="alice")
        bob_after_delete = await store.search(
            "style", memory_types=["semantic"], user_id="bob"
        )
        return alice, bob, deleted, bob_after_delete

    alice, bob, deleted, bob_after_delete = asyncio.run(run())
    assert alice[0].text == "Alice teal style"
    assert bob[0].text == "Bob copper style"
    assert deleted == 1
    assert [item.text for item in bob_after_delete] == ["Bob copper style"]


def test_in_memory_search_filters_by_memory_type() -> None:
    async def run():
        store = InMemoryMemoryStore()
        await store.add(MemoryItem(text="mountain poster", memory_type="episodic", user_id="local-user"))
        await store.add(MemoryItem(text="preferred blue hour", memory_type="semantic", user_id="local-user"))
        await store.add(MemoryItem(text="current conversation", memory_type="working", user_id="local-user"))
        return await store.search("", memory_types=["semantic", "episodic"], user_id="local-user")

    results = asyncio.run(run())
    assert {item.memory_type for item in results} == {"semantic", "episodic"}


def test_memory_importance_must_be_normalized() -> None:
    import pytest

    with pytest.raises(ValueError, match="between 0.0 and 1.0"):
        MemoryItem(text="invalid", importance=1.1)


def test_in_memory_search_filters_and_ranks_chinese_memories() -> None:
    async def run():
        store = InMemoryMemoryStore()
        await store.add(
            MemoryItem(
                text="偏好：蓝调电影感光照",
                memory_type="semantic",
                importance=0.9,
                id="preference-1",
                session_id="session-1",
                kind="preference",
                user_id="local-user",
            )
        )
        await store.add(
            MemoryItem(
                text="蓝调电影感山景任务",
                memory_type="episodic",
                importance=0.5,
                id="task-1",
                session_id="session-2",
                kind="image_task",
                user_id="local-user",
            )
        )
        return await store.search(
            "蓝调电影感",
            memory_types=["semantic"],
            session_id="session-1",
            kind="preference",
            user_id="local-user",
        )

    results = asyncio.run(run())
    assert len(results) == 1
    assert results[0].id == "preference-1"
    assert results[0].relevance_score is not None


def test_in_memory_store_deduplicates_semantic_but_keeps_task_events() -> None:
    async def run():
        store = InMemoryMemoryStore()
        await store.add(MemoryItem(text="blue hour", memory_type="semantic", id="pref-a", user_id="local-user"))
        await store.add(MemoryItem(text="Blue hour", memory_type="semantic", id="pref-b", user_id="local-user"))
        await store.add(MemoryItem(text="same task", memory_type="episodic", id="task-a", user_id="local-user"))
        await store.add(MemoryItem(text="same task", memory_type="episodic", id="task-b", user_id="local-user"))
        semantic = await store.search("blue hour", memory_types=["semantic"], user_id="local-user")
        episodic = await store.search("same task", memory_types=["episodic"], user_id="local-user")
        return semantic, episodic

    semantic, episodic = asyncio.run(run())
    assert len(semantic) == 1
    assert semantic[0].text == "Blue hour"
    assert len(episodic) == 2


def test_in_memory_delete_requires_filter_and_supports_session_scope() -> None:
    import pytest

    async def run():
        store = InMemoryMemoryStore()
        await store.add(MemoryItem(text="task 1", memory_type="episodic", session_id="one", user_id="local-user"))
        await store.add(MemoryItem(text="task 2", memory_type="episodic", session_id="two", user_id="local-user"))
        with pytest.raises(ValueError, match="filter is required"):
            await store.delete(user_id="local-user")
        deleted = await store.delete(session_id="one", memory_type="episodic", user_id="local-user")
        remaining = await store.search("task", memory_types=["episodic"], user_id="local-user")
        return deleted, remaining

    deleted, remaining = asyncio.run(run())
    assert deleted == 1
    assert [item.text for item in remaining] == ["task 2"]
