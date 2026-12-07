from uuid import UUID, uuid4
from fastapi import FastAPI, Depends, HTTPException, Header, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from os import getenv
from fastapi.middleware.cors import CORSMiddleware
from .domain import *
from .services import InMemoryRepository, RuleBasedTriage, RequestService
from .postgres_repository import PostgresRepository
from .security import user_from_token
from .integrations.ai import get_provider, load_provider_config, ProviderError
from .integrations.embeddings import get_embedder, QdrantIndexer, QdrantPoint
from .integrations.retrieval import QdrantRetrieval
from .agents import AgentPlan, MaintenanceAgent

app = FastAPI(title="HomeOps AI API", version="0.1.0")
cors_origins = [origin.strip() for origin in getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if getenv("APP_ENV", "development") != "development":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response
repo = PostgresRepository(getenv("DATABASE_URL")) if getenv("DATABASE_URL") else InMemoryRepository()
runtime_ai_provider = getenv("AI_PROVIDER", "mock")
configured_provider = get_provider() if runtime_ai_provider != "mock" else None
embedder = get_embedder() if getenv("QDRANT_ENABLED", "false").lower() == "true" else None
qdrant_indexer = QdrantIndexer(getenv("QDRANT_URL"), getenv("QDRANT_COLLECTION", "homeops_documents")) if embedder and getenv("QDRANT_URL") else None
qdrant_retrieval = QdrantRetrieval(getenv("QDRANT_URL"), getenv("QDRANT_COLLECTION", "homeops_documents")) if qdrant_indexer else None
maintenance_agent = MaintenanceAgent(repo, RuleBasedTriage())
service = RequestService(repo, RuleBasedTriage(), configured_provider, embedder=embedder, semantic_retrieval=qdrant_retrieval, approval_executor=maintenance_agent.execute_approved)
DEMO_ORG = UUID("00000000-0000-0000-0000-000000000001")
DEMO_RESIDENT = UUID("00000000-0000-0000-0000-000000000003")
bearer = HTTPBearer(auto_error=False)

def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), x_user_id: str | None = Header(None), x_organization_id: str | None = Header(None), x_role: Role = Header(Role.property_manager)) -> User:
    if credentials:
        return user_from_token(credentials)
    if getenv("APP_ENV", "development") != "development":
        raise HTTPException(status_code=401, detail="Bearer authentication is required", headers={"WWW-Authenticate":"Bearer"})
    try:
        user = User(id=UUID(x_user_id) if x_user_id else (DEMO_RESIDENT if x_role == Role.resident else uuid4()), organization_id=UUID(x_organization_id) if x_organization_id else DEMO_ORG, name="Demo operator", email="demo@homeops.local", role=x_role)
        if user.role == Role.admin and user.organization_id not in repo.organizations:
            repo.organizations[user.organization_id] = Organization(id=user.organization_id, name="New HomeOps organization")
            repo.flush()
        return user
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid identity headers") from exc

def require(*roles: Role):
    def dep(user: User = Depends(current_user)):
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient permissions")
        return user
    return dep

@app.get("/health")
def health(): return {"status": "ok", "service": "homeops-api"}

@app.get("/health/ready")
def readiness():
    if hasattr(repo, "ping"):
        try:
            repo.ping()
        except Exception as exc:
            raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status":"ready", "database":"postgres" if getenv("DATABASE_URL") else "in-memory", "qdrant":"enabled" if qdrant_indexer else "disabled"}

@app.get("/api/v1/requests", response_model=list[ResidentRequest])
def list_requests(user: User = Depends(current_user)):
    requests = repo.list_requests(user.organization_id)
    return [item for item in requests if user.role != Role.resident or item.resident_id == user.id]

@app.post("/api/v1/requests", response_model=ResidentRequest, status_code=201)
def create_request(payload: RequestCreate, user: User = Depends(require(Role.resident, Role.property_manager, Role.admin))):
    if user.role == Role.resident:
        try:
            allowed = repo.can_access_property(user.organization_id, payload.property_id, user.id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="property not found") from exc
        if not allowed:
            raise HTTPException(status_code=404, detail="property not found")
    return service.create(user.organization_id, user.id, payload)

@app.get("/api/v1/requests/{request_id}", response_model=ResidentRequest)
def get_request(request_id: UUID, user: User = Depends(current_user)):
    try:
        item = repo.get_request(user.organization_id, request_id)
        if user.role == Role.resident and item.resident_id != user.id: raise KeyError("request not found")
        return item
    except KeyError as exc: raise HTTPException(404, "request not found") from exc

@app.post("/api/v1/requests/{request_id}/triage", response_model=ResidentRequest)
async def triage(request_id: UUID, user: User = Depends(require(Role.property_manager, Role.admin, Role.maintenance_coordinator))):
    try: return await service.triage_request(user.organization_id, user, request_id)
    except KeyError as exc: raise HTTPException(404, "request not found") from exc
    except ProviderError as exc: raise HTTPException(502, "AI provider unavailable or returned invalid structured output") from exc

@app.post("/api/v1/requests/{request_id}/agent-plan", response_model=AgentPlan)
async def agent_plan(request_id: UUID, user: User = Depends(require(Role.property_manager, Role.admin, Role.maintenance_coordinator))):
    try:
        request = repo.get_request(user.organization_id, request_id)
        return await maintenance_agent.plan(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="request not found") from exc

@app.post("/api/v1/requests/{request_id}/decision", response_model=ResidentRequest)
def decision(request_id: UUID, approved: bool, user: User = Depends(require(Role.property_manager, Role.admin))):
    try: return service.decide(user.organization_id, user, request_id, approved)
    except KeyError as exc: raise HTTPException(404, "request not found") from exc
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc

def _authorized_request(user: User, request_id: UUID) -> ResidentRequest:
    try:
        item = repo.get_request(user.organization_id, request_id)
        if user.role == Role.resident and item.resident_id != user.id: raise KeyError("request not found")
        return item
    except KeyError as exc:
        raise HTTPException(404, "request not found") from exc

@app.get("/api/v1/requests/{request_id}/messages", response_model=list[Message])
def list_messages(request_id: UUID, user: User = Depends(current_user)):
    _authorized_request(user, request_id)
    return repo.list_messages(user.organization_id, request_id)

@app.post("/api/v1/requests/{request_id}/messages", response_model=Message, status_code=201)
def create_message(request_id: UUID, payload: MessageCreate, user: User = Depends(require(Role.resident, Role.property_manager, Role.admin, Role.maintenance_coordinator))):
    _authorized_request(user, request_id)
    message = Message(organization_id=user.organization_id, request_id=request_id, author_id=user.id, author_role=user.role, body=payload.body)
    repo.messages[message.id] = message
    repo.flush()
    return message

@app.get("/api/v1/tasks", response_model=list[MaintenanceTask])
def tasks(user: User = Depends(require(Role.property_manager, Role.admin, Role.maintenance_coordinator, Role.resident))):
    items = [t for t in repo.tasks.values() if t.organization_id == user.organization_id]
    if user.role == Role.resident:
        items = [task for task in items if repo.requests[task.request_id].resident_id == user.id]
    return items

@app.get("/api/v1/properties/{property_id}", response_model=Property)
def get_property(property_id: UUID, user: User = Depends(current_user)):
    try:
        item = repo.get_property(user.organization_id, property_id)
        if user.role == Role.resident and not repo.can_access_property(user.organization_id, property_id, user.id): raise KeyError("property not found")
        return item
    except KeyError as exc: raise HTTPException(404, "property not found") from exc

@app.patch("/api/v1/tasks/{task_id}", response_model=MaintenanceTask)
def update_task(task_id: UUID, payload: TaskUpdate, user: User = Depends(require(Role.property_manager, Role.admin, Role.maintenance_coordinator))):
    try: return service.update_task(user.organization_id, user, task_id, payload)
    except KeyError as exc: raise HTTPException(404, "task not found") from exc

@app.get("/api/v1/admin/summary", response_model=OrganizationSummary)
def admin_summary(user: User = Depends(require(Role.admin, Role.property_manager))):
    requests = repo.list_requests(user.organization_id)
    tasks_for_org = [t for t in repo.tasks.values() if t.organization_id == user.organization_id]
    return OrganizationSummary(organization_id=user.organization_id, request_count=len(requests), awaiting_approval=sum(r.status == RequestStatus.awaiting_approval for r in requests), open_tasks=sum(t.status not in ("completed", "cancelled") for t in tasks_for_org), audit_events=sum(e.organization_id == user.organization_id for e in repo.events))

@app.get("/api/v1/admin/ai-usage", response_model=list[AIUsage])
def ai_usage(user: User = Depends(require(Role.admin))):
    return [item for item in repo.ai_usage if item.organization_id == user.organization_id]

@app.get("/api/v1/admin/config", response_model=RuntimeConfig)
def runtime_config(user: User = Depends(require(Role.admin))):
    return RuntimeConfig(environment=getenv("APP_ENV", "development"), ai_provider=runtime_ai_provider, postgres_enabled=bool(getenv("DATABASE_URL")), qdrant_enabled=bool(qdrant_indexer), oidc_enabled=bool(getenv("OIDC_JWKS_URL")), langfuse_enabled=bool(getenv("LANGFUSE_PUBLIC_KEY") and getenv("LANGFUSE_SECRET_KEY")))

@app.patch("/api/v1/admin/config", response_model=RuntimeConfig)
def update_runtime_config(payload: AIConfigUpdate, user: User = Depends(require(Role.admin))):
    """Switch the active provider without accepting or exposing provider secrets."""
    global configured_provider, runtime_ai_provider
    config = load_provider_config()
    config.provider = payload.ai_provider
    configured_provider = None if payload.ai_provider == "mock" else get_provider(config)
    service.ai_provider = configured_provider
    runtime_ai_provider = payload.ai_provider
    return runtime_config(user)

@app.get("/api/v1/admin/organization", response_model=Organization)
def get_organization(user: User = Depends(require(Role.admin))):
    return repo.get_organization(user.organization_id)

@app.patch("/api/v1/admin/organization", response_model=Organization)
def update_organization(payload: OrganizationUpdate, user: User = Depends(require(Role.admin))):
    organization = repo.get_organization(user.organization_id)
    organization.name = payload.name
    repo.flush()
    return organization

@app.get("/api/v1/audit", response_model=list[AuditEvent])
def audit(user: User = Depends(require(Role.property_manager, Role.admin))): return [e for e in repo.events if e.organization_id == user.organization_id]

@app.post("/api/v1/documents", response_model=Document, status_code=201)
async def create_document(payload: DocumentCreate, user: User = Depends(require(Role.property_manager, Role.admin))):
    if payload.property_id:
        try:
            repo.get_property(user.organization_id, payload.property_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="property not found") from exc
    document = Document(organization_id=user.organization_id, **payload.model_dump())
    repo.documents[document.id] = document
    try:
        if embedder and qdrant_indexer:
            vector = (await embedder.embed([document.content]))[0]
            await qdrant_indexer.ensure_collection(len(vector))
            await qdrant_indexer.upsert([QdrantPoint(id=str(document.id), vector=vector, payload={"organization_id":str(document.organization_id),"property_id":str(document.property_id) if document.property_id else None,"title":document.title,"text":document.content,"document_type":document.document_type})])
    except Exception as exc:
        repo.documents.pop(document.id, None)
        raise HTTPException(status_code=502, detail="document indexing failed") from exc
    repo.flush()
    return document

@app.post("/api/v1/documents/search", response_model=list[Document])
def search_documents(payload: DocumentSearch, user: User = Depends(current_user)):
    allowed_property_ids = None
    if user.role == Role.resident:
        allowed_property_ids = {item.id for item in repo.properties.values() if item.organization_id == user.organization_id and repo.can_access_property(user.organization_id, item.id, user.id)}
        if payload.property_id and payload.property_id not in allowed_property_ids:
            raise HTTPException(status_code=404, detail="property not found")
    return repo.search_documents(user.organization_id, payload.query, payload.property_id, payload.limit, allowed_property_ids)

@app.get("/api/v1/documents", response_model=list[Document])
def list_documents(user: User = Depends(require(Role.property_manager, Role.admin, Role.maintenance_coordinator, Role.resident))):
    allowed_property_ids = None
    if user.role == Role.resident:
        allowed_property_ids = {item.id for item in repo.properties.values() if item.organization_id == user.organization_id and repo.can_access_property(user.organization_id, item.id, user.id)}
    return [item for item in repo.documents.values() if item.organization_id == user.organization_id and (user.role != Role.resident or item.property_id is None or item.property_id in allowed_property_ids)]

@app.get("/api/v1/admin/properties", response_model=list[Property])
def list_properties(user: User = Depends(require(Role.admin, Role.property_manager))):
    return [item for item in repo.properties.values() if item.organization_id == user.organization_id]

@app.post("/api/v1/admin/properties", response_model=Property, status_code=201)
def create_property(payload: PropertyCreate, user: User = Depends(require(Role.admin))):
    item = Property(organization_id=user.organization_id, **payload.model_dump())
    repo.properties[item.id] = item
    repo.flush()
    return item

@app.patch("/api/v1/admin/properties/{property_id}", response_model=Property)
def update_property(property_id: UUID, payload: PropertyUpdate, user: User = Depends(require(Role.admin))):
    try:
        item = repo.get_property(user.organization_id, property_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="property not found") from exc
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    repo.flush()
    return item

@app.get("/api/v1/admin/users", response_model=list[User])
def list_users(user: User = Depends(require(Role.admin))):
    return [item for item in repo.users.values() if item.organization_id == user.organization_id]

@app.post("/api/v1/admin/users", response_model=User, status_code=201)
def create_user(payload: UserCreate, user: User = Depends(require(Role.admin))):
    item = User(organization_id=user.organization_id, **payload.model_dump())
    repo.users[item.id] = item
    repo.flush()
    return item

@app.patch("/api/v1/admin/users/{user_id}", response_model=User)
def update_user(user_id: UUID, payload: UserUpdate, user: User = Depends(require(Role.admin))):
    item = repo.users.get(user_id)
    if not item or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="user not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    repo.flush()
    return item
