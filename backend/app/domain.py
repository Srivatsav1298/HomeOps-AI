from enum import Enum
from datetime import datetime, timezone
from uuid import UUID, uuid4
from typing import Literal
from pydantic import BaseModel, Field

def now() -> datetime:
    return datetime.now(timezone.utc)

class Role(str, Enum):
    admin = "admin"
    property_manager = "property_manager"
    maintenance_coordinator = "maintenance_coordinator"
    resident = "resident"

class RequestStatus(str, Enum):
    new = "new"
    triaged = "triaged"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    in_progress = "in_progress"
    resolved = "resolved"
    rejected = "rejected"

class Priority(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    emergency = "emergency"

class User(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    name: str
    email: str
    role: Role

class Property(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    name: str
    address: str
    resident_ids: list[UUID] = Field(default_factory=list)

class PropertyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=300)
    resident_ids: list[UUID] = Field(default_factory=list)

class PropertyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    address: str | None = Field(default=None, min_length=5, max_length=300)
    resident_ids: list[UUID] | None = None

class UserCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=200)
    role: Role

class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    email: str | None = Field(default=None, min_length=5, max_length=200)
    role: Role | None = None

class Organization(BaseModel):
    id: UUID
    name: str
    created_at: datetime = Field(default_factory=now)

class OrganizationUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=160)

class ResidentRequest(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    property_id: UUID
    resident_id: UUID
    title: str
    description: str
    status: RequestStatus = RequestStatus.new
    priority: Priority = Priority.medium
    category: str = "other"
    ai_summary: str | None = None
    ai_recommendation: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

class MaintenanceTask(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    request_id: UUID
    assignee: str | None = None
    status: str = "open"
    outcome: str | None = None
    created_at: datetime = Field(default_factory=now)

class TaskUpdate(BaseModel):
    status: str = Field(pattern="^(open|assigned|in_progress|completed|cancelled)$")
    assignee: str | None = None
    outcome: str | None = Field(default=None, max_length=5000)

class OrganizationSummary(BaseModel):
    organization_id: UUID
    request_count: int
    awaiting_approval: int
    open_tasks: int
    audit_events: int

class AIUsage(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    request_id: UUID
    provider: str
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=now)

class RuntimeConfig(BaseModel):
    environment: str
    ai_provider: str
    postgres_enabled: bool
    qdrant_enabled: bool
    oidc_enabled: bool
    langfuse_enabled: bool

class AIConfigUpdate(BaseModel):
    ai_provider: Literal["mock", "openai", "anthropic", "gemini"]

class AuditEvent(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    actor_id: UUID
    action: str
    entity_id: UUID
    metadata: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=now)

class Document(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    property_id: UUID | None = None
    title: str
    content: str
    document_type: str = "policy"
    created_at: datetime = Field(default_factory=now)

class DocumentCreate(BaseModel):
    property_id: UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    content: str = Field(min_length=20, max_length=100_000)
    document_type: str = Field(default="policy", max_length=50)

class DocumentSearch(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    property_id: UUID | None = None
    limit: int = Field(default=5, ge=1, le=20)

class Message(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    request_id: UUID
    author_id: UUID
    author_role: Role
    body: str = Field(min_length=1, max_length=5000)
    created_at: datetime = Field(default_factory=now)

class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)

class RequestCreate(BaseModel):
    property_id: UUID
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=5000)

class TriageResult(BaseModel):
    category: str
    priority: Priority
    summary: str
    recommendation: str
    requires_approval: bool = True
