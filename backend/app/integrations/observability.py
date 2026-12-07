"""Langfuse-compatible tracing with telemetry failure isolation."""
from base64 import b64encode
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from os import getenv
from typing import AsyncIterator
from uuid import uuid4
import httpx

class Trace:
    def __init__(self, name: str, metadata: dict | None = None):
        self.id, self.name, self.metadata = str(uuid4()), name, metadata or {}
        self.input = None
        self.output = None
    def update(self, **values): self.metadata.update(values)

class NoopTracer:
    @asynccontextmanager
    async def span(self, name: str, metadata: dict | None = None) -> AsyncIterator[Trace]:
        yield Trace(name, metadata)

class LangfuseTracer:
    def __init__(self, host: str, public_key: str, secret_key: str):
        self.host, self.auth = host.rstrip("/"), b64encode(f"{public_key}:{secret_key}".encode()).decode()

    @asynccontextmanager
    async def span(self, name: str, metadata: dict | None = None) -> AsyncIterator[Trace]:
        trace = Trace(name, metadata)
        started = datetime.now(timezone.utc)
        try:
            yield trace
        finally:
            payload = {"batch":[{"id":trace.id,"type":"generation-create","timestamp":started.isoformat(),"body":{"id":trace.id,"name":name,"startTime":started.isoformat(),"endTime":datetime.now(timezone.utc).isoformat(),"input":trace.input,"output":trace.output,"metadata":trace.metadata}}]}
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    await client.post(f"{self.host}/api/public/ingestion", headers={"Authorization":f"Basic {self.auth}"}, json=payload)
            except httpx.HTTPError:
                pass

def get_tracer():
    public, secret = getenv("LANGFUSE_PUBLIC_KEY"), getenv("LANGFUSE_SECRET_KEY")
    if public and secret:
        return LangfuseTracer(getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"), public, secret)
    return NoopTracer()
