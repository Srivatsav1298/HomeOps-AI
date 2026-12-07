import asyncio
import pytest
from contextlib import asynccontextmanager
from app.agents import AgentPlan, MaintenanceAgent, ToolCall, ToolRegistry, evaluate_plan
from app.domain import Priority, ResidentRequest, User, Role
from app.services import InMemoryRepository, RuleBasedTriage, RequestService
from app.integrations.retrieval import SearchHit
from uuid import UUID

ORG = UUID("00000000-0000-0000-0000-000000000001")
PROPERTY = UUID("00000000-0000-0000-0000-000000000002")

def test_agent_plan_is_safe_and_evaluable():
    repo = InMemoryRepository(); request = ResidentRequest(organization_id=ORG, property_id=PROPERTY, resident_id=UUID(int=3), title="Water leak", description="A pipe is leaking under the sink.")
    plan = asyncio.run(MaintenanceAgent(repo, RuleBasedTriage()).plan(request))
    assert evaluate_plan(plan) == {"requires_approval": True, "has_tool_call": True, "has_request_id": True}

def test_tool_registry_blocks_unapproved_execution():
    registry = ToolRegistry(); registry.register("notify", lambda message: message)
    with pytest.raises(PermissionError): registry.execute(ToolCall(name="notify", arguments={"message":"hello"}))
    assert registry.execute(ToolCall(name="notify", arguments={"message":"hello"}), approved=True) == "hello"

def test_maintenance_agent_executes_registered_tool_only_after_approval():
    repo = InMemoryRepository()
    request = ResidentRequest(organization_id=ORG, property_id=PROPERTY, resident_id=UUID(int=3), title="Broken lock", description="The entry lock is broken.")
    repo.requests[request.id] = request
    agent = MaintenanceAgent(repo, RuleBasedTriage())
    plan = AgentPlan(request_id=request.id, summary="Dispatch", priority=Priority.high, tool_calls=[ToolCall(name="create_maintenance_task", arguments={"request_id": str(request.id)})])
    with pytest.raises(PermissionError): agent.execute(plan)
    results = agent.execute(plan, approved=True)
    assert len(results) == 1 and results[0].request_id == request.id

def test_request_service_uses_structured_provider_when_configured(monkeypatch):
    class FakeProvider:
        name = "configured"
        model = "test-model"
        last_usage = {"input_tokens": 100, "output_tokens": 20}
        async def complete(self, messages, *, response_schema=None):
            return '{"category":"plumbing","priority":"high","summary":"AI summary","recommendation":"Dispatch now","requires_approval":true}'
    monkeypatch.setenv("AI_INPUT_COST_PER_MILLION", "2")
    monkeypatch.setenv("AI_OUTPUT_COST_PER_MILLION", "4")
    repo = InMemoryRepository(); request = ResidentRequest(organization_id=ORG, property_id=PROPERTY, resident_id=UUID(int=3), title="Sink leak", description="Water is leaking from the sink cabinet."); repo.requests[request.id] = request
    actor = User(organization_id=ORG, name="manager", email="m@example.test", role=Role.property_manager)
    result = asyncio.run(RequestService(repo, RuleBasedTriage(), FakeProvider()).triage_request(ORG, actor, request.id))
    assert result.priority.value == "high" and result.ai_summary == "AI summary"
    assert repo.ai_usage[0].provider == "configured" and repo.ai_usage[0].model == "test-model"
    assert repo.ai_usage[0].input_tokens == 100 and repo.ai_usage[0].output_tokens == 20
    assert repo.ai_usage[0].estimated_cost_usd == 0.00028

def test_triage_can_add_semantic_qdrant_evidence():
    class FakeEmbedder:
        async def embed(self, texts): return [[0.1, 0.2]]
    class FakeRetrieval:
        async def search_vector(self, vector, *, organization_id, limit=5):
            return [SearchHit(document_id="00000000-0000-0000-0000-000000000099", text="Emergency leaks require dispatch within two hours.", score=0.9, metadata={"title":"Emergency policy","document_type":"policy"})]
    class RecordingTracer:
        def __init__(self): self.spans = []
        @asynccontextmanager
        async def span(self, name, metadata=None):
            trace = type("Trace", (), {"input": None, "output": None})()
            self.spans.append((name, trace))
            yield trace
    tracer = RecordingTracer()
    repo = InMemoryRepository(); request = ResidentRequest(organization_id=ORG, property_id=PROPERTY, resident_id=UUID(int=3), title="Water leak", description="Water is leaking."); repo.requests[request.id] = request
    actor = User(organization_id=ORG, name="manager", email="m@example.test", role=Role.property_manager)
    result = asyncio.run(RequestService(repo, RuleBasedTriage(), tracer=tracer, embedder=FakeEmbedder(), semantic_retrieval=FakeRetrieval()).triage_request(ORG, actor, request.id))
    assert "Emergency policy" in result.ai_recommendation
    assert tracer.spans[0][0] == "maintenance-retrieval"
    assert tracer.spans[0][1].output["fallback"] is False

def test_triage_falls_back_when_semantic_retrieval_is_unavailable():
    class BrokenEmbedder:
        async def embed(self, texts): raise RuntimeError("embedding service unavailable")
    repo = InMemoryRepository(); request = ResidentRequest(organization_id=ORG, property_id=PROPERTY, resident_id=UUID(int=3), title="Water leak", description="Water is leaking."); repo.requests[request.id] = request
    actor = User(organization_id=ORG, name="manager", email="m@example.test", role=Role.property_manager)
    result = asyncio.run(RequestService(repo, RuleBasedTriage(), embedder=BrokenEmbedder(), semantic_retrieval=object()).triage_request(ORG, actor, request.id))
    assert result.status.value == "awaiting_approval"
