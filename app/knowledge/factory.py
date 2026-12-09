from app.config import Settings
from app.knowledge.models import KnowledgeStore
from app.knowledge.store import InMemoryKnowledgeStore, QdrantKnowledgeStore
from app.memory.embeddings import OllamaEmbeddingProvider


def build_knowledge_store(settings: Settings) -> KnowledgeStore:
    if settings.knowledge_chunk_overlap >= settings.knowledge_chunk_size:
        raise ValueError("KNOWLEDGE_CHUNK_OVERLAP must be smaller than KNOWLEDGE_CHUNK_SIZE")
    if settings.knowledge_backend == "qdrant":
        return QdrantKnowledgeStore(
            url=settings.qdrant_url,
            collection=settings.knowledge_qdrant_collection,
            dimension=settings.embedding_dimension,
            score_threshold=settings.knowledge_qdrant_score_threshold,
            embeddings=OllamaEmbeddingProvider(
                base_url=settings.embedding_base_url,
                model=settings.embedding_model,
                timeout=settings.embedding_timeout_seconds,
            ),
        )
    return InMemoryKnowledgeStore(
        score_threshold=settings.knowledge_lexical_score_threshold
    )
