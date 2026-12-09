from typing import Protocol

import httpx


class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbeddingProvider:
    """Generate embeddings through Ollama's local /api/embed endpoint."""

    def __init__(self, base_url: str, model: str, timeout: float = 120) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": texts},
            )
            if response.status_code == 404:
                # Ollama versions before /api/embed used one prompt per request.
                embeddings = []
                for text in texts:
                    legacy = await client.post(
                        f"{self.base_url}/api/embeddings",
                        json={"model": self.model, "prompt": text},
                    )
                    legacy.raise_for_status()
                    embedding = legacy.json().get("embedding")
                    if not isinstance(embedding, list):
                        raise TypeError("Ollama returned an invalid legacy embedding response")
                    embeddings.append(embedding)
                return embeddings
            response.raise_for_status()
        payload = response.json()
        embeddings = payload.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise ValueError("Ollama returned an invalid embeddings response")
        return embeddings
