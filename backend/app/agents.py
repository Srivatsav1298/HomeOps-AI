"""Human-in-the-loop maintenance agent and its explicit tool boundary."""
from typing import Callable, Any
from uuid import UUID
from pydantic import BaseModel, Field
from .domain import AuditEvent, MaintenanceTask, Priority, ResidentRequest, User
from .services import InMemoryRepository, RuleBasedTriage

class ToolCall(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)

class AgentPlan(BaseModel):
    request_id: UUID
    summary: str
    rationale: str = ""
    priority: Priority
    evidence: list[UUID] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    requires_human_approval: bool = True

class ToolRegistry:
    def __init__(self): self._tools: dict[str, Callable[..., Any]] = {}
    def register(self, name: str, handler: Callable[..., Any]) -> None: self._tools[name] = handler
    def names(self) -> list[str]: return sorted(self._tools)
    def execute(self, call: ToolCall, *, approved: bool = False) -> Any:
        if not approved: raise PermissionError("tool execution requires human approval")
        if call.name not in self._tools: raise KeyError(f"unknown tool: {call.name}")
        return self._tools[call.name](**call.arguments)

class MaintenanceAgent:
    def __init__(self, repo: InMemoryRepository, triage: RuleBasedTriage):
        self.repo, self.triage = repo, triage
        self.tools = ToolRegistry()
        self.tools.register("create_maintenance_task", self._create_maintenance_task)

    def _create_maintenance_task(self, request_id: str) -> MaintenanceTask:
        request = self.repo.requests.get(UUID(request_id))
        if not request:
            raise KeyError("request not found")
        existing = next((task for task in self.repo.tasks.values() if task.request_id == request.id), None)
        if existing:
            return existing
        task = MaintenanceTask(organization_id=request.organization_id, request_id=request.id)
        self.repo.tasks[task.id] = task
        self.repo.flush()
        return task

    def execute(self, plan: AgentPlan, *, approved: bool = False) -> list[Any]:
        """Execute the plan's tools only after an explicit approval decision."""
        return [self.tools.execute(call, approved=approved) for call in plan.tool_calls]

    def execute_approved(self, request: ResidentRequest, actor: User) -> MaintenanceTask:
        """Execute the approved maintenance dispatch through the registered tool."""
        plan = AgentPlan(
            request_id=request.id,
            summary=request.ai_recommendation or "Dispatch maintenance",
            rationale="Approved by an authorized operator.",
            priority=request.priority,
            tool_calls=[ToolCall(name="create_maintenance_task", arguments={"request_id": str(request.id)})],
        )
        result = self.execute(plan, approved=True)
        self.repo.events.append(AuditEvent(organization_id=request.organization_id, actor_id=actor.id, action="agent.tool.executed", entity_id=request.id, metadata={"tool": plan.tool_calls[0].name}))
        self.repo.flush()
        return result[0]

    async def plan(self, request: ResidentRequest) -> AgentPlan:
        result = await self.triage.classify(request.title, request.description)
        sources = self.repo.search_documents(request.organization_id, f"{request.title} {request.description}", request.property_id, 3)
        return AgentPlan(request_id=request.id, summary=result.recommendation, rationale=result.recommendation, priority=result.priority, evidence=[doc.id for doc in sources], tool_calls=[ToolCall(name="create_maintenance_task", arguments={"request_id": str(request.id)})])

def evaluate_plan(plan: AgentPlan) -> dict[str, bool]:
    """Deterministic regression checks suitable for CI and provider eval comparisons."""
    return {"requires_approval": plan.requires_human_approval, "has_tool_call": bool(plan.tool_calls), "has_request_id": bool(plan.request_id)}
