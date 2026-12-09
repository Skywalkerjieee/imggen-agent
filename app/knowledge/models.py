from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(slots=True)
class KnowledgeChunk:
    id: str
    text: str
    source: str
    chunk_index: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class KnowledgeSearchResult:
    chunk: KnowledgeChunk
    score: float
    score_type: Literal["cosine_similarity", "query_term_coverage"]


class KnowledgeStore(Protocol):
    async def upsert(self, chunks: list[KnowledgeChunk]) -> None: ...

    async def replace_all(self, chunks: list[KnowledgeChunk]) -> None: ...

    async def search(self, query: str, limit: int = 4) -> list[KnowledgeSearchResult]: ...

    async def close(self) -> None: ...
