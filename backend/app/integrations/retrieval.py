"""Retrieval contract for policy, lease, and property knowledge."""
from typing import Protocol
import httpx
from .embeddings import HashEmbedding, EmbeddingProvider
from pydantic import BaseModel

class SearchHit(BaseModel):
    document_id: str
    text: str
    score: float
    metadata: dict = {}

class RetrievalProvider(Protocol):
    async def search(self, query: str, *, organization_id: str, limit: int = 5) -> list[SearchHit]: ...

class EmptyRetrieval:
    async def search(self, query: str, *, organization_id: str, limit: int = 5) -> list[SearchHit]:
        return []

class QdrantRetrieval:
    """Small HTTP adapter using Qdrant's documented REST API and tenant payload filters."""
    def __init__(self, base_url: str, collection: str, embedder: EmbeddingProvider | None = None):
        self.base_url, self.collection, self.embedder = base_url.rstrip("/"), collection, embedder or HashEmbedding()

    async def search(self, query: str, *, organization_id: str, limit: int = 5) -> list[SearchHit]:
        vector = (await self.embedder.embed([query]))[0]
        return await self.search_vector(vector, organization_id=organization_id, limit=limit)

    async def search_vector(self, vector: list[float], *, organization_id: str, limit: int = 5) -> list[SearchHit]:
        payload = {"vector": vector, "limit": limit, "with_payload": True, "filter": {"must": [{"key": "organization_id", "match": {"value": organization_id}}]}}
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(f"{self.base_url}/collections/{self.collection}/points/search", json=payload)
            response.raise_for_status()
        return [SearchHit(document_id=str(hit["id"]), text=hit.get("payload", {}).get("text", ""), score=hit.get("score", 0), metadata=hit.get("payload", {})) for hit in response.json().get("result", [])]
