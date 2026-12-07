# HomeOps AI

HomeOps AI is a multi-tenant residential property operations platform with AI-assisted request triage, retrieval-backed knowledge, human approval, and auditable execution.

## What is implemented

- FastAPI backend with organization isolation and role-aware access checks.
- Administrator APIs for updating users, roles, properties, and resident assignments.
- Administrator runtime AI-provider selection without handling provider secrets in the application.
- Resident property-membership checks on reads and request intake.
- Resident request intake, request detail, AI triage, approval/rejection, and maintenance task workflows.
- Provider-neutral AI gateway with OpenAI, Anthropic, and Gemini adapters selected by environment configuration.
- Normalized provider tool calls routed through an approval-gated maintenance tool registry.
- Staff can preview an agent execution plan from the request console; approved decisions execute the idempotent maintenance tool through that registry and record the tool event.
- Retrieval interface with an in-memory development implementation and a Qdrant adapter boundary.
- React/Next.js operations console for the property manager workflow.
- PostgreSQL/Qdrant/Langfuse-ready Docker Compose services.
- Best-effort Langfuse tracing that cannot take down request processing when telemetry is unavailable.
- Unit/API tests and CI configuration.
- Deterministic triage evaluation cases that run without provider credentials.

## Run locally

```bash
cp .env.example .env
# Replace POSTGRES_PASSWORD and set JWT_SECRET before using beyond a local demo.
docker compose up --build
```

The console is available at http://localhost:3000 and the API at http://localhost:8000/docs. Browser requests use the same-origin `/api` path in container/Kubernetes deployments; Next.js proxies that path to the private API service, so internal service DNS is never exposed to residents' browsers. When running the frontend directly on the host, the rewrite defaults to `http://localhost:8000`.

## Azure deployment artifacts

`infra/terraform` provisions an Azure resource group, private-by-default ACR, and an AKS cluster with managed identity, ACR pull permission, OIDC, and workload identity enabled. Apply it with an Azure-authenticated Terraform runner and provide a globally unique `acr_name`; do not place credentials in `.tfvars` committed to source. `infra/kubernetes/homeops.yaml` deploys Qdrant with persistent storage and is parameterized for an image-substitution step. The release workflow expects a runtime-created `homeops-secrets` Secret from GitHub Environments, Azure Key Vault, or another deployment secret manager.

Tagging a release as `vMAJOR.MINOR.PATCH` triggers `.github/workflows/release.yml`. Configure the production GitHub Environment with Azure OIDC secrets (`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`), deployment variables (`ACR_NAME`, `AKS_NAME`, `AZURE_RESOURCE_GROUP`, `HOMEOPS_HOST`), and runtime secrets before enabling that workflow.

For a dependency-light backend check:

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pytest
uvicorn app.main:app --reload
```

From the repository root, `make verify` runs the backend tests, deterministic AI evaluations, frontend production build, Compose validation, and dependency audits. GitHub Actions additionally runs the PostgreSQL repository round-trip test against a real PostgreSQL service and builds both production container images. The evaluation cases live in `backend/evals/cases.json`; they verify category, priority, and dispatch-safety behavior without making external model calls.

For production-like local configuration, copy `.env.example` to `.env`, replace the local database password, set `CORS_ORIGINS`, `JWT_SECRET` or the OIDC variables, and provide provider credentials through the environment or a secret manager. Compose derives the container `DATABASE_URL` from the PostgreSQL variables. Never commit `.env` or Terraform variable files containing secrets.

The API uses the in-memory repository when `DATABASE_URL` is absent and automatically selects the PostgreSQL repository when it is configured. `backend/app/persistence.py` and `backend/migrations/001_initial.sql` define the durable schema and adapter. In development, demo identity headers are accepted for convenience. In non-development environments, every API request requires a signed bearer token with `sub`, `org_id`, `role`, and `exp` claims. Configure `OIDC_JWKS_URL` to validate an external issuer with its JWKS; otherwise the service uses the explicitly configured HS256 `JWT_SECRET` for controlled deployments. No credentials are committed; provider keys are read only from environment variables.

On a first authenticated administrator request, the tenant organization record is created from the verified `org_id` claim if it does not yet exist; the administrator can then rename it and provision properties and users.

Provider tool calls are normalized into `AIToolResponse` and never execute directly. `MaintenanceAgent.execute()` requires an explicit approval flag and rejects unapproved or unknown tools.

Administrators can switch the active provider with `PATCH /api/v1/admin/config` using `{ "ai_provider": "mock|openai|anthropic|gemini" }`. Provider credentials and model settings remain deployment configuration; the runtime selection is intentionally not a secret-management surface and should be persisted through the deployment environment when required across restarts.

The backend container applies checked-in SQL migrations before starting Uvicorn. A PostgreSQL transaction-level advisory lock serializes startup migration work across replicas; migrations are recorded in `schema_migrations` and skipped after successful application. Run `python backend/scripts/migrate.py` manually when operating the API outside Docker with a configured `DATABASE_URL`.

`/health` is a process liveness check. `/health/ready` additionally pings PostgreSQL when the durable repository is active and returns HTTP 503 when that dependency is unavailable, allowing Kubernetes to stop routing traffic during database outages.

## Architecture

```text
Next.js console -> FastAPI API -> application services -> repositories
                                      |-> AI gateway (OpenAI/Anthropic/Gemini)
                                      |-> retrieval gateway (Qdrant)
                                      |-> audit/telemetry (Langfuse)
                                      `-> PostgreSQL
```

The `backend/app/domain.py` module contains domain models and role policy. `backend/app/services.py` contains use cases. External providers are isolated under `backend/app/integrations` so the product does not couple business logic to a vendor SDK.

## Demo authentication

The API accepts `X-User-Id`, `X-Organization-Id`, and `X-Role` headers. The console provides a local role switcher for the four supported personas and can attach a short-lived bearer token entered into the session-only token field. In production these headers must be replaced by a verified OIDC/JWT middleware; the boundary is centralized in `backend/app/main.py`. Production bearer authentication fails closed unless OIDC JWKS or an explicit `JWT_SECRET` is configured. `JWT_DEV_SECRET` is reserved for explicitly supplied development/test tokens and has no fallback value.
