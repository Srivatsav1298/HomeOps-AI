import asyncio
from app.integrations.embeddings import HashEmbedding
from app.integrations.retrieval import QdrantRetrieval

def test_hash_embedding_is_deterministic_and_normalized():
    vectors = asyncio.run(HashEmbedding().embed(["water leak", "water leak"]))
    assert vectors[0] == vectors[1]
    assert len(vectors[0]) == 64
    assert round(sum(value * value for value in vectors[0]), 6) == 1.0

def test_qdrant_retrieval_sends_organization_filter(monkeypatch):
    class Response:
        def raise_for_status(self): return None
        def json(self): return {"result":[{"id":"doc-1","score":0.9,"payload":{"text":"policy","organization_id":"org-1"}}]}
    class Client:
        payload = None
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def post(self, url, **kwargs): self.payload = kwargs["json"]; return Response()
    client = Client()
    monkeypatch.setattr("app.integrations.retrieval.httpx.AsyncClient", lambda **kwargs: client)
    results = asyncio.run(QdrantRetrieval("http://qdrant", "documents").search_vector([0.1, 0.2], organization_id="org-1"))
    assert results[0].document_id == "doc-1"
    assert client.payload["filter"]["must"][0]["key"] == "organization_id"
    assert client.payload["filter"]["must"][0]["match"]["value"] == "org-1"
