import math
import re
from uuid import NAMESPACE_URL, uuid5

from app.knowledge.models import KnowledgeChunk, KnowledgeSearchResult
from app.memory.embeddings import EmbeddingProvider


def _terms(text: str) -> set[str]:
    terms: set[str] = set()
    for match in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text.lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match):
            terms.update(match[index : index + 2] for index in range(len(match) - 1))
            if len(match) == 1:
                terms.add(match)
        else:
            terms.add(match)
    return terms


class InMemoryKnowledgeStore:
    """Small lexical backend for local development and deterministic tests."""

    def __init__(self, score_threshold: float = 0.2) -> None:
        if not 0 <= score_threshold <= 1:
            raise ValueError("Lexical score threshold must be between 0 and 1")
        self.score_threshold = score_threshold
        self._chunks: dict[str, KnowledgeChunk] = {}

    async def upsert(self, chunks: list[KnowledgeChunk]) -> None:
        for chunk in chunks:
            self._chunks[chunk.id] = chunk

    async def replace_all(self, chunks: list[KnowledgeChunk]) -> None:
        self._chunks = {chunk.id: chunk for chunk in chunks}

    async def search(self, query: str, limit: int = 4) -> list[KnowledgeSearchResult]:
        if limit <= 0:
            return []
        query_terms = _terms(query)
        if not query_terms:
            return []
        chunks = list(self._chunks.values())
        chunk_terms = {chunk.id: _terms(chunk.text) for chunk in chunks}
        document_frequency = {
            term: sum(1 for terms in chunk_terms.values() if term in terms) for term in query_terms
        }
        weights = {
            term: math.log((len(chunks) + 1) / (document_frequency[term] + 1)) + 1
            for term in query_terms
        }
        total_weight = sum(weights.values()) or 1.0
        ranked: list[KnowledgeSearchResult] = []
        for chunk in chunks:
            terms = chunk_terms[chunk.id]
            matched = query_terms & terms
            coverage = len(matched) / len(query_terms)
            weighted_coverage = sum(weights[term] for term in matched) / total_weight
            title_terms = _terms(str((chunk.metadata or {}).get("section_title", "")))
            title_coverage = len(query_terms & title_terms) / len(query_terms)
            score = (
                1.0
                if coverage == 1.0
                else min(0.99, 0.8 * weighted_coverage + 0.15 * coverage + 0.05 * title_coverage)
            )
            if score >= self.score_threshold and score > 0:
                ranked.append(
                    KnowledgeSearchResult(
                        chunk=chunk,
                        score=score,
                        score_type="query_term_coverage",
                    )
                )
        ranked.sort(key=lambda item: (-item.score, item.chunk.source, item.chunk.chunk_index))
        return ranked[:limit]

    async def close(self) -> None:
        return None


class QdrantKnowledgeStore:
    """Vector search in a collection kept separate from user long-term memory."""

    def __init__(
        self,
        url: str,
        collection: str,
        dimension: int,
        embeddings: EmbeddingProvider,
        score_threshold: float = 0.35,
    ) -> None:
        if not -1 <= score_threshold <= 1:
            raise ValueError("Cosine score threshold must be between -1 and 1")
        from qdrant_client import AsyncQdrantClient

        self._client = AsyncQdrantClient(url=url)
        self.collection = collection
        self.dimension = dimension
        self.embeddings = embeddings
        self.score_threshold = score_threshold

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

    def _validate_vectors(self, vectors: list[list[float]], expected: int) -> None:
        if len(vectors) != expected or any(len(vector) != self.dimension for vector in vectors):
            actual = len(vectors[0]) if vectors else 0
            raise ValueError(
                f"Embedding dimension mismatch: expected {self.dimension}, got {actual}"
            )

    @staticmethod
    def _point_id(chunk: KnowledgeChunk) -> str:
        return str(uuid5(NAMESPACE_URL, chunk.id))

    async def upsert(self, chunks: list[KnowledgeChunk]) -> None:
        if not chunks:
            return
        from qdrant_client.http import models

        vectors = await self.embeddings.embed([chunk.text for chunk in chunks])
        self._validate_vectors(vectors, len(chunks))
        await self._ensure_collection()
        await self._client.upsert(
            collection_name=self.collection,
            points=[
                models.PointStruct(
                    id=self._point_id(chunk),
                    vector=vector,
                    payload={
                        "text": chunk.text,
                        "source": chunk.source,
                        "chunk_index": chunk.chunk_index,
                        "metadata": chunk.metadata,
                    },
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ],
        )

    async def replace_all(self, chunks: list[KnowledgeChunk]) -> None:
        if chunks:
            await self.upsert(chunks)
        elif not await self._client.collection_exists(self.collection):
            return

        desired_ids = {self._point_id(chunk) for chunk in chunks}
        stale_ids = []
        offset = None
        while True:
            points, offset = await self._client.scroll(
                collection_name=self.collection,
                limit=256,
                offset=offset,
                with_payload=False,
                with_vectors=False,
            )
            stale_ids.extend(point.id for point in points if str(point.id) not in desired_ids)
            if offset is None:
                break

        if stale_ids:
            await self._client.delete(
                collection_name=self.collection,
                points_selector=stale_ids,
                wait=True,
            )

    async def search(self, query: str, limit: int = 4) -> list[KnowledgeSearchResult]:
        if limit <= 0:
            return []

        vectors = await self.embeddings.embed([query])
        self._validate_vectors(vectors, 1)
        await self._ensure_collection()
        response = await self._client.query_points(
            collection_name=self.collection,
            query=vectors[0],
            limit=limit,
            with_payload=True,
            score_threshold=self.score_threshold,
        )
        results = []
        for point in response.points:
            score = float(point.score)
            if score < self.score_threshold:
                continue
            payload = point.payload or {}
            results.append(
                KnowledgeSearchResult(
                    chunk=KnowledgeChunk(
                        id=str(point.id),
                        text=str(payload.get("text", "")),
                        source=str(payload.get("source", "")),
                        chunk_index=int(payload.get("chunk_index", 0)),
                        metadata=payload.get("metadata") or {},
                    ),
                    score=score,
                    score_type="cosine_similarity",
                )
            )
        return results

    async def close(self) -> None:
        await self._client.close()
