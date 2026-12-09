from app.config import Settings
from app.memory.embeddings import OllamaEmbeddingProvider
from app.memory.store import InMemoryMemoryStore, MemoryStore, QdrantMemoryStore


def build_memory_store(settings: Settings) -> MemoryStore:
    if settings.memory_backend == "qdrant":
        return QdrantMemoryStore(
            url=settings.qdrant_url,
            collection=settings.qdrant_collection,
            dimension=settings.embedding_dimension,
            embeddings=OllamaEmbeddingProvider(
                base_url=settings.embedding_base_url,
                model=settings.embedding_model,
                timeout=settings.embedding_timeout_seconds,
            ),
        )
    return InMemoryMemoryStore()

