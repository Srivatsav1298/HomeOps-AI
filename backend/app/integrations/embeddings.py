"""Embedding providers and Qdrant indexing boundary."""
from hashlib import sha256
from os import getenv
from typing import Protocol
import httpx
from pydantic import BaseModel

class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...

class HashEmbedding:
    """Deterministic offline embedding for demos/tests; not a semantic model."""
    dimensions = 64
    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in text.lower().split():
                digest = sha256(token.encode()).digest()
                vector[int.from_bytes(digest[:2], "big") % self.dimensions] += 1.0
            norm = sum(value * value for value in vector) ** 0.5 or 1.0
            vectors.append([value / norm for value in vector])
        return vectors

class OpenAIEmbedding:
    model = "text-embedding-3-small"
    def __init__(self, api_key: str | None = None): self.api_key = api_key or getenv("OPENAI_API_KEY")
    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.api_key: raise RuntimeError("OPENAI_API_KEY is not configured")
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post("https://api.openai.com/v1/embeddings", headers={"Authorization": f"Bearer {self.api_key}"}, json={"model": self.model, "input": texts})
        response.raise_for_status()
        return [item["embedding"] for item in response.json()["data"]]

class QdrantPoint(BaseModel):
    id: str
    vector: list[float]
    payload: dict

class QdrantIndexer:
    def __init__(self, base_url: str, collection: str): self.base_url, self.collection = base_url.rstrip("/"), collection
    async def ensure_collection(self, vector_size: int) -> None:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.put(f"{self.base_url}/collections/{self.collection}", json={"vectors":{"size":vector_size,"distance":"Cosine"}})
        if response.status_code not in (200, 201, 409): response.raise_for_status()
    async def upsert(self, points: list[QdrantPoint]) -> None:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.put(f"{self.base_url}/collections/{self.collection}/points", json={"points": [point.model_dump() for point in points]})
        response.raise_for_status()

def get_embedder() -> EmbeddingProvider:
    return OpenAIEmbedding() if getenv("OPENAI_API_KEY") else HashEmbedding()
