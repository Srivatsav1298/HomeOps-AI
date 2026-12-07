from fastapi.testclient import TestClient
from app.main import app, repo, DEMO_ORG
from app.domain import User, Role
from app.security import issue_test_token

client = TestClient(app)

def setup_function():
    repo.requests.clear(); repo.tasks.clear(); repo.events.clear(); repo.documents.clear(); repo.ai_usage.clear(); repo.messages.clear()

def headers(role="property_manager", org=str(DEMO_ORG)):
    return {"X-Organization-Id": org, "X-Role": role}

def test_request_triage_approval_creates_task():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id": "00000000-0000-0000-0000-000000000002", "title": "Water leak", "description": "There is water leaking under the kitchen sink."})
    assert created.status_code == 201
    request_id = created.json()["id"]
    triaged = client.post(f"/api/v1/requests/{request_id}/triage", headers=headers())
    assert triaged.status_code == 200
    assert triaged.json()["status"] == "awaiting_approval"
    approved = client.post(f"/api/v1/requests/{request_id}/decision?approved=true", headers=headers())
    assert approved.status_code == 200
    assert client.get("/api/v1/tasks", headers=headers()).json()[0]["request_id"] == request_id

def test_staff_can_preview_agent_plan_without_executing_tools():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Agent plan leak","description":"Water is leaking under the sink."})
    plan = client.post(f"/api/v1/requests/{created.json()['id']}/agent-plan", headers=headers("property_manager"))
    assert plan.status_code == 200
    assert plan.json()["requires_human_approval"] is True
    assert plan.json()["rationale"] == plan.json()["summary"]
    assert plan.json()["tool_calls"][0]["name"] == "create_maintenance_task"
    assert client.get("/api/v1/tasks", headers=headers()).json() == []

def test_security_headers_are_present():
    response = client.get("/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"

def test_readiness_fails_when_database_ping_fails():
    from app import main
    original_repo = main.repo
    class BrokenDatabase:
        def ping(self): raise RuntimeError("database unavailable")
    main.repo = BrokenDatabase()
    try:
        response = client.get("/health/ready")
        assert response.status_code == 503
    finally:
        main.repo = original_repo

def test_organization_isolation():
    client.post("/api/v1/requests", headers=headers("resident"), json={"property_id": "00000000-0000-0000-0000-000000000002", "title": "Door", "description": "The front door lock is broken."})
    other = client.get("/api/v1/requests", headers=headers(org="00000000-0000-0000-0000-000000000099"))
    assert other.status_code == 200 and other.json() == []

def test_resident_cannot_approve():
    response = client.post("/api/v1/requests/00000000-0000-0000-0000-000000000003/decision?approved=true", headers=headers("resident"))
    assert response.status_code == 403

def test_completed_task_resolves_request_and_records_audit():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id": "00000000-0000-0000-0000-000000000002", "title": "No heat", "description": "The apartment has no heat and is unsafe overnight."})
    request_id = created.json()["id"]
    client.post(f"/api/v1/requests/{request_id}/triage", headers=headers())
    client.post(f"/api/v1/requests/{request_id}/decision?approved=true", headers=headers())
    task = client.get("/api/v1/tasks", headers=headers()).json()[0]
    updated = client.patch(f"/api/v1/tasks/{task['id']}", headers=headers("maintenance_coordinator"), json={"status":"completed","assignee":"Northside HVAC","outcome":"Replaced thermostat batteries."})
    assert updated.status_code == 200
    assert client.get(f"/api/v1/requests/{request_id}", headers=headers("resident")).json()["status"] == "resolved"
    assert client.get("/api/v1/admin/summary", headers=headers("admin")).json()["audit_events"] == 4
    assert any(event["action"] == "agent.tool.executed" for event in client.get("/api/v1/audit", headers=headers("admin")).json())

def test_reopening_completed_task_reopens_request():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Reopen task","description":"The repair needs follow-up work."})
    request_id = created.json()["id"]
    client.post(f"/api/v1/requests/{request_id}/triage", headers=headers())
    client.post(f"/api/v1/requests/{request_id}/decision?approved=true", headers=headers())
    task = client.get("/api/v1/tasks", headers=headers()).json()[0]
    client.patch(f"/api/v1/tasks/{task['id']}", headers=headers("maintenance_coordinator"), json={"status":"completed","outcome":"Initial repair completed."})
    reopened = client.patch(f"/api/v1/tasks/{task['id']}", headers=headers("maintenance_coordinator"), json={"status":"in_progress","outcome":"Follow-up required."})
    assert reopened.status_code == 200
    assert client.get(f"/api/v1/requests/{request_id}", headers=headers("resident")).json()["status"] == "in_progress"

def test_partial_task_update_preserves_omitted_fields():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Preserve assignment","description":"The maintenance assignment should remain when status changes."})
    request_id = created.json()["id"]
    client.post(f"/api/v1/requests/{request_id}/triage", headers=headers())
    client.post(f"/api/v1/requests/{request_id}/decision?approved=true", headers=headers())
    task = client.get("/api/v1/tasks", headers=headers()).json()[0]
    assigned = client.patch(f"/api/v1/tasks/{task['id']}", headers=headers("maintenance_coordinator"), json={"status":"assigned","assignee":"Northside HVAC","outcome":"Vendor contacted."})
    assert assigned.status_code == 200
    updated = client.patch(f"/api/v1/tasks/{task['id']}", headers=headers("maintenance_coordinator"), json={"status":"in_progress"})
    assert updated.status_code == 200
    assert updated.json()["assignee"] == "Northside HVAC"
    assert updated.json()["outcome"] == "Vendor contacted."

def test_signed_bearer_identity_controls_tenant_and_role(monkeypatch):
    user = User(organization_id=DEMO_ORG, name="Signed manager", email="manager@example.test", role=Role.property_manager)
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-at-least-32-bytes-long")
    token = issue_test_token(user, secret="test-secret-with-at-least-32-bytes-long")
    response = client.get("/api/v1/requests", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200

def test_invalid_bearer_token_is_rejected(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-at-least-32-bytes-long")
    response = client.get("/api/v1/requests", headers={"Authorization": "Bearer not-a-token"})
    assert response.status_code == 401

def test_malformed_role_claim_is_rejected_without_server_error(monkeypatch):
    import jwt
    from datetime import datetime, timedelta, timezone
    monkeypatch.setenv("JWT_SECRET", "test-secret-with-at-least-32-bytes-long")
    token = jwt.encode({"sub": "00000000-0000-0000-0000-000000000003", "org_id": str(DEMO_ORG), "role": [], "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, "test-secret-with-at-least-32-bytes-long", algorithm="HS256")
    response = client.get("/api/v1/requests", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401

def test_production_bearer_auth_fails_closed_without_secret(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    user = User(organization_id=DEMO_ORG, name="Signed manager", email="manager@example.test", role=Role.property_manager)
    token = issue_test_token(user, secret="test-secret-with-at-least-32-bytes-long")
    response = client.get("/api/v1/requests", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503

def test_document_retrieval_is_tenant_scoped_and_used_in_triage():
    document = client.post("/api/v1/documents", headers=headers("property_manager"), json={"title":"Emergency plumbing policy","content":"Emergency water leaks must be dispatched within two hours and the resident must be notified."})
    assert document.status_code == 201
    found = client.post("/api/v1/documents/search", headers=headers("resident"), json={"query":"water leak"})
    assert [item["id"] for item in found.json()] == [document.json()["id"]]
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Water leak","description":"There is a water leak under the kitchen sink."})
    triaged = client.post(f"/api/v1/requests/{created.json()['id']}/triage", headers=headers())
    assert "Emergency plumbing policy" in triaged.json()["ai_recommendation"]

def test_resident_document_access_is_property_membership_scoped():
    restricted = client.post("/api/v1/admin/properties", headers=headers("admin"), json={"name":"Resident Policy Property","address":"10 Policy Road","resident_ids":["00000000-0000-0000-0000-000000000004"]})
    property_id = restricted.json()["id"]
    document = client.post("/api/v1/documents", headers=headers("property_manager"), json={"property_id":property_id,"title":"Private resident policy","content":"This property policy contains private maintenance instructions for assigned residents only."})
    assert document.status_code == 201
    denied_search = client.post("/api/v1/documents/search", headers=headers("resident"), json={"query":"private maintenance instructions"})
    assert document.json()["id"] not in [item["id"] for item in denied_search.json()]
    denied_property = client.post("/api/v1/documents/search", headers=headers("resident"), json={"query":"private","property_id":property_id})
    assert denied_property.status_code == 404
    allowed = client.post("/api/v1/documents/search", headers={**headers("resident"),"X-User-Id":"00000000-0000-0000-0000-000000000004"}, json={"query":"private","property_id":property_id})
    assert [item["id"] for item in allowed.json()] == [document.json()["id"]]

def test_document_property_must_belong_to_requesting_organization():
    response = client.post("/api/v1/documents", headers=headers("property_manager"), json={"property_id":"00000000-0000-0000-0000-000000000099","title":"Invalid property document","content":"This document must not be accepted for an unknown property in another organization."})
    assert response.status_code == 404

def test_document_indexing_failure_rolls_back_repository_mutation():
    from app import main
    class BrokenIndexer:
        async def ensure_collection(self, vector_size): raise RuntimeError("qdrant unavailable")
        async def upsert(self, points): raise AssertionError("upsert should not be reached")
    original_embedder, original_indexer = main.embedder, main.qdrant_indexer
    class FakeEmbedder:
        async def embed(self, texts): return [[0.1, 0.2]]
    main.embedder, main.qdrant_indexer = FakeEmbedder(), BrokenIndexer()
    try:
        response = client.post("/api/v1/documents", headers=headers("property_manager"), json={"title":"Indexing failure document","content":"This document should not remain when the vector index is unavailable."})
        assert response.status_code == 502
        assert all(document.title != "Indexing failure document" for document in repo.documents.values())
    finally:
        main.embedder, main.qdrant_indexer = original_embedder, original_indexer

def test_resident_cannot_see_another_residents_request_and_admin_can_manage_directory():
    other_resident = "00000000-0000-0000-0000-000000000004"
    created = client.post("/api/v1/requests", headers={**headers("resident"), "X-User-Id": other_resident}, json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Private issue","description":"This request belongs to another resident."})
    assert created.status_code == 201
    mine = client.get("/api/v1/requests", headers=headers("resident"))
    assert all(item["id"] != created.json()["id"] for item in mine.json())
    property_response = client.post("/api/v1/admin/properties", headers=headers("admin"), json={"name":"North Block","address":"22 Example Street"})
    assert property_response.status_code == 201
    user_response = client.post("/api/v1/admin/users", headers=headers("admin"), json={"name":"Maintenance User","email":"maint@example.test","role":"maintenance_coordinator"})
    assert user_response.status_code == 201
    updated_user = client.patch(f"/api/v1/admin/users/{user_response.json()['id']}", headers=headers("admin"), json={"role":"property_manager"})
    assert updated_user.status_code == 200 and updated_user.json()["role"] == "property_manager"

def test_admin_can_update_property_membership():
    created = client.post("/api/v1/admin/properties", headers=headers("admin"), json={"name":"Assignable Property","address":"44 Assignment Road"})
    property_id = created.json()["id"]
    updated = client.patch(f"/api/v1/admin/properties/{property_id}", headers=headers("admin"), json={"resident_ids":["00000000-0000-0000-0000-000000000004"]})
    assert updated.status_code == 200 and updated.json()["resident_ids"] == ["00000000-0000-0000-0000-000000000004"]
    denied = client.get(f"/api/v1/properties/{property_id}", headers=headers("resident"))
    allowed = client.get(f"/api/v1/properties/{property_id}", headers={**headers("resident"),"X-User-Id":"00000000-0000-0000-0000-000000000004"})
    assert denied.status_code == 404 and allowed.status_code == 200

def test_request_messages_are_scoped_and_available_to_staff():
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Broken lock","description":"The front door lock is broken and needs attention."})
    request_id = created.json()["id"]
    sent = client.post(f"/api/v1/requests/{request_id}/messages", headers=headers("resident"), json={"body":"I am home after 18:00."})
    assert sent.status_code == 201 and sent.json()["author_role"] == "resident"
    staff = client.get(f"/api/v1/requests/{request_id}/messages", headers=headers("property_manager"))
    assert len(staff.json()) == 1
    other = client.get(f"/api/v1/requests/{request_id}/messages", headers={**headers("resident"), "X-User-Id":"00000000-0000-0000-0000-000000000004"})
    assert other.status_code == 404

def test_ai_provider_failure_is_reported_without_mutating_request():
    from app.main import service
    from app.integrations.ai import ProviderError
    class BrokenProvider:
        async def complete(self, messages, *, response_schema=None):
            raise ProviderError("provider timeout")
    created = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000002","title":"Broken heater","description":"The heating unit is broken and needs service."})
    request_id = created.json()["id"]
    original = service.ai_provider
    service.ai_provider = BrokenProvider()
    try:
        response = client.post(f"/api/v1/requests/{request_id}/triage", headers=headers())
        assert response.status_code == 502
        assert client.get(f"/api/v1/requests/{request_id}", headers=headers("resident")).json()["status"] == "new"
    finally:
        service.ai_provider = original

def test_admin_config_exposes_modes_without_secrets():
    response = client.get("/api/v1/admin/config", headers=headers("admin"))
    assert response.status_code == 200
    body = response.json()
    assert body["ai_provider"] == "mock"
    assert "OPENAI_API_KEY" not in body

def test_admin_can_switch_runtime_ai_provider_without_managing_secrets():
    from app import main
    original_provider = main.runtime_ai_provider
    response = client.patch("/api/v1/admin/config", headers=headers("admin"), json={"ai_provider":"mock"})
    assert response.status_code == 200
    assert response.json()["ai_provider"] == "mock"
    assert "OPENAI_API_KEY" not in response.json()
    assert main.service.ai_provider is None
    main.runtime_ai_provider = original_provider

def test_resident_property_access_is_membership_scoped():
    property_response = client.post("/api/v1/admin/properties", headers=headers("admin"), json={"name":"Private Property","address":"99 Restricted Road","resident_ids":["00000000-0000-0000-0000-000000000004"]})
    property_id = property_response.json()["id"]
    denied = client.get(f"/api/v1/properties/{property_id}", headers=headers("resident"))
    assert denied.status_code == 404
    allowed = client.get(f"/api/v1/properties/{property_id}", headers={**headers("resident"),"X-User-Id":"00000000-0000-0000-0000-000000000004"})
    assert allowed.status_code == 200

def test_resident_cannot_submit_request_for_unassigned_property():
    property_response = client.post("/api/v1/admin/properties", headers=headers("admin"), json={"name":"Resident-only Property","address":"100 Access Road","resident_ids":["00000000-0000-0000-0000-000000000004"]})
    response = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":property_response.json()["id"],"title":"Unauthorized request","description":"This should not be accepted for another resident's property."})
    assert response.status_code == 404

def test_resident_cannot_submit_request_for_unknown_property():
    response = client.post("/api/v1/requests", headers=headers("resident"), json={"property_id":"00000000-0000-0000-0000-000000000099","title":"Unknown property","description":"This property does not exist in the organization."})
    assert response.status_code == 404

def test_admin_can_read_and_update_organization_profile():
    current = client.get("/api/v1/admin/organization", headers=headers("admin"))
    assert current.status_code == 200
    updated = client.patch("/api/v1/admin/organization", headers=headers("admin"), json={"name":"HomeOps Demo Portfolio"})
    assert updated.status_code == 200 and updated.json()["name"] == "HomeOps Demo Portfolio"

def test_first_admin_request_bootstraps_an_unseen_organization():
    new_org = "00000000-0000-0000-0000-000000000099"
    response = client.get("/api/v1/admin/organization", headers=headers("admin", org=new_org))
    assert response.status_code == 200
    assert response.json()["id"] == new_org
    assert response.json()["name"] == "New HomeOps organization"
