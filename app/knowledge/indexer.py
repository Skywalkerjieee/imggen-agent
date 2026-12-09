from pathlib import Path

from app.knowledge.chunking import read_knowledge_directory
from app.knowledge.models import KnowledgeStore


async def index_knowledge_directory(
    directory: Path,
    store: KnowledgeStore,
    chunk_size: int = 900,
    chunk_overlap: int = 120,
) -> int:
    chunks = read_knowledge_directory(directory, chunk_size, chunk_overlap)
    await store.replace_all(chunks)
    return len(chunks)
