from uuid import UUID, uuid4
from os import getenv
import logging
from collections.abc import Callable
from .domain import *
from .integrations.ai import AIMessage, AIProvider, ProviderError, parse_structured
from .integrations.observability import get_tracer
from .integrations.embeddings import EmbeddingProvider
from .integrations.retrieval import QdrantRetrieval, SearchHit

logger = logging.getLogger(__name__)

class InMemoryRepository:
    def __init__(self):
        self.requests: dict[UUID, ResidentRequest] = {}
        self.tasks: dict[UUID, MaintenanceTask] = {}
        self.events: list[AuditEvent] = []
        self.documents: dict[UUID, Document] = {}
        self.properties: dict[UUID, Property] = {UUID("00000000-0000-0000-0000-000000000002"): Property(id=UUID("00000000-0000-0000-0000-000000000002"), organization_id=UUID("00000000-0000-0000-0000-000000000001"), name="Demo Residence", address="1 HomeOps Way")}
        self.users: dict[UUID, User] = {}
        self.organizations: dict[UUID, Organization] = {UUID("00000000-0000-0000-0000-000000000001"): Organization(id=UUID("00000000-0000-0000-0000-000000000001"), name="Demo organization")}
        self.ai_usage: list[AIUsage] = []
        self.messages: dict[UUID, Message] = {}

    def flush(self) -> None:
        """Persistence adapters override this; the in-memory adapter is already current."""
        return None

    def list_requests(self, org: UUID) -> list[ResidentRequest]:
        return sorted((r for r in self.requests.values() if r.organization_id == org), key=lambda x: x.created_at, reverse=True)

    def get_request(self, org: UUID, request_id: UUID) -> ResidentRequest:
        item = self.requests.get(request_id)
        if not item or item.organization_id != org:
            raise KeyError("request not found")
        return item

    def get_property(self, org: UUID, property_id: UUID) -> Property:
        item = self.properties.get(property_id)
        if not item or item.organization_id != org: raise KeyError("property not found")
        return item

    def can_access_property(self, org: UUID, property_id: UUID, resident_id: UUID) -> bool:
        item = self.get_property(org, property_id)
        return not item.resident_ids or resident_id in item.resident_ids

    def get_organization(self, organization_id: UUID) -> Organization:
        item = self.organizations.get(organization_id)
        if not item: raise KeyError("organization not found")
        return item

    def search_documents(self, org: UUID, query: str, property_id: UUID | None = None, limit: int = 5, allowed_property_ids: set[UUID] | None = None) -> list[Document]:
        terms = {word for word in query.lower().split() if len(word) > 2}
        scored: list[tuple[int, Document]] = []
        for document in self.documents.values():
            if document.organization_id != org or (property_id and document.property_id not in (None, property_id)):
                continue
            if document.property_id and allowed_property_ids is not None and document.property_id not in allowed_property_ids:
                continue
            haystack = f"{document.title} {document.content}".lower()
            score = sum(term in haystack for term in terms)
            if score: scored.append((score, document))
        return [item for _, item in sorted(scored, key=lambda pair: pair[0], reverse=True)[:limit]]

    def list_messages(self, org: UUID, request_id: UUID) -> list[Message]:
        return sorted((message for message in self.messages.values() if message.organization_id == org and message.request_id == request_id), key=lambda item: item.created_at)

class RuleBasedTriage:
    """Safe local fallback; provider adapters can replace this without changing use cases."""
    async def classify(self, title: str, description: str) -> TriageResult:
        text = f"{title} {description}".lower()
        emergency = any(word in text for word in ("fire", "gas leak", "flood", "no heat"))
        category = "plumbing" if any(w in text for w in ("leak", "water", "toilet")) else "hvac" if any(w in text for w in ("heat", "air conditioning", "ac")) else "general maintenance"
        priority = Priority.emergency if emergency else Priority.high if any(w in text for w in ("broken", "urgent", "unsafe")) else Priority.medium
        return TriageResult(category=category, priority=priority, summary=f"{title}: {description[:180]}", recommendation="Dispatch a qualified maintenance vendor and notify the resident." if priority in (Priority.high, Priority.emergency) else "Schedule maintenance within the normal service window.")

class RequestService:
    def __init__(self, repo: InMemoryRepository, triage: RuleBasedTriage, ai_provider: AIProvider | None = None, tracer=None, embedder: EmbeddingProvider | None = None, semantic_retrieval: QdrantRetrieval | None = None, approval_executor: Callable[[ResidentRequest, User], object] | None = None):
        self.repo, self.triage, self.ai_provider, self.tracer, self.embedder, self.semantic_retrieval, self.approval_executor = repo, triage, ai_provider, tracer or get_tracer(), embedder, semantic_retrieval, approval_executor

    def create(self, org: UUID, resident: UUID, payload: RequestCreate) -> ResidentRequest:
        self.repo.get_property(org, payload.property_id)
        item = ResidentRequest(organization_id=org, resident_id=resident, **payload.model_dump())
        self.repo.requests[item.id] = item
        self.repo.flush()
        return item

    async def triage_request(self, org: UUID, actor: User, request_id: UUID) -> ResidentRequest:
        item = self.repo.get_request(org, request_id)
        sources = self.repo.search_documents(org, f"{item.title} {item.description}", item.property_id, limit=2)
        if self.embedder and self.semantic_retrieval:
            async with self.tracer.span("maintenance-retrieval", {"organization_id": str(org), "request_id": str(item.id)}) as retrieval_trace:
                retrieval_trace.input = {"query": f"{item.title} {item.description}", "lexical_source_count": len(sources)}
                try:
                    vector = (await self.embedder.embed([f"{item.title} {item.description}"]))[0]
                    hits = await self.semantic_retrieval.search_vector(vector, organization_id=str(org), limit=2)
                    known = {source.id for source in sources}
                    for hit in hits:
                        if hit.document_id not in known:
                            try: sources.append(Document(id=UUID(hit.document_id), organization_id=org, property_id=UUID(hit.metadata["property_id"]) if hit.metadata.get("property_id") else None, title=hit.metadata.get("title", "Retrieved policy"), content=hit.text, document_type=hit.metadata.get("document_type", "policy")))
                            except (KeyError, ValueError): pass
                    retrieval_trace.output = {"semantic_hit_count": len(hits), "source_count": len(sources), "fallback": False}
                except Exception as exc:
                    retrieval_trace.output = {"fallback": True, "error": type(exc).__name__}
                    logger.warning("semantic retrieval unavailable; continuing with lexical context", extra={"organization_id": str(org), "request_id": str(item.id)}, exc_info=True)
        source_context = " ".join(f"Relevant policy ({source.title}): {source.content[:240]}" for source in sources)
        if self.ai_provider:
            prompt = f"Classify this residential maintenance request. Title: {item.title}\nDescription: {item.description}\n{source_context}"
            async with self.tracer.span("maintenance-triage", {"request_id": str(item.id), "organization_id": str(org)}) as trace:
                trace.input = prompt
                raw = await self.ai_provider.complete([AIMessage(role="system", content="Return a concise maintenance triage decision."), AIMessage(role="user", content=prompt)], response_schema=TriageResult)
                trace.output = raw
            result = parse_structured(raw, TriageResult)
            provider_usage = getattr(self.ai_provider, "last_usage", {})
            input_tokens = provider_usage.get("input_tokens") or max(1, len(prompt) // 4)
            output_tokens = provider_usage.get("output_tokens") or max(1, len(raw) // 4)
            input_rate = float(getenv("AI_INPUT_COST_PER_MILLION", "0"))
            output_rate = float(getenv("AI_OUTPUT_COST_PER_MILLION", "0"))
            estimated_cost = (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
            self.repo.ai_usage.append(AIUsage(organization_id=org, request_id=item.id, provider=getattr(self.ai_provider, "name", "configured"), model=getattr(self.ai_provider, "model", None), input_tokens=input_tokens, output_tokens=output_tokens, estimated_cost_usd=estimated_cost))
        else:
            result = await self.triage.classify(item.title, item.description)
        item.category, item.priority = result.category, result.priority
        item.ai_summary, item.ai_recommendation = result.summary, f"{result.recommendation} {source_context}".strip()
        item.status = RequestStatus.awaiting_approval
        item.updated_at = now()
        self.repo.events.append(AuditEvent(organization_id=org, actor_id=actor.id, action="request.triaged", entity_id=item.id, metadata={**result.model_dump(), "retrieval_sources": [str(source.id) for source in sources]}))
        self.repo.flush()
        return item

    def decide(self, org: UUID, actor: User, request_id: UUID, approved: bool) -> ResidentRequest:
        item = self.repo.get_request(org, request_id)
        if item.status != RequestStatus.awaiting_approval:
            raise ValueError("only requests awaiting approval can be decided")
        if approved and self.approval_executor:
            self.approval_executor(item, actor)
        item.status = RequestStatus.approved if approved else RequestStatus.rejected
        item.updated_at = now()
        self.repo.events.append(AuditEvent(organization_id=org, actor_id=actor.id, action="request.approved" if approved else "request.rejected", entity_id=item.id))
        if approved and not self.approval_executor:
            task = MaintenanceTask(organization_id=org, request_id=item.id)
            self.repo.tasks[task.id] = task
        self.repo.flush()
        return item

    def update_task(self, org: UUID, actor: User, task_id: UUID, payload: TaskUpdate) -> MaintenanceTask:
        task = self.repo.tasks.get(task_id)
        if not task or task.organization_id != org:
            raise KeyError("task not found")
        previous_status = task.status
        task.status = payload.status
        if "assignee" in payload.model_fields_set:
            task.assignee = payload.assignee
        if "outcome" in payload.model_fields_set:
            task.outcome = payload.outcome
        self.repo.events.append(AuditEvent(organization_id=org, actor_id=actor.id, action="task.updated", entity_id=task.id, metadata=payload.model_dump()))
        request = self.repo.get_request(org, task.request_id)
        if task.status == "completed":
            request.status = RequestStatus.resolved
            request.updated_at = now()
        elif previous_status == "completed" and request.status == RequestStatus.resolved:
            request.status = RequestStatus.in_progress
            request.updated_at = now()
        self.repo.flush()
        return task
