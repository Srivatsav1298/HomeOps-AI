import asyncio

import httpx

from app.integrations.observability import LangfuseTracer

def test_langfuse_outage_does_not_fail_business_span(monkeypatch):
    class BrokenClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def post(self, *args, **kwargs): raise httpx.ConnectError("telemetry unavailable")

    monkeypatch.setattr("app.integrations.observability.httpx.AsyncClient", lambda **kwargs: BrokenClient())

    async def exercise():
        tracer = LangfuseTracer("http://langfuse", "public", "secret")
        async with tracer.span("maintenance-triage", {"organization_id":"org-1"}) as trace:
            trace.input = "request"
            trace.output = "decision"
        return trace.name

    assert asyncio.run(exercise()) == "maintenance-triage"
